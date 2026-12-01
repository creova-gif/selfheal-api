from __future__ import annotations

import base64
import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from selfheal_api.github_app import (
    GitHubAPIError,
    GitHubAppAuth,
    UrllibGitHubAppClient,
)
from selfheal_api.github_jwt import JwtError, mint_app_jwt, parse_rsa_private_key

# Throwaway test keys generated with `openssl genpkey/genrsa` — not real secrets.
_PKCS8_PEM = """-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQCppB2bdpKXWPo1
GAF6qN79o4sZ+/CtS8oCU8Ljuoq3UU4E/1Ax0aH5z77Ei2vWgrvoD00RvKkCmjwq
02PVUmK+2fGKPLnqbwELbJuk1UgFlFNMNNYaHCVQER5dJ5/WglCPf3X6ChXGZQoF
k/hWMcF++ktoOXIB2/TLH6cvxygevMjoBdLQTmVD4g1uQggF8PekaxJuQB7eZ2pv
dOjhSyNmepylbbfL13uZt27QZMPVi+uABAysi++ZpEdo287HYzpjbQ0SsgBtkOT/
qzxT0fO7J1jNN4XkqNh8qHAzLAJrk926S0d+0tFOvSvXry8uiVl1gxeaqCDWkDPc
V1R0iTTPAgMBAAECggEAL6oLH5lLSvcXJj/eeoZkUUPYW66sSyTWV50NT0skmqlf
kIvkDntmVXiHk1XRMO5+uY9DCk7F9hM8AJRwoomJcTJvaXXyjuotkvYrLT84A0lP
tkPKPH/YBA0rSOVPRchLtmYL0ftvbtUI4dRXnHBSe8j70wcA/4C74S69nPEKVsgj
HCPanXguR0nQ3mfEJxx9bQK2Cfbvf7yww+DXVNQ/+CeIzQeSsmTPCeI1BgSut2Z5
CKHaVDIrtdfFtobkXRseBhgp0GcyxSTbbbH0i8NlXdmPjgkLz0Kia1n1MEjgay5K
2Ma0KH5m7wPdd4teY4LrBV+5sTMOq4gaGLJvcuae8QKBgQDd7qumeXJHfhbrxCVN
UITeBSpV2r4GKSkleIb1omTGzt6ghtTsnWiSx1r/h5UofYRcXegY3NafsqCu1bH1
DWqIvWougDc9UQXSmnN1yOacsBVA4/3RExjF4BdnTEpHMP0qwhdUoP+36nw9s32M
kWxKAJAYaFGBTyDNlPDIkRwT5QKBgQDDrosnrW7uCfhI1qy5Ks5Flq/i2qzeMnI6
1e42HwNvPmPjlnVt+s5tYtFz+vYUIJkHSnEbBACb8t27Wstif7ozV3WtYJx5JUd4
WS/ZCW66/BIoRBVlLld3YHmPVdmvmwi6C4F70SNEzZ+LMRyPXEg0y3fAJmZOlKjZ
hOzs9vHCowKBgEDU/S3nonvCGN4M8byxPe9B4Qktmn9gPNXmbL6LDxeIzT5lxQPO
RANE2490Qx2N9UGqaSgCM2x5mTkZ0h+9KJcDhmZJLFnsNmA8oGgTJVM2mS7Yq4gN
JRqBCTUy8yvy4rI/+uLNGYbXqC26Jn4O6WyA15dZuh2lSPblgKWGxoYFAoGAYCV9
2CP+MlWRufBI875VlZmhmDxL3e05dTEyF0OLw3gLSoLd9gjarqJ0OaFgkakmp49r
HZQM3JMrYWgOMLqDecCKYILsvxWTFU31FZXt41ABd+lj/dAUR+KON+A90mvBkPAg
Uf8DbkX+Ez0xRDtaex5SG4aClC+0+xO1+gSn6zMCgYEAhJtXGps2s970QB7+CIws
ljRUz7ixzJdyxqugQeWugJlAkGaO3KNS9HuorVNXtg0yvnSrpdvh5Rbbub07dxUF
p8S5whdRqcP5+892SdjWR0/EbzUdcMRFuQW/ySp5rJKDh31N1YkPMX3jURoo4Tu0
MWGn5aN94ZeD6Znxe16BiHc=
-----END PRIVATE KEY-----
"""

_PKCS1_PEM = """-----BEGIN RSA PRIVATE KEY-----
MIIEowIBAAKCAQEA3oTzHoAE3BQBJS9SdSxnJggyEliEhA1T7Xkby0054+73AAAv
sqXUEESEmyupsZ8vAFlOTEVVEd9nIlokDnhdmAbrKAhEaJSZf9u9Sjci8oeP5AND
mWLV+4ksPK11MXCXXo6HTXOKefbWRQljqPxzfNAOfDEFzFN63Z8RYQhyW3iqnme9
ZgGw+TvKb8Jrbqqt/xVHjPvDurxi1oA9JAGqApV2rZLsNBlS+GCyd/RZVu3mazaw
2FfJjJmm4IT4g68G7lBrR7++5gllpRrz+ypkKRkpPVLdEOFlXFfr8UU42mkkMav1
kYcelOWKrZn9nKkqQZ3Vtwqfzs9/sPkfXj+fGQIDAQABAoIBAG6mc/LNvBzoAa3I
+1ry6pP57VQ8GiFEM2DaIV0WGNxkPwUMEqvmVC6Gs94pdyexPYER56J7s5LAoZtu
cZGUfw4TGqp8ee/7PN1cmqMmCcXKbV331YyXnkqHaqz9oFImZ88IVvXHp6uAeAo6
YgltB8yf9SQCiJyTQnykFdNHjP44dEOTWaf670JfSsa1npcdmH+6CLE7yYe3/ga/
BxNkEXcqNIXm8ubk9NL3CSVc6D9VdwRy9l0wXU90EFLfgBZeIiaFk4m2LA8cMQ5R
J3KLDT6jcVHSYECzgHuNOHRzrbi588jynLClNRYdn5JW3ylxj7wjk9GhYgq7lK9b
ioJDspECgYEA9RK3vI3WS1YoW5WV/GtPnvUxCj9hG45vyBIFhASJe6l5O/O0rASZ
ws3aFv4Zzs6PpbkQBPBFck+XWfO++q8Dr0jjCtPa0EUeikvilHpcbO9ibtVgf0bX
kjY6GTBnT8cIh+Hn+6zB8PGobWYgWK5WHr+05iFcrePtD8MJxYFJl50CgYEA6HDN
LS2BjaRoMRXLBC59AUgCCiOE2CReeEK/MTqX0uK9WqxUX8P5ezllrzaod0j4KzxP
6/daQM4AUJgH1f03msH31fWk9aAjQ+ZpZok+xWaoNC21iJG1iur/vq1yfIC8MVxm
2mQzlpNXdsCsPrC3cY02HZmdCu+j1476Gyutsq0CgYA/rPFYaHH5eRVbVm51+1vg
rUxkoTsV8dhRX31XY+Zk3w/E5/lViIx69QlpV/RUq47fPEpRPiyNGuj0UkSY1chb
TtDPC2SbIJpizHy+n1xMYZZtvbso1rtEHhrSWKU/MTOiOqwP1D8/30onwpU89W8i
5iSWdqyh8cqygbaUPpdkcQKBgDcnpRgGR0qT64FSOYU5fsISEyHSwdAD+UKyG+oT
jDknQmVEpRTATO+3c/B6mMkNUI351sEYRZtBBoQZPyrA1jPruOJVUppSMGwJPZNu
F64BqQIQopXQdXKMRrk5MQRoC7/uvB0wT6l4NvXfzD9n8W+JYYDulXwl1wvsSl6u
I55VAoGBANLuJHJJmanttRA3+VQIe206fhyiSObuhw5nki7ONAkdDQer+6/ms1bj
r30E01ymOc8lSNsuV4Z40r1t+jM+SDYEx0sCB1+DhG0CLj4U0kriQtudzKBEf8zj
TPpI9Xb5BScEMUgtDpP7b3dNSh8vHq8sLnQ8Ftes18q+uSP1Tn9m
-----END RSA PRIVATE KEY-----
"""  # placeholder replaced below at runtime


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _verify_rs256(jwt: str, private_key_pem: str) -> bool:
    """Verify a JWT signature using the RSA public operation (e, n)."""
    parts = jwt.split(".")
    if len(parts) != 3:
        return False
    n, e, _d = parse_rsa_private_key(private_key_pem)
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    sig = int.from_bytes(_b64url_decode(parts[2]), "big")
    k = (n.bit_length() + 7) // 8
    em_int = pow(sig, e, n)
    em = em_int.to_bytes(k, "big")
    prefix = b"\x00\x01"
    if not em.startswith(prefix):
        return False
    sep = em.find(b"\x00", 2)
    if sep < 10:
        return False
    digest_info = em[sep + 1 :]
    expected_hash = hashlib.sha256(signing_input).digest()
    # DigestInfo = 30 31 30 0d 06 09 60 86 48 01 65 03 04 02 01 05 00 04 20 || H
    return digest_info.endswith(expected_hash)


def test_mint_app_jwt_structure_and_signature() -> None:
    jwt = mint_app_jwt("12345", _PKCS8_PEM, now=1_700_000_000.0)
    parts = jwt.split(".")
    assert len(parts) == 3
    header = json.loads(_b64url_decode(parts[0]))
    assert header == {"alg": "RS256", "typ": "JWT"}
    payload = json.loads(_b64url_decode(parts[1]))
    assert payload["iss"] == "12345"
    assert payload["exp"] - payload["iat"] == 630  # ttl 600 + 30s iat backdate
    assert _verify_rs256(jwt, _PKCS8_PEM) is True


def test_mint_app_jwt_pkcs1_key() -> None:
    jwt = mint_app_jwt("999", _PKCS1_PEM, now=1_700_000_000.0)
    assert _verify_rs256(jwt, _PKCS1_PEM) is True


def test_mint_app_jwt_rejects_bad_ttl() -> None:
    with pytest.raises(JwtError):
        mint_app_jwt("1", _PKCS8_PEM, ttl_seconds=0)
    with pytest.raises(JwtError):
        mint_app_jwt("1", _PKCS8_PEM, ttl_seconds=601)


def test_mint_app_jwt_rejects_garbage_key() -> None:
    with pytest.raises(JwtError):
        mint_app_jwt("1", "not a pem")


class _FakeGitHubHandler(BaseHTTPRequestHandler):
    """Minimal GitHub API fake recording requests."""

    requests: list[tuple[str, str, dict[str, str], bytes]] = []
    token_calls = 0
    token_ttl_seconds = 3600.0

    def log_message(self, *args: Any) -> None:
        pass

    def _send(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        _FakeGitHubHandler.requests.append(
            (self.command, self.path, dict(self.headers.items()), body)
        )
        if self.path == "/app/installations/42/access_tokens":
            _FakeGitHubHandler.token_calls += 1
            expires = (
                datetime.now(UTC)
                + timedelta(seconds=_FakeGitHubHandler.token_ttl_seconds)
            ).isoformat()
            self._send(201, {"token": "ghs_fake_token", "expires_at": expires})
            return
        if self.path == "/repos/o/r/git/blobs":
            self._send(201, {"sha": "blobsha1"})
            return
        if self.path == "/repos/o/r/git/trees":
            self._send(201, {"sha": "treesha1"})
            return
        if self.path == "/repos/o/r/git/commits":
            self._send(201, {"sha": "commitsha1"})
            return
        if self.path == "/repos/o/r/git/refs":
            self._send(201, {"ref": "refs/heads/selfheal/x"})
            return
        if self.path == "/repos/o/r/pulls":
            self._send(201, {"number": 7, "html_url": "https://github.com/o/r/pull/7"})
            return
        self._send(404, {"message": "not found"})

    def do_GET(self) -> None:  # noqa: N802
        _FakeGitHubHandler.requests.append(
            (self.command, self.path, dict(self.headers.items()), b"")
        )
        if self.path.startswith("/repos/o/r/git/ref/heads/"):
            self._send(200, {"ref": "refs/heads/main", "object": {"sha": "basesha1"}})
            return
        if self.path.startswith("/repos/o/r/contents/src/model.py"):
            content = base64.b64encode(b"class M: pass").decode("ascii")
            self._send(
                200,
                {
                    "content": content,
                    "encoding": "base64",
                    "sha": "filesha1",
                },
            )
            return
        if self.path.startswith("/repos/o/r/contents/missing.py"):
            self._send(404, {"message": "Not Found"})
            return
        self._send(404, {"message": "not found"})

    def do_PATCH(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        _FakeGitHubHandler.requests.append(
            (self.command, self.path, dict(self.headers.items()), body)
        )
        if self.path.startswith("/repos/o/r/git/refs/heads/"):
            self._send(200, {"ref": "refs/heads/main", "object": {"sha": "newsha"}})
            return
        self._send(404, {"message": "not found"})


@pytest.fixture()
def github_server() -> Any:
    _FakeGitHubHandler.requests = []
    _FakeGitHubHandler.token_calls = 0
    _FakeGitHubHandler.token_ttl_seconds = 3600.0
    server = HTTPServer(("127.0.0.1", 0), _FakeGitHubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _auth(base_url: str) -> GitHubAppAuth:
    return GitHubAppAuth(
        app_id="12345",
        private_key_pem=_PKCS8_PEM,
        api_base_url=base_url,
        allow_insecure_http=True,
    )


def test_installation_token_exchange_and_cache(github_server: str) -> None:
    auth = _auth(github_server)
    first = auth.installation_token(42)
    second = auth.installation_token(42)
    assert first.token == "ghs_fake_token"
    assert second is first
    assert _FakeGitHubHandler.token_calls == 1
    token_req = next(
        r for r in _FakeGitHubHandler.requests if "access_tokens" in r[1]
    )
    auth_header = token_req[2].get("Authorization", "")
    assert auth_header.startswith("Bearer ")
    jwt = auth_header.removeprefix("Bearer ")
    assert len(jwt.split(".")) == 3
    assert _verify_rs256(jwt, _PKCS8_PEM)


def test_installation_token_refresh_near_expiry(github_server: str) -> None:
    _FakeGitHubHandler.token_ttl_seconds = 60.0  # inside the 120s margin
    auth = _auth(github_server)
    auth.installation_token(42)
    auth.installation_token(42)
    assert _FakeGitHubHandler.token_calls == 2


def test_installation_token_http_error(github_server: str) -> None:
    auth = _auth(github_server)
    with pytest.raises(GitHubAPIError) as exc_info:
        auth.installation_token(999)
    assert exc_info.value.status_code == 404


def test_git_data_helpers(github_server: str) -> None:
    auth = _auth(github_server)
    sha = auth.get_branch_sha(42, "o", "r", "main")
    assert sha == "basesha1"

    file_result = auth.get_file(42, "o", "r", "src/model.py", "basesha1")
    assert file_result is not None
    content, file_sha = file_result
    assert content == b"class M: pass"
    assert file_sha == "filesha1"

    assert auth.get_file(42, "o", "r", "missing.py", "basesha1") is None

    blob_sha = auth.create_blob(42, "o", "r", b"new content")
    assert blob_sha == "blobsha1"
    tree_sha = auth.create_tree(42, "o", "r", "basesha1", [{"path": "a.py"}])
    assert tree_sha == "treesha1"
    commit_sha = auth.create_commit(
        42, "o", "r", "fix drift", "treesha1", ["basesha1"]
    )
    assert commit_sha == "commitsha1"
    auth.create_ref(42, "o", "r", "selfheal/job1", "commitsha1")
    auth.update_ref(42, "o", "r", "heads/main", "commitsha1")

    repo_calls = [
        r for r in _FakeGitHubHandler.requests if "/repos/" in r[1]
    ]
    assert repo_calls
    for _method, _path, headers, _body in repo_calls:
        assert headers.get("Authorization") == "Bearer ghs_fake_token"


def test_client_for_installation_opens_pr(github_server: str) -> None:
    auth = _auth(github_server)
    client = auth.client_for_installation(42)
    assert isinstance(client, UrllibGitHubAppClient)
    pr = client.open_pull_request("o", "r", "fix", "selfheal/job1", "main", "body")
    assert pr["number"] == 7


def test_insecure_http_rejected_by_default() -> None:
    with pytest.raises(ValueError):
        GitHubAppAuth(
            app_id="1",
            private_key_pem=_PKCS8_PEM,
            api_base_url="http://api.github.com",
        )
