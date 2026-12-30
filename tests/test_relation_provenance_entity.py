"""Unit and adversarial negative-test suite for Onto #8 relation-as-entity provenance."""

from __future__ import annotations

import copy
import math

import pytest

from _compose import relation_provenance_entity as rpe

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
T_FROM = "2026-12-01T00:00:00Z"
T_TO = "2027-01-31T00:00:00Z"
AS_OF = "2026-12-29T12:30:00Z"


def _rebind_inventory(
    b: dict,
    *,
    expected_provenance_denominator: int | None = None,
    edge_kind_map: dict[str, str] | None = None,
    provenance_status_map: dict[str, str] | None = None,
    functional_predicate_ids: list[str] | None = None,
    inventory_label: str | None = None,
) -> None:
    aid = b["audit_id"]
    b["inventory"] = rpe.build_inventory_record(
        inventory_id="inv-1",
        audit_id=aid,
        recorded_at_utc=T_1,
        expected_edge_ids=[x["edge_id"] for x in b["edges"]],
        expected_term_ids=[x["term_id"] for x in b["terms"]],
        expected_source_ids=[x["source_id"] for x in b["sources"]],
        expected_agent_ids=[x["agent_id"] for x in b["agents"]],
        expected_activity_ids=[x["activity_id"] for x in b["activities"]],
        expected_provenance_ids=[x["provenance_id"] for x in b["provenance_records"]],
        expected_valid_time_ids=[x["valid_time_id"] for x in b["valid_times"]],
        expected_learned_time_ids=[x["learned_time_id"] for x in b["learned_times"]],
        expected_observed_edge_ids=[x["edge_id"] for x in b["edges"] if rpe.canonical_edge_kind(x["edge_kind"]) == "observed"],
        expected_derived_edge_ids=[x["edge_id"] for x in b["edges"] if rpe.canonical_edge_kind(x["edge_kind"]) == "derived"],
        expected_retraction_ids=[x["retraction_id"] for x in b["retractions"]],
        expected_conflict_ids=[x["conflict_id"] for x in b["temporal_conflicts"]],
        expected_provenance_denominator=expected_provenance_denominator,
        edge_kind_map=edge_kind_map if edge_kind_map is not None else {x["edge_id"]: x["edge_kind"] for x in b["edges"]},
        provenance_status_map=provenance_status_map,
        functional_predicate_ids=functional_predicate_ids,
        inventory_label=inventory_label,
    )


def _complete_bundle(audit_id: str = "rpe-case-a") -> dict:
    terms = [
        rpe.build_term_record(term_id="Subject-1", audit_id=audit_id, role="subject", label="Subject entity", iri="urn:rpe:subject-1", recorded_at_utc=T_1),
        rpe.build_term_record(term_id="rel-links", audit_id=audit_id, role="predicate", label="Link relation", iri="urn:rpe:rel-links", functional=True, recorded_at_utc=T_1),
        rpe.build_term_record(term_id="rel-derived", audit_id=audit_id, role="predicate", label="Derived relation", iri="urn:rpe:rel-derived", functional=False, recorded_at_utc=T_1),
        rpe.build_term_record(term_id="Case-A", audit_id=audit_id, role="object", label="Target object", iri="urn:rpe:case-a", recorded_at_utc=T_1),
        rpe.build_term_record(term_id="Case-B", audit_id=audit_id, role="object", label="Alternate object", iri="urn:rpe:case-b", recorded_at_utc=T_1),
    ]
    sources = [
        rpe.build_source_record(source_id="src-1", audit_id=audit_id, source_kind="primary_document", label="Primary document", locator="doc-ref-1", recorded_at_utc=T_1),
        rpe.build_source_record(source_id="src-inf", audit_id=audit_id, source_kind="inference_engine", label="Rule engine record", locator="rule-ref-1", recorded_at_utc=T_1),
    ]
    agents = [
        rpe.build_agent_record(agent_id="agent-1", audit_id=audit_id, agent_kind="human_curator", label="Curator agent", recorded_at_utc=T_1),
        rpe.build_agent_record(agent_id="agent-rule-1", audit_id=audit_id, agent_kind="inference_rule_agent", label="Rule agent", recorded_at_utc=T_1),
    ]
    activities = [
        rpe.build_activity_record(activity_id="act-1", audit_id=audit_id, activity_kind="curation", agent_id="agent-1", label="Curation activity", performed_at_utc=T_2),
        rpe.build_activity_record(activity_id="act-inf", audit_id=audit_id, activity_kind="inference_derivation", agent_id="agent-rule-1", label="Derivation activity", performed_at_utc=T_2),
    ]
    provenance_records = [
        rpe.build_provenance_record(provenance_id="prv-1", audit_id=audit_id, edge_id="edg-1", source_id="src-1", agent_id="agent-1", activity_id="act-1", recorded_at_utc=T_2),
        rpe.build_provenance_record(provenance_id="prv-2", audit_id=audit_id, edge_id="edg-2", source_id="src-inf", agent_id="agent-rule-1", activity_id="act-inf", recorded_at_utc=T_2),
    ]
    valid_times = [
        rpe.build_valid_time_record(valid_time_id="vt-1", audit_id=audit_id, edge_id="edg-1", validity_mode="bounded", valid_from_utc=T_FROM, valid_to_utc=T_TO, recorded_at_utc=T_2),
        rpe.build_valid_time_record(valid_time_id="vt-2", audit_id=audit_id, edge_id="edg-2", validity_mode="bounded", valid_from_utc=T_FROM, valid_to_utc=T_TO, recorded_at_utc=T_2),
    ]
    learned_times = [
        rpe.build_learned_time_record(learned_time_id="lt-1", audit_id=audit_id, edge_id="edg-1", learned_at_utc=T_2, recorded_at_utc=T_2),
        rpe.build_learned_time_record(learned_time_id="lt-2", audit_id=audit_id, edge_id="edg-2", learned_at_utc=T_2, recorded_at_utc=T_2),
    ]
    edges = [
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
    ]
    b = {
        "audit_id": audit_id,
        "ontology_record_kind": "ontology_data",
        "rule_ids": ["rule-1"],
        "terms": terms,
        "sources": sources,
        "agents": agents,
        "activities": activities,
        "provenance_records": provenance_records,
        "valid_times": valid_times,
        "learned_times": learned_times,
        "edges": edges,
        "retractions": [],
        "temporal_conflicts": [],
        "as_of_utc": AS_OF,
    }
    _rebind_inventory(b, functional_predicate_ids=["rel-links"])
    return b


def test_benign_complete_shuffle_floor_partial_and_unknown_validity() -> None:
    b = _complete_bundle()
    rep = rpe.evaluate_relation_provenance(**b, declared_label="Case-A")
    assert rep["verdict"] == "rpe_complete_provenanced"
    assert rep["absence_claimable"] is False
    assert rep["coverage_denominator"]["total_edges"] == 2
    assert rep["coverage_denominator"]["provenanced_edges"] == 2
    assert rep["edge_kind_counts"] == {"candidate": 0, "derived": 1, "observed": 1}

    # Shuffled input produces identical report and seal.
    b_shuf = copy.deepcopy(b)
    for k in ("terms", "sources", "agents", "activities", "provenance_records", "valid_times", "learned_times", "edges"):
        b_shuf[k].reverse()
    assert rpe.evaluate_relation_provenance(**b_shuf, declared_label="Case-A") == rep

    # Boundary values at floors accepted.
    b_fl = _complete_bundle()
    b_fl["as_of_utc"] = T_2
    pol_fl = {
        "schema": rpe.POLICY_SCHEMA,
        "min_edges": 1,
        "min_provenance_denominator": 1,
        "max_age_seconds": 300,
    }
    assert rpe.evaluate_relation_provenance(**b_fl, policy=pol_fl)["verdict"] == "rpe_complete_provenanced"

    # Honest partial missing-provenance demotes to partial/candidate, never complete.
    b_part = _complete_bundle("rpe-partial")
    b_part["edges"][0]["source_id"] = None
    b_part["edges"][0]["provenance_id"] = None
    b_part["edges"][0]["claimed_provenanced"] = False
    b_part["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_part["edges"][0])
    b_part["provenance_records"] = [b_part["provenance_records"][1]]
    _rebind_inventory(b_part, functional_predicate_ids=["rel-links"])
    r_part = rpe.evaluate_relation_provenance(**b_part)
    assert r_part["verdict"] == "rpe_partial_missing_provenance"
    assert "edg-1" in r_part["partial_edge_ids"]

    # Honest explicit_unknown temporal validity.
    b_tv = _complete_bundle("rpe-unknown-vt")
    b_tv["edges"][0]["validity_mode"] = "explicit_unknown"
    b_tv["edges"][0]["valid_from_utc"] = None
    b_tv["edges"][0]["valid_to_utc"] = None
    b_tv["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_tv["edges"][0])
    b_tv["valid_times"][0] = rpe.build_valid_time_record(
        valid_time_id="vt-1", audit_id="rpe-unknown-vt", edge_id="edg-1", validity_mode="explicit_unknown", recorded_at_utc=T_2
    )
    _rebind_inventory(b_tv, functional_predicate_ids=["rel-links"])
    r_tv = rpe.evaluate_relation_provenance(**b_tv)
    assert r_tv["verdict"] == "unknown_temporal_validity"
    assert r_tv["unknown_validity_edge_ids"] == ["edg-1"]


def test_derived_retraction_cascade_and_temporal_conflict_guards() -> None:
    # Derived edge presented as observed refused.
    b_do = _complete_bundle("rpe-der-obs")
    b_do["edges"][1]["presented_as_observed"] = True
    b_do["edges"][1]["edge_seal"] = rpe.compute_edge_seal(b_do["edges"][1])
    r_do = rpe.evaluate_relation_provenance(**b_do)
    assert r_do["verdict"] == "blocked_rpe_violation"
    assert "derived_presented_observed_refused" in r_do["refusals"]

    # Derived edge missing rule / inputs / cycle refused.
    b_nr = _complete_bundle("rpe-no-rule")
    b_nr["edges"][1]["rule_id"] = None
    b_nr["edges"][1]["edge_seal"] = rpe.compute_edge_seal(b_nr["edges"][1])
    assert "derived_edge_missing_rule_refused" in rpe.evaluate_relation_provenance(**b_nr)["refusals"]

    b_cyc = _complete_bundle("rpe-cycle")
    b_cyc["edges"][1]["input_edge_ids"] = ["edg-2"]
    b_cyc["edges"][1]["edge_seal"] = rpe.compute_edge_seal(b_cyc["edges"][1])
    assert "derived_cycle_refused" in rpe.evaluate_relation_provenance(**b_cyc)["refusals"]

    # Retraction must cascade to derived edges.
    b_rc = _complete_bundle("rpe-ret-miss")
    b_rc["edges"][0]["lifecycle_state"] = "retracted"
    b_rc["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_rc["edges"][0])
    b_rc["retractions"] = [
        rpe.build_retraction_record(
            retraction_id="ret-1",
            audit_id="rpe-ret-miss",
            edge_id="edg-1",
            retracted_by_agent_id="agent-1",
            activity_id="act-1",
            reason_text="Primary edge retracted after review.",
            retracted_at_utc=T_2,
        )
    ]
    _rebind_inventory(b_rc, functional_predicate_ids=["rel-links"])
    r_rc = rpe.evaluate_relation_provenance(**b_rc)
    assert r_rc["verdict"] == "blocked_rpe_violation"
    assert "retraction_cascade_missing_refused" in r_rc["refusals"]

    # Proper cascaded retraction completes cleanly with retracted edges recorded.
    b_rok = copy.deepcopy(b_rc)
    b_rok["edges"][1]["lifecycle_state"] = "retracted"
    b_rok["edges"][1]["edge_seal"] = rpe.compute_edge_seal(b_rok["edges"][1])
    b_rok["retractions"].append(
        rpe.build_retraction_record(
            retraction_id="ret-2",
            audit_id="rpe-ret-miss",
            edge_id="edg-2",
            retracted_by_agent_id="agent-1",
            activity_id="act-1",
            cascaded_from_edge_id="edg-1",
            reason_text="Derived edge retracted by cascade.",
            retracted_at_utc=T_2,
        )
    )
    _rebind_inventory(b_rok, functional_predicate_ids=["rel-links"])
    r_rok = rpe.evaluate_relation_provenance(**b_rok)
    assert r_rok["verdict"] == "rpe_complete_provenanced"
    assert r_rok["cascaded_retraction_edge_ids"] == ["edg-2"]

    # Overlapping contradictory edges unnamed refused; named newest_auto_wins refused; false resolved refused.
    b_cnf = _complete_bundle("rpe-cnf")
    b_cnf["provenance_records"].append(
        rpe.build_provenance_record(provenance_id="prv-3", audit_id="rpe-cnf", edge_id="edg-3", source_id="src-1", agent_id="agent-1", activity_id="act-1", recorded_at_utc=T_2)
    )
    b_cnf["valid_times"].append(
        rpe.build_valid_time_record(valid_time_id="vt-3", audit_id="rpe-cnf", edge_id="edg-3", validity_mode="bounded", valid_from_utc=T_FROM, valid_to_utc=T_TO, recorded_at_utc=T_2)
    )
    b_cnf["learned_times"].append(
        rpe.build_learned_time_record(learned_time_id="lt-3", audit_id="rpe-cnf", edge_id="edg-3", learned_at_utc=T_2, recorded_at_utc=T_2)
    )
    b_cnf["edges"].append(
        rpe.build_edge_record(
            edge_id="edg-3",
            audit_id="rpe-cnf",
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
    _rebind_inventory(b_cnf, functional_predicate_ids=["rel-links"])
    assert "unnamed_temporal_conflict_refused" in rpe.evaluate_relation_provenance(**b_cnf)["refusals"]

    b_nw = copy.deepcopy(b_cnf)
    b_nw["temporal_conflicts"] = [
        rpe.build_temporal_conflict_record(
            conflict_id="cnf-1",
            audit_id="rpe-cnf",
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
    _rebind_inventory(b_nw, functional_predicate_ids=["rel-links"])
    assert "newest_auto_wins_refused" in rpe.evaluate_relation_provenance(**b_nw)["refusals"]

    b_fr = copy.deepcopy(b_cnf)
    b_fr["temporal_conflicts"] = [
        rpe.build_temporal_conflict_record(
            conflict_id="cnf-1",
            audit_id="rpe-cnf",
            edge_id_a="edg-1",
            edge_id_b="edg-3",
            predicate_ref="rel-links",
            overlap_from_utc=T_FROM,
            overlap_to_utc=T_TO,
            disposition="resolved_retracted",
            reason_text="Marked resolved without retracting either edge.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_inventory(b_fr, functional_predicate_ids=["rel-links"])
    assert "false_conflict_resolution_refused" in rpe.evaluate_relation_provenance(**b_fr)["refusals"]


def test_negative_matrix_policy_coercion_weakening_labels_and_duplicates() -> None:
    # Missing / empty / null at every level.
    r_empty = rpe.evaluate_relation_provenance()
    assert r_empty["verdict"] != "rpe_complete_provenanced"
    assert r_empty["absence_claimable"] is False
    assert rpe.evaluate_relation_provenance(no_conflicts_claimed=True)["verdict"] == "unknown_unverified_empty_set"

    # Rules-only malformed.
    b_ro = _complete_bundle()
    b_ro["ontology_record_kind"] = "rules_only"
    assert "rules_only_ontology_malformed_refused" in rpe.evaluate_relation_provenance(**b_ro)["refusals"]

    # Type coercion & policy bounds.
    with pytest.raises(rpe.RelationProvenanceEntityFailure):
        rpe.evaluate_relation_provenance(**_complete_bundle(), no_conflicts_claimed="false")  # type: ignore[arg-type]
    for bad_pol in (
        {"unknown_key": True},
        {"allow_derived_as_observed": True},
        {"allow_candidate_as_provenanced": True},
        {"allow_newest_auto_wins": True},
        {"allow_retracted_as_current": True},
        {"require_full_prov_o": False},
        {"min_edges": True},
        {"min_edges": 0},
        {"min_edges": -1},
        {"min_edges": 10**400},
        {"max_edges": math.nan},
        {"max_age_seconds": math.inf},
        {"max_age_seconds": "60"},
    ):
        with pytest.raises(rpe.RelationProvenanceEntityFailure):
            rpe.evaluate_relation_provenance(**_complete_bundle(), policy=bad_pol)

    # Reference policy weakening refused.
    ref_pol = {**rpe.DEFAULT_POLICY, "min_edges": 3, "max_age_seconds": 3600}
    cur_pol = {**rpe.DEFAULT_POLICY, "min_edges": 1, "max_age_seconds": 7200}
    assert "policy_weakened_refused" in rpe.evaluate_relation_provenance(**_complete_bundle(), policy=cur_pol, reference_policy=ref_pol)["refusals"]

    # Inventory weakening: dropping edges/provenance, derived->observed, candidate->provenanced, shrunk denominator.
    b_wk = _complete_bundle()
    ref_inv = rpe.build_inventory_record(
        inventory_id="inv-1",
        audit_id=b_wk["audit_id"],
        recorded_at_utc=T_1,
        expected_edge_ids=["edg-1", "edg-2"],
        expected_provenance_ids=["prv-1", "prv-2"],
        expected_provenance_denominator=2,
        edge_kind_map={"edg-1": "observed", "edg-2": "derived"},
        provenance_status_map={"edg-1": "candidate"},
    )
    b_wk["inventory"] = rpe.build_inventory_record(
        inventory_id="inv-1",
        audit_id=b_wk["audit_id"],
        recorded_at_utc=T_1,
        expected_edge_ids=["edg-1"],
        expected_provenance_ids=["prv-1"],
        expected_provenance_denominator=1,
        edge_kind_map={"edg-1": "observed", "edg-2": "observed"},
        provenance_status_map={"edg-1": "provenanced"},
    )
    r_wk = rpe.evaluate_relation_provenance(**b_wk, reference_inventory=ref_inv)
    assert "inventory_weakened_dropped_edges_refused" in r_wk["refusals"]
    assert "inventory_weakened_dropped_provenance_refused" in r_wk["refusals"]
    assert "provenance_denominator_weakened_refused" in r_wk["refusals"]
    assert "derived_presented_observed_refused" in r_wk["refusals"]
    assert "candidate_claimed_provenanced_refused" in r_wk["refusals"]

    # Label trust & label-only inventory.
    b_lbl = _complete_bundle()
    b_lbl["edges"][0]["source_id"] = None
    b_lbl["edges"][0]["claimed_provenanced"] = False
    b_lbl["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_lbl["edges"][0])
    assert "favourable_label_contradicts_shape_refused" in rpe.evaluate_relation_provenance(**b_lbl, declared_label="AllEdgesProvenanced")["refusals"]

    inv_lo = rpe.build_inventory_record(inventory_id="inv-lo", audit_id="rpe-lo", recorded_at_utc=T_1, inventory_label="rpe_complete_provenanced")
    assert rpe.evaluate_relation_provenance(audit_id="rpe-lo", inventory=inv_lo, terms=[], sources=[], agents=[], activities=[], provenance_records=[], valid_times=[], learned_times=[], edges=[], retractions=[], temporal_conflicts=[])["verdict"] != "rpe_complete_provenanced"

    # Whole-graph subset claim refused.
    assert "subset_as_whole_graph_refused" in rpe.evaluate_relation_provenance(**b_lbl, declared_scope="WholeGraph")["refusals"]

    # Duplicate edge signature deduped & refused.
    b_dup = _complete_bundle()
    dup_e = copy.deepcopy(b_dup["edges"][0])
    dup_e["edge_id"] = "edg-dup"
    dup_e["edge_seal"] = rpe.compute_edge_seal(dup_e)
    b_dup["edges"].append(dup_e)
    r_dup = rpe.evaluate_relation_provenance(**b_dup)
    assert "duplicate_edge_refused" in r_dup["refusals"]
    assert r_dup["coverage_denominator"]["total_edges"] == 2


def test_metamorphic_polarity_tamper_seal_only_and_identifier_hygiene() -> None:
    # Meaning-preserving: alias spelling & case/IRI variant preserve verdict & counts.
    b_mp = _complete_bundle()
    b_mp["edges"][0]["edge_kind"] = "  asserted "
    b_mp["edges"][0]["lifecycle_state"] = "ACTIVE"
    b_mp["edges"][0]["subject_ref"] = "urn:rpe:subject-1"
    b_mp["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_mp["edges"][0])
    r_mp = rpe.evaluate_relation_provenance(**b_mp)
    assert r_mp["verdict"] == "rpe_complete_provenanced"
    assert r_mp["edge_kind_counts"] == {"candidate": 0, "derived": 1, "observed": 1}

    # Meaning-inverting: role swap source <-> agent, subject <-> object, valid <-> expired, derived -> observed.
    b_rs = _complete_bundle()
    b_rs["edges"][0]["agent_id"] = "src-1"
    b_rs["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_rs["edges"][0])
    assert "role_swap_refused" in rpe.evaluate_relation_provenance(**b_rs)["refusals"]

    b_so = _complete_bundle()
    b_so["edges"][0]["subject_ref"] = "Case-A"
    b_so["edges"][0]["object_ref"] = "Subject-1"
    b_so["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_so["edges"][0])
    assert "role_swap_refused" in rpe.evaluate_relation_provenance(**b_so)["refusals"]

    b_exp = _complete_bundle()
    b_exp["edges"][0]["validity_mode"] = "expired"
    b_exp["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_exp["edges"][0])
    b_exp["valid_times"][0] = rpe.build_valid_time_record(
        valid_time_id="vt-1", audit_id=b_exp["audit_id"], edge_id="edg-1", validity_mode="expired",
        valid_from_utc=T_FROM, valid_to_utc=T_TO, recorded_at_utc=T_2,
    )
    assert "expired_edge_marked_current_refused" in rpe.evaluate_relation_provenance(**b_exp)["refusals"]

    b_swap_k = _complete_bundle()
    b_swap_k["edges"][1]["edge_kind"] = "observed"
    b_swap_k["edges"][1]["edge_seal"] = rpe.compute_edge_seal(b_swap_k["edges"][1])
    assert "derived_presented_observed_refused" in rpe.evaluate_relation_provenance(**b_swap_k)["refusals"]

    # Held-out polarity probes (prefix, infix, appended hedges/minimizers never complete).
    for variant in (
        "Somewhat relation edge verified and bound to declared provenance.",
        "Relation edge nominally verified and bound to declared provenance.",
        "Relation edge verified and bound to declared provenance, hypothetically.",
        "Relation edge verified and bound to declared provenance. Subject to review.",
        "Relation edge verified and bound to declared provenance. Draft.",
        "Relation edge verified and bound to declared provenance. Unverified.",
        "Relation edge may be verified and bound to declared provenance.",
    ):
        bh = _complete_bundle()
        bh["edges"][0]["polarity_text"] = variant
        bh["edges"][0]["edge_seal"] = rpe.compute_edge_seal(bh["edges"][0])
        assert rpe.evaluate_relation_provenance(**bh)["verdict"] != "rpe_complete_provenanced", variant

    # Plain negated blocks.
    b_neg = _complete_bundle()
    b_neg["edges"][0]["polarity_text"] = "Do not verify this edge provenance."
    b_neg["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_neg["edges"][0])
    assert rpe.evaluate_relation_provenance(**b_neg)["verdict"] == "blocked_rpe_violation"

    # Seal verification, no-source seal-only override, flipped partial->complete raises.
    b_ok = _complete_bundle()
    rep_ok = rpe.evaluate_relation_provenance(**b_ok)
    assert rpe.export_rpe_kg_triples(rep_ok, verify_source=b_ok)["verification_mode"] == "source_rederived"
    assert rpe.project_to_portal_hub(rep_ok, verify_source=b_ok)["rpe_complete_provenanced"] is True

    kg_so = rpe.export_rpe_kg_triples(rep_ok)
    assert kg_so["verification_mode"] == "seal_only"
    assert kg_so["verdict"] == "unknown_unverified_seal_only"
    assert rpe.project_to_portal_hub(rep_ok)["rpe_complete_provenanced"] is False
    assert rpe.project_to_model_gateway(rep_ok)["allow_provenanced_use"] is False
    assert rpe.project_to_policy_compile(rep_ok)["compile_provenance_clean"] is False

    # Missing seal raises structured failure, never raw KeyError.
    no_seal = {k: v for k, v in rep_ok.items() if k != "report_seal"}
    with pytest.raises(rpe.RelationProvenanceEntityFailure, match="report_seal"):
        rpe.export_rpe_kg_triples(no_seal)

    # Re-sealed partial->complete flip rejected in both seal-only and source_rederived modes.
    b_part = _complete_bundle("rpe-flip")
    b_part["edges"][0]["source_id"] = None
    b_part["edges"][0]["provenance_id"] = None
    b_part["edges"][0]["claimed_provenanced"] = False
    b_part["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_part["edges"][0])
    b_part["provenance_records"] = [b_part["provenance_records"][1]]
    _rebind_inventory(b_part, functional_predicate_ids=["rel-links"])
    rep_part = rpe.evaluate_relation_provenance(**b_part)
    assert rpe.export_rpe_kg_triples(rep_part)["verdict"] == "rpe_partial_missing_provenance"

    flip = copy.deepcopy(rep_part)
    flip["verdict"] = "rpe_complete_provenanced"
    flip["report_seal"] = rpe.compute_report_seal(flip)
    for fn in (rpe.export_rpe_kg_triples, rpe.project_to_portal_hub, rpe.project_to_model_gateway, rpe.project_to_policy_compile):
        with pytest.raises(rpe.RelationProvenanceEntityFailure):
            fn(flip)
        with pytest.raises(rpe.RelationProvenanceEntityFailure):
            fn(flip, verify_source=b_part)

    # Cross-audit replay & stale record.
    b_xr = _complete_bundle()
    b_xr["edges"][0]["audit_id"] = "other-audit"
    b_xr["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_xr["edges"][0])
    assert "cross_audit_record_refused" in rpe.evaluate_relation_provenance(**b_xr)["refusals"]

    b_st = _complete_bundle()
    b_st["as_of_utc"] = "2027-01-10T00:00:00Z"
    assert rpe.evaluate_relation_provenance(**b_st)["verdict"] == "unknown_stale_audit"

    # Identifier & secret hygiene across every surface.
    for ident_lbl in (
        "[::1]", "::1", "fe80::1", "2001:db8::1", "[::1]:8080", "localhost:8080",
        "/home/alice/rpe.json", r"C:\Users\bob\rpe.json", "prod-web-01", "10.0.0.5", "a@b.example",
    ):
        bs = {**_complete_bundle(), "declared_label": ident_lbl}
        rs = rpe.evaluate_relation_provenance(**bs)
        assert rs["declared_label"] == "[redacted]", ident_lbl
        for blob in (
            repr(rs),
            repr(rpe.export_rpe_kg_triples(rs, verify_source=bs)),
            repr(rpe.project_to_portal_hub(rs, verify_source=bs)),
            repr(rpe.project_to_model_gateway(rs, verify_source=bs)),
            repr(rpe.project_to_policy_compile(rs, verify_source=bs)),
        ):
            assert ident_lbl not in blob, ident_lbl

    sec = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    b_sec = _complete_bundle()
    b_sec["edges"][0]["polarity_text"] = f"Note {sec} inline."
    b_sec["edges"][0]["edge_seal"] = rpe.compute_edge_seal(b_sec["edges"][0])
    r_sec = rpe.evaluate_relation_provenance(**b_sec)
    assert r_sec["verdict"] == "blocked_rpe_violation"
    assert "secret_shaped_content_refused" in r_sec["refusals"]
    assert sec not in repr(r_sec)
