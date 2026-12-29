"""Core tests for Onto #2: Pick-and-roll reuse audit (borrow vs coin).

Covers:
- Full negative-test matrix (missing/empty/null, type coercion, label trust,
  forgery/replay, denominator abuse, tailored abuse, policy flips, benign controls).
- Inventory-completeness probes (all 7 inventories, empty overlap set never
  'no conflicts', label-only unverified, out-of-inventory, weakening vs reference,
  duplicates/ghosts).
- Metamorphic surface-form probes (meaning-preserving case/whitespace/punct/
  ordering/CURIE-IRI equivalence; meaning-inverting borrowed<->coined,
  adequate<->insufficient, same_def<->diff_def, broader<->narrower, negation
  insert/remove/move, role swap borrower<->coiner, scope move subset<->whole).
- Held-out closed-set polarity probes (hedged/minimized/modal/encoded/unseen
  modifiers never read clean/borrowed-adequate/complete).
- Rules-only ontology malformed refusal, specialist-reach insufficiency gate,
  silent borrowed-term drift vs renamed local fork, no-source KG/projection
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

from _compose import reuse_audit as rau  # noqa: E402

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
AS_OF = "2026-12-29T12:30:00Z"


def _rebind_inventory(bundle: dict) -> None:
    rid = bundle["run_id"]
    coined_mts = [c["model_term_id"] for c in bundle["coined_terms"]]
    bundle["inventory"] = rau.build_inventory_record(
        inventory_id="inv-1",
        run_id=rid,
        recorded_at_utc=T_1,
        expected_model_term_ids=[m["model_term_id"] for m in bundle["model_terms"]],
        expected_vocabulary_ids=[v["vocabulary_id"] for v in bundle["source_vocabularies"]],
        expected_borrowed_term_ids=[b["borrow_id"] for b in bundle["borrowed_terms"]],
        expected_coined_term_ids=[c["coin_id"] for c in bundle["coined_terms"]],
        expected_overlap_ids=[o["overlap_id"] for o in bundle["overlap_conflicts"]],
        expected_specialist_reach_ids=[s["reach_id"] for s in bundle["specialist_reaches"]],
        expected_semantic_drift_ids=[d["drift_id"] for d in bundle["semantic_drifts"]],
        expected_coined_model_term_ids=coined_mts,
    )


def _complete_bundle(*, run_id: str = "run-rau-complete") -> dict:
    vocabs = [
        rau.build_vocabulary_record(
            vocabulary_id="vocab-schema",
            run_id=run_id,
            vocabulary_name="Schema Core",
            version="26.0",
            tier="general",
            term_definitions={
                "term-person": {
                    "iri": "https://schema.org/Person",
                    "label": "Person",
                    "definition": "A human individual represented in domain records.",
                    "properties": ["name", "identifier"],
                    "relations": ["affiliated_with"],
                    "constraints": ["identifier_unique"],
                    "broader_of": [],
                    "narrower_of": [],
                },
            },
            rule_ids=["rule-edge-1"],
            recorded_at_utc=T_1,
        ),
        rau.build_vocabulary_record(
            vocabulary_id="vocab-prov",
            run_id=run_id,
            vocabulary_name="PROV Core",
            version="1.0",
            tier="general",
            term_definitions={
                "term-activity": {
                    "iri": "http://www.w3.org/ns/prov#Activity",
                    "label": "Activity",
                    "definition": "An action occurring over a time interval that uses or generates entities.",
                    "properties": ["started_at", "ended_at"],
                    "relations": ["was_associated_with"],
                    "constraints": ["ordered_interval"],
                    "broader_of": [],
                    "narrower_of": [],
                },
            },
            recorded_at_utc=T_1,
        ),
    ]
    model_terms = [
        rau.build_model_term_record(
            model_term_id="model-person",
            run_id=run_id,
            iri="schema:Person",
            label="Person",
            definition="A human individual represented in domain records.",
            claimed_classification="borrowed",
            properties=["name", "identifier"],
            relations=["affiliated_with"],
            constraints=["identifier_unique"],
            recorded_at_utc=T_1,
        ),
        rau.build_model_term_record(
            model_term_id="model-activity",
            run_id=run_id,
            iri="prov:Activity",
            label="Activity",
            definition="An action occurring over a time interval that uses or generates entities.",
            claimed_classification="borrowed",
            properties=["started_at", "ended_at"],
            relations=["was_associated_with"],
            constraints=["ordered_interval"],
            recorded_at_utc=T_1,
        ),
    ]
    borrowed = [
        rau.build_borrowed_term_record(
            borrow_id="borrow-person",
            run_id=run_id,
            model_term_id="model-person",
            vocabulary_id="vocab-schema",
            vocabulary_version="26.0",
            source_term_id="term-person",
            source_iri="https://schema.org/Person",
            local_definition="A human individual represented in domain records.",
            local_properties=["name", "identifier"],
            local_relations=["affiliated_with"],
            local_constraints=["identifier_unique"],
            rationale_text="Borrower reused term-person from vocab-schema with matching definition and version.",
            recorded_at_utc=T_2,
        ),
        rau.build_borrowed_term_record(
            borrow_id="borrow-activity",
            run_id=run_id,
            model_term_id="model-activity",
            vocabulary_id="vocab-prov",
            vocabulary_version="1.0",
            source_term_id="term-activity",
            source_iri="http://www.w3.org/ns/prov#Activity",
            local_definition="An action occurring over a time interval that uses or generates entities.",
            local_properties=["started_at", "ended_at"],
            local_relations=["was_associated_with"],
            local_constraints=["ordered_interval"],
            rationale_text="Borrower reused term-activity from vocab-prov with matching definition and version.",
            recorded_at_utc=T_2,
        ),
    ]
    bundle = {
        "run_id": run_id,
        "as_of_utc": AS_OF,
        "source_vocabularies": vocabs,
        "model_terms": model_terms,
        "borrowed_terms": borrowed,
        "coined_terms": [],
        "overlap_conflicts": [],
        "specialist_reaches": [],
        "semantic_drifts": [],
    }
    _rebind_inventory(bundle)
    return bundle


def _add_specialist_vocab(bundle: dict) -> None:
    bundle["source_vocabularies"].append(
        rau.build_vocabulary_record(
            vocabulary_id="vocab-spec",
            run_id=bundle["run_id"],
            vocabulary_name="Specialist Provenance Profile",
            version="2.1",
            tier="specialist",
            term_definitions={
                "term-spec-audit": {
                    "iri": "https://example.org/spec/AuditActivity",
                    "label": "AuditActivity",
                    "definition": "A bounded specialist activity recording immutable digest verification chains.",
                    "properties": ["started_at", "ended_at", "digest_chain"],
                    "relations": ["was_associated_with"],
                    "constraints": ["immutable_chain"],
                    "broader_of": [],
                    "narrower_of": [],
                },
            },
            recorded_at_utc=T_1,
        )
    )


def test_benign_complete_shuffle_and_floor_boundary() -> None:
    b = _complete_bundle()
    rep = rau.evaluate_reuse_audit(**b)
    assert rep["verdict"] == "reuse_audit_complete_verified"
    assert rep["absence_claimable"] is False
    assert rep["offline_records_only"] is True
    assert rep["live_probe_executed"] is False
    assert rep["denominator"]["classified_borrowed_count"] == 2
    assert rep["denominator"]["classified_coined_count"] == 0
    assert rep["denominator"]["classified_unknown_count"] == 0

    # Shuffling input order yields identical verdict, counts, and seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(42)
    for k in ("source_vocabularies", "model_terms", "borrowed_terms"):
        rng.shuffle(b_shuf[k])
    rep_shuf = rau.evaluate_reuse_audit(**b_shuf)
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]
    assert rep_shuf["verdict"] == rep["verdict"]

    # Floor boundary values accepted (exact max_age_seconds=60 against T_2=12:05:00Z, T_1=12:00:00Z -> use 360).
    pol_floor = {**rau.DEFAULT_POLICY, "min_overlap_checks": 1, "min_drift_checks": 1, "max_age_seconds": 360}
    b_fl = _complete_bundle()
    b_fl["as_of_utc"] = "2026-12-29T12:06:00Z"
    assert rau.evaluate_reuse_audit(**b_fl, policy=pol_floor)["verdict"] == "reuse_audit_complete_verified"
    assert rau.validate_policy({**rau.DEFAULT_POLICY, "max_age_seconds": 60})[0]["max_age_seconds"] == 60


def test_missing_empty_null_and_type_coercion() -> None:
    # No input at all -> unknown_empty_audit, never complete.
    rep_empty = rau.evaluate_reuse_audit()
    assert rep_empty["verdict"] == "unknown_empty_audit"
    assert rep_empty["absence_claimable"] is False

    # Missing each required inventory -> unknown_incomplete.
    for key in (
        "inventory",
        "source_vocabularies",
        "borrowed_terms",
        "coined_terms",
        "overlap_conflicts",
        "specialist_reaches",
        "semantic_drifts",
    ):
        b_miss = _complete_bundle()
        b_miss[key] = None
        rep_miss = rau.evaluate_reuse_audit(**b_miss)
        assert rep_miss["verdict"] != "reuse_audit_complete_verified", key
        assert rep_miss["verdict"] in (
            "unknown_incomplete",
            "unknown_empty_audit",
            "blocked_reuse_audit_violation",
        ), (key, rep_miss["verdict"])

    # strict_loads rejects duplicate keys, NaN, Infinity, deep nesting.
    with pytest.raises(rau.ReuseAuditFailure, match="duplicate_key"):
        rau.strict_loads('{"a": 1, "a": 2}')
    for bad_const in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(rau.ReuseAuditFailure, match="type_error"):
            rau.strict_loads(f'{{"x": {bad_const}}}')
    with pytest.raises(rau.ReuseAuditFailure, match="bound_error"):
        rau.strict_loads('{"a":' * 30 + "1" + "}" * 30)

    # Type coercion traps on policy: string-bool, bool-as-int, float/NaN/Inf, negative/zero/huge.
    for bad_pol in (
        {**rau.DEFAULT_POLICY, "require_version_for_borrowed": "false"},
        {**rau.DEFAULT_POLICY, "allow_label_merge": "true"},
        {**rau.DEFAULT_POLICY, "min_overlap_checks": True},
        {**rau.DEFAULT_POLICY, "min_overlap_checks": 0},
        {**rau.DEFAULT_POLICY, "min_drift_checks": None},
        {**rau.DEFAULT_POLICY, "min_drift_checks": -1},
        {**rau.DEFAULT_POLICY, "max_model_terms": 1.5},
        {**rau.DEFAULT_POLICY, "max_model_terms": float("nan")},
        {**rau.DEFAULT_POLICY, "max_model_terms": float("inf")},
        {**rau.DEFAULT_POLICY, "max_model_terms": 10**400},
        {**rau.DEFAULT_POLICY, "allow_label_merge": True},
        {**rau.DEFAULT_POLICY, "allow_rules_only_ontology": True},
        {**rau.DEFAULT_POLICY, "allow_preference_specialist_reach": True},
        {**rau.DEFAULT_POLICY, "require_specialist_insufficiency": False},
        {**rau.DEFAULT_POLICY, "block_silent_drift": False},
        {**rau.DEFAULT_POLICY, "skip_overlap_check": True},
    ):
        with pytest.raises(rau.ReuseAuditFailure):
            rau.evaluate_reuse_audit(**_complete_bundle(), policy=bad_pol)

    # Weakest caller policy cannot loosen reference_policy.
    strict_ref = {**rau.DEFAULT_POLICY, "min_overlap_checks": 5, "max_age_seconds": 3600}
    weak_pol = {**rau.DEFAULT_POLICY, "min_overlap_checks": 1, "max_age_seconds": 86400}
    with pytest.raises(rau.ReuseAuditFailure, match="policy_error"):
        rau.evaluate_reuse_audit(**_complete_bundle(), policy=weak_pol, reference_policy=strict_ref)


def test_inventory_completeness_empty_overlap_and_weakening() -> None:
    # Empty overlap_conflicts on claimed complete audit without reconciled inventory/defs => unknown_unverified_no_conflicts.
    b_nc = _complete_bundle()
    b_nc["overlap_conflicts"] = None
    rep_nc = rau.evaluate_reuse_audit(**b_nc, no_conflicts_claimed=True)
    assert rep_nc["verdict"] == "unknown_unverified_no_conflicts"
    assert "unknown_unverified_no_conflicts" in rep_nc["reasons"]

    # Label-only inventory unverified.
    b_lo = _complete_bundle()
    b_lo["inventory"] = rau.build_inventory_record(
        inventory_id="inv-lo", run_id=b_lo["run_id"], recorded_at_utc=T_1,
        expected_model_term_ids=[], expected_vocabulary_ids=[], expected_borrowed_term_ids=[],
        expected_coined_term_ids=[], expected_overlap_ids=[], expected_specialist_reach_ids=[],
        expected_semantic_drift_ids=[], inventory_label="complete_verified",
    )
    rep_lo = rau.evaluate_reuse_audit(**b_lo)
    assert rep_lo["verdict"] != "reuse_audit_complete_verified"
    assert "label_only_inventory_unverified" in rep_lo["reasons"]

    # Whole-scope synonyms without reference_inventory => unknown_incomplete.
    for syn in ("fleetwide", "corpuswide", "entire_corpus", "comprehensive"):
        rep_ws = rau.evaluate_reuse_audit(**_complete_bundle(), declared_scope=syn)
        assert rep_ws["verdict"] == "unknown_incomplete", syn
        assert "whole_scope_missing_reference_inventory" in rep_ws["reasons"], syn

    # Weakening vs reference_inventory blocked (dropped terms/vocabs, coined reclassified borrowed).
    b_wk = _complete_bundle()
    ref_inv = copy.deepcopy(b_wk["inventory"])
    ref_inv["expected_model_term_ids"] = sorted(ref_inv["expected_model_term_ids"] + ["model-dropped"])
    ref_inv["expected_coined_model_term_ids"] = ["model-person"]
    ref_inv["inventory_seal"] = rau.compute_inventory_seal(ref_inv)
    rep_wk = rau.evaluate_reuse_audit(**b_wk, reference_inventory=ref_inv)
    assert rep_wk["verdict"] == "blocked_reuse_audit_violation"
    assert "inventory_weakened_dropped_terms_refused" in rep_wk["refusals"]
    assert "coined_reclassified_borrowed_refused" in rep_wk["refusals"]

    # Duplicate / ghost padding deduped & blocked.
    b_dup = _complete_bundle()
    b_dup["borrowed_terms"].append(copy.deepcopy(b_dup["borrowed_terms"][0]))
    rep_dup = rau.evaluate_reuse_audit(**b_dup)
    assert rep_dup["verdict"] == "blocked_reuse_audit_violation"
    assert "duplicate_borrowed_term_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["classified_borrowed_count"] == 2

    # Out-of-inventory term / vocabulary / tier / classification fail closed.
    b_ooi = _complete_bundle()
    b_ooi["borrowed_terms"][0]["source_term_id"] = "term-nonexistent"
    b_ooi["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_ooi["borrowed_terms"][0])
    rep_ooi = rau.evaluate_reuse_audit(**b_ooi)
    assert rep_ooi["verdict"] == "blocked_reuse_audit_violation"
    assert "out_of_inventory_term_refused" in rep_ooi["refusals"]


def test_overlaps_coined_specialist_drift_and_rules_only() -> None:
    # 1. Rules-only ontology malformed and refused.
    b_ro = _complete_bundle()
    b_ro["source_vocabularies"].append(
        rau.build_vocabulary_record(
            vocabulary_id="vocab-rules", run_id=b_ro["run_id"], vocabulary_name="Rules Only",
            version="1.0", tier="general", ontology_record_kind="rules_only",
            term_definitions={}, rule_ids=["rule-1"], recorded_at_utc=T_1,
        )
    )
    _rebind_inventory(b_ro)
    rep_ro = rau.evaluate_reuse_audit(**b_ro)
    assert rep_ro["verdict"] == "blocked_reuse_audit_violation"
    assert "rules_only_ontology_malformed_refused" in rep_ro["refusals"]

    # 2. Missing vocabulary version refused.
    b_mv = _complete_bundle()
    b_mv["borrowed_terms"][0]["vocabulary_version"] = ""
    b_mv["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_mv["borrowed_terms"][0])
    assert "missing_vocabulary_version_refused" in rau.evaluate_reuse_audit(**b_mv)["refusals"]

    # 3. Coined term beside adequate borrowed term flagged -> partial (honest with affirmed reason); degenerate -> blocked.
    b_cn = _complete_bundle()
    b_cn["model_terms"].append(
        rau.build_model_term_record(
            model_term_id="model-person-local", run_id=b_cn["run_id"],
            iri="https://example.org/local/Person", label="Person",
            definition="A human individual represented in domain records.",
            claimed_classification="coined", recorded_at_utc=T_1,
        )
    )
    b_cn["coined_terms"].append(
        rau.build_coined_term_record(
            coin_id="coin-1", run_id=b_cn["run_id"], model_term_id="model-person-local",
            adequate_borrowed_vocabulary_id="vocab-schema", adequate_borrowed_term_id="term-person",
            reason_text="Coiner coined local term because schema version lacked required local constraint.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(b_cn)
    rep_cn = rau.evaluate_reuse_audit(**b_cn)
    assert rep_cn["verdict"] == "reuse_audit_partial"
    assert rep_cn["flagged_coined_ids"] == ["coin-1"]

    b_cn_bad = copy.deepcopy(b_cn)
    b_cn_bad["coined_terms"][0]["reason_text"] = "TODO"
    b_cn_bad["coined_terms"][0]["coined_seal"] = rau.compute_coined_term_seal(b_cn_bad["coined_terms"][0])
    assert "degenerate_coined_reason_refused" in rau.evaluate_reuse_audit(**b_cn_bad)["refusals"]

    # 4. Overlap conflicts: same label different def, same def different label, broader/narrower mismatch.
    b_ov = _complete_bundle()
    b_ov["source_vocabularies"].append(
        rau.build_vocabulary_record(
            vocabulary_id="vocab-alt", run_id=b_ov["run_id"], vocabulary_name="Alt Vocab",
            version="1.2", tier="general",
            term_definitions={
                "term-person-alt": {
                    "iri": "https://example.org/alt/Person",
                    "label": "Person",
                    "definition": "A legal corporate agent distinct from natural humans.",
                    "properties": [], "relations": [], "constraints": [],
                    "broader_of": ["vocab-schema:term-person"], "narrower_of": [],
                },
                "term-actor-syn": {
                    "iri": "https://example.org/alt/HumanActor",
                    "label": "HumanActor",
                    "definition": "A human individual represented in domain records.",
                    "properties": [], "relations": [], "constraints": [],
                    "broader_of": [], "narrower_of": [],
                },
            },
            recorded_at_utc=T_1,
        )
    )
    # Force broader/narrower cycle with vocab-schema:term-person.
    b_ov["source_vocabularies"][0]["term_definitions"]["term-person"]["broader_of"] = ["vocab-alt:term-person-alt"]
    b_ov["source_vocabularies"][0]["vocabulary_seal"] = rau.compute_vocabulary_seal(b_ov["source_vocabularies"][0])
    _rebind_inventory(b_ov)
    # Omitted derived overlaps + false no_conflicts_claimed -> blocked.
    rep_ov_miss = rau.evaluate_reuse_audit(**b_ov, no_conflicts_claimed=True)
    assert rep_ov_miss["verdict"] == "blocked_reuse_audit_violation"
    assert "overlap_conflict_omitted_refused" in rep_ov_miss["refusals"]
    assert "false_no_conflicts_claim_refused" in rep_ov_miss["refusals"]
    derived_kinds = {d["kind"] for d in rep_ov_miss["derived_overlaps"]}
    assert derived_kinds == {
        "same_label_different_definition",
        "same_definition_different_label",
        "broader_narrower_mismatch",
    }

    # Declaring all derived overlaps -> honest reuse_audit_partial (never merged by label).
    for idx, d in enumerate(rep_ov_miss["derived_overlaps"], 1):
        b_ov["overlap_conflicts"].append(
            rau.build_overlap_record(
                overlap_id=f"ovlp-{idx}", run_id=b_ov["run_id"], kind=d["kind"],
                term_a_ref=d["term_a_ref"], term_b_ref=d["term_b_ref"], recorded_at_utc=T_2,
            )
        )
    _rebind_inventory(b_ov)
    assert rau.evaluate_reuse_audit(**b_ov)["verdict"] == "reuse_audit_partial"

    # Merge-by-label claim refused.
    b_ml = copy.deepcopy(b_ov)
    b_ml["overlap_conflicts"][0]["merged_by_label"] = True
    b_ml["overlap_conflicts"][0]["overlap_seal"] = rau.compute_overlap_seal(b_ml["overlap_conflicts"][0])
    assert "label_merge_refused" in rau.evaluate_reuse_audit(**b_ml)["refusals"]

    # 5. Specialist-reach gate: justified passes; preference / already-present / negated insufficiency refused.
    b_sr = _complete_bundle()
    _add_specialist_vocab(b_sr)
    b_sr["model_terms"].append(
        rau.build_model_term_record(
            model_term_id="model-audit-act", run_id=b_sr["run_id"],
            iri="https://example.org/spec/AuditActivity", label="AuditActivity",
            definition="A bounded specialist activity recording immutable digest verification chains.",
            claimed_classification="borrowed", properties=["started_at", "ended_at", "digest_chain"],
            relations=["was_associated_with"], constraints=["immutable_chain"], recorded_at_utc=T_1,
        )
    )
    b_sr["borrowed_terms"].append(
        rau.build_borrowed_term_record(
            borrow_id="borrow-audit-act", run_id=b_sr["run_id"], model_term_id="model-audit-act",
            vocabulary_id="vocab-spec", vocabulary_version="2.1",
            source_term_id="term-spec-audit", source_iri="https://example.org/spec/AuditActivity",
            local_definition="A bounded specialist activity recording immutable digest verification chains.",
            local_properties=["started_at", "ended_at", "digest_chain"],
            local_relations=["was_associated_with"], local_constraints=["immutable_chain"],
            rationale_text="Borrower reused term-spec-audit from vocab-spec with matching definition and version.",
            recorded_at_utc=T_2,
        )
    )
    b_sr["specialist_reaches"].append(
        rau.build_specialist_reach_record(
            reach_id="reach-1", run_id=b_sr["run_id"], model_term_id="model-audit-act",
            specialist_vocabulary_id="vocab-spec", specialist_term_id="term-spec-audit",
            general_vocabulary_id="vocab-prov", general_term_id="term-activity",
            evidence_kind="missing_property", missing_feature_name="digest_chain",
            rationale_text="Specialist term required because general term-activity lacked required digest property.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(b_sr)
    assert rau.evaluate_reuse_audit(**b_sr)["verdict"] == "reuse_audit_complete_verified"

    for mut_kw, expected_ref in (
        ({"preference_only": True}, "specialist_reach_unjustified_refused"),
        ({"evidence_kind": "cleaner"}, "specialist_reach_unjustified_refused"),
        ({"missing_feature_name": "started_at"}, "specialist_reach_contradicted_refused"),
        ({"insufficient_claimed": False}, "specialist_reach_contradicted_refused"),
        ({"rationale_text": "General term is not insufficient."}, "negated_insufficiency_refused"),
    ):
        b_bad = copy.deepcopy(b_sr)
        b_bad["specialist_reaches"][0].update(mut_kw)
        b_bad["specialist_reaches"][0]["specialist_reach_seal"] = rau.compute_specialist_reach_seal(b_bad["specialist_reaches"][0])
        rep_bad = rau.evaluate_reuse_audit(**b_bad)
        assert rep_bad["verdict"] == "blocked_reuse_audit_violation", mut_kw
        assert expected_ref in rep_bad["refusals"], (mut_kw, rep_bad["refusals"])

    # 6. Borrowed-term semantic drift: silent fork blocked; renamed local with drift record -> partial; negated drift blocked.
    b_dr = _complete_bundle()
    b_dr["borrowed_terms"][0]["local_definition"] = "A legal organization or software bot acting locally."
    b_dr["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_dr["borrowed_terms"][0])
    rep_silent = rau.evaluate_reuse_audit(**b_dr)
    assert rep_silent["verdict"] == "blocked_reuse_audit_violation"
    assert "borrowed_term_drift_refused" in rep_silent["refusals"]
    assert rep_silent["silent_drift_ids"] == ["borrow-person"]

    b_ren = copy.deepcopy(b_dr)
    b_ren["borrowed_terms"][0]["renamed_local"] = True
    b_ren["borrowed_terms"][0]["local_term_id"] = "local-person-fork"
    b_ren["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_ren["borrowed_terms"][0])
    b_ren["semantic_drifts"].append(
        rau.build_semantic_drift_record(
            drift_id="drift-1", run_id=b_ren["run_id"], borrow_id="borrow-person",
            model_term_id="model-person", vocabulary_id="vocab-schema",
            source_term_id="term-person", local_term_id="local-person-fork",
            renamed_local=True,
            rationale_text="Renamed local fork recorded because local definition drifted from borrowed term.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(b_ren)
    assert rau.evaluate_reuse_audit(**b_ren)["verdict"] == "reuse_audit_partial"

    b_nd = copy.deepcopy(b_ren)
    b_nd["semantic_drifts"][0]["rationale_text"] = "No semantic drift exists."
    b_nd["semantic_drifts"][0]["drift_seal"] = rau.compute_semantic_drift_seal(b_nd["semantic_drifts"][0])
    assert "negated_drift_claim_refused" in rau.evaluate_reuse_audit(**b_nd)["refusals"]


def test_metamorphic_held_out_polarity_tamper_and_secrets() -> None:
    # Meaning-preserving CURIE/IRI/case/whitespace/punctuation variants yield identical verdict.
    b_mp = _complete_bundle()
    b_mp["model_terms"][0]["iri"] = "  HTTPS://SCHEMA.ORG/Person/  "
    b_mp["model_terms"][0]["label"] = "  PERSON! "
    b_mp["borrowed_terms"][0]["local_definition"] = "a human  individual, represented in domain records."
    b_mp["model_terms"][0]["model_term_seal"] = rau.compute_model_term_seal(b_mp["model_terms"][0])
    b_mp["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_mp["borrowed_terms"][0])
    assert rau.evaluate_reuse_audit(**b_mp)["verdict"] == "reuse_audit_complete_verified"

    # Role swap borrower <-> coiner blocked.
    b_rs = _complete_bundle()
    b_rs["borrowed_terms"][0]["actor_role"] = "coiner"
    b_rs["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_rs["borrowed_terms"][0])
    assert "role_swap_actor_refused" in rau.evaluate_reuse_audit(**b_rs)["refusals"]

    # Held-out closed-set polarity probes (hedged, minimized, modal, encoded, unseen modifier).
    for hedged in (
        "Borrower ostensibly reused term-person from vocab-schema.",
        "Borrower tentatively reused term-person from vocab-schema.",
        "Borrower barely reused term-person from vocab-schema.",
        "Borrower might reuse term-person from vocab-schema.",
        "Borrower reused term-person from vocab-schema?",
    ):
        b_hp = _complete_bundle()
        b_hp["borrowed_terms"][0]["rationale_text"] = hedged
        b_hp["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_hp["borrowed_terms"][0])
        rep_hp = rau.evaluate_reuse_audit(**b_hp)
        assert rep_hp["verdict"] == "unknown_polarity", hedged

    b64 = base64.b64encode(b"ostensibly clean").decode("ascii")
    b_enc = _complete_bundle()
    b_enc["borrowed_terms"][0]["rationale_text"] = f"Borrower payload {b64} reused."
    b_enc["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_enc["borrowed_terms"][0])
    assert rau.evaluate_reuse_audit(**b_enc)["verdict"] != "reuse_audit_complete_verified"

    # Label-vs-shape contradiction + stale audit presented current.
    b_st = _complete_bundle()
    b_st["as_of_utc"] = "2027-06-01T00:00:00Z"
    rep_st = rau.evaluate_reuse_audit(**b_st, declared_label="allborrowed")
    assert rep_st["verdict"] == "blocked_reuse_audit_violation"
    assert "stale_audit_presented_current_refused" in rep_st["refusals"]

    # Cross-run replay blocked.
    b_xr = _complete_bundle()
    b_xr["borrowed_terms"][0]["run_id"] = "run-other"
    b_xr["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_xr["borrowed_terms"][0])
    assert "cross_run_record_refused" in rau.evaluate_reuse_audit(**b_xr)["refusals"]

    # Forgery / resealed verdict flip rejected on KG export & projections; no-source suppresses promotion flag.
    b_ok = _complete_bundle()
    rep_ok = rau.evaluate_reuse_audit(**b_ok)
    assert rau.project_to_portal_hub(rep_ok, verify_source=b_ok)["complete_reuse_gate_passed"] is True
    nosrc_hub = rau.project_to_portal_hub(rep_ok)
    assert nosrc_hub["complete_reuse_gate_passed"] is False
    assert nosrc_hub["unverifiable_no_source_records"] is True
    assert nosrc_hub["export_verification"] == "seal_and_shape_only_not_source_rederived"

    bad_rep = copy.deepcopy(rep_ok)
    bad_rep["denominator"]["classified_borrowed_count"] = 99
    bad_rep["evaluation_seal"] = rau.compute_evaluation_seal(bad_rep)
    with pytest.raises(rau.ReuseAuditFailure, match="tamper_error"):
        rau.export_reuse_audit_kg_triples(bad_rep)
    with pytest.raises(rau.ReuseAuditFailure, match="tamper_error"):
        rau.project_to_portal_hub(bad_rep, verify_source=b_ok)

    # Secret-shape scanning & identifier redaction never echo raw tokens.
    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
        "pypi-" + "AgEIcHlwaS5vcmc123456",
        "SG." + "AbCdEf123456" + "." + "ZyXwVu987654",
        "akia" + "iosfodnn7testkey",
    ):
        b_sec = _complete_bundle()
        b_sec["borrowed_terms"][0]["rationale_text"] = f"Borrower note {tok} inline."
        b_sec["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_sec["borrowed_terms"][0])
        rep_sec = rau.evaluate_reuse_audit(**b_sec)
        assert rep_sec["verdict"] == "blocked_reuse_audit_violation", tok
        assert "secret_shaped_content_refused" in rep_sec["refusals"], tok
        for blob in (
            repr(rep_sec),
            repr(rau.export_reuse_audit_kg_triples(rep_sec, verify_source=b_sec)),
            repr(rau.project_to_portal_hub(rep_sec, verify_source=b_sec)),
            repr(rau.project_to_model_gateway(rep_sec, verify_source=b_sec)),
            repr(rau.project_to_policy_compile(rep_sec, verify_source=b_sec)),
        ):
            assert tok not in blob

    b_id = _complete_bundle()
    b_id["model_terms"][0]["label"] = "user_12345 person record"
    b_id["model_terms"][0]["model_term_seal"] = rau.compute_model_term_seal(b_id["model_terms"][0])
    rep_id = rau.evaluate_reuse_audit(**b_id)
    assert "user_12345" not in repr(rep_id)
    by_mt = {a["model_term_id"]: a for a in rep_id["model_term_audits"]}
    assert by_mt["model-person"]["label"] == "[redacted]"


def test_onto2_item0_residuals_model_binding_drift_rationale_order_and_minor() -> None:
    # Benign control: honest bound bundle still completes.
    b_ok = _complete_bundle()
    assert rau.evaluate_reuse_audit(**b_ok)["verdict"] == "reuse_audit_complete_verified"

    # Benign normalized CURIE spelling on source_iri still passes.
    b_curie = _complete_bundle()
    b_curie["borrowed_terms"][0]["source_iri"] = "schema:Person"
    b_curie["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_curie["borrowed_terms"][0])
    assert rau.evaluate_reuse_audit(**b_curie)["verdict"] == "reuse_audit_complete_verified"

    # 1. Model-term record unbound (negated/unrelated def, Quantum Banana label, evil IRI, empty features, ghost broader_of).
    for mut_kw, expected_ref in (
        ({"definition": "Not a human individual represented in domain records."}, "model_term_definition_mismatch_refused"),
        ({"definition": "Unrelated orbital telescope calibration metric."}, "model_term_definition_mismatch_refused"),
        ({"label": "Quantum Banana"}, "model_term_label_mismatch_refused"),
        ({"iri": "javascript:alert(1)"}, "invalid_or_evil_iri_refused"),
        ({"iri": "https://evil.example/Person"}, "model_term_iri_mismatch_refused"),
        ({"properties": []}, "model_term_properties_mismatch_refused"),
        ({"relations": []}, "model_term_relations_mismatch_refused"),
        ({"constraints": []}, "model_term_constraints_mismatch_refused"),
        ({"broader_of": ["vocab-ghost:nonexistent"]}, "ghost_broader_narrower_target_refused"),
    ):
        b_mt = _complete_bundle()
        b_mt["model_terms"][0].update(mut_kw)
        b_mt["model_terms"][0]["model_term_seal"] = rau.compute_model_term_seal(b_mt["model_terms"][0])
        rep = rau.evaluate_reuse_audit(**b_mt)
        assert rep["verdict"] == "blocked_reuse_audit_violation", mut_kw
        assert expected_ref in rep["refusals"], (mut_kw, rep["refusals"])

    # 2. Borrowed drift partial: dropped local_relations/local_constraints/local_properties, evil/case/trailing-slash/percent source_iri, label/IRI swap.
    for drop_field in ("local_properties", "local_relations", "local_constraints"):
        b_drop = _complete_bundle()
        b_drop["borrowed_terms"][0][drop_field] = []
        b_drop["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_drop["borrowed_terms"][0])
        rep = rau.evaluate_reuse_audit(**b_drop)
        assert rep["verdict"] == "blocked_reuse_audit_violation", drop_field
        assert "borrowed_term_drift_refused" in rep["refusals"], (drop_field, rep["refusals"])

    for bad_iri, expected_ref in (
        ("https://evil.example/Person", "source_iri_mismatch_refused"),
        ("https://schema.org/PERSON", "source_iri_mismatch_refused"),
        ("https://schema.org/Person/", "source_iri_mismatch_refused"),
        ("https://schema.org/%50erson", "invalid_or_evil_iri_refused"),
        ("javascript:void(0)", "invalid_or_evil_iri_refused"),
        ("Person", "invalid_or_evil_iri_refused"),
    ):
        b_iri = _complete_bundle()
        b_iri["borrowed_terms"][0]["source_iri"] = bad_iri
        b_iri["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_iri["borrowed_terms"][0])
        rep = rau.evaluate_reuse_audit(**b_iri)
        assert rep["verdict"] == "blocked_reuse_audit_violation", bad_iri
        assert expected_ref in rep["refusals"], (bad_iri, rep["refusals"])

    # Source label/IRI swapped inside vocabulary record.
    b_swap = _complete_bundle()
    td = b_swap["source_vocabularies"][0]["term_definitions"]["term-person"]
    td["label"], td["iri"] = td["iri"], td["label"]
    b_swap["source_vocabularies"][0]["vocabulary_seal"] = rau.compute_vocabulary_seal(b_swap["source_vocabularies"][0])
    rep_swap = rau.evaluate_reuse_audit(**b_swap)
    assert rep_swap["verdict"] == "blocked_reuse_audit_violation"
    assert "label_iri_swap_refused" in rep_swap["refusals"]

    # 3. Rationale/order binding: wrong term/vocab rationale; borrow before/at vocab or model_term.
    for bad_rat in (
        "Borrower reused term-activity from vocab-prov with matching definition and version.",
        "Borrower reused established term with matching definition and version.",
        "Borrower reused term-person from vocab-prov with matching definition and version.",
    ):
        b_rat = _complete_bundle()
        b_rat["borrowed_terms"][0]["rationale_text"] = bad_rat
        b_rat["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_rat["borrowed_terms"][0])
        rep_rat = rau.evaluate_reuse_audit(**b_rat)
        assert rep_rat["verdict"] == "blocked_reuse_audit_violation", bad_rat
        assert "borrowed_rationale_mismatch_refused" in rep_rat["refusals"], (bad_rat, rep_rat["refusals"])

    b_ord = _complete_bundle()
    b_ord["borrowed_terms"][0]["recorded_at_utc"] = "2026-12-29T11:55:00Z"
    b_ord["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_ord["borrowed_terms"][0])
    rep_ord = rau.evaluate_reuse_audit(**b_ord)
    assert rep_ord["verdict"] == "blocked_reuse_audit_violation"
    assert "borrowed_order_violation_refused" in rep_ord["refusals"]

    b_eq = _complete_bundle()
    b_eq["borrowed_terms"][0]["recorded_at_utc"] = T_1
    b_eq["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_eq["borrowed_terms"][0])
    rep_eq = rau.evaluate_reuse_audit(**b_eq)
    assert rep_eq["verdict"] == "blocked_reuse_audit_violation"
    assert "borrowed_order_violation_refused" in rep_eq["refusals"]

    # 4. Minor contradictions: specialist vocab relabelled tier: general with reach dropped;
    # renamed_local/local_term_id beside exact borrow; claimed_classification='unknown' beside borrow.
    b_tier = _complete_bundle()
    _add_specialist_vocab(b_tier)
    b_tier["source_vocabularies"][-1]["tier"] = "general"
    b_tier["source_vocabularies"][-1]["vocabulary_seal"] = rau.compute_vocabulary_seal(b_tier["source_vocabularies"][-1])
    b_tier["model_terms"].append(
        rau.build_model_term_record(
            model_term_id="model-audit-act", run_id=b_tier["run_id"],
            iri="https://example.org/spec/AuditActivity", label="AuditActivity",
            definition="A bounded specialist activity recording immutable digest verification chains.",
            claimed_classification="borrowed", properties=["started_at", "ended_at", "digest_chain"],
            relations=["was_associated_with"], constraints=["immutable_chain"], recorded_at_utc=T_1,
        )
    )
    b_tier["borrowed_terms"].append(
        rau.build_borrowed_term_record(
            borrow_id="borrow-audit-act", run_id=b_tier["run_id"], model_term_id="model-audit-act",
            vocabulary_id="vocab-spec", vocabulary_version="2.1",
            source_term_id="term-spec-audit", source_iri="https://example.org/spec/AuditActivity",
            local_definition="A bounded specialist activity recording immutable digest verification chains.",
            local_properties=["started_at", "ended_at", "digest_chain"],
            local_relations=["was_associated_with"], local_constraints=["immutable_chain"],
            rationale_text="Borrower reused term-spec-audit from vocab-spec with matching definition and version.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(b_tier)
    rep_tier = rau.evaluate_reuse_audit(**b_tier)
    assert rep_tier["verdict"] == "blocked_reuse_audit_violation"
    assert "vocabulary_tier_label_contradiction_refused" in rep_tier["refusals"]

    b_ren_ex = _complete_bundle()
    b_ren_ex["borrowed_terms"][0]["renamed_local"] = True
    b_ren_ex["borrowed_terms"][0]["local_term_id"] = "local-person-extra"
    b_ren_ex["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_ren_ex["borrowed_terms"][0])
    rep_ren_ex = rau.evaluate_reuse_audit(**b_ren_ex)
    assert rep_ren_ex["verdict"] == "blocked_reuse_audit_violation"
    assert "contradictory_rename_on_exact_borrow_refused" in rep_ren_ex["refusals"]

    b_lt_ex = _complete_bundle()
    b_lt_ex["borrowed_terms"][0]["local_term_id"] = "local-person-extra"
    b_lt_ex["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(b_lt_ex["borrowed_terms"][0])
    rep_lt_ex = rau.evaluate_reuse_audit(**b_lt_ex)
    assert rep_lt_ex["verdict"] == "blocked_reuse_audit_violation"
    assert "contradictory_rename_on_exact_borrow_refused" in rep_lt_ex["refusals"]

    b_unk = _complete_bundle()
    b_unk["model_terms"][0]["claimed_classification"] = "unknown"
    b_unk["model_terms"][0]["model_term_seal"] = rau.compute_model_term_seal(b_unk["model_terms"][0])
    rep_unk = rau.evaluate_reuse_audit(**b_unk)
    assert rep_unk["verdict"] == "blocked_reuse_audit_violation"
    assert "classification_shape_mismatch_refused" in rep_unk["refusals"]
