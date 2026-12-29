"""Deterministic fixture synthesizer for Onto #5 collected-term basket import seam manifest.

Produces 6 honest generic-label cases (Case-A / Subject-1 style; zero subject
names, scores, or secrets) exercising complete standalone->plugin seam import
with identical round-trip, idempotent re-import, partial named conflict,
partial round-trip diff_named, unknown missing-provenance / empty no-conflicts,
and blocked tampered digest + plugin-before-standalone + rules-only ontology.
"""

from __future__ import annotations

from typing import Any

from . import term_basket_import as tbi

T_1 = "2026-12-29T18:30:00Z"
T_2 = "2026-12-29T18:35:00Z"
T_3 = "2026-12-29T18:40:00Z"
T_4 = "2026-12-29T18:45:00Z"
AS_OF = "2026-12-29T19:00:00Z"


def _rebind_all(case: dict[str, Any], *, expected_basket_denominator: int | None = None) -> None:
    bid = case["basket_id"]
    src = case["source_description"]
    case["basket"] = tbi.build_basket_record(
        basket_id=bid,
        terms=case["basket_terms"],
        source_description_digest=src["description_digest"],
        recorded_at_utc=T_1,
    )
    layer_map: dict[str, str] = {}
    for imp in case["imports"]:
        lk = imp["target_layer"].strip().lower()
        if lk not in layer_map:
            layer_map[lk] = imp["target_model_id"]
    case["inventory"] = tbi.build_inventory_record(
        inventory_id="inv-1",
        basket_id=bid,
        recorded_at_utc=T_1,
        expected_term_ids=[t["term_id"] for t in case["basket_terms"]],
        expected_vocabulary_ids=[v["vocabulary_id"] for v in case["source_vocabularies"]],
        expected_version_ids=[v["version_id"] for v in case["vocabulary_versions"]],
        expected_digest_ids=[d["digest_id"] for d in case["definition_digests"]],
        expected_provenance_ids=[p["provenance_id"] for p in case["provenance_records"]],
        expected_role_ids=[r["role_id"] for r in case["intended_local_roles"]],
        expected_conflict_ids=[c["conflict_id"] for c in case["conflicts"]],
        expected_import_ids=[i["import_id"] for i in case["imports"]],
        expected_rc_ids=[rc["rc_id"] for rc in case["rejected_candidates"]],
        expected_round_trip_ids=[rt["export_id"] for rt in case["round_trip_exports"]],
        expected_target_model_ids=(sorted({i["target_model_id"] for i in case["imports"]}) if case["imports"] else None),
        expected_target_model_by_layer=(layer_map if layer_map else None),
        expected_basket_denominator=expected_basket_denominator,
    )


def _complete_case(basket_id: str, surface: str) -> dict[str, Any]:
    src = tbi.build_source_description_record(
        description_id="src-1",
        basket_id=basket_id,
        description_text="Collected domain terms for portable model import seam.",
        ontology_record_kind="ontology_data",
        recorded_at_utc=T_1,
    )
    t_person = tbi.build_term_record(
        term_id="term-person",
        basket_id=basket_id,
        term="Person",
        iri="https://schema.org/Person",
        vocabulary="schema.org",
        version="26.0",
        definition="A human individual represented in domain records.",
        intended_local_role="class",
        import_disposition="importable",
        picked_by="Subject-1",
        picked_at_utc=T_1,
        source_span="page-1 span-a",
        recorded_at_utc=T_1,
    )
    t_agent = tbi.build_term_record(
        term_id="term-agent",
        basket_id=basket_id,
        term="Agent",
        iri="http://www.w3.org/ns/prov#Agent",
        vocabulary="prov-o",
        version="1.0",
        definition="An entity capable of performing bounded domain actions.",
        intended_local_role="class",
        import_disposition="importable",
        picked_by="Subject-1",
        picked_at_utc=T_1,
        source_span="page-1 span-b",
        recorded_at_utc=T_1,
    )
    terms = [t_person, t_agent]
    vocabs = [
        tbi.build_vocabulary_record(
            vocabulary_id="voc-schema",
            basket_id=basket_id,
            vocabulary="schema.org",
            namespace_iri="https://schema.org/",
            term_ids=["term-person"],
            recorded_at_utc=T_1,
        ),
        tbi.build_vocabulary_record(
            vocabulary_id="voc-prov",
            basket_id=basket_id,
            vocabulary="prov-o",
            namespace_iri="http://www.w3.org/ns/prov#",
            term_ids=["term-agent"],
            recorded_at_utc=T_1,
        ),
    ]
    versions = [
        tbi.build_version_record(
            version_id="ver-schema-26",
            basket_id=basket_id,
            vocabulary="schema.org",
            version="26.0",
            term_ids=["term-person"],
            recorded_at_utc=T_1,
        ),
        tbi.build_version_record(
            version_id="ver-prov-1",
            basket_id=basket_id,
            vocabulary="prov-o",
            version="1.0",
            term_ids=["term-agent"],
            recorded_at_utc=T_1,
        ),
    ]
    digests = [
        tbi.build_digest_record(
            digest_id=f"dig-{t['term_id']}",
            basket_id=basket_id,
            term_id=t["term_id"],
            definition_digest=t["definition_digest"],
            recorded_at_utc=T_1,
        )
        for t in terms
    ]
    provs = [
        tbi.build_provenance_record(
            provenance_id=f"prv-{t['term_id']}",
            basket_id=basket_id,
            term_id=t["term_id"],
            picked_by=t["picked_by"],
            picked_at_utc=t["picked_at_utc"],
            source_span=t["source_span"],
            recorded_at_utc=T_1,
        )
        for t in terms
    ]
    roles = [
        tbi.build_role_record(
            role_id=f"rol-{t['term_id']}",
            basket_id=basket_id,
            term_id=t["term_id"],
            intended_local_role=t["intended_local_role"],
            recorded_at_utc=T_1,
        )
        for t in terms
    ]
    imports: list[dict[str, Any]] = []
    rts: list[dict[str, Any]] = []
    seq = 1
    for t in terms:
        sa_id = f"imp-sa-{t['term_id']}"
        pl_id = f"imp-pl-{t['term_id']}"
        imports.append(
            tbi.build_import_record(
                import_id=sa_id,
                basket_id=basket_id,
                term_id=t["term_id"],
                target_layer="standalone",
                target_model_id="model-standalone-1",
                import_seq=seq,
                pass_kind="initial",
                status="imported",
                imported_term=t["term"],
                imported_iri=t["iri"],
                imported_vocabulary=t["vocabulary"],
                imported_version=t["version"],
                imported_definition_digest=t["definition_digest"],
                imported_local_role=t["intended_local_role"],
                recorded_at_utc=T_2,
            )
        )
        seq += 1
        imports.append(
            tbi.build_import_record(
                import_id=pl_id,
                basket_id=basket_id,
                term_id=t["term_id"],
                target_layer="plugin",
                target_model_id="model-plugin-1",
                import_seq=seq,
                parent_import_id=sa_id,
                pass_kind="initial",
                status="imported",
                imported_term=t["term"],
                imported_iri=t["iri"],
                imported_vocabulary=t["vocabulary"],
                imported_version=t["version"],
                imported_definition_digest=t["definition_digest"],
                imported_local_role=t["intended_local_role"],
                recorded_at_utc=T_3,
            )
        )
        seq += 1
        rts.append(
            tbi.build_round_trip_record(
                export_id=f"rt-{t['term_id']}",
                basket_id=basket_id,
                term_id=t["term_id"],
                import_id=pl_id,
                exported_term=t["term"],
                exported_iri=t["iri"],
                exported_vocabulary=t["vocabulary"],
                exported_version=t["version"],
                exported_definition_digest=t["definition_digest"],
                exported_local_role=t["intended_local_role"],
                round_trip_status="identical",
                diff_fields=[],
                recorded_at_utc=T_4,
            )
        )

    case: dict[str, Any] = {
        "basket_id": basket_id,
        "surface": surface,
        "ontology_record_kind": "ontology_data",
        "rule_ids": ["rule-edge-1"],
        "source_description": src,
        "basket_terms": terms,
        "source_vocabularies": vocabs,
        "vocabulary_versions": versions,
        "definition_digests": digests,
        "provenance_records": provs,
        "intended_local_roles": roles,
        "conflicts": [],
        "imports": imports,
        "rejected_candidates": [],
        "round_trip_exports": rts,
    }
    _rebind_all(case)
    return case


def make_term_basket_import_manifest() -> dict[str, Any]:
    # A: honest complete standalone -> plugin seam import with identical round-trip.
    case_a = _complete_case("bsk-a-complete", "portal_hub")

    # B: honest idempotent re-import (identical semantics_digest deduped, not inflating counts).
    case_b = _complete_case("bsk-b-idempotent-reimport", "model_gateway")
    sa = case_b["imports"][0]
    case_b["imports"].append(
        tbi.build_import_record(
            import_id="imp-re-person",
            basket_id=case_b["basket_id"],
            term_id=sa["term_id"],
            target_layer="standalone",
            target_model_id="model-standalone-1",
            import_seq=10,
            parent_import_id=sa["import_id"],
            pass_kind="reimport",
            status="idempotent_noop",
            imported_term=sa["imported_term"],
            imported_iri=sa["imported_iri"],
            imported_vocabulary=sa["imported_vocabulary"],
            imported_version=sa["imported_version"],
            imported_definition_digest=sa["imported_definition_digest"],
            imported_local_role=sa["imported_local_role"],
            recorded_at_utc=T_4,
        )
    )
    _rebind_all(case_b)

    # C: honest partial — named conflict preserved, never overwritten.
    case_c = _complete_case("bsk-c-partial-conflict", "portal_hub")
    case_c["basket_terms"][1]["import_disposition"] = "conflict"
    case_c["basket_terms"][1]["term_seal"] = tbi.compute_term_seal(case_c["basket_terms"][1])
    case_c["imports"] = [i for i in case_c["imports"] if i["term_id"] != "term-agent"]
    case_c["round_trip_exports"] = [r for r in case_c["round_trip_exports"] if r["term_id"] != "term-agent"]
    case_c["conflicts"] = [
        tbi.build_conflict_record(
            conflict_id="con-1",
            basket_id=case_c["basket_id"],
            incoming_term_id="term-agent",
            existing_term_id="term-person",
            conflict_kind="definition_mismatch",
            resolution_status="named_not_overwritten",
            reason_text="Conflict named for incoming term and preserved for review.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_all(case_c)

    # D: honest unknown — missing provenance held as candidate, never imported.
    case_d = _complete_case("bsk-d-unknown-missing-prov", "model_gateway")
    case_d["basket_terms"][1]["picked_by"] = None
    case_d["basket_terms"][1]["picked_at_utc"] = None
    case_d["basket_terms"][1]["source_span"] = None
    case_d["basket_terms"][1]["import_disposition"] = "candidate"
    case_d["basket_terms"][1]["term_seal"] = tbi.compute_term_seal(case_d["basket_terms"][1])
    case_d["provenance_records"][1] = tbi.build_provenance_record(
        provenance_id="prv-term-agent",
        basket_id=case_d["basket_id"],
        term_id="term-agent",
        picked_by=None,
        picked_at_utc=None,
        source_span=None,
        recorded_at_utc=T_1,
    )
    case_d["imports"] = [i for i in case_d["imports"] if i["term_id"] != "term-agent"]
    case_d["round_trip_exports"] = [r for r in case_d["round_trip_exports"] if r["term_id"] != "term-agent"]
    case_d["rejected_candidates"] = [
        tbi.build_rejected_candidate_record(
            rc_id="rc-1",
            basket_id=case_d["basket_id"],
            term_id="term-agent",
            status="candidate",
            reason_text="Collected term candidate missing provenance record.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_all(case_d)

    # E: honest unknown — empty basket claiming no conflicts without inventory.
    case_e: dict[str, Any] = {
        "basket_id": "bsk-e-unknown-no-conflicts",
        "surface": "portal_hub",
        "ontology_record_kind": "ontology_data",
        "rule_ids": [],
        "basket": None,
        "source_description": None,
        "inventory": None,
        "basket_terms": [],
        "source_vocabularies": [],
        "vocabulary_versions": [],
        "definition_digests": [],
        "provenance_records": [],
        "intended_local_roles": [],
        "conflicts": [],
        "imports": [],
        "rejected_candidates": [],
        "round_trip_exports": [],
        "no_conflicts_claimed": True,
    }

    # F: blocked — rules-only ontology + tampered basket digest + plugin before standalone.
    case_f = _complete_case("bsk-f-blocked-tampered-rules-only", "policy_compile")
    case_f["ontology_record_kind"] = "rules_only"
    case_f["basket"]["basket_digest"] = "sha256:" + "0" * 64
    case_f["basket"]["basket_seal"] = tbi.compute_basket_seal(case_f["basket"])
    case_f["imports"][1]["import_seq"] = 1
    case_f["imports"][0]["import_seq"] = 2
    case_f["imports"][1]["recorded_at_utc"] = T_1
    case_f["imports"][0]["recorded_at_utc"] = T_2
    case_f["imports"][0]["import_seal"] = tbi.compute_import_seal(case_f["imports"][0])
    case_f["imports"][1]["import_seal"] = tbi.compute_import_seal(case_f["imports"][1])

    return {
        "schema": "portal_core.tbi_manifest/1",
        "case_id": "Case-TermBasketImport-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline Onto #5 collected-term basket to model import seam fixture (generic labels only; zero secrets).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f],
    }
