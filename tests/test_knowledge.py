"""Unit tests for the failure-signature knowledge library (EXP-22/23)."""

from __future__ import annotations

from collections.abc import Generator

import pytest

from selfheal_api.knowledge import (
    FailureDomain,
    FailureSignature,
    SignatureLibrary,
    SignatureOutcome,
)


@pytest.fixture
def library() -> Generator[SignatureLibrary, None, None]:
    lib = SignatureLibrary(":memory:")
    yield lib
    lib.close()


def test_signature_id_is_stable_and_normalized() -> None:
    a = SignatureLibrary.signature_id_for("SCHEMA_DRIFT", "Extra_Field", "OrderEvent")
    b = SignatureLibrary.signature_id_for("schema_drift", "extra_field", "orderevent")
    assert a == b
    assert len(a) == 24


def test_signature_id_distinguishes_parts() -> None:
    base = SignatureLibrary.signature_id_for("schema_drift", "extra_field", "m")
    assert base != SignatureLibrary.signature_id_for(
        "runtime_error", "extra_field", "m"
    )
    assert base != SignatureLibrary.signature_id_for(
        "schema_drift", "missing_field", "m"
    )
    assert base != SignatureLibrary.signature_id_for(
        "schema_drift", "extra_field", "other"
    )


def test_record_outcome_creates_signature_and_event(library: SignatureLibrary) -> None:
    sig_id = library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="",
        surface="OrderEvent",
        org_id="org-1",
        outcome=SignatureOutcome.PR_OPENED,
        repo="acme/api",
        model_name="OrderEvent",
        fingerprint="abc123",
        detail="opened draft PR",
        issue_kinds=("extra_field",),
        created_at=1000.0,
    )
    sig = library.get_signature(sig_id)
    assert sig is not None
    assert sig.domain == "schema_drift"
    assert sig.kind == "extra_field"
    assert sig.surface == "orderevent" or sig.surface == "OrderEvent"
    assert sig.occurrences == 1
    assert sig.pr_opened == 1
    assert sig.escalated == 0
    assert sig.org_count == 1
    assert sig.remediation_rate == 1.0
    events = library.list_events(sig_id)
    assert len(events) == 1
    assert events[0]["outcome"] == "pr_opened"
    assert events[0]["fingerprint"] == "abc123"
    assert events[0]["created_at"] == 1000.0


def test_repeated_outcomes_accumulate_counters(library: SignatureLibrary) -> None:
    kwargs: dict[str, object] = {
        "domain": FailureDomain.SCHEMA_DRIFT,
        "kind": "extra_field",
        "surface": "OrderEvent",
        "org_id": "org-1",
    }
    sig_id = library.record_outcome(
        **kwargs, outcome=SignatureOutcome.PR_OPENED  # type: ignore[arg-type]
    )
    library.record_outcome(
        **kwargs, outcome=SignatureOutcome.ESCALATED  # type: ignore[arg-type]
    )
    library.record_outcome(
        **kwargs, outcome=SignatureOutcome.NO_DRIFT  # type: ignore[arg-type]
    )
    sig = library.get_signature(sig_id)
    assert sig is not None
    assert sig.occurrences == 3
    assert sig.pr_opened == 1
    assert sig.escalated == 1
    # no_drift is not a counted outcome — counters only track repair results
    assert sig.remediation_rate == 0.5
    assert len(library.list_events(sig_id)) == 3


def test_kind_derived_from_sorted_issue_kinds(library: SignatureLibrary) -> None:
    sig_id = library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="",
        surface="M",
        org_id="o",
        outcome=SignatureOutcome.ESCALATED,
        issue_kinds=("type_mismatch", "extra_field"),
    )
    sig = library.get_signature(sig_id)
    assert sig is not None
    assert sig.kind == "extra_field+type_mismatch"


def test_explicit_kind_beats_issue_kinds(library: SignatureLibrary) -> None:
    sig_id = library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="custom_kind",
        surface="M",
        org_id="o",
        outcome=SignatureOutcome.ESCALATED,
        issue_kinds=("extra_field",),
    )
    sig = library.find("schema_drift", "custom_kind", "M")
    assert sig is not None
    assert sig.signature_id == sig_id


def test_org_count_tracks_distinct_orgs(library: SignatureLibrary) -> None:
    for org in ("org-a", "org-b", "org-a"):
        library.record_outcome(
            domain=FailureDomain.SCHEMA_DRIFT,
            kind="k",
            surface="M",
            org_id=org,
            outcome=SignatureOutcome.PR_OPENED,
        )
    sig = library.find("schema_drift", "k", "M")
    assert sig is not None
    assert sig.occurrences == 3
    assert sig.org_count == 2


def test_top_signatures_orders_by_occurrences(library: SignatureLibrary) -> None:
    for _ in range(3):
        library.record_outcome(
            domain=FailureDomain.SCHEMA_DRIFT,
            kind="hot",
            surface="M1",
            org_id="o",
            outcome=SignatureOutcome.ESCALATED,
        )
    library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="cold",
        surface="M2",
        org_id="o",
        outcome=SignatureOutcome.PR_OPENED,
    )
    top = library.top_signatures()
    assert top[0].kind == "hot"
    assert top[0].occurrences == 3
    assert top[1].kind == "cold"


def test_stats_aggregate(library: SignatureLibrary) -> None:
    library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="a",
        surface="M",
        org_id="o",
        outcome=SignatureOutcome.PR_OPENED,
    )
    library.record_outcome(
        domain=FailureDomain.RUNTIME_ERROR,
        kind="b",
        surface="N",
        org_id="o",
        outcome=SignatureOutcome.ESCALATED,
    )
    stats = library.stats()
    assert stats["signatures"] == 2
    assert stats["events"] == 2
    assert stats["pr_opened"] == 1
    assert stats["escalated"] == 1
    assert stats["remediation_rate"] == 0.5


def test_empty_library_stats(library: SignatureLibrary) -> None:
    stats = library.stats()
    assert stats["signatures"] == 0
    assert stats["remediation_rate"] is None
    assert library.top_signatures() == []
    assert library.find("x", "y", "z") is None


def test_detail_truncated_to_500(library: SignatureLibrary) -> None:
    sig_id = library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="k",
        surface="M",
        org_id="o",
        outcome=SignatureOutcome.ESCALATED,
        detail="x" * 1000,
    )
    events = library.list_events(sig_id)
    assert events[0]["detail"] is not None
    assert len(str(events[0]["detail"])) == 500


def test_closed_library_rejects_writes() -> None:
    lib = SignatureLibrary(":memory:")
    lib.close()
    with pytest.raises(RuntimeError, match="closed"):
        lib.record_outcome(
            domain=FailureDomain.SCHEMA_DRIFT,
            kind="k",
            surface="M",
            org_id="o",
            outcome=SignatureOutcome.ESCALATED,
        )


def test_failure_signature_model() -> None:
    sig = FailureSignature(
        signature_id="x",
        domain="schema_drift",
        kind="k",
        surface="s",
        occurrences=0,
        pr_opened=0,
        escalated=0,
        github_error=0,
        sandbox_error=0,
        reverted=0,
        org_count=0,
        first_seen_at=0.0,
        last_seen_at=0.0,
    )
    assert sig.remediation_rate is None


def test_list_org_events_scoped_and_joined(library: SignatureLibrary) -> None:
    library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="",
        surface="OrderEvent",
        org_id="org-a",
        outcome=SignatureOutcome.PR_OPENED,
        issue_kinds=("extra_field",),
    )
    library.record_outcome(
        domain=FailureDomain.RUNTIME_ERROR,
        kind="timeout",
        surface="ChargeAPI",
        org_id="org-b",
        outcome=SignatureOutcome.ESCALATED,
    )
    events_a = library.list_org_events("org-a")
    assert len(events_a) == 1
    assert events_a[0]["org_id"] == "org-a"
    assert events_a[0]["surface"] == "OrderEvent"
    assert events_a[0]["domain"] == "schema_drift"
    assert events_a[0]["kind"] == "extra_field"
    assert events_a[0]["outcome"] == "pr_opened"
    # org-b's event does not leak into org-a's view
    assert library.list_org_events("org-b")[0]["surface"] == "ChargeAPI"
    assert library.list_org_events("org-c") == []


def test_unknown_outcome_not_counted(library: SignatureLibrary) -> None:
    sig_id = library.record_outcome(
        domain=FailureDomain.SCHEMA_DRIFT,
        kind="k",
        surface="M",
        org_id="o",
        outcome="some_new_status",
    )
    sig = library.get_signature(sig_id)
    assert sig is not None
    assert sig.occurrences == 1
    assert sig.pr_opened == 0
    assert sig.escalated == 0
    assert sig.remediation_rate is None
