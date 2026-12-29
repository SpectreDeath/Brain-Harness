"""Deterministic fixture synthesizer for Onto #2 pick-and-roll reuse audit manifest.

Produces 8 honest generic-label cases (Case-A / Subject-1 style; zero subject
names, scores, or secrets) exercising complete, complete-with-justified-specialist-reach,
partial-coined-flagged, partial-overlap-documented, partial-drift-renamed,
unknown-empty, unknown-unverified-no-conflicts, and blocked (rules-only, silent
drift, preference-only specialist reach).
"""

from __future__ import annotations

from typing import Any

from . import reuse_audit as rau

T_1 = "2026-12-29T18:30:00Z"
T_2 = "2026-12-29T18:35:00Z"
AS_OF = "2026-12-29T19:00:00Z"


def _rebind_inventory(case: dict[str, Any]) -> None:
    rid = case["run_id"]
    coined_mts = [c["model_term_id"] for c in (case.get("coined_terms") or [])]
    case["inventory"] = rau.build_inventory_record(
        inventory_id="inv-1",
        run_id=rid,
        recorded_at_utc=T_1,
        expected_model_term_ids=[m["model_term_id"] for m in (case.get("model_terms") or [])],
        expected_vocabulary_ids=[v["vocabulary_id"] for v in (case.get("source_vocabularies") or [])],
        expected_borrowed_term_ids=[b["borrow_id"] for b in (case.get("borrowed_terms") or [])],
        expected_coined_term_ids=[c["coin_id"] for c in (case.get("coined_terms") or [])],
        expected_overlap_ids=[o["overlap_id"] for o in (case.get("overlap_conflicts") or [])],
        expected_specialist_reach_ids=[s["reach_id"] for s in (case.get("specialist_reaches") or [])],
        expected_semantic_drift_ids=[d["drift_id"] for d in (case.get("semantic_drifts") or [])],
        expected_coined_model_term_ids=coined_mts,
    )


def _base_case(run_id: str, surface: str) -> dict[str, Any]:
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
    case: dict[str, Any] = {
        "run_id": run_id,
        "surface": surface,
        "source_vocabularies": vocabs,
        "model_terms": model_terms,
        "borrowed_terms": borrowed,
        "coined_terms": [],
        "overlap_conflicts": [],
        "specialist_reaches": [],
        "semantic_drifts": [],
    }
    _rebind_inventory(case)
    return case


def _add_specialist(case: dict[str, Any]) -> None:
    rid = case["run_id"]
    case["source_vocabularies"].append(
        rau.build_vocabulary_record(
            vocabulary_id="vocab-spec",
            run_id=rid,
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
    case["model_terms"].append(
        rau.build_model_term_record(
            model_term_id="model-audit-act",
            run_id=rid,
            iri="https://example.org/spec/AuditActivity",
            label="AuditActivity",
            definition="A bounded specialist activity recording immutable digest verification chains.",
            claimed_classification="borrowed",
            properties=["started_at", "ended_at", "digest_chain"],
            relations=["was_associated_with"],
            constraints=["immutable_chain"],
            recorded_at_utc=T_1,
        )
    )
    case["borrowed_terms"].append(
        rau.build_borrowed_term_record(
            borrow_id="borrow-audit-act",
            run_id=rid,
            model_term_id="model-audit-act",
            vocabulary_id="vocab-spec",
            vocabulary_version="2.1",
            source_term_id="term-spec-audit",
            source_iri="https://example.org/spec/AuditActivity",
            local_definition="A bounded specialist activity recording immutable digest verification chains.",
            local_properties=["started_at", "ended_at", "digest_chain"],
            local_relations=["was_associated_with"],
            local_constraints=["immutable_chain"],
            rationale_text="Borrower reused term-spec-audit from vocab-spec with matching definition and version.",
            recorded_at_utc=T_2,
        )
    )


def make_reuse_audit_manifest() -> dict[str, Any]:
    # A: honest complete (general terms borrowed with matching version/definition).
    case_a = _base_case("run-a-complete-verified", "portal_hub")

    # B: honest complete with justified specialist reach.
    case_b = _base_case("run-b-complete-specialist-justified", "model_gateway")
    _add_specialist(case_b)
    case_b["specialist_reaches"].append(
        rau.build_specialist_reach_record(
            reach_id="reach-1",
            run_id=case_b["run_id"],
            model_term_id="model-audit-act",
            specialist_vocabulary_id="vocab-spec",
            specialist_term_id="term-spec-audit",
            general_vocabulary_id="vocab-prov",
            general_term_id="term-activity",
            evidence_kind="missing_property",
            missing_feature_name="digest_chain",
            rationale_text="Specialist term required because general term-activity lacked required digest property.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(case_b)

    # C: honest partial — coined term beside adequate borrowed term flagged with affirmed reason.
    case_c = _base_case("run-c-partial-coined-flagged", "policy_compile")
    case_c["model_terms"].append(
        rau.build_model_term_record(
            model_term_id="model-person-local",
            run_id=case_c["run_id"],
            iri="https://example.org/local/Person",
            label="Person",
            definition="A human individual represented in domain records.",
            claimed_classification="coined",
            recorded_at_utc=T_1,
        )
    )
    case_c["coined_terms"].append(
        rau.build_coined_term_record(
            coin_id="coin-1",
            run_id=case_c["run_id"],
            model_term_id="model-person-local",
            adequate_borrowed_vocabulary_id="vocab-schema",
            adequate_borrowed_term_id="term-person",
            reason_text="Coiner coined local term because schema version lacked required local constraint.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(case_c)

    # D: honest partial — overlap conflicts documented, never merged by label.
    case_d = _base_case("run-d-partial-overlap-documented", "model_gateway")
    case_d["source_vocabularies"].append(
        rau.build_vocabulary_record(
            vocabulary_id="vocab-alt",
            run_id=case_d["run_id"],
            vocabulary_name="Alt Core",
            version="1.2",
            tier="general",
            term_definitions={
                "term-person-alt": {
                    "iri": "https://example.org/alt/Person",
                    "label": "Person",
                    "definition": "A legal corporate agent distinct from natural humans.",
                    "properties": [],
                    "relations": [],
                    "constraints": [],
                    "broader_of": ["vocab-schema:term-person"],
                    "narrower_of": [],
                },
                "term-human-syn": {
                    "iri": "https://example.org/alt/HumanActor",
                    "label": "HumanActor",
                    "definition": "A human individual represented in domain records.",
                    "properties": [],
                    "relations": [],
                    "constraints": [],
                    "broader_of": [],
                    "narrower_of": [],
                },
            },
            recorded_at_utc=T_1,
        )
    )
    case_d["source_vocabularies"][0]["term_definitions"]["term-person"]["broader_of"] = ["vocab-alt:term-person-alt"]
    case_d["source_vocabularies"][0]["vocabulary_seal"] = rau.compute_vocabulary_seal(case_d["source_vocabularies"][0])
    case_d["overlap_conflicts"] = [
        rau.build_overlap_record(
            overlap_id="ovlp-1",
            run_id=case_d["run_id"],
            kind="broader_narrower_mismatch",
            term_a_ref="vocab-alt:term-person-alt",
            term_b_ref="vocab-schema:term-person",
            recorded_at_utc=T_2,
        ),
        rau.build_overlap_record(
            overlap_id="ovlp-2",
            run_id=case_d["run_id"],
            kind="same_definition_different_label",
            term_a_ref="vocab-alt:term-human-syn",
            term_b_ref="vocab-schema:term-person",
            recorded_at_utc=T_2,
        ),
        rau.build_overlap_record(
            overlap_id="ovlp-3",
            run_id=case_d["run_id"],
            kind="same_label_different_definition",
            term_a_ref="vocab-alt:term-person-alt",
            term_b_ref="vocab-schema:term-person",
            recorded_at_utc=T_2,
        ),
    ]
    _rebind_inventory(case_d)

    # E: honest partial — borrowed term local redefinition renamed local and declared.
    case_e = _base_case("run-e-partial-drift-renamed", "policy_compile")
    case_e["borrowed_terms"][0]["local_definition"] = "A legal organization or software bot acting locally."
    case_e["borrowed_terms"][0]["renamed_local"] = True
    case_e["borrowed_terms"][0]["local_term_id"] = "local-person-fork"
    case_e["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(case_e["borrowed_terms"][0])
    case_e["semantic_drifts"].append(
        rau.build_semantic_drift_record(
            drift_id="drift-1",
            run_id=case_e["run_id"],
            borrow_id="borrow-person",
            model_term_id="model-person",
            vocabulary_id="vocab-schema",
            source_term_id="term-person",
            local_term_id="local-person-fork",
            renamed_local=True,
            rationale_text="Renamed local fork recorded because local definition drifted from borrowed term.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(case_e)

    # F: honest unknown — empty model terms.
    case_f: dict[str, Any] = {
        "run_id": "run-f-unknown-empty-audit",
        "surface": "portal_hub",
        "source_vocabularies": _base_case("run-f-unknown-empty-audit", "portal_hub")["source_vocabularies"],
        "model_terms": [],
        "borrowed_terms": [],
        "coined_terms": [],
        "overlap_conflicts": [],
        "specialist_reaches": [],
        "semantic_drifts": [],
    }
    _rebind_inventory(case_f)

    # G: honest unknown — claimed no conflicts with missing overlap_conflicts inventory.
    case_g = _base_case("run-g-unknown-unverified-no-conflicts", "portal_hub")
    case_g["overlap_conflicts"] = None
    case_g["no_conflicts_claimed"] = True

    # H: blocked — rules-only ontology malformed, silent drift, preference-only specialist reach.
    case_h = _base_case("run-h-blocked-rules-only-and-drift", "policy_compile")
    case_h["source_vocabularies"].append(
        rau.build_vocabulary_record(
            vocabulary_id="vocab-rules",
            run_id=case_h["run_id"],
            vocabulary_name="Rules Only Profile",
            version="1.0",
            tier="general",
            ontology_record_kind="rules_only",
            term_definitions={},
            rule_ids=["rule-only-1"],
            recorded_at_utc=T_1,
        )
    )
    case_h["borrowed_terms"][0]["local_definition"] = "A legal organization acting silently under borrowed name."
    case_h["borrowed_terms"][0]["borrowed_seal"] = rau.compute_borrowed_term_seal(case_h["borrowed_terms"][0])
    _add_specialist(case_h)
    case_h["specialist_reaches"].append(
        rau.build_specialist_reach_record(
            reach_id="reach-bad",
            run_id=case_h["run_id"],
            model_term_id="model-audit-act",
            specialist_vocabulary_id="vocab-spec",
            specialist_term_id="term-spec-audit",
            general_vocabulary_id="vocab-prov",
            general_term_id="term-activity",
            evidence_kind="cleaner",
            missing_feature_name="digest_chain",
            preference_only=True,
            rationale_text="Specialist term preferred because general term is not insufficient.",
            recorded_at_utc=T_2,
        )
    )
    _rebind_inventory(case_h)

    return {
        "schema": "portal_core.reuse_audit_manifest/1",
        "case_id": "Case-ReuseAudit-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline Onto #2 pick-and-roll reuse audit fixture (generic labels only; zero secrets).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f, case_g, case_h],
    }
