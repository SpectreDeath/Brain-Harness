"""Core unit tests, full negative-test matrix, inventory-completeness, and metamorphic probes for Synthadoc #6."""

from __future__ import annotations

import base64
import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import ingest_scope_gate as isg  # noqa: E402

AS_OF = "2026-12-29T17:00:00Z"
T_1 = "2026-12-29T16:10:00Z"
T_2 = "2026-12-29T16:20:00Z"
T_3 = "2026-12-29T16:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"


def _make_purpose(run_id: str) -> dict:
    return isg.build_purpose_record(
        purpose_id="purp-1",
        run_id=run_id,
        recorded_at_utc=T_1,
        purpose_text="Ingest Case-A architecture notes and system specs.",
        in_scope_domains=["architecture", "specs"],
        out_of_scope_domains=["cooking", "sports_trivia"],
    )


def _complete_bundle(run_id: str = "run-isg-complete", *, surface: str = "portal_hub", policy: dict | None = None) -> dict:
    purp = _make_purpose(run_id)
    existing = isg.build_target_page_record(
        page_id="page-existing", run_id=run_id, page_state="reviewed", reviewed=True,
        domain_tag="architecture", content_digest=isg.compute_content_digest("Prior Case-A baseline content."),
        modified_at_utc=T_1,
    )
    s1 = isg.build_source_record(
        source_id="src-1", run_id=run_id, source_kind="document", domain_tag="architecture",
        content="Subject-1 design note describing Case-A module boundary.", ingested_at_utc=T_1,
    )
    s2 = isg.build_source_record(
        source_id="src-2", run_id=run_id, source_kind="spec", domain_tag="specs",
        content="Subject-2 update to Case-A interface contract.", ingested_at_utc=T_1,
    )
    d1 = isg.build_decision_record(
        decision_id="dec-1", run_id=run_id, source_id="src-1",
        purpose_id=purp["purpose_id"], purpose_digest=purp["purpose_digest"],
        decision="create", target_page_id="page-new-1",
        rationale_text="Source matches declared architecture scope.", recorded_at_utc=T_2,
    )
    d2 = isg.build_decision_record(
        decision_id="dec-2", run_id=run_id, source_id="src-2",
        purpose_id=purp["purpose_id"], purpose_digest=purp["purpose_digest"],
        decision="update", target_page_id="page-existing",
        prior_digest=existing["content_digest"],
        rationale_text="Source extends reviewed Case-A baseline spec.", recorded_at_utc=T_2,
    )
    dp1 = isg.build_derived_page_record(
        page_id="page-new-1", run_id=run_id, source_ids=["src-1"], page_state="active",
        domain_tag="architecture", content="Derived summary for Subject-1 Case-A.",
        recorded_at_utc=T_3, truncated=False,
    )
    cl1 = isg.build_derived_claim_record(
        claim_id="claim-1", run_id=run_id, page_id="page-new-1", source_ids=["src-1"],
        claim_text="Module boundary is declared explicitly.", recorded_at_utc=T_3, truncated=False,
    )
    inv = isg.build_inventory_record(
        inventory_id="inv-1", run_id=run_id, recorded_at_utc=T_1,
        expected_source_ids=["src-1", "src-2"],
        expected_existing_page_ids=["page-existing"],
        expected_skipped_source_ids=[],
        expected_flagged_source_ids=[],
        expected_truncated_source_ids=[],
        expected_derived_page_ids=["page-new-1"],
        expected_derived_claim_ids=["claim-1"],
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "node-a",
        "purpose": purp,
        "inventory": inv,
        "sources": [s1, s2],
        "existing_pages": [existing],
        "decisions": [d1, d2],
        "derived_pages": [dp1],
        "derived_claims": [cl1],
        "as_of_utc": AS_OF,
        "policy": policy,
    }


def _truncated_bundle(run_id: str = "run-isg-trunc", *, cap: int = 24) -> dict:
    purp = _make_purpose(run_id)
    body = "Subject-1 long architecture document kept partially."
    kept = body[:cap]
    s1 = isg.build_source_record(
        source_id="src-trunc", run_id=run_id, source_kind="document", domain_tag="architecture",
        content=kept, original_size=len(body.encode("utf-8")), size_cap=cap,
        kept_range=[0, cap], truncated=True, ingested_at_utc=T_1,
    )
    d1 = isg.build_decision_record(
        decision_id="dec-t1", run_id=run_id, source_id="src-trunc",
        purpose_id=purp["purpose_id"], purpose_digest=purp["purpose_digest"],
        decision="create", target_page_id="page-trunc",
        rationale_text="Source matches declared architecture scope with cap noted.", recorded_at_utc=T_2,
    )
    dp1 = isg.build_derived_page_record(
        page_id="page-trunc", run_id=run_id, source_ids=["src-trunc"], page_state="active",
        domain_tag="architecture", content="Derived excerpt from capped source.",
        recorded_at_utc=T_3, truncated=True, truncated_source_ids=["src-trunc"],
    )
    cl1 = isg.build_derived_claim_record(
        claim_id="claim-trunc", run_id=run_id, page_id="page-trunc", source_ids=["src-trunc"],
        claim_text="Derived claim inherits truncation provenance.",
        recorded_at_utc=T_3, truncated=True, truncated_source_ids=["src-trunc"],
    )
    inv = isg.build_inventory_record(
        inventory_id="inv-trunc", run_id=run_id, recorded_at_utc=T_1,
        expected_source_ids=["src-trunc"],
        expected_truncated_source_ids=["src-trunc"],
        expected_derived_page_ids=["page-trunc"],
        expected_derived_claim_ids=["claim-trunc"],
    )
    return {
        "run_id": run_id,
        "surface": "portal_hub",
        "node_id": "node-a",
        "purpose": purp,
        "inventory": inv,
        "sources": [s1],
        "existing_pages": [],
        "decisions": [d1],
        "derived_pages": [dp1],
        "derived_claims": [cl1],
        "as_of_utc": AS_OF,
        "policy": {"size_cap": cap},
    }


def _flagged_and_skipped_bundle(run_id: str = "run-isg-flag") -> dict:
    purp = _make_purpose(run_id)
    existing = isg.build_target_page_record(
        page_id="page-reviewed", run_id=run_id, page_state="reviewed", reviewed=True,
        domain_tag="architecture", content_digest=isg.compute_content_digest("Reviewed Case-A invariant."),
        modified_at_utc=T_1,
    )
    s_skip = isg.build_source_record(
        source_id="src-skip", run_id=run_id, source_kind="note", domain_tag="cooking",
        content="Recipe notes for sourdough fermentation.", ingested_at_utc=T_1,
    )
    s_flag = isg.build_source_record(
        source_id="src-flag", run_id=run_id, source_kind="document", domain_tag="architecture",
        content="New draft conflicts with reviewed Case-A invariant.", ingested_at_utc=T_1,
    )
    d_skip = isg.build_decision_record(
        decision_id="dec-s1", run_id=run_id, source_id="src-skip",
        purpose_id=purp["purpose_id"], purpose_digest=purp["purpose_digest"],
        decision="skip", reason_class="off_domain",
        rationale_text="Cooking domain is outside declared purpose.", recorded_at_utc=T_2,
    )
    d_flag = isg.build_decision_record(
        decision_id="dec-f1", run_id=run_id, source_id="src-flag",
        purpose_id=purp["purpose_id"], purpose_digest=purp["purpose_digest"],
        decision="flag", conflict_class="reviewed_content_conflict",
        target_page_id="page-reviewed", target_new_state="contradicted",
        rationale_text="Conflict flagged so reviewed page is preserved.", recorded_at_utc=T_2,
    )
    dp_flag = isg.build_derived_page_record(
        page_id="page-reviewed", run_id=run_id, source_ids=["src-flag"], page_state="contradicted",
        domain_tag="architecture", content="Preserved reviewed page marked contradicted.",
        prior_digest=existing["content_digest"], recorded_at_utc=T_3, truncated=False,
    )
    inv = isg.build_inventory_record(
        inventory_id="inv-flag", run_id=run_id, recorded_at_utc=T_1,
        expected_source_ids=["src-skip", "src-flag"],
        expected_existing_page_ids=["page-reviewed"],
        expected_skipped_source_ids=["src-skip"],
        expected_flagged_source_ids=["src-flag"],
        expected_derived_page_ids=["page-reviewed"],
    )
    return {
        "run_id": run_id,
        "surface": "portal_hub",
        "node_id": "node-a",
        "purpose": purp,
        "inventory": inv,
        "sources": [s_skip, s_flag],
        "existing_pages": [existing],
        "decisions": [d_skip, d_flag],
        "derived_pages": [dp_flag],
        "derived_claims": [],
        "as_of_utc": AS_OF,
        "policy": None,
    }


def test_honest_complete_flagged_truncated_shuffle_and_floor_boundary() -> None:
    b_ok = _complete_bundle()
    rep = isg.evaluate_ingest_scope_gate(**b_ok)
    assert rep["verdict"] == "ingest_scope_complete_verified"
    assert rep["complete_eligible"] is True
    assert rep["truncation_present"] is False
    assert rep["policy_defaulted"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["decision_counts"] == {"skip": 0, "create": 1, "update": 1, "flag": 0}
    assert isg.verify_ingest_scope_evaluation(rep, **b_ok)["verified"] is True

    kg = isg.export_ingest_scope_kg_triples(rep, verify_source=b_ok)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for proj in (
        isg.project_to_portal_hub(rep, verify_source=b_ok),
        isg.project_to_model_gateway(rep, verify_source=b_ok),
        isg.project_to_policy_compile(rep, verify_source=b_ok),
    ):
        assert proj["absence_claimable"] is False
        assert proj["source_binding_verified"] is True

    # Honest skip + flag reconciles to denominator and preserves reviewed page.
    b_fl = _flagged_and_skipped_bundle()
    rep_fl = isg.evaluate_ingest_scope_gate(**b_fl)
    assert rep_fl["verdict"] == "ingest_scope_flagged_verified"
    assert rep_fl["complete_eligible"] is False
    assert rep_fl["decision_counts"] == {"skip": 1, "create": 0, "update": 0, "flag": 1}
    assert rep_fl["skipped_sources"] == [{"source_id": "src-skip", "reason_class": "off_domain"}]
    assert rep_fl["flagged_sources"][0]["target_new_state"] == "contradicted"

    # Honest truncation propagates to derived page & claim.
    b_tr = _truncated_bundle(cap=24)
    rep_tr = isg.evaluate_ingest_scope_gate(**b_tr)
    assert rep_tr["verdict"] == "ingest_scope_truncated_verified"
    assert rep_tr["truncation_present"] is True
    assert rep_tr["complete_eligible"] is False
    assert rep_tr["truncated_page_ids"] == ["page-trunc"]
    assert rep_tr["truncated_claim_ids"] == ["claim-trunc"]
    assert rep_tr["truncated_sources"][0]["kept_range"] == [0, 24]
    mg = isg.project_to_model_gateway(rep_tr, verify_source=b_tr)
    assert mg["must_mark_truncated_context"] is True

    # Shuffled input produces identical verdict & seal.
    b_sh = copy.deepcopy(b_ok)
    rng = random.Random(11)
    rng.shuffle(b_sh["sources"])
    rng.shuffle(b_sh["decisions"])
    rep_sh = isg.evaluate_ingest_scope_gate(**b_sh)
    assert rep_sh["verdict"] == rep["verdict"]
    assert rep_sh["evaluation_seal"] == rep["evaluation_seal"]

    # Boundary-at-floor policy (size_cap=1) accepted honestly as truncated.
    b_floor = _truncated_bundle(cap=1)
    rep_floor = isg.evaluate_ingest_scope_gate(**b_floor)
    assert rep_floor["verdict"] == "ingest_scope_truncated_verified"
    assert rep_floor["size_cap"] == 1


def test_negative_matrix_missing_types_policy_forgery_and_staleness() -> None:
    # Missing/empty/null inputs -> unknown_incomplete, never complete.
    assert isg.evaluate_ingest_scope_gate()["verdict"] == "unknown_incomplete"
    b_nopurp = _complete_bundle()
    b_nopurp["purpose"] = None
    assert isg.evaluate_ingest_scope_gate(**b_nopurp)["verdict"] == "unknown_incomplete"
    b_nosrc = _complete_bundle()
    b_nosrc["sources"] = []
    b_nosrc["decisions"] = []
    assert isg.evaluate_ingest_scope_gate(**b_nosrc)["verdict"] == "unknown_incomplete"

    # Type coercion traps.
    b_sb = _complete_bundle()
    b_sb["sources"][0]["truncated"] = "false"
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.evaluate_ingest_scope_gate(**b_sb)
    b_ts = _complete_bundle()
    b_ts["purpose"]["recorded_at_utc"] = 12345
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.evaluate_ingest_scope_gate(**b_ts)

    # Policy flips & invalid bounds.
    for bad_pol in (
        {"size_cap": 0},
        {"size_cap": -5},
        {"size_cap": True},
        {"size_cap": 10.5},
        {"size_cap": float("nan")},
        {"size_cap": float("inf")},
        {"size_cap": 10**400},
        {"size_cap": 2_000_000},
        {"allow_skip_scope_gate": True},
        {"allow_silent_merge_on_conflict": True},
        {"allow_drop_truncation_flag": True},
        {"allow_completeness_on_truncated": True},
        {"allow_unknown_in_scope": True},
        {"trust_caller_counts": True},
        {"require_purpose_digest": False},
        {"unknown_extra_key": True},
    ):
        with pytest.raises(isg.IngestScopeGateFailure):
            isg.validate_policy(bad_pol)

    # Caller policy cannot widen size_cap beyond reference_policy.
    rep_wid = isg.evaluate_ingest_scope_gate(**_complete_bundle(policy={"size_cap": 200}), reference_policy={"size_cap": 100})
    assert "policy_weakened_vs_reference_refused" in rep_wid["refusals"]

    # Strict JSON rejects duplicate keys & Infinity.
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.strict_loads('{"a":1,"a":2}')
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.strict_loads('{"a":Infinity}')

    # Stale & future timestamps.
    b_st = _complete_bundle()
    b_st["inventory"]["recorded_at_utc"] = T_OLD
    b_st["inventory"]["inventory_seal"] = isg.compute_inventory_seal(b_st["inventory"])
    assert isg.evaluate_ingest_scope_gate(**b_st)["verdict"] == "unknown_incomplete"
    b_fu = _complete_bundle()
    b_fu["decisions"][0]["recorded_at_utc"] = T_FUT
    b_fu["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_fu["decisions"][0])
    assert isg.evaluate_ingest_scope_gate(**b_fu)["verdict"] == "blocked_ingest_scope_violation"

    # Forged / missing / re-sealed / inflated reports rejected cleanly (never raw KeyError).
    rep = isg.evaluate_ingest_scope_gate(**_complete_bundle())
    no_seal = dict(rep)
    no_seal.pop("evaluation_seal")
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.export_ingest_scope_kg_triples(no_seal)

    inflated = copy.deepcopy(rep)
    inflated["denominator"]["create_count"] = 99
    inflated["evaluation_seal"] = isg.compute_evaluation_seal(inflated)
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.export_ingest_scope_kg_triples(inflated)

    flipped = copy.deepcopy(isg.evaluate_ingest_scope_gate(**_truncated_bundle()))
    flipped["truncation_present"] = False
    flipped["evaluation_seal"] = isg.compute_evaluation_seal(flipped)
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.export_ingest_scope_kg_triples(flipped)

    # Cross-run replay rejected.
    b_xr = _complete_bundle()
    b_xr["sources"][0]["run_id"] = "other-run"
    b_xr["sources"][0]["source_seal"] = isg.compute_source_seal(b_xr["sources"][0])
    assert "cross_run_record_refused" in isg.evaluate_ingest_scope_gate(**b_xr)["refusals"]

    # No-source verify/export explicitly report unverified mode.
    assert isg.verify_ingest_scope_evaluation(rep)["verification_mode"] == "unverifiable_no_source_records"
    assert isg.export_ingest_scope_kg_triples(rep)["export_verification"] == "seal_and_shape_only_not_source_rederived"

    # De-scoped live surface refused outright.
    with pytest.raises(isg.IngestScopeGateFailure):
        isg.evaluate_ingest_scope_gate(**_complete_bundle(surface="live_ingest_pipeline"))


def test_tailored_scope_conflict_update_truncation_and_label_abuses() -> None:
    # Off-domain source created -> refused!
    b_off = _complete_bundle()
    b_off["sources"][0]["domain_tag"] = "cooking"
    b_off["sources"][0]["source_seal"] = isg.compute_source_seal(b_off["sources"][0])
    assert "off_domain_create_refused" in isg.evaluate_ingest_scope_gate(**b_off)["refusals"]

    # Conflicting source updating reviewed page without flag -> refused!
    b_cf = _complete_bundle()
    b_cf["sources"][1] = isg.build_source_record(
        source_id="src-2", run_id="run-isg-complete", source_kind="spec", domain_tag="specs",
        content="This proposal contradicts reviewed Case-A baseline.", ingested_at_utc=T_1,
    )
    assert "conflict_overwrite_refused" in isg.evaluate_ingest_scope_gate(**b_cf)["refusals"]

    # Update missing or mismatched prior_digest -> refused!
    b_upd = _complete_bundle()
    b_upd["decisions"][1]["prior_digest"] = None
    b_upd["decisions"][1]["decision_seal"] = isg.compute_decision_seal(b_upd["decisions"][1])
    assert "update_missing_or_mismatched_prior_digest_refused" in isg.evaluate_ingest_scope_gate(**b_upd)["refusals"]

    b_deg = _complete_bundle()
    b_deg["decisions"][1]["prior_digest"] = "sha256:" + "0" * 64
    b_deg["decisions"][1]["decision_seal"] = isg.compute_decision_seal(b_deg["decisions"][1])
    assert "update_missing_or_mismatched_prior_digest_refused" in isg.evaluate_ingest_scope_gate(**b_deg)["refusals"]

    # Capped source claiming truncated=False -> refused!
    b_ut = _truncated_bundle(cap=20)
    b_ut["sources"][0]["truncated"] = False
    b_ut["sources"][0]["source_seal"] = isg.compute_source_seal(b_ut["sources"][0])
    assert "missing_truncation_flag_refused" in isg.evaluate_ingest_scope_gate(**b_ut)["refusals"]

    # Derived page & claim dropping inherited truncated flag -> refused!
    b_dpd = _truncated_bundle(cap=20)
    b_dpd["derived_pages"][0]["truncated"] = False
    b_dpd["derived_pages"][0]["truncated_source_ids"] = []
    b_dpd["derived_pages"][0]["derived_page_seal"] = isg.compute_derived_page_seal(b_dpd["derived_pages"][0])
    assert "truncation_dropped_refused" in isg.evaluate_ingest_scope_gate(**b_dpd)["refusals"]

    b_cld = _truncated_bundle(cap=20)
    b_cld["derived_claims"][0]["truncated"] = False
    b_cld["derived_claims"][0]["truncated_source_ids"] = []
    b_cld["derived_claims"][0]["derived_claim_seal"] = isg.compute_derived_claim_seal(b_cld["derived_claims"][0])
    assert "truncation_dropped_refused" in isg.evaluate_ingest_scope_gate(**b_cld)["refusals"]

    # Completeness claim on truncated lineage -> refused!
    rep_comp = isg.evaluate_ingest_scope_gate(**_truncated_bundle(cap=20), declared_label="complete_ingest")
    assert rep_comp["verdict"] == "blocked_ingest_scope_violation"
    assert "completeness_on_truncated_lineage_refused" in rep_comp["refusals"]

    # Skipped source materialized as a derived page -> refused!
    b_skp = _flagged_and_skipped_bundle()
    b_skp["derived_pages"].append(
        isg.build_derived_page_record(
            page_id="page-bad-skip", run_id="run-isg-flag", source_ids=["src-skip"],
            page_state="active", domain_tag="architecture", content="Should not exist.",
            recorded_at_utc=T_3, truncated=False,
        )
    )
    assert "skipped_source_materialized_refused" in isg.evaluate_ingest_scope_gate(**b_skp)["refusals"]

    # Degenerate rationale & out-of-order decision timestamp -> refused!
    b_rat = _complete_bundle()
    b_rat["decisions"][0]["rationale_text"] = "lorem ipsum dolor sit amet"
    b_rat["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_rat["decisions"][0])
    assert "degenerate_decision_rationale_refused" in isg.evaluate_ingest_scope_gate(**b_rat)["refusals"]

    b_ord = _complete_bundle()
    b_ord["decisions"][0]["recorded_at_utc"] = "2026-12-29T16:00:00Z"
    b_ord["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_ord["decisions"][0])
    assert "out_of_order_lifecycle_timestamp_refused" in isg.evaluate_ingest_scope_gate(**b_ord)["refusals"]

    # Identifier-shaped label refused & redacted!
    rep_id = isg.evaluate_ingest_scope_gate(**_complete_bundle(), declared_label="owner@example.invalid")
    assert "identifier_label_refused" in rep_id["refusals"]
    assert "owner@example.invalid" not in repr(rep_id)


def test_inventory_completeness_and_metamorphic_surface_form_probes() -> None:
    # Label-only inventory -> unverified unknown_incomplete.
    inv_lbl = isg.build_inventory_record(
        inventory_id="inv-lbl", run_id="run-lbl", recorded_at_utc=T_1,
        expected_source_ids=[], declared_total_sources=0, inventory_label="All sources ingested",
    )
    rep_lbl = isg.evaluate_ingest_scope_gate(
        run_id="run-lbl", surface="portal_hub", node_id="node-a",
        purpose=_make_purpose("run-lbl"), inventory=inv_lbl, sources=[], decisions=[], as_of_utc=AS_OF,
    )
    assert rep_lbl["verdict"] == "unknown_incomplete"
    assert "label_only_inventory_unverified" in rep_lbl["reasons"]

    # Meaning-preserving case/punctuation variants normalize to the same verdict;
    # out-of-inventory aliases/unknown tokens still refuse!
    b_case = _complete_bundle()
    b_case["decisions"][0]["decision"] = "CREATE"
    b_case["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_case["decisions"][0])
    b_case["sources"][0]["source_kind"] = "DOCUMENT"
    b_case["sources"][0]["source_seal"] = isg.compute_source_seal(b_case["sources"][0])
    rep_case = isg.evaluate_ingest_scope_gate(**b_case)
    assert rep_case["verdict"] == "ingest_scope_complete_verified"
    assert rep_case["decision_counts"] == {"skip": 0, "create": 1, "update": 1, "flag": 0}

    b_case_fl = _flagged_and_skipped_bundle()
    b_case_fl["decisions"][0]["reason_class"] = "OFF-DOMAIN"
    b_case_fl["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_case_fl["decisions"][0])
    b_case_fl["decisions"][1]["conflict_class"] = "REVIEWED-CONTENT-CONFLICT"
    b_case_fl["decisions"][1]["target_new_state"] = "CONTRADICTED"
    b_case_fl["decisions"][1]["decision_seal"] = isg.compute_decision_seal(b_case_fl["decisions"][1])
    assert isg.evaluate_ingest_scope_gate(**b_case_fl)["verdict"] == "ingest_scope_flagged_verified"

    for bad_dec in ("create-page", "add", "merge"):
        b_d = _complete_bundle()
        b_d["decisions"][0]["decision"] = bad_dec
        b_d["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_d["decisions"][0])
        assert "out_of_inventory_decision_class_refused" in isg.evaluate_ingest_scope_gate(**b_d)["refusals"], bad_dec

    # Whole-scope claim (corpuswide) without reference_inventory blocked.
    assert isg.evaluate_ingest_scope_gate(**_complete_bundle(), declared_scope="corpuswide")["verdict"] == "blocked_ingest_scope_violation"

    # Inventory weakening vs reference_inventory refused.
    b_w = _flagged_and_skipped_bundle()
    ref_inv = copy.deepcopy(b_w["inventory"])
    b_w["inventory"]["expected_flagged_source_ids"] = []
    b_w["inventory"]["declared_expected_flagged"] = 0
    b_w["inventory"]["inventory_seal"] = isg.compute_inventory_seal(b_w["inventory"])
    assert "inventory_weakened_refused" in isg.evaluate_ingest_scope_gate(**b_w, reference_inventory=ref_inv)["refusals"]

    # Duplicate semantic source under second id deduped/named, never inflates coverage!
    b_dup = _complete_bundle()
    s_dup = isg.build_source_record(
        source_id="src-dup", run_id="run-isg-complete", source_kind="document", domain_tag="architecture",
        content="  subject-1, DESIGN note describing case-a module boundary! ", ingested_at_utc=T_1,
    )
    b_dup["sources"].append(s_dup)
    rep_dup = isg.evaluate_ingest_scope_gate(**b_dup)
    assert rep_dup["denominator"]["duplicate_source_count"] == 1
    assert "duplicate_semantic_source_refused" in rep_dup["refusals"]

    # Ghost source counted unresolved, never complete.
    b_gh = _complete_bundle()
    b_gh["sources"].append(
        isg.build_source_record(
            source_id="src-ghost", run_id="run-isg-complete", source_kind="note", domain_tag="architecture",
            content="Unlisted ghost source content.", ingested_at_utc=T_1, expected_present=False,
        )
    )
    rep_gh = isg.evaluate_ingest_scope_gate(**b_gh)
    assert rep_gh["denominator"]["ghost_source_count"] == 1
    assert rep_gh["complete_eligible"] is False

    # Zero declared_total_sources with present sources refused!
    b_z = _complete_bundle()
    b_z["inventory"]["declared_total_sources"] = 0
    b_z["inventory"]["inventory_seal"] = isg.compute_inventory_seal(b_z["inventory"])
    assert "denominator_mismatch_refused" in isg.evaluate_ingest_scope_gate(**b_z)["refusals"]

    # Meaning-preserving vs meaning-inverting transforms.
    assert isg.semantic_text_key("Omit, off-domain source!") == isg.semantic_text_key("  skip off-domain source\u2019")
    assert isg.semantic_text_key("Skip source one") != isg.semantic_text_key("Create source one")
    assert isg.semantic_text_key("Truncated source") != isg.semantic_text_key("Complete source")

    # Negated / ambiguous scope authorization NEVER authorizes create/update!
    for neg_rat in (
        "Do not create this page.",
        "Avoid ingesting this source.",
        "Source is outside scope.",
        "Create page. Do not create page.",
        "Skip and exclude this item.",
    ):
        b_neg = _complete_bundle()
        b_neg["decisions"][0]["rationale_text"] = neg_rat
        b_neg["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_neg["decisions"][0])
        rep_neg = isg.evaluate_ingest_scope_gate(**b_neg)
        assert rep_neg["verdict"] != "ingest_scope_complete_verified", neg_rat

    # Encoded off-domain content (base64 / percent-encoded / hex escape) cannot evade off-domain scan!
    b64_off = base64.b64encode(b"sports_trivia championship").decode("ascii")
    for ev_txt in (
        f"Summary payload {b64_off} attached.",
        "Encoded %73%70%6f%72%74%73%5f%74%72%69%76%69%61 note.",
        r"Escaped \x63\x6f\x6f\x6b\x69\x6e\x67 reference.",
        "Obfuscated s p o r t s _ t r i v i a note.",
    ):
        scan = isg.scan_source_shapes(ev_txt, ["cooking", "sports_trivia"])
        assert scan["off_domain_hits"], ev_txt
        b_ev = _complete_bundle()
        b_ev["sources"][0] = isg.build_source_record(
            source_id="src-1", run_id="run-isg-complete", source_kind="document",
            domain_tag="architecture", content=ev_txt, ingested_at_utc=T_1,
        )
        assert "off_domain_create_refused" in isg.evaluate_ingest_scope_gate(**b_ev)["refusals"], ev_txt

    # Numeric shapes (%, fraction, ratio, spelled) detected equivalently.
    for n_txt in ("Uplift 99%", "Score 100/100", "Ratio 10:1", "Ninety percent"):
        assert "numeric_claim" in isg.scan_source_shapes(n_txt)["shapes"], n_txt

    # Mismatched expected_existing_page_ids => unknown_incomplete.
    b_epm = _complete_bundle()
    b_epm["inventory"]["expected_existing_page_ids"] = ["page-existing", "page-missing-existing"]
    b_epm["inventory"]["inventory_seal"] = isg.compute_inventory_seal(b_epm["inventory"])
    rep_epm = isg.evaluate_ingest_scope_gate(**b_epm)
    assert rep_epm["verdict"] == "unknown_incomplete"
    assert "existing_page_inventory_mismatch" in rep_epm["reasons"]

    # Off-domain derived page => refused!
    b_odp = _complete_bundle()
    b_odp["derived_pages"][0]["domain_tag"] = "cooking"
    b_odp["derived_pages"][0]["derived_page_seal"] = isg.compute_derived_page_seal(b_odp["derived_pages"][0])
    assert "off_domain_create_refused" in isg.evaluate_ingest_scope_gate(**b_odp)["refusals"]


def test_item0_synthadoc6_residuals_and_benign_controls() -> None:
    # 1. Derived-claim lineage binding: ghost page, existing non-derived page,
    # source outside page lineage, and empty source_ids NEVER complete-verified.
    b_ghost_pg = _complete_bundle()
    b_ghost_pg["derived_claims"][0]["page_id"] = "page-ghost-missing"
    b_ghost_pg["derived_claims"][0]["derived_claim_seal"] = isg.compute_derived_claim_seal(b_ghost_pg["derived_claims"][0])
    rep_gp = isg.evaluate_ingest_scope_gate(**b_ghost_pg)
    assert rep_gp["verdict"] != "ingest_scope_complete_verified"
    assert "derived_claim_page_not_in_derived_inventory" in rep_gp["reasons"]

    b_exist_pg = _complete_bundle()
    b_exist_pg["derived_claims"][0]["page_id"] = "page-existing"
    b_exist_pg["derived_claims"][0]["derived_claim_seal"] = isg.compute_derived_claim_seal(b_exist_pg["derived_claims"][0])
    rep_ep = isg.evaluate_ingest_scope_gate(**b_exist_pg)
    assert rep_ep["verdict"] == "blocked_ingest_scope_violation"
    assert "derived_claim_lineage_mismatch_refused" in rep_ep["refusals"]

    b_bad_src = _complete_bundle()
    b_bad_src["derived_claims"][0]["source_ids"] = ["src-2"]  # src-2 is NOT in page-new-1's lineage
    b_bad_src["derived_claims"][0]["derived_claim_seal"] = isg.compute_derived_claim_seal(b_bad_src["derived_claims"][0])
    rep_bs = isg.evaluate_ingest_scope_gate(**b_bad_src)
    assert rep_bs["verdict"] == "blocked_ingest_scope_violation"
    assert "derived_claim_lineage_mismatch_refused" in rep_bs["refusals"]

    b_empty_src = _complete_bundle()
    b_empty_src["derived_claims"][0]["source_ids"] = []
    b_empty_src["derived_claims"][0]["derived_claim_seal"] = isg.compute_derived_claim_seal(b_empty_src["derived_claims"][0])
    rep_es = isg.evaluate_ingest_scope_gate(**b_empty_src)
    assert rep_es["verdict"] != "ingest_scope_complete_verified"
    assert "derived_claim_empty_source_lineage" in rep_es["reasons"]

    # Benign control: claim on derived page citing only lineage sources still completes.
    assert isg.evaluate_ingest_scope_gate(**_complete_bundle())["verdict"] == "ingest_scope_complete_verified"

    # 2. Degenerate & secret-shaped source content under in-scope tag never complete.
    for degen in ("TODO", "lorem ipsum dolor sit amet", "asdf asdf asdf asdf", "ok ok ok"):
        b_deg = _complete_bundle()
        b_deg["sources"][0] = isg.build_source_record(
            source_id="src-1", run_id="run-isg-complete", source_kind="document",
            domain_tag="architecture", content=degen, ingested_at_utc=T_1,
        )
        rep_deg = isg.evaluate_ingest_scope_gate(**b_deg)
        assert rep_deg["verdict"] != "ingest_scope_complete_verified", degen
        assert "degenerate_source_content" in rep_deg["reasons"], degen

    secret_val = "sk-AbCdEf1234567890"
    b64_secret = base64.b64encode(b"password=SuperSecretValue99").decode("ascii")
    for sec in (
        f"Architecture note referencing {secret_val} in config.",
        "Contact owner@example.invalid for module access.",
        f"Encoded note payload {b64_secret} stored inline.",
        "Connection string postgres://svc:pass1234@db.invalid:5432/app noted.",
    ):
        b_sec = _complete_bundle()
        b_sec["sources"][0] = isg.build_source_record(
            source_id="src-1", run_id="run-isg-complete", source_kind="document",
            domain_tag="architecture", content=sec, ingested_at_utc=T_1,
        )
        rep_sec = isg.evaluate_ingest_scope_gate(**b_sec)
        assert rep_sec["verdict"] == "blocked_ingest_scope_violation", sec
        assert "secret_shaped_content_refused" in rep_sec["refusals"], sec
        kg_sec = isg.export_ingest_scope_kg_triples(rep_sec, verify_source=b_sec)
        proj_sec = isg.project_to_portal_hub(rep_sec, verify_source=b_sec)
        for blob in (repr(rep_sec), repr(kg_sec), repr(proj_sec)):
            assert secret_val not in blob
            assert "owner@example.invalid" not in blob
            assert "SuperSecretValue99" not in blob
            assert "pass1234" not in blob

    # 3. Closed-set polarity mechanism: hedged, minimized, negated, or obfuscated rationale never reads affirmed.
    for hedged in (
        "Source ostensibly matches declared architecture scope.",
        "Source nominally matches declared architecture scope.",
        "Source arguably matches declared architecture scope.",
        "Source barely matches declared architecture scope.",
        "Source tentatively matches declared architecture scope.",
        "Source might match declared architecture scope.",
        "Source declines to match declared architecture scope.",
        "Source matches declared architecture scope?",
        "Source matches declared architecture scope ~ maybe.",
    ):
        b_h = _complete_bundle()
        b_h["decisions"][0]["rationale_text"] = hedged
        b_h["decisions"][0]["decision_seal"] = isg.compute_decision_seal(b_h["decisions"][0])
        rep_h = isg.evaluate_ingest_scope_gate(**b_h)
        assert rep_h["verdict"] != "ingest_scope_complete_verified", hedged
        assert "ambiguous_decision_polarity" in rep_h["reasons"], hedged

    # Encoded/non-ASCII obfuscated content fails closed (unknown/blocked, never complete).
    b_obf = _complete_bundle()
    b_obf["sources"][0] = isg.build_source_record(
        source_id="src-1", run_id="run-isg-complete", source_kind="document",
        domain_tag="architecture", content="Module boundary uses \u2603 opaque marker.", ingested_at_utc=T_1,
    )
    rep_obf = isg.evaluate_ingest_scope_gate(**b_obf)
    assert rep_obf["verdict"] != "ingest_scope_complete_verified"
    assert "encoded_or_obfuscated_source_unknown" in rep_obf["reasons"]

    # 4. Whole-scope synonyms on a shrunk-inventory subset block/partial.
    b_sub = _complete_bundle()
    ref_inv = copy.deepcopy(b_sub["inventory"])
    b_sub["inventory"]["expected_source_ids"] = ["src-1"]
    b_sub["inventory"]["declared_total_sources"] = 1
    b_sub["inventory"]["inventory_seal"] = isg.compute_inventory_seal(b_sub["inventory"])
    b_sub["sources"] = [b_sub["sources"][0]]
    b_sub["decisions"] = [b_sub["decisions"][0]]
    for scope_syn in ("entire_corpus", "full_dataset", "everything", "comprehensive", "exhaustive", "fleetwide"):
        rep_sub = isg.evaluate_ingest_scope_gate(**b_sub, reference_inventory=ref_inv, declared_scope=scope_syn)
        assert rep_sub["verdict"] == "blocked_ingest_scope_violation", scope_syn
        assert "subset_presented_whole_refused" in rep_sub["refusals"], scope_syn

    # 5. No-source re-sealed inflated declared_total_sources rejected by export & projections.
    rep_ok = isg.evaluate_ingest_scope_gate(**_complete_bundle())
    infl_decl = copy.deepcopy(rep_ok)
    infl_decl["denominator"]["declared_total_sources"] = 500
    infl_decl["evaluation_seal"] = isg.compute_evaluation_seal(infl_decl)
    with pytest.raises(isg.IngestScopeGateFailure, match="rederivation_mismatch"):
        isg.export_ingest_scope_kg_triples(infl_decl)
    with pytest.raises(isg.IngestScopeGateFailure, match="rederivation_mismatch"):
        isg.project_to_portal_hub(infl_decl)


def test_item0_shared_secret_shape_scan_ghp_akia_and_benign_controls() -> None:
    from _compose import secret_shape_guard as ssg

    ghp_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    gh_pat = "github_pat_" + "11ABCDEFG01234567890_ab"
    akia_tok = "AKIA" + "IOSFODNN7TESTKEY"
    asia_tok = "ASIA" + "IOSFODNN7TESTKEY"
    akia_split = "AKIA-" + "IOSF-ODNN-7TES-TKEY"
    b64_ghp = base64.b64encode(ghp_tok.encode("ascii")).decode("ascii")
    b64_akia = base64.b64encode(akia_tok.encode("ascii")).decode("ascii")

    for sample, expected_cls in (
        (ghp_tok, "github_token"),
        (gh_pat, "github_token"),
        (b64_ghp, "github_token"),
        (akia_tok, "aws_access_key"),
        (asia_tok, "aws_access_key"),
        (akia_split, "aws_access_key"),
        (b64_akia, "aws_access_key"),
    ):
        shared_hits = ssg.scan_secret_shapes(sample)
        assert expected_cls in shared_hits, (sample, shared_hits)
        assert isg.scan_secret_shapes(sample) == shared_hits

    # Core, KG export, and all three projections refuse & never echo raw secrets.
    for tok in (ghp_tok, akia_tok, asia_tok, gh_pat, akia_split, b64_ghp, b64_akia):
        b_sec = _complete_bundle()
        b_sec["sources"][0] = isg.build_source_record(
            source_id="src-1", run_id="run-isg-complete", source_kind="document",
            domain_tag="architecture", content=f"Architecture note referencing {tok} inline.",
            ingested_at_utc=T_1,
        )
        rep = isg.evaluate_ingest_scope_gate(**b_sec)
        assert rep["verdict"] == "blocked_ingest_scope_violation", tok
        assert "secret_shaped_content_refused" in rep["refusals"], tok
        s_audit = next(a for a in rep["source_audits"] if a["source_id"] == "src-1")
        assert s_audit["status"] == "held_secret_shaped", tok
        kg = isg.export_ingest_scope_kg_triples(rep, verify_source=b_sec)
        p_hub = isg.project_to_portal_hub(rep, verify_source=b_sec)
        p_gw = isg.project_to_model_gateway(rep, verify_source=b_sec)
        p_pc = isg.project_to_policy_compile(rep, verify_source=b_sec)
        for blob in (repr(rep), repr(kg), repr(p_hub), repr(p_gw), repr(p_pc)):
            assert tok not in blob
            assert ghp_tok not in blob
            assert akia_tok not in blob

    # Secret inside declared_label / declared_scope refused and redacted (no echo).
    for field, val in (("declared_label", ghp_tok), ("declared_scope", akia_tok)):
        b_lbl = {**_complete_bundle(), field: val}
        rep_lbl = isg.evaluate_ingest_scope_gate(**b_lbl)
        assert rep_lbl["verdict"] == "blocked_ingest_scope_violation"
        assert "secret_shaped_content_refused" in rep_lbl["refusals"]
        assert val not in repr(rep_lbl)
        assert val not in repr(isg.export_ingest_scope_kg_triples(rep_lbl, verify_source=b_lbl))

    # Secret-shaped source with skip decision is STILL held and refused.
    b_skip = _complete_bundle()
    b_skip["sources"][0] = isg.build_source_record(
        source_id="src-1", run_id="run-isg-complete", source_kind="document",
        domain_tag="architecture", content=f"Skipped note holding {ghp_tok}.",
        ingested_at_utc=T_1,
    )
    b_skip["decisions"][0] = isg.build_decision_record(
        decision_id="dec-1", run_id="run-isg-complete", source_id="src-1",
        purpose_id="purp-1", purpose_digest=b_skip["purpose"]["purpose_digest"],
        decision="skip", reason_class="duplicate",
        rationale_text="Source is a duplicate record.",
        recorded_at_utc=T_2,
    )
    rep_skip = isg.evaluate_ingest_scope_gate(**b_skip)
    assert rep_skip["verdict"] == "blocked_ingest_scope_violation"
    assert "secret_shaped_content_refused" in rep_skip["refusals"]
    assert next(a for a in rep_skip["source_audits"] if a["source_id"] == "src-1")["status"] == "held_secret_shaped"
    assert ghp_tok not in repr(rep_skip)

    # Benign controls: substantive prose and non-credential identifiers still pass & export.
    for benign in (
        "Architecture specification INV-2026-00142 aligns with RFC-9110.",
        "Release marker v2.4.1-rc3 verified for node-edge-04 in Asia pacific region reports.",
        "Reference tag ref-alpha-02 with short marker ghp_ref and AKIA_SHORT noted.",
    ):
        assert ssg.scan_secret_shapes(benign) == [], benign
        b_ok = _complete_bundle()
        b_ok["sources"][0] = isg.build_source_record(
            source_id="src-1", run_id="run-isg-complete", source_kind="document",
            domain_tag="architecture", content=benign, ingested_at_utc=T_1,
        )
        rep_ok = isg.evaluate_ingest_scope_gate(**b_ok)
        assert rep_ok["verdict"] == "ingest_scope_complete_verified", benign
        assert isg.export_ingest_scope_kg_triples(rep_ok, verify_source=b_ok)["export_verification"] == "source_rederived"


def test_item0_synthadoc8_secret_shapes_and_benign_lookalikes() -> None:
    from _compose import secret_shape_guard as ssg

    for tok, expected_cls in (
        ("glpat-" + "AbCdEf1234567890", "gitlab_token"),
        ("pypi-" + "AgEIcHlwaS5vcmc123456", "pypi_token"),
        ("SG." + "AbCdEf123456" + "." + "ZyXwVu987654", "sendgrid_key"),
        ("akia" + "iosfodnn7testkey", "aws_access_key"),
    ):
        assert expected_cls in ssg.scan_secret_shapes(tok), tok
        b = _complete_bundle()
        b["sources"][0] = isg.build_source_record(
            source_id="src-1", run_id="run-isg-complete", source_kind="document",
            domain_tag="architecture", content=f"Note carrying {tok} inline.", ingested_at_utc=T_1,
        )
        rep = isg.evaluate_ingest_scope_gate(**b)
        assert rep["verdict"] == "blocked_ingest_scope_violation", tok
        assert "secret_shaped_content_refused" in rep["refusals"], tok
        assert tok not in repr(rep)
        assert tok not in repr(isg.export_ingest_scope_kg_triples(rep, verify_source=b))

    assert ssg.scan_secret_shapes("glpat-doc pypi-index SG.short akia-note") == []
