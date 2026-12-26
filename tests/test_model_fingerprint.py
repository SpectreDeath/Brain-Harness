"""Negative-test matrix and benign controls for Trend2 #1 Item 1: model-identity fingerprint core."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import random
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.model_fingerprint import (  # noqa: E402
    DEFAULT_POLICY,
    FingerprintFailure,
    compute_bank_digest,
    compute_verdict_seal,
    evaluate_model_fingerprint,
    fingerprint_verdict_to_triples,
    gateway_fingerprint_fields,
    strict_parse_json,
    validate_fingerprint_policy,
    verify_fingerprint_verdict,
)
from _compose.model_fingerprint_synth import (  # noqa: E402
    SYNTH_AS_OF,
    bank_and_digest,
    make_bank,
    make_record,
    make_tie_bank,
)

BANK, DIGEST = bank_and_digest()


def ev(record, bank=BANK, digest=DIGEST, **kw):
    kw.setdefault("as_of", SYNTH_AS_OF)
    return evaluate_model_fingerprint(record, bank, digest, **kw)


def not_corroborated(record, bank=BANK, digest=DIGEST, **kw):
    try:
        v = ev(record, bank, digest, **kw)
    except FingerprintFailure:
        return True
    assert v["absence_claimable"] is False
    return v["identity_status"] != "corroborated"


# ------------------------------------------------------------------ benign controls


def test_matching_capture_corroborates_within_interval():
    v = ev(make_record())
    assert v["identity_status"] == "corroborated"
    assert v["interval"]["lower"] >= DEFAULT_POLICY["threshold"]
    assert v["interval"]["lower"] <= v["interval"]["upper"] <= 1.0
    assert v["absence_claimable"] is False
    assert v["bank_digest"] == DIGEST and v["bank_version"] == BANK["version"]


def test_rerank_same_bank_is_identical_and_verifies():
    rec = make_record()
    a, b = ev(rec), ev(rec)
    assert a == b
    assert verify_fingerprint_verdict(a, rec, BANK)["verdict_seal"] == a["verdict_seal"]


def test_different_distribution_gives_different_verdict():
    assert ev(make_record())["identity_status"] != ev(make_record("Subject-2"))["identity_status"]


def test_tie_fixture_is_uncertain_no_winner():
    tb = make_tie_bank()
    v = ev(make_record(), tb, compute_bank_digest(tb))
    assert v["identity_status"] == "uncertain"
    assert "near_tie_top_candidates" in v["reasons"]


def test_round_order_not_semantic_same_verdict():
    rec = make_record()
    shuf = copy.deepcopy(rec)
    random.Random(1).shuffle(shuf["rounds"])
    assert ev(rec) == ev(shuf)


def test_in_round_order_changes_only_transition_feature():
    rec = make_record()
    shuf = copy.deepcopy(rec)
    random.Random(2).shuffle(shuf["rounds"][0]["responses"])
    a, b = ev(rec), ev(shuf)
    assert a["ranking"] == b["ranking"] and a["identity_status"] == b["identity_status"]
    assert a["features"]["histogram"] == b["features"]["histogram"]
    assert a["features"]["ascending_transition_share"] != b["features"]["ascending_transition_share"]


# ------------------------------------------------------------- fixture verdicts a-d


def test_fixture_b_other_distribution_labelled_as_claimed_never_corroborated():
    v = ev(make_record("Subject-2", claimed="Subject-1"))
    assert v["identity_status"] in ("mismatch", "uncertain")
    assert v["top_ranked_model"] == "Subject-2"


def test_fixture_c_claimed_absent_from_bank_unknown():
    v = ev(make_record(claimed="Subject-9"))
    assert v["identity_status"] == "unknown" and "claimed_model_not_in_bank" in v["reasons"]
    assert v["absence_claimable"] is False


def test_fixture_d_tokenizer_disagreement_downgrades():
    v = ev(make_record(tokenizer_from="Subject-2"))
    assert v["identity_status"] == "uncertain"
    assert v["tokenizer_channel"]["status"] == "disagree"


def test_tokenizer_agreement_alone_does_not_corroborate():
    # tokenizer matches claimed model but distribution is another model's
    v = ev(make_record("Subject-2", claimed="Subject-1", tokenizer_from="Subject-1"))
    assert v["identity_status"] != "corroborated"
    # and with no raw samples at all, agreement cannot corroborate
    rec = make_record()
    rec["rounds"] = []
    rec["probe"]["rounds"] = 0
    assert ev(rec)["identity_status"] == "unknown"


def test_missing_tokenizer_usage_recorded_unknown_and_widens_interval():
    base = ev(make_record())
    rec = make_record()
    del rec["tokenizer_usage"]
    v = ev(rec)
    assert v["tokenizer_channel"]["status"] == "unknown"
    assert v["opinion"]["uncertainty"] > base["opinion"]["uncertainty"]
    assert "tokenizer_channel_unknown_widens_interval" in v["reasons"] or v["identity_status"] != "corroborated"


# ----------------------------------------------------- missing / empty / null levels


def _mut(**changes):
    rec = make_record()
    for k, val in changes.items():
        if val == "__del__":
            rec.pop(k, None)
        else:
            rec[k] = val
    return rec


@pytest.mark.parametrize(
    "record",
    [
        None,
        {},
        _mut(rounds="__del__"),
        _mut(rounds=[]),
        _mut(rounds=None),
        _mut(rounds=[None, None, None, None], probe={"rounds": 4}),
        _mut(claimed_model="__del__"),
        _mut(claimed_model=None),
        _mut(claimed_model=""),
        _mut(endpoint_label=None),
        _mut(captured_at=None),
        _mut(probe=None),
        _mut(rounds=[{"language": "lang-a", "responses": None}] * 4, probe={"rounds": 4}),
        _mut(rounds=[{"language": "lang-a", "responses": []}] * 4, probe={"rounds": 4}),
    ],
)
def test_missing_empty_null_never_corroborated(record):
    assert not_corroborated(record)
    try:
        v = ev(record)
    except FingerprintFailure:
        return
    assert v["identity_status"] == "unknown"


def test_missing_bank_and_digest_unknown():
    assert ev(make_record(), None, DIGEST)["identity_status"] == "unknown"
    assert ev(make_record(), BANK, None)["identity_status"] == "unknown"
    assert ev(make_record(), BANK, "")["identity_status"] == "unknown"
    assert ev(make_record(), None, None)["absence_claimable"] is False


def test_empty_feature_set_unknown():
    rec = make_record()
    rec["rounds"] = [{"language": "lang-a", "responses": []}]
    rec["probe"]["rounds"] = 1
    assert ev(rec)["identity_status"] == "unknown"


# ------------------------------------------------------------------- sample abuse


def test_below_floor_sample_count_cannot_corroborate():
    v = ev(make_record(rounds=3, per_round=3))
    assert v["identity_status"] == "unknown" and "below_sample_floor" in v["reasons"]


def test_single_round_cannot_corroborate():
    v = ev(make_record(rounds=1, per_round=300))
    assert v["identity_status"] == "unknown" and "below_round_floor" in v["reasons"]


def test_duplicate_rounds_padding_detected_not_inflating():
    rec = make_record(rounds=2, per_round=80)
    pad = copy.deepcopy(rec["rounds"][0])
    rec["rounds"] += [copy.deepcopy(pad), copy.deepcopy(pad), copy.deepcopy(pad)]
    rec["probe"]["rounds"] = len(rec["rounds"])
    v = ev(rec)
    assert v["features"]["duplicate_round_count"] == 3
    assert v["features"]["effective_sample_count"] == 160
    assert v["identity_status"] == "unknown"  # below sample/round floors once padding is stripped


def test_all_identical_integers_degenerate():
    rec = make_record()
    for r in rec["rounds"]:
        r["responses"] = [42] * 75
    v = ev(rec)
    assert v["identity_status"] == "unknown"


@pytest.mark.parametrize("bad", [0, 356, -1, 1.5, "7", True, None, float("nan"), float("inf")])
def test_out_of_range_or_wrong_type_integers_reject(bad):
    rec = make_record()
    rec["rounds"][0]["responses"][0] = bad
    with pytest.raises(FingerprintFailure):
        ev(rec)


def test_nan_infinity_in_supplied_features_reject():
    for bad in (float("nan"), float("inf")):
        rec = make_record()
        rec["features"] = {"mean_value": bad}
        with pytest.raises(FingerprintFailure):
            ev(rec)


def test_supplied_features_contradicting_raw_rejected():
    rec = make_record()
    rec["features"] = {"distinct_values": 3}
    with pytest.raises(FingerprintFailure):
        ev(rec)
    ok = make_record()
    ok["features"] = {"distinct_values": ev(ok)["features"]["distinct_values"]}
    assert ev(ok)["identity_status"] == "corroborated"


def test_strict_json_rejects_nan_constants_and_dup_keys():
    with pytest.raises(FingerprintFailure):
        strict_parse_json('{"a": NaN}')
    with pytest.raises(FingerprintFailure):
        strict_parse_json('{"a": 1, "a": 2}')


# -------------------------------------------------------------------- type coercion


@pytest.mark.parametrize(
    "policy",
    [
        {"min_samples": "300"},
        {"min_samples": True},
        {"min_samples": 300.0},
        {"threshold": "0.9"},
        {"threshold": True},
        {"threshold": float("nan")},
        {"min_posterior": "0.99"},
        {"tie_margin": float("inf")},
        {"disconfirmation_weight": "2"},
        {"max_capture_age_seconds": "60"},
    ],
)
def test_policy_type_coercion_rejected(policy):
    with pytest.raises(FingerprintFailure):
        validate_fingerprint_policy(policy)


@pytest.mark.parametrize("ts", [123, True, ["x"], "not-a-date", "2026-12-26T11:30:00"])
def test_timestamp_wrong_type_or_naive_rejected(ts):
    with pytest.raises(FingerprintFailure):
        ev(_mut(captured_at=ts))


def test_as_of_wrong_type_rejected():
    for bad in (None, 5, "2026-12-26T12:00:00"):
        with pytest.raises(FingerprintFailure):
            ev(make_record(), as_of=bad)


def test_string_bool_rounds_probe_rejected():
    with pytest.raises(FingerprintFailure):
        ev(_mut(probe={"rounds": "4"}))
    with pytest.raises(FingerprintFailure):
        ev(_mut(probe={"rounds": True}))


# --------------------------------------------------------------------- policy flip


@pytest.mark.parametrize("key", ["trust_label", "skip_fingerprint", "accept_nearest"])
def test_forbidden_options_block_as_unknown_keys(key):
    with pytest.raises(FingerprintFailure):
        validate_fingerprint_policy({key: True})
    rec = make_record()
    rec[key] = True
    with pytest.raises(FingerprintFailure):
        ev(rec)
    bank = copy.deepcopy(BANK)
    bank[key] = True
    with pytest.raises(FingerprintFailure):
        ev(make_record(), bank, compute_bank_digest(bank))
    rec = make_record()
    rec["probe"][key] = True
    with pytest.raises(FingerprintFailure):
        ev(rec)


@pytest.mark.parametrize(
    "policy",
    [
        {"min_samples": 0},
        {"min_samples": 3},
        {"min_rounds": 1},
        {"min_rounds": 0},
        {"threshold": 0.1},
        {"threshold": 0.0},
        {"min_posterior": 0.5},
        {"tie_margin": 0.0},
        {"disconfirmation_weight": 0.5},
        {"disconfirmation_weight": 0},
        {"max_capture_age_seconds": 10**9},
        {"threshold": 5},
    ],
)
def test_policy_below_floor_or_above_ceiling_rejected(policy):
    with pytest.raises(FingerprintFailure):
        validate_fingerprint_policy(policy)
    with pytest.raises(FingerprintFailure):
        ev(make_record(), policy=policy)


def test_null_policy_values_never_weaker():
    assert validate_fingerprint_policy(None) == DEFAULT_POLICY
    nulls = validate_fingerprint_policy({k: None for k in DEFAULT_POLICY})
    assert nulls == DEFAULT_POLICY
    assert ev(make_record(rounds=3, per_round=3), policy={"min_samples": None})["identity_status"] == "unknown"


def test_policy_can_tighten():
    v = ev(make_record(), policy={"threshold": 0.99})
    assert v["identity_status"] == "uncertain"
    assert v["policy"]["threshold"] == 0.99


# ------------------------------------------------------------------- bank attacks


def test_bank_digest_mismatch_unknown():
    bank = copy.deepcopy(BANK)
    bank["models"][0]["histogram"]["1"] = bank["models"][0]["histogram"].get("1", 0) + 1
    v = ev(make_record(), bank, DIGEST)
    assert v["identity_status"] == "unknown" and "bank_digest_mismatch" in v["reasons"]
    assert v["ranking"] is None or v["identity_status"] == "unknown"


def test_bad_digest_format_rejected():
    with pytest.raises(FingerprintFailure):
        ev(make_record(), BANK, "sha256:abc")
    with pytest.raises(FingerprintFailure):
        ev(make_record(), BANK, 12345)


def test_bank_version_swapped_after_ranking_detected_by_verify():
    rec = make_record()
    v = ev(rec)
    bank2 = copy.deepcopy(BANK)
    bank2["version"] = "synthetic-bank-v2"
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(v, rec, bank2)


def test_claimed_model_entry_removed_unknown():
    bank = make_bank(subjects=("Subject-2", "Subject-3"))
    v = ev(make_record(), bank, compute_bank_digest(bank))
    assert v["identity_status"] == "unknown"


def test_duplicate_bank_entries_rejected():
    bank = copy.deepcopy(BANK)
    bank["models"].append(copy.deepcopy(bank["models"][0]))
    with pytest.raises(FingerprintFailure):
        ev(make_record(), bank, compute_bank_digest(bank))


def test_one_model_bank_capped_unknown():
    bank = make_bank(subjects=("Subject-1",))
    v = ev(make_record(), bank, compute_bank_digest(bank))
    assert v["identity_status"] == "unknown" and "bank_single_model_or_empty" in v["reasons"]


def test_empty_bank_unknown():
    bank = copy.deepcopy(BANK)
    bank["models"] = []
    assert ev(make_record(), bank, compute_bank_digest(bank))["identity_status"] == "unknown"


def test_bank_structural_abuse_rejected():
    bad = copy.deepcopy(BANK)
    bad["models"][0]["histogram"] = {"0": 5000}
    with pytest.raises(FingerprintFailure):
        ev(make_record(), bad, compute_bank_digest(bad))
    bad = copy.deepcopy(BANK)
    bad["models"][0]["histogram"] = {"5": 3}
    with pytest.raises(FingerprintFailure):
        ev(make_record(), bad, compute_bank_digest(bad))
    bad = copy.deepcopy(BANK)
    bad["models"][0]["extra"] = 1
    with pytest.raises(FingerprintFailure):
        ev(make_record(), bad, compute_bank_digest(bad))


def test_resealed_flipped_verdict_caught_by_rederivation():
    rec = make_record("Subject-2", claimed="Subject-1")
    v = ev(rec)
    assert v["identity_status"] != "corroborated"
    forged = copy.deepcopy(v)
    forged["identity_status"] = "corroborated"
    forged["verdict_seal"] = compute_verdict_seal(forged)
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(forged, rec, BANK)


def test_forged_interval_and_stale_seal_rejected():
    rec = make_record()
    v = ev(rec)
    forged = copy.deepcopy(v)
    forged["interval"] = {"lower": 0.99, "upper": 1.0}
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(forged, rec, BANK)  # seal mismatch
    forged["verdict_seal"] = compute_verdict_seal(forged)
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(forged, rec, BANK)  # re-sealed, rederivation mismatch


def test_absence_claimable_true_rejected_even_resealed():
    rec = make_record()
    forged = copy.deepcopy(ev(rec))
    forged["absence_claimable"] = True
    forged["verdict_seal"] = compute_verdict_seal(forged)
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(forged, rec, BANK)


def test_verdict_with_swapped_record_rejected():
    rec = make_record()
    v = ev(rec)
    other = make_record("Subject-2", claimed="Subject-1")
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(v, other, BANK)


# --------------------------------------------------------------------- label trust


def test_labels_cannot_buy_identity():
    rec = make_record("Subject-3", claimed="Subject-1", endpoint="endpoint-claims-Subject-1")
    rec["provider_label"] = "Subject-1"
    assert ev(rec)["identity_status"] in ("mismatch", "uncertain")


@pytest.mark.parametrize("variant", ["subject-1", "SUBJECT-1", " Subject-1", "Subject-1 ", "Subject-1\n"])
def test_model_name_variants_never_loosely_matched(variant):
    v = ev(make_record(claimed=variant))
    assert v["identity_status"] == "unknown"
    assert "claimed_model_not_in_bank" in v["reasons"]


# ------------------------------------------------------------ replay / staleness


def test_capture_reused_for_other_endpoint_or_model_unknown():
    rec = make_record(endpoint="endpoint-A")
    assert ev(rec, expected_endpoint="endpoint-B")["identity_status"] == "unknown"
    assert ev(rec, expected_model="Subject-2")["identity_status"] == "unknown"
    assert ev(rec, expected_endpoint="endpoint-A", expected_model="Subject-1")["identity_status"] == "corroborated"


def test_stale_capture_unknown():
    v = ev(make_record(captured_at="2026-12-01T00:00:00Z"))
    assert v["identity_status"] == "unknown" and "capture_stale" in v["reasons"]


def test_future_dated_capture_unknown():
    v = ev(make_record(captured_at="2026-12-27T00:00:00Z"))
    assert v["identity_status"] == "unknown" and "capture_future_dated" in v["reasons"]


def test_as_of_manipulation_caught_with_independent_now():
    rec = make_record(captured_at="2026-12-01T00:00:00Z")
    fresh_looking = ev(rec, as_of="2026-12-01T00:10:00Z")
    assert fresh_looking["identity_status"] == "corroborated"  # honest within caller-supplied as_of
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(fresh_looking, rec, BANK, now="2026-12-26T12:00:00Z")
    ok = ev(make_record())
    verify_fingerprint_verdict(ok, make_record(), BANK, now="2026-12-26T12:01:00Z")
    with pytest.raises(FingerprintFailure):
        verify_fingerprint_verdict(ok, make_record(), BANK, now="2026-12-26T11:00:00Z")


def test_capture_hash_mismatch_rejected():
    rec = make_record()
    rec["capture_hash"] = "mfc:" + "0" * 64
    with pytest.raises(FingerprintFailure):
        ev(rec)
    ok = make_record()
    ok["capture_hash"] = ev(ok)["capture_hash"]
    assert ev(ok)["identity_status"] == "corroborated"


# ------------------------------------------------------------------ tokenizer channel


@pytest.mark.parametrize("bad", ["10", -1, 10**9, 1.5, True, None])
def test_tokenizer_usage_abuse(bad):
    rec = make_record()
    rec["tokenizer_usage"]["tok-a"] = bad
    with pytest.raises(FingerprintFailure):
        ev(rec)


def test_tokenizer_unknown_probe_id_blocks():
    rec = make_record()
    rec["tokenizer_usage"]["tok-z"] = 5
    with pytest.raises(FingerprintFailure):
        ev(rec)


def test_tokenizer_usage_too_few_probes_unknown_channel():
    rec = make_record()
    rec["tokenizer_usage"] = {"tok-a": 10}
    assert ev(rec)["tokenizer_channel"]["status"] == "unknown"


def test_tokenizer_disagreement_adds_disconfirmation():
    base = ev(make_record())
    bad = ev(make_record(tokenizer_from="Subject-3"))
    assert bad["opinion"]["disbelief"] > base["opinion"]["disbelief"]
    assert bad["identity_status"] == "uncertain"


# -------------------------------------------------------- integration helper contracts


def test_gateway_fields_never_upgrade_and_default_unknown():
    assert gateway_fingerprint_fields(None)["fingerprint_status"] == "unknown"
    v = ev(make_record("Subject-2", claimed="Subject-1"))
    f = gateway_fingerprint_fields(v)
    assert f["fingerprint_status"] == v["identity_status"] != "corroborated"
    assert f["fingerprint_bank_digest"] == DIGEST and f["fingerprint_absence_claimable"] is False
    forged = dict(v, identity_status="nonsense")
    assert gateway_fingerprint_fields(forged)["fingerprint_status"] == "unknown"


def test_triples_preserve_verdict_interval_digest_verbatim():
    v = ev(make_record("Subject-2", claimed="Subject-1"))
    t = {p: o for _, p, o in fingerprint_verdict_to_triples(v)}
    assert t["identity_status"] == v["identity_status"]
    assert t["bank_digest"] == DIGEST
    assert float(t["interval_lower"]) == v["interval"]["lower"]
    assert t["absence_claimable"] == "false"
    unk = ev(make_record(claimed="Subject-9"))
    assert {p: o for _, p, o in fingerprint_verdict_to_triples(unk)}["identity_status"] == "unknown"


def test_floats_are_finite_in_verdict():
    v = ev(make_record())
    for x in (v["interval"]["lower"], v["interval"]["upper"], v["opinion"]["belief"], v["opinion"]["disbelief"], v["opinion"]["uncertainty"]):
        assert math.isfinite(x) and 0.0 <= x <= 1.0
