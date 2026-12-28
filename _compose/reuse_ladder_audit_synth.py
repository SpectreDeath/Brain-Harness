"""Synthetic generic-label fixture generator for Skills2 #3 reuse ladder audit surface."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import reuse_ladder_audit as rla

AS_OF_UTC = "2026-12-28T16:15:00Z"
T_REC = "2026-12-28T15:45:00Z"
T_FUTURE = "2027-02-01T00:00:00Z"
T_DUE_PAST = "2026-12-28T16:00:00Z"


def _dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"rla:{tag}".encode("utf-8")).hexdigest()


def _std_refs() -> list[dict[str, str]]:
    return [
        {"rung": "need_eliminated", "ref_name": "issue_spec_req", "outcome": "insufficient"},
        {"rung": "existing_codebase_reuse", "ref_name": "compose_helpers", "outcome": "not_found"},
        {"rung": "stdlib_reuse", "ref_name": "hashlib.sha256", "outcome": "reused"},
    ]


def _min_new_refs() -> list[dict[str, str]]:
    return [
        {"rung": "need_eliminated", "ref_name": "issue_spec_req", "outcome": "insufficient"},
        {"rung": "existing_codebase_reuse", "ref_name": "compose_helpers", "outcome": "not_found"},
        {"rung": "stdlib_reuse", "ref_name": "python_stdlib", "outcome": "insufficient"},
        {"rung": "platform_reuse", "ref_name": "os_platform_api", "outcome": "not_found"},
        {"rung": "installed_dep_reuse", "ref_name": "installed_pkgs", "outcome": "not_found"},
        {"rung": "one_line_change", "ref_name": "inline_patch", "outcome": "insufficient"},
        {"rung": "minimum_new_code", "ref_name": "minimal_adapter", "outcome": "reused"},
    ]


def _base_change(run_id: str) -> dict[str, Any]:
    return rla.build_change_record(
        change_id="ch-1",
        run_id=run_id,
        target_component="digest_helper",
        ladder_rung="stdlib_reuse",
        searched_rungs=["need_eliminated", "existing_codebase_reuse"],
        evidence_refs=_std_refs(),
        evidence_digest=_dig(f"{run_id}:ch1"),
        creates_new_abstraction=False,
        implementation_count=0,
        adds_new_dependency=False,
        lines_added=4,
        cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )


def _base_shortcut(run_id: str, *, ceiling: int = 1000, current: int | None = 120, due: str = T_FUTURE) -> dict[str, Any]:
    return rla.build_shortcut_record(
        shortcut_id="sh-1",
        run_id=run_id,
        change_id="ch-1",
        description="Linear scan over bounded offline manifest records.",
        ceiling_metric="record_count",
        ceiling_value=ceiling,
        current_value=current,
        upgrade_trigger="Replace linear scan with indexed dict lookup at ceiling.",
        review_due_utc=due,
        evidence_digest=_dig(f"{run_id}:sh1"),
        recorded_at_utc=T_REC,
    )


def _base_skipped(run_id: str, *, category: str = "caching", label: str = "In-memory LRU digest cache") -> dict[str, Any]:
    return rla.build_skipped_item_record(
        skipped_id="sk-1",
        run_id=run_id,
        change_id="ch-1",
        item_category=category,
        item_label=label,
        reason="Offline batch runs execute once over small manifests.",
        add_when="Add LRU cache when repeated lookups exceed 500 per run.",
        recorded_at_utc=T_REC,
    )


def make_reuse_ladder_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked reuse-ladder verdicts."""
    pol = rla.validate_policy(None)

    rid_a = "run-a-complete-minimal"
    rid_b = "run-b-partial-single-impl-abstraction"
    rid_c = "run-c-partial-expired-shortcut-ceiling"
    rid_d = "run-d-partial-expired-shortcut-due"
    rid_e = "run-e-unknown-incomplete-search"
    rid_f = "run-f-unknown-shortcut-current-missing"
    rid_g = "run-g-blocked-non-cuttable-skipped"
    rid_h = "run-h-blocked-subset-presented-whole"

    ch_b = rla.build_change_record(
        change_id="ch-1",
        run_id=rid_b,
        target_component="adapter_wrapper",
        ladder_rung="minimum_new_code",
        searched_rungs=list(rla.LADDER_RUNGS[:-1]),
        evidence_refs=_min_new_refs(),
        evidence_digest=_dig(f"{rid_b}:ch1"),
        creates_new_abstraction=True,
        implementation_count=1,
        adds_new_dependency=False,
        lines_added=32,
        cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )
    ch_e = rla.build_change_record(
        change_id="ch-1",
        run_id=rid_e,
        target_component="digest_helper",
        ladder_rung="minimum_new_code",
        searched_rungs=["stdlib_reuse"],
        evidence_refs=[{"rung": "stdlib_reuse", "ref_name": "python_stdlib", "outcome": "insufficient"}],
        evidence_digest=_dig(f"{rid_e}:ch1"),
        creates_new_abstraction=False,
        implementation_count=0,
        adds_new_dependency=False,
        lines_added=12,
        cuts_non_cuttable=False,
        recorded_at_utc=T_REC,
    )

    return {
        "schema": "portal_core.reuse_ladder_audit_manifest/1",
        "case_id": "Case-ReuseLadderAudit-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #3 reuse ladder audit across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": rid_a,
                "surface": "portal_hub",
                "changes": [_base_change(rid_a)],
                "shortcuts": [_base_shortcut(rid_a)],
                "skipped_items": [_base_skipped(rid_a)],
                "declared_total_changes": 1,
                "declared_scope": "all_changes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_b,
                "surface": "model_gateway",
                "changes": [ch_b],
                "shortcuts": [],
                "skipped_items": [_base_skipped(rid_b)],
                "declared_total_changes": 1,
                "declared_scope": "all_changes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_c,
                "surface": "portal_hub",
                "changes": [_base_change(rid_c)],
                "shortcuts": [_base_shortcut(rid_c, ceiling=100, current=100)],
                "skipped_items": [],
                "declared_total_changes": 1,
                "declared_scope": "all_changes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_d,
                "surface": "model_gateway",
                "changes": [_base_change(rid_d)],
                "shortcuts": [_base_shortcut(rid_d, ceiling=1000, current=10, due=T_DUE_PAST)],
                "skipped_items": [],
                "declared_total_changes": 1,
                "declared_scope": "all_changes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_e,
                "surface": "model_gateway",
                "changes": [ch_e],
                "shortcuts": [],
                "skipped_items": [],
                "declared_total_changes": 1,
                "declared_scope": "all_changes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_f,
                "surface": "model_gateway",
                "changes": [_base_change(rid_f)],
                "shortcuts": [_base_shortcut(rid_f, ceiling=1000, current=None)],
                "skipped_items": [],
                "declared_total_changes": 1,
                "declared_scope": "all_changes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_g,
                "surface": "policy_compile",
                "changes": [_base_change(rid_g)],
                "shortcuts": [],
                "skipped_items": [_base_skipped(rid_g, category="validation", label="Skip input validation check")],
                "declared_total_changes": 1,
                "declared_scope": "all_changes",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_h,
                "surface": "policy_compile",
                "changes": [_base_change(rid_h)],
                "shortcuts": [],
                "skipped_items": [],
                "declared_total_changes": 3,
                "declared_scope": "fleetwide",
                "declared_label": None,
                "policy": pol,
            },
        ],
    }
