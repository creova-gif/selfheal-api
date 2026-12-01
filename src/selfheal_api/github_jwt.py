"""Zero-dependency RS256 JWT minting for GitHub App authentication.

Implements just enough RSA (PKCS#1 v1.5 + SHA-256) and DER parsing to
sign GitHub App JWTs without adding a crypto dependency. Supports
PKCS#1 (``BEGIN RSA PRIVATE KEY``) and PKCS#8 (``BEGIN PRIVATE KEY``)
PEM keys.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from typing import Any

_SHA256_DER_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
_PEM_RE = re.compile(
    r"-----BEGIN (?:RSA )?PRIVATE KEY-----([A-Za-z0-9+/=\s]+)-----END (?:RSA )?PRIVATE KEY-----"
)


class JwtError(ValueError):
    """Raised when a private key cannot be parsed or a JWT cannot be minted."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset >= len(data):
        raise JwtError("DER: truncated tag")
    tag = data[offset]
    offset += 1
    if offset >= len(data):
        raise JwtError("DER: truncated length")
    length_byte = data[offset]
    offset += 1
    if length_byte & 0x80 == 0:
        length = length_byte
    else:
        num_len = length_byte & 0x7F
        if num_len == 0 or num_len > 4 or offset + num_len > len(data):
            raise JwtError("DER: invalid long-form length")
        length = int.from_bytes(data[offset : offset + num_len], "big")
        offset += num_len
    if offset + length > len(data):
        raise JwtError("DER: truncated value")
    return tag, data[offset : offset + length], offset + length


def _der_int(value: bytes) -> int:
    stripped = value.lstrip(b"\x00") or b"\x00"
    return int.from_bytes(stripped, "big")


def _parse_pkcs1_rsakey(der: bytes) -> tuple[int, int, int]:
    tag, seq, _ = _read_tlv(der, 0)
    if tag != 0x30:
        raise JwtError("DER: expected SEQUENCE for RSAPrivateKey")
    offset = 0
    fields: list[int] = []
    while offset < len(seq) and len(fields) < 4:
        ftag, fval, offset = _read_tlv(seq, offset)
        if ftag != 0x02:
            break
        fields.append(_der_int(fval))
    if len(fields) < 4:
        raise JwtError("DER: RSAPrivateKey missing n/e/d")
    _version, n, e, d = fields[0], fields[1], fields[2], fields[3]
    return n, e, d


def _parse_private_key_der(der: bytes) -> tuple[int, int, int]:
    tag, seq, _ = _read_tlv(der, 0)
    if tag != 0x30:
        raise JwtError("DER: expected SEQUENCE")
    # PKCS#1 starts with INTEGER version; PKCS#8 starts with INTEGER version
    # then an algorithm SEQUENCE then an OCTET STRING.
    offset = 0
    first_tag, _, next_off = _read_tlv(seq, offset)
    second_tag, _, _ = _read_tlv(seq, next_off)
    if first_tag == 0x02 and second_tag == 0x30:
        # PKCS#8 PrivateKeyInfo: unwrap the privateKey OCTET STRING.
        cursor = 0
        pkcs8_fields: list[tuple[int, bytes]] = []
        while cursor < len(seq):
            ftag, fval, cursor = _read_tlv(seq, cursor)
            pkcs8_fields.append((ftag, fval))
        for ftag, fval in pkcs8_fields:
            if ftag == 0x04:
                return _parse_pkcs1_rsakey(fval)
        raise JwtError("DER: PKCS#8 missing privateKey OCTET STRING")
    if first_tag == 0x02:
        return _parse_pkcs1_rsakey(der)
    raise JwtError("DER: unrecognized private key structure")


def parse_rsa_private_key(pem: str) -> tuple[int, int, int]:
    """Parse a PEM RSA private key, returning (n, e, d)."""
    match = _PEM_RE.search(pem)
    if match is None:
        raise JwtError("PEM: no RSA/PRIVATE KEY block found")
    der = base64.b64decode("".join(match.group(1).split()))
    return _parse_private_key_der(der)


def _rs256_sign(private_key_pem: str, data: bytes) -> bytes:
    n, _e, d = parse_rsa_private_key(private_key_pem)
    k = (n.bit_length() + 7) // 8
    digest_info = _SHA256_DER_PREFIX + hashlib.sha256(data).digest()
    ps_len = k - len(digest_info) - 3
    if ps_len < 8:
        raise JwtError("RSA key too small for RS256")
    em = b"\x00\x01" + b"\xff" * ps_len + b"\x00" + digest_info
    signature_int = pow(int.from_bytes(em, "big"), d, n)
    return signature_int.to_bytes(k, "big")


def mint_app_jwt(
    app_id: str | int,
    private_key_pem: str,
    *,
    now: float | None = None,
    ttl_seconds: int = 600,
) -> str:
    """Mint a GitHub App JWT (RS256, 10-minute max lifetime)."""
    if ttl_seconds <= 0 or ttl_seconds > 600:
        raise JwtError("ttl_seconds must be in (0, 600]")
    issued_at = int(now if now is not None else time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "iat": issued_at - 30,
        "exp": issued_at + ttl_seconds,
        "iss": str(app_id),
    }
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        + "."
        + _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    ).encode("ascii")
    signature = _rs256_sign(private_key_pem, signing_input)
    return signing_input.decode("ascii") + "." + _b64url(signature)
