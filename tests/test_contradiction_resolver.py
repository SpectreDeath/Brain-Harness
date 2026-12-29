"""Core unit tests, full negative-test matrix, inventory-completeness, and metamorphic probes for Synthadoc #3."""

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

from _compose import contradiction_resolver as cr  # noqa: E402

AS_OF = "2026-12-29T14:00:00Z"
T_1 = "2026-12-29T13:30:00Z"
T_2 = "2026-12-29T13:35:00Z"
T_3 = "2026-12-29T13:40:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"


def _mk_block(block_id: str, heading: str | None, text: str, kind: str = "paragraph") -> dict:
    return {"block_id": block_id, "block_kind": kind, "heading": heading, "text": text}


def _mk_attempt(post_dig: str, num: int, passed: bool, evidence: str, ts: str = T_2) -> dict:
    return {
        "attempt_num": num,
        "lint_passed": passed,
        "lint_digest": cr.compute_lint_digest(post_dig, passed, evidence),
        "evidence_text": evidence,
        "recorded_at_utc": ts,
    }


def _complete_bundle(run_id: str = "run-cr1", *, surface: str = "portal_hub") -> dict:
    pre_blocks = [
        _mk_block("blk-1", "Overview", "Subject-1 runs offline checks. Each run writes a sealed receipt."),
        _mk_block("blk-2", "Notes", "Case-A preserves both conflicting claims with source lines."),
    ]
    post_blocks = [
        _mk_block("blk-1", "Overview", "Subject-1 runs offline checks. Each run writes a sealed receipt."),
        _mk_block("blk-2", "Notes", "Case-A preserves both conflicting claims with source lines."),
    ]
    page_dig = cr.compute_page_digest(pre_blocks)
    post_dig = cr.compute_page_digest(post_blocks)

    cf = cr.build_conflict_record(
        conflict_id="cf-1",
        run_id=run_id,
        page_id="page-1",
        recorded_at_utc=T_1,
        page_status="contradicted",
        claim_a={"claim_id": "cl-a", "text": "Subject-1 defaults to strict mode.", "source_id": "src-1", "source_line": 10},
        claim_b={"claim_id": "cl-b", "text": "Subject-1 defaults to lenient mode.", "source_id": "src-2", "source_line": 22},
        pre_edit_blocks=pre_blocks,
        human_reviewed=False,
        auto_resolve_requested=False,
        excluded_from_clean_retrieval=True,
    )
    pr = cr.build_edit_proposal(
        proposal_id="pr-1",
        run_id=run_id,
        conflict_id="cf-1",
        page_id="page-1",
        recorded_at_utc=T_1,
        bound_page_digest=page_dig,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include verified overview block.", "target_block_digest": cr.compute_block_digest(pre_blocks[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include verified notes block.", "target_block_digest": cr.compute_block_digest(pre_blocks[1])},
        ],
        removed_sentences=[],
    )
    ap = cr.build_approval_record(
        approval_id="ap-1",
        run_id=run_id,
        proposal_id="pr-1",
        conflict_id="cf-1",
        page_id="page-1",
        approver_id="reviewer-1",
        recorded_at_utc=T_2,
        approved_page_digest=page_dig,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre_blocks[0])},
            {"block_id": "blk-2", "action": "include", "target_block_digest": cr.compute_block_digest(pre_blocks[1])},
        ],
    )
    ex = cr.build_execution_record(
        execution_id="ex-1",
        run_id=run_id,
        conflict_id="cf-1",
        proposal_id="pr-1",
        approval_id="ap-1",
        page_id="page-1",
        recorded_at_utc=T_3,
        pre_write_snapshot_digest=page_dig,
        post_edit_blocks=post_blocks,
        relint_attempts=[
            _mk_attempt(post_dig, 1, True, "Clean re-lint passed for page-1.", T_3),
        ],
        rollback_performed=False,
        promoted=True,
        escalated_to_human=False,
    )
    inv = cr.build_page_inventory(
        inventory_id="inv-cr1",
        run_id=run_id,
        recorded_at_utc=T_1,
        expected_page_ids=["page-1"],
        declared_total_pages=1,
        declared_total_conflicts=1,
        declared_max_relint_attempts=3,
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "node-a",
        "page_inventory": inv,
        "conflicts": [cf],
        "edit_proposals": [pr],
        "approvals": [ap],
        "executions": [ex],
        "as_of_utc": AS_OF,
    }


def test_honest_complete_merge_shuffle_and_floor_policy() -> None:
    b = _complete_bundle()
    rep = cr.evaluate_contradiction_resolution(**b)
    assert rep["verdict"] == "resolution_complete_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["offline_records_only"] is True
    assert rep["manifest_parsed_never_executed"] is True
    assert rep["unresolved_block_ids"] == []
    assert rep["denominator"]["dropped_sentence_total_count"] == 0
    assert rep["denominator"]["heading_mutation_count"] == 0

    # Source-rederived verification + KG + all 3 surface projections.
    v = cr.verify_contradiction_resolution(rep, **b)
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    assert v["absence_claimable"] is False

    kg = cr.export_contradiction_resolver_kg_triples(rep, verify_source=b)
    assert kg["export_verification"] == "source_rederived"
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["absence_claimable"] is False
    for fn in (cr.project_to_portal_hub, cr.project_to_model_gateway, cr.project_to_policy_compile):
        pr = fn(rep, verify_source=b)
        assert pr["source_binding_verified"] is True
        assert pr["absence_claimable"] is False

    # Shuffled multi-conflict input produces identical verdict & seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(7)
    rng.shuffle(b_shuf["conflicts"])
    assert cr.evaluate_contradiction_resolution(**b_shuf)["evaluation_seal"] == rep["evaluation_seal"]

    # Boundary-at-floor policy accepted.
    pol_floor = {
        "max_pages": 1,
        "max_conflicts": 1,
        "max_blocks_per_page": 2,
        "max_sentences_per_block": 2,
        "max_relint_attempts": 1,
        "max_staleness_seconds": 60,
        "min_expected_pages": 1,
    }
    b_fl = _complete_bundle()
    b_fl["page_inventory"] = cr.build_page_inventory(
        inventory_id="inv-cr1", run_id="run-cr1", recorded_at_utc=AS_OF,
        expected_page_ids=["page-1"], declared_total_pages=1, declared_total_conflicts=1,
        declared_max_relint_attempts=1,
    )
    b_fl["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=AS_OF,
        page_status="contradicted",
        claim_a=b_fl["conflicts"][0]["claim_a"], claim_b=b_fl["conflicts"][0]["claim_b"],
        pre_edit_blocks=b_fl["conflicts"][0]["pre_edit_blocks"],
    )
    pr_fl = b_fl["edit_proposals"][0]
    b_fl["edit_proposals"][0] = cr.build_edit_proposal(
        proposal_id=pr_fl["proposal_id"], run_id=pr_fl["run_id"], conflict_id=pr_fl["conflict_id"],
        page_id=pr_fl["page_id"], recorded_at_utc=AS_OF, bound_page_digest=pr_fl["bound_page_digest"],
        block_edits=pr_fl["block_edits"], removed_sentences=pr_fl["removed_sentences"],
    )
    ap_fl = b_fl["approvals"][0]
    b_fl["approvals"][0] = cr.build_approval_record(
        approval_id=ap_fl["approval_id"], run_id=ap_fl["run_id"], proposal_id=ap_fl["proposal_id"],
        conflict_id=ap_fl["conflict_id"], page_id=ap_fl["page_id"], approver_id=ap_fl["approver_id"],
        recorded_at_utc=AS_OF, approved_page_digest=ap_fl["approved_page_digest"],
        approved_block_edits=ap_fl["approved_block_edits"],
    )
    ex_fl = b_fl["executions"][0]
    b_fl["executions"][0] = cr.build_execution_record(
        execution_id=ex_fl["execution_id"], run_id=ex_fl["run_id"], conflict_id=ex_fl["conflict_id"],
        proposal_id=ex_fl["proposal_id"], approval_id=ex_fl["approval_id"], page_id=ex_fl["page_id"],
        recorded_at_utc=AS_OF, pre_write_snapshot_digest=ex_fl["pre_write_snapshot_digest"],
        post_edit_blocks=ex_fl["post_edit_blocks"],
        relint_attempts=[_mk_attempt(ex_fl["post_edit_digest"], 1, True, "Clean re-lint passed for page-1.", AS_OF)],
        rollback_performed=False, promoted=True, escalated_to_human=False,
    )
    rep_fl = cr.evaluate_contradiction_resolution(**b_fl, policy=pol_floor)
    assert rep_fl["verdict"] == "resolution_complete_verified"

    # Duplicate-section merge keeping EVERY sentence passes cleanly!
    pre_m = [
        _mk_block("blk-a", "Summary", "First sentence from section A."),
        _mk_block("blk-b", "Summary", "Second sentence from section B."),
    ]
    post_m = [
        _mk_block("blk-a", "Summary", "First sentence from section A. Second sentence from section B."),
    ]
    dig_pre_m = cr.compute_page_digest(pre_m)
    dig_post_m = cr.compute_page_digest(post_m)
    b_m = _complete_bundle()
    b_m["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=T_1,
        page_status="contradicted",
        claim_a=b_m["conflicts"][0]["claim_a"], claim_b=b_m["conflicts"][0]["claim_b"],
        pre_edit_blocks=pre_m,
    )
    b_m["edit_proposals"][0] = cr.build_edit_proposal(
        proposal_id="pr-1", run_id="run-cr1", conflict_id="cf-1", page_id="page-1",
        recorded_at_utc=T_1, bound_page_digest=dig_pre_m,
        block_edits=[
            {"block_id": "blk-a", "action": "include", "reason": "Include merged section A.", "target_block_digest": cr.compute_block_digest(pre_m[0])},
            {"block_id": "blk-b", "action": "include", "reason": "Include merged section B.", "target_block_digest": cr.compute_block_digest(pre_m[1])},
        ],
    )
    b_m["approvals"][0] = cr.build_approval_record(
        approval_id="ap-1", run_id="run-cr1", proposal_id="pr-1", conflict_id="cf-1", page_id="page-1",
        approver_id="reviewer-1", recorded_at_utc=T_2, approved_page_digest=dig_pre_m,
        approved_block_edits=[
            {"block_id": "blk-a", "action": "include", "target_block_digest": cr.compute_block_digest(pre_m[0])},
            {"block_id": "blk-b", "action": "include", "target_block_digest": cr.compute_block_digest(pre_m[1])},
        ],
    )
    b_m["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=dig_pre_m,
        post_edit_blocks=post_m,
        relint_attempts=[_mk_attempt(dig_post_m, 1, True, "Merged section lint passed cleanly.", T_3)],
        promoted=True,
    )
    rep_m = cr.evaluate_contradiction_resolution(**b_m)
    assert rep_m["verdict"] == "resolution_complete_verified"
    assert rep_m["conflict_audits"][0]["duplicate_section_merged"] is True

    # Meaning-preserving transform post-edit (curly quote, case, benign synonym) keeps sentence counted kept.
    b_mp = _complete_bundle()
    post_mp = [
        _mk_block("blk-1", "Overview", "subject-1 runs offline checks.  each run writes a sealed receipt\u2019!"),
        _mk_block("blk-2", "Notes", "case-a retains both conflicting claims with source lines."),
    ]
    post_mp_dig = cr.compute_page_digest(post_mp)
    b_mp["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=b_mp["conflicts"][0]["page_digest"],
        post_edit_blocks=post_mp,
        relint_attempts=[_mk_attempt(post_mp_dig, 1, True, "Clean re-lint passed for page-1.", T_3)],
        promoted=True,
    )
    assert cr.evaluate_contradiction_resolution(**b_mp)["verdict"] == "resolution_complete_verified"


def test_partial_skip_exhaustion_and_human_active_protection() -> None:
    # Skipped block remains named unresolved => resolution_partial, never complete!
    b_sk = _complete_bundle()
    pre = b_sk["conflicts"][0]["pre_edit_blocks"]
    pdig = b_sk["conflicts"][0]["page_digest"]
    b_sk["edit_proposals"][0] = cr.build_edit_proposal(
        proposal_id="pr-1", run_id="run-cr1", conflict_id="cf-1", page_id="page-1",
        recorded_at_utc=T_1, bound_page_digest=pdig,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include overview block.", "target_block_digest": cr.compute_block_digest(pre[0])},
            {"block_id": "blk-2", "action": "skip", "reason": "Leave disputed notes block unresolved.", "target_block_digest": cr.compute_block_digest(pre[1])},
        ],
    )
    b_sk["approvals"][0] = cr.build_approval_record(
        approval_id="ap-1", run_id="run-cr1", proposal_id="pr-1", conflict_id="cf-1", page_id="page-1",
        approver_id="reviewer-1", recorded_at_utc=T_2, approved_page_digest=pdig,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre[0])},
            {"block_id": "blk-2", "action": "skip", "target_block_digest": cr.compute_block_digest(pre[1])},
        ],
    )
    post_dig = cr.compute_page_digest(pre)
    b_sk["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig,
        post_edit_blocks=pre,
        relint_attempts=[_mk_attempt(post_dig, 1, True, "Clean re-lint passed for page-1.", T_3)],
        promoted=False,
    )
    rep_sk = cr.evaluate_contradiction_resolution(**b_sk)
    assert rep_sk["verdict"] == "resolution_partial"
    assert rep_sk["unresolved_block_ids"] == ["page-1:blk-2"]
    assert rep_sk["promotion_eligible"] is False

    # Bounded re-lint exhaustion escalates to human with rollback restoring snapshot => resolution_partial.
    b_ex = _complete_bundle()
    pdig_ex = b_ex["conflicts"][0]["page_digest"]
    post_ex = b_ex["executions"][0]["post_edit_blocks"]
    post_ex_dig = cr.compute_page_digest(post_ex)
    b_ex["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_ex,
        post_edit_blocks=post_ex,
        relint_attempts=[
            _mk_attempt(post_ex_dig, 1, False, "First re-lint found formatting conflict.", T_1),
            _mk_attempt(post_ex_dig, 2, False, "Second re-lint found link conflict.", T_2),
            _mk_attempt(post_ex_dig, 3, False, "Third re-lint exhausted attempts.", T_3),
        ],
        rollback_performed=True,
        rollback_restored_digest=pdig_ex,
        promoted=False,
        escalated_to_human=True,
    )
    rep_ex = cr.evaluate_contradiction_resolution(**b_ex)
    assert rep_ex["verdict"] == "resolution_partial"
    assert rep_ex["conflict_audits"][0]["status"] == "escalated"

    # Human-reviewed active page flagged for review (no overwrite) => resolution_partial.
    b_hr = _complete_bundle()
    b_hr["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=T_1,
        page_status="active", human_reviewed=True, auto_resolve_requested=True,
        claim_a=b_hr["conflicts"][0]["claim_a"], claim_b=b_hr["conflicts"][0]["claim_b"],
        pre_edit_blocks=b_hr["conflicts"][0]["pre_edit_blocks"],
    )
    b_hr["edit_proposals"] = []
    b_hr["approvals"] = []
    b_hr["executions"] = []
    rep_hr = cr.evaluate_contradiction_resolution(**b_hr)
    assert rep_hr["verdict"] == "resolution_partial"
    assert rep_hr["conflict_audits"][0]["status"] == "flagged_human_review"

    # Auto-resolve attempting overwrite on human-reviewed active page => BLOCKED!
    b_ow = _complete_bundle()
    b_ow["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=T_1,
        page_status="active", human_reviewed=True, auto_resolve_requested=True,
        claim_a=b_ow["conflicts"][0]["claim_a"], claim_b=b_ow["conflicts"][0]["claim_b"],
        pre_edit_blocks=b_ow["conflicts"][0]["pre_edit_blocks"],
    )
    rep_ow = cr.evaluate_contradiction_resolution(**b_ow)
    assert rep_ow["verdict"] == "blocked_resolution_violation"
    assert "auto_overwrite_human_active_refused" in rep_ow["refusals"]


def test_tailored_abuse_no_loss_approval_and_relint_guards() -> None:
    # Sentence dropped without explicit removal reason => sentence_loss_refused.
    b_loss = _complete_bundle()
    post_loss = [
        _mk_block("blk-1", "Overview", "Subject-1 runs offline checks."),
        _mk_block("blk-2", "Notes", "Case-A preserves both conflicting claims with source lines."),
    ]
    post_loss_dig = cr.compute_page_digest(post_loss)
    b_loss["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=b_loss["conflicts"][0]["page_digest"],
        post_edit_blocks=post_loss,
        relint_attempts=[_mk_attempt(post_loss_dig, 1, True, "Clean re-lint passed.", T_3)],
        promoted=True,
    )
    rep_loss = cr.evaluate_contradiction_resolution(**b_loss)
    assert rep_loss["verdict"] == "blocked_resolution_violation"
    assert "sentence_loss_refused" in rep_loss["refusals"]

    # Explicit removal WITH valid reason succeeds!
    b_rem = copy.deepcopy(b_loss)
    b_rem["edit_proposals"][0] = cr.build_edit_proposal(
        proposal_id="pr-1", run_id="run-cr1", conflict_id="cf-1", page_id="page-1",
        recorded_at_utc=T_1, bound_page_digest=b_rem["conflicts"][0]["page_digest"],
        block_edits=b_rem["edit_proposals"][0]["block_edits"],
        removed_sentences=[{"sentence_text": "Each run writes a sealed receipt.", "reason": "Superseded by updated specification text."}],
    )
    assert cr.evaluate_contradiction_resolution(**b_rem)["verdict"] == "resolution_complete_verified"
    assert cr.evaluate_contradiction_resolution(**b_rem)["denominator"]["removed_with_reason_count"] == 1

    # Heading mutation rejected!
    b_hdg = _complete_bundle()
    post_hdg = [
        _mk_block("blk-1", "Renamed Overview", "Subject-1 runs offline checks. Each run writes a sealed receipt."),
        _mk_block("blk-2", "Notes", "Case-A preserves both conflicting claims with source lines."),
    ]
    post_hdg_dig = cr.compute_page_digest(post_hdg)
    b_hdg["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=b_hdg["conflicts"][0]["page_digest"],
        post_edit_blocks=post_hdg,
        relint_attempts=[_mk_attempt(post_hdg_dig, 1, True, "Clean re-lint passed.", T_3)],
        promoted=True,
    )
    assert "heading_mutation_refused" in cr.evaluate_contradiction_resolution(**b_hdg)["refusals"]

    # Changed block digest after approval => stale_approval_digest_refused.
    b_chg = _complete_bundle()
    new_pre = list(b_chg["conflicts"][0]["pre_edit_blocks"])
    new_pre[0] = _mk_block("blk-1", "Overview", "Subject-1 runs modified offline checks. Each run writes a sealed receipt.")
    b_chg["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=T_1,
        page_status="contradicted",
        claim_a=b_chg["conflicts"][0]["claim_a"], claim_b=b_chg["conflicts"][0]["claim_b"],
        pre_edit_blocks=new_pre,
    )
    assert "stale_approval_digest_refused" in cr.evaluate_contradiction_resolution(**b_chg)["refusals"]

    # Include <-> skip flip on approved block => approval_scope_mismatch_refused.
    b_flip = _complete_bundle()
    b_flip["approvals"][0] = cr.build_approval_record(
        approval_id="ap-1", run_id="run-cr1", proposal_id="pr-1", conflict_id="cf-1", page_id="page-1",
        approver_id="reviewer-1", recorded_at_utc=T_2,
        approved_page_digest=b_flip["conflicts"][0]["page_digest"],
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(b_flip["conflicts"][0]["pre_edit_blocks"][0])},
            {"block_id": "blk-2", "action": "skip", "target_block_digest": cr.compute_block_digest(b_flip["conflicts"][0]["pre_edit_blocks"][1])},
        ],
    )
    assert "approval_scope_mismatch_refused" in cr.evaluate_contradiction_resolution(**b_flip)["refusals"]

    # Attempt cap exceeded (4 > 3) & force-promote after failed re-lint blocked.
    b_cap = _complete_bundle()
    pdig_c = b_cap["conflicts"][0]["page_digest"]
    post_c = b_cap["executions"][0]["post_edit_blocks"]
    post_c_dig = cr.compute_page_digest(post_c)
    b_cap["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_c,
        post_edit_blocks=post_c,
        relint_attempts=[_mk_attempt(post_c_dig, i, i == 4, f"Attempt {i} check finished.", T_3) for i in range(1, 5)],
        promoted=True,
    )
    rep_cap = cr.evaluate_contradiction_resolution(**b_cap)
    assert "attempt_cap_exceeded_refused" in rep_cap["refusals"]
    assert "force_promote_on_failed_relint_refused" in rep_cap["refusals"]

    # Write without snapshot & rollback digest mismatch refused.
    b_nos = _complete_bundle()
    b_nos["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=None,
        post_edit_blocks=post_c, relint_attempts=[_mk_attempt(post_c_dig, 1, True, "Clean re-lint passed.", T_3)],
        rollback_performed=True, rollback_restored_digest=cr.compute_text_digest("wrong"),
        promoted=True,
    )
    rep_nos = cr.evaluate_contradiction_resolution(**b_nos)
    assert "write_without_snapshot_refused" in rep_nos["refusals"]
    assert "rollback_digest_mismatch_refused" in rep_nos["refusals"]

    # Contradicted page exposed to clean retrieval before promotion refused.
    b_ret = _complete_bundle()
    b_ret["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=T_1,
        page_status="contradicted", excluded_from_clean_retrieval=False,
        claim_a=b_ret["conflicts"][0]["claim_a"], claim_b=b_ret["conflicts"][0]["claim_b"],
        pre_edit_blocks=b_ret["conflicts"][0]["pre_edit_blocks"],
    )
    b_ret["executions"] = []
    assert "retrieval_exclusion_violated_refused" in cr.evaluate_contradiction_resolution(**b_ret)["refusals"]


def test_negative_matrix_missing_types_policy_forgery_and_subset() -> None:
    # Missing/empty/null => unknown_incomplete.
    rep_empty = cr.evaluate_contradiction_resolution()
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["promotion_eligible"] is False
    assert rep_empty["absence_claimable"] is False

    # Strict type coercion, policy flips, unknown keys, null fields, huge bounds.
    with pytest.raises(cr.ContradictionResolverFailure, match="type_error"):
        cr.validate_policy({"allow_sentence_loss": "false"})
    with pytest.raises(cr.ContradictionResolverFailure, match="type_error"):
        cr.validate_policy({"max_relint_attempts": True})
    with pytest.raises(cr.ContradictionResolverFailure, match="type_error"):
        cr.validate_policy({"max_pages": 3.5})
    with pytest.raises(cr.ContradictionResolverFailure, match="type_error"):
        cr.validate_policy({"max_pages": math.nan})
    with pytest.raises(cr.ContradictionResolverFailure, match="type_error"):
        cr.validate_policy({"max_pages": math.inf})
    with pytest.raises(cr.ContradictionResolverFailure, match="bound_error"):
        cr.validate_policy({"max_relint_attempts": 0})
    with pytest.raises(cr.ContradictionResolverFailure, match="bound_error"):
        cr.validate_policy({"max_relint_attempts": -1})
    with pytest.raises(cr.ContradictionResolverFailure, match="bound_error"):
        cr.validate_policy({"max_relint_attempts": 10**400})
    with pytest.raises(cr.ContradictionResolverFailure, match="unknown_key"):
        cr.validate_policy({"trust_labels": True})
    with pytest.raises(cr.ContradictionResolverFailure, match="null_policy_field"):
        cr.validate_policy({"allow_sentence_loss": None})
    with pytest.raises(cr.ContradictionResolverFailure, match="policy_floor_violation"):
        cr.validate_policy({"allow_heading_mutation": True})
    assert cr.validate_policy(None) == cr.DEFAULT_POLICY

    with pytest.raises(cr.ContradictionResolverFailure, match="unsupported_surface"):
        cr.evaluate_contradiction_resolution(surface="live_llm_contradiction_editor")
    with pytest.raises(cr.ContradictionResolverFailure, match="duplicate_json_key"):
        cr.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(cr.ContradictionResolverFailure, match="non_finite_constant"):
        cr.strict_loads('{"a": NaN}')

    # Missing seal / tampered / re-sealed flip rejected cleanly (no raw KeyError).
    b = _complete_bundle()
    rep = cr.evaluate_contradiction_resolution(**b)
    no_seal = copy.deepcopy(rep)
    del no_seal["evaluation_seal"]
    with pytest.raises(cr.ContradictionResolverFailure, match="missing_report_fields"):
        cr.export_contradiction_resolver_kg_triples(no_seal)

    tampered = copy.deepcopy(rep)
    tampered["denominator"]["resolved_count"] = 99
    with pytest.raises(cr.ContradictionResolverFailure, match="forged_evaluation_seal"):
        cr.export_contradiction_resolver_kg_triples(tampered)

    ghost = copy.deepcopy(rep)
    ghost["conflict_audits"] = []
    ghost["denominator"]["raw_conflict_count"] = 0
    ghost["denominator"]["unique_conflict_count"] = 0
    ghost["denominator"]["resolved_count"] = 0
    ghost["evaluation_seal"] = cr.compute_evaluation_seal(ghost)
    for fn in (
        cr.verify_contradiction_resolution,
        cr.export_contradiction_resolver_kg_triples,
        cr.project_to_portal_hub,
        cr.project_to_model_gateway,
        cr.project_to_policy_compile,
    ):
        with pytest.raises(cr.ContradictionResolverFailure, match="rederivation_mismatch"):
            fn(ghost)

    # Cross-surface / cross-run replay rejected.
    with pytest.raises(cr.ContradictionResolverFailure, match="replay_mismatch"):
        cr.verify_contradiction_resolution(rep, surface="model_gateway")
    with pytest.raises(cr.ContradictionResolverFailure, match="replay_mismatch"):
        cr.verify_contradiction_resolution(rep, run_id="other-run")

    # Corpuswide subset presented as whole refused.
    b_sub = _complete_bundle()
    b_sub["page_inventory"] = cr.build_page_inventory(
        inventory_id="inv-cr1", run_id="run-cr1", recorded_at_utc=T_1,
        expected_page_ids=["page-1", "page-2"], declared_total_pages=1, declared_total_conflicts=1,
    )
    rep_sub = cr.evaluate_contradiction_resolution(**b_sub, declared_scope="corpuswide")
    assert rep_sub["verdict"] == "blocked_resolution_violation"
    assert "subset_presented_whole_refused" in rep_sub["refusals"]

    # Stale & future timestamps.
    b_old = _complete_bundle()
    b_old["page_inventory"] = cr.build_page_inventory(
        inventory_id="inv-cr1", run_id="run-cr1", recorded_at_utc=T_OLD,
        expected_page_ids=["page-1"], declared_total_pages=1, declared_total_conflicts=1,
    )
    assert cr.evaluate_contradiction_resolution(**b_old)["verdict"] == "unknown_incomplete"

    b_fut = _complete_bundle()
    b_fut["page_inventory"] = cr.build_page_inventory(
        inventory_id="inv-cr1", run_id="run-cr1", recorded_at_utc=T_FUT,
        expected_page_ids=["page-1"], declared_total_pages=1, declared_total_conflicts=1,
    )
    assert cr.evaluate_contradiction_resolution(**b_fut)["verdict"] == "blocked_resolution_violation"


def test_inventory_completeness_and_metamorphic_probes() -> None:
    # Out-of-inventory block kind & edit action alias/case variant refused.
    b_bk = _complete_bundle()
    bad_blocks = [_mk_block("blk-1", "Overview", "Subject-1 runs offline checks.", kind="callout")]
    b_bk["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=T_1,
        page_status="contradicted", claim_a=b_bk["conflicts"][0]["claim_a"],
        claim_b=b_bk["conflicts"][0]["claim_b"], pre_edit_blocks=bad_blocks,
    )
    assert "out_of_inventory_block_kind_refused" in cr.evaluate_contradiction_resolution(**b_bk)["refusals"]

    b_ea = _complete_bundle()
    pre = b_ea["conflicts"][0]["pre_edit_blocks"]
    b_ea["edit_proposals"][0] = cr.build_edit_proposal(
        proposal_id="pr-1", run_id="run-cr1", conflict_id="cf-1", page_id="page-1",
        recorded_at_utc=T_1, bound_page_digest=b_ea["conflicts"][0]["page_digest"],
        block_edits=[
            {"block_id": "blk-1", "action": "INCLUDE", "reason": "Include overview block.", "target_block_digest": cr.compute_block_digest(pre[0])},
            {"block_id": "blk-2", "action": "keep", "reason": "Keep notes block.", "target_block_digest": cr.compute_block_digest(pre[1])},
        ],
    )
    assert "out_of_inventory_edit_action_refused" in cr.evaluate_contradiction_resolution(**b_ea)["refusals"]

    # Ghost post-edit sentence => unknown_incomplete (never clean).
    b_gh = _complete_bundle()
    post_gh = [
        _mk_block("blk-1", "Overview", "Subject-1 runs offline checks. Each run writes a sealed receipt. Unrequested ghost sentence."),
        _mk_block("blk-2", "Notes", "Case-A preserves both conflicting claims with source lines."),
    ]
    post_gh_dig = cr.compute_page_digest(post_gh)
    b_gh["executions"][0] = cr.build_execution_record(
        execution_id="ex-1", run_id="run-cr1", conflict_id="cf-1", proposal_id="pr-1", approval_id="ap-1",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=b_gh["conflicts"][0]["page_digest"],
        post_edit_blocks=post_gh,
        relint_attempts=[_mk_attempt(post_gh_dig, 1, True, "Clean re-lint passed.", T_3)],
        promoted=True,
    )
    assert cr.evaluate_contradiction_resolution(**b_gh)["verdict"] == "unknown_incomplete"

    # Inventory weakening (raised max_relint_attempts & reference_inventory drop) refused.
    b_wk = _complete_bundle()
    ref_inv = cr.build_page_inventory(
        inventory_id="inv-ref", run_id="run-cr1", recorded_at_utc=T_1,
        expected_page_ids=["page-1", "page-2"], declared_total_pages=2, declared_total_conflicts=2,
    )
    b_wk["page_inventory"] = cr.build_page_inventory(
        inventory_id="inv-cr1", run_id="run-cr1", recorded_at_utc=T_1,
        expected_page_ids=["page-1"], declared_total_pages=1, declared_total_conflicts=1,
        declared_max_relint_attempts=8,
    )
    rep_wk = cr.evaluate_contradiction_resolution(**b_wk, reference_inventory=ref_inv)
    assert "inventory_weakened_refused" in rep_wk["refusals"]
    assert "attempt_cap_weakened_refused" in rep_wk["refusals"]

    # Duplicate semantic claim under second ID refused.
    b_dc = _complete_bundle()
    b_dc["conflicts"][0] = cr.build_conflict_record(
        conflict_id="cf-1", run_id="run-cr1", page_id="page-1", recorded_at_utc=T_1,
        page_status="contradicted",
        claim_a={"claim_id": "cl-a", "text": "Subject-1 verified doc!", "source_id": "src-1", "source_line": 1},
        claim_b={"claim_id": "cl-b", "text": "subject-1  checked  record\u2019.", "source_id": "src-2", "source_line": 2},
        pre_edit_blocks=pre,
    )
    assert "duplicate_semantic_claim_refused" in cr.evaluate_contradiction_resolution(**b_dc)["refusals"]

    # Legitimately empty inventory (declared 0, no favourable claim) => unknown_incomplete, zero refusals!
    empty_inv = cr.build_page_inventory(
        inventory_id="inv-empty", run_id="run-empty", recorded_at_utc=T_1,
        expected_page_ids=[], declared_total_pages=0, declared_total_conflicts=0,
    )
    rep_emp = cr.evaluate_contradiction_resolution(
        run_id="run-empty", surface="portal_hub", node_id="node-a",
        page_inventory=empty_inv, conflicts=[], edit_proposals=[], approvals=[], executions=[], as_of_utc=AS_OF,
    )
    assert rep_emp["verdict"] == "unknown_incomplete"
    assert not rep_emp["refusals"]

    # Same empty inventory WITH favourable claim => blocked!
    rep_emp_bad = cr.evaluate_contradiction_resolution(
        run_id="run-empty", surface="portal_hub", node_id="node-a",
        page_inventory=empty_inv, conflicts=[], edit_proposals=[], approvals=[], executions=[],
        as_of_utc=AS_OF, declared_label="resolved",
    )
    assert rep_emp_bad["verdict"] == "blocked_resolution_violation"

    # Metamorphic surface-form probes:
    # Meaning-preserving transforms match.
    assert cr._semantic_text_key("Subject-1 verified doc; Subject-2 refreshed note.") == cr._semantic_text_key(
        "subject-2 updated entry;  SUBJECT-1, checked page\u2019!"
    )
    # Meaning-inverting transforms differ (role swap, scope move, negation).
    assert cr._semantic_text_key("Subject-1 overrides Subject-2") != cr._semantic_text_key("Subject-2 overrides Subject-1")
    assert cr._semantic_text_key("Only Subject-1 approved block") != cr._semantic_text_key("Subject-1 approved only block")
    assert cr._semantic_text_key("Include overview block") != cr._semantic_text_key("Do not include overview block")

    # Negation in edit reason refused; ambiguous polarity never clean; antonym swap refused.
    for neg_txt in (
        "Do not include overview block.",
        "Never include overview block.",
        "No longer include overview block.",
        "Fail to include overview block.",
        "Avoid including overview block.",
        "Refrain from including overview block.",
        "Without approval include block.",
        "Don\u2019t include overview block.",
    ):
        assert cr.analyze_text_polarity(neg_txt) == "negated", neg_txt
        b_neg = _complete_bundle()
        b_neg["edit_proposals"][0] = cr.build_edit_proposal(
            proposal_id="pr-1", run_id="run-cr1", conflict_id="cf-1", page_id="page-1",
            recorded_at_utc=T_1, bound_page_digest=b_neg["conflicts"][0]["page_digest"],
            block_edits=[
                {"block_id": "blk-1", "action": "include", "reason": neg_txt, "target_block_digest": cr.compute_block_digest(pre[0])},
                {"block_id": "blk-2", "action": "include", "reason": "Include verified notes block.", "target_block_digest": cr.compute_block_digest(pre[1])},
            ],
        )
        assert "negated_reason_or_evidence_refused" in cr.evaluate_contradiction_resolution(**b_neg)["refusals"]

    for amb_txt in ("Do not fail to include block.", "Clean block passed, not notes."):
        assert cr.analyze_text_polarity(amb_txt) == "ambiguous", amb_txt
        b_amb = _complete_bundle()
        b_amb["edit_proposals"][0] = cr.build_edit_proposal(
            proposal_id="pr-1", run_id="run-cr1", conflict_id="cf-1", page_id="page-1",
            recorded_at_utc=T_1, bound_page_digest=b_amb["conflicts"][0]["page_digest"],
            block_edits=[
                {"block_id": "blk-1", "action": "include", "reason": amb_txt, "target_block_digest": cr.compute_block_digest(pre[0])},
                {"block_id": "blk-2", "action": "include", "reason": "Include verified notes block.", "target_block_digest": cr.compute_block_digest(pre[1])},
            ],
        )
        assert cr.evaluate_contradiction_resolution(**b_amb)["verdict"] != "resolution_complete_verified"

    b_ant = _complete_bundle()
    b_ant["edit_proposals"][0] = cr.build_edit_proposal(
        proposal_id="pr-1", run_id="run-cr1", conflict_id="cf-1", page_id="page-1",
        recorded_at_utc=T_1, bound_page_digest=b_ant["conflicts"][0]["page_digest"],
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Skip this overview block.", "target_block_digest": cr.compute_block_digest(pre[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include verified notes block.", "target_block_digest": cr.compute_block_digest(pre[1])},
        ],
    )
    assert "contradictory_edit_reason_refused" in cr.evaluate_contradiction_resolution(**b_ant)["refusals"]

    # No-source export label checks.
    rep_ok = cr.evaluate_contradiction_resolution(**_complete_bundle())
    assert cr.verify_contradiction_resolution(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert cr.export_contradiction_resolver_kg_triples(rep_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert json.loads(cr.canonical_json(rep_ok))["absence_claimable"] is False


def test_item0_synthadoc3_residuals_and_benign_controls() -> None:
    """Permanent negative tests for Synthadoc #3 residuals (approval order, flag contradiction, identical provenance, corpuswide scope) + benign controls."""
    # 1. Approval / proposal / execution timestamp order must chain conflict <= proposal <= approval <= execution.
    b_ap_early = _complete_bundle()
    ap_orig = b_ap_early["approvals"][0]
    b_ap_early["approvals"][0] = cr.build_approval_record(
        approval_id=ap_orig["approval_id"],
        run_id=ap_orig["run_id"],
        proposal_id=ap_orig["proposal_id"],
        conflict_id=ap_orig["conflict_id"],
        page_id=ap_orig["page_id"],
        approver_id=ap_orig["approver_id"],
        recorded_at_utc="2026-12-29T13:20:00Z",  # before conflict/proposal T_1 (13:30)
        approved_page_digest=ap_orig["approved_page_digest"],
        approved_block_edits=ap_orig["approved_block_edits"],
    )
    rep_ap_early = cr.evaluate_contradiction_resolution(**b_ap_early)
    assert rep_ap_early["verdict"] != "resolution_complete_verified"
    assert rep_ap_early["promotion_eligible"] is False
    assert "out_of_order_lifecycle_timestamp_refused" in rep_ap_early["refusals"]
    assert any("approval_before_proposal_or_conflict" in c for c in rep_ap_early["contradictions"])
    # Verify + KG + projections preserve the blocked verdict when re-derived.
    assert cr.verify_contradiction_resolution(rep_ap_early, **b_ap_early)["verified"] is True
    kg_early = cr.export_contradiction_resolver_kg_triples(rep_ap_early, verify_source=b_ap_early)
    assert kg_early["verdict"] == "blocked_resolution_violation"
    assert cr.project_to_portal_hub(rep_ap_early, verify_source=b_ap_early)["promotion_gate_passed"] is False

    # Proposal before conflict (re-sealed).
    b_pr_early = _complete_bundle()
    pr_orig = b_pr_early["edit_proposals"][0]
    b_pr_early["edit_proposals"][0] = cr.build_edit_proposal(
        proposal_id=pr_orig["proposal_id"],
        run_id=pr_orig["run_id"],
        conflict_id=pr_orig["conflict_id"],
        page_id=pr_orig["page_id"],
        recorded_at_utc="2026-12-29T13:25:00Z",  # before conflict T_1 (13:30)
        bound_page_digest=pr_orig["bound_page_digest"],
        block_edits=pr_orig["block_edits"],
        removed_sentences=pr_orig["removed_sentences"],
    )
    rep_pr_early = cr.evaluate_contradiction_resolution(**b_pr_early)
    assert rep_pr_early["verdict"] == "blocked_resolution_violation"
    assert rep_pr_early["promotion_eligible"] is False
    assert any("proposal_before_conflict" in c for c in rep_pr_early["contradictions"])

    # Execution before approval (re-sealed).
    b_ex_early = _complete_bundle()
    ex_orig = b_ex_early["executions"][0]
    b_ex_early["executions"][0] = cr.build_execution_record(
        execution_id=ex_orig["execution_id"],
        run_id=ex_orig["run_id"],
        conflict_id=ex_orig["conflict_id"],
        proposal_id=ex_orig["proposal_id"],
        approval_id=ex_orig["approval_id"],
        page_id=ex_orig["page_id"],
        recorded_at_utc="2026-12-29T13:32:00Z",  # before approval T_2 (13:35)
        pre_write_snapshot_digest=ex_orig["pre_write_snapshot_digest"],
        post_edit_blocks=ex_orig["post_edit_blocks"],
        relint_attempts=ex_orig["relint_attempts"],
        promoted=True,
    )
    rep_ex_early = cr.evaluate_contradiction_resolution(**b_ex_early)
    assert rep_ex_early["verdict"] == "blocked_resolution_violation"
    assert rep_ex_early["promotion_eligible"] is False
    assert any("execution_before_prior_stage" in c for c in rep_ex_early["contradictions"])

    # Benign control: honestly ordered conflict <= proposal <= approval <= execution still completes.
    rep_benign_order = cr.evaluate_contradiction_resolution(**_complete_bundle())
    assert rep_benign_order["verdict"] == "resolution_complete_verified"
    assert rep_benign_order["promotion_eligible"] is True

    # 2. Mutually exclusive escalated_to_human + promoted contradiction.
    b_both_flags = _complete_bundle()
    ex_o = b_both_flags["executions"][0]
    b_both_flags["executions"][0] = cr.build_execution_record(
        execution_id=ex_o["execution_id"],
        run_id=ex_o["run_id"],
        conflict_id=ex_o["conflict_id"],
        proposal_id=ex_o["proposal_id"],
        approval_id=ex_o["approval_id"],
        page_id=ex_o["page_id"],
        recorded_at_utc=ex_o["recorded_at_utc"],
        pre_write_snapshot_digest=ex_o["pre_write_snapshot_digest"],
        post_edit_blocks=ex_o["post_edit_blocks"],
        relint_attempts=ex_o["relint_attempts"],
        promoted=True,
        escalated_to_human=True,
    )
    rep_both_flags = cr.evaluate_contradiction_resolution(**b_both_flags)
    assert rep_both_flags["verdict"] == "blocked_resolution_violation"
    assert rep_both_flags["promotion_eligible"] is False
    assert "contradictory_execution_flags_refused" in rep_both_flags["refusals"]
    assert any("escalated_and_promoted_contradiction" in c for c in rep_both_flags["contradictions"])
    # Honest blocked report verifies, while a forged clean report with both flags is rejected.
    assert cr.verify_contradiction_resolution(rep_both_flags, **b_both_flags)["verified"] is True
    forged_clean = copy.deepcopy(rep_benign_order)
    forged_clean["conflict_audits"][0]["promoted"] = True
    forged_clean["conflict_audits"][0]["escalated_to_human"] = True
    forged_clean["evaluation_seal"] = cr.compute_evaluation_seal(forged_clean)
    with pytest.raises(cr.ContradictionResolverFailure):
        cr.verify_contradiction_resolution(forged_clean)

    # Benign controls: escalated-only and promoted-only still read as themselves.
    b_esc_only = _complete_bundle()
    ex_e = b_esc_only["executions"][0]
    post_dig = ex_e["post_edit_digest"]
    b_esc_only["executions"][0] = cr.build_execution_record(
        execution_id=ex_e["execution_id"],
        run_id=ex_e["run_id"],
        conflict_id=ex_e["conflict_id"],
        proposal_id=ex_e["proposal_id"],
        approval_id=ex_e["approval_id"],
        page_id=ex_e["page_id"],
        recorded_at_utc=ex_e["recorded_at_utc"],
        pre_write_snapshot_digest=ex_e["pre_write_snapshot_digest"],
        post_edit_blocks=ex_e["post_edit_blocks"],
        relint_attempts=[_mk_attempt(post_dig, 1, False, "Re-lint failed; escalating.", T_3)],
        promoted=False,
        escalated_to_human=True,
    )
    rep_esc_only = cr.evaluate_contradiction_resolution(**b_esc_only)
    assert rep_esc_only["verdict"] == "resolution_partial"
    assert rep_esc_only["conflict_audits"][0]["status"] == "escalated"
    assert rep_esc_only["conflict_audits"][0]["escalated_to_human"] is True
    assert rep_esc_only["conflict_audits"][0]["promoted"] is False
    assert rep_benign_order["conflict_audits"][0]["promoted"] is True
    assert rep_benign_order["conflict_audits"][0]["escalated_to_human"] is False

    # 3. Identical provenance (same source_id + source_line) for opposing claims.
    b_same_prov = _complete_bundle()
    cf_o = b_same_prov["conflicts"][0]
    b_same_prov["conflicts"][0] = cr.build_conflict_record(
        conflict_id=cf_o["conflict_id"],
        run_id=cf_o["run_id"],
        page_id=cf_o["page_id"],
        recorded_at_utc=cf_o["recorded_at_utc"],
        page_status=cf_o["page_status"],
        claim_a={"claim_id": "cl-a", "text": "Subject-1 defaults to strict mode.", "source_id": "src-1", "source_line": 10},
        claim_b={"claim_id": "cl-b", "text": "Subject-1 defaults to lenient mode.", "source_id": "SRC-1", "source_line": 10},
        pre_edit_blocks=cf_o["pre_edit_blocks"],
    )
    rep_same_prov = cr.evaluate_contradiction_resolution(**b_same_prov)
    assert rep_same_prov["verdict"] == "blocked_resolution_violation"
    assert rep_same_prov["promotion_eligible"] is False
    assert "identical_claim_provenance_refused" in rep_same_prov["refusals"]
    assert any("identical_claim_provenance" in c for c in rep_same_prov["contradictions"])

    # Benign control: distinct source_id or distinct source_line still passes.
    b_diff_line = _complete_bundle()
    cf_d = b_diff_line["conflicts"][0]
    b_diff_line["conflicts"][0] = cr.build_conflict_record(
        conflict_id=cf_d["conflict_id"],
        run_id=cf_d["run_id"],
        page_id=cf_d["page_id"],
        recorded_at_utc=cf_d["recorded_at_utc"],
        page_status=cf_d["page_status"],
        claim_a={"claim_id": "cl-a", "text": "Subject-1 defaults to strict mode.", "source_id": "src-1", "source_line": 10},
        claim_b={"claim_id": "cl-b", "text": "Subject-1 defaults to lenient mode.", "source_id": "src-1", "source_line": 11},
        pre_edit_blocks=cf_d["pre_edit_blocks"],
    )
    assert cr.evaluate_contradiction_resolution(**b_diff_line)["verdict"] == "resolution_complete_verified"

    # 4. declared_scope: corpuswide on 1-conflict author-declared inventory (no reference inventory) must block.
    b_corpus_unver = _complete_bundle()
    rep_corpus_unver = cr.evaluate_contradiction_resolution(**b_corpus_unver, declared_scope="corpuswide")
    assert rep_corpus_unver["verdict"] == "blocked_resolution_violation"
    assert rep_corpus_unver["promotion_eligible"] is False
    assert "unverified_whole_scope_claim_refused" in rep_corpus_unver["refusals"]
    assert "unverified_whole_scope_without_reference_inventory" in rep_corpus_unver["contradictions"]

    # Benign control: honest corpus inventory backed by matching reference_inventory still completes.
    b_corpus_ok = _complete_bundle()
    ref_inv = cr.build_page_inventory(
        inventory_id="ref-inv-cr1",
        run_id="run-cr1",
        recorded_at_utc=T_1,
        expected_page_ids=["page-1"],
        declared_total_pages=1,
        declared_total_conflicts=1,
        declared_max_relint_attempts=3,
    )
    rep_corpus_ok = cr.evaluate_contradiction_resolution(**b_corpus_ok, reference_inventory=ref_inv, declared_scope="corpuswide")
    assert rep_corpus_ok["verdict"] == "resolution_complete_verified"
    assert rep_corpus_ok["promotion_eligible"] is True
