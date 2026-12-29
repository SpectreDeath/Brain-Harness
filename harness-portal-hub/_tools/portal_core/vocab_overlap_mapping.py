"""Portal-Hub core seam for Onto #6 vocabulary overlap mapping honesty.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified mapping completion, coverage denominators, and kind counts.
2. ``model_gateway`` — mandates unmapped/stale/cycle notices and quarantine on unverified/blocked states.
3. ``policy_compile`` — enforces policy floors, tracks refusal counts, and secret-shape hits.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_onto_explorer_overlap_fetch``, ``live_skos_sparql_mapping_resolver``,
``live_embedding_similarity_service``, ``live_remote_vocabulary_registry_sync``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "vocab_overlap_mapping.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.vocab_overlap_mapping import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DETECTOR_LIMITATIONS,
    WIRED_SURFACES,
    VocabOverlapMappingFailure,
    evaluate_vocab_overlap_mapping,
    export_vom_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
    strict_loads,
)

VOM_MANIFEST_SCHEMA = "portal_core.vom_manifest/1"
VOM_FACET_SCHEMA = "portal_core.vom/1"
VOM_REPORT_SCHEMA = "portal_core.vom_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "mapping_set_id",
        "surface",
        "ontology_record_kind",
        "rule_ids",
        "inventory",
        "reference_inventory",
        "source_terms",
        "target_terms",
        "source_vocabularies",
        "target_vocabularies",
        "mappings",
        "evidence_records",
        "provenance_records",
        "unmapped_terms",
        "unknown_terms",
        "stale_records",
        "cycle_records",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "no_gaps_claimed",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise VocabOverlapMappingFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def _pack_portal_bundle(envelopes: list[dict[str, Any]], *, case_id: str) -> dict[str, Any]:
    body = {
        "schema": "portal_core.bundle/2",
        "case_id": case_id,
        "envelope_count": len(envelopes),
        "envelopes": envelopes,
    }
    return {
        "bundle_id": "portalb:" + sha256_hex(canonical_json(body)),
        **body,
    }


def evaluate_vom_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case vocabulary overlap mapping manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise VocabOverlapMappingFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise VocabOverlapMappingFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != VOM_MANIFEST_SCHEMA:
        raise VocabOverlapMappingFailure("invalid_manifest_schema", f"schema must be {VOM_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise VocabOverlapMappingFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise VocabOverlapMappingFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise VocabOverlapMappingFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "repo-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise VocabOverlapMappingFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise VocabOverlapMappingFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise VocabOverlapMappingFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "mapping_set_id" not in c:
            raise VocabOverlapMappingFailure("invalid_case", f"cases[{idx}] missing mapping_set_id")
        msid = _require_strict_str(c["mapping_set_id"], f"cases[{idx}].mapping_set_id")
        if msid in seen_ids:
            raise VocabOverlapMappingFailure("duplicate_mapping_set_id", f"Duplicate mapping_set_id in manifest: {msid!r}")
        seen_ids.add(msid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise VocabOverlapMappingFailure("unsupported_surface", f"{msid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "mapping_set_id": msid,
            "as_of_utc": eff_as_of,
            "ontology_record_kind": c.get("ontology_record_kind", "ontology_data"),
            "rule_ids": c.get("rule_ids"),
            "inventory": c.get("inventory"),
            "reference_inventory": c.get("reference_inventory"),
            "source_terms": c.get("source_terms"),
            "target_terms": c.get("target_terms"),
            "source_vocabularies": c.get("source_vocabularies"),
            "target_vocabularies": c.get("target_vocabularies"),
            "mappings": c.get("mappings"),
            "evidence_records": c.get("evidence_records"),
            "provenance_records": c.get("provenance_records"),
            "unmapped_terms": c.get("unmapped_terms"),
            "unknown_terms": c.get("unknown_terms"),
            "stale_records": c.get("stale_records"),
            "cycle_records": c.get("cycle_records"),
            "policy": c.get("policy"),
            "reference_policy": c.get("reference_policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
            "no_gaps_claimed": c.get("no_gaps_claimed", False),
        }
        report = evaluate_vocab_overlap_mapping(**src_kwargs)
        kg = export_vom_kg_triples(report, verify_source=src_kwargs)
        proj = {
            "portal_hub": project_to_portal_hub(report, verify_source=src_kwargs),
            "model_gateway": project_to_model_gateway(report, verify_source=src_kwargs),
            "policy_compile": project_to_policy_compile(report, verify_source=src_kwargs),
        }
        combined_triples.extend(kg["triples"])
        case_results.append(
            {
                "mapping_set_id": msid,
                "surface": surface,
                "verdict": report["verdict"],
                "coverage_denominator": report["coverage_denominator"],
                "kind_counts": report["kind_counts"],
                "mapped_source_term_ids": report["mapped_source_term_ids"],
                "unmapped_source_term_ids": report["unmapped_source_term_ids"],
                "unknown_source_term_ids": report["unknown_source_term_ids"],
                "candidate_mapping_ids": report["candidate_mapping_ids"],
                "stale_mapping_ids": report["stale_mapping_ids"],
                "detected_cycles": report["detected_cycles"],
                "non_transitive_chains": report["non_transitive_chains"],
                "denominator": report["denominator"],
                "refusals": report["refusals"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "caveats": report["caveats"],
                "evaluation_seal": report["evaluation_seal"],
                "export_verification": kg["export_verification"],
                "source_binding_verified": True,
                "surfaces": proj,
                "report": report,
                "absence_claimable": False,
            }
        )

    verdict_counts: dict[str, int] = {}
    for res in case_results:
        v = res["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    return {
        "schema": VOM_FACET_SCHEMA,
        "case_id": case_id,
        "as_of_utc": eff_as_of,
        "node_id": node_id,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
        "kg_triples": {
            "schema": "vom.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "export_verification": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_vom_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for vocabulary overlap mappings."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Vocabulary overlap mapping manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="vocab_overlap_mapping")
    manifest = strict_loads(raw_text)
    evaluated = evaluate_vom_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="vom_manifest",
        facets={"vocab_overlap_mapping": {"schema": VOM_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "mapping_set_id": c["mapping_set_id"],
            "surface": c["surface"],
            "verdict": c["verdict"],
            "total_source_terms": c["coverage_denominator"]["total_source_terms"],
            "mapped_source_terms": c["coverage_denominator"]["mapped_source_terms"],
            "unmapped_source_terms": c["coverage_denominator"]["unmapped_source_terms"],
            "unknown_source_terms": c["coverage_denominator"]["unknown_source_terms"],
            "stale_mapping_count": c["coverage_denominator"]["stale_mapping_count"],
            "detected_cycle_count": c["coverage_denominator"]["detected_cycle_count"],
            "non_transitive_chain_count": c["coverage_denominator"]["non_transitive_chain_count"],
            "evaluation_seal": c["evaluation_seal"],
            "export_verification": c["export_verification"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": VOM_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": evaluated["case_id"],
        "as_of_utc": evaluated["as_of_utc"],
        "detail": detail,
        "case_count": evaluated["case_count"],
        "verdict_counts": evaluated["verdict_counts"],
        "wired_surfaces": evaluated["wired_surfaces"],
        "de_scoped_surfaces": evaluated["de_scoped_surfaces"],
        "unwired_surfaces_status": evaluated["unwired_surfaces_status"],
        "offline_records_only": True,
        "live_probe_executed": False,
        "absence_claimable": False,
        "bundle_id": bundle["bundle_id"],
        "cases": summary_cases if detail == "summary" else evaluated["cases"],
    }
    if detail == "complete":
        out["kg_triples"] = evaluated["kg_triples"]
        out["bundle"] = bundle
        out["limitations"] = evaluated["limitations"]
    return out
