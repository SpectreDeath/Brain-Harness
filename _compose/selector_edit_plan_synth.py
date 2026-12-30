"""Deterministic offline fixture synthesizer for Dasel #3 selector-bound edit plan.

Generates ``harness-portal-hub/fixtures/selector_edit_plan_manifest.json`` with
6 honest generic cases covering:
1. ``sep-a-complete`` — complete single-edit JSON plan with plan-bound consent & diff proof
2. ``sep-b-partial-multiedit`` — multi-edit JSON plan (1 applied, 1 blocked by type coercion -> partial? Wait: uses 1 delete-missing no-op + 1 applied set -> ``partial_edit_plan`` with applied/unapplied reconciled!)
3. ``sep-c-noop-delete-missing`` — honest delete of missing path (``no_op_edit_plan``)
4. ``sep-d-unknown-yaml`` — de-scoped YAML format (``unknown_unsupported_format``, never regex-parsed)
5. ``sep-e-unknown-stale-plan`` — source digest changed since plan (``unknown_stale_plan``)
6. ``sep-f-blocked-conflict`` — conflicting multi-edits on same path (``blocked_edit_plan_violation``)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import selector_edit_plan as sep
from . import unified_selector as us

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _build_inv(
    plan_id: str,
    *,
    docs: list[dict[str, Any]],
    fmts: list[dict[str, Any]],
    sdgs: list[dict[str, Any]],
    asts: list[dict[str, Any]],
    edits: list[dict[str, Any]],
    tpts: list[dict[str, Any]],
    befs: list[dict[str, Any]],
    afts: list[dict[str, Any]],
    chgs: list[dict[str, Any]],
    rems: list[dict[str, Any]],
    cnfs: list[dict[str, Any]],
    apps: list[dict[str, Any]],
    unas: list[dict[str, Any]],
    cnss: list[dict[str, Any]],
    stls: list[dict[str, Any]],
    zero_changes_expected: bool = False,
) -> dict[str, Any]:
    return sep.build_inventory_record(
        inventory_id="inv-1",
        plan_id=plan_id,
        recorded_at_utc=T_1,
        expected_document_ids=[x["document_id"] for x in docs],
        expected_format_ids=[x["format_id"] for x in fmts],
        expected_source_digest_ids=[x["digest_id"] for x in sdgs],
        expected_ast_node_ids=[x["node_id"] for x in asts],
        expected_edit_op_ids=[x["edit_id"] for x in edits],
        expected_target_path_ids=[x["path_id"] for x in tpts],
        expected_before_value_ids=[x["snapshot_id"] for x in befs],
        expected_after_value_ids=[x["snapshot_id"] for x in afts],
        expected_changed_path_ids=[x["change_id"] for x in chgs],
        expected_unchanged_remainder_ids=[x["remainder_id"] for x in rems],
        expected_conflicting_edit_ids=[x["conflict_id"] for x in cnfs],
        expected_applied_ids=[x["step_id"] for x in apps],
        expected_unapplied_ids=[x["step_id"] for x in unas],
        expected_consent_bound_ids=[x["consent_id"] for x in cnss],
        expected_stale_plan_ids=[x["stale_id"] for x in stls],
        zero_changes_expected=zero_changes_expected,
    )


def _case_a_complete() -> dict[str, Any]:
    pid = "sep-a-complete"
    src = '{"count": 10, "label": "Subject-1"}'
    src_dig = us.compute_text_digest(src)
    after_doc = {"count": 11, "label": "Subject-1"}
    after_dig = us.compute_text_digest(sep._canonical_json(after_doc))
    rem_dig = sep.compute_remainder_digest({"$.label": "Subject-1"})
    fmts = [sep.build_format_record(format_id="fmt-1", plan_id=pid, format_name="json", recorded_at_utc=T_1)]
    asts, _ = us.parse_selector_ast("$.count", query_id=pid, recorded_at_utc=T_1)
    docs = [
        sep.build_document_record(
            document_id="doc-1", plan_id=pid, label="Document doc-1", format_id="fmt-1", format_name="json",
            source_text=src, source_digest=src_dig, expected_digest=src_dig, declared_after_digest=after_dig,
            rationale_text="Document doc-1 edit plan preview verified and reconciled.", recorded_at_utc=T_1,
        )
    ]
    sdgs = [sep.build_source_digest_record(digest_id="sdg-1", plan_id=pid, document_id="doc-1", source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1)]
    edits = [
        sep.build_edit_op_record(
            edit_id="ed-1", plan_id=pid, document_id="doc-1", order=1, operation="set",
            selector_expr="$.count", target_path="$.count", declared_type="int",
            has_new_value=True, new_value=11,
            rationale_text="Edit ed-1 verified and bound to declared selector path.", recorded_at_utc=T_1,
        )
    ]
    tpts = [sep.build_target_path_record(path_id="tp-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", target_path="$.count", recorded_at_utc=T_1)]
    befs = [sep.build_value_snapshot_record(snapshot_id="bef-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", role="before", exists=True, value_type="int", value_digest=sep.compute_value_digest(10), recorded_at_utc=T_1)]
    afts = [sep.build_value_snapshot_record(snapshot_id="aft-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", role="after", exists=True, value_type="int", value_digest=sep.compute_value_digest(11), recorded_at_utc=T_1)]
    chgs = [sep.build_changed_path_record(change_id="chg-1", plan_id=pid, document_id="doc-1", path="$.count", operation="set", before_type="int", after_type="int", recorded_at_utc=T_1)]
    rems = [sep.build_unchanged_remainder_record(remainder_id="rem-1", plan_id=pid, document_id="doc-1", paths=["$.label"], remainder_digest=rem_dig, recorded_at_utc=T_1)]
    apps = [sep.build_apply_step_record(step_id="stp-1", plan_id=pid, edit_id="ed-1", status="applied", reason_text="Edit applied in preview.", recorded_at_utc=T_1)]
    p_dig = sep.compute_plan_digest(plan_id=pid, documents=docs, edit_ops=edits)
    cnss = [sep.build_consent_record(consent_id="cns-1", plan_id=pid, plan_digest=p_dig, approver_id="reviewer-1", approved=True, recorded_at_utc=T_1)]
    return {
        "plan_id": pid, "surface": "portal_hub", "inventory": _build_inv(pid, docs=docs, fmts=fmts, sdgs=sdgs, asts=asts, edits=edits, tpts=tpts, befs=befs, afts=afts, chgs=chgs, rems=rems, cnfs=[], apps=apps, unas=[], cnss=cnss, stls=[]),
        "formats": fmts, "source_digests": sdgs, "ast_nodes": asts, "documents": docs, "edit_ops": edits,
        "target_paths": tpts, "before_values": befs, "after_values": afts, "changed_paths": chgs, "unchanged_remainders": rems,
        "conflicting_edits": [], "applied_records": apps, "unapplied_records": [], "consent_records": cnss, "stale_plan_records": [],
        "declared_label": None, "declared_scope": "bounded_case", "absence_claimed": False, "apply_requested": False,
    }


def _case_b_partial_multiedit() -> dict[str, Any]:
    pid = "sep-b-partial-multiedit"
    src = '{"count": 10, "label": "Subject-1"}'
    src_dig = us.compute_text_digest(src)
    after_doc = {"count": 11, "label": "Subject-1"}
    after_dig = us.compute_text_digest(sep._canonical_json(after_doc))
    rem_dig = sep.compute_remainder_digest({"$.label": "Subject-1"})
    fmts = [sep.build_format_record(format_id="fmt-1", plan_id=pid, format_name="json", recorded_at_utc=T_1)]
    asts, _ = us.parse_selector_ast("$.count", query_id=pid, recorded_at_utc=T_1)
    docs = [
        sep.build_document_record(
            document_id="doc-1", plan_id=pid, label="Document doc-1", format_id="fmt-1", format_name="json",
            source_text=src, source_digest=src_dig, expected_digest=src_dig, declared_after_digest=after_dig,
            rationale_text="Document doc-1 edit plan preview verified and reconciled.", recorded_at_utc=T_1,
        )
    ]
    sdgs = [sep.build_source_digest_record(digest_id="sdg-1", plan_id=pid, document_id="doc-1", source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1)]
    edits = [
        sep.build_edit_op_record(
            edit_id="ed-1", plan_id=pid, document_id="doc-1", order=1, operation="set",
            selector_expr="$.count", target_path="$.count", declared_type="int",
            has_new_value=True, new_value=11,
            rationale_text="Edit ed-1 verified and bound to declared selector path.", recorded_at_utc=T_1,
        ),
        sep.build_edit_op_record(
            edit_id="ed-2", plan_id=pid, document_id="doc-1", order=2, operation="delete",
            selector_expr="$.absent_key", target_path="$.absent_key",
            rationale_text="Edit ed-2 verified and bound to declared selector path.", recorded_at_utc=T_1,
        ),
    ]
    tpts = [
        sep.build_target_path_record(path_id="tp-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", target_path="$.count", recorded_at_utc=T_1),
        sep.build_target_path_record(path_id="tp-2", plan_id=pid, document_id="doc-1", edit_id="ed-2", target_path="$.absent_key", recorded_at_utc=T_1),
    ]
    befs = [
        sep.build_value_snapshot_record(snapshot_id="bef-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", role="before", exists=True, value_type="int", value_digest=sep.compute_value_digest(10), recorded_at_utc=T_1),
        sep.build_value_snapshot_record(snapshot_id="bef-2", plan_id=pid, document_id="doc-1", edit_id="ed-2", role="before", exists=False, value_type="missing", value_digest=sep.compute_value_digest(None, exists=False), recorded_at_utc=T_1),
    ]
    afts = [
        sep.build_value_snapshot_record(snapshot_id="aft-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", role="after", exists=True, value_type="int", value_digest=sep.compute_value_digest(11), recorded_at_utc=T_1),
        sep.build_value_snapshot_record(snapshot_id="aft-2", plan_id=pid, document_id="doc-1", edit_id="ed-2", role="after", exists=False, value_type="missing", value_digest=sep.compute_value_digest(None, exists=False), recorded_at_utc=T_1),
    ]
    chgs = [sep.build_changed_path_record(change_id="chg-1", plan_id=pid, document_id="doc-1", path="$.count", operation="set", before_type="int", after_type="int", recorded_at_utc=T_1)]
    rems = [sep.build_unchanged_remainder_record(remainder_id="rem-1", plan_id=pid, document_id="doc-1", paths=["$.label"], remainder_digest=rem_dig, recorded_at_utc=T_1)]
    apps = [sep.build_apply_step_record(step_id="stp-1", plan_id=pid, edit_id="ed-1", status="applied", reason_text="Edit applied in preview.", recorded_at_utc=T_1)]
    unas = [sep.build_apply_step_record(step_id="stp-2", plan_id=pid, edit_id="ed-2", status="no_op", reason_text="Delete target missing.", recorded_at_utc=T_1)]
    p_dig = sep.compute_plan_digest(plan_id=pid, documents=docs, edit_ops=edits)
    cnss = [sep.build_consent_record(consent_id="cns-1", plan_id=pid, plan_digest=p_dig, approver_id="reviewer-1", approved=True, recorded_at_utc=T_1)]
    return {
        "plan_id": pid, "surface": "portal_hub", "inventory": _build_inv(pid, docs=docs, fmts=fmts, sdgs=sdgs, asts=asts, edits=edits, tpts=tpts, befs=befs, afts=afts, chgs=chgs, rems=rems, cnfs=[], apps=apps, unas=unas, cnss=cnss, stls=[]),
        "formats": fmts, "source_digests": sdgs, "ast_nodes": asts, "documents": docs, "edit_ops": edits,
        "target_paths": tpts, "before_values": befs, "after_values": afts, "changed_paths": chgs, "unchanged_remainders": rems,
        "conflicting_edits": [], "applied_records": apps, "unapplied_records": unas, "consent_records": cnss, "stale_plan_records": [],
        "declared_label": None, "declared_scope": "bounded_case", "absence_claimed": False, "apply_requested": False,
    }


def _case_c_noop_delete_missing() -> dict[str, Any]:
    pid = "sep-c-noop-delete-missing"
    src = '{"label": "Subject-1"}'
    src_dig = us.compute_text_digest(src)
    after_dig = us.compute_text_digest(sep._canonical_json({"label": "Subject-1"}))
    rem_dig = sep.compute_remainder_digest({"$.label": "Subject-1"})
    fmts = [sep.build_format_record(format_id="fmt-1", plan_id=pid, format_name="json", recorded_at_utc=T_1)]
    asts, _ = us.parse_selector_ast("$.missing", query_id=pid, recorded_at_utc=T_1)
    docs = [
        sep.build_document_record(
            document_id="doc-1", plan_id=pid, label="Document doc-1", format_id="fmt-1", format_name="json",
            source_text=src, source_digest=src_dig, expected_digest=src_dig, declared_after_digest=after_dig,
            rationale_text="Document doc-1 edit plan preview verified and reconciled.", recorded_at_utc=T_1,
        )
    ]
    sdgs = [sep.build_source_digest_record(digest_id="sdg-1", plan_id=pid, document_id="doc-1", source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1)]
    edits = [
        sep.build_edit_op_record(
            edit_id="ed-1", plan_id=pid, document_id="doc-1", order=1, operation="delete",
            selector_expr="$.missing", target_path="$.missing",
            rationale_text="Edit ed-1 verified and bound to declared selector path.", recorded_at_utc=T_1,
        )
    ]
    tpts = [sep.build_target_path_record(path_id="tp-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", target_path="$.missing", recorded_at_utc=T_1)]
    befs = [sep.build_value_snapshot_record(snapshot_id="bef-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", role="before", exists=False, value_type="missing", value_digest=sep.compute_value_digest(None, exists=False), recorded_at_utc=T_1)]
    afts = [sep.build_value_snapshot_record(snapshot_id="aft-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", role="after", exists=False, value_type="missing", value_digest=sep.compute_value_digest(None, exists=False), recorded_at_utc=T_1)]
    rems = [sep.build_unchanged_remainder_record(remainder_id="rem-1", plan_id=pid, document_id="doc-1", paths=["$.label"], remainder_digest=rem_dig, recorded_at_utc=T_1)]
    unas = [sep.build_apply_step_record(step_id="stp-1", plan_id=pid, edit_id="ed-1", status="no_op", reason_text="Delete target missing.", recorded_at_utc=T_1)]
    return {
        "plan_id": pid, "surface": "model_gateway", "inventory": _build_inv(pid, docs=docs, fmts=fmts, sdgs=sdgs, asts=asts, edits=edits, tpts=tpts, befs=befs, afts=afts, chgs=[], rems=rems, cnfs=[], apps=[], unas=unas, cnss=[], stls=[], zero_changes_expected=True),
        "formats": fmts, "source_digests": sdgs, "ast_nodes": asts, "documents": docs, "edit_ops": edits,
        "target_paths": tpts, "before_values": befs, "after_values": afts, "changed_paths": [], "unchanged_remainders": rems,
        "conflicting_edits": [], "applied_records": [], "unapplied_records": unas, "consent_records": [], "stale_plan_records": [],
        "declared_label": None, "declared_scope": "bounded_case", "absence_claimed": False, "apply_requested": False,
    }


def _case_d_unknown_yaml() -> dict[str, Any]:
    pid = "sep-d-unknown-yaml"
    src = "count: 10\n"
    src_dig = us.compute_text_digest(src)
    fmts = [sep.build_format_record(format_id="fmt-1", plan_id=pid, format_name="yaml", parser_kind="non_stdlib_descoped", recorded_at_utc=T_1)]
    asts, _ = us.parse_selector_ast("$.count", query_id=pid, recorded_at_utc=T_1)
    docs = [
        sep.build_document_record(
            document_id="doc-1", plan_id=pid, label="Document doc-1", format_id="fmt-1", format_name="yaml",
            source_text=src, source_digest=src_dig, expected_digest=src_dig,
            rationale_text="Document doc-1 edit plan preview verified and reconciled.", recorded_at_utc=T_1,
        )
    ]
    sdgs = [sep.build_source_digest_record(digest_id="sdg-1", plan_id=pid, document_id="doc-1", source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1)]
    edits = [
        sep.build_edit_op_record(
            edit_id="ed-1", plan_id=pid, document_id="doc-1", order=1, operation="set",
            selector_expr="$.count", target_path="$.count", declared_type="int",
            has_new_value=True, new_value=11,
            rationale_text="Edit ed-1 verified and bound to declared selector path.", recorded_at_utc=T_1,
        )
    ]
    tpts = [sep.build_target_path_record(path_id="tp-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", target_path="$.count", recorded_at_utc=T_1)]
    return {
        "plan_id": pid, "surface": "policy_compile", "inventory": _build_inv(pid, docs=docs, fmts=fmts, sdgs=sdgs, asts=asts, edits=edits, tpts=tpts, befs=[], afts=[], chgs=[], rems=[], cnfs=[], apps=[], unas=[], cnss=[], stls=[]),
        "formats": fmts, "source_digests": sdgs, "ast_nodes": asts, "documents": docs, "edit_ops": edits,
        "target_paths": tpts, "before_values": [], "after_values": [], "changed_paths": [], "unchanged_remainders": [],
        "conflicting_edits": [], "applied_records": [], "unapplied_records": [], "consent_records": [], "stale_plan_records": [],
        "declared_label": None, "declared_scope": "bounded_case", "absence_claimed": False, "apply_requested": False,
    }


def _case_e_unknown_stale() -> dict[str, Any]:
    pid = "sep-e-unknown-stale-plan"
    src = '{"count": 10}'
    src_dig = us.compute_text_digest(src)
    old_dig = "sha256:" + "0" * 64
    fmts = [sep.build_format_record(format_id="fmt-1", plan_id=pid, format_name="json", recorded_at_utc=T_1)]
    asts, _ = us.parse_selector_ast("$.count", query_id=pid, recorded_at_utc=T_1)
    docs = [
        sep.build_document_record(
            document_id="doc-1", plan_id=pid, label="Document doc-1", format_id="fmt-1", format_name="json",
            source_text=src, source_digest=src_dig, expected_digest=old_dig,
            rationale_text="Document doc-1 edit plan preview verified and reconciled.", recorded_at_utc=T_1,
        )
    ]
    sdgs = [sep.build_source_digest_record(digest_id="sdg-1", plan_id=pid, document_id="doc-1", source_digest=src_dig, observed_digest=old_dig, recorded_at_utc=T_1)]
    edits = [
        sep.build_edit_op_record(
            edit_id="ed-1", plan_id=pid, document_id="doc-1", order=1, operation="set",
            selector_expr="$.count", target_path="$.count", declared_type="int",
            has_new_value=True, new_value=11,
            rationale_text="Edit ed-1 verified and bound to declared selector path.", recorded_at_utc=T_1,
        )
    ]
    tpts = [sep.build_target_path_record(path_id="tp-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", target_path="$.count", recorded_at_utc=T_1)]
    stls = [sep.build_stale_plan_record(stale_id="stl-1", plan_id=pid, document_id="doc-1", source_digest=src_dig, observed_digest=old_dig, reason_text="Source changed since plan.", recorded_at_utc=T_1)]
    return {
        "plan_id": pid, "surface": "model_gateway", "inventory": _build_inv(pid, docs=docs, fmts=fmts, sdgs=sdgs, asts=asts, edits=edits, tpts=tpts, befs=[], afts=[], chgs=[], rems=[], cnfs=[], apps=[], unas=[], cnss=[], stls=stls),
        "formats": fmts, "source_digests": sdgs, "ast_nodes": asts, "documents": docs, "edit_ops": edits,
        "target_paths": tpts, "before_values": [], "after_values": [], "changed_paths": [], "unchanged_remainders": [],
        "conflicting_edits": [], "applied_records": [], "unapplied_records": [], "consent_records": [], "stale_plan_records": stls,
        "declared_label": None, "declared_scope": "bounded_case", "absence_claimed": False, "apply_requested": False,
    }


def _case_f_blocked_conflict() -> dict[str, Any]:
    pid = "sep-f-blocked-conflict"
    src = '{"count": 10}'
    src_dig = us.compute_text_digest(src)
    fmts = [sep.build_format_record(format_id="fmt-1", plan_id=pid, format_name="json", recorded_at_utc=T_1)]
    asts, _ = us.parse_selector_ast("$.count", query_id=pid, recorded_at_utc=T_1)
    docs = [
        sep.build_document_record(
            document_id="doc-1", plan_id=pid, label="Document doc-1", format_id="fmt-1", format_name="json",
            source_text=src, source_digest=src_dig, expected_digest=src_dig,
            rationale_text="Document doc-1 edit plan preview verified and reconciled.", recorded_at_utc=T_1,
        )
    ]
    sdgs = [sep.build_source_digest_record(digest_id="sdg-1", plan_id=pid, document_id="doc-1", source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1)]
    edits = [
        sep.build_edit_op_record(
            edit_id="ed-1", plan_id=pid, document_id="doc-1", order=1, operation="set",
            selector_expr="$.count", target_path="$.count", declared_type="int",
            has_new_value=True, new_value=11,
            rationale_text="Edit ed-1 verified and bound to declared selector path.", recorded_at_utc=T_1,
        ),
        sep.build_edit_op_record(
            edit_id="ed-2", plan_id=pid, document_id="doc-1", order=2, operation="delete",
            selector_expr="$.count", target_path="$.count",
            rationale_text="Edit ed-2 verified and bound to declared selector path.", recorded_at_utc=T_1,
        ),
    ]
    tpts = [
        sep.build_target_path_record(path_id="tp-1", plan_id=pid, document_id="doc-1", edit_id="ed-1", target_path="$.count", recorded_at_utc=T_1),
        sep.build_target_path_record(path_id="tp-2", plan_id=pid, document_id="doc-1", edit_id="ed-2", target_path="$.count", recorded_at_utc=T_1),
    ]
    cnfs = [sep.build_conflict_record(conflict_id="cnf-1", plan_id=pid, document_id="doc-1", path="$.count", edit_ids=["ed-1", "ed-2"], reason_text="Conflicting edits on $.count.", recorded_at_utc=T_1)]
    return {
        "plan_id": pid, "surface": "policy_compile", "inventory": _build_inv(pid, docs=docs, fmts=fmts, sdgs=sdgs, asts=asts, edits=edits, tpts=tpts, befs=[], afts=[], chgs=[], rems=[], cnfs=cnfs, apps=[], unas=[], cnss=[], stls=[]),
        "formats": fmts, "source_digests": sdgs, "ast_nodes": asts, "documents": docs, "edit_ops": edits,
        "target_paths": tpts, "before_values": [], "after_values": [], "changed_paths": [], "unchanged_remainders": [],
        "conflicting_edits": cnfs, "applied_records": [], "unapplied_records": [], "consent_records": [], "stale_plan_records": [],
        "declared_label": None, "declared_scope": "bounded_case", "absence_claimed": False, "apply_requested": False,
    }


def make_selector_edit_plan_manifest() -> dict[str, Any]:
    return {
        "schema": "portal_core.sep_manifest/1",
        "case_id": "Case-SelectorEditPlan-1",
        "as_of_utc": AS_OF,
        "node_id": "node-portal-hub-1",
        "notes": "Offline Dasel #3 selector-bound edit plan fixture (stdlib only; YAML/HCL/KDL de-scoped; no write without plan-bound consent; absence_claimable=false).",
        "cases": [
            _case_a_complete(),
            _case_b_partial_multiedit(),
            _case_c_noop_delete_missing(),
            _case_d_unknown_yaml(),
            _case_e_unknown_stale(),
            _case_f_blocked_conflict(),
        ],
    }


def write_fixture(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(make_selector_edit_plan_manifest(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return p


if __name__ == "__main__":
    out = write_fixture(Path(__file__).resolve().parents[1] / "harness-portal-hub" / "fixtures" / "selector_edit_plan_manifest.json")
    print(out)
