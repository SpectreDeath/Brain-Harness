"""Core unit tests, full negative-test matrix, inventory-completeness, and metamorphic probes for Synthadoc #4."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import retraction_derived_copies as rdc  # noqa: E402

AS_OF = "2026-12-29T15:00:00Z"
T_1 = "2026-12-29T14:10:00Z"
T_2 = "2026-12-29T14:20:00Z"
T_3 = "2026-12-29T14:30:00Z"
T_4 = "2026-12-29T14:40:00Z"
T_WM_PREV = "2026-12-29T14:00:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"

CANARY_KEY = "sk_test_canary98765432"


def _scan_matches_for_copies(copies: list[dict], *, canary_values: tuple[str, ...] = ()) -> list[dict]:
    out: list[dict] = []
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


def _complete_bundle(
    run_id: str = "run-rdc1",
    *,
    surface: str = "portal_hub",
    scan_mode: str = "full",
    include_backfill: bool = True,
    with_apply: bool = True,
    with_post: bool = True,
    canary: str = CANARY_KEY,
) -> dict:
    p1 = rdc.build_page_record(
        page_id="page-1",
        run_id=run_id,
        page_status="modified",
        modified_at_utc=T_1,
        content="Subject-1 notes with redacted marker placeholder.",
    )
    copies = [
        rdc.build_copy_record(copy_id="cp-snap", page_id="page-1", copy_kind="snapshot", content=f"api_key={canary}", predates_scanner=include_backfill),
        rdc.build_copy_record(copy_id="cp-cite", page_id="page-1", copy_kind="citation", content="Clean citation text for Subject-1."),
        rdc.build_copy_record(copy_id="cp-side", page_id="page-1", copy_kind="sidecar", content="Clean sidecar metadata."),
        rdc.build_copy_record(copy_id="cp-exp", page_id="page-1", copy_kind="export", content=f"api_key={canary}"),
        rdc.build_copy_record(copy_id="cp-cache", page_id="page-1", copy_kind="cache", content="Clean cache entry."),
    ]
    copy_ids = [c["copy_id"] for c in copies]
    bf_ids = [c["copy_id"] for c in copies if c["predates_scanner"]]
    matches = _scan_matches_for_copies(copies, canary_values=(canary,))

    inv = rdc.build_inventory_record(
        inventory_id="inv-rdc1",
        run_id=run_id,
        recorded_at_utc=T_1,
        expected_page_ids=["page-1"],
        declared_total_pages=1,
        expected_copy_ids=copy_ids,
        expected_backfill_copy_ids=bf_ids,
    )
    scan = rdc.build_scan_record(
        scan_id="sc-1",
        run_id=run_id,
        scan_mode=scan_mode,
        recorded_at_utc=T_1,
        previous_watermark_utc=T_WM_PREV if scan_mode == "incremental" else None,
        new_watermark_utc=T_1,
        watermark_gap=False,
        scanned_page_ids=["page-1"],
        changed_page_ids=["page-1"] if scan_mode == "incremental" else [],
        backfill_copy_ids=bf_ids,
        matches=matches,
    )
    conf = rdc.build_confirmation_record(
        confirmation_id="cf-1",
        run_id=run_id,
        scan_id="sc-1",
        scan_digest=scan["scan_digest"],
        approver_id="reviewer-1",
        recorded_at_utc=T_2,
        confirmed_page_ids=["page-1"],
        confirmed_copy_ids=copy_ids,
        dry_run_only=False,
        scope_text="Apply retraction across confirmed copies for Subject-1.",
    )
    ap = (
        rdc.build_apply_record(
            apply_id="ap-1",
            run_id=run_id,
            scan_id="sc-1",
            confirmation_id="cf-1",
            recorded_at_utc=T_3,
            applied_page_ids=["page-1"],
            applied_copy_ids=copy_ids,
            backfilled_copy_ids=bf_ids,
            redacted_copy_ids=["cp-snap", "cp-exp"],
            unredacted_remainder_copy_ids=[],
            reason_text="Applied confirmed retraction and backfill.",
        )
        if with_apply
        else None
    )
    post_texts = {
        "cp-snap": "[REDACTED]",
        "cp-cite": "Clean citation text for Subject-1.",
        "cp-side": "Clean sidecar metadata.",
        "cp-exp": "[REDACTED]",
        "cp-cache": "Clean cache entry.",
    }
    ps = (
        rdc.build_post_scan_record(
            post_scan_id="ps-1",
            run_id=run_id,
            apply_id="ap-1",
            recorded_at_utc=T_4,
            rescanned_copy_ids=copy_ids,
            residual_matches=[],
            post_copy_digests={k: rdc.compute_content_digest(v) for k, v in post_texts.items()},
            post_copy_texts=post_texts,
        )
        if with_post and with_apply
        else None
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "node-a",
        "inventory": inv,
        "pages": [p1],
        "derived_copies": copies,
        "scan": scan,
        "confirmation": conf if with_apply else None,
        "apply": ap,
        "post_scan": ps,
        "as_of_utc": AS_OF,
        "canary_values": (canary,),
    }


def test_honest_complete_canary_dry_run_shuffle_and_floor_policy() -> None:
    b = _complete_bundle()
    rep = rdc.evaluate_retraction(**b)
    assert rep["verdict"] == "retraction_complete_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["dry_run_only"] is False
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["denominator"]["redacted_copy_count"] == 2
    assert rep["denominator"]["clean_no_match_copy_count"] == 3
    assert rep["denominator"]["backfill_covered_count"] == 1
    assert rep["denominator"]["backfill_missing_count"] == 0

    # Canary value must NEVER appear in report, KG triples, or projections!
    kg = rdc.export_retraction_kg_triples(rep, verify_source=b)
    p_hub = rdc.project_to_portal_hub(rep, verify_source=b)
    p_gw = rdc.project_to_model_gateway(rep, verify_source=b)
    p_pol = rdc.project_to_policy_compile(rep, verify_source=b)
    for obj in (rep, kg, p_hub, p_gw, p_pol):
        assert CANARY_KEY.lower() not in rdc.canonical_json(obj).lower()
        assert obj["absence_claimable"] is False

    # Verify source-bound re-derivation.
    assert rdc.verify_retraction_evaluation(rep, **b)["verified"] is True

    # Shuffled copies & matches produce identical verdict and evaluation_seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(42)
    rng.shuffle(b_shuf["derived_copies"])
    shuf_m = list(b_shuf["scan"]["matches"])
    rng.shuffle(shuf_m)
    b_shuf["scan"]["matches"] = shuf_m
    b_shuf["scan"]["scan_digest"] = rdc.compute_scan_digest(b_shuf["scan"])
    b_shuf["scan"]["scan_seal"] = rdc.compute_scan_seal(b_shuf["scan"])
    b_shuf["confirmation"]["scan_digest"] = b_shuf["scan"]["scan_digest"]
    b_shuf["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_shuf["confirmation"])
    rep_shuf = rdc.evaluate_retraction(**b_shuf)
    assert rep_shuf["verdict"] == rep["verdict"]
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]

    # Dry-run verdict is strictly distinct from applied complete!
    b_dry = _complete_bundle(scan_mode="dry_run", with_apply=False, with_post=False)
    rep_dry = rdc.evaluate_retraction(**b_dry)
    assert rep_dry["verdict"] == "retraction_dry_run_ready"
    assert rep_dry["dry_run_only"] is True
    assert rep_dry["promotion_eligible"] is False
    assert rep_dry["claim_blocked"] is True
    assert rep_dry["denominator"]["dry_run_flagged_copy_count"] == 2

    # Boundary-at-floor policy accepted.
    pol_floor = {
        "max_pages": 1,
        "max_copies": 5,
        "max_matches": 2,
        "max_staleness_seconds": 60,
        "min_expected_pages": 1,
    }
    b_fl = _complete_bundle()
    b_fl["inventory"]["recorded_at_utc"] = AS_OF
    b_fl["inventory"]["inventory_seal"] = rdc.compute_inventory_seal(b_fl["inventory"])
    b_fl["scan"]["recorded_at_utc"] = AS_OF
    b_fl["scan"]["scan_seal"] = rdc.compute_scan_seal(b_fl["scan"])
    b_fl["confirmation"]["recorded_at_utc"] = AS_OF
    b_fl["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_fl["confirmation"])
    b_fl["apply"]["recorded_at_utc"] = AS_OF
    b_fl["apply"]["apply_seal"] = rdc.compute_apply_seal(b_fl["apply"])
    b_fl["post_scan"]["recorded_at_utc"] = AS_OF
    b_fl["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_fl["post_scan"])
    assert rdc.evaluate_retraction(**b_fl, policy=pol_floor)["verdict"] == "retraction_complete_verified"


def test_incremental_watermark_and_backfill_honesty() -> None:
    # Honest incremental scan with unchanged page digest evidence completes.
    b_inc = _complete_bundle(scan_mode="incremental")
    p2 = rdc.build_page_record(page_id="page-2", run_id="run-rdc1", page_status="unchanged", modified_at_utc="2026-12-29T13:00:00Z", content="Unchanged page.")
    b_inc["pages"].append(p2)
    b_inc["inventory"]["expected_page_ids"] = ["page-1", "page-2"]
    b_inc["inventory"]["declared_total_pages"] = 2
    b_inc["inventory"]["inventory_seal"] = rdc.compute_inventory_seal(b_inc["inventory"])
    b_inc["scan"]["unchanged_page_digests"] = {"page-2": p2["content_digest"]}
    b_inc["scan"]["scan_digest"] = rdc.compute_scan_digest(b_inc["scan"])
    b_inc["scan"]["scan_seal"] = rdc.compute_scan_seal(b_inc["scan"])
    b_inc["confirmation"]["scan_digest"] = b_inc["scan"]["scan_digest"]
    b_inc["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_inc["confirmation"])
    rep_inc = rdc.evaluate_retraction(**b_inc)
    assert rep_inc["verdict"] == "retraction_complete_verified"
    assert rep_inc["denominator"]["unchanged_verified_page_count"] == 1

    # Watermark gap -> full_scan_required unknown, never clean.
    b_gap = copy.deepcopy(b_inc)
    b_gap["scan"]["watermark_gap"] = True
    b_gap["scan"]["scan_digest"] = rdc.compute_scan_digest(b_gap["scan"])
    b_gap["scan"]["scan_seal"] = rdc.compute_scan_seal(b_gap["scan"])
    b_gap["confirmation"]["scan_digest"] = b_gap["scan"]["scan_digest"]
    b_gap["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_gap["confirmation"])
    rep_gap = rdc.evaluate_retraction(**b_gap)
    assert rep_gap["verdict"] == "unknown_incomplete"
    assert rep_gap["full_scan_required"] is True

    # Missing digest evidence for unchanged page -> unknown.
    b_nodig = copy.deepcopy(b_inc)
    b_nodig["scan"]["unchanged_page_digests"] = {}
    b_nodig["scan"]["scan_digest"] = rdc.compute_scan_digest(b_nodig["scan"])
    b_nodig["scan"]["scan_seal"] = rdc.compute_scan_seal(b_nodig["scan"])
    b_nodig["confirmation"]["scan_digest"] = b_nodig["scan"]["scan_digest"]
    b_nodig["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_nodig["confirmation"])
    assert rdc.evaluate_retraction(**b_nodig)["verdict"] == "unknown_incomplete"

    # Modified page omitted from incremental denominator / watermark advanced past it -> blocked.
    b_skip = copy.deepcopy(b_inc)
    b_skip["pages"][1]["modified_at_utc"] = "2026-12-29T14:05:00Z"  # after prev_wm 14:00
    rep_skip = rdc.evaluate_retraction(**b_skip)
    assert rep_skip["verdict"] == "blocked_retraction_violation"
    assert "watermark_skipped_modified_page_refused" in rep_skip["refusals"]

    # Missing backfill on copy predating scanner -> partial.
    b_nobf = _complete_bundle(include_backfill=True)
    b_nobf["scan"]["backfill_copy_ids"] = []
    b_nobf["scan"]["scan_digest"] = rdc.compute_scan_digest(b_nobf["scan"])
    b_nobf["scan"]["scan_seal"] = rdc.compute_scan_seal(b_nobf["scan"])
    b_nobf["confirmation"]["scan_digest"] = b_nobf["scan"]["scan_digest"]
    b_nobf["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_nobf["confirmation"])
    b_nobf["apply"]["backfilled_copy_ids"] = []
    b_nobf["apply"]["apply_seal"] = rdc.compute_apply_seal(b_nobf["apply"])
    rep_nobf = rdc.evaluate_retraction(**b_nobf)
    assert rep_nobf["verdict"] == "retraction_partial"
    assert rep_nobf["denominator"]["backfill_missing_count"] == 1


def test_negative_matrix_types_policy_forgery_lifecycle_and_residuals() -> None:
    # Missing / empty / null -> unknown, never fabricated pass.
    rep_none = rdc.evaluate_retraction()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["promotion_eligible"] is False

    # Policy floors: unknown keys, weakening, null policy, bool/NaN/Infinity/negative/zero/huge bounds.
    assert rdc.validate_policy(None) == rdc.DEFAULT_POLICY
    with pytest.raises(rdc.RetractionFailure):
        rdc.validate_policy({"allow_secret_values_in_audit": True})
    with pytest.raises(rdc.RetractionFailure):
        rdc.validate_policy({"require_confirmation_for_apply": False})
    with pytest.raises(rdc.RetractionFailure):
        rdc.validate_policy({"skip_backfill": True})
    with pytest.raises(rdc.RetractionFailure):
        rdc.validate_policy({"trust_caller": True})
    for bad in (True, False, "10", 1.5, float("nan"), float("inf"), 0, -5, 10**400):
        with pytest.raises(rdc.RetractionFailure):
            rdc.validate_policy({"max_pages": bad})

    # Strict JSON rejects duplicate keys & NaN/Infinity.
    with pytest.raises(rdc.RetractionFailure):
        rdc.strict_loads('{"a":1,"a":2}')
    with pytest.raises(rdc.RetractionFailure):
        rdc.strict_loads('{"a":NaN}')

    # Secret value key forbidden in match audit.
    b_val = _complete_bundle()
    b_val["scan"]["matches"][0]["value"] = CANARY_KEY
    with pytest.raises(rdc.RetractionFailure) as exc:
        rdc.evaluate_retraction(**b_val)
    assert exc.value.code == "secret_value_in_audit_refused"

    # String-bool / bool-as-int / wrong-type timestamp.
    b_sb = _complete_bundle()
    b_sb["scan"]["watermark_gap"] = "false"
    with pytest.raises(rdc.RetractionFailure):
        rdc.evaluate_retraction(**b_sb)
    b_ts = _complete_bundle()
    b_ts["scan"]["recorded_at_utc"] = 123456
    with pytest.raises(rdc.RetractionFailure):
        rdc.evaluate_retraction(**b_ts)

    # Stale and future timestamps.
    b_stale = _complete_bundle()
    b_stale["inventory"]["recorded_at_utc"] = T_OLD
    b_stale["inventory"]["inventory_seal"] = rdc.compute_inventory_seal(b_stale["inventory"])
    assert rdc.evaluate_retraction(**b_stale)["verdict"] == "unknown_incomplete"
    b_fut = _complete_bundle()
    b_fut["scan"]["recorded_at_utc"] = T_FUT
    b_fut["scan"]["scan_seal"] = rdc.compute_scan_seal(b_fut["scan"])
    assert rdc.evaluate_retraction(**b_fut)["verdict"] == "blocked_retraction_violation"

    # Out-of-order lifecycle timestamps (re-sealed confirmation before scan, apply before confirmation).
    b_ord = _complete_bundle()
    b_ord["confirmation"]["recorded_at_utc"] = "2026-12-29T14:05:00Z"  # before scan 14:10
    b_ord["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_ord["confirmation"])
    assert "out_of_order_lifecycle_timestamp_refused" in rdc.evaluate_retraction(**b_ord)["refusals"]

    # Dry-run-only confirmation cannot authorize apply.
    b_dr_cf = _complete_bundle()
    b_dr_cf["confirmation"]["dry_run_only"] = True
    b_dr_cf["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_dr_cf["confirmation"])
    assert "dry_run_confirmation_cannot_apply_refused" in rdc.evaluate_retraction(**b_dr_cf)["refusals"]

    # Mutually exclusive redacted + unredacted flags refused.
    b_mux = _complete_bundle()
    b_mux["apply"]["unredacted_remainder_copy_ids"] = ["cp-snap"]
    b_mux["apply"]["apply_seal"] = rdc.compute_apply_seal(b_mux["apply"])
    assert "contradictory_copy_flags_refused" in rdc.evaluate_retraction(**b_mux)["refusals"]

    # Forged / missing seal on report rejected cleanly (never raw KeyError).
    rep = rdc.evaluate_retraction(**_complete_bundle())
    no_seal = dict(rep)
    no_seal.pop("evaluation_seal")
    with pytest.raises(rdc.RetractionFailure):
        rdc.export_retraction_kg_triples(no_seal)

    # Tampered re-sealed count rejected by both internal check and source re-derivation.
    tampered = copy.deepcopy(rep)
    tampered["denominator"]["redacted_copy_count"] = 99
    tampered["evaluation_seal"] = rdc.compute_evaluation_seal(tampered)
    with pytest.raises(rdc.RetractionFailure):
        rdc.export_retraction_kg_triples(tampered)

    # Cross-run replay rejected.
    b_xr = _complete_bundle()
    b_xr["confirmation"]["run_id"] = "other-run"
    b_xr["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_xr["confirmation"])
    assert "cross_run_record_refused" in rdc.evaluate_retraction(**b_xr)["refusals"]


def test_inventory_completeness_and_metamorphic_surface_form_probes() -> None:
    # Weakened inventory (dropping cache/export from declared_copy_kinds) -> blocked.
    b_wk = _complete_bundle()
    b_wk["inventory"]["declared_copy_kinds"] = ["snapshot", "citation", "sidecar", "export"]
    b_wk["inventory"]["inventory_seal"] = rdc.compute_inventory_seal(b_wk["inventory"])
    assert "inventory_weakened_refused" in rdc.evaluate_retraction(**b_wk)["refusals"]

    # Whole-scope claim (corpuswide) without reference_inventory -> blocked; with matching reference -> complete.
    assert rdc.evaluate_retraction(**_complete_bundle(), declared_scope="corpuswide")["verdict"] == "blocked_retraction_violation"
    b_ref = _complete_bundle()
    ref_inv = copy.deepcopy(b_ref["inventory"])
    ref_inv["inventory_id"] = "ref-inv-rdc1"
    ref_inv["inventory_seal"] = rdc.compute_inventory_seal(ref_inv)
    assert rdc.evaluate_retraction(**b_ref, reference_inventory=ref_inv, declared_scope="corpuswide")["verdict"] == "retraction_complete_verified"

    # Confirmation mismatch either direction (confirmed > applied) -> unknown, never complete.
    b_cm = _complete_bundle()
    b_cm["apply"]["applied_copy_ids"] = ["cp-snap", "cp-cite", "cp-side", "cp-exp"]  # dropped cp-cache
    b_cm["apply"]["apply_seal"] = rdc.compute_apply_seal(b_cm["apply"])
    assert rdc.evaluate_retraction(**b_cm)["verdict"] == "unknown_incomplete"

    # Duplicate semantic copy under second id deduped & refused.
    b_dup = _complete_bundle()
    dup_cp = copy.deepcopy(b_dup["derived_copies"][1])
    dup_cp["copy_id"] = "cp-cite-dup"
    b_dup["derived_copies"].append(dup_cp)
    assert "duplicate_semantic_copy_refused" in rdc.evaluate_retraction(**b_dup)["refusals"]

    # Ghost copy counted unredacted remainder, never clean.
    b_gh = _complete_bundle()
    gh_cp = rdc.build_copy_record(copy_id="cp-ghost", page_id="page-1", copy_kind="cache", content="Ghost copy data.", expected_present=False)
    b_gh["derived_copies"].append(gh_cp)
    rep_gh = rdc.evaluate_retraction(**b_gh)
    assert rep_gh["verdict"] != "retraction_complete_verified"
    assert "cp-ghost" in rep_gh["unredacted_copy_ids"]

    # Legitimately empty inventory with zero expected and no clean claim -> unknown_incomplete (NOT blocked).
    empty_inv = rdc.build_inventory_record(
        inventory_id="inv-empty", run_id="run-empty", recorded_at_utc=T_1,
        expected_page_ids=[], declared_total_pages=0, expected_copy_ids=[], expected_backfill_copy_ids=[],
    )
    empty_scan = rdc.build_scan_record(
        scan_id="sc-empty", run_id="run-empty", scan_mode="full", recorded_at_utc=T_1,
        previous_watermark_utc=None, new_watermark_utc=T_1, scanned_page_ids=[], matches=[],
    )
    rep_emp = rdc.evaluate_retraction(
        run_id="run-empty", surface="portal_hub", node_id="node-a",
        inventory=empty_inv, pages=[], derived_copies=[], scan=empty_scan, as_of_utc=AS_OF,
    )
    assert rep_emp["verdict"] == "unknown_incomplete"
    # Claiming clean on empty inventory -> blocked.
    rep_emp_bad = rdc.evaluate_retraction(
        run_id="run-empty", surface="portal_hub", node_id="node-a",
        inventory=empty_inv, pages=[], derived_copies=[], scan=empty_scan, as_of_utc=AS_OF, declared_label="clean",
    )
    assert rep_emp_bad["verdict"] == "blocked_retraction_violation"

    # Undeclared secret-like shape (URL with query token) -> unknown, never clean.
    b_und = _complete_bundle()
    b_und["derived_copies"][1] = rdc.build_copy_record(
        copy_id="cp-cite", page_id="page-1", copy_kind="citation",
        content="See https://example.invalid/doc?sig=abcdef123456 for notes.",
    )
    assert rdc.evaluate_retraction(**b_und)["verdict"] == "unknown_incomplete"

    # Redaction marker variants are NOT mistaken for secrets.
    for marker in ("[REDACTED]", "[ redacted ]", "<REDACTED:api_key>", "REDACTED_BY_POLICY"):
        m, u = rdc.scan_text_for_matches(marker, "cp-test")
        assert m == [] and u == [], marker

    # Secret-shape canary variants (whitespace-split, curly-quote, punctuation-interleaved) STILL caught in post-scan!
    for evasive in (
        "s k _ t e s t _ c a n a r y 9 8 7 6 5 4 3 2",
        "\u201cSK_TEST_CANARY98765432\u201d",
        "[REDACTED] sk-test.canary-9876-5432",
    ):
        b_res = _complete_bundle()
        b_res["post_scan"]["post_copy_texts"]["cp-snap"] = evasive
        b_res["post_scan"]["post_copy_digests"]["cp-snap"] = rdc.compute_content_digest(evasive)
        b_res["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_res["post_scan"])
        rep_res = rdc.evaluate_retraction(**b_res)
        assert rep_res["verdict"] == "blocked_retraction_violation", evasive
        assert "residual_match_detected_refused" in rep_res["refusals"], evasive
        assert CANARY_KEY.lower() not in rdc.canonical_json(rep_res).lower()

    # Metamorphic surface-form checks on semantic key (meaning-preserving vs meaning-inverting).
    assert rdc.semantic_text_key("Snapshots scrubbed, exports verified!") == rdc.semantic_text_key("  snapshot redacted; export checked\u2019")
    assert rdc.semantic_text_key("Only redact cache copy") != rdc.semantic_text_key("Redact only cache copy")
    assert rdc.semantic_text_key("Redact cache copy") != rdc.semantic_text_key("Retain cache copy")

    # Negated / dry-run / antonym confirmations never authorize apply.
    for bad_scope in (
        "Do not apply retraction.",
        "Never redact derived copies.",
        "No longer in scope for apply.",
        "Fail to scan exports.",
        "Avoid applying retraction.",
        "Refrain from redacting cache.",
        "Without approval apply retraction.",
        "Cease retraction apply.",
        "Exclude cache copy from apply.",
        "Retain secret copy unredacted.",
        "Dry-run only for Subject-1.",
        "Do not fail to apply retraction.",
    ):
        b_neg = _complete_bundle()
        b_neg["confirmation"]["scope_text"] = bad_scope
        b_neg["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_neg["confirmation"])
        rep_neg = rdc.evaluate_retraction(**b_neg)
        assert rep_neg["verdict"] != "retraction_complete_verified", bad_scope
        assert rep_neg["promotion_eligible"] is False, bad_scope

    # De-scoped live surface rejected outright.
    with pytest.raises(rdc.RetractionFailure):
        rdc.evaluate_retraction(**_complete_bundle(surface="live_knowledge_store"))
    # No-source export verification label honestly states not source-rederived.
    rep_ok = rdc.evaluate_retraction(**_complete_bundle())
    assert rdc.verify_retraction_evaluation(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert rdc.export_retraction_kg_triples(rep_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"


def test_item0_post_apply_evidence_denominator_residuals_and_benign() -> None:
    # 1. Empty post_copy_texts & empty post_copy_digests -> unknown_incomplete, never complete.
    b_empty = _complete_bundle()
    b_empty["post_scan"]["post_copy_texts"] = {}
    b_empty["post_scan"]["post_copy_digests"] = {}
    b_empty["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_empty["post_scan"])
    rep_empty = rdc.evaluate_retraction(**b_empty)
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["promotion_eligible"] is False
    assert rep_empty["denominator"]["post_evidence_covered_count"] == 0
    assert rep_empty["denominator"]["post_evidence_missing_count"] == 5

    # 2. Missing post_copy_texts (even with all post_copy_digests present) -> unknown_incomplete.
    b_notxt = _complete_bundle()
    del b_notxt["post_scan"]["post_copy_texts"]
    b_notxt["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_notxt["post_scan"])
    rep_notxt = rdc.evaluate_retraction(**b_notxt)
    assert rep_notxt["verdict"] == "unknown_incomplete"
    assert rep_notxt["promotion_eligible"] is False
    assert rep_notxt["denominator"]["post_evidence_text_count"] == 0

    # 3. Empty post_copy_digests (even with all post_copy_texts present) -> unknown_incomplete.
    b_nodig = _complete_bundle()
    b_nodig["post_scan"]["post_copy_digests"] = {}
    b_nodig["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_nodig["post_scan"])
    rep_nodig = rdc.evaluate_retraction(**b_nodig)
    assert rep_nodig["verdict"] == "unknown_incomplete"
    assert rep_nodig["promotion_eligible"] is False
    assert rep_nodig["denominator"]["post_evidence_digest_count"] == 0

    # 4. Clean-only subset evidence (omits matched copies cp-snap and cp-exp) -> caps verdict & blocks whole-scope claim.
    b_sub = _complete_bundle()
    clean_only = ("cp-cite", "cp-side", "cp-cache")
    b_sub["post_scan"]["post_copy_texts"] = {k: v for k, v in b_sub["post_scan"]["post_copy_texts"].items() if k in clean_only}
    b_sub["post_scan"]["post_copy_digests"] = {k: v for k, v in b_sub["post_scan"]["post_copy_digests"].items() if k in clean_only}
    b_sub["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_sub["post_scan"])
    rep_sub = rdc.evaluate_retraction(**b_sub)
    assert rep_sub["verdict"] == "unknown_incomplete"
    assert rep_sub["promotion_eligible"] is False
    assert rep_sub["denominator"]["post_evidence_clean_only_subset_count"] == 2
    ref_inv = copy.deepcopy(b_sub["inventory"])
    ref_inv["inventory_id"] = "ref-inv-sub"
    ref_inv["inventory_seal"] = rdc.compute_inventory_seal(ref_inv)
    rep_sub_whole = rdc.evaluate_retraction(**b_sub, reference_inventory=ref_inv, declared_scope="corpuswide")
    assert rep_sub_whole["verdict"] == "blocked_retraction_violation"
    assert "subset_presented_whole_refused" in rep_sub_whole["refusals"]

    # 5. Tampered re-sealed post_evidence_covered_count rejected by verify / KG / projection.
    rep_ok = rdc.evaluate_retraction(**_complete_bundle())
    assert rep_ok["verdict"] == "retraction_complete_verified"
    assert rep_ok["denominator"]["post_evidence_expected_count"] == 5
    assert rep_ok["denominator"]["post_evidence_covered_count"] == 5
    assert rep_ok["denominator"]["post_evidence_missing_count"] == 0
    bad_rep = copy.deepcopy(rep_ok)
    bad_rep["denominator"]["post_evidence_covered_count"] = 2
    bad_rep["evaluation_seal"] = rdc.compute_evaluation_seal(bad_rep)
    with pytest.raises(rdc.RetractionFailure):
        rdc.export_retraction_kg_triples(bad_rep)
    with pytest.raises(rdc.RetractionFailure):
        rdc.project_to_portal_hub(bad_rep)


def test_item0_undeclared_secret_shapes_and_benign_controls() -> None:
    import base64

    jwt_sample = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
    b64_canary = base64.b64encode(CANARY_KEY.encode("utf-8")).decode("ascii")
    b64_url_canary = base64.urlsafe_b64encode(CANARY_KEY.encode("utf-8")).decode("ascii").rstrip("=")
    hex64_sample = "a3f190c8e74b2d56019f8c7b6a5d4e3f20192837465564738291a0b1c2d3e4f5"

    # Pre-apply evasion: each shape in derived copy must NOT read complete.
    for sample in (jwt_sample, b64_canary, b64_url_canary, hex64_sample):
        b_pre = _complete_bundle()
        b_pre["derived_copies"][1] = rdc.build_copy_record(
            copy_id="cp-cite", page_id="page-1", copy_kind="citation", content=f"note {sample}"
        )
        rep_pre = rdc.evaluate_retraction(**b_pre)
        assert rep_pre["verdict"] != "retraction_complete_verified", sample
        assert rep_pre["promotion_eligible"] is False, sample
        assert CANARY_KEY.lower() not in rdc.canonical_json(rep_pre).lower()

    # Pre-apply even when ANOTHER match already fired on the same copy.
    for sample in (jwt_sample, hex64_sample):
        m_hit, u_hit = rdc.scan_text_for_matches(f"api_key={CANARY_KEY} {sample}", "cp-mix", canary_values=(CANARY_KEY,))
        assert m_hit and u_hit, sample

    # Post-apply evasion: each shape in post_copy_texts must NOT read complete/redacted.
    for sample in (jwt_sample, b64_canary, b64_url_canary, hex64_sample):
        b_post = _complete_bundle()
        b_post["post_scan"]["post_copy_texts"]["cp-snap"] = f"[REDACTED] {sample}"
        b_post["post_scan"]["post_copy_digests"]["cp-snap"] = rdc.compute_content_digest(f"[REDACTED] {sample}")
        b_post["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_post["post_scan"])
        rep_post = rdc.evaluate_retraction(**b_post)
        assert rep_post["verdict"] != "retraction_complete_verified", sample
        assert rep_post["promotion_eligible"] is False, sample
        assert CANARY_KEY.lower() not in rdc.canonical_json(rep_post).lower()

    # Benign controls: ordinary prose, short hex colour codes, sha256 digest refs, and redaction markers pass clean.
    for benign in (
        "Ordinary prose notes for Subject-1 covering palette updates.",
        "Theme colours are #ff00aa, #1a2b3c, and #fff with border 0xdeadbeef.",
        "Reference digest sha256:a3f190c8e74b2d56019f8c7b6a5d4e3f20192837465564738291a0b1c2d3e4f5 verified.",
        "[REDACTED] <REDACTED:token> REDACTED_BY_POLICY",
    ):
        m_b, u_b = rdc.scan_text_for_matches(benign, "cp-benign", canary_values=(CANARY_KEY,))
        assert m_b == [] and u_b == [], benign


def test_item0_zero_declared_pages_and_narrow_confirmation_scope_minors() -> None:
    # 1. declared_total_pages: 0 beside a present page -> blocked, never complete.
    b_zero = _complete_bundle()
    b_zero["inventory"]["declared_total_pages"] = 0
    b_zero["inventory"]["inventory_seal"] = rdc.compute_inventory_seal(b_zero["inventory"])
    rep_zero = rdc.evaluate_retraction(**b_zero)
    assert rep_zero["verdict"] == "blocked_retraction_violation"
    assert "denominator_mismatch_refused" in rep_zero["refusals"]
    assert rep_zero["promotion_eligible"] is False

    # Benign control: declared_total_pages matches present pages (1 == 1) -> complete.
    assert rdc.evaluate_retraction(**_complete_bundle())["verdict"] == "retraction_complete_verified"

    # 2. Confirmation scoped "Apply only to cp-snap." with all copies applied -> blocked, never complete.
    b_narrow = _complete_bundle()
    b_narrow["confirmation"]["scope_text"] = "Apply only to cp-snap."
    b_narrow["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_narrow["confirmation"])
    rep_narrow = rdc.evaluate_retraction(**b_narrow)
    assert rep_narrow["verdict"] == "blocked_retraction_violation"
    assert "confirmation_scope_mismatch_refused" in rep_narrow["refusals"]
    assert rep_narrow["promotion_eligible"] is False

    # Benign control: confirmation scope matching the exact applied copy set completes!
    b_match = _complete_bundle()
    b_match["confirmation"]["scope_text"] = "Apply only to cp-snap, cp-cite, cp-side, cp-exp, cp-cache."
    b_match["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_match["confirmation"])
    assert rdc.evaluate_retraction(**b_match)["verdict"] == "retraction_complete_verified"

    # Benign control: single-copy confirmation & single-copy apply with "Apply only to cp-snap." completes.
    b_one = _complete_bundle()
    only_snap = [c for c in b_one["derived_copies"] if c["copy_id"] == "cp-snap"]
    b_one["derived_copies"] = only_snap
    b_one["inventory"]["expected_copy_ids"] = ["cp-snap"]
    b_one["inventory"]["inventory_seal"] = rdc.compute_inventory_seal(b_one["inventory"])
    b_one["scan"]["matches"] = [m for m in b_one["scan"]["matches"] if m["copy_id"] == "cp-snap"]
    b_one["scan"]["scan_digest"] = rdc.compute_scan_digest(b_one["scan"])
    b_one["scan"]["scan_seal"] = rdc.compute_scan_seal(b_one["scan"])
    b_one["confirmation"]["scan_digest"] = b_one["scan"]["scan_digest"]
    b_one["confirmation"]["confirmed_copy_ids"] = ["cp-snap"]
    b_one["confirmation"]["scope_text"] = "Apply only to cp-snap."
    b_one["confirmation"]["confirmation_seal"] = rdc.compute_confirmation_seal(b_one["confirmation"])
    b_one["apply"]["applied_copy_ids"] = ["cp-snap"]
    b_one["apply"]["redacted_copy_ids"] = ["cp-snap"]
    b_one["apply"]["apply_seal"] = rdc.compute_apply_seal(b_one["apply"])
    b_one["post_scan"]["rescanned_copy_ids"] = ["cp-snap"]
    b_one["post_scan"]["post_copy_texts"] = {"cp-snap": "[REDACTED]"}
    b_one["post_scan"]["post_copy_digests"] = {"cp-snap": rdc.compute_content_digest("[REDACTED]")}
    b_one["post_scan"]["post_scan_seal"] = rdc.compute_post_scan_seal(b_one["post_scan"])
    assert rdc.evaluate_retraction(**b_one)["verdict"] == "retraction_complete_verified"
