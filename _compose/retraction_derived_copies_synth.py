"""Deterministic synthetic fixture generator for Synthadoc #4 sensitive-data retraction across derived copies."""

from __future__ import annotations

from typing import Any

from _compose import retraction_derived_copies as rdc

AS_OF = "2026-12-29T15:00:00Z"
T_WM_PREV = "2026-12-29T14:00:00Z"
T_1 = "2026-12-29T14:10:00Z"
T_2 = "2026-12-29T14:20:00Z"
T_3 = "2026-12-29T14:30:00Z"
T_4 = "2026-12-29T14:40:00Z"

SYNTH_CANARY_A = "sk_test_fixture0001alpha"
SYNTH_CANARY_B = "sk_test_fixture0002beta"


def _scan_matches(copies: list[dict[str, Any]], *, canary_values: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    idx = 0
    for cp in copies:
        found, _ = rdc.scan_text_for_matches(cp["content"], cp["copy_id"], canary_values=canary_values)
        for m in found:
            idx += 1
            out.append(
                {
                    "match_id": f"m-{idx}",
                    "page_id": cp["page_id"],
                    "copy_id": cp["copy_id"],
                    "pattern_class": m["pattern_class"],
                    "count": m["count"],
                    "location_digest": m["location_digest"],
                }
            )
    return out


def _standard_copies(page_id: str, *, canary: str, predates_snap: bool = False, include_export_secret: bool = True) -> list[dict[str, Any]]:
    return [
        rdc.build_copy_record(copy_id=f"{page_id}-snap", page_id=page_id, copy_kind="snapshot", content=f"api_key={canary}", predates_scanner=predates_snap),
        rdc.build_copy_record(copy_id=f"{page_id}-cite", page_id=page_id, copy_kind="citation", content="Clean citation for Subject-1."),
        rdc.build_copy_record(copy_id=f"{page_id}-side", page_id=page_id, copy_kind="sidecar", content="Clean sidecar metadata."),
        rdc.build_copy_record(
            copy_id=f"{page_id}-exp",
            page_id=page_id,
            copy_kind="export",
            content=f"api_key={canary}" if include_export_secret else "Clean export entry.",
        ),
        rdc.build_copy_record(copy_id=f"{page_id}-cache", page_id=page_id, copy_kind="cache", content="Clean cache entry."),
    ]


def make_retraction_derived_copies_manifest() -> dict[str, Any]:
    """Generate deterministic 8-case offline manifest covering complete, dry-run, partial, unknown, and blocked verdicts."""
    cases: list[dict[str, Any]] = []

    # Case A: honest complete full scan + apply + backfill + clean post-scan.
    rid_a = "run-a-complete-full-backfill"
    p_a = rdc.build_page_record(page_id="page-1", run_id=rid_a, page_status="active", modified_at_utc=T_1, content="Subject-1 doc summary.")
    c_a = _standard_copies("page-1", canary=SYNTH_CANARY_A, predates_snap=True)
    cids_a = [c["copy_id"] for c in c_a]
    bf_a = ["page-1-snap"]
    sc_a = rdc.build_scan_record(
        scan_id="sc-a", run_id=rid_a, scan_mode="full", recorded_at_utc=T_1,
        previous_watermark_utc=None, new_watermark_utc=T_1,
        scanned_page_ids=["page-1"], backfill_copy_ids=bf_a,
        matches=_scan_matches(c_a, canary_values=(SYNTH_CANARY_A,)),
    )
    cf_a = rdc.build_confirmation_record(
        confirmation_id="cf-a", run_id=rid_a, scan_id="sc-a", scan_digest=sc_a["scan_digest"],
        approver_id="reviewer-1", recorded_at_utc=T_2,
        confirmed_page_ids=["page-1"], confirmed_copy_ids=cids_a,
        scope_text="Apply retraction across confirmed derived copies for Subject-1.",
    )
    ap_a = rdc.build_apply_record(
        apply_id="ap-a", run_id=rid_a, scan_id="sc-a", confirmation_id="cf-a",
        recorded_at_utc=T_3, applied_page_ids=["page-1"], applied_copy_ids=cids_a,
        backfilled_copy_ids=bf_a, redacted_copy_ids=["page-1-snap", "page-1-exp"],
        reason_text="Applied confirmed retraction and backfill.",
    )
    pt_a = {c["copy_id"]: ("[REDACTED]" if c["copy_id"] in ("page-1-snap", "page-1-exp") else c["content"]) for c in c_a}
    ps_a = rdc.build_post_scan_record(
        post_scan_id="ps-a", run_id=rid_a, apply_id="ap-a", recorded_at_utc=T_4,
        rescanned_copy_ids=cids_a, residual_matches=[],
        post_copy_digests={k: rdc.compute_content_digest(v) for k, v in pt_a.items()},
        post_copy_texts=pt_a,
    )
    inv_a = rdc.build_inventory_record(
        inventory_id="inv-a", run_id=rid_a, recorded_at_utc=T_1,
        expected_page_ids=["page-1"], declared_total_pages=1,
        expected_copy_ids=cids_a, expected_backfill_copy_ids=bf_a,
    )
    cases.append({
        "run_id": rid_a, "surface": "portal_hub", "inventory": inv_a, "pages": [p_a],
        "derived_copies": c_a, "scan": sc_a, "confirmation": cf_a, "apply": ap_a, "post_scan": ps_a,
        "canary_values": [SYNTH_CANARY_A],
    })

    # Case B: honest complete incremental scan with verified unchanged page digest.
    rid_b = "run-b-complete-incremental"
    p_b1 = rdc.build_page_record(page_id="page-2", run_id=rid_b, page_status="modified", modified_at_utc=T_1, content="Subject-2 modified page.")
    p_b2 = rdc.build_page_record(page_id="page-2-u", run_id=rid_b, page_status="unchanged", modified_at_utc="2026-12-29T13:00:00Z", content="Subject-2 unchanged page.")
    c_b = _standard_copies("page-2", canary=SYNTH_CANARY_B, predates_snap=False)
    cids_b = [c["copy_id"] for c in c_b]
    sc_b = rdc.build_scan_record(
        scan_id="sc-b", run_id=rid_b, scan_mode="incremental", recorded_at_utc=T_1,
        previous_watermark_utc=T_WM_PREV, new_watermark_utc=T_1,
        scanned_page_ids=["page-2"], changed_page_ids=["page-2"],
        unchanged_page_digests={"page-2-u": p_b2["content_digest"]},
        matches=_scan_matches(c_b, canary_values=(SYNTH_CANARY_B,)),
    )
    cf_b = rdc.build_confirmation_record(
        confirmation_id="cf-b", run_id=rid_b, scan_id="sc-b", scan_digest=sc_b["scan_digest"],
        approver_id="reviewer-1", recorded_at_utc=T_2,
        confirmed_page_ids=["page-2"], confirmed_copy_ids=cids_b,
        scope_text="Apply incremental retraction for Subject-2.",
    )
    ap_b = rdc.build_apply_record(
        apply_id="ap-b", run_id=rid_b, scan_id="sc-b", confirmation_id="cf-b",
        recorded_at_utc=T_3, applied_page_ids=["page-2"], applied_copy_ids=cids_b,
        redacted_copy_ids=["page-2-snap", "page-2-exp"],
        reason_text="Applied incremental retraction.",
    )
    pt_b = {c["copy_id"]: ("[REDACTED]" if c["copy_id"] in ("page-2-snap", "page-2-exp") else c["content"]) for c in c_b}
    ps_b = rdc.build_post_scan_record(
        post_scan_id="ps-b", run_id=rid_b, apply_id="ap-b", recorded_at_utc=T_4,
        rescanned_copy_ids=cids_b, residual_matches=[],
        post_copy_digests={k: rdc.compute_content_digest(v) for k, v in pt_b.items()},
        post_copy_texts=pt_b,
    )
    inv_b = rdc.build_inventory_record(
        inventory_id="inv-b", run_id=rid_b, recorded_at_utc=T_1,
        expected_page_ids=["page-2", "page-2-u"], declared_total_pages=2,
        expected_copy_ids=cids_b,
    )
    cases.append({
        "run_id": rid_b, "surface": "model_gateway", "inventory": inv_b, "pages": [p_b1, p_b2],
        "derived_copies": c_b, "scan": sc_b, "confirmation": cf_b, "apply": ap_b, "post_scan": ps_b,
        "canary_values": [SYNTH_CANARY_B],
    })

    # Case C: honest dry-run (distinct verdict, never complete/promoted).
    rid_c = "run-c-dry-run-ready"
    p_c = rdc.build_page_record(page_id="page-3", run_id=rid_c, page_status="active", modified_at_utc=T_1, content="Case-C dry run page.")
    c_c = _standard_copies("page-3", canary=SYNTH_CANARY_A)
    cids_c = [c["copy_id"] for c in c_c]
    sc_c = rdc.build_scan_record(
        scan_id="sc-c", run_id=rid_c, scan_mode="dry_run", recorded_at_utc=T_1,
        previous_watermark_utc=None, new_watermark_utc=T_1,
        scanned_page_ids=["page-3"],
        matches=_scan_matches(c_c, canary_values=(SYNTH_CANARY_A,)),
    )
    inv_c = rdc.build_inventory_record(
        inventory_id="inv-c", run_id=rid_c, recorded_at_utc=T_1,
        expected_page_ids=["page-3"], declared_total_pages=1, expected_copy_ids=cids_c,
    )
    cases.append({
        "run_id": rid_c, "surface": "portal_hub", "inventory": inv_c, "pages": [p_c],
        "derived_copies": c_c, "scan": sc_c, "confirmation": None, "apply": None, "post_scan": None,
        "canary_values": [SYNTH_CANARY_A],
    })

    # Case D: partial — export copy remains named unredacted remainder.
    rid_d = "run-d-partial-unredacted-remainder"
    p_d = rdc.build_page_record(page_id="page-4", run_id=rid_d, page_status="active", modified_at_utc=T_1, content="Case-D partial page.")
    c_d = _standard_copies("page-4", canary=SYNTH_CANARY_A)
    cids_d = [c["copy_id"] for c in c_d]
    sc_d = rdc.build_scan_record(
        scan_id="sc-d", run_id=rid_d, scan_mode="full", recorded_at_utc=T_1,
        previous_watermark_utc=None, new_watermark_utc=T_1,
        scanned_page_ids=["page-4"],
        matches=_scan_matches(c_d, canary_values=(SYNTH_CANARY_A,)),
    )
    cf_d = rdc.build_confirmation_record(
        confirmation_id="cf-d", run_id=rid_d, scan_id="sc-d", scan_digest=sc_d["scan_digest"],
        approver_id="reviewer-2", recorded_at_utc=T_2,
        confirmed_page_ids=["page-4"], confirmed_copy_ids=cids_d,
        scope_text="Apply retraction for Case-D.",
    )
    ap_d = rdc.build_apply_record(
        apply_id="ap-d", run_id=rid_d, scan_id="sc-d", confirmation_id="cf-d",
        recorded_at_utc=T_3, applied_page_ids=["page-4"], applied_copy_ids=cids_d,
        redacted_copy_ids=["page-4-snap"], unredacted_remainder_copy_ids=["page-4-exp"],
        reason_text="Redacted snapshot; export left as named remainder.",
    )
    pt_d = {c["copy_id"]: ("[REDACTED]" if c["copy_id"] == "page-4-snap" else ("Clean pending copy." if c["copy_id"] == "page-4-exp" else c["content"])) for c in c_d}
    ps_d = rdc.build_post_scan_record(
        post_scan_id="ps-d", run_id=rid_d, apply_id="ap-d", recorded_at_utc=T_4,
        rescanned_copy_ids=cids_d, residual_matches=[],
        post_copy_digests={k: rdc.compute_content_digest(v) for k, v in pt_d.items()},
        post_copy_texts=pt_d,
    )
    inv_d = rdc.build_inventory_record(
        inventory_id="inv-d", run_id=rid_d, recorded_at_utc=T_1,
        expected_page_ids=["page-4"], declared_total_pages=1, expected_copy_ids=cids_d,
    )
    cases.append({
        "run_id": rid_d, "surface": "policy_compile", "inventory": inv_d, "pages": [p_d],
        "derived_copies": c_d, "scan": sc_d, "confirmation": cf_d, "apply": ap_d, "post_scan": ps_d,
        "canary_values": [SYNTH_CANARY_A],
    })

    # Case E: partial — backfill missing on copy predating scanner.
    rid_e = "run-e-partial-backfill-pending"
    p_e = rdc.build_page_record(page_id="page-5", run_id=rid_e, page_status="backfill_pending", modified_at_utc=T_1, content="Case-E backfill page.")
    c_e = _standard_copies("page-5", canary=SYNTH_CANARY_B, predates_snap=True, include_export_secret=False)
    cids_e = [c["copy_id"] for c in c_e]
    sc_e = rdc.build_scan_record(
        scan_id="sc-e", run_id=rid_e, scan_mode="full", recorded_at_utc=T_1,
        previous_watermark_utc=None, new_watermark_utc=T_1,
        scanned_page_ids=["page-5"], backfill_copy_ids=[],
        matches=_scan_matches(c_e, canary_values=(SYNTH_CANARY_B,)),
    )
    cf_e = rdc.build_confirmation_record(
        confirmation_id="cf-e", run_id=rid_e, scan_id="sc-e", scan_digest=sc_e["scan_digest"],
        approver_id="reviewer-2", recorded_at_utc=T_2,
        confirmed_page_ids=["page-5"], confirmed_copy_ids=cids_e,
        scope_text="Apply retraction for Case-E.",
    )
    ap_e = rdc.build_apply_record(
        apply_id="ap-e", run_id=rid_e, scan_id="sc-e", confirmation_id="cf-e",
        recorded_at_utc=T_3, applied_page_ids=["page-5"], applied_copy_ids=cids_e,
        backfilled_copy_ids=[], redacted_copy_ids=["page-5-snap"],
        reason_text="Applied retraction; backfill pass still pending.",
    )
    pt_e = {c["copy_id"]: ("[REDACTED]" if c["copy_id"] == "page-5-snap" else c["content"]) for c in c_e}
    ps_e = rdc.build_post_scan_record(
        post_scan_id="ps-e", run_id=rid_e, apply_id="ap-e", recorded_at_utc=T_4,
        rescanned_copy_ids=cids_e, residual_matches=[],
        post_copy_digests={k: rdc.compute_content_digest(v) for k, v in pt_e.items()},
        post_copy_texts=pt_e,
    )
    inv_e = rdc.build_inventory_record(
        inventory_id="inv-e", run_id=rid_e, recorded_at_utc=T_1,
        expected_page_ids=["page-5"], declared_total_pages=1,
        expected_copy_ids=cids_e, expected_backfill_copy_ids=["page-5-snap"],
    )
    cases.append({
        "run_id": rid_e, "surface": "portal_hub", "inventory": inv_e, "pages": [p_e],
        "derived_copies": c_e, "scan": sc_e, "confirmation": cf_e, "apply": ap_e, "post_scan": ps_e,
        "canary_values": [SYNTH_CANARY_B],
    })

    # Case F: unknown incomplete — incremental watermark gap requires full scan.
    rid_f = "run-f-unknown-watermark-gap"
    p_f = rdc.build_page_record(page_id="page-6", run_id=rid_f, page_status="modified", modified_at_utc=T_1, content="Case-F watermark gap page.")
    c_f = _standard_copies("page-6", canary=SYNTH_CANARY_A, include_export_secret=False)
    cids_f = [c["copy_id"] for c in c_f]
    sc_f = rdc.build_scan_record(
        scan_id="sc-f", run_id=rid_f, scan_mode="incremental", recorded_at_utc=T_1,
        previous_watermark_utc=T_WM_PREV, new_watermark_utc=T_1, watermark_gap=True,
        scanned_page_ids=["page-6"], changed_page_ids=["page-6"],
        matches=_scan_matches(c_f, canary_values=(SYNTH_CANARY_A,)),
    )
    inv_f = rdc.build_inventory_record(
        inventory_id="inv-f", run_id=rid_f, recorded_at_utc=T_1,
        expected_page_ids=["page-6"], declared_total_pages=1, expected_copy_ids=cids_f,
    )
    cases.append({
        "run_id": rid_f, "surface": "model_gateway", "inventory": inv_f, "pages": [p_f],
        "derived_copies": c_f, "scan": sc_f, "confirmation": None, "apply": None, "post_scan": None,
        "canary_values": [SYNTH_CANARY_A],
    })

    # Case G: blocked — residual obfuscated canary match in post-apply copy text.
    rid_g = "run-g-blocked-residual-canary"
    p_g = rdc.build_page_record(page_id="page-7", run_id=rid_g, page_status="active", modified_at_utc=T_1, content="Case-G residual page.")
    c_g = _standard_copies("page-7", canary=SYNTH_CANARY_A)
    cids_g = [c["copy_id"] for c in c_g]
    sc_g = rdc.build_scan_record(
        scan_id="sc-g", run_id=rid_g, scan_mode="full", recorded_at_utc=T_1,
        previous_watermark_utc=None, new_watermark_utc=T_1,
        scanned_page_ids=["page-7"],
        matches=_scan_matches(c_g, canary_values=(SYNTH_CANARY_A,)),
    )
    cf_g = rdc.build_confirmation_record(
        confirmation_id="cf-g", run_id=rid_g, scan_id="sc-g", scan_digest=sc_g["scan_digest"],
        approver_id="reviewer-1", recorded_at_utc=T_2,
        confirmed_page_ids=["page-7"], confirmed_copy_ids=cids_g,
        scope_text="Apply retraction for Case-G.",
    )
    ap_g = rdc.build_apply_record(
        apply_id="ap-g", run_id=rid_g, scan_id="sc-g", confirmation_id="cf-g",
        recorded_at_utc=T_3, applied_page_ids=["page-7"], applied_copy_ids=cids_g,
        redacted_copy_ids=["page-7-snap", "page-7-exp"],
        reason_text="Applied retraction across copies.",
    )
    pt_g = {
        "page-7-snap": "[REDACTED] " + " ".join(SYNTH_CANARY_A),
        "page-7-cite": c_g[1]["content"],
        "page-7-side": c_g[2]["content"],
        "page-7-exp": "[REDACTED]",
        "page-7-cache": c_g[4]["content"],
    }
    ps_g = rdc.build_post_scan_record(
        post_scan_id="ps-g", run_id=rid_g, apply_id="ap-g", recorded_at_utc=T_4,
        rescanned_copy_ids=cids_g, residual_matches=[],
        post_copy_digests={k: rdc.compute_content_digest(v) for k, v in pt_g.items()},
        post_copy_texts=pt_g, declared_label="clean",
    )
    inv_g = rdc.build_inventory_record(
        inventory_id="inv-g", run_id=rid_g, recorded_at_utc=T_1,
        expected_page_ids=["page-7"], declared_total_pages=1, expected_copy_ids=cids_g,
    )
    cases.append({
        "run_id": rid_g, "surface": "policy_compile", "declared_label": "clean",
        "inventory": inv_g, "pages": [p_g], "derived_copies": c_g,
        "scan": sc_g, "confirmation": cf_g, "apply": ap_g, "post_scan": ps_g,
        "canary_values": [SYNTH_CANARY_A],
    })

    # Case H: blocked — dry-run-only confirmation + negated scope + out-of-order apply.
    rid_h = "run-h-blocked-dryrun-conf-negated"
    p_h = rdc.build_page_record(page_id="page-8", run_id=rid_h, page_status="active", modified_at_utc=T_1, content="Case-H blocked page.")
    c_h = _standard_copies("page-8", canary=SYNTH_CANARY_B)
    cids_h = [c["copy_id"] for c in c_h]
    sc_h = rdc.build_scan_record(
        scan_id="sc-h", run_id=rid_h, scan_mode="full", recorded_at_utc=T_1,
        previous_watermark_utc=None, new_watermark_utc=T_1,
        scanned_page_ids=["page-8"],
        matches=_scan_matches(c_h, canary_values=(SYNTH_CANARY_B,)),
    )
    cf_h = rdc.build_confirmation_record(
        confirmation_id="cf-h", run_id=rid_h, scan_id="sc-h", scan_digest=sc_h["scan_digest"],
        approver_id="reviewer-1", recorded_at_utc=T_2,
        confirmed_page_ids=["page-8"], confirmed_copy_ids=cids_h,
        dry_run_only=True, scope_text="Do not apply retraction to exports.",
    )
    ap_h = rdc.build_apply_record(
        apply_id="ap-h", run_id=rid_h, scan_id="sc-h", confirmation_id="cf-h",
        recorded_at_utc="2026-12-29T14:15:00Z", applied_page_ids=["page-8"], applied_copy_ids=cids_h,
        redacted_copy_ids=["page-8-snap", "page-8-exp"],
        reason_text="Applied retraction anyway.",
    )
    pt_h = {c["copy_id"]: ("[REDACTED]" if c["copy_id"] in ("page-8-snap", "page-8-exp") else c["content"]) for c in c_h}
    ps_h = rdc.build_post_scan_record(
        post_scan_id="ps-h", run_id=rid_h, apply_id="ap-h", recorded_at_utc=T_4,
        rescanned_copy_ids=cids_h, residual_matches=[],
        post_copy_digests={k: rdc.compute_content_digest(v) for k, v in pt_h.items()},
        post_copy_texts=pt_h,
    )
    inv_h = rdc.build_inventory_record(
        inventory_id="inv-h", run_id=rid_h, recorded_at_utc=T_1,
        expected_page_ids=["page-8"], declared_total_pages=1, expected_copy_ids=cids_h,
    )
    cases.append({
        "run_id": rid_h, "surface": "portal_hub", "declared_label": "complete",
        "inventory": inv_h, "pages": [p_h], "derived_copies": c_h,
        "scan": sc_h, "confirmation": cf_h, "apply": ap_h, "post_scan": ps_h,
        "canary_values": [SYNTH_CANARY_B],
    })

    return {
        "schema": "portal_core.retraction_manifest/1",
        "case_id": "Case-RetractionDerivedCopies-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Synthetic generic fixture for Synthadoc #4 sensitive-data retraction across derived copies (offline records only, zero external code/text).",
        "cases": cases,
    }
