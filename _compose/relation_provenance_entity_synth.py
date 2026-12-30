"""Deterministic offline fixture generator for Onto #8 relation-as-entity provenance.

All labels are generic (Subject-1, Case-A, etc.) with zero subject names,
scores, secrets, or live network references.
"""

from __future__ import annotations

from typing import Any

from _compose import relation_provenance_entity as rpe

T_1 = "2026-12-29T18:45:00Z"
T_2 = "2026-12-29T18:50:00Z"
T_FROM = "2026-12-01T00:00:00Z"
T_TO = "2027-01-31T00:00:00Z"
AS_OF = "2026-12-29T19:00:00Z"


def _bind_inventory(case: dict[str, Any], *, functional_predicate_ids: list[str] | None = None) -> dict[str, Any]:
    aid = case["audit_id"]
    case["inventory"] = rpe.build_inventory_record(
        inventory_id="inv-1",
        audit_id=aid,
        recorded_at_utc=T_1,
        expected_edge_ids=[x["edge_id"] for x in case["edges"]],
        expected_term_ids=[x["term_id"] for x in case["terms"]],
        expected_source_ids=[x["source_id"] for x in case["sources"]],
        expected_agent_ids=[x["agent_id"] for x in case["agents"]],
        expected_activity_ids=[x["activity_id"] for x in case["activities"]],
        expected_provenance_ids=[x["provenance_id"] for x in case["provenance_records"]],
        expected_valid_time_ids=[x["valid_time_id"] for x in case["valid_times"]],
        expected_learned_time_ids=[x["learned_time_id"] for x in case["learned_times"]],
        expected_observed_edge_ids=[x["edge_id"] for x in case["edges"] if rpe.canonical_edge_kind(x["edge_kind"]) == "observed"],
        expected_derived_edge_ids=[x["edge_id"] for x in case["edges"] if rpe.canonical_edge_kind(x["edge_kind"]) == "derived"],
        expected_retraction_ids=[x["retraction_id"] for x in case["retractions"]],
        expected_conflict_ids=[x["conflict_id"] for x in case["temporal_conflicts"]],
        edge_kind_map={x["edge_id"]: x["edge_kind"] for x in case["edges"]},
        functional_predicate_ids=functional_predicate_ids,
    )
    return case


def _base_case(audit_id: str, surface: str = "portal_hub") -> dict[str, Any]:
    return {
        "audit_id": audit_id,
        "surface": surface,
        "ontology_record_kind": "ontology_data",
        "rule_ids": ["rule-1"],
        "terms": [
            rpe.build_term_record(term_id="Subject-1", audit_id=audit_id, role="subject", label="Subject entity", iri="urn:rpe:subject-1", recorded_at_utc=T_1),
            rpe.build_term_record(term_id="rel-links", audit_id=audit_id, role="predicate", label="Link relation", iri="urn:rpe:rel-links", functional=True, recorded_at_utc=T_1),
            rpe.build_term_record(term_id="rel-derived", audit_id=audit_id, role="predicate", label="Derived relation", iri="urn:rpe:rel-derived", functional=False, recorded_at_utc=T_1),
            rpe.build_term_record(term_id="Case-A", audit_id=audit_id, role="object", label="Target object", iri="urn:rpe:case-a", recorded_at_utc=T_1),
            rpe.build_term_record(term_id="Case-B", audit_id=audit_id, role="object", label="Alternate object", iri="urn:rpe:case-b", recorded_at_utc=T_1),
        ],
        "sources": [
            rpe.build_source_record(source_id="src-1", audit_id=audit_id, source_kind="primary_document", label="Primary document", locator="doc-ref-1", recorded_at_utc=T_1),
            rpe.build_source_record(source_id="src-inf", audit_id=audit_id, source_kind="inference_engine", label="Rule engine record", locator="rule-ref-1", recorded_at_utc=T_1),
        ],
        "agents": [
            rpe.build_agent_record(agent_id="agent-1", audit_id=audit_id, agent_kind="human_curator", label="Curator agent", recorded_at_utc=T_1),
            rpe.build_agent_record(agent_id="agent-rule-1", audit_id=audit_id, agent_kind="inference_rule_agent", label="Rule agent", recorded_at_utc=T_1),
        ],
        "activities": [
            rpe.build_activity_record(activity_id="act-1", audit_id=audit_id, activity_kind="curation", agent_id="agent-1", label="Curation activity", performed_at_utc=T_2),
            rpe.build_activity_record(activity_id="act-inf", audit_id=audit_id, activity_kind="inference_derivation", agent_id="agent-rule-1", label="Derivation activity", performed_at_utc=T_2),
        ],
        "provenance_records": [
            rpe.build_provenance_record(provenance_id="prv-1", audit_id=audit_id, edge_id="edg-1", source_id="src-1", agent_id="agent-1", activity_id="act-1", recorded_at_utc=T_2),
            rpe.build_provenance_record(provenance_id="prv-2", audit_id=audit_id, edge_id="edg-2", source_id="src-inf", agent_id="agent-rule-1", activity_id="act-inf", recorded_at_utc=T_2),
        ],
        "valid_times": [
            rpe.build_valid_time_record(valid_time_id="vt-1", audit_id=audit_id, edge_id="edg-1", validity_mode="bounded", valid_from_utc=T_FROM, valid_to_utc=T_TO, recorded_at_utc=T_2),
            rpe.build_valid_time_record(valid_time_id="vt-2", audit_id=audit_id, edge_id="edg-2", validity_mode="bounded", valid_from_utc=T_FROM, valid_to_utc=T_TO, recorded_at_utc=T_2),
        ],
        "learned_times": [
            rpe.build_learned_time_record(learned_time_id="lt-1", audit_id=audit_id, edge_id="edg-1", learned_at_utc=T_2, recorded_at_utc=T_2),
            rpe.build_learned_time_record(learned_time_id="lt-2", audit_id=audit_id, edge_id="edg-2", learned_at_utc=T_2, recorded_at_utc=T_2),
        ],
        "edges": [
            rpe.build_edge_record(
                edge_id="edg-1",
                audit_id=audit_id,
                subject_ref="Subject-1",
                predicate_ref="rel-links",
                object_ref="Case-A",
                edge_kind="observed",
                lifecycle_state="current",
                source_id="src-1",
                agent_id="agent-1",
                activity_id="act-1",
                provenance_id="prv-1",
                valid_time_id="vt-1",
                learned_time_id="lt-1",
                learned_at_utc=T_2,
                valid_from_utc=T_FROM,
                valid_to_utc=T_TO,
                validity_mode="bounded",
                claimed_provenanced=True,
                recorded_at_utc=T_2,
            ),
            rpe.build_edge_record(
                edge_id="edg-2",
                audit_id=audit_id,
                subject_ref="Subject-1",
                predicate_ref="rel-derived",
                object_ref="Case-A",
                edge_kind="derived",
                lifecycle_state="current",
                source_id="src-inf",
                agent_id="agent-rule-1",
                activity_id="act-inf",
                provenance_id="prv-2",
                valid_time_id="vt-2",
                learned_time_id="lt-2",
                learned_at_utc=T_2,
                valid_from_utc=T_FROM,
                valid_to_utc=T_TO,
                validity_mode="bounded",
                rule_id="rule-1",
                input_edge_ids=["edg-1"],
                claimed_provenanced=True,
                recorded_at_utc=T_2,
            ),
        ],
        "retractions": [],
        "temporal_conflicts": [],
        "declared_label": "Case-A",
    }


def make_relation_provenance_entity_manifest() -> dict[str, Any]:
    """Build deterministic 6-case offline manifest for Onto #8."""
    # Case A: honest complete provenanced (observed + derived with bound rule+inputs).
    c_a = _bind_inventory(_base_case("rpe-a-complete", "portal_hub"), functional_predicate_ids=["rel-links"])

    # Case B: honest partial missing provenance (edge missing source & provenance record).
    c_b = _base_case("rpe-b-partial-missing-provenance", "model_gateway")
    c_b["edges"][0]["source_id"] = None
    c_b["edges"][0]["provenance_id"] = None
    c_b["edges"][0]["claimed_provenanced"] = False
    c_b["edges"][0]["edge_seal"] = rpe.compute_edge_seal(c_b["edges"][0])
    c_b["provenance_records"] = [c_b["provenance_records"][1]]
    c_b["declared_label"] = "Case-B"
    _bind_inventory(c_b, functional_predicate_ids=["rel-links"])

    # Case C: honest unknown temporal validity.
    c_c = _base_case("rpe-c-unknown-temporal-validity", "portal_hub")
    c_c["edges"][0]["validity_mode"] = "explicit_unknown"
    c_c["edges"][0]["valid_from_utc"] = None
    c_c["edges"][0]["valid_to_utc"] = None
    c_c["edges"][0]["edge_seal"] = rpe.compute_edge_seal(c_c["edges"][0])
    c_c["valid_times"][0] = rpe.build_valid_time_record(
        valid_time_id="vt-1",
        audit_id="rpe-c-unknown-temporal-validity",
        edge_id="edg-1",
        validity_mode="explicit_unknown",
        recorded_at_utc=T_2,
    )
    c_c["declared_label"] = "Case-C"
    _bind_inventory(c_c, functional_predicate_ids=["rel-links"])

    # Case D: unknown unverified empty conflict set (no inventory).
    c_d = _base_case("rpe-d-unknown-no-conflicts", "policy_compile")
    c_d["inventory"] = None
    c_d["no_conflicts_claimed"] = True
    c_d["declared_label"] = "Case-D"

    # Case E: blocked missing retraction cascade + temporal conflict newest_auto_wins.
    c_e = _base_case("rpe-e-blocked-retraction-newest", "model_gateway")
    c_e["edges"][0]["lifecycle_state"] = "retracted"
    c_e["edges"][0]["edge_seal"] = rpe.compute_edge_seal(c_e["edges"][0])
    c_e["retractions"] = [
        rpe.build_retraction_record(
            retraction_id="ret-1",
            audit_id="rpe-e-blocked-retraction-newest",
            edge_id="edg-1",
            retracted_by_agent_id="agent-1",
            activity_id="act-1",
            reason_text="Primary edge retracted after review.",
            retracted_at_utc=T_2,
        )
    ]
    c_e["provenance_records"].append(
        rpe.build_provenance_record(provenance_id="prv-3", audit_id="rpe-e-blocked-retraction-newest", edge_id="edg-3", source_id="src-1", agent_id="agent-1", activity_id="act-1", recorded_at_utc=T_2)
    )
    c_e["valid_times"].append(
        rpe.build_valid_time_record(valid_time_id="vt-3", audit_id="rpe-e-blocked-retraction-newest", edge_id="edg-3", validity_mode="bounded", valid_from_utc=T_FROM, valid_to_utc=T_TO, recorded_at_utc=T_2)
    )
    c_e["learned_times"].append(
        rpe.build_learned_time_record(learned_time_id="lt-3", audit_id="rpe-e-blocked-retraction-newest", edge_id="edg-3", learned_at_utc=T_2, recorded_at_utc=T_2)
    )
    c_e["edges"].append(
        rpe.build_edge_record(
            edge_id="edg-3",
            audit_id="rpe-e-blocked-retraction-newest",
            subject_ref="Subject-1",
            predicate_ref="rel-links",
            object_ref="Case-B",
            edge_kind="observed",
            lifecycle_state="current",
            source_id="src-1",
            agent_id="agent-1",
            activity_id="act-1",
            provenance_id="prv-3",
            valid_time_id="vt-3",
            learned_time_id="lt-3",
            learned_at_utc=T_2,
            valid_from_utc=T_FROM,
            valid_to_utc=T_TO,
            validity_mode="bounded",
            claimed_provenanced=True,
            recorded_at_utc=T_2,
        )
    )
    c_e["temporal_conflicts"] = [
        rpe.build_temporal_conflict_record(
            conflict_id="cnf-1",
            audit_id="rpe-e-blocked-retraction-newest",
            edge_id_a="edg-1",
            edge_id_b="edg-3",
            predicate_ref="rel-links",
            overlap_from_utc=T_FROM,
            overlap_to_utc=T_TO,
            disposition="named_unresolved",
            newest_auto_wins=True,
            reason_text="Overlapping contradictory edge pair.",
            recorded_at_utc=T_2,
        )
    ]
    c_e["declared_label"] = "Case-E"
    _bind_inventory(c_e, functional_predicate_ids=["rel-links"])

    # Case F: blocked derived-as-observed + candidate-as-provenanced + rules-only malformed.
    c_f = _base_case("rpe-f-blocked-derived-observed-rules-only", "policy_compile")
    c_f["ontology_record_kind"] = "rules_only"
    c_f["edges"][1]["presented_as_observed"] = True
    c_f["edges"][1]["edge_seal"] = rpe.compute_edge_seal(c_f["edges"][1])
    c_f["edges"][0]["source_id"] = None
    c_f["edges"][0]["edge_kind"] = "candidate"
    c_f["edges"][0]["claimed_provenanced"] = True
    c_f["edges"][0]["edge_seal"] = rpe.compute_edge_seal(c_f["edges"][0])
    c_f["declared_label"] = "Case-F"
    _bind_inventory(c_f, functional_predicate_ids=["rel-links"])

    return {
        "schema": "portal_core.rpe_manifest/1",
        "case_id": "Case-RelationProvenanceEntity-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline generic-label fixture for Onto #8 relation-as-entity provenance (PROV-O shape, temporal validity, retraction cascades, temporal conflicts).",
        "cases": [c_a, c_b, c_c, c_d, c_e, c_f],
    }
