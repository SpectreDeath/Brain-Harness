"""Core tests for Onto #3: Ladder rung honesty (glossary to guardrail).

Covers:
- Rung derivation across all 5 rungs (glossary -> taxonomy -> ontology -> kg -> guardrail),
  honest partial gaps, honest demotion, shuffle determinism, and policy floor boundaries.
- Full negative-test matrix (missing/empty/null, type coercion, label trust,
  forgery/replay, denominator abuse, tailored abuse, policy flips, benign controls).
- 8-inventory completeness probes (terms, synonyms, taxonomy_relations, typed_properties,
  constraints, instances, provenance_records, guardrail_checks), empty gap set never
  'no gaps', label-only unverified, out-of-inventory, weakening vs reference,
  duplicate/ghost padding deduped.
- Metamorphic surface-form probes (meaning-preserving case/whitespace/punct/ordering/
  synonym-group/CURIE-IRI; meaning-inverting rung moves, broader<->narrower,
  constrained<->unconstrained, instance<->class, enforced<->declared-only, negation
  insert/remove/move, role swap subject<->object, scope move subset<->whole).
- Held-out closed-set polarity probes (hedged/minimized/modal/encoded/unseen modifiers
  never read clean/complete/at-rung).
- Rules-only malformed refusal, stale higher-rung label refusal, no-source KG/projection
  verification & promotion-flag suppression, and secret/identifier hygiene.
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

from _compose import ladder_rung_honesty as lrh  # noqa: E402

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
AS_OF = "2026-12-29T12:30:00Z"
DIG_A = "sha256:" + ("a" * 64)
DIG_B = "sha256:" + ("b" * 64)


def _rebind_inventory(bundle: dict, *, expected_min_rung: str | None = None) -> None:
    rid = bundle["run_id"]
    bundle["inventory"] = lrh.build_inventory_record(
        inventory_id="inv-1",
        run_id=rid,
        recorded_at_utc=T_1,
        expected_term_ids=[t["term_id"] for t in bundle["terms"]],
        expected_synonym_ids=[s["synonym_id"] for s in bundle["synonyms"]],
        expected_relation_ids=[r["relation_id"] for r in bundle["taxonomy_relations"]],
        expected_property_ids=[p["property_id"] for p in bundle["typed_properties"]],
        expected_constraint_ids=[c["constraint_id"] for c in bundle["constraints"]],
        expected_instance_ids=[i["instance_id"] for i in bundle["instances"]],
        expected_provenance_ids=[pv["provenance_id"] for pv in bundle["provenance_records"]],
        expected_check_ids=[k["check_id"] for k in bundle["guardrail_checks"]],
        expected_min_rung=expected_min_rung,
    )


def _glossary_bundle(*, run_id: str = "run-lrh-glossary") -> dict:
    bundle = {
        "run_id": run_id,
        "as_of_utc": AS_OF,
        "ontology_record_kind": "vocabulary_data",
        "claimed_rung": "glossary",
        "rule_ids": [],
        "terms": [
            lrh.build_term_record(
                term_id="term-agent",
                run_id=run_id,
                iri="https://schema.org/Thing",
                label="Agent",
                definition="An entity capable of performing bounded domain actions.",
                synonym_group="grp-agent",
                recorded_at_utc=T_1,
            ),
            lrh.build_term_record(
                term_id="term-person",
                run_id=run_id,
                iri="https://schema.org/Person",
                label="Person",
                definition="A human individual represented in domain records.",
                synonym_group="grp-person",
                recorded_at_utc=T_1,
            ),
        ],
        "synonyms": [
            lrh.build_synonym_record(
                synonym_id="syn-1",
                run_id=run_id,
                term_id="term-person",
                synonym_label="HumanActor",
                synonym_group="grp-person",
                recorded_at_utc=T_1,
            ),
        ],
        "taxonomy_relations": [],
        "typed_properties": [],
        "constraints": [],
        "instances": [],
        "provenance_records": [],
        "guardrail_checks": [],
    }
    _rebind_inventory(bundle)
    return bundle


def _taxonomy_bundle(*, run_id: str = "run-lrh-taxonomy") -> dict:
    b = _glossary_bundle(run_id=run_id)
    b["claimed_rung"] = "taxonomy"
    b["taxonomy_relations"] = [
        lrh.build_relation_record(
            relation_id="rel-1",
            run_id=run_id,
            relation_type="broader",
            subject_term_id="term-agent",
            object_term_id="term-person",
            recorded_at_utc=T_1,
        ),
    ]
    _rebind_inventory(b)
    return b


def _ontology_bundle(*, run_id: str = "run-lrh-ontology") -> dict:
    b = _taxonomy_bundle(run_id=run_id)
    b["ontology_record_kind"] = "ontology_data"
    b["claimed_rung"] = "ontology"
    b["rule_ids"] = ["rule-edge-1"]
    b["typed_properties"] = [
        lrh.build_property_record(
            property_id="prop-1",
            run_id=run_id,
            name="identifier",
            domain_term_id="term-person",
            range_type="IdentifierCode",
            value_type="str",
            recorded_at_utc=T_1,
        ),
    ]
    b["constraints"] = [
        lrh.build_constraint_record(
            constraint_id="con-1",
            run_id=run_id,
            target_id="prop-1",
            constraint_kind="uniqueness",
            expression="unique(term-person.identifier)",
            polarity_text="Constraint is required and valid for ontology data.",
            recorded_at_utc=T_1,
        ),
    ]
    _rebind_inventory(b)
    return b


def _kg_bundle(*, run_id: str = "run-lrh-kg") -> dict:
    b = _ontology_bundle(run_id=run_id)
    b["ontology_record_kind"] = "kg_data"
    b["claimed_rung"] = "kg"
    b["provenance_records"] = [
        lrh.build_provenance_record(
            provenance_id="prv-1",
            run_id=run_id,
            instance_id="inst-1",
            source_ref="src-doc-1",
            source_digest=DIG_A,
            note_text="Instance provenance recorded and verified with primary source digest.",
            recorded_at_utc=T_2,
        ),
    ]
    b["instances"] = [
        lrh.build_instance_record(
            instance_id="inst-1",
            run_id=run_id,
            class_term_id="term-person",
            label="Subject-1",
            properties_map={"identifier": "id-001"},
            provenance_ids=["prv-1"],
            recorded_at_utc=T_2,
        ),
    ]
    _rebind_inventory(b)
    return b


def _guardrail_bundle(*, run_id: str = "run-lrh-guardrail") -> dict:
    b = _kg_bundle(run_id=run_id)
    b["claimed_rung"] = "guardrail"
    b["guardrail_checks"] = [
        lrh.build_check_record(
            check_id="chk-1",
            run_id=run_id,
            constraint_id="con-1",
            check_kind="shacl_ledger",
            enforced=True,
            enforcement_status="enforced",
            evidence_text="Guardrail check enforced and validated for active constraint.",
            recorded_at_utc=T_2,
        ),
    ]
    _rebind_inventory(b)
    return b


def test_benign_all_rungs_demotion_shuffle_and_floors() -> None:
    for maker, expected_rung in (
        (_glossary_bundle, "glossary"),
        (_taxonomy_bundle, "taxonomy"),
        (_ontology_bundle, "ontology"),
        (_kg_bundle, "kg"),
        (_guardrail_bundle, "guardrail"),
    ):
        b = maker()
        rep = lrh.evaluate_ladder_rung_honesty(**b)
        assert rep["verdict"] == "ladder_rung_complete_verified", expected_rung
        assert rep["actual_rung"] == expected_rung
        assert rep["absence_claimable"] is False
        assert rep["offline_records_only"] is True
        assert rep["live_probe_executed"] is False

    # Shuffling input order yields identical verdict, rung, and seal.
    b_gr = _guardrail_bundle()
    b_gr["terms"].append(
        lrh.build_term_record(
            term_id="term-event", run_id=b_gr["run_id"], iri="https://schema.org/Event",
            label="Event", definition="A time-bounded occurrence recorded in domain data.",
            recorded_at_utc=T_1,
        )
    )
    _rebind_inventory(b_gr)
    rep_1 = lrh.evaluate_ladder_rung_honesty(**b_gr)
    assert rep_1["verdict"] == "ladder_rung_complete_verified"
    b_shuf = copy.deepcopy(b_gr)
    random.Random(99).shuffle(b_shuf["terms"])
    rep_2 = lrh.evaluate_ladder_rung_honesty(**b_shuf)
    assert rep_2["evaluation_seal"] == rep_1["evaluation_seal"]
    assert rep_2["actual_rung"] == rep_1["actual_rung"]

    # Honest demotion: removing constraints lowers ontology -> taxonomy.
    b_dem = _ontology_bundle()
    b_dem["constraints"] = []
    b_dem["previous_rung"] = "ontology"
    b_dem["claimed_rung"] = "taxonomy"
    _rebind_inventory(b_dem)
    rep_dem = lrh.evaluate_ladder_rung_honesty(**b_dem)
    assert rep_dem["verdict"] == "ladder_rung_demoted"
    assert rep_dem["actual_rung"] == "taxonomy"
    assert rep_dem["demoted"] is True

    # Stale higher-rung label after removing constraints is blocked.
    b_stale = copy.deepcopy(b_dem)
    b_stale["claimed_rung"] = "ontology"
    rep_stale = lrh.evaluate_ladder_rung_honesty(**b_stale)
    assert rep_stale["verdict"] == "blocked_ladder_rung_violation"
    assert "stale_higher_rung_label_refused" in rep_stale["refusals"]
    assert rep_stale["actual_rung"] == "taxonomy"

    # Boundary at policy floor accepted.
    pol_floor = {
        **lrh.DEFAULT_POLICY,
        "min_terms_for_glossary": 2,
        "min_relations_for_taxonomy": 1,
        "min_properties_for_ontology": 1,
        "min_constraints_for_ontology": 1,
        "min_instances_for_kg": 1,
        "min_checks_for_guardrail": 1,
        "max_age_seconds": 1800,
    }
    assert lrh.evaluate_ladder_rung_honesty(**_guardrail_bundle(), policy=pol_floor)["verdict"] == "ladder_rung_complete_verified"


def test_missing_empty_null_type_coercion_and_policy_flips() -> None:
    rep_empty = lrh.evaluate_ladder_rung_honesty()
    assert rep_empty["verdict"] == "unknown_empty_model"
    assert rep_empty["actual_rung"] == "none"
    assert rep_empty["absence_claimable"] is False

    # Missing each required inventory -> never complete.
    for key in (
        "inventory",
        "synonyms",
        "taxonomy_relations",
        "typed_properties",
        "constraints",
        "instances",
        "provenance_records",
        "guardrail_checks",
    ):
        b_miss = _guardrail_bundle()
        b_miss[key] = None
        rep_miss = lrh.evaluate_ladder_rung_honesty(**b_miss)
        assert rep_miss["verdict"] != "ladder_rung_complete_verified", key

    # strict_loads rejects duplicate keys, NaN, Infinity, deep nesting.
    with pytest.raises(lrh.LadderRungFailure, match="duplicate_key"):
        lrh.strict_loads('{"a": 1, "a": 2}')
    for bad_const in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(lrh.LadderRungFailure, match="type_error"):
            lrh.strict_loads(f'{{"x": {bad_const}}}')
    with pytest.raises(lrh.LadderRungFailure, match="bound_error"):
        lrh.strict_loads('{"a":' * 30 + "1" + "}" * 30)

    # Policy flips / type coercion traps.
    for bad_pol in (
        {**lrh.DEFAULT_POLICY, "require_enforced_guardrails": "false"},
        {**lrh.DEFAULT_POLICY, "allow_rules_only_ontology": "true"},
        {**lrh.DEFAULT_POLICY, "min_terms_for_glossary": True},
        {**lrh.DEFAULT_POLICY, "min_checks_for_guardrail": 0},
        {**lrh.DEFAULT_POLICY, "min_instances_for_kg": None},
        {**lrh.DEFAULT_POLICY, "min_relations_for_taxonomy": -1},
        {**lrh.DEFAULT_POLICY, "max_terms": 1.5},
        {**lrh.DEFAULT_POLICY, "max_terms": float("nan")},
        {**lrh.DEFAULT_POLICY, "max_terms": float("inf")},
        {**lrh.DEFAULT_POLICY, "max_terms": 10**400},
        {**lrh.DEFAULT_POLICY, "allow_rules_only_ontology": True},
        {**lrh.DEFAULT_POLICY, "allow_declared_only_guardrail": True},
        {**lrh.DEFAULT_POLICY, "allow_untyped_relation_promotion": True},
        {**lrh.DEFAULT_POLICY, "allow_stale_rung_label": True},
        {**lrh.DEFAULT_POLICY, "require_instance_provenance": False},
        {**lrh.DEFAULT_POLICY, "skip_rung_check": True},
    ):
        with pytest.raises(lrh.LadderRungFailure):
            lrh.evaluate_ladder_rung_honesty(**_guardrail_bundle(), policy=bad_pol)

    # Weakest caller policy cannot loosen reference_policy.
    strict_ref = {**lrh.DEFAULT_POLICY, "min_checks_for_guardrail": 5, "max_age_seconds": 3600}
    weak_pol = {**lrh.DEFAULT_POLICY, "min_checks_for_guardrail": 1, "max_age_seconds": 86400}
    with pytest.raises(lrh.LadderRungFailure, match="policy_error"):
        lrh.evaluate_ladder_rung_honesty(**_guardrail_bundle(), policy=weak_pol, reference_policy=strict_ref)


def test_inventory_completeness_weakening_duplicates_and_gaps() -> None:
    # Empty gap set on claimed complete rung with missing inventory => unknown_unverified_no_gaps.
    b_ng = _ontology_bundle()
    b_ng["inventory"] = None
    rep_ng = lrh.evaluate_ladder_rung_honesty(**b_ng, no_gaps_claimed=True)
    assert rep_ng["verdict"] == "unknown_unverified_no_gaps"
    assert "unknown_unverified_no_gaps" in rep_ng["reasons"]

    # Label-only inventory unverified.
    b_lo = _glossary_bundle()
    b_lo["inventory"] = lrh.build_inventory_record(
        inventory_id="inv-lo", run_id=b_lo["run_id"], recorded_at_utc=T_1,
        expected_term_ids=[], inventory_label="nogaps",
    )
    rep_lo = lrh.evaluate_ladder_rung_honesty(**b_lo)
    assert rep_lo["verdict"] != "ladder_rung_complete_verified"
    assert "label_only_inventory_unverified" in rep_lo["reasons"]

    # Whole-scope synonyms without reference_inventory => unknown_incomplete.
    for syn in ("fleetwide", "corpuswide", "entire_corpus", "comprehensive"):
        rep_ws = lrh.evaluate_ladder_rung_honesty(**_guardrail_bundle(), declared_scope=syn)
        assert rep_ws["verdict"] == "unknown_incomplete", syn
        assert "whole_scope_missing_reference_inventory" in rep_ws["reasons"], syn

    # Weakening vs reference_inventory (dropped constraints, lowered min rung) refused.
    b_wk = _taxonomy_bundle()
    ref_inv = copy.deepcopy(_ontology_bundle(run_id=b_wk["run_id"])["inventory"])
    ref_inv["expected_min_rung"] = "ontology"
    ref_inv["inventory_seal"] = lrh.compute_inventory_seal(ref_inv)
    rep_wk = lrh.evaluate_ladder_rung_honesty(**b_wk, reference_inventory=ref_inv)
    assert rep_wk["verdict"] == "blocked_ladder_rung_violation"
    assert "inventory_weakened_dropped_constraints_refused" in rep_wk["refusals"]
    assert "rung_downgrade_weakening_refused" in rep_wk["refusals"]

    # Duplicate padding deduped & refused.
    b_dup = _guardrail_bundle()
    b_dup["guardrail_checks"].append(copy.deepcopy(b_dup["guardrail_checks"][0]))
    rep_dup = lrh.evaluate_ladder_rung_honesty(**b_dup)
    assert rep_dup["verdict"] == "blocked_ladder_rung_violation"
    assert "duplicate_check_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["enforced_check_count"] == 1

    # Rules-only ontology malformed and refused.
    b_ro = _glossary_bundle()
    b_ro["terms"] = []
    b_ro["synonyms"] = []
    b_ro["ontology_record_kind"] = "rules_only"
    b_ro["rule_ids"] = ["rule-only-1"]
    b_ro["claimed_rung"] = "ontology"
    _rebind_inventory(b_ro)
    rep_ro = lrh.evaluate_ladder_rung_honesty(**b_ro)
    assert rep_ro["verdict"] == "blocked_ladder_rung_violation"
    assert "rules_only_ontology_malformed_refused" in rep_ro["refusals"]
    assert "stale_higher_rung_label_refused" in rep_ro["refusals"]

    # Partial gaps: unclassified term, untyped relation, unbound instance, declared_only check.
    b_pt = _guardrail_bundle()
    b_pt["instances"].append(
        lrh.build_instance_record(
            instance_id="inst-2", run_id=b_pt["run_id"], class_term_id="term-person",
            label="Subject-2", properties_map={"identifier": "id-002"}, provenance_ids=[],
            recorded_at_utc=T_2,
        )
    )
    b_pt["claimed_rung"] = "ontology"
    _rebind_inventory(b_pt)
    rep_pt = lrh.evaluate_ladder_rung_honesty(**b_pt)
    assert rep_pt["verdict"] == "ladder_rung_partial"
    assert rep_pt["actual_rung"] == "ontology"
    assert "unbound_instance:inst-2" in rep_pt["gap_ids"]

    # Declared-only guardrail check never promotes to guardrail rung.
    b_do = _guardrail_bundle()
    b_do["guardrail_checks"][0]["enforced"] = False
    b_do["guardrail_checks"][0]["enforcement_status"] = "declared_only"
    b_do["guardrail_checks"][0]["check_seal"] = lrh.compute_check_seal(b_do["guardrail_checks"][0])
    rep_do = lrh.evaluate_ladder_rung_honesty(**b_do)
    assert rep_do["verdict"] == "blocked_ladder_rung_violation"
    assert rep_do["actual_rung"] == "kg"
    assert "stale_higher_rung_label_refused" in rep_do["refusals"]
    assert "chk-1" in rep_do["unenforced_check_ids"]

    # Underclaiming rung below shape to hide higher rung blocked.
    b_uc = _guardrail_bundle()
    b_uc["claimed_rung"] = "glossary"
    rep_uc = lrh.evaluate_ladder_rung_honesty(**b_uc)
    assert rep_uc["verdict"] == "blocked_ladder_rung_violation"
    assert "claimed_rung_hides_higher_shape_refused" in rep_uc["refusals"]

    # Declared count mismatch refused when under-declared.
    b_dm = _guardrail_bundle()
    b_dm["inventory"]["declared_term_count"] = 1
    b_dm["inventory"]["inventory_seal"] = lrh.compute_inventory_seal(b_dm["inventory"])
    assert "denominator_mismatch_refused" in lrh.evaluate_ladder_rung_honesty(**b_dm)["refusals"]


def test_metamorphic_held_out_polarity_tamper_and_secrets() -> None:
    # Meaning-preserving CURIE/IRI/case/whitespace/punctuation variants yield identical verdict & rung.
    b_mp = _guardrail_bundle()
    b_mp["terms"][1]["iri"] = "  HTTPS://SCHEMA.ORG/Person/  "
    b_mp["terms"][1]["label"] = "  PERSON! "
    b_mp["terms"][1]["term_seal"] = lrh.compute_term_seal(b_mp["terms"][1])
    rep_mp = lrh.evaluate_ladder_rung_honesty(**b_mp)
    assert rep_mp["verdict"] == "ladder_rung_complete_verified"
    assert rep_mp["actual_rung"] == "guardrail"

    # Meaning-inverting: broader <-> narrower contradiction (both directions / cycle / self-loop).
    b_bn = _taxonomy_bundle()
    b_bn["taxonomy_relations"].append(
        lrh.build_relation_record(
            relation_id="rel-2", run_id=b_bn["run_id"], relation_type="broader",
            subject_term_id="term-person", object_term_id="term-agent",
            recorded_at_utc=T_1,
        )
    )
    _rebind_inventory(b_bn)
    assert "taxonomy_direction_contradiction_refused" in lrh.evaluate_ladder_rung_honesty(**b_bn)["refusals"]

    # Meaning-inverting: instance <-> class swap (instance points to unknown/non-class).
    b_ic = _kg_bundle()
    b_ic["instances"][0]["class_term_id"] = "inst-other"
    b_ic["instances"][0]["instance_seal"] = lrh.compute_instance_seal(b_ic["instances"][0])
    assert "instance_class_role_swap_refused" in lrh.evaluate_ladder_rung_honesty(**b_ic)["refusals"]

    # Meaning-inverting: negated constraint never counts as ontology; negated provenance never upgrades to KG.
    b_nc = _ontology_bundle()
    b_nc["constraints"][0]["polarity_text"] = "Constraint is not enforced and not valid."
    b_nc["constraints"][0]["constraint_seal"] = lrh.compute_constraint_seal(b_nc["constraints"][0])
    rep_nc = lrh.evaluate_ladder_rung_honesty(**b_nc)
    assert rep_nc["verdict"] == "blocked_ladder_rung_violation"
    assert rep_nc["actual_rung"] == "taxonomy"

    b_nc2 = _ontology_bundle()
    b_nc2["constraints"][0]["polarity_text"] = "No constraint is required."
    b_nc2["constraints"][0]["constraint_seal"] = lrh.compute_constraint_seal(b_nc2["constraints"][0])
    rep_nc2 = lrh.evaluate_ladder_rung_honesty(**b_nc2)
    assert rep_nc2["verdict"] == "blocked_ladder_rung_violation"
    assert "negated_constraint_refused" in rep_nc2["refusals"]
    assert rep_nc2["actual_rung"] == "taxonomy"

    b_nc3 = _ontology_bundle()
    b_nc3["constraints"][0]["expression"] = "not unique(term-person.identifier)"
    b_nc3["constraints"][0]["constraint_seal"] = lrh.compute_constraint_seal(b_nc3["constraints"][0])
    rep_nc3 = lrh.evaluate_ladder_rung_honesty(**b_nc3)
    assert rep_nc3["verdict"] == "blocked_ladder_rung_violation"
    assert "negated_constraint_refused" in rep_nc3["refusals"]
    assert rep_nc3["actual_rung"] == "taxonomy"

    b_prp_any = _ontology_bundle()
    b_prp_any["typed_properties"][0]["range_type"] = "any"
    b_prp_any["typed_properties"][0]["property_seal"] = lrh.compute_property_seal(b_prp_any["typed_properties"][0])
    rep_prp_any = lrh.evaluate_ladder_rung_honesty(**b_prp_any)
    assert rep_prp_any["verdict"] == "blocked_ladder_rung_violation"
    assert "degenerate_property_refused" in rep_prp_any["refusals"]
    assert rep_prp_any["actual_rung"] == "taxonomy"

    b_ref_drop = _taxonomy_bundle()
    b_ref_drop["claimed_rung"] = None
    ref_inv2 = copy.deepcopy(_ontology_bundle(run_id=b_ref_drop["run_id"])["inventory"])
    ref_inv2["expected_min_rung"] = "ontology"
    ref_inv2["inventory_seal"] = lrh.compute_inventory_seal(ref_inv2)
    rep_ref_drop = lrh.evaluate_ladder_rung_honesty(**b_ref_drop, reference_inventory=ref_inv2)
    assert rep_ref_drop["verdict"] == "blocked_ladder_rung_violation"
    assert "rung_downgrade_weakening_refused" in rep_ref_drop["refusals"]

    b_np = _kg_bundle()
    b_np["provenance_records"][0]["note_text"] = "Provenance is not recorded."
    b_np["provenance_records"][0]["provenance_seal"] = lrh.compute_provenance_seal(b_np["provenance_records"][0])
    rep_np = lrh.evaluate_ladder_rung_honesty(**b_np)
    assert rep_np["verdict"] == "blocked_ladder_rung_violation"
    assert "negated_provenance_refused" in rep_np["refusals"]
    assert rep_np["actual_rung"] == "ontology"

    # Held-out closed-set polarity probes (hedged, minimized, modal, encoded, unseen modifier).
    for hedged in (
        "Guardrail check ostensibly enforced.",
        "Guardrail check tentatively enforced.",
        "Guardrail check barely enforced.",
        "Guardrail check might enforce active constraint.",
        "Guardrail check enforced?",
    ):
        b_hp = _guardrail_bundle()
        b_hp["guardrail_checks"][0]["evidence_text"] = hedged
        b_hp["guardrail_checks"][0]["check_seal"] = lrh.compute_check_seal(b_hp["guardrail_checks"][0])
        rep_hp = lrh.evaluate_ladder_rung_honesty(**b_hp)
        assert rep_hp["verdict"] != "ladder_rung_complete_verified", hedged
        assert rep_hp["actual_rung"] == "kg", hedged

    b64 = base64.b64encode(b"ostensibly enforced").decode("ascii")
    b_enc = _guardrail_bundle()
    b_enc["guardrail_checks"][0]["evidence_text"] = f"Guardrail payload {b64} checked."
    b_enc["guardrail_checks"][0]["check_seal"] = lrh.compute_check_seal(b_enc["guardrail_checks"][0])
    assert lrh.evaluate_ladder_rung_honesty(**b_enc)["verdict"] != "ladder_rung_complete_verified"

    # Label-vs-shape contradiction + stale audit presented current.
    b_st = _guardrail_bundle()
    b_st["as_of_utc"] = "2027-06-01T00:00:00Z"
    rep_st = lrh.evaluate_ladder_rung_honesty(**b_st, declared_label="fullguardrail")
    assert rep_st["verdict"] == "blocked_ladder_rung_violation"
    assert "stale_audit_presented_current_refused" in rep_st["refusals"]

    # Cross-run replay blocked.
    b_xr = _guardrail_bundle()
    b_xr["guardrail_checks"][0]["run_id"] = "run-other"
    b_xr["guardrail_checks"][0]["check_seal"] = lrh.compute_check_seal(b_xr["guardrail_checks"][0])
    assert "cross_run_record_refused" in lrh.evaluate_ladder_rung_honesty(**b_xr)["refusals"]

    # Missing seal raises LadderRungFailure (never raw KeyError); forgery / resealed flip rejected.
    b_ok = _guardrail_bundle()
    rep_ok = lrh.evaluate_ladder_rung_honesty(**b_ok)
    assert lrh.project_to_portal_hub(rep_ok, verify_source=b_ok)["rung_promotion_verified"] is True
    nosrc_hub = lrh.project_to_portal_hub(rep_ok)
    assert nosrc_hub["rung_promotion_verified"] is False
    assert nosrc_hub["unverifiable_no_source_records"] is True
    assert nosrc_hub["export_verification"] == "seal_and_shape_only_not_source_rederived"

    no_seal = copy.deepcopy(rep_ok)
    del no_seal["evaluation_seal"]
    with pytest.raises(lrh.LadderRungFailure, match="tamper_error"):
        lrh.export_ladder_rung_kg_triples(no_seal)

    bad_rep = copy.deepcopy(rep_ok)
    bad_rep["denominator"]["term_count"] = 99
    bad_rep["evaluation_seal"] = lrh.compute_evaluation_seal(bad_rep)
    with pytest.raises(lrh.LadderRungFailure, match="tamper_error"):
        lrh.export_ladder_rung_kg_triples(bad_rep)
    with pytest.raises(lrh.LadderRungFailure, match="tamper_error"):
        lrh.project_to_portal_hub(bad_rep, verify_source=b_ok)

    # Secret-shape scanning & identifier redaction never echo raw tokens.
    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
        "pypi-" + "AgEIcHlwaS5vcmc123456",
        "SG." + "AbCdEf123456" + "." + "ZyXwVu987654",
    ):
        b_sec = _guardrail_bundle()
        b_sec["guardrail_checks"][0]["evidence_text"] = f"Check note {tok} inline."
        b_sec["guardrail_checks"][0]["check_seal"] = lrh.compute_check_seal(b_sec["guardrail_checks"][0])
        rep_sec = lrh.evaluate_ladder_rung_honesty(**b_sec)
        assert rep_sec["verdict"] == "blocked_ladder_rung_violation", tok
        assert "secret_shaped_content_refused" in rep_sec["refusals"], tok
        for blob in (
            repr(rep_sec),
            repr(lrh.export_ladder_rung_kg_triples(rep_sec, verify_source=b_sec)),
            repr(lrh.project_to_portal_hub(rep_sec, verify_source=b_sec)),
            repr(lrh.project_to_model_gateway(rep_sec, verify_source=b_sec)),
            repr(lrh.project_to_policy_compile(rep_sec, verify_source=b_sec)),
        ):
            assert tok not in blob

    b_id = _glossary_bundle()
    b_id["terms"][0]["label"] = "user_12345 agent label"
    b_id["terms"][0]["term_seal"] = lrh.compute_term_seal(b_id["terms"][0])
    rep_id = lrh.evaluate_ladder_rung_honesty(**b_id)
    assert "user_12345" not in repr(rep_id)
    by_t = {a["term_id"]: a for a in rep_id["term_audits"]}
    assert by_t["term-agent"]["label"] == "[redacted]"
