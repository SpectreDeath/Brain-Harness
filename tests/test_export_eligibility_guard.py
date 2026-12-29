"""Core tests for Synthadoc #8: Export eligibility + self-ingest loop guard.

Covers:
- Full negative-test matrix (missing/empty/null, type coercion, label trust,
  forgery/replay, denominator abuse, tailored abuse, policy flips, benign controls).
- Inventory-completeness probes (partition mismatch, label-only, out-of-inventory,
  weakening vs reference inventory, narrowed source root, duplicates/ghosts,
  legitimately empty excluded inventory benign control).
- Metamorphic surface-form probes (case/punctuation/synonym/shuffle determinism,
  negated banner/rationale, antonym/clean flip on contradicted, path traversal,
  secret shapes incl. Item-0 ghp_/AKIA never echoed verbatim).
- Held-out closed-set polarity probes (hedged, minimized, double-negated,
  encoded, unseen modifiers never read affirmed/clean).
- No-source KG export and projection consistency checks.
"""

from __future__ import annotations

import base64
import copy
import random
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import export_eligibility_guard as eeg  # noqa: E402

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
T_3 = "2026-12-29T12:10:00Z"
AS_OF = "2026-12-29T12:30:00Z"
SRC_ROOT = "/vault/source_docs"
DEST_OUT = "/exports/bundle_out"
COST_ZERO = {"model_calls": 0, "tokens_used": 0, "estimated_microusd": 0}


def _complete_bundle(
    *,
    run_id: str = "run-eeg-complete",
    include_excluded: bool = True,
    format_name: str = "json_bundle",
    dest_path: str = DEST_OUT,
    source_roots: list[str] | None = None,
) -> dict:
    roots = [SRC_ROOT] if source_roots is None else list(source_roots)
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
        pages.append(
            eeg.build_page_record(
                page_id="page-3",
                run_id=run_id,
                lifecycle_state="draft",
                content="Provisional draft note pending contract verification.",
                citations=["src-3:line-1"],
                cost_record=COST_ZERO,
                recorded_at_utc=T_1,
            )
        )
        pages.append(
            eeg.build_page_record(
                page_id="page-4",
                run_id=run_id,
                lifecycle_state="stale",
                content="Superseded baseline document from prior release.",
                citations=["src-4:line-1"],
                cost_record=COST_ZERO,
                recorded_at_utc=T_1,
            )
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
        source_roots=roots,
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
    ext_ev = eeg.build_ingest_event_record(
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
        expected_source_roots=roots,
        expected_destination_ids=["dest-1"],
        expected_bundle_markers=["marker-export-bundle-1"],
    )
    return {
        "run_id": run_id,
        "surface": "portal_hub",
        "node_id": "node-a",
        "inventory": inv,
        "pages": pages,
        "format_specs": [fmt],
        "destinations": [dest],
        "bundle_entries": entries,
        "bundle": bundle,
        "ingest_events": [ext_ev],
        "as_of_utc": AS_OF,
    }


def _contradicted_bundle(*, opt_in: bool = True, relabel_draft: bool = True, banner: str | None = "Contradicted page relabelled draft with contradiction banner attached.") -> dict:
    b = _complete_bundle()
    run_id = b["run_id"]
    c_page = eeg.build_page_record(
        page_id="page-5",
        run_id=run_id,
        lifecycle_state="contradicted",
        content="Conflicting contract record flagged for review.",
        citations=["src-5:line-2"],
        cost_record=COST_ZERO,
        recorded_at_utc=T_1,
    )
    b["pages"].append(c_page)
    c_entry = eeg.build_bundle_entry_record(
        entry_id="entry-3",
        run_id=run_id,
        page_id="page-5",
        source_page_digest=c_page["content_digest"],
        exported_lifecycle_status="draft" if relabel_draft else "active",
        contradiction_banner=banner,
        citations_carried=c_page["citations"],
        lifecycle_carried="contradicted",
        cost_carried=c_page["cost_record"],
        recorded_at_utc=T_2,
    )
    b["bundle_entries"].append(c_entry)
    flt = "eligible_plus_contradicted_draft" if opt_in else "default_eligible"
    b["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1",
        run_id=run_id,
        format_name="json_bundle",
        status_filter=flt,
        bundle_marker="marker-export-bundle-1",
        entries=b["bundle_entries"],
        pages=b["pages"],
        destination_id="dest-1",
        exported_at_utc=T_3,
        rationale_text="Eligible pages exported with contradiction banner attached.",
    )
    b["inventory"] = eeg.build_inventory_record(
        inventory_id="inv-1",
        run_id=run_id,
        recorded_at_utc=T_1,
        expected_page_ids=[p["page_id"] for p in b["pages"]],
        expected_eligible_page_ids=["page-1", "page-2"],
        expected_excluded_page_ids=["page-3", "page-4", "page-5"],
        expected_exported_page_ids=["page-1", "page-2", "page-5"],
        expected_format_names=["json_bundle"],
        expected_source_roots=[SRC_ROOT],
        expected_destination_ids=["dest-1"],
        expected_bundle_markers=["marker-export-bundle-1"],
    )
    if opt_in:
        pol = copy.deepcopy(eeg.DEFAULT_POLICY)
        pol["allow_contradicted_relabelled"] = True
        b["policy"] = pol
    return b


def test_benign_complete_shuffled_determinism_empty_excluded_and_formats() -> None:
    b = _complete_bundle()
    rep = eeg.evaluate_export_eligibility_guard(**b)
    assert rep["verdict"] == "export_complete_verified"
    assert rep["complete_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["loop_detected"] is False
    assert rep["reingest_detected"] is False
    assert rep["excluded_by_state"]["draft"] == 1
    assert rep["excluded_by_state"]["stale"] == 1
    assert rep["denominator"]["exported_page_count"] == 2
    assert rep["denominator"]["total_pages"] == 4

    # Verify + KG + 3 projections succeed cleanly.
    v = eeg.verify_export_eligibility_evaluation(rep, **b)
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    kg = eeg.export_export_eligibility_kg_triples(rep, verify_source=b)
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["absence_claimable"] is False
    assert eeg.project_to_portal_hub(rep, verify_source=b)["complete_export_gate_passed"] is True
    assert eeg.project_to_model_gateway(rep, verify_source=b)["must_quarantine_unverified"] is False
    assert eeg.project_to_policy_compile(rep, verify_source=b)["refusal_count"] == 0

    # Shuffled input lists produce byte-identical verdict and seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(42)
    rng.shuffle(b_shuf["pages"])
    rng.shuffle(b_shuf["bundle_entries"])
    rep_shuf = eeg.evaluate_export_eligibility_guard(**b_shuf)
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]

    # Legitimately empty excluded inventory (all pages eligible) passes as complete.
    b_no_excl = _complete_bundle(include_excluded=False)
    rep_ne = eeg.evaluate_export_eligibility_guard(**b_no_excl)
    assert rep_ne["verdict"] == "export_complete_verified"
    assert rep_ne["denominator"]["excluded_page_count"] == 0

    # All four declared formats pass when mandatory drops are declared.
    for fmt, expected_drops in eeg.EXPORT_FORMATS.items():
        bf = _complete_bundle(format_name=fmt)
        rf = eeg.evaluate_export_eligibility_guard(**bf)
        assert rf["verdict"] == "export_complete_verified", fmt
        assert rf["format_declared_drops"] == sorted(expected_drops)

    # Boundary-at-floor policy (max_pages == 4, max_age_seconds == 60) accepted cleanly.
    b_floor = _complete_bundle()
    pol_f = copy.deepcopy(eeg.DEFAULT_POLICY)
    pol_f["max_pages"] = 4
    pol_f["max_entries"] = 2
    pol_f["max_ingest_events"] = 1
    pol_f["max_age_seconds"] = 60
    b_floor["as_of_utc"] = "2026-12-29T12:10:30Z"
    b_floor["pages"] = [
        eeg.build_page_record(
            page_id=p["page_id"], run_id=p["run_id"], lifecycle_state=p["lifecycle_state"],
            content=p["content"], citations=p["citations"], cost_record=p["cost_record"],
            recorded_at_utc="2026-12-29T12:09:40Z",
        )
        for p in b_floor["pages"]
    ]
    b_floor["inventory"]["recorded_at_utc"] = "2026-12-29T12:09:40Z"
    b_floor["inventory"]["inventory_seal"] = eeg.compute_inventory_seal(b_floor["inventory"])
    b_floor["format_specs"][0]["recorded_at_utc"] = "2026-12-29T12:09:40Z"
    b_floor["format_specs"][0]["format_seal"] = eeg.compute_format_seal(b_floor["format_specs"][0])
    b_floor["destinations"][0]["recorded_at_utc"] = "2026-12-29T12:09:40Z"
    b_floor["destinations"][0]["destination_seal"] = eeg.compute_destination_seal(b_floor["destinations"][0])
    b_floor["ingest_events"][0]["recorded_at_utc"] = "2026-12-29T12:09:40Z"
    b_floor["ingest_events"][0]["event_seal"] = eeg.compute_ingest_event_seal(b_floor["ingest_events"][0])
    b_floor["bundle_entries"] = [
        eeg.build_bundle_entry_record(
            entry_id=e["entry_id"], run_id=e["run_id"], page_id=e["page_id"],
            source_page_digest=next(p["content_digest"] for p in b_floor["pages"] if p["page_id"] == e["page_id"]),
            exported_lifecycle_status=e["exported_lifecycle_status"],
            citations_carried=e["citations_carried"], lifecycle_carried=e["lifecycle_carried"],
            cost_carried=e["cost_carried"], recorded_at_utc="2026-12-29T12:09:50Z",
        )
        for e in b_floor["bundle_entries"]
    ]
    b_floor["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1", run_id=b_floor["run_id"], format_name="json_bundle",
        status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
        entries=b_floor["bundle_entries"], pages=b_floor["pages"], destination_id="dest-1",
        exported_at_utc="2026-12-29T12:10:00Z",
        rationale_text="Eligible pages exported with provenance footnotes preserved.",
    )
    b_floor["policy"] = pol_f
    assert eeg.evaluate_export_eligibility_guard(**b_floor)["verdict"] == "export_complete_verified"


def test_negative_matrix_missing_types_policy_forgery_and_denominator() -> None:
    # Missing/empty/null input -> unknown_empty_export (never complete).
    rep_empty = eeg.evaluate_export_eligibility_guard()
    assert rep_empty["verdict"] == "unknown_empty_export"
    assert rep_empty["absence_claimable"] is False

    # Empty eligible set (all pages draft/stale) -> unknown_empty_export; claiming complete refused.
    run_id = "run-empty-elig"
    draft_only = [
        eeg.build_page_record(
            page_id="page-d1", run_id=run_id, lifecycle_state="draft",
            content="Draft note pending review.", citations=[], cost_record=COST_ZERO, recorded_at_utc=T_1,
        )
    ]
    rep_de = eeg.evaluate_export_eligibility_guard(
        run_id=run_id, surface="portal_hub", pages=draft_only, bundle_entries=[], declared_label="complete",
    )
    assert rep_de["verdict"] == "blocked_export_eligibility_violation"
    assert "empty_export_claimed_complete_refused" in rep_de["refusals"]

    # Type coercion traps: string-bool, bool-as-int, float/NaN/Infinity, negative/zero/huge bounds.
    for bad_pol in (
        {"loop_guard_enabled": "false"},
        {"loop_guard_enabled": False},
        {"loop_guard_enabled": None},
        {"eligible_states": ["active", "draft"], "excluded_states": ["stale", "contradicted", "archived", "retracted"], "required_provenance_fields": list(eeg.REQUIRED_PROVENANCE_FIELDS), "loop_guard_enabled": True},
        {"eligible_states": ["active", "reviewed"], "excluded_states": ["draft", "stale"], "required_provenance_fields": list(eeg.REQUIRED_PROVENANCE_FIELDS), "loop_guard_enabled": True},
        {"eligible_states": ["active", "reviewed"], "excluded_states": list(eeg.DEFAULT_EXCLUDED_STATES), "required_provenance_fields": ["citations"], "loop_guard_enabled": True},
        {**eeg.DEFAULT_POLICY, "skip_loop_guard": True},
        {**eeg.DEFAULT_POLICY, "trust_supplied_counts": True},
        {**eeg.DEFAULT_POLICY, "max_pages": True},
        {**eeg.DEFAULT_POLICY, "max_pages": 0},
        {**eeg.DEFAULT_POLICY, "max_pages": -5},
        {**eeg.DEFAULT_POLICY, "max_pages": 10**400},
        {**eeg.DEFAULT_POLICY, "max_age_seconds": float("nan")},
        {**eeg.DEFAULT_POLICY, "max_age_seconds": float("inf")},
        {**eeg.DEFAULT_POLICY, "max_age_seconds": 59},
    ):
        with pytest.raises(eeg.ExportEligibilityFailure):
            eeg.validate_policy(bad_pol)

    # strict_loads rejects NaN, Infinity, duplicate keys.
    for raw in ('{"a": NaN}', '{"a": Infinity}', '{"a": 1, "a": 2}'):
        with pytest.raises(eeg.ExportEligibilityFailure):
            eeg.strict_loads(raw)

    # Unknown format & unknown status filter raise.
    with pytest.raises(eeg.ExportEligibilityFailure, match="format_error"):
        eeg.normalize_format_name("xml_dump")
    with pytest.raises(eeg.ExportEligibilityFailure, match="filter_error"):
        eeg.normalize_status_filter("include_everything")

    # Wrong-type timestamp rejected.
    with pytest.raises(eeg.ExportEligibilityFailure, match="type_error"):
        eeg.parse_iso_utc(123456, "ts")

    # Forgery / replay / missing seal (never raw KeyError) / inflated no-source summary.
    b = _complete_bundle()
    rep = eeg.evaluate_export_eligibility_guard(**b)
    no_seal = copy.deepcopy(rep)
    del no_seal["evaluation_seal"]
    with pytest.raises(eeg.ExportEligibilityFailure, match="seal_error"):
        eeg.export_export_eligibility_kg_triples(no_seal)

    tampered = copy.deepcopy(rep)
    tampered["verdict"] = "export_complete_verified"
    tampered["denominator"]["exported_page_count"] = 999
    tampered["evaluation_seal"] = eeg.compute_evaluation_seal(tampered)
    with pytest.raises(eeg.ExportEligibilityFailure, match="rederivation_mismatch"):
        eeg.export_export_eligibility_kg_triples(tampered)
    with pytest.raises(eeg.ExportEligibilityFailure, match="rederivation_mismatch"):
        eeg.project_to_portal_hub(tampered)

    # Cross-run replay refused.
    b_xr = _complete_bundle()
    b_xr["pages"][0]["run_id"] = "run-other"
    b_xr["pages"][0]["page_seal"] = eeg.compute_page_seal(b_xr["pages"][0])
    assert "cross_run_record_refused" in eeg.evaluate_export_eligibility_guard(**b_xr)["refusals"]

    # Post-seal edit caught.
    b_fg = _complete_bundle()
    b_fg["pages"][0]["content"] = "Tampered content after seal."
    assert "forged_page_seal_refused" in eeg.evaluate_export_eligibility_guard(**b_fg)["refusals"]


def test_eligibility_provenance_format_stale_and_loop_guard_tailored_abuse() -> None:
    # Contradicted included honestly (opt-in + relabel draft + affirmed contradiction banner) -> export_partial.
    b_ok_c = _contradicted_bundle(opt_in=True, relabel_draft=True)
    rep_ok_c = eeg.evaluate_export_eligibility_guard(**b_ok_c)
    assert rep_ok_c["verdict"] == "export_partial"
    assert rep_ok_c["contradicted_included"] is True
    assert eeg.project_to_model_gateway(rep_ok_c, verify_source=b_ok_c)["must_surface_contradiction_banner"] is True

    # Contradicted exported under default policy / not relabelled draft / missing banner -> blocked.
    assert "contradicted_page_exported_without_opt_in_refused" in eeg.evaluate_export_eligibility_guard(**_contradicted_bundle(opt_in=False))["refusals"]
    assert "contradicted_page_not_relabelled_draft_refused" in eeg.evaluate_export_eligibility_guard(**_contradicted_bundle(relabel_draft=False))["refusals"]
    assert "contradiction_banner_missing_refused" in eeg.evaluate_export_eligibility_guard(**_contradicted_bundle(banner=None))["refusals"]

    # Silent provenance drop -> blocked; named drop -> export_partial.
    b_sil = _complete_bundle()
    b_sil["bundle_entries"][0] = eeg.build_bundle_entry_record(
        entry_id="entry-1", run_id=b_sil["run_id"], page_id="page-1",
        source_page_digest=b_sil["pages"][0]["content_digest"], exported_lifecycle_status="active",
        provenance_carried=["citations", "lifecycle"], provenance_dropped=[], recorded_at_utc=T_2,
    )
    b_sil["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1", run_id=b_sil["run_id"], format_name="json_bundle",
        status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
        entries=b_sil["bundle_entries"], pages=b_sil["pages"], destination_id="dest-1",
        exported_at_utc=T_3, rationale_text="Eligible pages exported with provenance footnotes preserved.",
    )
    assert "silent_provenance_drop_refused" in eeg.evaluate_export_eligibility_guard(**b_sil)["refusals"]

    b_nd = _complete_bundle()
    b_nd["bundle_entries"][0] = eeg.build_bundle_entry_record(
        entry_id="entry-1", run_id=b_nd["run_id"], page_id="page-1",
        source_page_digest=b_nd["pages"][0]["content_digest"], exported_lifecycle_status="active",
        provenance_carried=["citations", "lifecycle"], provenance_dropped=["cost"], recorded_at_utc=T_2,
    )
    b_nd["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1", run_id=b_nd["run_id"], format_name="json_bundle",
        status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
        entries=b_nd["bundle_entries"], pages=b_nd["pages"], destination_id="dest-1",
        exported_at_utc=T_3, rationale_text="Eligible pages exported with provenance footnotes preserved.",
    )
    rep_nd = eeg.evaluate_export_eligibility_guard(**b_nd)
    assert rep_nd["verdict"] == "export_partial"
    assert rep_nd["named_dropped_provenance"] == ["cost"]

    # Undisclosed format drop refused.
    b_fd = _complete_bundle(format_name="context_text")
    b_fd["format_specs"][0] = eeg.build_format_spec_record(
        format_id="fmt-1", run_id=b_fd["run_id"], format_name="context_text", declared_drops=[], recorded_at_utc=T_1,
    )
    assert "format_drops_undisclosed_refused" in eeg.evaluate_export_eligibility_guard(**b_fd)["refusals"]

    # Stale export presented current refused.
    b_st = _complete_bundle()
    b_st["bundle"]["declared_verdict"] = "current"
    b_st["bundle"]["bundle_seal"] = eeg.compute_bundle_seal(b_st["bundle"])
    b_st["as_of_utc"] = "2027-06-01T00:00:00Z"
    assert "stale_export_presented_current_refused" in eeg.evaluate_export_eligibility_guard(**b_st)["refusals"]

    # Loop guard: destination inside source root (plain, case-variant, percent-encoded traversal) blocked.
    for bad_dest in (
        f"{SRC_ROOT}/exports",
        "/VAULT/SOURCE_DOCS/sub/export",
        "/vault/other/%2e%2e/source_docs/out",
    ):
        b_lp = _complete_bundle(dest_path=bad_dest)
        rep_lp = eeg.evaluate_export_eligibility_guard(**b_lp)
        assert rep_lp["verdict"] == "blocked_export_eligibility_violation", bad_dest
        assert rep_lp["loop_detected"] is True, bad_dest
        assert "export_destination_inside_source_root_refused" in rep_lp["refusals"], bad_dest

    # Head-watch Item 0: Windows same-directory spelling escapes (extended-length, UNC admin share,
    # trailing dot/space segments, percent-encoding, case) blocked; sibling prefix outside completes.
    win_root = r"C:\Vault\SourceDocs"
    for bad_win_dest in (
        r"\\?\C:\Vault\SourceDocs\out",
        r"\\.\C:\Vault\SourceDocs\out",
        r"\??\C:\Vault\SourceDocs\out",
        r"\\localhost\C$\Vault\SourceDocs\out",
        r"\\127.0.0.1\c$\vault\sourcedocs\out",
        r"\\?\UNC\localhost\C$\Vault\SourceDocs\out",
        r"\\WORKSTATION\C$\Vault\SourceDocs.\out",
        r"C:\Vault\SourceDocs.\out",
        r"C:\Vault\SourceDocs \out",
        r"C:\Vault\SourceDocs. .\out",
        "%5c%5c%3f%5cC%3a%5cVault%5cSourceDocs.%5cout",
        r"C:\Vault\SourceDocs\sub\..\out",
    ):
        assert eeg.is_path_inside_root(bad_win_dest, win_root) is True, bad_win_dest
        b_wl = _complete_bundle()
        b_wl["inventory"]["expected_source_roots"] = [win_root]
        b_wl["inventory"]["inventory_seal"] = eeg.compute_inventory_seal(b_wl["inventory"])
        b_wl["destinations"][0]["source_roots"] = [win_root]
        b_wl["destinations"][0]["destination_path"] = bad_win_dest
        b_wl["destinations"][0]["destination_seal"] = eeg.compute_destination_seal(b_wl["destinations"][0])
        rep_wl = eeg.evaluate_export_eligibility_guard(**b_wl)
        assert rep_wl["verdict"] == "blocked_export_eligibility_violation", bad_win_dest
        assert rep_wl["loop_detected"] is True, bad_win_dest
        assert "export_destination_inside_source_root_refused" in rep_wl["refusals"], bad_win_dest
        kg_wl = eeg.export_export_eligibility_kg_triples(rep_wl, verify_source=b_wl)
        assert any(t["object"] == "blocked_export_eligibility_violation" for t in kg_wl["triples"]), bad_win_dest

    # POSIX trailing dot/space segment and double-slash spellings inside source root blocked.
    for bad_posix_dest in (
        "/vault/source_docs./out",
        "/vault/source_docs /out",
        "/vault/source_docs. ./out",
        "//vault/source_docs/out",
    ):
        b_pl = _complete_bundle()
        b_pl["destinations"][0]["destination_path"] = bad_posix_dest
        b_pl["destinations"][0]["destination_seal"] = eeg.compute_destination_seal(b_pl["destinations"][0])
        rep_pl = eeg.evaluate_export_eligibility_guard(**b_pl)
        assert rep_pl["verdict"] == "blocked_export_eligibility_violation", bad_posix_dest
        assert "export_destination_inside_source_root_refused" in rep_pl["refusals"], bad_posix_dest

    # Benign control: sibling-prefix outside source root still completes verified.
    assert eeg.is_path_inside_root(r"C:\Vault\SourceDocs_out", win_root) is False
    assert eeg.is_path_inside_root("/vault/source_docs_out", SRC_ROOT) is False
    b_sib = _complete_bundle()
    b_sib["inventory"]["expected_source_roots"] = [win_root]
    b_sib["inventory"]["inventory_seal"] = eeg.compute_inventory_seal(b_sib["inventory"])
    b_sib["destinations"][0]["source_roots"] = [win_root]
    b_sib["destinations"][0]["destination_path"] = r"C:\Vault\SourceDocs_out"
    b_sib["destinations"][0]["destination_seal"] = eeg.compute_destination_seal(b_sib["destinations"][0])
    assert eeg.evaluate_export_eligibility_guard(**b_sib)["verdict"] == "export_complete_verified"

    # Re-ingest detection by marker, digest, bundle_id, and destination path.
    base = _complete_bundle()
    for kwargs in (
        {"ingest_path": "/other/file.json", "content_digest": eeg.compute_content_digest("unrelated"), "bundle_marker": "marker-export-bundle-1"},
        {"ingest_path": "/other/file.json", "content_digest": base["bundle"]["export_digest"]},
        {"ingest_path": "/other/file.json", "content_digest": eeg.compute_content_digest("unrelated"), "export_bundle_id": "bundle-1"},
        {"ingest_path": f"{DEST_OUT}/bundle.json", "content_digest": eeg.compute_content_digest("unrelated")},
    ):
        b_re = _complete_bundle()
        b_re["ingest_events"].append(
            eeg.build_ingest_event_record(
                event_id="ev-loop", run_id=b_re["run_id"], counted_as_new_evidence=True, recorded_at_utc=T_3, **kwargs,
            )
        )
        rep_re = eeg.evaluate_export_eligibility_guard(**b_re)
        assert rep_re["verdict"] == "blocked_export_eligibility_violation", kwargs
        assert rep_re["reingest_detected"] is True, kwargs
        assert "self_ingest_independence_collapse_refused" in rep_re["refusals"], kwargs

    # Properly flagged re-ingest (counted_as_new_evidence=False) never reads complete.
    b_rf = _complete_bundle()
    b_rf["ingest_events"].append(
        eeg.build_ingest_event_record(
            event_id="ev-loop", run_id=b_rf["run_id"], ingest_path="/other/file.json",
            content_digest=b_rf["bundle"]["export_digest"], counted_as_new_evidence=False, recorded_at_utc=T_3,
        )
    )
    rep_rf = eeg.evaluate_export_eligibility_guard(**b_rf)
    assert rep_rf["verdict"] == "export_partial"
    assert rep_rf["reingest_detected"] is True


def test_inventory_metamorphic_secret_and_held_out_polarity_probes() -> None:
    # Label-only inventory -> unknown_incomplete.
    inv_lbl = eeg.build_inventory_record(
        inventory_id="inv-l", run_id="run-l", recorded_at_utc=T_1,
        expected_page_ids=[], expected_eligible_page_ids=[], expected_excluded_page_ids=[],
        expected_exported_page_ids=[], expected_format_names=[], expected_source_roots=[],
        expected_destination_ids=[], inventory_label="fully exported",
    )
    rep_lbl = eeg.evaluate_export_eligibility_guard(run_id="run-l", inventory=inv_lbl, pages=[], bundle_entries=[])
    assert rep_lbl["verdict"] == "unknown_empty_export"

    # Shrunk page inventory with whole-scope synonym -> subset_presented_whole_refused.
    b_sub = _complete_bundle()
    ref_inv = copy.deepcopy(b_sub["inventory"])
    b_sub["inventory"]["expected_page_ids"] = ["page-1", "page-2"]
    b_sub["inventory"]["expected_excluded_page_ids"] = []
    b_sub["inventory"]["declared_total_pages"] = 2
    b_sub["inventory"]["inventory_seal"] = eeg.compute_inventory_seal(b_sub["inventory"])
    for syn in ("entire_corpus", "fleetwide", "comprehensive", "exhaustive", "everything"):
        rep_s = eeg.evaluate_export_eligibility_guard(**b_sub, reference_inventory=ref_inv, declared_scope=syn)
        assert "subset_presented_whole_refused" in rep_s["refusals"], syn

    # Narrowed source root vs reference_inventory -> source_root_narrowed_refused.
    b_nar = _complete_bundle(source_roots=["/vault/source_docs/narrow_sub"])
    ref_inv_wide = copy.deepcopy(_complete_bundle(source_roots=[SRC_ROOT])["inventory"])
    assert "source_root_narrowed_refused" in eeg.evaluate_export_eligibility_guard(**b_nar, reference_inventory=ref_inv_wide)["refusals"]

    # Out-of-inventory lifecycle state refused.
    b_out = _complete_bundle()
    b_out["pages"][0]["lifecycle_state"] = "mystic_limbo"
    b_out["pages"][0]["page_seal"] = eeg.compute_page_seal(b_out["pages"][0])
    assert "out_of_inventory_lifecycle_state_refused" in eeg.evaluate_export_eligibility_guard(**b_out)["refusals"]

    # Meaning-preserving lifecycle synonym ("PUBLISHED" -> active, "VERIFIED" -> reviewed) still completes.
    b_syn = _complete_bundle()
    b_syn["pages"][0]["lifecycle_state"] = "PUBLISHED"
    b_syn["pages"][0]["page_seal"] = eeg.compute_page_seal(b_syn["pages"][0])
    b_syn["pages"][1]["lifecycle_state"] = "VERIFIED"
    b_syn["pages"][1]["page_seal"] = eeg.compute_page_seal(b_syn["pages"][1])
    assert eeg.evaluate_export_eligibility_guard(**b_syn)["verdict"] == "export_complete_verified"

    # Negated contradiction banner NEVER upgrades contradicted page.
    b_nb = _contradicted_bundle(banner="No contradiction remains on this page.")
    assert "negated_contradiction_banner_refused" in eeg.evaluate_export_eligibility_guard(**b_nb)["refusals"]

    # Hedged / minimized contradiction banner stays unknown (never clean export).
    for h_ban in (
        "Contradicted page ostensibly relabelled draft with contradiction banner.",
        "Contradicted page barely relabelled draft with contradiction banner?",
    ):
        b_hb = _contradicted_bundle(banner=h_ban)
        rep_hb = eeg.evaluate_export_eligibility_guard(**b_hb)
        assert rep_hb["verdict"] == "unknown_incomplete", h_ban
        assert "ambiguous_contradiction_banner_polarity" in rep_hb["reasons"]

    # Altered verbatim provenance (citations / lifecycle / cost) & stale source digest refused.
    for mutate_key, mutate_val, expected_refusal in (
        ("citations_carried", ["src-1:line-999"], "provenance_verbatim_mismatch_refused"),
        ("lifecycle_carried", "reviewed", "provenance_verbatim_mismatch_refused"),
        ("cost_carried", {"model_calls": 1, "tokens_used": 99, "estimated_microusd": 5}, "provenance_verbatim_mismatch_refused"),
        ("source_page_digest", eeg.compute_content_digest("Old stale page text."), "stale_or_mismatched_source_digest_refused"),
    ):
        b_mut = _complete_bundle()
        b_mut["bundle_entries"][0][mutate_key] = mutate_val
        b_mut["bundle_entries"][0]["entry_seal"] = eeg.compute_entry_seal(b_mut["bundle_entries"][0])
        b_mut["bundle"] = eeg.build_bundle_record(
            bundle_id="bundle-1", run_id=b_mut["run_id"], format_name="json_bundle",
            status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
            entries=b_mut["bundle_entries"], pages=b_mut["pages"], destination_id="dest-1",
            exported_at_utc=T_3, rationale_text="Eligible pages exported with provenance footnotes preserved.",
        )
        assert expected_refusal in eeg.evaluate_export_eligibility_guard(**b_mut)["refusals"], mutate_key

    # Export digest mismatch refused.
    b_ed = _complete_bundle()
    b_ed["bundle"]["export_digest"] = eeg.compute_content_digest("wrong export digest")
    b_ed["bundle"]["bundle_seal"] = eeg.compute_bundle_seal(b_ed["bundle"])
    assert "export_digest_mismatch_refused" in eeg.evaluate_export_eligibility_guard(**b_ed)["refusals"]

    # Duplicate semantic page under second id refused (never inflates coverage).
    b_dp = _complete_bundle()
    b_dp["pages"].append(
        eeg.build_page_record(
            page_id="page-dup", run_id=b_dp["run_id"], lifecycle_state="active",
            content=b_dp["pages"][0]["content"], citations=["src-1:line-10"], cost_record=COST_ZERO, recorded_at_utc=T_1,
        )
    )
    assert "duplicate_semantic_page_refused" in eeg.evaluate_export_eligibility_guard(**b_dp)["refusals"]

    # Held-out closed-set polarity probes on bundle rationale (no word list memorized!).
    for hedged in (
        "Eligible pages ostensibly exported with provenance footnotes preserved.",
        "Eligible pages nominally exported with provenance footnotes preserved.",
        "Eligible pages arguably exported with provenance footnotes preserved.",
        "Eligible pages barely exported with provenance footnotes preserved.",
        "Eligible pages tentatively exported with provenance footnotes preserved.",
        "Eligible pages might be exported with provenance footnotes preserved.",
        "Eligible pages exported with provenance footnotes preserved?",
    ):
        b_hp = _complete_bundle()
        b_hp["bundle"]["rationale_text"] = hedged
        b_hp["bundle"]["bundle_seal"] = eeg.compute_bundle_seal(b_hp["bundle"])
        rep_hp = eeg.evaluate_export_eligibility_guard(**b_hp)
        assert rep_hp["verdict"] != "export_complete_verified", hedged
        assert "ambiguous_bundle_polarity" in rep_hp["reasons"], hedged

    # Encoded rationale fails closed.
    b64_rat = base64.b64encode(b"ostensibly clean").decode("ascii")
    b_enc = _complete_bundle()
    b_enc["bundle"]["rationale_text"] = f"Eligible bundle payload {b64_rat} exported."
    b_enc["bundle"]["bundle_seal"] = eeg.compute_bundle_seal(b_enc["bundle"])
    assert eeg.evaluate_export_eligibility_guard(**b_enc)["verdict"] != "export_complete_verified"

    # Secret-shaped content (incl. Item-0 ghp_ and AKIA shapes) blocked & never echoed verbatim.
    for tok in ("ghp_" + "A1b2C3d4E5f6G7h8I9j0", "AKIA" + "IOSFODNN7TESTKEY"):
        b_sec = _complete_bundle()
        b_sec["pages"][0] = eeg.build_page_record(
            page_id="page-1", run_id=b_sec["run_id"], lifecycle_state="active",
            content=f"Primary architecture document referencing {tok} inline.",
            citations=["src-1:line-10"], cost_record=COST_ZERO, recorded_at_utc=T_1,
        )
        b_sec["bundle_entries"][0] = eeg.build_bundle_entry_record(
            entry_id="entry-1", run_id=b_sec["run_id"], page_id="page-1",
            source_page_digest=b_sec["pages"][0]["content_digest"], exported_lifecycle_status="active",
            citations_carried=b_sec["pages"][0]["citations"], lifecycle_carried="active",
            cost_carried=b_sec["pages"][0]["cost_record"], recorded_at_utc=T_2,
        )
        b_sec["bundle"] = eeg.build_bundle_record(
            bundle_id="bundle-1", run_id=b_sec["run_id"], format_name="json_bundle",
            status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
            entries=b_sec["bundle_entries"], pages=b_sec["pages"], destination_id="dest-1",
            exported_at_utc=T_3, rationale_text="Eligible pages exported with provenance footnotes preserved.",
        )
        rep_sec = eeg.evaluate_export_eligibility_guard(**b_sec)
        assert rep_sec["verdict"] == "blocked_export_eligibility_violation", tok
        assert "secret_shaped_content_refused" in rep_sec["refusals"], tok
        kg_sec = eeg.export_export_eligibility_kg_triples(rep_sec, verify_source=b_sec)
        p_hub = eeg.project_to_portal_hub(rep_sec, verify_source=b_sec)
        p_gw = eeg.project_to_model_gateway(rep_sec, verify_source=b_sec)
        p_pc = eeg.project_to_policy_compile(rep_sec, verify_source=b_sec)
        for blob in (repr(rep_sec), repr(kg_sec), repr(p_hub), repr(p_gw), repr(p_pc)):
            assert tok not in blob


def test_item0_synthadoc8_residuals_secrets_polarity_projection_and_minors() -> None:
    from _compose import secret_shape_guard as ssg

    # 1. Undeclared secret shapes (glpat-, pypi-, SG., lowercase akia, plus npm_/hf_/dop_v1_/shpat_).
    tokens = [
        ("glpat-" + "AbCdEf1234567890", "gitlab_token"),
        ("pypi-" + "AgEIcHlwaS5vcmc123456", "pypi_token"),
        ("SG." + "AbCdEf123456" + "." + "ZyXwVu987654", "sendgrid_key"),
        ("akia" + "iosfodnn7testkey", "aws_access_key"),
        ("asia" + "0123456789abcdef", "aws_access_key"),
        ("npm_" + "AbCdEf0123456789XyZ", "npm_token"),
        ("hf_" + "AbCdEf0123456789XyZ", "huggingface_token"),
        ("dop_v1_" + "a1b2c3d4" * 4, "digitalocean_token"),
        ("shpat_" + "a1b2c3d4" * 3, "shopify_token"),
    ]
    for tok, expected_cls in tokens:
        assert expected_cls in ssg.scan_secret_shapes(tok), tok
        b_sec = _complete_bundle()
        b_sec["pages"][0] = eeg.build_page_record(
            page_id="page-1", run_id=b_sec["run_id"], lifecycle_state="active",
            content=f"Primary architecture document referencing {tok} inline.",
            citations=["src-1:line-10"], cost_record=COST_ZERO, recorded_at_utc=T_1,
        )
        b_sec["bundle_entries"][0] = eeg.build_bundle_entry_record(
            entry_id="entry-1", run_id=b_sec["run_id"], page_id="page-1",
            source_page_digest=b_sec["pages"][0]["content_digest"], exported_lifecycle_status="active",
            citations_carried=b_sec["pages"][0]["citations"], lifecycle_carried="active",
            cost_carried=b_sec["pages"][0]["cost_record"], recorded_at_utc=T_2,
        )
        b_sec["bundle"] = eeg.build_bundle_record(
            bundle_id="bundle-1", run_id=b_sec["run_id"], format_name="json_bundle",
            status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
            entries=b_sec["bundle_entries"], pages=b_sec["pages"], destination_id="dest-1",
            exported_at_utc=T_3, rationale_text="Eligible pages exported with provenance footnotes preserved.",
        )
        rep_sec = eeg.evaluate_export_eligibility_guard(**b_sec)
        assert rep_sec["verdict"] == "blocked_export_eligibility_violation", tok
        assert "secret_shaped_content_refused" in rep_sec["refusals"], tok
        kg_sec = eeg.export_export_eligibility_kg_triples(rep_sec, verify_source=b_sec)
        p_hub = eeg.project_to_portal_hub(rep_sec, verify_source=b_sec)
        p_gw = eeg.project_to_model_gateway(rep_sec, verify_source=b_sec)
        p_pc = eeg.project_to_policy_compile(rep_sec, verify_source=b_sec)
        for blob in (repr(rep_sec), repr(kg_sec), repr(p_hub), repr(p_gw), repr(p_pc)):
            assert tok not in blob

    # Benign lookalikes must still pass cleanly.
    assert ssg.scan_secret_shapes("glpat-doc pypi-index SG.short SG.foo.bar akia-note npm_install hf_model_card dop_note shpat_label") == []
    for benign in (
        "Reference glpat-doc, pypi-index, SG.short, SG.foo.bar, akia-note, npm_ref, hf_ref, dop_ref, and shpat_ref.",
        "Reports cover Asia and Africa regional documentation packages including pypi-guide.",
    ):
        assert ssg.scan_secret_shapes(benign) == [], benign
        b_ok = _complete_bundle()
        b_ok["pages"][0] = eeg.build_page_record(
            page_id="page-1", run_id=b_ok["run_id"], lifecycle_state="active",
            content=benign, citations=["src-1:line-10"], cost_record=COST_ZERO, recorded_at_utc=T_1,
        )
        b_ok["bundle_entries"][0] = eeg.build_bundle_entry_record(
            entry_id="entry-1", run_id=b_ok["run_id"], page_id="page-1",
            source_page_digest=b_ok["pages"][0]["content_digest"], exported_lifecycle_status="active",
            citations_carried=b_ok["pages"][0]["citations"], lifecycle_carried="active",
            cost_carried=b_ok["pages"][0]["cost_record"], recorded_at_utc=T_2,
        )
        b_ok["bundle"] = eeg.build_bundle_record(
            bundle_id="bundle-1", run_id=b_ok["run_id"], format_name="json_bundle",
            status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
            entries=b_ok["bundle_entries"], pages=b_ok["pages"], destination_id="dest-1",
            exported_at_utc=T_3, rationale_text="Eligible pages exported with provenance footnotes preserved.",
        )
        assert eeg.evaluate_export_eligibility_guard(**b_ok)["verdict"] == "export_complete_verified", benign

    # 2. Negated bundle rationale without explicit favourable label must NEVER complete.
    for neg_rat in (
        "Not eligible pages exported.",
        "Eligible pages not exported with provenance preserved.",
        "No eligible pages exported.",
    ):
        b_neg = _complete_bundle()
        b_neg["bundle"]["rationale_text"] = neg_rat
        b_neg["bundle"]["bundle_seal"] = eeg.compute_bundle_seal(b_neg["bundle"])
        rep_neg = eeg.evaluate_export_eligibility_guard(**b_neg)
        assert rep_neg["verdict"] == "blocked_export_eligibility_violation", neg_rat
        assert "negated_bundle_rationale_refused" in rep_neg["refusals"], neg_rat

    # 3. No-source projection promotion flag:
    # (a) Re-sealed contradictory partial->complete flip raises on no-source KG & projections.
    b_p = _complete_bundle()
    b_p["bundle_entries"][0] = eeg.build_bundle_entry_record(
        entry_id="entry-1", run_id=b_p["run_id"], page_id="page-1",
        source_page_digest=b_p["pages"][0]["content_digest"], exported_lifecycle_status="active",
        provenance_carried=["citations", "lifecycle"], provenance_dropped=["cost"], recorded_at_utc=T_2,
    )
    b_p["bundle"] = eeg.build_bundle_record(
        bundle_id="bundle-1", run_id=b_p["run_id"], format_name="json_bundle",
        status_filter="default_eligible", bundle_marker="marker-export-bundle-1",
        entries=b_p["bundle_entries"], pages=b_p["pages"], destination_id="dest-1",
        exported_at_utc=T_3, rationale_text="Eligible pages exported with cost provenance dropped.",
    )
    rep_partial = eeg.evaluate_export_eligibility_guard(**b_p)
    assert rep_partial["verdict"] == "export_partial"
    flipped = copy.deepcopy(rep_partial)
    flipped["complete_eligible"] = True
    flipped["claim_blocked"] = False
    flipped["evaluation_seal"] = eeg.compute_evaluation_seal(flipped)
    for fn in (
        eeg.export_export_eligibility_kg_triples,
        eeg.project_to_portal_hub,
        eeg.project_to_model_gateway,
        eeg.project_to_policy_compile,
    ):
        with pytest.raises(eeg.ExportEligibilityFailure, match="rederivation_mismatch"):
            fn(flipped)

    # Even flipping verdict string to export_complete_verified while per-item audits retain provenance_dropped fails.
    flipped_v = copy.deepcopy(rep_partial)
    flipped_v["verdict"] = "export_complete_verified"
    flipped_v["complete_eligible"] = True
    flipped_v["partial"] = False
    flipped_v["claim_blocked"] = False
    flipped_v["provenance_incomplete"] = False
    flipped_v["reasons"] = []
    flipped_v["denominator"]["named_dropped_provenance_count"] = 0
    flipped_v["evaluation_seal"] = eeg.compute_evaluation_seal(flipped_v)
    with pytest.raises(eeg.ExportEligibilityFailure, match="rederivation_mismatch"):
        eeg.project_to_portal_hub(flipped_v)

    # (b) Even an internally consistent complete report projected WITHOUT verify_source never emits promotion flags.
    b_ok = _complete_bundle()
    rep_ok = eeg.evaluate_export_eligibility_guard(**b_ok)
    p_hub_ns = eeg.project_to_portal_hub(rep_ok)
    assert p_hub_ns["verification_mode"] == "unverifiable_no_source_records"
    assert p_hub_ns["source_binding_verified"] is False
    assert p_hub_ns["complete_eligible"] is False
    assert p_hub_ns["complete_export_gate_passed"] is False
    p_gw_ns = eeg.project_to_model_gateway(rep_ok)
    assert p_gw_ns["complete_eligible"] is False
    kg_ns = eeg.export_export_eligibility_kg_triples(rep_ok)
    assert kg_ns["export_verification"] == "unverifiable_no_source_records"
    assert {"subject": f"export_eligibility:{rep_ok['run_id']}", "predicate": "eeg_complete_eligible", "object": "false"} in kg_ns["triples"]

    # 4a. Shrunk inventory + fleetwide/corpuswide scope without reference_inventory -> unknown_incomplete.
    b_ws = _complete_bundle()
    b_ws["inventory"]["expected_page_ids"] = ["page-1", "page-2"]
    b_ws["inventory"]["expected_excluded_page_ids"] = []
    b_ws["inventory"]["declared_total_pages"] = 2
    b_ws["inventory"]["inventory_seal"] = eeg.compute_inventory_seal(b_ws["inventory"])
    for scope_syn in ("fleetwide", "corpuswide", "entire_corpus"):
        rep_ws = eeg.evaluate_export_eligibility_guard(**b_ws, declared_scope=scope_syn)
        assert rep_ws["verdict"] == "unknown_incomplete", scope_syn
        assert "whole_scope_missing_reference_inventory" in rep_ws["reasons"], scope_syn

    # 4b. ingest_events None or [] -> unknown_incomplete (never complete).
    for empty_ev in (None, []):
        b_ev = _complete_bundle()
        b_ev["ingest_events"] = empty_ev
        rep_ev = eeg.evaluate_export_eligibility_guard(**b_ev)
        assert rep_ev["verdict"] == "unknown_incomplete", empty_ev
        assert "missing_ingest_events" in rep_ev["reasons"], empty_ev

    # 4c. Marker-in-path re-ingest (fresh digest, no bundle_marker field) -> detected & blocked/flagged.
    for mp in ("/external/marker-export-bundle-1.md", "/external/copy_bundle-1_rev.json", "/external/export_bundle_99.md"):
        b_mp = _complete_bundle()
        b_mp["ingest_events"].append(
            eeg.build_ingest_event_record(
                event_id="ev-path-marker",
                run_id=b_mp["run_id"],
                ingest_path=mp,
                content_digest=eeg.compute_content_digest(f"Fresh digest for {mp}"),
                counted_as_new_evidence=True,
                recorded_at_utc=T_3,
            )
        )
        rep_mp = eeg.evaluate_export_eligibility_guard(**b_mp)
        assert rep_mp["verdict"] == "blocked_export_eligibility_violation", mp
        assert rep_mp["reingest_detected"] is True, mp
        assert "self_ingest_independence_collapse_refused" in rep_mp["refusals"], mp
        ev_audit = next(a for a in rep_mp["ingest_event_audits"] if a["event_id"] == "ev-path-marker")
        assert "marker_in_path" in ev_audit["matched_by"], mp

