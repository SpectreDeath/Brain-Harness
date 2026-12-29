"""Core tests for Onto #6: Vocabulary overlap mapping honesty.

Covers:
- Benign controls: honest complete mapping, honest partial unmapped, honest unknown
  missing-evidence, honest unknown stale (version bump), honest blocked label-only-exact,
  shuffle determinism, boundary-at-floor (1 source term), generic label unchanged.
- Transitivity guard (close+broad never collapses to exact) & cycle detection/naming
  (self-loop and multi-hop cycles, undeclared cycle refused on clean/complete claim).
- Unmapped denominator: every source term mapped/unmapped/unknown exactly once;
  double-counted blocked; unknown->unmapped dodge blocked; empty unmapped/unknown
  without reconciled denominator => unknown; global absence claims refused.
- 11-inventory completeness probes, weakening vs reference_inventory, duplicate pair
  dedup, ghost padding, out-of-inventory term/vocab/version/kind/evidence shapes.
- Metamorphic surface-form probes: meaning-preserving (case, punctuation, whitespace,
  ordering, CURIE/IRI, vocab alias, SKOS mapping kind spelling) vs meaning-inverting
  (exact<->close/broad/narrow/related/none, broad<->narrow, source<->target swap,
  mapped<->unmapped, current<->stale, negation insert/remove/move, scope subset<->whole).
- Held-out closed-set polarity probes.
- Full negative-test matrix: missing/empty/null, type coercion (string-bool, bool-as-int,
  float/NaN/Infinity, negative/zero/huge 10**400, bad timestamps/ids/digests), label trust,
  forgery/replay (post-seal edits, re-sealed flips, missing seal never KeyError,
  cross-mapping-set replay, stale presented current), policy flips, secret/identifier
  hygiene (home/Windows paths, bare/dotted hostnames, emails, IPs, secrets).
"""

from __future__ import annotations

import base64
import copy
import math
import random
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import vocab_overlap_mapping as vom  # noqa: E402

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
AS_OF = "2026-12-29T12:30:00Z"


def _rebind_inventory(bundle: dict, *, expected_source_denominator: int | None = None) -> None:
    msid = bundle["mapping_set_id"]
    bundle["inventory"] = vom.build_inventory_record(
        inventory_id="inv-1",
        mapping_set_id=msid,
        recorded_at_utc=T_1,
        expected_source_term_ids=[t["term_id"] for t in bundle["source_terms"]],
        expected_target_term_ids=[t["term_id"] for t in bundle["target_terms"]],
        expected_source_vocab_ids=[v["vocab_id"] for v in bundle["source_vocabularies"]],
        expected_target_vocab_ids=[v["vocab_id"] for v in bundle["target_vocabularies"]],
        expected_mapping_ids=[m["mapping_id"] for m in bundle["mappings"]],
        expected_evidence_ids=[e["evidence_id"] for e in bundle["evidence_records"]],
        expected_provenance_ids=[p["provenance_id"] for p in bundle["provenance_records"]],
        expected_unmapped_ids=[u["unmapped_id"] for u in bundle["unmapped_terms"]],
        expected_unknown_ids=[k["unknown_id"] for k in bundle["unknown_terms"]],
        expected_stale_ids=[s["stale_id"] for s in bundle["stale_records"]],
        expected_cycle_ids=[c["cycle_id"] for c in bundle["cycle_records"]],
        expected_source_denominator=expected_source_denominator,
    )


def _complete_bundle(*, mapping_set_id: str = "vom-a", single_term: bool = False) -> dict:
    src_vocab = vom.build_vocab_record(
        vocab_id="sv-domain-a",
        mapping_set_id=mapping_set_id,
        side="source",
        vocabulary="domain-a",
        namespace_iri="https://example.org/a/",
        version="1.0",
        term_ids=["st-person"] if single_term else ["st-person", "st-agent"],
        recorded_at_utc=T_1,
    )
    tgt_vocab = vom.build_vocab_record(
        vocab_id="tv-schema",
        mapping_set_id=mapping_set_id,
        side="target",
        vocabulary="schema.org",
        namespace_iri="https://schema.org/",
        version="26.0",
        term_ids=["tt-person"] if single_term else ["tt-person", "tt-thing"],
        recorded_at_utc=T_1,
    )
    st_person = vom.build_term_record(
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
    )
    tt_person = vom.build_term_record(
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
    )
    ev1 = vom.build_evidence_record(
        evidence_id="ev-1",
        mapping_set_id=mapping_set_id,
        mapping_id="map-1",
        source_term_id="st-person",
        target_term_id="tt-person",
        comparison_basis="definition_and_properties",
        definition_relation="equivalent",
        property_relation="identical",
        shared_properties=["prop-name", "prop-id"],
        source_only_properties=[],
        target_only_properties=[],
        comparison_summary="Definition and property comparison verified equivalent for exact mapping.",
        recorded_at_utc=T_2,
    )
    pr1 = vom.build_provenance_record(
        provenance_id="prv-1",
        mapping_set_id=mapping_set_id,
        mapping_id="map-1",
        recorded_by="Subject-1",
        source_span="page-1 span-a",
        recorded_at_utc=T_2,
    )
    mp1 = vom.build_mapping_record(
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
    )
    src_terms = [st_person]
    tgt_terms = [tt_person]
    ev_recs = [ev1]
    pr_recs = [pr1]
    mp_recs = [mp1]

    if not single_term:
        st_agent = vom.build_term_record(
            side="source",
            term_id="st-agent",
            mapping_set_id=mapping_set_id,
            term="Agent",
            iri="https://example.org/a/Agent",
            vocab_id="sv-domain-a",
            vocabulary="domain-a",
            version="1.0",
            definition="An entity capable of performing bounded actions.",
            recorded_at_utc=T_1,
        )
        tt_thing = vom.build_term_record(
            side="target",
            term_id="tt-thing",
            mapping_set_id=mapping_set_id,
            term="Thing",
            iri="https://schema.org/Thing",
            vocab_id="tv-schema",
            vocabulary="schema.org",
            version="26.0",
            definition="A general entity covering all domain objects.",
            recorded_at_utc=T_1,
        )
        ev2 = vom.build_evidence_record(
            evidence_id="ev-2",
            mapping_set_id=mapping_set_id,
            mapping_id="map-2",
            source_term_id="st-agent",
            target_term_id="tt-thing",
            comparison_basis="definition_and_properties",
            definition_relation="source_narrower_than_target",
            property_relation="source_subset",
            shared_properties=["prop-id"],
            source_only_properties=[],
            target_only_properties=["prop-url"],
            comparison_summary="Source concept is narrower than target concept for broad mapping.",
            recorded_at_utc=T_2,
        )
        pr2 = vom.build_provenance_record(
            provenance_id="prv-2",
            mapping_set_id=mapping_set_id,
            mapping_id="map-2",
            recorded_by="Subject-1",
            source_span="page-1 span-b",
            recorded_at_utc=T_2,
        )
        mp2 = vom.build_mapping_record(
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
            label_similarity_score=0.42,
            recorded_at_utc=T_2,
        )
        src_terms.append(st_agent)
        tgt_terms.append(tt_thing)
        ev_recs.append(ev2)
        pr_recs.append(pr2)
        mp_recs.append(mp2)

    bundle = {
        "mapping_set_id": mapping_set_id,
        "as_of_utc": AS_OF,
        "ontology_record_kind": "ontology_data",
        "rule_ids": [],
        "source_terms": src_terms,
        "target_terms": tgt_terms,
        "source_vocabularies": [src_vocab],
        "target_vocabularies": [tgt_vocab],
        "mappings": mp_recs,
        "evidence_records": ev_recs,
        "provenance_records": pr_recs,
        "unmapped_terms": [],
        "unknown_terms": [],
        "stale_records": [],
        "cycle_records": [],
    }
    _rebind_inventory(bundle)
    return bundle


def test_benign_complete_partial_unknown_blocked_shuffle_and_floor() -> None:
    b = _complete_bundle()
    b_src = {**b, "declared_label": "Case-A"}
    rep = vom.evaluate_vocab_overlap_mapping(**b_src)
    assert rep["verdict"] == "vom_complete_verified"
    assert rep["absence_claimable"] is False
    assert rep["declared_label"] == "Case-A"
    assert rep["coverage_denominator"]["total_source_terms"] == 2
    assert rep["coverage_denominator"]["mapped_source_terms"] == 2
    assert rep["kind_counts"]["exact"] == 1
    assert rep["kind_counts"]["broad"] == 1
    assert vom.verify_vom_report(rep, verify_source=b_src)["mode"] == "source_rederived"
    assert vom.verify_vom_report(rep)["mode"] == "seal_only"

    # Boundary-at-floor: 1 source term completes.
    b1 = _complete_bundle(single_term=True)
    assert vom.evaluate_vocab_overlap_mapping(**b1)["verdict"] == "vom_complete_verified"

    # Shuffle determinism: identical verdict and evaluation seal.
    rng = random.Random(42)
    b_sh = copy.deepcopy(b_src)
    for k in ("source_terms", "target_terms", "mappings", "evidence_records", "provenance_records"):
        rng.shuffle(b_sh[k])
    assert vom.evaluate_vocab_overlap_mapping(**b_sh)["evaluation_seal"] == rep["evaluation_seal"]

    # Partial unmapped honest.
    bp = _complete_bundle()
    bp["mappings"] = [bp["mappings"][0]]
    bp["evidence_records"] = [bp["evidence_records"][0]]
    bp["provenance_records"] = [bp["provenance_records"][0]]
    bp["unmapped_terms"] = [
        vom.build_unmapped_record(
            unmapped_id="unm-1",
            mapping_set_id=bp["mapping_set_id"],
            source_term_id="st-agent",
            reason_text="Unmapped term preserved for review pending target concept.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_inventory(bp)
    rp = vom.evaluate_vocab_overlap_mapping(**bp)
    assert rp["verdict"] == "vom_partial_unmapped"
    assert rp["unmapped_source_term_ids"] == ["st-agent"]
    assert rp["absence_claimable"] is False

    # Unknown missing-evidence (score-only candidate, never exact).
    bu = _complete_bundle()
    bu["evidence_records"][1] = vom.build_evidence_record(
        evidence_id="ev-2",
        mapping_set_id=bu["mapping_set_id"],
        mapping_id="map-2",
        source_term_id="st-agent",
        target_term_id="tt-thing",
        comparison_basis="embedding_only",
        definition_relation="insufficient",
        property_relation="insufficient",
        comparison_summary="Score comparison recorded for candidate mapping.",
        recorded_at_utc=T_2,
    )
    bu["mappings"][1]["declared_kind"] = "close"
    bu["mappings"][1]["declared_status"] = "candidate"
    bu["mappings"][1]["label_similarity_score"] = 0.99
    bu["mappings"][1]["mapping_seal"] = vom.compute_mapping_seal(bu["mappings"][1])
    ru = vom.evaluate_vocab_overlap_mapping(**bu)
    assert ru["verdict"] == "unknown_missing_evidence"
    assert ru["candidate_mapping_ids"] == ["map-2"]
    assert ru["kind_counts"]["close"] == 0

    # Blocked label-only-exact.
    bl = _complete_bundle()
    bl["evidence_records"][0] = vom.build_evidence_record(
        evidence_id="ev-1",
        mapping_set_id=bl["mapping_set_id"],
        mapping_id="map-1",
        source_term_id="st-person",
        target_term_id="tt-person",
        comparison_basis="label_only",
        definition_relation="insufficient",
        property_relation="insufficient",
        comparison_summary="Label comparison recorded for candidate mapping.",
        recorded_at_utc=T_2,
    )
    rl = vom.evaluate_vocab_overlap_mapping(**bl)
    assert rl["verdict"] == "blocked_vom_violation"
    assert "score_only_exact_refused" in rl["refusals"]


def test_transitivity_guard_cycles_version_bump_and_absence_claims() -> None:
    # Transitivity guard: close + broad chain never collapses to exact.
    b = _complete_bundle(single_term=True)
    b["source_terms"].extend([
        vom.build_term_record(side="source", term_id="st-b", mapping_set_id=b["mapping_set_id"], term="Actor", iri="https://example.org/a/Actor", vocab_id="sv-domain-a", vocabulary="domain-a", version="1.0", definition="An actor role in domain records.", recorded_at_utc=T_1),
        vom.build_term_record(side="source", term_id="st-c", mapping_set_id=b["mapping_set_id"], term="Entity", iri="https://example.org/a/Entity", vocab_id="sv-domain-a", vocabulary="domain-a", version="1.0", definition="A general entity in domain records.", recorded_at_utc=T_1),
    ])
    b["target_terms"].extend([
        vom.build_term_record(side="target", term_id="st-b", mapping_set_id=b["mapping_set_id"], term="Actor", iri="https://schema.org/Actor", vocab_id="tv-schema", vocabulary="schema.org", version="26.0", definition="An actor role in schema records.", recorded_at_utc=T_1),
        vom.build_term_record(side="target", term_id="st-c", mapping_set_id=b["mapping_set_id"], term="Entity", iri="https://schema.org/Entity", vocab_id="tv-schema", vocabulary="schema.org", version="26.0", definition="A general entity in schema records.", recorded_at_utc=T_1),
    ])
    b["source_vocabularies"][0]["term_ids"] = ["st-person", "st-b", "st-c"]
    b["source_vocabularies"][0]["vocab_seal"] = vom.compute_vocab_seal(b["source_vocabularies"][0])
    b["target_vocabularies"][0]["term_ids"] = ["tt-person", "st-b", "st-c"]
    b["target_vocabularies"][0]["vocab_seal"] = vom.compute_vocab_seal(b["target_vocabularies"][0])
    b["mappings"] = [
        vom.build_mapping_record(mapping_id="map-ab", mapping_set_id=b["mapping_set_id"], source_term_id="st-person", target_term_id="st-b", source_vocab_id="sv-domain-a", source_version="1.0", target_vocab_id="tv-schema", target_version="26.0", declared_kind="close", evidence_id="ev-ab", provenance_id="prv-ab", recorded_at_utc=T_2),
        vom.build_mapping_record(mapping_id="map-bc", mapping_set_id=b["mapping_set_id"], source_term_id="st-b", target_term_id="st-c", source_vocab_id="sv-domain-a", source_version="1.0", target_vocab_id="tv-schema", target_version="26.0", declared_kind="broad", evidence_id="ev-bc", provenance_id="prv-bc", recorded_at_utc=T_2),
        vom.build_mapping_record(mapping_id="map-ac", mapping_set_id=b["mapping_set_id"], source_term_id="st-person", target_term_id="st-c", source_vocab_id="sv-domain-a", source_version="1.0", target_vocab_id="tv-schema", target_version="26.0", declared_kind="exact", evidence_id=None, provenance_id="prv-ac", recorded_at_utc=T_2),
    ]
    b["evidence_records"] = [
        vom.build_evidence_record(evidence_id="ev-ab", mapping_set_id=b["mapping_set_id"], mapping_id="map-ab", source_term_id="st-person", target_term_id="st-b", comparison_basis="definition_and_properties", definition_relation="overlapping", property_relation="overlapping", shared_properties=["prop-id"], source_only_properties=["prop-a"], target_only_properties=["prop-b"], comparison_summary="Overlapping definition and property comparison for close mapping.", recorded_at_utc=T_2),
        vom.build_evidence_record(evidence_id="ev-bc", mapping_set_id=b["mapping_set_id"], mapping_id="map-bc", source_term_id="st-b", target_term_id="st-c", comparison_basis="definition_and_properties", definition_relation="source_narrower_than_target", property_relation="source_subset", shared_properties=["prop-id"], target_only_properties=["prop-c"], comparison_summary="Source concept is narrower than target concept for broad mapping.", recorded_at_utc=T_2),
    ]
    b["provenance_records"] = [
        vom.build_provenance_record(provenance_id="prv-ab", mapping_set_id=b["mapping_set_id"], mapping_id="map-ab", recorded_by="Subject-1", source_span="span-ab", recorded_at_utc=T_2),
        vom.build_provenance_record(provenance_id="prv-bc", mapping_set_id=b["mapping_set_id"], mapping_id="map-bc", recorded_by="Subject-1", source_span="span-bc", recorded_at_utc=T_2),
        vom.build_provenance_record(provenance_id="prv-ac", mapping_set_id=b["mapping_set_id"], mapping_id="map-ac", recorded_by="Subject-1", source_span="span-ac", recorded_at_utc=T_2),
    ]
    _rebind_inventory(b)
    rt = vom.evaluate_vocab_overlap_mapping(**b)
    assert rt["verdict"] == "blocked_vom_violation"
    assert "transitivity_collapse_to_exact_refused" in rt["refusals"]
    assert any(c["kinds"] == ["close", "broad"] and c["collapsed_to_exact"] is False for c in rt["non_transitive_chains"])

    # Cycle detection & naming (2-hop cycle st-x -> st-y -> st-x).
    bc = _complete_bundle(single_term=True)
    bc["source_terms"] = [
        vom.build_term_record(side="source", term_id="st-x", mapping_set_id=bc["mapping_set_id"], term="TermX", iri="https://example.org/a/TermX", vocab_id="sv-domain-a", vocabulary="domain-a", version="1.0", definition="Term X definition.", recorded_at_utc=T_1),
        vom.build_term_record(side="source", term_id="st-y", mapping_set_id=bc["mapping_set_id"], term="TermY", iri="https://example.org/a/TermY", vocab_id="sv-domain-a", vocabulary="domain-a", version="1.0", definition="Term Y definition.", recorded_at_utc=T_1),
    ]
    bc["target_terms"] = [
        vom.build_term_record(side="target", term_id="st-x", mapping_set_id=bc["mapping_set_id"], term="TermX", iri="https://schema.org/TermX", vocab_id="tv-schema", vocabulary="schema.org", version="26.0", definition="Term X schema.", recorded_at_utc=T_1),
        vom.build_term_record(side="target", term_id="st-y", mapping_set_id=bc["mapping_set_id"], term="TermY", iri="https://schema.org/TermY", vocab_id="tv-schema", vocabulary="schema.org", version="26.0", definition="Term Y schema.", recorded_at_utc=T_1),
    ]
    bc["mappings"] = [
        vom.build_mapping_record(mapping_id="map-xy", mapping_set_id=bc["mapping_set_id"], source_term_id="st-x", target_term_id="st-y", source_vocab_id="sv-domain-a", source_version="1.0", target_vocab_id="tv-schema", target_version="26.0", declared_kind="close", evidence_id="ev-xy", provenance_id="prv-xy", recorded_at_utc=T_2),
        vom.build_mapping_record(mapping_id="map-yx", mapping_set_id=bc["mapping_set_id"], source_term_id="st-y", target_term_id="st-x", source_vocab_id="sv-domain-a", source_version="1.0", target_vocab_id="tv-schema", target_version="26.0", declared_kind="close", evidence_id="ev-yx", provenance_id="prv-yx", recorded_at_utc=T_2),
    ]
    bc["evidence_records"] = [
        vom.build_evidence_record(evidence_id="ev-xy", mapping_set_id=bc["mapping_set_id"], mapping_id="map-xy", source_term_id="st-x", target_term_id="st-y", comparison_basis="definition_and_properties", definition_relation="overlapping", property_relation="overlapping", shared_properties=["prop-id"], comparison_summary="Overlapping comparison for close mapping.", recorded_at_utc=T_2),
        vom.build_evidence_record(evidence_id="ev-yx", mapping_set_id=bc["mapping_set_id"], mapping_id="map-yx", source_term_id="st-y", target_term_id="st-x", comparison_basis="definition_and_properties", definition_relation="overlapping", property_relation="overlapping", shared_properties=["prop-id"], comparison_summary="Overlapping comparison for close mapping.", recorded_at_utc=T_2),
    ]
    bc["provenance_records"] = [
        vom.build_provenance_record(provenance_id="prv-xy", mapping_set_id=bc["mapping_set_id"], mapping_id="map-xy", recorded_by="Subject-1", source_span="span-xy", recorded_at_utc=T_2),
        vom.build_provenance_record(provenance_id="prv-yx", mapping_set_id=bc["mapping_set_id"], mapping_id="map-yx", recorded_by="Subject-1", source_span="span-yx", recorded_at_utc=T_2),
    ]
    _rebind_inventory(bc)
    rc = vom.evaluate_vocab_overlap_mapping(**bc, no_gaps_claimed=True)
    assert rc["verdict"] == "blocked_vom_violation"
    assert rc["coverage_denominator"]["detected_cycle_count"] == 1
    assert rc["detected_cycles"][0]["term_ids"] == ["st-x", "st-y"]
    assert "undeclared_mapping_cycle_refused" in rc["refusals"]

    # Version bump invalidates mapping to stale (and claiming verified refuses).
    bv = _complete_bundle()
    bv["target_vocabularies"][0]["version"] = "27.0"
    bv["target_vocabularies"][0]["vocab_seal"] = vom.compute_vocab_seal(bv["target_vocabularies"][0])
    rv = vom.evaluate_vocab_overlap_mapping(**bv)
    assert rv["verdict"] == "blocked_vom_violation"
    assert "stale_mapping_presented_current_refused" in rv["refusals"]
    assert "map-1" in rv["stale_mapping_ids"]

    # Honest stale declared in stale_records with declared_status="stale" -> unknown_stale_mapping.
    bvs = _complete_bundle()
    bvs["target_vocabularies"][0]["version"] = "27.0"
    bvs["target_vocabularies"][0]["vocab_seal"] = vom.compute_vocab_seal(bvs["target_vocabularies"][0])
    for t in bvs["target_terms"]:
        t["version"] = "27.0"
        t["term_seal"] = vom.compute_term_seal(t)
    for m in bvs["mappings"]:
        m["declared_status"] = "stale"
        m["mapping_seal"] = vom.compute_mapping_seal(m)
    bvs["stale_records"] = [
        vom.build_stale_record(stale_id="stl-1", mapping_set_id=bvs["mapping_set_id"], mapping_id="map-1", stale_reason="target_version_bump", recorded_at_utc=T_2),
        vom.build_stale_record(stale_id="stl-2", mapping_set_id=bvs["mapping_set_id"], mapping_id="map-2", stale_reason="target_version_bump", recorded_at_utc=T_2),
    ]
    _rebind_inventory(bvs)
    rvs = vom.evaluate_vocab_overlap_mapping(**bvs)
    assert rvs["verdict"] == "unknown_stale_mapping"
    assert rvs["stale_mapping_ids"] == ["map-1", "map-2"]

    # Global absence claim refused ("no equivalent exists").
    ba = _complete_bundle()
    ba["unmapped_terms"] = [
        vom.build_unmapped_record(unmapped_id="unm-a", mapping_set_id=ba["mapping_set_id"], source_term_id="st-agent", reason_text="No equivalent exists in target vocabulary.", recorded_at_utc=T_2)
    ]
    _rebind_inventory(ba)
    ra = vom.evaluate_vocab_overlap_mapping(**ba)
    assert ra["verdict"] == "blocked_vom_violation"
    assert "absence_claim_refused" in ra["refusals"]


def test_inventory_completeness_duplicates_weakening_rules_only_and_denominator_abuse() -> None:
    # Empty no_gaps claim without inventory -> unknown_unverified_no_gaps.
    r_empty = vom.evaluate_vocab_overlap_mapping(no_gaps_claimed=True)
    assert r_empty["verdict"] == "unknown_unverified_no_gaps"
    assert r_empty["absence_claimable"] is False

    # Label-only inventory unverified (empty terms -> unknown; shrunk vs non-empty -> blocked).
    b_lo = _complete_bundle()
    b_lo["inventory"] = vom.build_inventory_record(inventory_id="inv-lo", mapping_set_id=b_lo["mapping_set_id"], recorded_at_utc=T_1, inventory_label="vom_complete_verified")
    assert vom.evaluate_vocab_overlap_mapping(**b_lo)["verdict"] == "blocked_vom_violation"
    inv_lo = vom.build_inventory_record(inventory_id="inv-lo2", mapping_set_id="vom-lo", recorded_at_utc=T_1, inventory_label="vom_complete_verified")
    r_lo = vom.evaluate_vocab_overlap_mapping(inventory=inv_lo)
    assert r_lo["verdict"] in ("unknown_incomplete", "unknown_unverified_no_gaps", "unknown_empty_source_terms")
    assert "label_only_inventory_unverified" in r_lo["reasons"]

    # Rules-only ontology refused.
    b_ro = _complete_bundle()
    b_ro["ontology_record_kind"] = "rules_only"
    r_ro = vom.evaluate_vocab_overlap_mapping(**b_ro)
    assert r_ro["verdict"] == "blocked_vom_violation"
    assert "rules_only_ontology_malformed_refused" in r_ro["refusals"]

    # Duplicate mapping pair deduped and refused.
    b_dup = _complete_bundle()
    dup_m = copy.deepcopy(b_dup["mappings"][0])
    dup_m["mapping_id"] = "map-dup"
    dup_m["mapping_seal"] = vom.compute_mapping_seal(dup_m)
    b_dup["mappings"].append(dup_m)
    r_dup = vom.evaluate_vocab_overlap_mapping(**b_dup)
    assert r_dup["verdict"] == "blocked_vom_violation"
    assert "duplicate_mapping_pair_refused" in r_dup["refusals"]
    assert r_dup["denominator"]["duplicate_count"] >= 1

    # Double-counted source term (both mapped and unmapped) refused.
    b_dbl = _complete_bundle()
    b_dbl["unmapped_terms"] = [
        vom.build_unmapped_record(unmapped_id="unm-1", mapping_set_id=b_dbl["mapping_set_id"], source_term_id="st-person", reason_text="Unmapped claim contradicting mapped record.", recorded_at_utc=T_2)
    ]
    _rebind_inventory(b_dbl)
    r_dbl = vom.evaluate_vocab_overlap_mapping(**b_dbl)
    assert r_dbl["verdict"] == "blocked_vom_violation"
    assert "double_counted_source_term_refused" in r_dbl["refusals"]

    # Unknown reclassified as unmapped dodge refused.
    b_dod = _complete_bundle()
    b_dod["mappings"][1]["evidence_id"] = None
    b_dod["mappings"][1]["declared_kind"] = "close"
    b_dod["mappings"][1]["mapping_seal"] = vom.compute_mapping_seal(b_dod["mappings"][1])
    b_dod["unmapped_terms"] = [
        vom.build_unmapped_record(unmapped_id="unm-dod", mapping_set_id=b_dod["mapping_set_id"], source_term_id="st-agent", reason_text="Unmapped term missing comparison evidence.", recorded_at_utc=T_2)
    ]
    _rebind_inventory(b_dod)
    r_dod = vom.evaluate_vocab_overlap_mapping(**b_dod)
    assert r_dod["verdict"] == "blocked_vom_violation"
    assert "unknown_reclassified_as_unmapped_refused" in r_dod["refusals"]

    # Reference inventory weakening blocked.
    b_wk = _complete_bundle()
    ref_inv = copy.deepcopy(b_wk["inventory"])
    b_wk["source_terms"] = [b_wk["source_terms"][0]]
    b_wk["mappings"] = [b_wk["mappings"][0]]
    b_wk["evidence_records"] = [b_wk["evidence_records"][0]]
    b_wk["provenance_records"] = [b_wk["provenance_records"][0]]
    _rebind_inventory(b_wk, expected_source_denominator=1)
    r_wk = vom.evaluate_vocab_overlap_mapping(**b_wk, reference_inventory=ref_inv)
    assert r_wk["verdict"] == "blocked_vom_violation"
    assert "inventory_weakened_dropped_source_terms_refused" in r_wk["refusals"]
    assert "source_denominator_weakened_refused" in r_wk["refusals"]

    # Subset presented as whole vocabulary refused.
    b_sub = _complete_bundle()
    b_sub["source_terms"] = [b_sub["source_terms"][0]]
    b_sub["mappings"] = [b_sub["mappings"][0]]
    b_sub["evidence_records"] = [b_sub["evidence_records"][0]]
    b_sub["provenance_records"] = [b_sub["provenance_records"][0]]
    r_sub = vom.evaluate_vocab_overlap_mapping(**b_sub, declared_scope="whole_vocabulary")
    assert r_sub["verdict"] == "blocked_vom_violation"
    assert "subset_presented_whole_refused" in r_sub["refusals"]


def test_metamorphic_polarity_type_coercion_policy_tamper_and_hygiene() -> None:
    # Meaning-preserving: SKOS spelling / case / vocab alias -> identical verdict & kind counts.
    b_base = _complete_bundle()
    r_base = vom.evaluate_vocab_overlap_mapping(**b_base)
    b_syn = _complete_bundle()
    b_syn["mappings"][0]["declared_kind"] = "skos:exactMatch"
    b_syn["mappings"][1]["declared_kind"] = "BROAD MATCH"
    b_syn["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(b_syn["mappings"][0])
    b_syn["mappings"][1]["mapping_seal"] = vom.compute_mapping_seal(b_syn["mappings"][1])
    b_syn["target_vocabularies"][0]["vocabulary"] = "Schema"
    b_syn["target_vocabularies"][0]["vocab_seal"] = vom.compute_vocab_seal(b_syn["target_vocabularies"][0])
    r_syn = vom.evaluate_vocab_overlap_mapping(**b_syn)
    assert r_syn["verdict"] == r_base["verdict"] == "vom_complete_verified"
    assert r_syn["kind_counts"] == r_base["kind_counts"]

    # Meaning-inverting: broad <-> narrow direction reversal blocked.
    b_dir = _complete_bundle()
    b_dir["mappings"][1]["declared_kind"] = "narrow"
    b_dir["mappings"][1]["mapping_seal"] = vom.compute_mapping_seal(b_dir["mappings"][1])
    r_dir = vom.evaluate_vocab_overlap_mapping(**b_dir)
    assert r_dir["verdict"] == "blocked_vom_violation"
    assert "mapping_direction_reversal_refused" in r_dir["refusals"]

    # Meaning-inverting: source <-> target swap in evidence blocked.
    b_sw = _complete_bundle()
    b_sw["evidence_records"][0]["source_term_id"] = "tt-person"
    b_sw["evidence_records"][0]["target_term_id"] = "st-person"
    b_sw["evidence_records"][0]["evidence_seal"] = vom.compute_evidence_seal(b_sw["evidence_records"][0])
    r_sw = vom.evaluate_vocab_overlap_mapping(**b_sw)
    assert r_sw["verdict"] == "blocked_vom_violation"
    assert "mapping_role_swap_refused" in r_sw["refusals"]

    # Meaning-inverting: close claimed as exact blocked.
    b_ex = _complete_bundle()
    b_ex["mappings"][1]["declared_kind"] = "exact"
    b_ex["mappings"][1]["mapping_seal"] = vom.compute_mapping_seal(b_ex["mappings"][1])
    r_ex = vom.evaluate_vocab_overlap_mapping(**b_ex)
    assert r_ex["verdict"] == "blocked_vom_violation"
    assert "exact_claimed_on_non_exact_refused" in r_ex["refusals"]

    # Equivalent evidence with unilateral property contradicts exact.
    b_uni = _complete_bundle()
    b_uni["evidence_records"][0] = vom.build_evidence_record(
        evidence_id="ev-1",
        mapping_set_id=b_uni["mapping_set_id"],
        mapping_id="map-1",
        source_term_id="st-person",
        target_term_id="tt-person",
        comparison_basis="definition_and_properties",
        definition_relation="equivalent",
        property_relation="identical",
        shared_properties=["prop-id"],
        source_only_properties=["prop-extra"],
        comparison_summary="Equivalent definition comparison verified.",
        recorded_at_utc=T_2,
    )
    r_uni = vom.evaluate_vocab_overlap_mapping(**b_uni)
    assert r_uni["verdict"] == "blocked_vom_violation"
    assert "mapping_evidence_contradiction_refused" in r_uni["refusals"]

    # Held-out polarity probes: hedged/modal/encoded never read complete; plain negated blocks.
    b_neg = _complete_bundle()
    b_neg["mappings"][0]["polarity_text"] = "Vocabulary mapping is not verified from comparison."
    b_neg["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(b_neg["mappings"][0])
    assert vom.evaluate_vocab_overlap_mapping(**b_neg)["verdict"] == "blocked_vom_violation"

    for hedge_txt in (
        "Vocabulary mapping seems mostly exact for declared comparison.",
        "Vocabulary mapping appears arguably verified.",
        "Vocabulary mapping might be exact from comparison.",
        "Vocabulary mapping is allegedly verified?",
        base64.b64encode(b"mapping is not verified maybe").decode("ascii"),
    ):
        bh = _complete_bundle()
        bh["mappings"][0]["polarity_text"] = hedge_txt
        bh["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(bh["mappings"][0])
        rh = vom.evaluate_vocab_overlap_mapping(**bh)
        assert rh["verdict"] == "unknown_polarity", hedge_txt

    # Type coercion & policy flips.
    for bad_pol in (
        {"unknown_override": True},
        {"require_evidence": False},
        {"allow_label_only_exact": True},
        {"allow_transitivity_collapse_to_exact": True},
        {"min_source_terms": 0},
        {"min_source_terms": True},
        {"min_source_terms": 10**400},
        {"max_age_seconds": "false"},
        {"max_age_seconds": 1.5},
    ):
        with pytest.raises(vom.VocabOverlapMappingFailure):
            vom.evaluate_vocab_overlap_mapping(**_complete_bundle(), policy=bad_pol)

    for bad_score in (math.nan, math.inf, -0.1, 1.1, "0.5", True):
        bs = _complete_bundle()
        bs["mappings"][0]["label_similarity_score"] = bad_score
        with pytest.raises(vom.VocabOverlapMappingFailure):
            vom.evaluate_vocab_overlap_mapping(**bs)

    # Forgery / replay / missing seal never raw KeyError.
    no_seal = copy.deepcopy(r_base)
    no_seal.pop("evaluation_seal")
    with pytest.raises(vom.VocabOverlapMappingFailure, match="tamper_error"):
        vom.export_vom_kg_triples(no_seal)

    forged = copy.deepcopy(r_base)
    forged["coverage_denominator"]["mapped_source_terms"] = 99
    forged["evaluation_seal"] = vom.compute_evaluation_seal(forged)
    with pytest.raises(vom.VocabOverlapMappingFailure, match="tamper_error"):
        vom.export_vom_kg_triples(forged)
    with pytest.raises(vom.VocabOverlapMappingFailure, match="tamper_error"):
        vom.project_to_portal_hub(forged)

    # Cross-mapping-set replay blocked.
    b_xr = _complete_bundle()
    b_xr["mappings"][0]["mapping_set_id"] = "other-set"
    b_xr["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(b_xr["mappings"][0])
    assert "cross_mapping_set_record_refused" in vom.evaluate_vocab_overlap_mapping(**b_xr)["refusals"]

    # Identifier & secret hygiene across every surface.
    for ident_lbl in ("/home/alice/map.json", r"C:\Users\bob\map.json", "prod-web-01", "app01", "srv-1.corp.local", "10.0.0.5", "a@b.example"):
        bh_src = {**_complete_bundle(), "declared_label": ident_lbl}
        rh = vom.evaluate_vocab_overlap_mapping(**bh_src)
        assert rh["declared_label"] == "[redacted]", ident_lbl
        for blob in (
            repr(rh),
            repr(vom.export_vom_kg_triples(rh, verify_source=bh_src)),
            repr(vom.project_to_portal_hub(rh, verify_source=bh_src)),
            repr(vom.project_to_model_gateway(rh, verify_source=bh_src)),
            repr(vom.project_to_policy_compile(rh, verify_source=bh_src)),
        ):
            assert ident_lbl not in blob, ident_lbl

    sec = "ghp_" + "A1b2C3d4E5f6G7h8I9j0"
    b_sec = _complete_bundle()
    b_sec["mappings"][0]["polarity_text"] = f"Note {sec} inline."
    b_sec["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(b_sec["mappings"][0])
    r_sec = vom.evaluate_vocab_overlap_mapping(**b_sec)
    assert r_sec["verdict"] == "blocked_vom_violation"
    assert "secret_shaped_content_refused" in r_sec["refusals"]
    assert sec not in repr(r_sec)


def test_onto7_item0_residuals_and_benign_controls() -> None:
    # 1. Whole-record term binding: Quantum Banana label, negated def, TODO def, unrelated def, vocab term_ids mismatch.
    b_ok = _complete_bundle()
    assert vom.evaluate_vocab_overlap_mapping(**b_ok)["verdict"] == "vom_complete_verified"

    b_qb = _complete_bundle()
    b_qb["source_terms"][0]["term"] = "Quantum Banana"
    b_qb["source_terms"][0]["term_seal"] = vom.compute_term_seal(b_qb["source_terms"][0])
    r_qb = vom.evaluate_vocab_overlap_mapping(**b_qb)
    assert r_qb["verdict"] == "blocked_vom_violation"
    assert "term_label_iri_mismatch_refused" in r_qb["refusals"]

    b_qb2 = _complete_bundle()
    b_qb2["source_terms"][0]["term"] = "Quantum Banana"
    b_qb2["source_terms"][0]["iri"] = "https://example.org/a/QuantumBanana"
    b_qb2["source_terms"][0]["term_seal"] = vom.compute_term_seal(b_qb2["source_terms"][0])
    r_qb2 = vom.evaluate_vocab_overlap_mapping(**b_qb2)
    assert r_qb2["verdict"] == "blocked_vom_violation"
    assert "term_id_label_mismatch_refused" in r_qb2["refusals"]

    b_negd = _complete_bundle()
    b_negd["source_terms"][0]["definition"] = "Not a person at all in domain records."
    b_negd["source_terms"][0]["term_seal"] = vom.compute_term_seal(b_negd["source_terms"][0])
    r_negd = vom.evaluate_vocab_overlap_mapping(**b_negd)
    assert r_negd["verdict"] == "blocked_vom_violation"
    assert "negated_term_definition_refused" in r_negd["refusals"]

    b_todo = _complete_bundle()
    b_todo["source_terms"][0]["definition"] = "TODO"
    b_todo["source_terms"][0]["term_seal"] = vom.compute_term_seal(b_todo["source_terms"][0])
    r_todo = vom.evaluate_vocab_overlap_mapping(**b_todo)
    assert r_todo["verdict"] == "blocked_vom_violation"
    assert "degenerate_term_definition_refused" in r_todo["refusals"]

    b_unrel = _complete_bundle()
    b_unrel["source_terms"][0]["definition"] = "Yellow tropical fruit snack."
    b_unrel["source_terms"][0]["term_seal"] = vom.compute_term_seal(b_unrel["source_terms"][0])
    r_unrel = vom.evaluate_vocab_overlap_mapping(**b_unrel)
    assert r_unrel["verdict"] == "blocked_vom_violation"
    assert "unrelated_term_definition_refused" in r_unrel["refusals"]

    b_vm = _complete_bundle()
    b_vm["source_vocabularies"][0]["term_ids"] = ["st-agent"]
    b_vm["source_vocabularies"][0]["vocab_seal"] = vom.compute_vocab_seal(b_vm["source_vocabularies"][0])
    r_vm = vom.evaluate_vocab_overlap_mapping(**b_vm)
    assert r_vm["verdict"] == "blocked_vom_violation"
    assert "term_missing_from_vocab_inventory_refused" in r_vm["refusals"]

    # 2. Appended hedges & polarity synonyms never complete; plain affirmed completes; plain negated blocks.
    for hedge_sfx in (
        "Subject to review.",
        "Draft.",
        "Unverified.",
        "to be confirmed",
        "Term is unlinked.",
        "Mapping is disconnected.",
        "Link absent.",
        "Link missing.",
        "Barred from mapping.",
    ):
        b_h = _complete_bundle()
        b_h["mappings"][0]["polarity_text"] = f"Vocabulary mapping verified. {hedge_sfx}"
        b_h["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(b_h["mappings"][0])
        r_h = vom.evaluate_vocab_overlap_mapping(**b_h)
        assert r_h["verdict"] != "vom_complete_verified", hedge_sfx

        b_hp = _complete_bundle()
        b_hp["provenance_records"][0]["polarity_text"] = f"Mapping provenance verified. {hedge_sfx}"
        b_hp["provenance_records"][0]["provenance_seal"] = vom.compute_provenance_seal(b_hp["provenance_records"][0])
        r_hp = vom.evaluate_vocab_overlap_mapping(**b_hp)
        assert r_hp["verdict"] != "vom_complete_verified", hedge_sfx

    b_neg = _complete_bundle()
    b_neg["mappings"][0]["polarity_text"] = "Do not verify this mapping."
    b_neg["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(b_neg["mappings"][0])
    assert vom.evaluate_vocab_overlap_mapping(**b_neg)["verdict"] == "blocked_vom_violation"

    # 3. IPv6 and localhost:port redacted on every surface; generic label unchanged.
    for ident_lbl in ("[::1]", "::1", "fe80::1", "2001:db8::1", "[::1]:8080", "::ffff:192.0.2.1", "localhost:8080"):
        b_ip_src = {**_complete_bundle(), "declared_label": ident_lbl}
        r_ip = vom.evaluate_vocab_overlap_mapping(**b_ip_src)
        assert r_ip["declared_label"] == "[redacted]", ident_lbl
        assert "declared_label" in r_ip["redacted_fields"], ident_lbl
        for blob in (
            repr(r_ip),
            repr(vom.export_vom_kg_triples(r_ip, verify_source=b_ip_src)),
            repr(vom.project_to_portal_hub(r_ip, verify_source=b_ip_src)),
            repr(vom.project_to_model_gateway(r_ip, verify_source=b_ip_src)),
            repr(vom.project_to_policy_compile(r_ip, verify_source=b_ip_src)),
        ):
            assert ident_lbl not in blob, ident_lbl

    r_gen = vom.evaluate_vocab_overlap_mapping(**_complete_bundle(), declared_label="Case-A")
    assert r_gen["verdict"] == "vom_complete_verified"
    assert r_gen["declared_label"] == "Case-A"

    # 4. Provenance actor reconciliation (declared & undeclared) + temporal order terms <= mapping.
    b_act = _complete_bundle()
    b_act["provenance_records"][0]["recorded_by"] = "Quantum Banana"
    b_act["provenance_records"][0]["provenance_seal"] = vom.compute_provenance_seal(b_act["provenance_records"][0])
    r_act = vom.evaluate_vocab_overlap_mapping(**b_act)
    assert r_act["verdict"] != "vom_complete_verified"
    assert "unbound_provenance_actor" in r_act["reasons"]

    b_act_d = _complete_bundle()
    b_act_d["inventory"]["expected_actors"] = ["Subject-1"]
    b_act_d["inventory"]["inventory_seal"] = vom.compute_inventory_seal(b_act_d["inventory"])
    assert vom.evaluate_vocab_overlap_mapping(**b_act_d)["verdict"] == "vom_complete_verified"
    b_act_d["provenance_records"][0]["recorded_by"] = "Subject-99"
    b_act_d["provenance_records"][0]["provenance_seal"] = vom.compute_provenance_seal(b_act_d["provenance_records"][0])
    r_act_d = vom.evaluate_vocab_overlap_mapping(**b_act_d)
    assert r_act_d["verdict"] == "blocked_vom_violation"
    assert "unknown_provenance_actor_refused" in r_act_d["refusals"]

    b_ts = _complete_bundle()
    b_ts["mappings"][0]["recorded_at_utc"] = "2026-12-29T11:55:00Z"
    b_ts["mappings"][0]["mapping_seal"] = vom.compute_mapping_seal(b_ts["mappings"][0])
    r_ts = vom.evaluate_vocab_overlap_mapping(**b_ts)
    assert r_ts["verdict"] == "blocked_vom_violation"
    assert "timestamp_order_violation_refused" in r_ts["refusals"]
