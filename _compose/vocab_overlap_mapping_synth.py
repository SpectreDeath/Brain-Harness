"""Deterministic fixture synthesizer for Onto #6 vocabulary overlap mapping honesty manifest.

Produces 6 honest generic-label cases (Case-A / Subject-1 style; zero subject names,
scores, or secrets) exercising complete SKOS-shape exact+broad mapping, partial unmapped,
unknown missing-evidence (embedding score-only candidate), unknown stale (version bump),
unknown empty no-gaps claim, and blocked label-only-exact + transitivity collapse + rules-only.
"""

from __future__ import annotations

from typing import Any

from . import vocab_overlap_mapping as vom

T_1 = "2026-12-29T18:30:00Z"
T_2 = "2026-12-29T18:35:00Z"
AS_OF = "2026-12-29T19:00:00Z"


def _rebind_inventory(case: dict[str, Any]) -> None:
    msid = case["mapping_set_id"]
    case["inventory"] = vom.build_inventory_record(
        inventory_id="inv-1",
        mapping_set_id=msid,
        recorded_at_utc=T_1,
        expected_source_term_ids=[t["term_id"] for t in case["source_terms"]],
        expected_target_term_ids=[t["term_id"] for t in case["target_terms"]],
        expected_source_vocab_ids=[v["vocab_id"] for v in case["source_vocabularies"]],
        expected_target_vocab_ids=[v["vocab_id"] for v in case["target_vocabularies"]],
        expected_mapping_ids=[m["mapping_id"] for m in case["mappings"]],
        expected_evidence_ids=[e["evidence_id"] for e in case["evidence_records"]],
        expected_provenance_ids=[p["provenance_id"] for p in case["provenance_records"]],
        expected_unmapped_ids=[u["unmapped_id"] for u in case["unmapped_terms"]],
        expected_unknown_ids=[k["unknown_id"] for k in case["unknown_terms"]],
        expected_stale_ids=[s["stale_id"] for s in case["stale_records"]],
        expected_cycle_ids=[c["cycle_id"] for c in case["cycle_records"]],
    )


def _complete_case(mapping_set_id: str, surface: str) -> dict[str, Any]:
    sv = vom.build_vocab_record(
        vocab_id="sv-domain-a",
        mapping_set_id=mapping_set_id,
        side="source",
        vocabulary="domain-a",
        namespace_iri="https://example.org/a/",
        version="1.0",
        term_ids=["st-person", "st-agent"],
        recorded_at_utc=T_1,
    )
    tv = vom.build_vocab_record(
        vocab_id="tv-schema",
        mapping_set_id=mapping_set_id,
        side="target",
        vocabulary="schema.org",
        namespace_iri="https://schema.org/",
        version="26.0",
        term_ids=["tt-person", "tt-thing"],
        recorded_at_utc=T_1,
    )
    src_terms = [
        vom.build_term_record(
            side="source",
            term_id="st-person",
            mapping_set_id=mapping_set_id,
            term="Person",
            iri="https://example.org/a/Person",
            vocab_id="sv-domain-a",
            vocabulary="domain-a",
            version="1.0",
            definition="A human individual represented in domain records.",
            recorded_at_utc=T_1,
        ),
        vom.build_term_record(
            side="source",
            term_id="st-agent",
            mapping_set_id=mapping_set_id,
            term="Agent",
            iri="https://example.org/a/Agent",
            vocab_id="sv-domain-a",
            vocabulary="domain-a",
            version="1.0",
            definition="An entity capable of performing bounded domain actions.",
            recorded_at_utc=T_1,
        ),
    ]
    tgt_terms = [
        vom.build_term_record(
            side="target",
            term_id="tt-person",
            mapping_set_id=mapping_set_id,
            term="Person",
            iri="https://schema.org/Person",
            vocab_id="tv-schema",
            vocabulary="schema.org",
            version="26.0",
            definition="A human individual represented in schema records.",
            recorded_at_utc=T_1,
        ),
        vom.build_term_record(
            side="target",
            term_id="tt-thing",
            mapping_set_id=mapping_set_id,
            term="Thing",
            iri="https://schema.org/Thing",
            vocab_id="tv-schema",
            vocabulary="schema.org",
            version="26.0",
            definition="A general entity covering domain objects.",
            recorded_at_utc=T_1,
        ),
    ]
    ev_recs = [
        vom.build_evidence_record(
            evidence_id="ev-1",
            mapping_set_id=mapping_set_id,
            mapping_id="map-1",
            source_term_id="st-person",
            target_term_id="tt-person",
            comparison_basis="definition_and_properties",
            definition_relation="equivalent",
            property_relation="identical",
            shared_properties=["prop-name", "prop-id"],
            comparison_summary="Definition and property comparison verified equivalent for exact mapping.",
            recorded_at_utc=T_2,
        ),
        vom.build_evidence_record(
            evidence_id="ev-2",
            mapping_set_id=mapping_set_id,
            mapping_id="map-2",
            source_term_id="st-agent",
            target_term_id="tt-thing",
            comparison_basis="definition_and_properties",
            definition_relation="source_narrower_than_target",
            property_relation="source_subset",
            shared_properties=["prop-id"],
            target_only_properties=["prop-url"],
            comparison_summary="Source concept is narrower than target concept for broad mapping.",
            recorded_at_utc=T_2,
        ),
    ]
    pr_recs = [
        vom.build_provenance_record(
            provenance_id="prv-1",
            mapping_set_id=mapping_set_id,
            mapping_id="map-1",
            recorded_by="Subject-1",
            source_span="page-1 span-a",
            recorded_at_utc=T_2,
        ),
        vom.build_provenance_record(
            provenance_id="prv-2",
            mapping_set_id=mapping_set_id,
            mapping_id="map-2",
            recorded_by="Subject-1",
            source_span="page-1 span-b",
            recorded_at_utc=T_2,
        ),
    ]
    mp_recs = [
        vom.build_mapping_record(
            mapping_id="map-1",
            mapping_set_id=mapping_set_id,
            source_term_id="st-person",
            target_term_id="tt-person",
            source_vocab_id="sv-domain-a",
            source_version="1.0",
            target_vocab_id="tv-schema",
            target_version="26.0",
            declared_kind="exact",
            declared_status="verified",
            evidence_id="ev-1",
            provenance_id="prv-1",
            label_similarity_score=0.98,
            recorded_at_utc=T_2,
        ),
        vom.build_mapping_record(
            mapping_id="map-2",
            mapping_set_id=mapping_set_id,
            source_term_id="st-agent",
            target_term_id="tt-thing",
            source_vocab_id="sv-domain-a",
            source_version="1.0",
            target_vocab_id="tv-schema",
            target_version="26.0",
            declared_kind="broad",
            declared_status="verified",
            evidence_id="ev-2",
            provenance_id="prv-2",
            label_similarity_score=0.41,
            recorded_at_utc=T_2,
        ),
    ]
    case: dict[str, Any] = {
        "mapping_set_id": mapping_set_id,
        "surface": surface,
        "ontology_record_kind": "ontology_data",
        "rule_ids": [],
        "source_terms": src_terms,
        "target_terms": tgt_terms,
        "source_vocabularies": [sv],
        "target_vocabularies": [tv],
        "mappings": mp_recs,
        "evidence_records": ev_recs,
        "provenance_records": pr_recs,
        "unmapped_terms": [],
        "unknown_terms": [],
        "stale_records": [],
        "cycle_records": [],
        "no_gaps_claimed": False,
    }
    _rebind_inventory(case)
    return case


def make_vocab_overlap_mapping_manifest() -> dict[str, Any]:
    # A: honest complete exact + broad mapping.
    case_a = _complete_case("vom-a-complete", "portal_hub")

    # B: honest partial — st-agent explicitly unmapped.
    case_b = _complete_case("vom-b-partial-unmapped", "portal_hub")
    case_b["mappings"] = [case_b["mappings"][0]]
    case_b["evidence_records"] = [case_b["evidence_records"][0]]
    case_b["provenance_records"] = [case_b["provenance_records"][0]]
    case_b["unmapped_terms"] = [
        vom.build_unmapped_record(
            unmapped_id="unm-1",
            mapping_set_id=case_b["mapping_set_id"],
            source_term_id="st-agent",
            reason_text="Unmapped term preserved for review pending target concept.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_inventory(case_b)

    # C: honest unknown — embedding score-only candidate, never exact.
    case_c = _complete_case("vom-c-unknown-score-only", "model_gateway")
    case_c["evidence_records"][1] = vom.build_evidence_record(
        evidence_id="ev-2",
        mapping_set_id=case_c["mapping_set_id"],
        mapping_id="map-2",
        source_term_id="st-agent",
        target_term_id="tt-thing",
        comparison_basis="embedding_only",
        definition_relation="insufficient",
        property_relation="insufficient",
        comparison_summary="Score comparison recorded for candidate mapping.",
        recorded_at_utc=T_2,
    )
    case_c["mappings"][1]["declared_kind"] = "close"
    case_c["mappings"][1]["declared_status"] = "candidate"
    case_c["mappings"][1]["label_similarity_score"] = 0.99
    case_c["mappings"][1]["mapping_seal"] = vom.compute_mapping_seal(case_c["mappings"][1])
    _rebind_inventory(case_c)

    # D: honest unknown — target vocabulary version bump invalidates mappings to stale.
    case_d = _complete_case("vom-d-unknown-stale-version", "model_gateway")
    case_d["target_vocabularies"][0]["version"] = "27.0"
    case_d["target_vocabularies"][0]["vocab_seal"] = vom.compute_vocab_seal(case_d["target_vocabularies"][0])
    for t in case_d["target_terms"]:
        t["version"] = "27.0"
        t["term_seal"] = vom.compute_term_seal(t)
    for m in case_d["mappings"]:
        m["declared_status"] = "stale"
        m["mapping_seal"] = vom.compute_mapping_seal(m)
    case_d["stale_records"] = [
        vom.build_stale_record(stale_id="stl-1", mapping_set_id=case_d["mapping_set_id"], mapping_id="map-1", stale_reason="target_version_bump", recorded_at_utc=T_2),
        vom.build_stale_record(stale_id="stl-2", mapping_set_id=case_d["mapping_set_id"], mapping_id="map-2", stale_reason="target_version_bump", recorded_at_utc=T_2),
    ]
    _rebind_inventory(case_d)

    # E: honest unknown — empty mapping set claiming no gaps without inventory.
    case_e: dict[str, Any] = {
        "mapping_set_id": "vom-e-unknown-no-gaps",
        "surface": "portal_hub",
        "ontology_record_kind": "ontology_data",
        "rule_ids": [],
        "inventory": None,
        "source_terms": [],
        "target_terms": [],
        "source_vocabularies": [],
        "target_vocabularies": [],
        "mappings": [],
        "evidence_records": [],
        "provenance_records": [],
        "unmapped_terms": [],
        "unknown_terms": [],
        "stale_records": [],
        "cycle_records": [],
        "no_gaps_claimed": True,
    }

    # F: blocked — rules-only ontology + label-only exact claim.
    case_f = _complete_case("vom-f-blocked-label-only-rules-only", "policy_compile")
    case_f["ontology_record_kind"] = "rules_only"
    case_f["evidence_records"][0] = vom.build_evidence_record(
        evidence_id="ev-1",
        mapping_set_id=case_f["mapping_set_id"],
        mapping_id="map-1",
        source_term_id="st-person",
        target_term_id="tt-person",
        comparison_basis="label_only",
        definition_relation="insufficient",
        property_relation="insufficient",
        comparison_summary="Label comparison recorded for candidate mapping.",
        recorded_at_utc=T_2,
    )
    _rebind_inventory(case_f)

    return {
        "schema": "portal_core.vom_manifest/1",
        "case_id": "Case-VocabOverlapMapping-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline Onto #6 vocabulary overlap mapping honesty fixture (generic labels only; zero secrets).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f],
    }
