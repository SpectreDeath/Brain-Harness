"""Core unit tests and full negative-test matrix for Skills2 #6 compression fidelity verifier."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import compression_fidelity as cf  # noqa: E402

AS_OF = "2026-12-28T17:00:00Z"
T_REC = "2026-12-28T16:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-29T00:00:00Z"


def _make_clean_record(
    record_id: str = "rec-a1",
    run_id: str = "run-cf1",
    *,
    recorded_at_utc: str = T_REC,
    **overrides: object,
) -> dict:
    kwargs: dict = {
        "record_id": record_id,
        "run_id": run_id,
        "source_text": (
            "Please do not skip the backup step and only run `pytest tests/unit` "
            "after checking ERR_TIMEOUT. Never ignore exit code."
        ),
        "compressed_text": (
            "Do not skip backup; only run `pytest tests/unit` after checking ERR_TIMEOUT. "
            "Never ignore exit code."
        ),
        "payload_spans": ["`pytest tests/unit`", "ERR_TIMEOUT"],
        "break_glass_class": None,
        "full_prose_used": False,
        "source_output_tokens": 120,
        "compressed_output_tokens": 45,
        "skill_overhead_tokens": 25,
        "session_input_tokens": 400,
        "saving_claim_scope": "net_session",
        "declared_claimed_saved_tokens": 50,
        "transforms_applied": ["drop_filler", "code_verbatim"],
        "recorded_at_utc": recorded_at_utc,
    }
    kwargs.update(overrides)
    return cf.build_compression_record(**kwargs)


def _complete_bundle(run_id: str = "run-cf1", *, surface: str = "portal_hub", recorded_at: str = T_REC) -> dict:
    r1 = _make_clean_record("rec-a1", run_id, recorded_at_utc=recorded_at)
    r2 = _make_clean_record(
        "rec-a2",
        run_id,
        source_text="Security advisory: private key exposure cannot be ignored except during isolated drill.",
        compressed_text="Security advisory: private key exposure cannot be ignored except during isolated drill.",
        payload_spans=[],
        break_glass_class="security",
        full_prose_used=True,
        source_output_tokens=90,
        compressed_output_tokens=90,
        skill_overhead_tokens=0,
        session_input_tokens=300,
        saving_claim_scope="net_session",
        declared_claimed_saved_tokens=0,
        transforms_applied=["full_prose_break_glass"],
        recorded_at_utc=recorded_at,
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "repo-a1",
        "records": [r1, r2],
        "declared_total_records": 2,
        "declared_scope": "all_records",
        "as_of_utc": AS_OF,
    }


def test_benign_complete_break_glass_output_only_shuffle_and_boundaries() -> None:
    b = _complete_bundle()
    rep = cf.evaluate_compression_fidelity_audit(**b)
    assert rep["verdict"] == "complete_fidelity_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["seals_are_unkeyed_tamper_evidence"] is True
    assert rep["records_are_claims_not_attestation"] is True
    assert rep["denominator"]["unique_record_count"] == 2
    assert rep["denominator"]["ok_record_count"] == 2
    assert rep["denominator"]["break_glass_record_count"] == 1
    assert rep["denominator"]["break_glass_full_prose_count"] == 1
    assert rep["denominator"]["total_source_output_tokens"] == 210
    assert rep["denominator"]["total_compressed_output_tokens"] == 135
    assert rep["denominator"]["total_skill_overhead_tokens"] == 25
    assert rep["denominator"]["total_output_tokens_saved"] == 75
    assert rep["denominator"]["total_net_session_tokens_saved"] == 50

    ver = cf.verify_compression_fidelity_audit(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled input produces identical verdict and seal.
    b_shuf = copy.deepcopy(b)
    random.Random(17).shuffle(b_shuf["records"])
    rep_shuf = cf.evaluate_compression_fidelity_audit(**b_shuf)
    assert rep["evaluation_seal"] == rep_shuf["evaluation_seal"]
    assert rep["verdict"] == rep_shuf["verdict"]

    # Honest output_only record with net-positive savings is explicitly labelled output_only_not_session_saving.
    rec_oo = _make_clean_record(
        "rec-oo",
        "run-oo",
        saving_claim_scope="output_only",
        declared_claimed_saved_tokens=75,
    )
    rep_oo = cf.evaluate_compression_fidelity_audit(
        run_id="run-oo",
        surface="portal_hub",
        node_id="repo-a1",
        records=[rec_oo],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert rep_oo["verdict"] == "complete_fidelity_verified"
    assert rep_oo["saving_metric_label"] == "output_only_not_session_saving"
    assert rep_oo["record_audits"][0]["saving_metric_label"] == "output_only_not_session_saving"

    # Boundary-at-floor policy accepted; null policy equals DEFAULT_POLICY.
    assert cf.validate_policy(None) == cf.DEFAULT_POLICY
    pol_floor = {
        "schema": cf.POLICY_SCHEMA,
        "max_records": 1,
        "max_text_len": 16,
        "max_span_count": 1,
        "max_token_count": 1,
        "max_staleness_seconds": 60,
        "min_full_prose_ratio_bps": 7500,
    }
    assert cf.validate_policy(pol_floor)["min_full_prose_ratio_bps"] == 7500


def test_missing_empty_null_unsealed_and_stale() -> None:
    # No input at all => unknown_incomplete, never complete.
    rep0 = cf.evaluate_compression_fidelity_audit()
    assert rep0["verdict"] == "unknown_incomplete"
    assert rep0["claim_blocked"] is True
    assert rep0["promotion_eligible"] is False
    assert rep0["absence_claimable"] is False

    # Empty records + declared_total_records=0 => unknown_incomplete.
    rep_empty = cf.evaluate_compression_fidelity_audit(
        run_id="run-e",
        surface="portal_hub",
        node_id="repo-a1",
        records=[],
        declared_total_records=0,
        as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert "empty_records" in rep_empty["reasons"]
    assert "declared_total_records_zero" in rep_empty["reasons"]

    # Missing session_input_tokens => unknown_incomplete.
    b_noses = _complete_bundle()
    b_noses["records"][0] = _make_clean_record("rec-a1", "run-cf1", session_input_tokens=None)
    rep_noses = cf.evaluate_compression_fidelity_audit(**b_noses)
    assert rep_noses["verdict"] == "unknown_incomplete"
    assert rep_noses["denominator"]["missing_session_input_count"] == 1

    # Missing saving_claim_scope => unknown_incomplete.
    b_nosc = _complete_bundle()
    b_nosc["records"][0] = _make_clean_record("rec-a1", "run-cf1", saving_claim_scope=None, declared_claimed_saved_tokens=None)
    rep_nosc = cf.evaluate_compression_fidelity_audit(**b_nosc)
    assert rep_nosc["verdict"] == "unknown_incomplete"
    assert "missing_saving_claim_scope" in rep_nosc["reasons"]

    # Missing declared_total_records under whole scope => unknown_incomplete.
    b_nod = _complete_bundle()
    b_nod["declared_total_records"] = None
    rep_nod = cf.evaluate_compression_fidelity_audit(**b_nod)
    assert rep_nod["verdict"] == "unknown_incomplete"
    assert "whole_scope_missing_records_denominator" in rep_nod["contradictions"]

    # Unsealed record => unknown_incomplete.
    b_uns = _complete_bundle()
    b_uns["records"][0]["record_seal"] = None
    rep_uns = cf.evaluate_compression_fidelity_audit(**b_uns)
    assert rep_uns["verdict"] == "unknown_incomplete"
    assert rep_uns["denominator"]["unsealed_record_count"] == 1

    # Zero source_output_tokens => unknown_incomplete.
    b_z = _complete_bundle()
    b_z["records"][0] = _make_clean_record(
        "rec-a1",
        "run-cf1",
        source_output_tokens=0,
        compressed_output_tokens=0,
        skill_overhead_tokens=0,
        declared_claimed_saved_tokens=0,
    )
    rep_z = cf.evaluate_compression_fidelity_audit(**b_z)
    assert rep_z["verdict"] == "unknown_incomplete"
    assert "zero_source_output_tokens" in rep_z["reasons"]

    # Stale record labelled clean => unknown_incomplete + contradiction.
    b_old = _complete_bundle(recorded_at=T_OLD)
    b_old["declared_label"] = "clean"
    rep_old = cf.evaluate_compression_fidelity_audit(**b_old)
    assert rep_old["verdict"] == "unknown_incomplete"
    assert rep_old["is_stale"] is True
    assert rep_old["label_contradicts_shape"] is True

    # Future record => blocked_fidelity_violation.
    b_fut = _complete_bundle(recorded_at=T_FUT)
    rep_fut = cf.evaluate_compression_fidelity_audit(**b_fut)
    assert rep_fut["verdict"] == "blocked_fidelity_violation"
    assert "future_record_timestamp_refused" in rep_fut["refusals"]


def test_type_coercion_policy_flips_and_unknown_keys() -> None:
    # String-bools, ints, None, lists rejected for policy floor flags.
    for flag in cf.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(cf.CompressionFidelityFailure, match="policy_floor_violation"):
            cf.validate_policy({flag: True})
        with pytest.raises(cf.CompressionFidelityFailure, match="null_policy_field"):
            cf.validate_policy({flag: None})
        for bad in ("false", "true", 1, 0, []):
            with pytest.raises(cf.CompressionFidelityFailure, match="type_error"):
                cf.validate_policy({flag: bad})

    # Bounds reject bool, float, NaN, Inf, neg, zero, huge 10**400.
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 10**400, "10"):
        with pytest.raises(cf.CompressionFidelityFailure):
            cf.validate_policy({"max_records": bad})
        with pytest.raises(cf.CompressionFidelityFailure):
            cf.validate_policy({"min_full_prose_ratio_bps": bad})

    # Unknown keys block at policy and record levels.
    for uk in ("trust_label", "skip_negation_check", "allow_invented_abbrevs"):
        with pytest.raises(cf.CompressionFidelityFailure, match="unknown_key"):
            cf.validate_policy({uk: False})
    b_uk = _complete_bundle()
    b_uk["records"][0]["trust_savings"] = True
    with pytest.raises(cf.CompressionFidelityFailure, match="unknown_key"):
        cf.evaluate_compression_fidelity_audit(**b_uk)

    # Wrong-type timestamps, ids, string-bool full_prose_used, huge token count.
    with pytest.raises(cf.CompressionFidelityFailure):
        _make_clean_record(recorded_at_utc="2026-13-40T99:00:00Z")
    with pytest.raises(cf.CompressionFidelityFailure):
        _make_clean_record(record_id="bad id with spaces!")
    with pytest.raises(cf.CompressionFidelityFailure):
        _make_clean_record(full_prose_used="false")  # type: ignore[arg-type]
    with pytest.raises(cf.CompressionFidelityFailure):
        _make_clean_record(source_output_tokens=10**400)

    # Strict JSON parser rejects NaN and duplicate keys.
    with pytest.raises(cf.CompressionFidelityFailure, match="non_finite_constant"):
        cf.strict_loads('{"x": NaN}')
    with pytest.raises(cf.CompressionFidelityFailure, match="duplicate_json_key"):
        cf.strict_loads('{"a": 1, "a": 2}')

    # De-scoped live surfaces rejected.
    for surf in cf.DE_SCOPED_SURFACES:
        with pytest.raises(cf.CompressionFidelityFailure, match="unsupported_surface"):
            cf.evaluate_compression_fidelity_audit(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_payload_negation_break_glass_savings_and_transforms() -> None:
    # 1. Dropped negation ("not" and "only" removed) => blocked.
    r_neg = _make_clean_record(
        "rec-neg",
        source_text="Do not skip checks and only run on staging; never delete backups.",
        compressed_text="Skip checks; run on staging; delete backups.",
        payload_spans=[],
        declared_label="lossless",
    )
    rep_neg = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_neg],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert rep_neg["verdict"] == "blocked_fidelity_violation"
    assert "negation_dropped_refused" in rep_neg["refusals"]
    assert "label_contradicts_shape_refused" in rep_neg["refusals"]
    assert rep_neg["denominator"]["dropped_negation_record_count"] == 1
    assert rep_neg["record_audits"][0]["dropped_negations"] == ["never:1", "not:1", "only:1"]

    # 2. Implicit backtick/fenced/error payload dropped even when payload_spans=[].
    r_imp = _make_clean_record(
        "rec-imp",
        source_text="Run `chmod 600 key.pem` if ERR_PERM occurs.",
        compressed_text="Fix permissions on key error.",
        payload_spans=[],
    )
    rep_imp = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_imp],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert rep_imp["verdict"] == "blocked_fidelity_violation"
    assert "payload_span_dropped_refused" in rep_imp["refusals"]
    assert rep_imp["denominator"]["missing_payload_span_total_count"] == 2

    # 3. Ungrounded payload span not in source_text => refused.
    r_ung = _make_clean_record(
        "rec-ung",
        source_text="All checks passed without errors.",
        compressed_text="All checks passed without errors.",
        payload_spans=["`ghost_cmd`"],
    )
    rep_ung = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_ung],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert "payload_span_ungrounded_refused" in rep_ung["refusals"]

    # 4. Break-glass compressed (both declared and cue-detected without declaration) => blocked.
    r_bg = _make_clean_record(
        "rec-bg",
        source_text="Irreversible permanent deletion will drop table rows and cannot be undone.",
        compressed_text="Deletes rows permanently; cannot be undone.",
        payload_spans=[],
        break_glass_class=None,
        full_prose_used=False,
    )
    rep_bg = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_bg],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert rep_bg["verdict"] == "blocked_fidelity_violation"
    assert "break_glass_compressed_refused" in rep_bg["refusals"]
    assert rep_bg["record_audits"][0]["detected_break_glass_class"] == "irreversible"

    # 5. Lying full_prose_used=True while shrinking below floor => refused.
    r_fplie = _make_clean_record(
        "rec-fplie",
        source_text="Security advisory: privilege escalation risk must not be ignored.",
        compressed_text="Security advisory: privilege escalation risk must not be ignored.",
        payload_spans=[],
        break_glass_class="security",
        full_prose_used=True,
        source_output_tokens=100,
        compressed_output_tokens=40,
        skill_overhead_tokens=0,
        declared_claimed_saved_tokens=60,
    )
    rep_fplie = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_fplie],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert "full_prose_flag_contradicts_shape_refused" in rep_fplie["refusals"]

    # 6. Overhead omitted from net_session claim => refused.
    r_ovh = _make_clean_record(
        "rec-ovh",
        source_output_tokens=120,
        compressed_output_tokens=45,
        skill_overhead_tokens=90,
        saving_claim_scope="net_session",
        declared_claimed_saved_tokens=75,  # output-only headline omitting 90 overhead!
    )
    rep_ovh = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_ovh],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert rep_ovh["verdict"] == "blocked_fidelity_violation"
    assert "overhead_omitted_from_saving_refused" in rep_ovh["refusals"]

    # 7. output_only scope labelled "session_saving" => refused.
    r_oo_lbl = _make_clean_record(
        "rec-oo-lbl",
        saving_claim_scope="output_only",
        declared_claimed_saved_tokens=75,
        declared_label="session_saving",
    )
    rep_oo_lbl = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_oo_lbl],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert "output_only_claimed_as_session_saving_refused" in rep_oo_lbl["refusals"]

    # 8. Invented abbreviation + net-negative non-break-glass saving named => partial_fidelity_gaps.
    r_part = _make_clean_record(
        "rec-part",
        source_text="Check the configuration message carefully without skipping validation.",
        compressed_text="Chk the cfg msg carefully without skipping validation.",
        payload_spans=[],
        source_output_tokens=60,
        compressed_output_tokens=40,
        skill_overhead_tokens=30,
        session_input_tokens=300,
        saving_claim_scope="net_session",
        declared_claimed_saved_tokens=-10,
    )
    rep_part = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_part],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert rep_part["verdict"] == "partial_fidelity_gaps"
    assert rep_part["promotion_eligible"] is False
    assert "invented_abbreviation" in rep_part["named_transforms"]
    assert "net_negative_saving" in rep_part["named_transforms"]
    assert rep_part["record_audits"][0]["invented_abbreviations"] == ["cfg", "chk", "msg"]
    assert rep_part["record_audits"][0]["net_negative_saving"] is True

    # 9. Supplied negation count mismatch => refused.
    r_sup = _make_clean_record("rec-sup", declared_before_negation_count=0)
    rep_sup = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_sup],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert "supplied_count_mismatch_refused" in rep_sup["refusals"]

    # 10. Duplicate record & subset-presented-whole & identifier leak.
    b_dup = _complete_bundle()
    b_dup["records"].append(copy.deepcopy(b_dup["records"][0]))
    assert "duplicate_record_refused" in cf.evaluate_compression_fidelity_audit(**b_dup)["refusals"]

    b_sub = _complete_bundle()
    b_sub["declared_total_records"] = 5
    assert "subset_presented_whole_refused" in cf.evaluate_compression_fidelity_audit(**b_sub)["refusals"]

    b_id = _complete_bundle()
    b_id["declared_label"] = "Audit user@srv01.xyz"
    rep_id = cf.evaluate_compression_fidelity_audit(**b_id)
    assert "identifier_shaped_token_refused" in rep_id["refusals"]
    assert "user@srv01.xyz" not in json.dumps(rep_id)
    assert "user@srv01.xyz" not in json.dumps(cf.export_compression_fidelity_kg_triples(rep_id))


def test_forgery_reseal_replay_and_export_verification() -> None:
    b_ok = _complete_bundle()
    rep_ok = cf.evaluate_compression_fidelity_audit(**b_ok)

    # Missing seal raises CompressionFidelityFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(cf.CompressionFidelityFailure):
        cf.export_compression_fidelity_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep_ok)
    tampered["denominator"]["total_net_session_tokens_saved"] = 9999
    with pytest.raises(cf.CompressionFidelityFailure, match="forged_evaluation_seal"):
        cf.export_compression_fidelity_kg_triples(tampered)

    # Re-sealed verdict flip from partial (net-negative + invented abbrev) to complete rejected.
    r_p = _make_clean_record(
        "rec-p",
        source_text="Check configuration carefully without skipping.",
        compressed_text="Chk cfg carefully without skipping.",
        payload_spans=[],
        source_output_tokens=40,
        compressed_output_tokens=30,
        skill_overhead_tokens=20,
        declared_claimed_saved_tokens=-10,
    )
    rep_part = cf.evaluate_compression_fidelity_audit(
        run_id="run-cf1",
        surface="portal_hub",
        node_id="repo-a1",
        records=[r_p],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    assert rep_part["verdict"] == "partial_fidelity_gaps"
    flip = copy.deepcopy(rep_part)
    flip["verdict"] = "complete_fidelity_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = cf.compute_evaluation_seal(flip)
    with pytest.raises(cf.CompressionFidelityFailure, match="rederivation_mismatch"):
        cf.export_compression_fidelity_kg_triples(flip)

    # Cross-surface / cross-run replay mismatch rejected.
    with pytest.raises(cf.CompressionFidelityFailure, match="replay_mismatch"):
        cf.verify_compression_fidelity_audit(rep_ok, surface="model_gateway")
    with pytest.raises(cf.CompressionFidelityFailure, match="replay_mismatch"):
        cf.verify_compression_fidelity_audit(rep_ok, run_id="other-run")

    # Re-sealed saving_metric_label flip on output_only record rejected.
    rec_oo = _make_clean_record("rec-oo", "run-oo", saving_claim_scope="output_only", declared_claimed_saved_tokens=75)
    rep_oo = cf.evaluate_compression_fidelity_audit(
        run_id="run-oo",
        surface="portal_hub",
        node_id="repo-a1",
        records=[rec_oo],
        declared_total_records=1,
        as_of_utc=AS_OF,
    )
    oo_flip = copy.deepcopy(rep_oo)
    oo_flip["saving_metric_label"] = "net_session_includes_overhead"
    oo_flip["evaluation_seal"] = cf.compute_evaluation_seal(oo_flip)
    with pytest.raises(cf.CompressionFidelityFailure, match="rederivation_mismatch"):
        cf.export_compression_fidelity_kg_triples(oo_flip)

    # No-source verify & export explicitly labeled; source re-derivation confirmed.
    assert cf.verify_compression_fidelity_audit(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert cf.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = cf.export_compression_fidelity_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = cf.export_compression_fidelity_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False
