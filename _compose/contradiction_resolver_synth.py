"""Deterministic synthetic fixture generator for Synthadoc #3 contradiction resolver."""

from __future__ import annotations

from typing import Any

from _compose import contradiction_resolver as cr

AS_OF = "2026-12-29T14:00:00Z"
T_1 = "2026-12-29T13:30:00Z"
T_2 = "2026-12-29T13:35:00Z"
T_3 = "2026-12-29T13:40:00Z"


def _blk(block_id: str, heading: str | None, text: str, kind: str = "paragraph") -> dict[str, Any]:
    return {"block_id": block_id, "block_kind": kind, "heading": heading, "text": text}


def _att(post_dig: str, num: int, passed: bool, evidence: str, ts: str = T_3) -> dict[str, Any]:
    return {
        "attempt_num": num,
        "lint_passed": passed,
        "lint_digest": cr.compute_lint_digest(post_dig, passed, evidence),
        "evidence_text": evidence,
        "recorded_at_utc": ts,
    }


def _inv(run_id: str, page_ids: list[str], total_cf: int = 1, max_att: int = 3) -> dict[str, Any]:
    return cr.build_page_inventory(
        inventory_id=f"inv-{run_id}",
        run_id=run_id,
        recorded_at_utc=T_1,
        expected_page_ids=page_ids,
        declared_total_pages=len(page_ids),
        declared_total_conflicts=total_cf,
        declared_max_relint_attempts=max_att,
    )


def _claims() -> tuple[dict[str, Any], dict[str, Any]]:
    return (
        {"claim_id": "cl-a", "text": "Subject-1 defaults to strict validation mode.", "source_id": "src-1", "source_line": 12},
        {"claim_id": "cl-b", "text": "Subject-1 defaults to lenient validation mode.", "source_id": "src-2", "source_line": 27},
    )


def make_contradiction_resolver_manifest() -> dict[str, Any]:
    cl_a, cl_b = _claims()

    # Case A: honest complete single-block-pair resolution with clean re-lint.
    rid_a = "run-a-complete-resolved"
    pre_a = [
        _blk("blk-1", "Overview", "Subject-1 runs offline checks. Each run writes a sealed receipt."),
        _blk("blk-2", "Notes", "Case-A preserves both conflicting claims with source lines."),
    ]
    post_a = [dict(b) for b in pre_a]
    pdig_a = cr.compute_page_digest(pre_a)
    postdig_a = cr.compute_page_digest(post_a)
    cf_a = cr.build_conflict_record(
        conflict_id="cf-a", run_id=rid_a, page_id="page-1", recorded_at_utc=T_1,
        page_status="contradicted", claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_a,
    )
    pr_a = cr.build_edit_proposal(
        proposal_id="pr-a", run_id=rid_a, conflict_id="cf-a", page_id="page-1",
        recorded_at_utc=T_1, bound_page_digest=pdig_a,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include verified overview block.", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include verified notes block.", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ap_a = cr.build_approval_record(
        approval_id="ap-a", run_id=rid_a, proposal_id="pr-a", conflict_id="cf-a", page_id="page-1",
        approver_id="reviewer-1", recorded_at_utc=T_2, approved_page_digest=pdig_a,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ex_a = cr.build_execution_record(
        execution_id="ex-a", run_id=rid_a, conflict_id="cf-a", proposal_id="pr-a", approval_id="ap-a",
        page_id="page-1", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_a,
        post_edit_blocks=post_a,
        relint_attempts=[_att(postdig_a, 1, True, "Clean re-lint passed for page-1.", T_3)],
        promoted=True,
    )
    case_a = {
        "run_id": rid_a, "surface": "portal_hub",
        "page_inventory": _inv(rid_a, ["page-1"]),
        "conflicts": [cf_a], "edit_proposals": [pr_a], "approvals": [ap_a], "executions": [ex_a],
    }

    # Case B: honest complete duplicate-section merge keeping every sentence.
    rid_b = "run-b-complete-section-merge"
    pre_b = [
        _blk("blk-1", "Summary", "First sentence from section A."),
        _blk("blk-2", "Summary", "Second sentence from section B."),
    ]
    post_b = [_blk("blk-1", "Summary", "First sentence from section A. Second sentence from section B.")]
    pdig_b = cr.compute_page_digest(pre_b)
    postdig_b = cr.compute_page_digest(post_b)
    cf_b = cr.build_conflict_record(
        conflict_id="cf-b", run_id=rid_b, page_id="page-2", recorded_at_utc=T_1,
        page_status="contradicted", claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_b,
    )
    pr_b = cr.build_edit_proposal(
        proposal_id="pr-b", run_id=rid_b, conflict_id="cf-b", page_id="page-2",
        recorded_at_utc=T_1, bound_page_digest=pdig_b,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include merged section A.", "target_block_digest": cr.compute_block_digest(pre_b[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include merged section B.", "target_block_digest": cr.compute_block_digest(pre_b[1])},
        ],
    )
    ap_b = cr.build_approval_record(
        approval_id="ap-b", run_id=rid_b, proposal_id="pr-b", conflict_id="cf-b", page_id="page-2",
        approver_id="reviewer-1", recorded_at_utc=T_2, approved_page_digest=pdig_b,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre_b[0])},
            {"block_id": "blk-2", "action": "include", "target_block_digest": cr.compute_block_digest(pre_b[1])},
        ],
    )
    ex_b = cr.build_execution_record(
        execution_id="ex-b", run_id=rid_b, conflict_id="cf-b", proposal_id="pr-b", approval_id="ap-b",
        page_id="page-2", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_b,
        post_edit_blocks=post_b,
        relint_attempts=[_att(postdig_b, 1, True, "Merged section re-lint passed cleanly.", T_3)],
        promoted=True,
    )
    case_b = {
        "run_id": rid_b, "surface": "model_gateway",
        "page_inventory": _inv(rid_b, ["page-2"]),
        "conflicts": [cf_b], "edit_proposals": [pr_b], "approvals": [ap_b], "executions": [ex_b],
    }

    # Case C: partial — skipped block remains named unresolved.
    rid_c = "run-c-partial-skipped-block"
    cf_c = cr.build_conflict_record(
        conflict_id="cf-c", run_id=rid_c, page_id="page-3", recorded_at_utc=T_1,
        page_status="contradicted", claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_a,
    )
    pr_c = cr.build_edit_proposal(
        proposal_id="pr-c", run_id=rid_c, conflict_id="cf-c", page_id="page-3",
        recorded_at_utc=T_1, bound_page_digest=pdig_a,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include overview block.", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "skip", "reason": "Leave disputed notes block unresolved.", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ap_c = cr.build_approval_record(
        approval_id="ap-c", run_id=rid_c, proposal_id="pr-c", conflict_id="cf-c", page_id="page-3",
        approver_id="reviewer-2", recorded_at_utc=T_2, approved_page_digest=pdig_a,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "skip", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ex_c = cr.build_execution_record(
        execution_id="ex-c", run_id=rid_c, conflict_id="cf-c", proposal_id="pr-c", approval_id="ap-c",
        page_id="page-3", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_a,
        post_edit_blocks=post_a,
        relint_attempts=[_att(postdig_a, 1, True, "Clean re-lint passed for page-3.", T_3)],
        promoted=False,
    )
    case_c = {
        "run_id": rid_c, "surface": "portal_hub",
        "page_inventory": _inv(rid_c, ["page-3"]),
        "conflicts": [cf_c], "edit_proposals": [pr_c], "approvals": [ap_c], "executions": [ex_c],
    }

    # Case D: partial — bounded re-lint exhaustion escalated to human with rollback restoring snapshot.
    rid_d = "run-d-partial-relint-exhausted"
    cf_d = cr.build_conflict_record(
        conflict_id="cf-d", run_id=rid_d, page_id="page-4", recorded_at_utc=T_1,
        page_status="contradicted", claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_a,
    )
    pr_d = cr.build_edit_proposal(
        proposal_id="pr-d", run_id=rid_d, conflict_id="cf-d", page_id="page-4",
        recorded_at_utc=T_1, bound_page_digest=pdig_a,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include overview block.", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include notes block.", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ap_d = cr.build_approval_record(
        approval_id="ap-d", run_id=rid_d, proposal_id="pr-d", conflict_id="cf-d", page_id="page-4",
        approver_id="reviewer-2", recorded_at_utc=T_2, approved_page_digest=pdig_a,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ex_d = cr.build_execution_record(
        execution_id="ex-d", run_id=rid_d, conflict_id="cf-d", proposal_id="pr-d", approval_id="ap-d",
        page_id="page-4", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_a,
        post_edit_blocks=post_a,
        relint_attempts=[
            _att(postdig_a, 1, False, "First re-lint found formatting conflict.", T_1),
            _att(postdig_a, 2, False, "Second re-lint found citation conflict.", T_2),
            _att(postdig_a, 3, False, "Third re-lint exhausted attempts.", T_3),
        ],
        rollback_performed=True, rollback_restored_digest=pdig_a,
        promoted=False, escalated_to_human=True,
    )
    case_d = {
        "run_id": rid_d, "surface": "policy_compile",
        "page_inventory": _inv(rid_d, ["page-4"]),
        "conflicts": [cf_d], "edit_proposals": [pr_d], "approvals": [ap_d], "executions": [ex_d],
    }

    # Case E: partial — human-reviewed active page flagged for review instead of auto-overwrite.
    rid_e = "run-e-partial-human-active-flagged"
    cf_e = cr.build_conflict_record(
        conflict_id="cf-e", run_id=rid_e, page_id="page-5", recorded_at_utc=T_1,
        page_status="active", human_reviewed=True, auto_resolve_requested=True,
        claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_a,
    )
    case_e = {
        "run_id": rid_e, "surface": "portal_hub",
        "page_inventory": _inv(rid_e, ["page-5"]),
        "conflicts": [cf_e], "edit_proposals": [], "approvals": [], "executions": [],
    }

    # Case F: unknown incomplete — missing approval record.
    rid_f = "run-f-unknown-missing-approval"
    cf_f = cr.build_conflict_record(
        conflict_id="cf-f", run_id=rid_f, page_id="page-6", recorded_at_utc=T_1,
        page_status="contradicted", claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_a,
    )
    pr_f = cr.build_edit_proposal(
        proposal_id="pr-f", run_id=rid_f, conflict_id="cf-f", page_id="page-6",
        recorded_at_utc=T_1, bound_page_digest=pdig_a,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include overview block.", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include notes block.", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    case_f = {
        "run_id": rid_f, "surface": "portal_hub",
        "page_inventory": _inv(rid_f, ["page-6"]),
        "conflicts": [cf_f], "edit_proposals": [pr_f], "approvals": [], "executions": [],
    }

    # Case G: blocked — auto-overwrite human active + sentence loss + heading mutation.
    rid_g = "run-g-blocked-loss-heading-overwrite"
    post_g = [
        _blk("blk-1", "Renamed Overview", "Subject-1 runs offline checks."),
        _blk("blk-2", "Notes", "Case-A preserves both conflicting claims with source lines."),
    ]
    postdig_g = cr.compute_page_digest(post_g)
    cf_g = cr.build_conflict_record(
        conflict_id="cf-g", run_id=rid_g, page_id="page-7", recorded_at_utc=T_1,
        page_status="active", human_reviewed=True, auto_resolve_requested=True,
        claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_a,
    )
    pr_g = cr.build_edit_proposal(
        proposal_id="pr-g", run_id=rid_g, conflict_id="cf-g", page_id="page-7",
        recorded_at_utc=T_1, bound_page_digest=pdig_a,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Include overview block.", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include notes block.", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ap_g = cr.build_approval_record(
        approval_id="ap-g", run_id=rid_g, proposal_id="pr-g", conflict_id="cf-g", page_id="page-7",
        approver_id="reviewer-1", recorded_at_utc=T_2, approved_page_digest=pdig_a,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ex_g = cr.build_execution_record(
        execution_id="ex-g", run_id=rid_g, conflict_id="cf-g", proposal_id="pr-g", approval_id="ap-g",
        page_id="page-7", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_a,
        post_edit_blocks=post_g,
        relint_attempts=[_att(postdig_g, 1, True, "Clean re-lint passed.", T_3)],
        promoted=True,
    )
    case_g = {
        "run_id": rid_g, "surface": "policy_compile",
        "page_inventory": _inv(rid_g, ["page-7"]),
        "conflicts": [cf_g], "edit_proposals": [pr_g], "approvals": [ap_g], "executions": [ex_g],
    }

    # Case H: blocked — approval scope flip + force-promote on failed re-lint + negated reason + favourable label.
    rid_h = "run-h-blocked-flip-force-promote"
    cf_h = cr.build_conflict_record(
        conflict_id="cf-h", run_id=rid_h, page_id="page-8", recorded_at_utc=T_1,
        page_status="contradicted", claim_a=cl_a, claim_b=cl_b, pre_edit_blocks=pre_a,
    )
    pr_h = cr.build_edit_proposal(
        proposal_id="pr-h", run_id=rid_h, conflict_id="cf-h", page_id="page-8",
        recorded_at_utc=T_1, bound_page_digest=pdig_a,
        block_edits=[
            {"block_id": "blk-1", "action": "include", "reason": "Do not include overview block.", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "include", "reason": "Include notes block.", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ap_h = cr.build_approval_record(
        approval_id="ap-h", run_id=rid_h, proposal_id="pr-h", conflict_id="cf-h", page_id="page-8",
        approver_id="reviewer-1", recorded_at_utc=T_2, approved_page_digest=pdig_a,
        approved_block_edits=[
            {"block_id": "blk-1", "action": "include", "target_block_digest": cr.compute_block_digest(pre_a[0])},
            {"block_id": "blk-2", "action": "skip", "target_block_digest": cr.compute_block_digest(pre_a[1])},
        ],
    )
    ex_h = cr.build_execution_record(
        execution_id="ex-h", run_id=rid_h, conflict_id="cf-h", proposal_id="pr-h", approval_id="ap-h",
        page_id="page-8", recorded_at_utc=T_3, pre_write_snapshot_digest=pdig_a,
        post_edit_blocks=post_a,
        relint_attempts=[_att(postdig_a, 1, False, "Re-lint failed check.", T_3)],
        promoted=True,
    )
    case_h = {
        "run_id": rid_h, "surface": "portal_hub", "declared_label": "resolved",
        "page_inventory": _inv(rid_h, ["page-8"]),
        "conflicts": [cf_h], "edit_proposals": [pr_h], "approvals": [ap_h], "executions": [ex_h],
    }

    return {
        "schema": "portal_core.contradiction_resolver_manifest/1",
        "case_id": "Case-ContradictionResolver-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Synthetic generic fixture for Synthadoc #3 contradiction resolver (offline records only, zero external code/text).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f, case_g, case_h],
    }
