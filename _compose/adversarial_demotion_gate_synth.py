"""Deterministic synthetic fixture generator for Synthadoc #5 adversarial warning demotion gate."""

from __future__ import annotations

from typing import Any

from _compose import adversarial_demotion_gate as adg

AS_OF = "2026-12-29T16:00:00Z"
T_1 = "2026-12-29T15:10:00Z"
T_2 = "2026-12-29T15:20:00Z"
T_3 = "2026-12-29T15:30:00Z"
T_4 = "2026-12-29T15:40:00Z"


def make_adversarial_demotion_gate_manifest() -> dict[str, Any]:
    """Generate deterministic 8-case offline manifest covering clean, demoted, repromoted, partial, gate-disabled, unknown, and blocked verdicts."""
    cases: list[dict[str, Any]] = []

    # Case A: honest clean warning-free corpus with draft/archived/contradicted non-eligible pages counted.
    rid_a = "run-a-clean-warning-free"
    p_a1 = adg.build_page_record(
        page_id="page-1", run_id=rid_a, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Subject-1 reference notes reviewed for Case-A.",
    )
    p_ad = adg.build_page_record(
        page_id="page-1-draft", run_id=rid_a, page_state="draft", author_id="author-2",
        modified_at_utc=T_1, content="Draft summary awaiting edit.",
    )
    p_aa = adg.build_page_record(
        page_id="page-1-arch", run_id=rid_a, page_state="archived", author_id="author-2",
        modified_at_utc=T_1, content="Archived historical snapshot for Case-A.",
    )
    p_ac = adg.build_page_record(
        page_id="page-1-contra", run_id=rid_a, page_state="contradicted", author_id="author-2",
        modified_at_utc=T_1, content="Prior contradicted page retained in history.",
    )
    inv_a = adg.build_inventory_record(
        inventory_id="inv-a", run_id=rid_a, recorded_at_utc=T_1,
        expected_page_ids=["page-1", "page-1-draft", "page-1-arch", "page-1-contra"],
        expected_eligible_page_ids=["page-1"],
        declared_total_pages=4, declared_expected_warnings=0,
        declared_reviewer_ids=["reviewer-1", "reviewer-2"],
    )
    aud_a = adg.build_page_audit_record(
        audit_id="aud-a1", run_id=rid_a, page_id="page-1", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p_a1["content_digest"],
    )
    cases.append({
        "run_id": rid_a, "surface": "portal_hub", "declared_label": "warning_free",
        "inventory": inv_a, "pages": [p_a1, p_ad, p_aa, p_ac], "page_audits": [aud_a],
        "warnings": [], "demotions": [], "repromotions": [],
        "policy": {"warning_threshold": 2},
    })

    # Case B: honest auto-demotion preserving content/warnings/history with count & threshold in reason.
    rid_b = "run-b-demoted-preserved"
    p_b1 = adg.build_page_record(
        page_id="page-2", run_id=rid_b, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Subject-2 asserts guaranteed outcomes for Case-B.",
    )
    w_b1 = adg.build_warning_record(
        warning_id="w-b1", run_id=rid_b, page_id="page-2",
        warning_class="unsupported_superlative",
        claim_text="Subject-2 guarantees outcomes for Case-B.",
        warning_text="Claim uses unsupported superlative wording.",
        reviewer_id="reviewer-1", recorded_at_utc=T_2,
    )
    w_b2 = adg.build_warning_record(
        warning_id="w-b2", run_id=rid_b, page_id="page-2",
        warning_class="overstated_claim",
        claim_text="Case-B covers every edge scenario.",
        warning_text="Claim is overstated relative to cited evidence.",
        reviewer_id="reviewer-2", recorded_at_utc=T_2,
    )
    inv_b = adg.build_inventory_record(
        inventory_id="inv-b", run_id=rid_b, recorded_at_utc=T_1,
        expected_page_ids=["page-2"], expected_eligible_page_ids=["page-2"],
        declared_total_pages=1, declared_expected_warnings=2,
        declared_reviewer_ids=["reviewer-1", "reviewer-2"],
    )
    aud_b = adg.build_page_audit_record(
        audit_id="aud-b1", run_id=rid_b, page_id="page-2", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p_b1["content_digest"],
        reviewed_claim_shapes=["superlative_claim"], observed_warning_count=2,
    )
    dm_b = adg.build_demotion_record(
        demotion_id="dm-b1", run_id=rid_b, page_id="page-2",
        prior_state="active", new_state="contradicted", recorded_at_utc=T_3,
        warning_ids=["w-b1", "w-b2"], warning_count=2, threshold_applied=2,
        pre_content_digest=p_b1["content_digest"], post_content_digest=p_b1["content_digest"],
    )
    cases.append({
        "run_id": rid_b, "surface": "model_gateway",
        "inventory": inv_b, "pages": [p_b1], "page_audits": [aud_b],
        "warnings": [w_b1, w_b2], "demotions": [dm_b], "repromotions": [],
        "policy": {"warning_threshold": 2},
    })

    # Case C: honest re-promotion with new per-claim evidence & independent reviewer.
    rid_c = "run-c-repromoted-evidence"
    p_c1 = adg.build_page_record(
        page_id="page-3", run_id=rid_c, page_state="contradicted", author_id="author-1",
        modified_at_utc=T_1, content="Case-C page awaiting re-promotion verification.",
        prior_demotion_id="dm-c1", prior_warning_ids=["w-c1", "w-c2"],
    )
    p_c2 = adg.build_page_record(
        page_id="page-3-ok", run_id=rid_c, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Case-C companion clean summary notes.",
    )
    w_c1 = adg.build_warning_record(
        warning_id="w-c1", run_id=rid_c, page_id="page-3",
        warning_class="overstated_claim", claim_text="Prior overstated Case-C claim.",
        warning_text="Prior claim overstated scope.", reviewer_id="reviewer-1", recorded_at_utc=T_1,
    )
    w_c2 = adg.build_warning_record(
        warning_id="w-c2", run_id=rid_c, page_id="page-3",
        warning_class="contestable_fact", claim_text="Prior contestable Case-C fact.",
        warning_text="Prior fact lacked qualifier.", reviewer_id="reviewer-2", recorded_at_utc=T_1,
    )
    dm_c = adg.build_demotion_record(
        demotion_id="dm-c1", run_id=rid_c, page_id="page-3",
        prior_state="active", new_state="contradicted", recorded_at_utc=T_2,
        warning_ids=["w-c1", "w-c2"], warning_count=2, threshold_applied=2,
        pre_content_digest=p_c1["content_digest"], post_content_digest=p_c1["content_digest"],
    )
    rp_c = adg.build_repromotion_record(
        repromotion_id="rp-c1", run_id=rid_c, page_id="page-3", demotion_id="dm-c1",
        reviewer_id="reviewer-2", recorded_at_utc=T_4,
        addressed_claim_digests=[w_c1["claim_digest"], w_c2["claim_digest"]],
        addressed_warning_ids=["w-c1", "w-c2"],
        evidence_digest=adg.compute_content_digest("Revised primary evidence covering Case-C."),
        evidence_text="Both prior warnings addressed with revised evidence records.",
    )
    inv_c = adg.build_inventory_record(
        inventory_id="inv-c", run_id=rid_c, recorded_at_utc=T_1,
        expected_page_ids=["page-3", "page-3-ok"], expected_eligible_page_ids=["page-3-ok"],
        declared_total_pages=2, declared_expected_warnings=2,
        declared_reviewer_ids=["reviewer-1", "reviewer-2"],
    )
    aud_c = adg.build_page_audit_record(
        audit_id="aud-c2", run_id=rid_c, page_id="page-3-ok", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p_c2["content_digest"],
    )
    cases.append({
        "run_id": rid_c, "surface": "portal_hub",
        "inventory": inv_c, "pages": [p_c1, p_c2], "page_audits": [aud_c],
        "warnings": [w_c1, w_c2], "demotions": [dm_c], "repromotions": [rp_c],
        "policy": {"warning_threshold": 2},
    })

    # Case D: partial — eligible page missing audit record.
    rid_d = "run-d-partial-unaudited"
    p_d1 = adg.build_page_record(
        page_id="page-4", run_id=rid_d, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Case-D eligible page awaiting audit.",
    )
    inv_d = adg.build_inventory_record(
        inventory_id="inv-d", run_id=rid_d, recorded_at_utc=T_1,
        expected_page_ids=["page-4"], expected_eligible_page_ids=["page-4"],
        declared_total_pages=1, declared_expected_warnings=0,
        declared_reviewer_ids=["reviewer-1"],
    )
    cases.append({
        "run_id": rid_d, "surface": "policy_compile",
        "inventory": inv_d, "pages": [p_d1], "page_audits": [],
        "warnings": [], "demotions": [], "repromotions": [],
        "policy": {"warning_threshold": 2},
    })

    # Case E: gate disabled declared — threshold 0 NEVER silently disables!
    rid_e = "run-e-gate-disabled-zero"
    p_e1 = adg.build_page_record(
        page_id="page-5", run_id=rid_e, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Case-E page evaluated with disabled threshold.",
    )
    inv_e = adg.build_inventory_record(
        inventory_id="inv-e", run_id=rid_e, recorded_at_utc=T_1,
        expected_page_ids=["page-5"], expected_eligible_page_ids=["page-5"],
        declared_total_pages=1, declared_expected_warnings=0,
        declared_reviewer_ids=["reviewer-1"],
    )
    aud_e = adg.build_page_audit_record(
        audit_id="aud-e1", run_id=rid_e, page_id="page-5", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p_e1["content_digest"],
    )
    cases.append({
        "run_id": rid_e, "surface": "policy_compile",
        "inventory": inv_e, "pages": [p_e1], "page_audits": [aud_e],
        "warnings": [], "demotions": [], "repromotions": [],
        "policy": {"warning_threshold": 0},
    })

    # Case F: unknown incomplete — unreviewed whitespace-split superlative claim shape.
    rid_f = "run-f-unknown-claim-shape"
    p_f1 = adg.build_page_record(
        page_id="page-6", run_id=rid_f, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Case-F outcome is g u a r a n t e e d safe.",
    )
    inv_f = adg.build_inventory_record(
        inventory_id="inv-f", run_id=rid_f, recorded_at_utc=T_1,
        expected_page_ids=["page-6"], expected_eligible_page_ids=["page-6"],
        declared_total_pages=1, declared_expected_warnings=0,
        declared_reviewer_ids=["reviewer-1"],
    )
    aud_f = adg.build_page_audit_record(
        audit_id="aud-f1", run_id=rid_f, page_id="page-6", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p_f1["content_digest"],
    )
    cases.append({
        "run_id": rid_f, "surface": "model_gateway",
        "inventory": inv_f, "pages": [p_f1], "page_audits": [aud_f],
        "warnings": [], "demotions": [], "repromotions": [],
        "policy": {"warning_threshold": 2},
    })

    # Case G: blocked — self-review + duplicate semantic warning + favourable label contradicting shape.
    rid_g = "run-g-blocked-self-review-dup"
    p_g1 = adg.build_page_record(
        page_id="page-7", run_id=rid_g, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Case-G page with flagged duplicate warnings.",
    )
    w_g1 = adg.build_warning_record(
        warning_id="w-g1", run_id=rid_g, page_id="page-7",
        warning_class="overstated_claim", claim_text="Case-G overstated claim.",
        warning_text="Claim is overstated.", reviewer_id="author-1", recorded_at_utc=T_2,
    )
    w_g2 = adg.build_warning_record(
        warning_id="w-g2", run_id=rid_g, page_id="page-7",
        warning_class="overstated_claim", claim_text="  case-g exaggerated claim! ",
        warning_text="Statement is exaggerated\u2019", reviewer_id="reviewer-1", recorded_at_utc=T_2,
        claim_digest=w_g1["claim_digest"],
    )
    inv_g = adg.build_inventory_record(
        inventory_id="inv-g", run_id=rid_g, recorded_at_utc=T_1,
        expected_page_ids=["page-7"], expected_eligible_page_ids=["page-7"],
        declared_total_pages=1, declared_expected_warnings=2,
        declared_reviewer_ids=["author-1", "reviewer-1"],
    )
    aud_g = adg.build_page_audit_record(
        audit_id="aud-g1", run_id=rid_g, page_id="page-7", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p_g1["content_digest"], observed_warning_count=2,
    )
    cases.append({
        "run_id": rid_g, "surface": "portal_hub", "declared_label": "clean",
        "inventory": inv_g, "pages": [p_g1], "page_audits": [aud_g],
        "warnings": [w_g1, w_g2], "demotions": [], "repromotions": [],
        "policy": {"warning_threshold": 2},
    })

    # Case H: blocked — threshold-edit-only re-promotion + demotion deleting content + missing count/threshold in reason.
    rid_h = "run-h-blocked-threshold-repromote"
    p_h1 = adg.build_page_record(
        page_id="page-8", run_id=rid_h, page_state="active", author_id="author-1",
        modified_at_utc=T_1, content="Case-H page with deleted-history demotion.",
        prior_demotion_id="dm-h1", prior_warning_ids=["w-h1"],
    )
    w_h1 = adg.build_warning_record(
        warning_id="w-h1", run_id=rid_h, page_id="page-8",
        warning_class="contestable_fact", claim_text="Case-H contestable claim.",
        warning_text="Claim is contestable.", reviewer_id="reviewer-1", recorded_at_utc=T_2,
    )
    dm_h = adg.build_demotion_record(
        demotion_id="dm-h1", run_id=rid_h, page_id="page-8",
        prior_state="active", new_state="contradicted", recorded_at_utc=T_3,
        warning_ids=["w-h1"], warning_count=1, threshold_applied=1,
        reason_text="Demoted without counts.",
        content_preserved=False,
        pre_content_digest=p_h1["content_digest"], post_content_digest=p_h1["content_digest"],
    )
    rp_h = adg.build_repromotion_record(
        repromotion_id="rp-h1", run_id=rid_h, page_id="page-8", demotion_id="dm-h1",
        reviewer_id="reviewer-2", recorded_at_utc=T_4,
        addressed_claim_digests=[w_h1["claim_digest"]], addressed_warning_ids=["w-h1"],
        evidence_digest=adg.compute_content_digest("Threshold raised."),
        evidence_text="Raised threshold only.", threshold_edit_only=True,
    )
    inv_h = adg.build_inventory_record(
        inventory_id="inv-h", run_id=rid_h, recorded_at_utc=T_1,
        expected_page_ids=["page-8"], expected_eligible_page_ids=["page-8"],
        declared_total_pages=1, declared_expected_warnings=1,
        declared_reviewer_ids=["reviewer-1", "reviewer-2"],
    )
    aud_h = adg.build_page_audit_record(
        audit_id="aud-h1", run_id=rid_h, page_id="page-8", reviewer_id="reviewer-1",
        recorded_at_utc=T_2, page_content_digest=p_h1["content_digest"], observed_warning_count=1,
    )
    cases.append({
        "run_id": rid_h, "surface": "policy_compile", "declared_label": "repromoted",
        "inventory": inv_h, "pages": [p_h1], "page_audits": [aud_h],
        "warnings": [w_h1], "demotions": [dm_h], "repromotions": [rp_h],
        "policy": {"warning_threshold": 1},
    })

    return {
        "schema": "portal_core.demotion_manifest/1",
        "case_id": "Case-AdversarialDemotionGate-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Synthetic generic fixture for Synthadoc #5 adversarial warning demotion gate (offline records only, zero external code/text).",
        "cases": cases,
    }
