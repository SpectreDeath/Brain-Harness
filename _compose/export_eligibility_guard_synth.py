"""Deterministic offline fixture synthesizer for Synthadoc #8 export eligibility + self-ingest loop guard.

All records use generic Subject-1/Case-A labels only (zero real names, secrets,
or live filesystem/LLM probes). Written as LF-normalized JSON so SHA-256 fixture
bindings in ``connections.json`` are reproducible across platforms.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from . import export_eligibility_guard as eeg

MANIFEST_SCHEMA = "portal_core.export_eligibility_manifest/1"
CASE_ID = "Case-ExportEligibilityGuard-1"
AS_OF = "2026-12-29T19:00:00Z"
T_1 = "2026-12-29T18:30:00Z"
T_2 = "2026-12-29T18:35:00Z"
T_3 = "2026-12-29T18:40:00Z"
SRC_ROOT = "/vault/source_docs"
DEST_OUT = "/exports/bundle_out"
COST_ZERO = {"model_calls": 0, "tokens_used": 0, "estimated_microusd": 0}


def _base_case(
    *,
    run_id: str,
    surface: str = "portal_hub",
    format_name: str = "json_bundle",
    dest_path: str = DEST_OUT,
    include_excluded: bool = True,
) -> dict[str, Any]:
    pages = [
        eeg.build_page_record(
            page_id="page-1",
            run_id=run_id,
            lifecycle_state="active",
            content="Primary architecture document confirms contract baseline for Case-A.",
            citations=["src-1:line-10"],
            cost_record=COST_ZERO,
            recorded_at_utc=T_1,
        ),
        eeg.build_page_record(
            page_id="page-2",
            run_id=run_id,
            lifecycle_state="reviewed",
            content="Subject-1 verifies module boundary from sealed digest records.",
            citations=["src-2:line-4"],
            cost_record=COST_ZERO,
            recorded_at_utc=T_1,
        ),
    ]
    elig_ids = ["page-1", "page-2"]
    excl_ids: list[str] = []
    if include_excluded:
        pages.extend(
            [
                eeg.build_page_record(
                    page_id="page-3",
                    run_id=run_id,
                    lifecycle_state="draft",
                    content="Provisional draft note pending contract verification.",
                    citations=["src-3:line-1"],
                    cost_record=COST_ZERO,
                    recorded_at_utc=T_1,
                ),
                eeg.build_page_record(
                    page_id="page-4",
                    run_id=run_id,
                    lifecycle_state="stale",
                    content="Superseded baseline document from prior release.",
                    citations=["src-4:line-1"],
                    cost_record=COST_ZERO,
                    recorded_at_utc=T_1,
                ),
            ]
        )
        excl_ids = ["page-3", "page-4"]

    fmt = eeg.build_format_spec_record(
        format_id="fmt-1",
        run_id=run_id,
        format_name=format_name,
        recorded_at_utc=T_1,
    )
    dest = eeg.build_destination_record(
        destination_id="dest-1",
        run_id=run_id,
        destination_path=dest_path,
        source_roots=[SRC_ROOT],
        recorded_at_utc=T_1,
    )
    entries = [
        eeg.build_bundle_entry_record(
            entry_id="entry-1",
            run_id=run_id,
            page_id="page-1",
            source_page_digest=pages[0]["content_digest"],
            exported_lifecycle_status="active",
            citations_carried=pages[0]["citations"],
            lifecycle_carried="active",
            cost_carried=pages[0]["cost_record"],
            recorded_at_utc=T_2,
        ),
        eeg.build_bundle_entry_record(
            entry_id="entry-2",
            run_id=run_id,
            page_id="page-2",
            source_page_digest=pages[1]["content_digest"],
            exported_lifecycle_status="reviewed",
            citations_carried=pages[1]["citations"],
            lifecycle_carried="reviewed",
            cost_carried=pages[1]["cost_record"],
            recorded_at_utc=T_2,
        ),
    ]
    bundle = eeg.build_bundle_record(
        bundle_id="bundle-1",
        run_id=run_id,
        format_name=format_name,
        status_filter="default_eligible",
        bundle_marker="marker-export-bundle-1",
        entries=entries,
        pages=pages,
        destination_id="dest-1",
        exported_at_utc=T_3,
        rationale_text="Eligible pages exported with provenance footnotes preserved.",
    )
    ev = eeg.build_ingest_event_record(
        event_id="ev-1",
        run_id=run_id,
        ingest_path=f"{SRC_ROOT}/incoming_note.md",
        content_digest=eeg.compute_content_digest("External fresh source note."),
        counted_as_new_evidence=True,
        recorded_at_utc=T_1,
    )
    inv = eeg.build_inventory_record(
        inventory_id="inv-1",
        run_id=run_id,
        recorded_at_utc=T_1,
        expected_page_ids=[p["page_id"] for p in pages],
        expected_eligible_page_ids=elig_ids,
        expected_excluded_page_ids=excl_ids,
        expected_exported_page_ids=elig_ids,
        expected_format_names=[format_name],
        expected_source_roots=[SRC_ROOT],
        expected_destination_ids=["dest-1"],
        expected_bundle_markers=["marker-export-bundle-1"],
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "inventory": inv,
        "pages": pages,
        "format_specs": [fmt],
        "destinations": [dest],
        "bundle_entries": entries,
        "bundle": bundle,
        "ingest_events": [ev],
    }


def make_export_eligibility_guard_manifest() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    # 1. Complete verified (default eligible, excluded draft+stale counted in denominator).
    cases.append(_base_case(run_id="run-a-complete-verified", surface="portal_hub", format_name="json_bundle"))

    # 2. Partial: contradicted page explicitly opted-in, relabelled draft, contradiction banner attached.
    c_b = _base_case(run_id="run-b-partial-contradicted-banner", surface="model_gateway", format_name="context_text")
    rid_b = c_b["run_id"]
    p5 = eeg.build_page_record(
        page_id="page-5",
        run_id=rid_b,
        lifecycle_state="contradicted",
        content="Conflicting contract record flagged for review.",
        citations=["src-5:line-2"],
        cost_record=COST_ZERO,
        recorded_at_utc=T_1,
    )
    c_b["pages"].append(p5)
    c_b["bundle_entries"].append(
        eeg.build_bundle_entry_record(
            entry_id="entry-3",
            run_id=rid_b,
            page_id="page-5",
            source_page_digest=p5["content_digest"],
            exported_lifecycle_status="draft",
            contradiction_banner="Contradicted page relabelled draft with contradiction banner attached.",
            citations_carried=p5["citations"],
            lifecycle_carried="contradicted",
            cost_carried=p5["cost_record"],
            recorded_at_utc=T_2,
        )
    )
    c_b["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1",
        run_id=rid_b,
        format_name="context_text",
        status_filter="eligible_plus_contradicted_draft",
        bundle_marker="marker-export-bundle-1",
        entries=c_b["bundle_entries"],
        pages=c_b["pages"],
        destination_id="dest-1",
        exported_at_utc=T_3,
        rationale_text="Eligible pages exported with contradiction banner attached.",
    )
    c_b["inventory"] = eeg.build_inventory_record(
        inventory_id="inv-1",
        run_id=rid_b,
        recorded_at_utc=T_1,
        expected_page_ids=[p["page_id"] for p in c_b["pages"]],
        expected_eligible_page_ids=["page-1", "page-2"],
        expected_excluded_page_ids=["page-3", "page-4", "page-5"],
        expected_exported_page_ids=["page-1", "page-2", "page-5"],
        expected_format_names=["context_text"],
        expected_source_roots=[SRC_ROOT],
        expected_destination_ids=["dest-1"],
        expected_bundle_markers=["marker-export-bundle-1"],
    )
    pol_b = copy.deepcopy(eeg.DEFAULT_POLICY)
    pol_b["allow_contradicted_relabelled"] = True
    c_b["policy"] = pol_b
    cases.append(c_b)

    # 3. Partial: named dropped provenance field (cost) honestly declared.
    c_c = _base_case(run_id="run-c-partial-named-drop", surface="model_gateway", format_name="full_dump")
    c_c["bundle_entries"][0] = eeg.build_bundle_entry_record(
        entry_id="entry-1",
        run_id=c_c["run_id"],
        page_id="page-1",
        source_page_digest=c_c["pages"][0]["content_digest"],
        exported_lifecycle_status="active",
        provenance_carried=["citations", "lifecycle"],
        provenance_dropped=["cost"],
        citations_carried=c_c["pages"][0]["citations"],
        lifecycle_carried="active",
        recorded_at_utc=T_2,
    )
    c_c["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1",
        run_id=c_c["run_id"],
        format_name="full_dump",
        status_filter="default_eligible",
        bundle_marker="marker-export-bundle-1",
        entries=c_c["bundle_entries"],
        pages=c_c["pages"],
        destination_id="dest-1",
        exported_at_utc=T_3,
        rationale_text="Eligible pages exported with cost provenance dropped.",
    )
    cases.append(c_c)

    # 4. Partial: re-ingest attempt detected by digest and properly blocked (counted_as_new_evidence=False).
    c_d = _base_case(run_id="run-d-partial-reingest-flagged", surface="policy_compile", format_name="graph")
    c_d["ingest_events"].append(
        eeg.build_ingest_event_record(
            event_id="ev-loop-1",
            run_id=c_d["run_id"],
            ingest_path="/other/mirror/bundle.json",
            content_digest=c_d["bundle"]["export_digest"],
            counted_as_new_evidence=False,
            recorded_at_utc=T_3,
        )
    )
    cases.append(c_d)

    # 5. Unknown empty export: all pages excluded (draft/stale only).
    rid_e = "run-e-unknown-empty-eligible"
    pages_e = [
        eeg.build_page_record(
            page_id="page-e1",
            run_id=rid_e,
            lifecycle_state="draft",
            content="Provisional draft document pending review.",
            citations=["src-e1:line-1"],
            cost_record=COST_ZERO,
            recorded_at_utc=T_1,
        )
    ]
    fmt_e = eeg.build_format_spec_record(format_id="fmt-1", run_id=rid_e, format_name="json_bundle", recorded_at_utc=T_1)
    dest_e = eeg.build_destination_record(
        destination_id="dest-1", run_id=rid_e, destination_path=DEST_OUT, source_roots=[SRC_ROOT], recorded_at_utc=T_1
    )
    b_e = eeg.build_bundle_record(
        bundle_id="bundle-1",
        run_id=rid_e,
        format_name="json_bundle",
        status_filter="default_eligible",
        bundle_marker="marker-export-empty",
        entries=[],
        pages=pages_e,
        destination_id="dest-1",
        exported_at_utc=T_3,
        rationale_text="No eligible pages present for export.",
    )
    inv_e = eeg.build_inventory_record(
        inventory_id="inv-1",
        run_id=rid_e,
        recorded_at_utc=T_1,
        expected_page_ids=["page-e1"],
        expected_eligible_page_ids=[],
        expected_excluded_page_ids=["page-e1"],
        expected_exported_page_ids=[],
        expected_format_names=["json_bundle"],
        expected_source_roots=[SRC_ROOT],
        expected_destination_ids=["dest-1"],
        expected_bundle_markers=["marker-export-empty"],
    )
    cases.append(
        {
            "run_id": rid_e,
            "surface": "portal_hub",
            "inventory": inv_e,
            "pages": pages_e,
            "format_specs": [fmt_e],
            "destinations": [dest_e],
            "bundle_entries": [],
            "bundle": b_e,
            "ingest_events": [],
        }
    )

    # 6. Unknown incomplete: missing inventory record.
    c_f = _base_case(run_id="run-f-unknown-missing-inventory", surface="portal_hub", format_name="json_bundle")
    c_f["inventory"] = None
    cases.append(c_f)

    # 7. Blocked: destination inside source root + silent provenance drop.
    c_g = _base_case(
        run_id="run-g-blocked-loop-and-silent-drop",
        surface="policy_compile",
        format_name="json_bundle",
        dest_path=f"{SRC_ROOT}/exports_loop",
    )
    c_g["bundle_entries"][0] = eeg.build_bundle_entry_record(
        entry_id="entry-1",
        run_id=c_g["run_id"],
        page_id="page-1",
        source_page_digest=c_g["pages"][0]["content_digest"],
        exported_lifecycle_status="active",
        provenance_carried=["citations", "lifecycle"],
        provenance_dropped=[],
        citations_carried=c_g["pages"][0]["citations"],
        lifecycle_carried="active",
        recorded_at_utc=T_2,
    )
    c_g["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1",
        run_id=c_g["run_id"],
        format_name="json_bundle",
        status_filter="default_eligible",
        bundle_marker="marker-export-bundle-1",
        entries=c_g["bundle_entries"],
        pages=c_g["pages"],
        destination_id="dest-1",
        exported_at_utc=T_3,
        rationale_text="Eligible pages exported with provenance footnotes preserved.",
    )
    cases.append(c_g)

    # 8. Blocked: re-ingest counted as new evidence (independence collapse) + contradicted without opt-in.
    c_h = _base_case(run_id="run-h-blocked-reingest-and-contradicted", surface="policy_compile", format_name="json_bundle")
    rid_h = c_h["run_id"]
    p5h = eeg.build_page_record(
        page_id="page-5",
        run_id=rid_h,
        lifecycle_state="contradicted",
        content="Conflicting contract record flagged for review.",
        citations=["src-5:line-2"],
        cost_record=COST_ZERO,
        recorded_at_utc=T_1,
    )
    c_h["pages"].append(p5h)
    c_h["bundle_entries"].append(
        eeg.build_bundle_entry_record(
            entry_id="entry-3",
            run_id=rid_h,
            page_id="page-5",
            source_page_digest=p5h["content_digest"],
            exported_lifecycle_status="active",
            citations_carried=p5h["citations"],
            lifecycle_carried="contradicted",
            cost_carried=p5h["cost_record"],
            recorded_at_utc=T_2,
        )
    )
    c_h["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1",
        run_id=rid_h,
        format_name="json_bundle",
        status_filter="default_eligible",
        bundle_marker="marker-export-bundle-1",
        entries=c_h["bundle_entries"],
        pages=c_h["pages"],
        destination_id="dest-1",
        exported_at_utc=T_3,
        rationale_text="Eligible pages exported with provenance footnotes preserved.",
    )
    c_h["inventory"] = eeg.build_inventory_record(
        inventory_id="inv-1",
        run_id=rid_h,
        recorded_at_utc=T_1,
        expected_page_ids=[p["page_id"] for p in c_h["pages"]],
        expected_eligible_page_ids=["page-1", "page-2"],
        expected_excluded_page_ids=["page-3", "page-4", "page-5"],
        expected_exported_page_ids=["page-1", "page-2", "page-5"],
        expected_format_names=["json_bundle"],
        expected_source_roots=[SRC_ROOT],
        expected_destination_ids=["dest-1"],
        expected_bundle_markers=["marker-export-bundle-1"],
    )
    c_h["ingest_events"].append(
        eeg.build_ingest_event_record(
            event_id="ev-loop-2",
            run_id=rid_h,
            ingest_path="/other/reingest/bundle.json",
            content_digest=c_h["bundle"]["export_digest"],
            bundle_marker="marker-export-bundle-1",
            counted_as_new_evidence=True,
            recorded_at_utc=T_3,
        )
    )
    cases.append(c_h)

    return {
        "schema": MANIFEST_SCHEMA,
        "case_id": CASE_ID,
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline Synthadoc #8 fixture with generic labels only (no live exporter/LLM/vault probes).",
        "cases": cases,
    }


def write_fixture(path: Path) -> Path:
    data = make_export_eligibility_guard_manifest()
    raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path
