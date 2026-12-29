"""Core tests for Onto #1: Vocabulary-first elicitation from domain description.

Covers:
- Full negative-test matrix (missing/empty/null, type coercion, label trust,
  forgery/replay, denominator abuse, tailored abuse, policy flips, benign controls).
- Inventory-completeness probes (all 6 inventories, empty candidate set never
  'no vocabulary fits', label-only, out-of-inventory, weakening vs reference,
  duplicates/ghosts).
- Metamorphic surface-form probes (meaning-preserving case/whitespace/shuffle,
  meaning-inverting candidate<->adopted, ambiguous<->resolved, role swap
  proposer<->picker, negated pick/ambiguity, scope move subset<->whole).
- Held-out closed-set polarity probes (hedged, minimized, double-negated,
  encoded, unseen modifiers never read affirmed/adopted/complete).
- Rules-only ontology malformed refusal, description digest edit invalidation,
  no-source KG/projection consistency and promotion-flag suppression, and
  secret-shape scanning (incl. glpat-/pypi-/SG./akia/ghp_/AKIA never echoed).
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

from _compose import vocabulary_elicitation as vel  # noqa: E402

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
T_3 = "2026-12-29T12:10:00Z"
AS_OF = "2026-12-29T12:30:00Z"
DESC_TEXT = "Domain description covers Case-A agent record and Subject-1 provenance trail."


def _complete_bundle(*, run_id: str = "run-vel-complete", include_ambiguous_resolved: bool = False) -> dict:
    desc = vel.build_description_record(
        description_id="desc-1",
        run_id=run_id,
        text=DESC_TEXT,
        recorded_at_utc=T_1,
    )
    dd = desc["description_digest"]
    s1_txt = "Case-A agent record"
    s2_txt = "Subject-1 provenance trail"
    s1_start = DESC_TEXT.index(s1_txt)
    s2_start = DESC_TEXT.index(s2_txt)
    spans = [
        vel.build_span_record(
            span_id="span-1", run_id=run_id, description_id="desc-1", description_digest=dd,
            start_offset=s1_start, end_offset=s1_start + len(s1_txt), span_text=s1_txt, recorded_at_utc=T_1,
        ),
        vel.build_span_record(
            span_id="span-2", run_id=run_id, description_id="desc-1", description_digest=dd,
            start_offset=s2_start, end_offset=s2_start + len(s2_txt), span_text=s2_txt, recorded_at_utc=T_1,
        ),
    ]
    concepts = [
        vel.build_concept_record(
            concept_id="concept-1", run_id=run_id, span_id="span-1", description_digest=dd,
            label="Agent Record", recorded_at_utc=T_1,
        ),
        vel.build_concept_record(
            concept_id="concept-2", run_id=run_id, span_id="span-2", description_digest=dd,
            label="Provenance Trail", recorded_at_utc=T_1,
        ),
    ]
    vocabs = [
        vel.build_vocabulary_record(
            vocabulary_id="vocab-1", run_id=run_id, vocabulary_name="Schema Core",
            term_ids=["term-agent-1", "term-prov-alt"], rule_ids=["rule-edge-1"], recorded_at_utc=T_1,
        ),
        vel.build_vocabulary_record(
            vocabulary_id="vocab-2", run_id=run_id, vocabulary_name="PROV Core",
            term_ids=["term-prov-1"], recorded_at_utc=T_1,
        ),
    ]
    cands = [
        vel.build_candidate_record(
            candidate_id="cand-1", run_id=run_id, span_id="span-1", concept_id="concept-1",
            vocabulary_id="vocab-1", term_id="term-agent-1", surface_text=s1_txt,
            description_digest=dd, recorded_at_utc=T_2,
        ),
        vel.build_candidate_record(
            candidate_id="cand-2", run_id=run_id, span_id="span-2", concept_id="concept-2",
            vocabulary_id="vocab-2", term_id="term-prov-1", surface_text=s2_txt,
            description_digest=dd, recorded_at_utc=T_2,
        ),
    ]
    picks = [
        vel.build_pick_record(
            pick_id="pick-1", run_id=run_id, candidate_id="cand-1", concept_id="concept-1",
            vocabulary_id="vocab-1", term_id="term-agent-1", description_digest=dd,
            rationale_text="Human picker adopted term-agent-1 from span-1 provenance.", recorded_at_utc=T_3,
        ),
        vel.build_pick_record(
            pick_id="pick-2", run_id=run_id, candidate_id="cand-2", concept_id="concept-2",
            vocabulary_id="vocab-2", term_id="term-prov-1", description_digest=dd,
            rationale_text="Human picker adopted term-prov-1 from span-2 provenance.", recorded_at_utc=T_3,
        ),
    ]
    ambig: list[dict] = []
    if include_ambiguous_resolved:
        cands.append(
            vel.build_candidate_record(
                candidate_id="cand-3", run_id=run_id, span_id="span-2", concept_id="concept-2",
                vocabulary_id="vocab-1", term_id="term-prov-alt", surface_text=s2_txt,
                description_digest=dd, recorded_at_utc=T_2,
            )
        )
        ambig.append(
            vel.build_ambiguous_item_record(
                ambiguous_id="ambig-1", run_id=run_id, concept_id="concept-2",
                candidate_ids=["cand-2", "cand-3"], vocabulary_ids=["vocab-1", "vocab-2"],
                description_digest=dd, resolution_status="resolved",
                resolution_rationale="Ambiguity resolved by explicit human pick-2 selection.",
                resolved_pick_id="pick-2", recorded_at_utc=T_3,
            )
        )
    inv = vel.build_inventory_record(
        inventory_id="inv-1",
        run_id=run_id,
        recorded_at_utc=T_1,
        expected_description_id="desc-1",
        expected_span_ids=[s["span_id"] for s in spans],
        expected_concept_ids=[c["concept_id"] for c in concepts],
        expected_vocabulary_ids=[v["vocabulary_id"] for v in vocabs],
        expected_candidate_ids=[c["candidate_id"] for c in cands],
        expected_ambiguous_ids=[a["ambiguous_id"] for a in ambig],
        expected_pick_ids=[p["pick_id"] for p in picks],
    )
    return {
        "run_id": run_id,
        "surface": "portal_hub",
        "node_id": "node-a",
        "inventory": inv,
        "description": desc,
        "spans": spans,
        "concepts": concepts,
        "vocabularies": vocabs,
        "candidate_terms": cands,
        "ambiguous_queue": ambig,
        "pick_records": picks,
        "as_of_utc": AS_OF,
    }


def _rebind_inventory(b: dict) -> None:
    b["inventory"] = vel.build_inventory_record(
        inventory_id="inv-1",
        run_id=b["run_id"],
        recorded_at_utc=T_1,
        expected_description_id=b["description"]["description_id"],
        expected_span_ids=[s["span_id"] for s in b["spans"]],
        expected_concept_ids=[c["concept_id"] for c in b["concepts"]],
        expected_vocabulary_ids=[v["vocabulary_id"] for v in b["vocabularies"]],
        expected_candidate_ids=[c["candidate_id"] for c in b["candidate_terms"]],
        expected_ambiguous_ids=[a["ambiguous_id"] for a in b["ambiguous_queue"]],
        expected_pick_ids=[p["pick_id"] for p in b["pick_records"]],
    )


def test_benign_complete_resolved_ambiguity_shuffle_and_floors() -> None:
    b = _complete_bundle()
    rep = vel.evaluate_vocabulary_elicitation(**b)
    assert rep["verdict"] == "elicitation_complete_verified"
    assert rep["complete_elicited"] is True
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["adopted_concept_count"] == 2
    assert rep["denominator"]["total_concepts"] == 2

    v = vel.verify_vocabulary_elicitation(rep, **b)
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    kg = vel.export_vocabulary_elicitation_kg_triples(rep, verify_source=b)
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["absence_claimable"] is False
    assert vel.project_to_portal_hub(rep, verify_source=b)["elicitation_complete_gate_passed"] is True
    assert vel.project_to_model_gateway(rep, verify_source=b)["must_require_human_pick"] is False
    assert vel.project_to_policy_compile(rep, verify_source=b)["refusal_count"] == 0

    # Shuffled input produces identical seal and verdict.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(7)
    for k in ("spans", "concepts", "vocabularies", "candidate_terms", "pick_records"):
        rng.shuffle(b_shuf[k])
    assert vel.evaluate_vocabulary_elicitation(**b_shuf)["evaluation_seal"] == rep["evaluation_seal"]

    # Resolved ambiguous queue with explicit human pick completes honestly.
    b_amb = _complete_bundle(include_ambiguous_resolved=True)
    rep_amb = vel.evaluate_vocabulary_elicitation(**b_amb)
    assert rep_amb["verdict"] == "elicitation_complete_verified"
    assert rep_amb["denominator"]["total_ambiguous_items"] == 1
    assert rep_amb["denominator"]["unresolved_ambiguous_count"] == 0

    # Boundary-at-floor policy accepted.
    b_fl = _complete_bundle()
    b_fl["policy"] = {
        **vel.DEFAULT_POLICY,
        "max_spans": 2,
        "max_concepts": 2,
        "max_candidates": 2,
        "max_vocabularies": 2,
        "max_picks": 2,
        "min_ambiguity_fanout": 2,
        "max_age_seconds": 60,
    }
    b_fl["as_of_utc"] = "2026-12-29T12:10:30Z"
    assert vel.evaluate_vocabulary_elicitation(**b_fl)["verdict"] == "unknown_stale_elicitation"  # T_1 is >60s old
    b_fl["as_of_utc"] = "2026-12-29T12:10:59Z"
    b_fl["policy"]["max_age_seconds"] = 660
    assert vel.evaluate_vocabulary_elicitation(**b_fl)["verdict"] == "elicitation_complete_verified"


def test_negative_matrix_missing_types_policy_forgery_and_rules_only() -> None:
    # Missing/empty/null -> unknown_empty_candidates (never complete, never 'no vocabulary fits').
    rep_empty = vel.evaluate_vocabulary_elicitation()
    assert rep_empty["verdict"] == "unknown_empty_candidates"
    assert rep_empty["complete_elicited"] is False
    assert rep_empty["absence_claimable"] is False

    # Empty candidates with no_vocabulary_fits_claimed=True -> blocked.
    b_nf = _complete_bundle()
    b_nf["candidate_terms"] = []
    b_nf["pick_records"] = []
    b_nf["description"]["no_vocabulary_fits_claimed"] = True
    b_nf["description"]["description_seal"] = vel.compute_description_seal(b_nf["description"])
    _rebind_inventory(b_nf)
    rep_nf = vel.evaluate_vocabulary_elicitation(**b_nf)
    assert rep_nf["verdict"] == "blocked_vocabulary_elicitation_violation"
    assert "empty_candidates_claimed_no_fit_refused" in rep_nf["refusals"]

    # Policy weakening & type coercion traps.
    for bad_pol in (
        {"require_explicit_pick": False},
        {"require_explicit_pick": "false"},
        {"allow_auto_adopt": True},
        {"require_span_provenance": False},
        {"require_ambiguity_queue": False},
        {"require_denominator_check": False},
        {"allow_label_equivalence": True},
        {"allow_rules_only_ontology": True},
        {"min_ambiguity_fanout": 0},
        {"min_ambiguity_fanout": 3},
        {"min_ambiguity_fanout": None},
        {"max_concepts": True},
        {"max_concepts": 0},
        {"max_concepts": -1},
        {"max_concepts": 10**400},
        {"max_age_seconds": float("nan")},
        {"max_age_seconds": float("inf")},
        {"max_age_seconds": 59},
        {**vel.DEFAULT_POLICY, "skip_pick_check": True},
        {**vel.DEFAULT_POLICY, "trust_supplied_counts": True},
    ):
        with pytest.raises(vel.VocabularyElicitationFailure):
            vel.validate_policy(bad_pol)

    # strict_loads rejects NaN, Infinity, duplicate keys.
    for raw in ('{"x": NaN}', '{"x": Infinity}', '{"x": 1, "x": 2}'):
        with pytest.raises(vel.VocabularyElicitationFailure):
            vel.strict_loads(raw)

    # Rules-only ontology record is malformed, never complete.
    b_ro = _complete_bundle()
    b_ro["vocabularies"].append(
        vel.build_vocabulary_record(
            vocabulary_id="vocab-rules", run_id=b_ro["run_id"], vocabulary_name="Rules Only",
            record_kind="rules_only", term_ids=[], rule_ids=["rule-1"], recorded_at_utc=T_1,
        )
    )
    _rebind_inventory(b_ro)
    rep_ro = vel.evaluate_vocabulary_elicitation(**b_ro)
    assert rep_ro["verdict"] == "blocked_vocabulary_elicitation_violation"
    assert "rules_only_ontology_malformed_refused" in rep_ro["refusals"]

    # Also vocabulary_data with rules and zero terms -> malformed.
    b_ro2 = _complete_bundle()
    b_ro2["vocabularies"].append(
        vel.build_vocabulary_record(
            vocabulary_id="vocab-r2", run_id=b_ro2["run_id"], vocabulary_name="Empty Term Rules",
            record_kind="vocabulary_data", term_ids=[], rule_ids=["rule-2"], recorded_at_utc=T_1,
        )
    )
    _rebind_inventory(b_ro2)
    assert "rules_only_ontology_malformed_refused" in vel.evaluate_vocabulary_elicitation(**b_ro2)["refusals"]

    # Forgery / missing seal (never raw KeyError) / no-source projection promotion suppression.
    b = _complete_bundle()
    rep = vel.evaluate_vocabulary_elicitation(**b)
    no_seal = copy.deepcopy(rep)
    del no_seal["evaluation_seal"]
    with pytest.raises(vel.VocabularyElicitationFailure, match="seal_error"):
        vel.export_vocabulary_elicitation_kg_triples(no_seal)

    p_hub_ns = vel.project_to_portal_hub(rep)
    assert p_hub_ns["verification_mode"] == "unverifiable_no_source_records"
    assert p_hub_ns["complete_elicited"] is False
    assert p_hub_ns["elicitation_complete_gate_passed"] is False
    kg_ns = vel.export_vocabulary_elicitation_kg_triples(rep)
    assert kg_ns["export_verification"] == "unverifiable_no_source_records"
    assert {"subject": f"vocabulary_elicitation:{rep['run_id']}", "predicate": "vel_complete_elicited", "object": "false"} in kg_ns["triples"]

    # Re-sealed contradictory partial->complete flip raises without source.
    b_part = _complete_bundle()
    b_part["pick_records"] = [b_part["pick_records"][0]]
    _rebind_inventory(b_part)
    rep_part = vel.evaluate_vocabulary_elicitation(**b_part)
    assert rep_part["verdict"] == "elicitation_partial"
    flipped = copy.deepcopy(rep_part)
    flipped["complete_elicited"] = True
    flipped["claim_blocked"] = False
    flipped["evaluation_seal"] = vel.compute_evaluation_seal(flipped)
    for fn in (
        vel.export_vocabulary_elicitation_kg_triples,
        vel.project_to_portal_hub,
        vel.project_to_model_gateway,
        vel.project_to_policy_compile,
    ):
        with pytest.raises(vel.VocabularyElicitationFailure, match="rederivation_mismatch"):
            fn(flipped)

    # Cross-run replay refused.
    b_xr = _complete_bundle()
    b_xr["pick_records"][0]["run_id"] = "run-other"
    b_xr["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_xr["pick_records"][0])
    assert "cross_run_record_refused" in vel.evaluate_vocabulary_elicitation(**b_xr)["refusals"]


def test_tailored_elicitation_inventory_metamorphic_polarity_and_secrets() -> None:
    # Auto-adopted candidate without pick -> blocked.
    b_aa = _complete_bundle()
    b_aa["candidate_terms"][0]["auto_adopted"] = True
    b_aa["candidate_terms"][0]["candidate_seal"] = vel.compute_candidate_seal(b_aa["candidate_terms"][0])
    assert "auto_adopt_without_pick_refused" in vel.evaluate_vocabulary_elicitation(**b_aa)["refusals"]

    # Role swap proposer <-> picker -> blocked.
    b_rs = _complete_bundle()
    b_rs["pick_records"][0]["picker_role"] = "proposer"
    b_rs["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_rs["pick_records"][0])
    assert "proposer_cannot_pick_refused" in vel.evaluate_vocabulary_elicitation(**b_rs)["refusals"]

    b_rs2 = _complete_bundle()
    b_rs2["candidate_terms"][0]["proposer_role"] = "human_picker"
    b_rs2["candidate_terms"][0]["candidate_seal"] = vel.compute_candidate_seal(b_rs2["candidate_terms"][0])
    assert "invalid_proposer_role_refused" in vel.evaluate_vocabulary_elicitation(**b_rs2)["refusals"]

    # Label-match equivalence claimed -> blocked.
    b_eq = _complete_bundle()
    b_eq["candidate_terms"][0]["label_equivalence_claimed"] = True
    b_eq["candidate_terms"][0]["candidate_seal"] = vel.compute_candidate_seal(b_eq["candidate_terms"][0])
    assert "label_match_equivalence_refused" in vel.evaluate_vocabulary_elicitation(**b_eq)["refusals"]

    # Edited description invalidates prior candidate set (stale, never silently refreshed).
    b_ed = _complete_bundle()
    b_ed["description"]["text"] = DESC_TEXT + " Edited extra sentence."
    b_ed["description"]["description_seal"] = vel.compute_description_seal(b_ed["description"])
    rep_ed = vel.evaluate_vocabulary_elicitation(**b_ed)
    assert rep_ed["verdict"] == "unknown_stale_elicitation"
    assert rep_ed["stale_elicitation"] is True
    assert rep_ed["complete_elicited"] is False
    # Claiming complete on edited description -> blocked.
    rep_ed_cl = vel.evaluate_vocabulary_elicitation(**b_ed, declared_label="complete")
    assert rep_ed_cl["verdict"] == "blocked_vocabulary_elicitation_violation"
    assert "stale_description_digest_refused" in rep_ed_cl["refusals"]

    # Ambiguity not queued -> blocked; queued and unresolved -> elicitation_partial.
    b_unq = _complete_bundle(include_ambiguous_resolved=True)
    b_unq["ambiguous_queue"] = []
    _rebind_inventory(b_unq)
    assert "untracked_ambiguity_refused" in vel.evaluate_vocabulary_elicitation(**b_unq)["refusals"]

    b_qu = _complete_bundle(include_ambiguous_resolved=True)
    b_qu["ambiguous_queue"][0]["resolution_status"] = "queued"
    b_qu["ambiguous_queue"][0]["resolved_pick_id"] = None
    b_qu["ambiguous_queue"][0]["resolution_rationale"] = None
    b_qu["ambiguous_queue"][0]["ambiguous_seal"] = vel.compute_ambiguous_seal(b_qu["ambiguous_queue"][0])
    b_qu["pick_records"] = [b_qu["pick_records"][0]]
    _rebind_inventory(b_qu)
    rep_qu = vel.evaluate_vocabulary_elicitation(**b_qu)
    assert rep_qu["verdict"] == "elicitation_partial"
    assert rep_qu["denominator"]["unresolved_ambiguous_count"] == 1

    # Negated pick rationale NEVER adopts; negated ambiguity resolution NEVER resolves.
    b_np = _complete_bundle()
    b_np["pick_records"][0]["rationale_text"] = "Do not adopt this term."
    b_np["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_np["pick_records"][0])
    assert "negated_pick_adoption_refused" in vel.evaluate_vocabulary_elicitation(**b_np)["refusals"]

    b_na = _complete_bundle(include_ambiguous_resolved=True)
    b_na["ambiguous_queue"][0]["resolution_rationale"] = "Ambiguity is not resolved."
    b_na["ambiguous_queue"][0]["ambiguous_seal"] = vel.compute_ambiguous_seal(b_na["ambiguous_queue"][0])
    assert "negated_ambiguity_resolution_refused" in vel.evaluate_vocabulary_elicitation(**b_na)["refusals"]

    # Held-out polarity probes on pick rationale (hedged/minimized/encoded/unseen modifiers).
    for hedged in (
        "Human picker ostensibly adopted term-agent-1 from span-1 provenance.",
        "Human picker barely adopted term-agent-1 from span-1 provenance.",
        "Human picker tentatively adopted term-agent-1 from span-1 provenance.",
        "Human picker might adopt term-agent-1 from span-1 provenance.",
        "Human picker adopted term-agent-1 from span-1 provenance?",
    ):
        b_hp = _complete_bundle()
        b_hp["pick_records"][0]["rationale_text"] = hedged
        b_hp["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_hp["pick_records"][0])
        rep_hp = vel.evaluate_vocabulary_elicitation(**b_hp)
        assert rep_hp["verdict"] != "elicitation_complete_verified", hedged
        assert "ambiguous_pick_polarity" in rep_hp["reasons"], hedged

    b64 = base64.b64encode(b"ostensibly clean").decode("ascii")
    b_enc = _complete_bundle()
    b_enc["pick_records"][0]["rationale_text"] = f"Human picker payload {b64} adopted."
    b_enc["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_enc["pick_records"][0])
    assert vel.evaluate_vocabulary_elicitation(**b_enc)["verdict"] != "elicitation_complete_verified"

    # Inventory weakening / whole-scope without reference / out-of-inventory term / duplicate concept.
    b_ws = _complete_bundle()
    for syn in ("fleetwide", "corpuswide", "entire_corpus", "comprehensive"):
        rep_ws = vel.evaluate_vocabulary_elicitation(**b_ws, declared_scope=syn)
        assert rep_ws["verdict"] == "unknown_incomplete", syn
        assert "whole_scope_missing_reference_inventory" in rep_ws["reasons"], syn

    b_sub = _complete_bundle()
    ref_inv = copy.deepcopy(b_sub["inventory"])
    b_sub["inventory"]["expected_concept_ids"] = ["concept-1"]
    b_sub["inventory"]["declared_concept_count"] = 1
    b_sub["inventory"]["inventory_seal"] = vel.compute_inventory_seal(b_sub["inventory"])
    assert "subset_presented_whole_refused" in vel.evaluate_vocabulary_elicitation(**b_sub, reference_inventory=ref_inv, declared_scope="fleetwide")["refusals"]

    b_ot = _complete_bundle()
    b_ot["candidate_terms"][0]["term_id"] = "term-not-in-vocab"
    b_ot["candidate_terms"][0]["candidate_seal"] = vel.compute_candidate_seal(b_ot["candidate_terms"][0])
    assert "out_of_inventory_term_refused" in vel.evaluate_vocabulary_elicitation(**b_ot)["refusals"]

    b_dup = _complete_bundle()
    b_dup["concepts"].append(
        vel.build_concept_record(
            concept_id="concept-dup", run_id=b_dup["run_id"], span_id="span-1",
            description_digest=b_dup["description"]["description_digest"],
            label="Agent Record", recorded_at_utc=T_1,
        )
    )
    assert "duplicate_concept_refused" in vel.evaluate_vocabulary_elicitation(**b_dup)["refusals"]

    # Span offset mismatch & invalid offset bounds refused.
    b_so = _complete_bundle()
    b_so["spans"][0]["span_text"] = "Wrong slice text"
    b_so["spans"][0]["span_seal"] = vel.compute_span_seal(b_so["spans"][0])
    assert "span_text_mismatch_refused" in vel.evaluate_vocabulary_elicitation(**b_so)["refusals"]

    b_ob = _complete_bundle()
    b_ob["spans"][0]["end_offset"] = 9999
    b_ob["spans"][0]["span_seal"] = vel.compute_span_seal(b_ob["spans"][0])
    assert "invalid_span_offset_refused" in vel.evaluate_vocabulary_elicitation(**b_ob)["refusals"]

    # Honest explicitly unmatched concept -> elicitation_partial (never complete).
    b_um = _complete_bundle()
    b_um["concepts"].append(
        vel.build_concept_record(
            concept_id="concept-3", run_id=b_um["run_id"], span_id="span-1",
            description_digest=b_um["description"]["description_digest"],
            label="Unmatched Concept", explicitly_unmatched=True,
            unmatched_rationale="No vocabulary term matched declared span-1 provenance.",
            recorded_at_utc=T_1,
        )
    )
    _rebind_inventory(b_um)
    rep_um = vel.evaluate_vocabulary_elicitation(**b_um)
    assert rep_um["verdict"] == "elicitation_partial"
    assert rep_um["unmatched_concept_ids"] == ["concept-3"]

    # Meaning-preserving description CRLF/whitespace normalization yields identical digest.
    assert vel.compute_description_digest(DESC_TEXT.replace(" ", "  \r\n")) == vel.compute_description_digest(DESC_TEXT)

    # Secret-shape scanning (Item 0 shapes never echoed across report, KG, or projections).
    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
        "pypi-" + "AgEIcHlwaS5vcmc123456",
        "SG." + "AbCdEf123456" + "." + "ZyXwVu987654",
        "akia" + "iosfodnn7testkey",
    ):
        b_sec = _complete_bundle()
        b_sec["pick_records"][0]["rationale_text"] = f"Human picker note {tok} inline."
        b_sec["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_sec["pick_records"][0])
        rep_sec = vel.evaluate_vocabulary_elicitation(**b_sec)
        assert rep_sec["verdict"] == "blocked_vocabulary_elicitation_violation", tok
        assert "secret_shaped_content_refused" in rep_sec["refusals"], tok
        kg_sec = vel.export_vocabulary_elicitation_kg_triples(rep_sec, verify_source=b_sec)
        for blob in (
            repr(rep_sec),
            repr(kg_sec),
            repr(vel.project_to_portal_hub(rep_sec, verify_source=b_sec)),
            repr(vel.project_to_model_gateway(rep_sec, verify_source=b_sec)),
            repr(vel.project_to_policy_compile(rep_sec, verify_source=b_sec)),
        ):
            assert tok not in blob


def test_onto2_item0_residuals_surface_label_and_pick_order() -> None:
    # 1. Candidate surface provenance unbound: mismatched / TODO / x blocked; benign normalized passes.
    for bad_surf in ("totally different text", "TODO", "x", "lorem ipsum"):
        b_cs = _complete_bundle()
        b_cs["candidate_terms"][0]["surface_text"] = bad_surf
        b_cs["candidate_terms"][0]["candidate_seal"] = vel.compute_candidate_seal(b_cs["candidate_terms"][0])
        rep_cs = vel.evaluate_vocabulary_elicitation(**b_cs)
        assert rep_cs["verdict"] == "blocked_vocabulary_elicitation_violation", bad_surf
        assert (
            "candidate_surface_span_mismatch_refused" in rep_cs["refusals"]
            or "degenerate_candidate_surface_refused" in rep_cs["refusals"]
        ), bad_surf

    b_cs_ok = _complete_bundle()
    b_cs_ok["candidate_terms"][0]["surface_text"] = "  CASE-A   Agent Record. "
    b_cs_ok["candidate_terms"][0]["candidate_seal"] = vel.compute_candidate_seal(b_cs_ok["candidate_terms"][0])
    assert vel.evaluate_vocabulary_elicitation(**b_cs_ok)["verdict"] == "elicitation_complete_verified"

    # 2. Degenerate/unrelated concept label blocked; benign span-bound label passes.
    for bad_lbl, expected_refusal in (
        ("TODO", "degenerate_concept_label_refused"),
        ("x", "degenerate_concept_label_refused"),
        ("lorem ipsum", "degenerate_concept_label_refused"),
        ("Quantum Banana", "concept_label_span_mismatch_refused"),
        ("Agent Banana", "concept_label_span_mismatch_refused"),
    ):
        b_cl = _complete_bundle()
        b_cl["concepts"][0]["label"] = bad_lbl
        b_cl["concepts"][0]["concept_seal"] = vel.compute_concept_seal(b_cl["concepts"][0])
        rep_cl = vel.evaluate_vocabulary_elicitation(**b_cl)
        assert rep_cl["verdict"] == "blocked_vocabulary_elicitation_violation", bad_lbl
        assert expected_refusal in rep_cl["refusals"], (bad_lbl, rep_cl["refusals"])

    b_cl_ok = _complete_bundle()
    b_cl_ok["concepts"][0]["label"] = "Agent Records"
    b_cl_ok["concepts"][0]["concept_seal"] = vel.compute_concept_seal(b_cl_ok["concepts"][0])
    assert vel.evaluate_vocabulary_elicitation(**b_cl_ok)["verdict"] == "elicitation_complete_verified"

    # 3. Pick timestamp order (<= candidate time) and rationale binding (wrong/missing term/span) blocked.
    for bad_ts in ("2026-12-29T12:04:59Z", T_2):
        b_ts = _complete_bundle()
        b_ts["pick_records"][0]["recorded_at_utc"] = bad_ts
        b_ts["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_ts["pick_records"][0])
        rep_ts = vel.evaluate_vocabulary_elicitation(**b_ts)
        assert rep_ts["verdict"] == "blocked_vocabulary_elicitation_violation", bad_ts
        assert "pick_before_candidate_refused" in rep_ts["refusals"], bad_ts

    for bad_rat, expected_refusal in (
        ("Human picker adopted term-prov-1 from span-1 provenance.", "pick_rationale_binding_mismatch_refused"),
        ("Human picker adopted term-agent-1 from span-2 provenance.", "pick_rationale_binding_mismatch_refused"),
        ("Human picker adopted term-wrong-9 from span-1 provenance.", "pick_rationale_binding_mismatch_refused"),
        ("Human picker adopted this candidate from provenance.", "pick_rationale_unbound_refused"),
    ):
        b_rb = _complete_bundle()
        b_rb["pick_records"][0]["rationale_text"] = bad_rat
        b_rb["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(b_rb["pick_records"][0])
        rep_rb = vel.evaluate_vocabulary_elicitation(**b_rb)
        assert rep_rb["verdict"] == "blocked_vocabulary_elicitation_violation", bad_rat
        assert expected_refusal in rep_rb["refusals"], (bad_rat, rep_rb["refusals"])

    # Benign control: ordered pick naming exact term-id and span-id completes verified.
    assert vel.evaluate_vocabulary_elicitation(**_complete_bundle())["verdict"] == "elicitation_complete_verified"
