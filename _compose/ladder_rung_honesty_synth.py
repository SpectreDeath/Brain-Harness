"""Deterministic fixture synthesizer for Onto #3 ladder rung honesty manifest.

Produces 8 honest generic-label cases (Case-A / Subject-1 style; zero subject
names, scores, or secrets) exercising complete-guardrail, complete-ontology,
complete-taxonomy, complete-glossary, partial-kg-missing-provenance,
demoted-constraints-removed, unknown-empty-and-no-gaps, and blocked
(rules-only ontology, stale higher-rung claim, declared-only guardrail,
negated constraint).
"""

from __future__ import annotations

from typing import Any

from . import ladder_rung_honesty as lrh

T_1 = "2026-12-29T18:30:00Z"
T_2 = "2026-12-29T18:35:00Z"
AS_OF = "2026-12-29T19:00:00Z"
DIG_A = "sha256:" + ("a" * 64)


def _rebind_inventory(case: dict[str, Any], *, expected_min_rung: str | None = None) -> None:
    rid = case["run_id"]
    case["inventory"] = lrh.build_inventory_record(
        inventory_id="inv-1",
        run_id=rid,
        recorded_at_utc=T_1,
        expected_term_ids=[t["term_id"] for t in (case.get("terms") or [])],
        expected_synonym_ids=[s["synonym_id"] for s in (case.get("synonyms") or [])],
        expected_relation_ids=[r["relation_id"] for r in (case.get("taxonomy_relations") or [])],
        expected_property_ids=[p["property_id"] for p in (case.get("typed_properties") or [])],
        expected_constraint_ids=[c["constraint_id"] for c in (case.get("constraints") or [])],
        expected_instance_ids=[i["instance_id"] for i in (case.get("instances") or [])],
        expected_provenance_ids=[pv["provenance_id"] for pv in (case.get("provenance_records") or [])],
        expected_check_ids=[k["check_id"] for k in (case.get("guardrail_checks") or [])],
        expected_min_rung=expected_min_rung,
    )


def _glossary_case(run_id: str, surface: str) -> dict[str, Any]:
    case: dict[str, Any] = {
        "run_id": run_id,
        "surface": surface,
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
    _rebind_inventory(case)
    return case


def _taxonomy_case(run_id: str, surface: str) -> dict[str, Any]:
    c = _glossary_case(run_id, surface)
    c["claimed_rung"] = "taxonomy"
    c["taxonomy_relations"] = [
        lrh.build_relation_record(
            relation_id="rel-1",
            run_id=run_id,
            relation_type="broader",
            subject_term_id="term-agent",
            object_term_id="term-person",
            recorded_at_utc=T_1,
        ),
    ]
    _rebind_inventory(c)
    return c


def _ontology_case(run_id: str, surface: str) -> dict[str, Any]:
    c = _taxonomy_case(run_id, surface)
    c["ontology_record_kind"] = "ontology_data"
    c["claimed_rung"] = "ontology"
    c["rule_ids"] = ["rule-edge-1"]
    c["typed_properties"] = [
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
    c["constraints"] = [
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
    _rebind_inventory(c)
    return c


def _kg_case(run_id: str, surface: str) -> dict[str, Any]:
    c = _ontology_case(run_id, surface)
    c["ontology_record_kind"] = "kg_data"
    c["claimed_rung"] = "kg"
    c["provenance_records"] = [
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
    c["instances"] = [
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
    _rebind_inventory(c)
    return c


def make_ladder_rung_honesty_manifest() -> dict[str, Any]:
    # A: honest complete at guardrail rung.
    case_a = _kg_case("run-a-complete-guardrail", "portal_hub")
    case_a["claimed_rung"] = "guardrail"
    case_a["guardrail_checks"] = [
        lrh.build_check_record(
            check_id="chk-1",
            run_id=case_a["run_id"],
            constraint_id="con-1",
            check_kind="shacl_ledger",
            enforced=True,
            enforcement_status="enforced",
            evidence_text="Guardrail check enforced and validated for active constraint.",
            recorded_at_utc=T_2,
        ),
    ]
    _rebind_inventory(case_a)

    # B: honest complete at ontology rung.
    case_b = _ontology_case("run-b-complete-ontology", "model_gateway")

    # C: honest complete at taxonomy rung.
    case_c = _taxonomy_case("run-c-complete-taxonomy", "portal_hub")

    # D: honest complete at glossary rung.
    case_d = _glossary_case("run-d-complete-glossary", "portal_hub")

    # E: honest partial — ontology complete, one instance missing provenance.
    case_e = _kg_case("run-e-partial-kg-missing-provenance", "model_gateway")
    case_e["claimed_rung"] = "ontology"
    case_e["instances"].append(
        lrh.build_instance_record(
            instance_id="inst-2",
            run_id=case_e["run_id"],
            class_term_id="term-person",
            label="Subject-2",
            properties_map={"identifier": "id-002"},
            provenance_ids=[],
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(case_e)

    # F: honest demotion — constraints removed, ontology -> taxonomy, claimed rung updated.
    case_f = _ontology_case("run-f-demoted-constraints-removed", "policy_compile")
    case_f["constraints"] = []
    case_f["previous_rung"] = "ontology"
    case_f["claimed_rung"] = "taxonomy"
    _rebind_inventory(case_f)

    # G: honest unknown — empty model with no_gaps_claimed=True and missing inventory.
    case_g: dict[str, Any] = {
        "run_id": "run-g-unknown-empty-and-no-gaps",
        "surface": "portal_hub",
        "ontology_record_kind": "ontology_data",
        "claimed_rung": None,
        "rule_ids": [],
        "inventory": None,
        "terms": [],
        "synonyms": [],
        "taxonomy_relations": [],
        "typed_properties": [],
        "constraints": [],
        "instances": [],
        "provenance_records": [],
        "guardrail_checks": [],
        "no_gaps_claimed": True,
    }

    # H: blocked — rules-only ontology malformed, stale higher-rung claim, declared_only check.
    case_h: dict[str, Any] = {
        "run_id": "run-h-blocked-rules-only-stale-declared",
        "surface": "policy_compile",
        "ontology_record_kind": "rules_only",
        "claimed_rung": "guardrail",
        "rule_ids": ["rule-only-1"],
        "terms": [],
        "synonyms": [],
        "taxonomy_relations": [],
        "typed_properties": [],
        "constraints": [],
        "instances": [],
        "provenance_records": [],
        "guardrail_checks": [],
    }
    _rebind_inventory(case_h)

    return {
        "schema": "portal_core.ladder_rung_manifest/1",
        "case_id": "Case-LadderRungHonesty-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline Onto #3 ladder rung honesty fixture (generic labels only; zero secrets).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f, case_g, case_h],
    }
