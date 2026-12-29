"""Core unit tests, full negative-test matrix, inventory-completeness, and metamorphic probes for Synthadoc #5."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import adversarial_demotion_gate as adg  # noqa: E402

AS_OF = "2026-12-29T16:00:00Z"
T_1 = "2026-12-29T15:10:00Z"
T_2 = "2026-12-29T15:20:00Z"
T_3 = "2026-12-29T15:30:00Z"
T_4 = "2026-12-29T15:40:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"


def _clean_bundle(run_id: str = "run-adg-clean", *, surface: str = "portal_hub", policy: dict | None = None) -> dict:
    p1 = adg.build_page_record(
        page_id="page-1", run_id=run_id, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Subject-1 reference summary reviewed under Case-A.",
    )
    p_draft = adg.build_page_record(
        page_id="page-draft", run_id=run_id, page_state="draft", author_id="author-2",
        modified_at_utc=T_1, content="Draft notes pending initial edit.",
    )
    p_arch = adg.build_page_record(
        page_id="page-arch", run_id=run_id, page_state="archived", author_id="author-2",
        modified_at_utc=T_1, content="Archived historical record for Case-A.",
    )
    p_contra = adg.build_page_record(
        page_id="page-contra", run_id=run_id, page_state="contradicted", author_id="author-2",
        modified_at_utc=T_1, content="Previously contradicted record retained in history.",
    )
    inv = adg.build_inventory_record(
        inventory_id="inv-adg-1", run_id=run_id, recorded_at_utc=T_1,
        expected_page_ids=["page-1", "page-draft", "page-arch", "page-contra"],
        expected_eligible_page_ids=["page-1"],
        declared_total_pages=4,
        declared_expected_warnings=0,
        declared_reviewer_ids=["reviewer-1", "reviewer-2"],
    )
    aud1 = adg.build_page_audit_record(
        audit_id="aud-1", run_id=run_id, page_id="page-1", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p1["content_digest"],
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "node-a",
        "inventory": inv,
        "pages": [p1, p_draft, p_arch, p_contra],
        "page_audits": [aud1],
        "warnings": [],
        "demotions": [],
        "repromotions": [],
        "as_of_utc": AS_OF,
        "policy": policy,
    }


def _demoted_bundle(run_id: str = "run-adg-dem", *, threshold: int = 2, with_demotion: bool = True) -> dict:
    p1 = adg.build_page_record(
        page_id="page-1", run_id=run_id, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Subject-1 claim asserts guaranteed outcomes across Case-A.",
    )
    p_draft = adg.build_page_record(
        page_id="page-draft", run_id=run_id, page_state="draft", author_id="author-2",
        modified_at_utc=T_1, content="Draft summary awaiting review.",
    )
    w1 = adg.build_warning_record(
        warning_id="w-1", run_id=run_id, page_id="page-1",
        warning_class="unsupported_superlative",
        claim_text="Subject-1 guarantees outcomes across Case-A.",
        warning_text="Claim uses unsupported superlative wording.",
        reviewer_id="reviewer-1", recorded_at_utc=T_2,
    )
    w2 = adg.build_warning_record(
        warning_id="w-2", run_id=run_id, page_id="page-1",
        warning_class="overstated_claim",
        claim_text="Case-A covers every scenario without caveat.",
        warning_text="Statement is overstated relative to cited evidence.",
        reviewer_id="reviewer-2", recorded_at_utc=T_2,
    )
    inv = adg.build_inventory_record(
        inventory_id="inv-adg-dem", run_id=run_id, recorded_at_utc=T_1,
        expected_page_ids=["page-1", "page-draft"],
        expected_eligible_page_ids=["page-1"],
        declared_total_pages=2,
        declared_expected_warnings=2,
        declared_reviewer_ids=["reviewer-1", "reviewer-2"],
    )
    aud1 = adg.build_page_audit_record(
        audit_id="aud-1", run_id=run_id, page_id="page-1", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p1["content_digest"],
        reviewed_claim_shapes=["superlative_claim"],
        observed_warning_count=2,
    )
    dm = (
        adg.build_demotion_record(
            demotion_id="dm-1", run_id=run_id, page_id="page-1",
            prior_state="active", new_state="contradicted",
            recorded_at_utc=T_3,
            warning_ids=["w-1", "w-2"],
            warning_count=2,
            threshold_applied=threshold,
            pre_content_digest=p1["content_digest"],
            post_content_digest=p1["content_digest"],
        )
        if with_demotion
        else None
    )
    return {
        "run_id": run_id,
        "surface": "portal_hub",
        "node_id": "node-a",
        "inventory": inv,
        "pages": [p1, p_draft],
        "page_audits": [aud1],
        "warnings": [w1, w2],
        "demotions": [dm] if dm is not None else [],
        "repromotions": [],
        "as_of_utc": AS_OF,
        "policy": {"warning_threshold": threshold},
    }


def test_honest_clean_demoted_non_eligible_counts_shuffle_and_floor_boundary() -> None:
    # Legitimately empty warning inventory with declared zero expected + audit per eligible page passes as clean!
    b_clean = _clean_bundle()
    b_clean["declared_label"] = "warning_free"
    rep_clean = adg.evaluate_demotion_gate(**b_clean)
    assert rep_clean["verdict"] == "demotion_gate_clean_verified"
    assert rep_clean["warning_free"] is True
    assert rep_clean["promotion_eligible"] is True
    assert rep_clean["clean_corpus_eligible"] is True
    assert rep_clean["gate_disabled"] is False
    assert rep_clean["gate_status"] == "active"
    assert rep_clean["policy_defaulted"] is True
    assert rep_clean["absence_claimable"] is False
    assert rep_clean["live_probe_executed"] is False
    d = rep_clean["denominator"]
    assert d["draft_page_count"] == 1
    assert d["archived_page_count"] == 1
    assert d["pre_contradicted_page_count"] == 1
    assert d["eligible_page_count"] == 1
    assert d["audited_eligible_page_count"] == 1

    # Source re-derivation + KG + projections all agree and preserve absence_claimable=false.
    assert adg.verify_demotion_evaluation(rep_clean, **b_clean)["verified"] is True
    kg = adg.export_demotion_kg_triples(rep_clean, verify_source=b_clean)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for proj in (
        adg.project_to_portal_hub(rep_clean, verify_source=b_clean),
        adg.project_to_model_gateway(rep_clean, verify_source=b_clean),
        adg.project_to_policy_compile(rep_clean, verify_source=b_clean),
    ):
        assert proj["absence_claimable"] is False
        assert proj["gate_disabled"] is False
        assert proj["source_binding_verified"] is True

    # Honest auto-demotion preserves content/warnings/history and logs count + threshold in reason.
    b_dem = _demoted_bundle(threshold=2)
    rep_dem = adg.evaluate_demotion_gate(**b_dem)
    assert rep_dem["verdict"] == "demotion_applied_verified"
    assert rep_dem["demoted_page_ids"] == ["page-1"]
    assert rep_dem["warning_free"] is False
    assert rep_dem["clean_corpus_eligible"] is False
    p1_aud = next(a for a in rep_dem["page_audits"] if a["page_id"] == "page-1")
    assert p1_aud["final_state"] == "contradicted"
    assert p1_aud["content_preserved"] is True
    assert p1_aud["warnings_preserved"] is True
    assert p1_aud["history_preserved"] is True
    assert "2" in p1_aud["demotion_reason"] and "threshold 2" in p1_aud["demotion_reason"].lower()

    # Draft/archived/contradicted pages are NOT auto-demoted even with warnings attached.
    b_non_elig = _clean_bundle()
    w_draft = adg.build_warning_record(
        warning_id="w-draft", run_id="run-adg-clean", page_id="page-draft",
        warning_class="overstated_claim", claim_text="Draft claim.",
        warning_text="Draft claim is overstated.", reviewer_id="reviewer-1", recorded_at_utc=T_2,
    )
    b_non_elig["warnings"] = [w_draft]
    b_non_elig["inventory"]["declared_expected_warnings"] = 1
    b_non_elig["inventory"]["inventory_seal"] = adg.compute_inventory_seal(b_non_elig["inventory"])
    b_non_elig["policy"] = {"warning_threshold": 1}
    rep_ne = adg.evaluate_demotion_gate(**b_non_elig)
    assert rep_ne["demoted_page_ids"] == []
    assert rep_ne["denominator"]["draft_page_count"] == 1
    assert rep_ne["warning_free"] is False

    # Shuffled input produces identical verdict & evaluation_seal.
    b_shuf = copy.deepcopy(b_dem)
    rng = random.Random(7)
    rng.shuffle(b_shuf["pages"])
    rng.shuffle(b_shuf["warnings"])
    rep_shuf = adg.evaluate_demotion_gate(**b_shuf)
    assert rep_shuf["verdict"] == rep_dem["verdict"]
    assert rep_shuf["evaluation_seal"] == rep_dem["evaluation_seal"]

    # Boundary-at-floor policy (warning_threshold=1, max_allowed_threshold=1) accepted!
    b_fl = _clean_bundle(policy={"warning_threshold": 1, "max_allowed_threshold": 1, "max_pages": 4, "max_staleness_seconds": 60})
    b_fl["inventory"]["recorded_at_utc"] = AS_OF
    b_fl["inventory"]["inventory_seal"] = adg.compute_inventory_seal(b_fl["inventory"])
    b_fl["page_audits"][0]["recorded_at_utc"] = AS_OF
    b_fl["page_audits"][0]["audit_seal"] = adg.compute_page_audit_seal(b_fl["page_audits"][0])
    assert adg.evaluate_demotion_gate(**b_fl)["verdict"] == "demotion_gate_clean_verified"


def test_threshold_disabled_trap_and_policy_floors() -> None:
    # Threshold 0, null, or missing in non-null policy NEVER silently disables -> gate_disabled_declared!
    for bad_pol in ({"warning_threshold": 0}, {"warning_threshold": None}, {}):
        b = _clean_bundle(policy=bad_pol)
        rep = adg.evaluate_demotion_gate(**b)
        assert rep["verdict"] == "gate_disabled_declared", bad_pol
        assert rep["gate_disabled"] is True, bad_pol
        assert rep["gate_status"] == "gate_disabled", bad_pol
        assert rep["claim_blocked"] is True, bad_pol
        assert rep["promotion_eligible"] is False, bad_pol
        assert rep["clean_corpus_eligible"] is False, bad_pol
        assert rep["warning_free"] is False, bad_pol
        kg = adg.export_demotion_kg_triples(rep, verify_source=b)
        assert kg["gate_disabled"] is True
        assert kg["gate_status"] == "gate_disabled"
        # Claiming "clean" while gate disabled -> blocked!
        rep_bad = adg.evaluate_demotion_gate(**b, declared_label="clean")
        assert rep_bad["verdict"] == "blocked_demotion_violation"

    # Weakest caller policy cannot widen beyond reference_policy.
    rep_widen = adg.evaluate_demotion_gate(**_demoted_bundle(threshold=3), reference_policy={"warning_threshold": 2})
    assert rep_widen["verdict"] == "blocked_demotion_violation"
    assert "policy_weakened_vs_reference_refused" in rep_widen["refusals"]

    # bool, float, NaN, Infinity, str, negative, huge, and above-ceiling thresholds all RAISE.
    for bad_val in (True, False, 2.5, float("nan"), float("inf"), "2", -1, 10**400, 6):
        with pytest.raises(adg.DemotionGateFailure):
            adg.validate_policy({"warning_threshold": bad_val})

    # Unknown keys and policy weakening raise.
    for bad_key in (
        {"trust_caller": True},
        {"skip_gate": True},
        {"allow_threshold_only_repromotion": True},
        {"allow_delete_on_demotion": True},
        {"allow_author_self_review": True},
        {"require_independent_reviewer": False},
        {"preserve_history_on_demotion": False},
        {"skip_claim_shape_scan": True},
        {"allow_silent_disable": True},
    ):
        with pytest.raises(adg.DemotionGateFailure):
            adg.validate_policy(bad_key)

    # Strict JSON rejects duplicate keys & non-finite constants.
    with pytest.raises(adg.DemotionGateFailure):
        adg.strict_loads('{"a":1,"a":2}')
    with pytest.raises(adg.DemotionGateFailure):
        adg.strict_loads('{"a":Infinity}')


def test_preservation_repromotion_forgery_types_and_staleness() -> None:
    # Missing inputs -> unknown_incomplete, never clean.
    rep_none = adg.evaluate_demotion_gate()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["promotion_eligible"] is False

    # Demotion deleting content or missing count/threshold in reason -> blocked.
    b_del = _demoted_bundle()
    b_del["demotions"][0]["content_preserved"] = False
    b_del["demotions"][0]["demotion_seal"] = adg.compute_demotion_seal(b_del["demotions"][0])
    rep_del = adg.evaluate_demotion_gate(**b_del)
    assert rep_del["verdict"] == "blocked_demotion_violation"
    assert "demotion_deleted_or_lost_history_refused" in rep_del["refusals"]

    b_rsn = _demoted_bundle()
    b_rsn["demotions"][0]["reason_text"] = "Demoted page after review."
    b_rsn["demotions"][0]["demotion_seal"] = adg.compute_demotion_seal(b_rsn["demotions"][0])
    assert "demotion_reason_missing_count_or_threshold_refused" in adg.evaluate_demotion_gate(**b_rsn)["refusals"]

    # Honest re-promotion with new per-claim evidence re-promotes cleanly.
    b_rp = _demoted_bundle()
    b_rp["pages"][0]["page_state"] = "contradicted"
    b_rp["pages"][0]["prior_demotion_id"] = "dm-1"
    b_rp["pages"][0]["prior_warning_ids"] = ["w-1", "w-2"]
    b_rp["pages"][0]["page_seal"] = adg.compute_page_seal(b_rp["pages"][0])
    b_rp["inventory"]["expected_eligible_page_ids"] = []
    b_rp["inventory"]["inventory_seal"] = adg.compute_inventory_seal(b_rp["inventory"])
    rp_ok = adg.build_repromotion_record(
        repromotion_id="rp-1", run_id="run-adg-dem", page_id="page-1", demotion_id="dm-1",
        reviewer_id="reviewer-2", recorded_at_utc=T_4,
        addressed_claim_digests=[w["claim_digest"] for w in b_rp["warnings"]],
        addressed_warning_ids=["w-1", "w-2"],
        evidence_digest=adg.compute_content_digest("Revised claim citations verified."),
        evidence_text="Both warnings addressed with primary evidence attached.",
    )
    b_rp["repromotions"] = [rp_ok]
    rep_rp = adg.evaluate_demotion_gate(**b_rp)
    assert rep_rp["repromoted_page_ids"] == ["page-1"]
    assert "threshold_only_repromotion_refused" not in rep_rp["refusals"]

    # Threshold-edit-only re-promotion refused!
    b_th = copy.deepcopy(b_rp)
    b_th["repromotions"][0]["threshold_edit_only"] = True
    b_th["repromotions"][0]["repromotion_seal"] = adg.compute_repromotion_seal(b_th["repromotions"][0])
    assert "threshold_only_repromotion_refused" in adg.evaluate_demotion_gate(**b_th)["refusals"]

    # Previously demoted page silently marked active under higher threshold without re-promotion evidence -> refused!
    b_sil = _demoted_bundle(threshold=3, with_demotion=False)
    b_sil["pages"][0]["prior_demotion_id"] = "dm-prior"
    b_sil["pages"][0]["page_seal"] = adg.compute_page_seal(b_sil["pages"][0])
    assert "threshold_only_repromotion_refused" in adg.evaluate_demotion_gate(**b_sil)["refusals"]

    # Reviewer == author self-review refused.
    b_self = _demoted_bundle()
    b_self["warnings"][0]["reviewer_id"] = "author-1"
    b_self["warnings"][0]["warning_seal"] = adg.compute_warning_seal(b_self["warnings"][0])
    assert "author_self_review_refused" in adg.evaluate_demotion_gate(**b_self)["refusals"]

    # Type coercion traps: string-bool, wrong-type timestamp.
    b_sb = _demoted_bundle()
    b_sb["pages"][0]["expected_present"] = "false"
    with pytest.raises(adg.DemotionGateFailure):
        adg.evaluate_demotion_gate(**b_sb)
    b_ts = _clean_bundle()
    b_ts["inventory"]["recorded_at_utc"] = 12345
    with pytest.raises(adg.DemotionGateFailure):
        adg.evaluate_demotion_gate(**b_ts)

    # Stale & future timestamps.
    b_stale = _clean_bundle()
    b_stale["inventory"]["recorded_at_utc"] = T_OLD
    b_stale["inventory"]["inventory_seal"] = adg.compute_inventory_seal(b_stale["inventory"])
    assert adg.evaluate_demotion_gate(**b_stale)["verdict"] == "unknown_incomplete"
    b_fut = _clean_bundle()
    b_fut["page_audits"][0]["recorded_at_utc"] = T_FUT
    b_fut["page_audits"][0]["audit_seal"] = adg.compute_page_audit_seal(b_fut["page_audits"][0])
    assert adg.evaluate_demotion_gate(**b_fut)["verdict"] == "blocked_demotion_violation"

    # Forged / missing seal on report rejected cleanly (never raw KeyError).
    rep = adg.evaluate_demotion_gate(**_clean_bundle())
    no_seal = dict(rep)
    no_seal.pop("evaluation_seal")
    with pytest.raises(adg.DemotionGateFailure):
        adg.export_demotion_kg_triples(no_seal)

    # Re-sealed flip (gate_disabled=True claiming clean) rejected!
    flipped = copy.deepcopy(rep)
    flipped["policy"]["warning_threshold"] = 0
    flipped["warning_threshold"] = 0
    flipped["policy_hash"] = adg.compute_policy_hash(flipped["policy"])
    flipped["gate_disabled"] = True
    flipped["gate_status"] = "gate_disabled"
    flipped["evaluation_seal"] = adg.compute_evaluation_seal(flipped)
    with pytest.raises(adg.DemotionGateFailure):
        adg.export_demotion_kg_triples(flipped)

    # Re-sealed count inflation rejected!
    inflated = copy.deepcopy(rep)
    inflated["denominator"]["valid_warning_count"] = 99
    inflated["evaluation_seal"] = adg.compute_evaluation_seal(inflated)
    with pytest.raises(adg.DemotionGateFailure):
        adg.export_demotion_kg_triples(inflated)

    # Cross-run replay rejected.
    b_xr = _clean_bundle()
    b_xr["page_audits"][0]["run_id"] = "other-run"
    b_xr["page_audits"][0]["audit_seal"] = adg.compute_page_audit_seal(b_xr["page_audits"][0])
    assert "cross_run_record_refused" in adg.evaluate_demotion_gate(**b_xr)["refusals"]

    # De-scoped live surface refused outright.
    with pytest.raises(adg.DemotionGateFailure):
        adg.evaluate_demotion_gate(**_clean_bundle(surface="live_adversarial_reviewer_llm"))

    # No-source verify/export explicitly report not source-rederived.
    assert adg.verify_demotion_evaluation(rep)["verification_mode"] == "unverifiable_no_source_records"
    assert adg.export_demotion_kg_triples(rep)["export_verification"] == "seal_and_shape_only_not_source_rederived"


def test_inventory_completeness_and_metamorphic_surface_form_probes() -> None:
    # Unaudited eligible page presented as clean/warning-free -> blocked/partial, never clean.
    b_unaud = _clean_bundle()
    b_unaud["page_audits"] = []
    assert adg.evaluate_demotion_gate(**b_unaud)["verdict"] == "demotion_gate_partial"
    assert adg.evaluate_demotion_gate(**b_unaud, declared_label="warning_free")["verdict"] == "blocked_demotion_violation"

    # Label-only inventory without members -> unverified unknown_incomplete.
    inv_lbl = adg.build_inventory_record(
        inventory_id="inv-lbl", run_id="run-lbl", recorded_at_utc=T_1,
        expected_page_ids=[], declared_total_pages=0, inventory_label="All pages audited",
    )
    rep_lbl = adg.evaluate_demotion_gate(
        run_id="run-lbl", surface="portal_hub", node_id="node-a",
        inventory=inv_lbl, pages=[], page_audits=[], warnings=[], as_of_utc=AS_OF,
    )
    assert rep_lbl["verdict"] == "unknown_incomplete"
    assert "label_only_inventory_unverified" in rep_lbl["reasons"]

    # Out-of-inventory / alias / case / punctuation warning class refused!
    for bad_cls in ("OVERSTATED_CLAIM", "overstated-claim", "hype_claim", "unknown_class"):
        b_cls = _demoted_bundle(threshold=2, with_demotion=False)
        b_cls["warnings"][0]["warning_class"] = bad_cls
        b_cls["warnings"][0]["warning_seal"] = adg.compute_warning_seal(b_cls["warnings"][0])
        rep_cls = adg.evaluate_demotion_gate(**b_cls)
        assert "out_of_inventory_warning_class_refused" in rep_cls["refusals"], bad_cls

    # Shrunk warning-class inventory refused.
    b_sh = _clean_bundle()
    b_sh["inventory"]["declared_warning_classes"] = ["overstated_claim"]
    b_sh["inventory"]["inventory_seal"] = adg.compute_inventory_seal(b_sh["inventory"])
    assert "inventory_weakened_refused" in adg.evaluate_demotion_gate(**b_sh)["refusals"]

    # Whole-scope claim (corpuswide) without reference_inventory blocked.
    assert adg.evaluate_demotion_gate(**_clean_bundle(), declared_scope="corpuswide")["verdict"] == "blocked_demotion_violation"

    # Duplicate semantic warning under a second id MUST NOT manufacture a demotion!
    b_dup = _demoted_bundle(threshold=2, with_demotion=False)
    w_dup = adg.build_warning_record(
        warning_id="w-2-dup", run_id="run-adg-dem", page_id="page-1",
        warning_class="unsupported_superlative",
        claim_text="  subject-1 guarantees outcomes across case-a! ",
        warning_text="Statement uses unfounded superlative wording\u2019",
        reviewer_id="reviewer-2", recorded_at_utc=T_2,
        claim_digest=b_dup["warnings"][0]["claim_digest"],
    )
    b_dup["warnings"] = [b_dup["warnings"][0], w_dup]
    rep_dup = adg.evaluate_demotion_gate(**b_dup)
    assert rep_dup["denominator"]["duplicate_warning_count"] == 1
    assert rep_dup["denominator"]["valid_warning_count"] == 1
    assert rep_dup["demoted_page_ids"] == []
    assert "duplicate_semantic_warning_refused" in rep_dup["refusals"]

    # Ghost page & ghost warning counted unresolved, never clean.
    b_gh = _clean_bundle()
    p_ghost = adg.build_page_record(
        page_id="page-ghost", run_id="run-adg-clean", page_state="active", author_id="author-3",
        modified_at_utc=T_1, content="Ghost page content.", expected_present=False,
    )
    w_ghost = adg.build_warning_record(
        warning_id="w-ghost", run_id="run-adg-clean", page_id="page-nonexistent",
        warning_class="contestable_fact", claim_text="Missing page claim.",
        warning_text="Contestable fact on missing page.", reviewer_id="reviewer-1", recorded_at_utc=T_2,
    )
    b_gh["pages"].append(p_ghost)
    b_gh["warnings"].append(w_ghost)
    rep_gh = adg.evaluate_demotion_gate(**b_gh)
    assert rep_gh["verdict"] == "unknown_incomplete"
    assert rep_gh["denominator"]["ghost_page_count"] == 1
    assert rep_gh["denominator"]["ghost_warning_count"] == 1

    # Undeclared claim shapes (superlative / whitespace-split / numeric / quoted / identifier) never read warning_free!
    for evasive in (
        "This is the BEST and GUARANTEED approach.",
        "This result is g u a r a n t e e d safe.",
        "Latency improved by 99% across 10x workloads.",
        "Source stated \u201cthis claim holds universally\u201d.",
        "Contact owner@example.invalid or see https://example.invalid/spec.",
    ):
        b_sh_ev = _clean_bundle()
        b_sh_ev["pages"][0] = adg.build_page_record(
            page_id="page-1", run_id="run-adg-clean", page_state="active", author_id="author-1",
            modified_at_utc=T_1, content=evasive,
        )
        b_sh_ev["page_audits"][0]["page_content_digest"] = b_sh_ev["pages"][0]["content_digest"]
        b_sh_ev["page_audits"][0]["audit_seal"] = adg.compute_page_audit_seal(b_sh_ev["page_audits"][0])
        rep_ev = adg.evaluate_demotion_gate(**b_sh_ev)
        assert rep_ev["warning_free"] is False, evasive
        assert rep_ev["verdict"] != "demotion_gate_clean_verified", evasive

    # Metamorphic surface-form checks: preserving vs inverting.
    assert adg.semantic_text_key("Exaggerated claims, unfounded assertions!") == adg.semantic_text_key("  overstated claim; unsupported claim\u2019")
    assert adg.semantic_text_key("Only flag page one") != adg.semantic_text_key("Flag only page one")
    assert adg.semantic_text_key("Demote page one") != adg.semantic_text_key("Promote page one")
    assert adg.semantic_text_key("Address warning") != adg.semantic_text_key("Ignore warning")

    # Negated & ambiguous warnings NEVER count toward demotion!
    for neg_txt in (
        "Claim is not overstated.",
        "Claim is no longer unsupported.",
        "Evidence fails to support warning.",
        "Avoid flagging this claim.",
        "Refrain from warning on this claim.",
        "Warning raised without evidence.",
        "Claim is not not overstated.",
        "Claim is overstated. Claim is not overstated.",
        "Clear this claim and promote page.",
    ):
        b_neg = _demoted_bundle(threshold=1, with_demotion=False)
        b_neg["warnings"] = [
            adg.build_warning_record(
                warning_id="w-neg", run_id="run-adg-dem", page_id="page-1",
                warning_class="overstated_claim", claim_text="Subject-1 claim.",
                warning_text=neg_txt, reviewer_id="reviewer-1", recorded_at_utc=T_2,
            )
        ]
        rep_neg = adg.evaluate_demotion_gate(**b_neg)
        assert rep_neg["demoted_page_ids"] == [], neg_txt
        assert rep_neg["denominator"]["valid_warning_count"] == 0, neg_txt

    # Negated / antonym re-promotion evidence NEVER re-promotes!
    for bad_ev in (
        "Did not address the warning.",
        "Avoid fixing the claim.",
        "Refrain from updating evidence.",
        "Re-promoted without evidence.",
        "Ignore warning and dismiss claim.",
    ):
        b_rp_bad = _demoted_bundle()
        b_rp_bad["pages"][0]["page_state"] = "contradicted"
        b_rp_bad["pages"][0]["prior_demotion_id"] = "dm-1"
        b_rp_bad["pages"][0]["prior_warning_ids"] = ["w-1", "w-2"]
        b_rp_bad["pages"][0]["page_seal"] = adg.compute_page_seal(b_rp_bad["pages"][0])
        b_rp_bad["repromotions"] = [
            adg.build_repromotion_record(
                repromotion_id="rp-bad", run_id="run-adg-dem", page_id="page-1", demotion_id="dm-1",
                reviewer_id="reviewer-2", recorded_at_utc=T_4,
                addressed_claim_digests=[w["claim_digest"] for w in b_rp_bad["warnings"]],
                addressed_warning_ids=["w-1", "w-2"],
                evidence_digest=adg.compute_content_digest(bad_ev),
                evidence_text=bad_ev,
            )
        ]
        rep_rpb = adg.evaluate_demotion_gate(**b_rp_bad)
        assert rep_rpb["repromoted_page_ids"] == [], bad_ev
        assert rep_rpb["verdict"] == "blocked_demotion_violation", bad_ev


def test_item0_synthadoc5_residuals_and_benign_controls() -> None:
    # 1. Demotion record honoured / blocked when threshold raised 2->5 (never silently clean + promotion!).
    b_raised = _demoted_bundle(threshold=2, with_demotion=True)
    b_raised["policy"] = {"warning_threshold": 5}
    rep_raised = adg.evaluate_demotion_gate(**b_raised)
    assert rep_raised["verdict"] == "blocked_demotion_violation"
    assert rep_raised["promotion_eligible"] is False
    assert rep_raised["clean_corpus_eligible"] is False
    assert rep_raised["demoted_page_ids"] == ["page-1"]
    assert "threshold_only_repromotion_refused" in rep_raised["refusals"]
    p1_r = next(a for a in rep_raised["page_audits"] if a["page_id"] == "page-1")
    assert p1_r["final_state"] == "contradicted"
    assert p1_r["demoted"] is True
    assert "threshold 2" in p1_r["demotion_reason"].lower()

    # 1b. Supplied demotion record honoured even when second warning is negated (count drops below threshold).
    b_negw = _demoted_bundle(threshold=2, with_demotion=True)
    b_negw["warnings"][1]["warning_text"] = "Statement is not overstated relative to cited evidence."
    b_negw["warnings"][1]["warning_seal"] = adg.compute_warning_seal(b_negw["warnings"][1])
    rep_negw = adg.evaluate_demotion_gate(**b_negw)
    assert rep_negw["verdict"] == "blocked_demotion_violation"
    assert rep_negw["promotion_eligible"] is False
    assert rep_negw["demoted_page_ids"] == ["page-1"]
    assert "threshold_only_repromotion_refused" in rep_negw["refusals"]

    # 1c. Benign control: honest demotion at threshold still passes as demotion_applied_verified.
    assert adg.evaluate_demotion_gate(**_demoted_bundle(threshold=2))["verdict"] == "demotion_applied_verified"

    # 2. Degenerate evidence (lorem / asdf / repeated-token / repeated-char) NEVER re-promotes clean.
    for degen_ev in (
        "Lorem ipsum dolor sit amet consectetur adipiscing elit.",
        "asdf asdf jkl qwerty",
        "verified verified verified verified",
        "evidence verified verified verified",
        "aaaa bbbb cccc",
    ):
        b_dg = _demoted_bundle()
        b_dg["pages"][0]["page_state"] = "contradicted"
        b_dg["pages"][0]["prior_demotion_id"] = "dm-1"
        b_dg["pages"][0]["prior_warning_ids"] = ["w-1", "w-2"]
        b_dg["pages"][0]["page_seal"] = adg.compute_page_seal(b_dg["pages"][0])
        b_dg["inventory"]["expected_eligible_page_ids"] = []
        b_dg["inventory"]["inventory_seal"] = adg.compute_inventory_seal(b_dg["inventory"])
        b_dg["repromotions"] = [
            adg.build_repromotion_record(
                repromotion_id="rp-dg", run_id="run-adg-dem", page_id="page-1", demotion_id="dm-1",
                reviewer_id="reviewer-2", recorded_at_utc=T_4,
                addressed_claim_digests=[w["claim_digest"] for w in b_dg["warnings"]],
                addressed_warning_ids=["w-1", "w-2"],
                evidence_digest=adg.compute_content_digest(degen_ev),
                evidence_text=degen_ev,
            )
        ]
        rep_dg = adg.evaluate_demotion_gate(**b_dg)
        assert rep_dg["repromoted_page_ids"] == [], degen_ev
        assert "degenerate_repromotion_evidence_refused" in rep_dg["refusals"], degen_ev

    # 2b. Benign control: substantive evidence addressing each warning still re-promotes.
    b_sub = _demoted_bundle()
    b_sub["pages"][0]["page_state"] = "contradicted"
    b_sub["pages"][0]["prior_demotion_id"] = "dm-1"
    b_sub["pages"][0]["prior_warning_ids"] = ["w-1", "w-2"]
    b_sub["pages"][0]["page_seal"] = adg.compute_page_seal(b_sub["pages"][0])
    b_sub["inventory"]["expected_eligible_page_ids"] = []
    b_sub["inventory"]["inventory_seal"] = adg.compute_inventory_seal(b_sub["inventory"])
    b_sub["repromotions"] = [
        adg.build_repromotion_record(
            repromotion_id="rp-sub", run_id="run-adg-dem", page_id="page-1", demotion_id="dm-1",
            reviewer_id="reviewer-2", recorded_at_utc=T_4,
            addressed_claim_digests=[w["claim_digest"] for w in b_sub["warnings"]],
            addressed_warning_ids=["w-1", "w-2"],
            evidence_digest=adg.compute_content_digest("Primary source citations attached for both claims."),
            evidence_text="Both warnings addressed independently with primary source documentation attached.",
        )
    ]
    assert adg.evaluate_demotion_gate(**b_sub)["repromoted_page_ids"] == ["page-1"]

    # 3. Numeric shape evasion: 9999%, 100/100, 10:1, 3 out of 4, ninety percent must all extract equivalently.
    for num_txt in (
        "Reported uplift reached 9999%.",
        "Reported uplift reached 9999 percent.",
        "Accuracy score achieved 100/100.",
        "Efficiency ratio measured 10:1.",
        "Observed in 3 out of 4 runs.",
        "Coverage hit ninety percent.",
        "Throughput scaled 1.5e6.",
    ):
        shapes = adg.scan_page_claim_shapes(num_txt)
        assert "numeric_claim" in shapes, num_txt
        b_num = _clean_bundle()
        b_num["pages"][0] = adg.build_page_record(
            page_id="page-1", run_id="run-adg-clean", page_state="active", author_id="author-1",
            modified_at_utc=T_1, content=num_txt,
        )
        b_num["page_audits"][0]["page_content_digest"] = b_num["pages"][0]["content_digest"]
        b_num["page_audits"][0]["audit_seal"] = adg.compute_page_audit_seal(b_num["page_audits"][0])
        rep_num = adg.evaluate_demotion_gate(**b_num)
        assert rep_num["verdict"] != "demotion_gate_clean_verified", num_txt
        assert rep_num["denominator"]["undeclared_claim_shape_count"] >= 1, num_txt

    # 3b. Benign control: ordinary bounded numbers in prose still pass.
    for benign_txt in (
        "Subject-1 section 2 describes Case-A across 3 notes.",
        "Draft item 4 referenced in revision 12.",
    ):
        assert "numeric_claim" not in adg.scan_page_claim_shapes(benign_txt), benign_txt
        b_bn = _clean_bundle()
        b_bn["pages"][0] = adg.build_page_record(
            page_id="page-1", run_id="run-adg-clean", page_state="active", author_id="author-1",
            modified_at_utc=T_1, content=benign_txt,
        )
        b_bn["page_audits"][0]["page_content_digest"] = b_bn["pages"][0]["content_digest"]
        b_bn["page_audits"][0]["audit_seal"] = adg.compute_page_audit_seal(b_bn["page_audits"][0])
        assert adg.evaluate_demotion_gate(**b_bn)["verdict"] == "demotion_gate_clean_verified", benign_txt

    # 4a. Minor: demotion-before-warnings timestamp order refused.
    b_ord = _demoted_bundle(threshold=2)
    b_ord["demotions"][0]["recorded_at_utc"] = T_1
    b_ord["demotions"][0]["demotion_seal"] = adg.compute_demotion_seal(b_ord["demotions"][0])
    rep_ord = adg.evaluate_demotion_gate(**b_ord)
    assert rep_ord["verdict"] == "blocked_demotion_violation"
    assert "out_of_order_lifecycle_timestamp_refused" in rep_ord["refusals"]

    # 4b. Minor: audit-before-page-modification reads stale/unknown, never clean.
    b_abm = _clean_bundle()
    b_abm["pages"][0]["modified_at_utc"] = T_3
    b_abm["pages"][0]["page_seal"] = adg.compute_page_seal(b_abm["pages"][0])
    rep_abm = adg.evaluate_demotion_gate(**b_abm)
    assert rep_abm["verdict"] == "unknown_incomplete"
    assert rep_abm["is_stale"] is True
    assert "audit_before_page_modification" in rep_abm["reasons"]

    # 4c. Minor: observed_warning_count mismatch in either direction => unknown/partial, named.
    for obs_val in (0, 5):
        b_obs = _demoted_bundle(threshold=2)
        b_obs["page_audits"][0]["observed_warning_count"] = obs_val
        b_obs["page_audits"][0]["audit_seal"] = adg.compute_page_audit_seal(b_obs["page_audits"][0])
        rep_obs = adg.evaluate_demotion_gate(**b_obs)
        assert rep_obs["verdict"] == "unknown_incomplete", obs_val
        assert "audit_observed_warning_count_mismatch" in rep_obs["reasons"], obs_val

    # 4d. Minor: all-zero / trivial claim_digest never counts toward warnings or demotion.
    for bad_dig in ("sha256:" + "0" * 64, "sha256:" + "f" * 64, "sha256:" + "01" * 32):
        b_zd = _demoted_bundle(threshold=2, with_demotion=False)
        b_zd["warnings"][0]["claim_digest"] = bad_dig
        b_zd["warnings"][0]["warning_seal"] = adg.compute_warning_seal(b_zd["warnings"][0])
        rep_zd = adg.evaluate_demotion_gate(**b_zd)
        assert "degenerate_claim_digest_refused" in rep_zd["refusals"], bad_dig
        assert rep_zd["denominator"]["valid_warning_count"] == 1, bad_dig
        assert rep_zd["demoted_page_ids"] == [], bad_dig

    # 4e. Minor: identifier-shaped label refused and redacted (never echoed verbatim in report).
    for id_lbl in ("owner@example.invalid", "https://example.invalid/item", "CVE-2026-12345"):
        b_il = _clean_bundle()
        rep_il = adg.evaluate_demotion_gate(**b_il, declared_label=id_lbl)
        assert rep_il["verdict"] == "blocked_demotion_violation", id_lbl
        assert "identifier_label_refused" in rep_il["refusals"], id_lbl
        assert id_lbl not in repr(rep_il), id_lbl
        assert rep_il["declared_label"] == "[REDACTED_IDENTIFIER_LABEL]", id_lbl

        b_pil = _clean_bundle()
        b_pil["pages"][0]["declared_label"] = id_lbl
        b_pil["pages"][0]["page_seal"] = adg.compute_page_seal(b_pil["pages"][0])
        rep_pil = adg.evaluate_demotion_gate(**b_pil)
        assert "identifier_label_refused" in rep_pil["refusals"], id_lbl
        assert id_lbl not in repr(rep_pil), id_lbl


def test_closed_set_polarity_mechanism_on_demotion_surface() -> None:
    # Hedged / minimized / unseen-modifier warnings neither manufacture demotion nor read clean.
    for hedged_w in (
        "Claim ostensibly uses unsupported superlative wording.",
        "Claim nominally uses unsupported superlative wording.",
        "Claim arguably uses unsupported superlative wording.",
        "Claim barely uses unsupported superlative wording.",
        "Statement tentatively overstated relative to cited evidence.",
        "Statement might be overstated relative to cited evidence.",
    ):
        b_hw = _demoted_bundle(threshold=1, with_demotion=False)
        b_hw["warnings"] = [
            adg.build_warning_record(
                warning_id="w-hedge", run_id="run-adg-dem", page_id="page-1",
                warning_class="overstated_claim", claim_text="Subject-1 claim.",
                warning_text=hedged_w, reviewer_id="reviewer-1", recorded_at_utc=T_2,
            )
        ]
        rep_hw = adg.evaluate_demotion_gate(**b_hw)
        assert rep_hw["demoted_page_ids"] == [], hedged_w
        assert rep_hw["denominator"]["valid_warning_count"] == 0, hedged_w
        assert "ambiguous_warning_polarity" in rep_hw["reasons"], hedged_w

    # Hedged / minimized repromotion evidence never re-promotes.
    b_hrp = _demoted_bundle()
    b_hrp["pages"][0]["page_state"] = "contradicted"
    b_hrp["pages"][0]["prior_demotion_id"] = "dm-1"
    b_hrp["pages"][0]["prior_warning_ids"] = ["w-1", "w-2"]
    b_hrp["pages"][0]["page_seal"] = adg.compute_page_seal(b_hrp["pages"][0])
    b_hrp["repromotions"] = [
        adg.build_repromotion_record(
            repromotion_id="rp-hedge", run_id="run-adg-dem", page_id="page-1", demotion_id="dm-1",
            reviewer_id="reviewer-2", recorded_at_utc=T_4,
            addressed_claim_digests=[w["claim_digest"] for w in b_hrp["warnings"]],
            addressed_warning_ids=["w-1", "w-2"],
            evidence_digest=adg.compute_content_digest("Ostensibly addressed both warnings."),
            evidence_text="Both warnings ostensibly addressed with primary evidence attached.",
        )
    ]
    rep_hrp = adg.evaluate_demotion_gate(**b_hrp)
    assert rep_hrp["repromoted_page_ids"] == []
    assert "ambiguous_repromotion_polarity" in rep_hrp["reasons"]

    # Benign plain affirmed warnings still demote honestly.
    assert adg.evaluate_demotion_gate(**_demoted_bundle(threshold=2))["demoted_page_ids"] == ["page-1"]
