"""Portal-Hub core seam for Onto #8 relation-as-entity provenance.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified provenance completion, denominators, and lifecycle counts.
2. ``model_gateway`` — tracks provenanced-use gating, partial/candidate/retracted edges, and conflicts.
3. ``policy_compile`` — enforces policy floors, edge kinds, cascaded retractions, and refusals.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_prov_o_sparql_store``, ``live_onto_explorer_edge_fetch``,
``live_temporal_stream_ingestor``, ``live_federated_retraction_broker``.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "relation_provenance_entity.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.relation_provenance_entity import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DETECTOR_LIMITATIONS,
    WIRED_SURFACES,
    RelationProvenanceEntityFailure,
    evaluate_relation_provenance,
    export_rpe_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
)

RPE_MANIFEST_SCHEMA = "portal_core.rpe_manifest/1"
RPE_FACET_SCHEMA = "portal_core.rpe/1"
RPE_REPORT_SCHEMA = "portal_core.rpe_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "audit_id",
        "surface",
        "ontology_record_kind",
        "rule_ids",
        "inventory",
        "reference_inventory",
        "terms",
        "sources",
        "agents",
        "activities",
        "provenance_records",
        "valid_times",
        "learned_times",
        "edges",
        "retractions",
        "temporal_conflicts",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "no_conflicts_claimed",
    }
)


def _strict_loads(text: str) -> Any:
    def _reject_const(val: str) -> Any:
        raise RelationProvenanceEntityFailure("bound_error", f"Non-standard JSON constant refused: {val}")

    return json.loads(text, parse_constant=_reject_const)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise RelationProvenanceEntityFailure("schema_error", f"{field} must be a non-empty strict str")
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


def evaluate_rpe_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case relation-as-entity provenance manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise RelationProvenanceEntityFailure("schema_error", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise RelationProvenanceEntityFailure("schema_error", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != RPE_MANIFEST_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"schema must be {RPE_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise RelationProvenanceEntityFailure("schema_error", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise RelationProvenanceEntityFailure("schema_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise RelationProvenanceEntityFailure("schema_error", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "repo-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise RelationProvenanceEntityFailure("schema_error", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise RelationProvenanceEntityFailure("schema_error", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise RelationProvenanceEntityFailure("schema_error", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "audit_id" not in c:
            raise RelationProvenanceEntityFailure("schema_error", f"cases[{idx}] missing audit_id")
        aid = _require_strict_str(c["audit_id"], f"cases[{idx}].audit_id")
        if aid in seen_ids:
            raise RelationProvenanceEntityFailure("schema_error", f"Duplicate audit_id in manifest: {aid!r}")
        seen_ids.add(aid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise RelationProvenanceEntityFailure("policy_error", f"{aid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "audit_id": aid,
            "as_of_utc": eff_as_of,
            "ontology_record_kind": c.get("ontology_record_kind", "ontology_data"),
            "rule_ids": c.get("rule_ids", ()),
            "inventory": c.get("inventory"),
            "reference_inventory": c.get("reference_inventory"),
            "terms": c.get("terms"),
            "sources": c.get("sources"),
            "agents": c.get("agents"),
            "activities": c.get("activities"),
            "provenance_records": c.get("provenance_records"),
            "valid_times": c.get("valid_times"),
            "learned_times": c.get("learned_times"),
            "edges": c.get("edges"),
            "retractions": c.get("retractions"),
            "temporal_conflicts": c.get("temporal_conflicts"),
            "policy": c.get("policy"),
            "reference_policy": c.get("reference_policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
            "no_conflicts_claimed": c.get("no_conflicts_claimed", False),
        }
        report = evaluate_relation_provenance(**src_kwargs)
        kg = export_rpe_kg_triples(report, verify_source=src_kwargs)
        proj = {
            "portal_hub": project_to_portal_hub(report, verify_source=src_kwargs),
            "model_gateway": project_to_model_gateway(report, verify_source=src_kwargs),
            "policy_compile": project_to_policy_compile(report, verify_source=src_kwargs),
        }
        combined_triples.extend(kg["triples"])
        case_results.append(
            {
                "audit_id": aid,
                "surface": surface,
                "verdict": report["verdict"],
                "coverage_denominator": report["coverage_denominator"],
                "edge_kind_counts": report["edge_kind_counts"],
                "lifecycle_counts": report["lifecycle_counts"],
                "partial_edge_ids": report["partial_edge_ids"],
                "candidate_edge_ids": report["candidate_edge_ids"],
                "unknown_validity_edge_ids": report["unknown_validity_edge_ids"],
                "retracted_edge_ids": report["retracted_edge_ids"],
                "cascaded_retraction_edge_ids": report["cascaded_retraction_edge_ids"],
                "conflict_ids": report["conflict_ids"],
                "denominator": report["denominator"],
                "refusals": report["refusals"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "caveats": report["caveats"],
                "report_seal": report["report_seal"],
                "verification_mode": kg["verification_mode"],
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
        "schema": RPE_FACET_SCHEMA,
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
            "schema": "rpe.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "verification_mode": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_rpe_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for relation-as-entity provenance."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Relation provenance entity manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="relation_provenance_entity")
    manifest = _strict_loads(raw_text)
    evaluated = evaluate_rpe_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="rpe_manifest",
        facets={"relation_provenance_entity": {"schema": RPE_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "audit_id": c["audit_id"],
            "surface": c["surface"],
            "verdict": c["verdict"],
            "total_edges": c["coverage_denominator"]["total_edges"],
            "provenanced_edges": c["coverage_denominator"]["provenanced_edges"],
            "partial_edges": c["coverage_denominator"]["partial_edges"],
            "candidate_edges": c["coverage_denominator"]["candidate_edges"],
            "unknown_validity_edges": c["coverage_denominator"]["unknown_validity_edges"],
            "retracted_edges": c["coverage_denominator"]["retracted_edges"],
            "cascaded_retraction_edges": c["coverage_denominator"]["cascaded_retraction_edges"],
            "temporal_conflict_count": c["coverage_denominator"]["temporal_conflict_count"],
            "report_seal": c["report_seal"],
            "verification_mode": c["verification_mode"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": RPE_REPORT_SCHEMA,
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
