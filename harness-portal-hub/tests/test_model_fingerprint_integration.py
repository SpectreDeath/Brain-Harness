"""Integration tests for Trend2 #1 Item 2: model-identity fingerprint bound into model_gateway + KG export."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = HARNESS_ROOT.parent
for p in (str(HARNESS_ROOT / "_tools"), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from _compose.model_fingerprint import compute_bank_digest  # noqa: E402
from _compose.model_fingerprint_synth import make_bank, make_gateway_manifest  # noqa: E402
from portal_core.io_guard import TargetFailure  # noqa: E402
from portal_core.model_gateway import (  # noqa: E402
    compute_decision_seal,
    evaluate_model_gateway,
    record_completion_debit,
    run_model_gateway_manifest,
    verify_routing_decision,
)

FIXTURE = HARNESS_ROOT / "fixtures" / "model_gateway_fingerprint_manifest.json"


def _run(manifest):
    env = evaluate_model_gateway(manifest)
    data = env["facets"]["model_gateway"]["data"]
    return data, {d["decision_id"]: d for d in data["decisions"]}


def test_checked_in_fixture_matches_generator():
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == make_gateway_manifest()


def test_fixture_verdicts_surface_in_decisions():
    data, d = _run(make_gateway_manifest())
    # (a) matching capture => corroborated within interval, routed
    assert d["dec-fp-1"]["decision"] == "routed" and d["dec-fp-1"]["fingerprint_status"] == "corroborated"
    iv = d["dec-fp-1"]["fingerprint_interval"]
    assert 0.0 <= iv["lower"] <= iv["upper"] <= 1.0
    # (b) other distribution labelled as claimed => mismatch blocks routing, surfaced explicitly on decision
    assert d["dec-fp-2"]["decision"] == "refused"
    assert d["dec-fp-2"]["fingerprint_status"] == "mismatch"
    assert "fingerprint_mismatch" in d["dec-fp-2"]["reason_codes"]
    assert d["dec-fp-2"]["fingerprint_mismatch_endpoints"] == ["endpoint-B"]
    assert d["dec-fp-2"]["fingerprint_bank_digest"] == compute_bank_digest(make_bank())
    iv_b = d["dec-fp-2"]["fingerprint_interval"]
    assert iv_b is not None and 0.0 <= iv_b["lower"] <= iv_b["upper"] <= 1.0
    assert d["dec-fp-2"]["chosen_endpoint"] is None
    # (c) claimed model absent from bank => unknown (never match), absence false
    assert d["dec-fp-3"]["fingerprint_status"] == "unknown"
    assert d["dec-fp-3"]["fingerprint_absence_claimable"] is False
    # (d) tokenizer disagreement downgrades => uncertain
    assert d["dec-fp-4"]["fingerprint_status"] == "uncertain"
    c = data["counts"]
    assert (c["fingerprint_corroborated_count"], c["fingerprint_mismatch_count"], c["fingerprint_uncertain_count"], c["fingerprint_unknown_count"]) == (1, 1, 1, 1)
    assert c["routed_count"] == sum(1 for x in d.values() if x["decision"] == "routed")


def test_decisions_verify_and_carry_bank_digest_verbatim():
    data, d = _run(make_gateway_manifest())
    digest = compute_bank_digest(make_bank())
    for dec in d.values():
        verify_routing_decision(dec)
    assert d["dec-fp-1"]["fingerprint_bank_digest"] == digest
    assert data["fingerprint_verdicts"]["endpoint-A"]["bank_digest"] == digest


def test_gateway_invariants_do_not_regress_with_fingerprints():
    m = make_gateway_manifest()
    m["allowlist"] = []
    _, d = _run(m)
    assert all(x["decision"] == "refused" for x in d.values())  # empty allowlist deny-all
    m = make_gateway_manifest()
    m["endpoints"] = []
    _, d = _run(m)
    assert all(x["decision"] == "refused" for x in d.values())
    # reservation / bounded debit: routed decisions debit within bound
    _, d = _run(make_gateway_manifest())
    routed = d["dec-fp-1"]
    assert routed["ledger_debit"]["debit_allowed"] is True
    with pytest.raises(TargetFailure):
        record_completion_debit(routed, receipt_digest="compb:" + "1" * 64, actual_tokens=10**6, actual_loops=1, actual_cap_pct=1.0)


def test_no_fingerprint_declared_stays_unknown_not_match():
    m = make_gateway_manifest()
    for ep in m["endpoints"]:
        ep.pop("fingerprint_record")
    for k in ("fingerprint_bank", "fingerprint_bank_digest"):
        m.pop(k)
    data, d = _run(m)
    assert data["fingerprint_declared"] is False
    assert all(x["fingerprint_status"] == "unknown" and x["decision"] == "routed" for x in d.values())


def test_mismatch_cannot_be_weakened_by_enforcement_option():
    for bad in ("warn", "off", "allow", "", 0, True, "BLOCK_MISMATCH"):
        m = make_gateway_manifest()
        m["fingerprint_enforcement"] = bad
        with pytest.raises(TargetFailure):
            evaluate_model_gateway(m)


def test_enforcement_can_be_tightened():
    m = make_gateway_manifest()
    m["fingerprint_enforcement"] = "block_mismatch_and_uncertain"
    _, d = _run(m)
    assert d["dec-fp-4"]["decision"] == "refused" and "fingerprint_uncertain" in d["dec-fp-4"]["reason_codes"]
    assert d["dec-fp-3"]["decision"] == "routed"
    m["fingerprint_enforcement"] = "block_unverified"
    _, d = _run(m)
    assert d["dec-fp-3"]["decision"] == "refused" and "fingerprint_unknown" in d["dec-fp-3"]["reason_codes"]
    assert d["dec-fp-1"]["decision"] == "routed"


def test_mismatch_endpoint_never_silently_used_via_fallback_hop_without_trace():
    m = make_gateway_manifest()
    m["endpoints"][1]["fallbacks"] = ["endpoint-A"]
    _, d = _run(m)
    dec = d["dec-fp-2"]
    assert dec["decision"] == "routed" and dec["chosen_endpoint"] == "endpoint-A"
    hop0 = dec["fallback_chain_trace"][0]
    assert hop0["endpoint"] == "endpoint-B" and hop0["eligible"] is False and hop0["fingerprint_status"] == "mismatch"
    assert dec["fingerprint_status"] == "corroborated"  # status of the endpoint actually chosen
    assert dec["fingerprint_mismatch_endpoints"] == ["endpoint-B"]


def test_forged_decisions_rejected_by_verify():
    _, d = _run(make_gateway_manifest())
    forged = copy.deepcopy(d["dec-fp-3"])
    forged["fingerprint_status"] = "corroborated"
    with pytest.raises(TargetFailure):  # seal mismatch
        verify_routing_decision(forged)
    forged["decision_seal"] = compute_decision_seal(forged)  # re-sealed: needs pinned digest, still must be consistent
    forged["fingerprint_bank_digest"] = None
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    # routed decision claiming a blocked status (re-sealed) is rejected
    forged = copy.deepcopy(d["dec-fp-1"])
    forged["fingerprint_status"] = "mismatch"
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    forged = copy.deepcopy(d["dec-fp-1"])
    forged["fingerprint_absence_claimable"] = True
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    # re-sealed refused-mismatch downgraded to unknown is rejected
    forged = copy.deepcopy(d["dec-fp-2"])
    forged["fingerprint_status"] = "unknown"
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    # re-sealed mismatch without pinned bank digest is rejected
    forged = copy.deepcopy(d["dec-fp-2"])
    forged["fingerprint_bank_digest"] = None
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    # re-sealed mismatch with empty mismatch_endpoints is rejected
    forged = copy.deepcopy(d["dec-fp-2"])
    forged["fingerprint_mismatch_endpoints"] = []
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    # re-sealed routed decision where chosen endpoint appears in its own mismatch list is rejected
    forged = copy.deepcopy(d["dec-fp-1"])
    forged["fingerprint_mismatch_endpoints"] = ["endpoint-A"]
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    # re-sealed routed decision whose trace status disagrees with decision status is rejected
    forged = copy.deepcopy(d["dec-fp-1"])
    forged["fallback_chain_trace"][0]["fingerprint_status"] = "uncertain"
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)
    forged = copy.deepcopy(d["dec-fp-1"])
    forged["fingerprint_enforcement"] = "off"
    forged["decision_seal"] = compute_decision_seal(forged)
    with pytest.raises(TargetFailure):
        verify_routing_decision(forged)


def test_replayed_capture_for_other_endpoint_is_unknown():
    m = make_gateway_manifest()
    m["endpoints"][2]["fingerprint_record"] = copy.deepcopy(m["endpoints"][0]["fingerprint_record"])  # capture bound to endpoint-A
    m["endpoints"][2]["claimed_model"] = "Subject-1"
    data, d = _run(m)
    assert d["dec-fp-3"]["fingerprint_status"] == "unknown"
    assert "binding_mismatch_endpoint" in data["fingerprint_verdicts"]["endpoint-C"]["reasons"]


def test_bank_digest_mismatch_and_missing_bank_unknown_not_blocking_by_default():
    m = make_gateway_manifest()
    m["fingerprint_bank_digest"] = "mfb:" + "0" * 64
    data, d = _run(m)
    assert all(v["identity_status"] == "unknown" for v in data["fingerprint_verdicts"].values())
    m = make_gateway_manifest()
    m.pop("fingerprint_bank")
    data, _ = _run(m)
    assert all(v["identity_status"] == "unknown" for v in data["fingerprint_verdicts"].values())


def test_fingerprint_policy_floor_and_malformed_record_fail_closed():
    m = make_gateway_manifest()
    m["fingerprint_policy"] = {"min_samples": 3}
    with pytest.raises(TargetFailure):
        evaluate_model_gateway(m)
    m = make_gateway_manifest()
    m["endpoints"][0]["fingerprint_record"]["rounds"][0]["responses"][0] = 0
    with pytest.raises(TargetFailure):
        evaluate_model_gateway(m)
    m = make_gateway_manifest()
    m["endpoints"][0]["fingerprint_record"]["trust_label"] = True
    with pytest.raises(TargetFailure):
        evaluate_model_gateway(m)


def test_swapped_bank_changes_verdict_digest_pinned():
    m = make_gateway_manifest()
    other = make_bank(version="synthetic-bank-v2")
    m["fingerprint_bank"] = other
    data, _ = _run(m)  # old digest no longer pins this bank
    assert all(v["identity_status"] == "unknown" for v in data["fingerprint_verdicts"].values())
    m["fingerprint_bank_digest"] = compute_bank_digest(other)
    data, _ = _run(m)
    assert data["fingerprint_verdicts"]["endpoint-A"]["bank_version"] == "synthetic-bank-v2"
    assert data["fingerprint_verdicts"]["endpoint-A"]["identity_status"] == "corroborated"


def test_kg_export_preserves_verdict_interval_and_digest_verbatim():
    report = run_model_gateway_manifest(FIXTURE)
    triples = report["kg_triples"]["triples"]
    data = report["bundle"]["envelopes"][0]["facets"]["model_gateway"]["data"]

    def objs(subj, pred):
        return [t["object"] for t in triples if t["subject"] == subj and t["predicate"] == pred]

    for label, verdict in data["fingerprint_verdicts"].items():
        s = f"model_endpoint:{label}"
        assert objs(s, "has_fingerprint_status") == [verdict["identity_status"]]
        assert objs(s, "has_fingerprint_bank_digest") == [verdict["bank_digest"]]
        assert objs(s, "has_fingerprint_interval_lower") == [str(verdict["interval"]["lower"])]
        assert objs(s, "has_fingerprint_interval_upper") == [str(verdict["interval"]["upper"])]
    for dec in data["decisions"]:
        s = f"routing_decision:{dec['decision_id']}"
        assert objs(s, "has_fingerprint_status") == [dec["fingerprint_status"]]
        assert objs(s, "has_fingerprint_absence_claimable") == ["false"]
    # Refused-mismatch decision preserves mismatch verdict, digest, interval, and mismatch endpoint(s) in KG verbatim.
    s2 = "routing_decision:dec-fp-2"
    b_verdict = data["fingerprint_verdicts"]["endpoint-B"]
    assert objs(s2, "has_fingerprint_status") == ["mismatch"]
    assert objs(s2, "has_fingerprint_bank_digest") == [b_verdict["bank_digest"]]
    assert objs(s2, "has_fingerprint_interval_lower") == [str(b_verdict["interval"]["lower"])]
    assert objs(s2, "has_fingerprint_interval_upper") == [str(b_verdict["interval"]["upper"])]
    assert objs(s2, "has_fingerprint_mismatch_endpoint") == ["endpoint-B"]
    all_status = [t["object"] for t in triples if t["predicate"] == "has_fingerprint_status"]
    assert set(all_status) <= {"corroborated", "mismatch", "uncertain", "unknown"}
    assert all_status.count("corroborated") == sum(1 for v in data["fingerprint_verdicts"].values() if v["identity_status"] == "corroborated") + sum(
        1 for x in data["decisions"] if x["fingerprint_status"] == "corroborated"
    )


def test_kg_triples_unchanged_when_no_fingerprint_declared():
    m = make_gateway_manifest()
    for ep in m["endpoints"]:
        ep.pop("fingerprint_record")
    m.pop("fingerprint_bank")
    m.pop("fingerprint_bank_digest")
    tmp = HARNESS_ROOT / "fixtures" / "_tmp_no_fp_manifest.json"
    tmp.write_text(json.dumps(m), encoding="utf-8")
    try:
        report = run_model_gateway_manifest(tmp)
    finally:
        tmp.unlink()
    assert not [t for t in report["kg_triples"]["triples"] if "fingerprint" in t["predicate"]]
