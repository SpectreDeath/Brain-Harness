"""Synthetic generic-label fixture generator for Strata #3 side-request slot protection + shared-prefix batching."""

from __future__ import annotations

from typing import Any

from _compose import slot_protection as sp

AS_OF_UTC = "2026-12-26T12:00:00Z"
FRESH_TS = "2026-12-26T11:50:00Z"
DIG_PFX_A = "sha256:" + ("a" * 64)
DIG_STEP_1 = "sha256:" + ("1" * 64)
DIG_STEP_2 = "sha256:" + ("2" * 64)
DIG_STEP_3 = "sha256:" + ("3" * 64)


def _std_slots() -> list[dict[str, Any]]:
    return [
        {
            "schema": sp.SLOT_SPEC_SCHEMA,
            "slot_id": "slot-0",
            "slot_role": "main",
            "capacity_tokens": 8192,
            "is_primary_main": True,
        },
        {
            "schema": sp.SLOT_SPEC_SCHEMA,
            "slot_id": "slot-main-1",
            "slot_role": "main",
            "capacity_tokens": 8192,
        },
        {
            "schema": sp.SLOT_SPEC_SCHEMA,
            "slot_id": "slot-side-1",
            "slot_role": "side",
            "capacity_tokens": 1024,
        },
    ]


def make_slot_protection_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering all required Strata #3 Item 2 scenarios."""
    # (a) Side summary & triage flood does not evict main working set in slot-0
    case_a_reqs = [
        sp.build_request_record(
            request_id=f"case-a-side-{i}",
            session_id=f"sess-subject-side-{i}",
            step=i,
            recorded_at_utc=FRESH_TS,
            declared_class="side_summary" if i % 2 == 1 else "side_triage",
            declared_role="side",
            payload_tokens=400,
            turn_count=1,
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        )
        for i in range(1, 6)
    ]
    case_a_reqs.append(
        sp.build_request_record(
            request_id="case-a-main-hit",
            session_id="sess-subject-main-1",
            step=6,
            recorded_at_utc=FRESH_TS,
            declared_class="main_chat",
            declared_role="main",
            payload_tokens=6000,
            turn_count=10,
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        )
    )

    # (b) Patchbay session graph: 3 parallel steps share mounted knowledge/skills prefix (paid once) + side approval
    patchbay_graph_b = {
        "schema": "gov_core.patchbay_graph/1",
        "nodes": [
            {
                "node_id": "step-par-1",
                "node_type": "step",
                "session_id": "sess-subject-par-1",
                "step": 1,
                "recorded_at_utc": FRESH_TS,
                "declared_class": "main_work",
                "declared_role": "main",
                "payload_tokens": 1500,
                "turn_count": 2,
                "batch_id": "batch-case-b",
                "prefix_id": "pfx-skills-case-b",
                "prefix_digest": DIG_PFX_A,
                "shared_prefix_tokens": 1200,
            },
            {
                "node_id": "step-par-2",
                "node_type": "step",
                "session_id": "sess-subject-par-2",
                "step": 1,
                "recorded_at_utc": FRESH_TS,
                "declared_class": "main_work",
                "declared_role": "main",
                "payload_tokens": 1500,
                "turn_count": 2,
                "batch_id": "batch-case-b",
                "prefix_id": "pfx-skills-case-b",
                "prefix_digest": DIG_PFX_A,
                "shared_prefix_tokens": 1200,
            },
            {
                "node_id": "step-par-3",
                "node_type": "step",
                "session_id": "sess-subject-par-3",
                "step": 1,
                "recorded_at_utc": FRESH_TS,
                "declared_class": "main_work",
                "declared_role": "main",
                "payload_tokens": 1500,
                "turn_count": 2,
                "batch_id": "batch-case-b",
                "prefix_id": "pfx-skills-case-b",
                "prefix_digest": DIG_PFX_A,
                "shared_prefix_tokens": 1200,
            },
            {
                "node_id": "approval-triage-1",
                "node_type": "approval",
                "session_id": "sess-subject-appr-1",
                "step": 2,
                "recorded_at_utc": FRESH_TS,
                "declared_class": "side_safety_check",
                "declared_role": "side",
                "payload_tokens": 256,
                "turn_count": 1,
            },
        ],
    }

    # (c) LRU + Strata #1 main-tier policy protects recent main in slot-0, evicts older main in slot-main-1
    case_c_reqs = [
        sp.build_request_record(
            request_id="case-c-new-main",
            session_id="sess-subject-main-new",
            step=21,
            recorded_at_utc=FRESH_TS,
            declared_class="main_work",
            declared_role="main",
            payload_tokens=5000,
            turn_count=4,
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
        sp.build_request_record(
            request_id="case-c-recent-hit",
            session_id="sess-subject-main-recent",
            step=22,
            recorded_at_utc=FRESH_TS,
            declared_class="main_chat",
            declared_role="main",
            payload_tokens=6000,
            turn_count=12,
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
    ]

    # (d) Shape over label: oversize side reclassified to main + main-labelled side denied protection
    case_d_reqs = [
        sp.build_request_record(
            request_id="case-d-oversize-side",
            session_id="sess-subject-oversize-side",
            step=1,
            recorded_at_utc=FRESH_TS,
            declared_class="side_summary",
            declared_role="side",
            payload_tokens=4096,
            turn_count=1,
            declared_label="side",
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
        sp.build_request_record(
            request_id="case-d-fake-main-side",
            session_id="sess-subject-tiny-title",
            step=2,
            recorded_at_utc=FRESH_TS,
            declared_class="side_title",
            declared_role="main",
            payload_tokens=180,
            turn_count=1,
            declared_label="protected",
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
        sp.build_request_record(
            request_id="case-d-main-hit",
            session_id="sess-subject-main-1",
            step=3,
            recorded_at_utc=FRESH_TS,
            declared_class="main_chat",
            declared_role="main",
            payload_tokens=6000,
            turn_count=10,
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
    ]

    # (e) Lookup miss reads unknown/partial with absence_claimable=false (favourable label contradicted)
    case_e_reqs = [
        sp.build_request_record(
            request_id="case-e-miss-lookup",
            session_id="sess-subject-absent",
            step=1,
            recorded_at_utc=FRESH_TS,
            declared_class="main_chat",
            declared_role="main",
            payload_tokens=4096,
            turn_count=5,
            access_mode="lookup_only",
            declared_label="verified",
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
    ]

    # (f) Side slot overflow (payload > side slot cap, <= side_max) rejected, never spills into main
    case_f_reqs = [
        sp.build_request_record(
            request_id="case-f-side-overflow",
            session_id="sess-subject-side-big",
            step=1,
            recorded_at_utc=FRESH_TS,
            declared_class="side_summary",
            declared_role="side",
            payload_tokens=1536,
            turn_count=1,
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
        sp.build_request_record(
            request_id="case-f-main-hit",
            session_id="sess-subject-main-1",
            step=2,
            recorded_at_utc=FRESH_TS,
            declared_class="main_chat",
            declared_role="main",
            payload_tokens=6000,
            turn_count=10,
            source_surface="context_economizer",
            fleet_id="fleet-ctx-1",
        ),
    ]

    return {
        "schema": "ctx_core.slot_protection_manifest/1",
        "case_id": "Case-SlotProtect-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-ctx-1",
        "notes": "Synthetic generic-label fixture for side-request slot protection and shared-prefix batching (Strata #3).",
        "cases": [
            {
                "case_id": "case-a-side-summary-protects-main",
                "surface": "context_economizer",
                "slots": _std_slots(),
                "initial_residents": [
                    {
                        "schema": sp.RESIDENT_SCHEMA,
                        "session_id": "sess-subject-main-1",
                        "slot_id": "slot-0",
                        "payload_tokens": 6000,
                        "last_use_step": 0,
                        "hit_count": 5,
                        "turn_count": 10,
                        "declared_class": "main_chat",
                    }
                ],
                "requests": case_a_reqs,
            },
            {
                "case_id": "case-b-parallel-shared-prefix-pays-once",
                "surface": "patchbay_session_graph",
                "slots": _std_slots(),
                "patchbay_graph": patchbay_graph_b,
            },
            {
                "case_id": "case-c-lru-protects-recent-main",
                "surface": "context_economizer",
                "slots": _std_slots(),
                "initial_residents": [
                    {
                        "schema": sp.RESIDENT_SCHEMA,
                        "session_id": "sess-subject-main-recent",
                        "slot_id": "slot-0",
                        "payload_tokens": 6000,
                        "last_use_step": 20,
                        "hit_count": 8,
                        "turn_count": 12,
                        "declared_class": "main_chat",
                    },
                    {
                        "schema": sp.RESIDENT_SCHEMA,
                        "session_id": "sess-subject-main-older",
                        "slot_id": "slot-main-1",
                        "payload_tokens": 6000,
                        "last_use_step": 2,
                        "hit_count": 1,
                        "turn_count": 4,
                        "declared_class": "main_chat",
                    },
                ],
                "requests": case_c_reqs,
            },
            {
                "case_id": "case-d-oversize-side-reclassified",
                "surface": "context_economizer",
                "slots": _std_slots(),
                "initial_residents": [
                    {
                        "schema": sp.RESIDENT_SCHEMA,
                        "session_id": "sess-subject-main-1",
                        "slot_id": "slot-0",
                        "payload_tokens": 6000,
                        "last_use_step": 0,
                        "hit_count": 5,
                        "turn_count": 10,
                        "declared_class": "main_chat",
                    }
                ],
                "requests": case_d_reqs,
                "declared_label": "clean",
            },
            {
                "case_id": "case-e-miss-reads-unknown",
                "surface": "context_economizer",
                "slots": _std_slots(),
                "requests": case_e_reqs,
                "declared_label": "verified",
            },
            {
                "case_id": "case-f-side-overflow-no-spill",
                "surface": "context_economizer",
                "slots": _std_slots(),
                "initial_residents": [
                    {
                        "schema": sp.RESIDENT_SCHEMA,
                        "session_id": "sess-subject-main-1",
                        "slot_id": "slot-0",
                        "payload_tokens": 6000,
                        "last_use_step": 0,
                        "hit_count": 5,
                        "turn_count": 10,
                        "declared_class": "main_chat",
                    }
                ],
                "requests": case_f_reqs,
            },
        ],
    }
