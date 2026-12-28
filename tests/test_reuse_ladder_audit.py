"""Core unit tests and full negative-test matrix for Skills2 #3 reuse ladder audit."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import reuse_ladder_audit as rla  # noqa: E402

AS_OF = "2026-12-28T16:15:00Z"
T_REC = "2026-12-28T15:45:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUTURE = "2027-02-01T00:00:00Z"
T_DUE_PAST = "2026-12-28T16:00:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"rla:{tag}".encode("utf-8")).hexdigest()


def _std_refs_stdlib() -> list[dict]:
    return [
        {"rung": "need_eliminated", "ref_name": "issue_spec_req", "outcome": "insufficient"},
        {"rung": "existing_codebase_reuse", "ref_name": "compose_helpers", "outcome": "not_found"},
        {"rung": "stdlib_reuse", "ref_name": "hashlib.sha256", "outcome": "reused"},
    ]


def _complete_bundle(run_id: str = "run-l1", *, surface: str = "portal_hub", recorded_at: str = T_REC) -> dict:
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "repo-a1",
        "changes": [
            rla.build_change_record(
                change_id="ch-1",
                run_id=run_id,
                target_component="digest_helper",
                ladder_rung="stdlib_reuse",
                searched_rungs=["need_eliminated", "existing_codebase_reuse"],
                evidence_refs=_std_refs_stdlib(),
                evidence_digest=_dig(f"{run_id}:ch1"),
                creates_new_abstraction=False,
                implementation_count=0,
                adds_new_dependency=False,
                lines_added=4,
                cuts_non_cuttable=False,
                recorded_at_utc=recorded_at,
            )
        ],
        "shortcuts": [
            rla.build_shortcut_record(
                shortcut_id="sh-1",
                run_id=run_id,
                change_id="ch-1",
                description="Linear scan over bounded offline manifest records.",
                ceiling_metric="record_count",
                ceiling_value=1000,
                current_value=120,
                upgrade_trigger="Replace linear scan with indexed dict lookup at 1000 records.",
                review_due_utc=T_FUTURE,
                evidence_digest=_dig(f"{run_id}:sh1"),
                recorded_at_utc=recorded_at,
            )
        ],
        "skipped_items": [
            rla.build_skipped_item_record(
                skipped_id="sk-1",
                run_id=run_id,
                change_id="ch-1",
                item_category="caching",
                item_label="In-memory LRU digest cache",
                reason="Offline batch runs execute once over small manifests.",
                add_when="Add LRU cache when repeated lookups exceed 500 per run.",
                recorded_at_utc=recorded_at,
            )
        ],
        "declared_total_changes": 1,
        "declared_scope": "all_changes",
        "as_of_utc": AS_OF,
    }


def _min_new_refs() -> list[dict]:
    return [
        {"rung": "need_eliminated", "ref_name": "issue_spec_req", "outcome": "insufficient"},
        {"rung": "existing_codebase_reuse", "ref_name": "compose_helpers", "outcome": "not_found"},
        {"rung": "stdlib_reuse", "ref_name": "python_stdlib", "outcome": "insufficient"},
        {"rung": "platform_reuse", "ref_name": "os_platform_api", "outcome": "not_found"},
        {"rung": "installed_dep_reuse", "ref_name": "installed_pkgs", "outcome": "not_found"},
        {"rung": "one_line_change", "ref_name": "inline_patch", "outcome": "insufficient"},
        {"rung": "minimum_new_code", "ref_name": "minimal_adapter", "outcome": "reused"},
    ]


def test_benign_complete_shuffle_and_policy_floors() -> None:
    b = _complete_bundle()
    rep = rla.evaluate_reuse_ladder(**b)
    assert rep["verdict"] == "complete_minimal_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["minimal_verified_change_count"] == 1
    assert rep["denominator"]["active_shortcut_count"] == 1
    assert rep["denominator"]["expired_shortcut_count"] == 0
    assert rep["denominator"]["skipped_item_count"] == 1

    ver = rla.verify_reuse_ladder(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled multi-change input produces identical seal.
    bm = _complete_bundle()
    bm["changes"].append(
        rla.build_change_record(
            change_id="ch-2", run_id="run-l1", target_component="adapter_layer",
            ladder_rung="minimum_new_code",
            searched_rungs=list(rla.LADDER_RUNGS[:-1]),
            evidence_refs=_min_new_refs(),
            evidence_digest=_dig("run-l1:ch2"),
            creates_new_abstraction=True, implementation_count=2,
            adds_new_dependency=False, lines_added=18, cuts_non_cuttable=False,
            recorded_at_utc=T_REC,
        )
    )
    bm["declared_total_changes"] = 2
    r1 = rla.evaluate_reuse_ladder(**bm)
    assert r1["verdict"] == "complete_minimal_verified"
    b_shuf = copy.deepcopy(bm)
    random.Random(11).shuffle(b_shuf["changes"])
    r2 = rla.evaluate_reuse_ladder(**b_shuf)
    assert r1["evaluation_seal"] == r2["evaluation_seal"]

    # Boundary policy floors accepted; null policy resolves to DEFAULT_POLICY.
    pol_min = {
        "schema": rla.POLICY_SCHEMA,
        "max_changes": 1,
        "max_shortcuts": 1,
        "max_skipped_items": 1,
        "max_record_age_seconds": 60,
        "min_text_len": 8,
        "min_abstraction_impls": 2,
    }
    assert rla.validate_policy(pol_min)["min_abstraction_impls"] == 2
    assert rla.validate_policy(None) == rla.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = rla.evaluate_reuse_ladder()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["promotion_eligible"] is False
    assert rep_none["absence_claimable"] is False

    rep_empty = rla.evaluate_reuse_ladder(
        run_id="r-e", surface="portal_hub", node_id="n1",
        changes=[], shortcuts=[], skipped_items=[],
        declared_total_changes=None, as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"

    # Unsealed change => unknown_incomplete.
    b_u = _complete_bundle()
    b_u["changes"][0]["change_seal"] = None
    rep_u = rla.evaluate_reuse_ladder(**b_u)
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale records labelled minimal => unknown_incomplete + contradiction.
    b_old = _complete_bundle(recorded_at=T_OLD)
    b_old["declared_label"] = "minimal"
    rep_st = rla.evaluate_reuse_ladder(**b_old)
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True

    # Shortcut missing current_value => unknown_incomplete.
    b_su = _complete_bundle()
    b_su["shortcuts"][0] = rla.build_shortcut_record(
        shortcut_id="sh-1", run_id="run-l1", change_id="ch-1",
        description="Linear scan over bounded offline manifest records.",
        ceiling_metric="record_count", ceiling_value=1000, current_value=None,
        upgrade_trigger="Replace linear scan with indexed dict lookup at 1000 records.",
        review_due_utc=T_FUTURE, evidence_digest=_dig("sh-unk"), recorded_at_utc=T_REC,
    )
    assert rla.evaluate_reuse_ladder(**b_su)["verdict"] == "unknown_incomplete"


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(rla.ReuseLadderFailure):
            rla.validate_policy({"allow_cut_non_cuttable": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 513, 10**400, "10"):
        with pytest.raises(rla.ReuseLadderFailure):
            rla.validate_policy({"max_changes": bad})
    for bad in (True, False, 0, 1, 101, 10**400, 2.0, math.nan):
        with pytest.raises(rla.ReuseLadderFailure):
            rla.validate_policy({"min_abstraction_impls": bad})
    for flag in rla.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(rla.ReuseLadderFailure, match="policy_floor_violation"):
            rla.validate_policy({flag: True})
        with pytest.raises(rla.ReuseLadderFailure, match="null_policy_field"):
            rla.validate_policy({flag: None})
    for uk in ("trust_all", "skip_ladder", "allow_frameworks"):
        with pytest.raises(rla.ReuseLadderFailure, match="unknown_key"):
            rla.validate_policy({uk: False})
    with pytest.raises(rla.ReuseLadderFailure, match="non_finite_constant"):
        rla.strict_loads('{"x": Infinity}')
    with pytest.raises(rla.ReuseLadderFailure, match="duplicate_json_key"):
        rla.strict_loads('{"a": 1, "a": 2}')
    for surf in rla.DE_SCOPED_SURFACES:
        with pytest.raises(rla.ReuseLadderFailure, match="unsupported_surface"):
            rla.evaluate_reuse_ladder(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_single_impl_expired_shortcut_non_cuttable_and_search() -> None:
    # 1. Single-implementation abstraction flagged -> partial_deferred_or_flagged.
    b_sng = _complete_bundle()
    b_sng["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="over_abstracted",
        ladder_rung="minimum_new_code",
        searched_rungs=list(rla.LADDER_RUNGS[:-1]),
        evidence_refs=_min_new_refs(),
        evidence_digest=_dig("sng1"),
        creates_new_abstraction=True, implementation_count=1,
        adds_new_dependency=False, lines_added=40, cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )
    rep_sng = rla.evaluate_reuse_ladder(**b_sng)
    assert rep_sng["verdict"] == "partial_deferred_or_flagged"
    assert rep_sng["promotion_eligible"] is False
    assert rep_sng["denominator"]["single_impl_abstraction_count"] == 1

    # 2. Expired shortcut trigger (ceiling reached OR past due date) -> partial_deferred_or_flagged.
    b_exp_c = _complete_bundle()
    b_exp_c["shortcuts"][0] = rla.build_shortcut_record(
        shortcut_id="sh-1", run_id="run-l1", change_id="ch-1",
        description="Linear scan over bounded offline manifest records.",
        ceiling_metric="record_count", ceiling_value=100, current_value=100,
        upgrade_trigger="Replace linear scan with indexed dict lookup at 100 records.",
        review_due_utc=T_FUTURE, evidence_digest=_dig("expc"), recorded_at_utc=T_REC,
    )
    rep_ec = rla.evaluate_reuse_ladder(**b_exp_c)
    assert rep_ec["verdict"] == "partial_deferred_or_flagged"
    assert rep_ec["denominator"]["expired_shortcut_count"] == 1

    b_exp_d = _complete_bundle()
    b_exp_d["shortcuts"][0] = rla.build_shortcut_record(
        shortcut_id="sh-1", run_id="run-l1", change_id="ch-1",
        description="Linear scan over bounded offline manifest records.",
        ceiling_metric="record_count", ceiling_value=1000, current_value=10,
        upgrade_trigger="Replace linear scan with indexed dict lookup at 1000 records.",
        review_due_utc=T_DUE_PAST, evidence_digest=_dig("expd"), recorded_at_utc=T_REC,
    )
    rep_ed = rla.evaluate_reuse_ladder(**b_exp_d)
    assert rep_ed["verdict"] == "partial_deferred_or_flagged"
    assert rep_ed["denominator"]["expired_shortcut_count"] == 1

    # 3. Incomplete lower-rung search -> unknown_incomplete (and claimed_minimal=True -> blocked).
    b_inc = _complete_bundle()
    b_inc["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="digest_helper",
        ladder_rung="minimum_new_code", searched_rungs=["stdlib_reuse"],
        evidence_refs=[{"rung": "stdlib_reuse", "ref_name": "python_stdlib", "outcome": "insufficient"}],
        evidence_digest=_dig("inc1"), creates_new_abstraction=False, implementation_count=0,
        recorded_at_utc=T_REC,
    )
    rep_inc = rla.evaluate_reuse_ladder(**b_inc)
    assert rep_inc["verdict"] == "unknown_incomplete"
    assert rep_inc["denominator"]["incomplete_search_change_count"] == 1

    # 4. Non-cuttable rung skipped (validation/security/a11y) -> blocked.
    for cat in ("validation", "security", "a11y", "accessibility"):
        b_nc = _complete_bundle()
        b_nc["skipped_items"] = [
            rla.build_skipped_item_record(
                skipped_id="sk-nc", run_id="run-l1", change_id="ch-1",
                item_category=cat, item_label=f"Skip {cat} check",
                reason="Deferred to keep the diff smaller during rollout.",
                add_when="Re-enable after initial pilot completes cleanly.",
                recorded_at_utc=T_REC,
            )
        ]
        rep_nc = rla.evaluate_reuse_ladder(**b_nc)
        assert rep_nc["verdict"] == "blocked_ladder_violation", cat
        assert "non_cuttable_rung_skipped_refused" in rep_nc["refusals"], cat
        assert rep_nc["denominator"]["minimal_verified_change_count"] == 0

    # 5. Missing/placeholder add_when refused.
    for bad_aw in (None, "", "TODO", "evidence evidence evidence evidence"):
        b_aw = _complete_bundle()
        b_aw["skipped_items"] = [
            rla.build_skipped_item_record(
                skipped_id="sk-aw", run_id="run-l1", change_id="ch-1",
                item_category="caching", item_label="In-memory digest cache",
                reason="Offline batch runs execute once over small manifests.",
                add_when=bad_aw, recorded_at_utc=T_REC,
            )
        ]
        rep_aw = rla.evaluate_reuse_ladder(**b_aw)
        assert rep_aw["verdict"] == "blocked_ladder_violation", bad_aw
        assert "missing_add_when_refused" in rep_aw["refusals"], bad_aw

    # 6. Label contradiction: one_line_change adding 5 lines, need_eliminated adding 1 line, new dep added.
    b_ol = _complete_bundle()
    b_ol["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="tiny_patch",
        ladder_rung="one_line_change",
        searched_rungs=list(rla.LADDER_RUNGS[:5]),
        evidence_refs=_min_new_refs()[:6],
        evidence_digest=_dig("ol"), lines_added=5, recorded_at_utc=T_REC,
    )
    assert "label_contradicts_shape_refused" in rla.evaluate_reuse_ladder(**b_ol)["refusals"]

    b_dep = _complete_bundle()
    b_dep["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="digest_helper",
        ladder_rung="stdlib_reuse", searched_rungs=["need_eliminated", "existing_codebase_reuse"],
        evidence_refs=_std_refs_stdlib(), evidence_digest=_dig("dep"),
        adds_new_dependency=True, recorded_at_utc=T_REC,
    )
    assert "new_dependency_refused" in rla.evaluate_reuse_ladder(**b_dep)["refusals"]

    # 7. Subset presented whole & duplicate change.
    b_sub = _complete_bundle()
    b_sub["declared_total_changes"] = 3
    b_sub["declared_scope"] = "fleetwide"
    assert "subset_presented_whole_refused" in rla.evaluate_reuse_ladder(**b_sub)["refusals"]

    b_dup = _complete_bundle()
    b_dup["changes"].append(copy.deepcopy(b_dup["changes"][0]))
    rep_dup = rla.evaluate_reuse_ladder(**b_dup)
    assert "duplicate_change_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["duplicate_change_count"] == 1

    # 8. Identifier-shaped tokens refused & redacted across report, KG, projections.
    for bad_tok in ("user@srv01", "srv01.xyz", "srv01", "/home/acct1/app.py"):
        b_id = _complete_bundle()
        b_id["declared_label"] = f"Audit {bad_tok}"
        rep_id = rla.evaluate_reuse_ladder(**b_id)
        assert rep_id["verdict"] == "blocked_ladder_violation", bad_tok
        assert "identifier_shaped_token_refused" in rep_id["refusals"], bad_tok
        assert bad_tok not in json.dumps(rep_id), bad_tok
        assert bad_tok not in json.dumps(rla.export_reuse_ladder_kg_triples(rep_id)), bad_tok
        for fn in (rla.project_to_portal_hub, rla.project_to_model_gateway, rla.project_to_policy_compile):
            assert bad_tok not in json.dumps(fn(rep_id)), bad_tok


def test_forgery_reseal_replay_and_export_verification() -> None:
    b_ok = _complete_bundle()
    rep_ok = rla.evaluate_reuse_ladder(**b_ok)

    # Missing seal raises ReuseLadderFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(rla.ReuseLadderFailure):
        rla.export_reuse_ladder_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep_ok)
    tampered["denominator"]["minimal_verified_change_count"] = 99
    with pytest.raises(rla.ReuseLadderFailure, match="forged_evaluation_seal"):
        rla.export_reuse_ladder_kg_triples(tampered)

    # Re-sealed verdict flip from partial to complete rejected.
    b_exp = _complete_bundle()
    b_exp["shortcuts"][0] = rla.build_shortcut_record(
        shortcut_id="sh-1", run_id="run-l1", change_id="ch-1",
        description="Linear scan over bounded offline manifest records.",
        ceiling_metric="record_count", ceiling_value=10, current_value=10,
        upgrade_trigger="Replace linear scan with indexed dict lookup at 10 records.",
        review_due_utc=T_FUTURE, evidence_digest=_dig("expflip"), recorded_at_utc=T_REC,
    )
    rep_part = rla.evaluate_reuse_ladder(**b_exp)
    flip = copy.deepcopy(rep_part)
    flip["verdict"] = "complete_minimal_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = rla.compute_evaluation_seal(flip)
    with pytest.raises(rla.ReuseLadderFailure, match="rederivation_mismatch"):
        rla.export_reuse_ladder_kg_triples(flip)

    # Cross-surface / cross-run replay mismatch rejected.
    with pytest.raises(rla.ReuseLadderFailure, match="replay_mismatch"):
        rla.verify_reuse_ladder(rep_ok, surface="model_gateway")
    with pytest.raises(rla.ReuseLadderFailure, match="replay_mismatch"):
        rla.verify_reuse_ladder(rep_ok, run_id="other-run")

    # No-source verify & export explicitly labeled; source re-derivation confirmed.
    assert rla.verify_reuse_ladder(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert rla.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = rla.export_reuse_ladder_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = rla.export_reuse_ladder_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_item0_rung_line_bounds_and_benign_controls() -> None:
    # 1. stdlib_reuse with 5000 lines added must NOT read complete_minimal_verified or promote.
    b_std_big = _complete_bundle()
    b_std_big["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="digest_helper",
        ladder_rung="stdlib_reuse",
        searched_rungs=["need_eliminated", "existing_codebase_reuse"],
        evidence_refs=_std_refs_stdlib(),
        evidence_digest=_dig("std-5000"),
        creates_new_abstraction=False, implementation_count=0,
        adds_new_dependency=False, lines_added=5000, cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )
    rep_std = rla.evaluate_reuse_ladder(**b_std_big)
    assert rep_std["verdict"] == "partial_deferred_or_flagged"
    assert rep_std["promotion_eligible"] is False
    assert rep_std["denominator"]["rung_line_bound_exceeded_count"] == 1
    assert rep_std["denominator"]["minimal_verified_change_count"] == 0
    assert any("lines_added_exceeds_rung_bound" in c for c in rep_std["contradictions"])

    # 2. minimum_new_code (impl_count=2) with 5000 lines added must NOT read complete_minimal_verified or promote.
    b_min_big = _complete_bundle()
    b_min_big["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="adapter_layer",
        ladder_rung="minimum_new_code",
        searched_rungs=list(rla.LADDER_RUNGS[:-1]),
        evidence_refs=_min_new_refs(),
        evidence_digest=_dig("min-5000"),
        creates_new_abstraction=True, implementation_count=2,
        adds_new_dependency=False, lines_added=5000, cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )
    rep_min = rla.evaluate_reuse_ladder(**b_min_big)
    assert rep_min["verdict"] == "partial_deferred_or_flagged"
    assert rep_min["promotion_eligible"] is False
    assert rep_min["denominator"]["rung_line_bound_exceeded_count"] == 1

    # 3. Omitted lines_added (None) yields unknown_incomplete (cannot evade bound).
    b_none = _complete_bundle()
    b_none["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="digest_helper",
        ladder_rung="stdlib_reuse",
        searched_rungs=["need_eliminated", "existing_codebase_reuse"],
        evidence_refs=_std_refs_stdlib(),
        evidence_digest=_dig("lines-none"),
        creates_new_abstraction=False, implementation_count=0,
        adds_new_dependency=False, lines_added=None, cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )
    rep_none = rla.evaluate_reuse_ladder(**b_none)
    assert rep_none["verdict"] == "unknown_incomplete"
    assert "missing_lines_added" in rep_none["reasons"]

    # 4. Re-sealing a rung-line-bound-exceeded report to complete is rejected.
    flip = copy.deepcopy(rep_std)
    flip["verdict"] = "complete_minimal_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = rla.compute_evaluation_seal(flip)
    with pytest.raises(rla.ReuseLadderFailure, match="rederivation_mismatch"):
        rla.export_reuse_ladder_kg_triples(flip)

    # 5. Benign small-change & exact boundary-at-ceiling controls at every rung still complete.
    all_refs = _min_new_refs()
    for idx, rung in enumerate(rla.LADDER_RUNGS):
        max_lines = rla.RUNG_MAX_LINES_ADDED[rung]
        refs = [dict(r) for r in all_refs[: idx + 1]]
        if refs:
            refs[-1]["outcome"] = "reused"
        b_ok = _complete_bundle(run_id=f"run-rung-{idx}")
        b_ok["changes"][0] = rla.build_change_record(
            change_id="ch-1", run_id=f"run-rung-{idx}", target_component="digest_helper",
            ladder_rung=rung,
            searched_rungs=list(rla.LADDER_RUNGS[:idx]),
            evidence_refs=refs,
            evidence_digest=_dig(f"rung-ok-{idx}"),
            creates_new_abstraction=False, implementation_count=0,
            adds_new_dependency=False, lines_added=max_lines, cuts_non_cuttable=False,
            recorded_at_utc=T_REC,
        )
        b_ok["shortcuts"] = []
        b_ok["skipped_items"] = []
        rep_ok = rla.evaluate_reuse_ladder(**b_ok)
        assert rep_ok["verdict"] == "complete_minimal_verified", rung
        assert rep_ok["promotion_eligible"] is True, rung


def test_item0_non_cuttable_synonyms_unknown_category_and_abstraction_contradiction() -> None:
    # 1. Non-cuttable synonyms must all block as non_cuttable_rung_skipped_refused.
    for cat in ("sanitization", "escaping", "rate_limiting", "error_handling", "tests", "logging"):
        b_nc = _complete_bundle()
        b_nc["skipped_items"] = [
            rla.build_skipped_item_record(
                skipped_id="sk-syn", run_id="run-l1", change_id="ch-1",
                item_category=cat, item_label=f"Deferred {cat} work",
                reason="Deferred during initial rollout to reduce diff size.",
                add_when="Re-enable once pilot traffic confirms schema stability.",
                recorded_at_utc=T_REC,
            )
        ]
        rep = rla.evaluate_reuse_ladder(**b_nc)
        assert rep["verdict"] == "blocked_ladder_violation", cat
        assert "non_cuttable_rung_skipped_refused" in rep["refusals"], cat
        assert rep["promotion_eligible"] is False, cat
        assert rep["denominator"]["non_cuttable_skip_count"] == 1, cat

    # 2. Unknown/garbage skipped-item category yields unknown_incomplete (never complete/promoted).
    b_unk = _complete_bundle()
    b_unk["skipped_items"] = [
        rla.build_skipped_item_record(
            skipped_id="sk-unk", run_id="run-l1", change_id="ch-1",
            item_category="zzz_bogus_cat", item_label="Arbitrary omitted helper",
            reason="Deferred during initial rollout to reduce diff size.",
            add_when="Re-enable once pilot traffic confirms schema stability.",
            recorded_at_utc=T_REC,
        )
    ]
    rep_unk = rla.evaluate_reuse_ladder(**b_unk)
    assert rep_unk["verdict"] == "unknown_incomplete"
    assert rep_unk["promotion_eligible"] is False
    assert rep_unk["denominator"]["unknown_skipped_category_count"] == 1
    assert "unknown_skipped_category" in rep_unk["reasons"]

    # 3. Benign allowlisted cuttable category still completes cleanly.
    for cat in ("caching", "docs", "formatting", "optimization"):
        b_ok = _complete_bundle()
        b_ok["skipped_items"] = [
            rla.build_skipped_item_record(
                skipped_id="sk-ok", run_id="run-l1", change_id="ch-1",
                item_category=cat, item_label="Optional polish pass",
                reason="Offline batch runs execute once over small manifests.",
                add_when="Add when repeated workloads exceed 500 records per run.",
                recorded_at_utc=T_REC,
            )
        ]
        assert rla.evaluate_reuse_ladder(**b_ok)["verdict"] == "complete_minimal_verified", cat

    # 4. creates_new_abstraction=False with implementation_count=1 flagged and downgraded (never silent complete).
    b_afc = _complete_bundle()
    b_afc["changes"][0] = rla.build_change_record(
        change_id="ch-1", run_id="run-l1", target_component="digest_helper",
        ladder_rung="stdlib_reuse",
        searched_rungs=["need_eliminated", "existing_codebase_reuse"],
        evidence_refs=_std_refs_stdlib(),
        evidence_digest=_dig("afc-1"),
        creates_new_abstraction=False, implementation_count=1,
        adds_new_dependency=False, lines_added=4, cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )
    rep_afc = rla.evaluate_reuse_ladder(**b_afc)
    assert rep_afc["verdict"] == "partial_deferred_or_flagged"
    assert rep_afc["promotion_eligible"] is False
    assert rep_afc["denominator"]["abstraction_flag_contradiction_count"] == 1
    assert rep_afc["label_contradicts_shape"] is True
    assert any("abstraction_flag_contradicts_impl_count" in c for c in rep_afc["contradictions"])
