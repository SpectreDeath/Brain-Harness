"""Portal-Hub core seam for Onto #7 guardrail checker placement (door vs ledger).

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified placement completion, coverage denominators, and boundary status.
2. ``model_gateway`` — tracks action dispatch gating, blocked actions, and missing checker boundaries.
3. ``policy_compile`` — enforces policy floors, placement counts, unplaced constraints, and refusals.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_runtime_tool_hook_interceptor``, ``live_onto_explorer_checker_fetch``,
``live_shacl_sparql_closed_validator``, ``live_fleet_permission_daemon``.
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
if (_REPO_ROOT / "_compose" / "guardrail_checker_placement.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.guardrail_checker_placement import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DETECTOR_LIMITATIONS,
    WIRED_SURFACES,
    GuardrailCheckerPlacementFailure,
    evaluate_guardrail_checker_placement,
    export_gcp_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
)

GCP_MANIFEST_SCHEMA = "portal_core.gcp_manifest/1"
GCP_FACET_SCHEMA = "portal_core.gcp/1"
GCP_REPORT_SCHEMA = "portal_core.gcp_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "audit_id",
        "surface",
        "ontology_record_kind",
        "rule_ids",
        "inventory",
        "reference_inventory",
        "constraints",
        "placements",
        "closed_checks",
        "checked_facts",
        "missing_facts",
        "cardinalities",
        "merge_candidates",
        "boundaries",
        "violations",
        "unknowns",
        "action_calls",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "no_violations_claimed",
    }
)


def _strict_loads(text: str) -> Any:
    def _reject_const(val: str) -> Any:
        raise GuardrailCheckerPlacementFailure("bound_error", f"Non-standard JSON constant refused: {val}")

    return json.loads(text, parse_constant=_reject_const)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise GuardrailCheckerPlacementFailure("schema_error", f"{field} must be a non-empty strict str")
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


def evaluate_gcp_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case guardrail checker placement manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise GuardrailCheckerPlacementFailure("schema_error", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise GuardrailCheckerPlacementFailure("schema_error", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != GCP_MANIFEST_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"schema must be {GCP_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise GuardrailCheckerPlacementFailure("schema_error", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise GuardrailCheckerPlacementFailure("schema_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise GuardrailCheckerPlacementFailure("schema_error", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "repo-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise GuardrailCheckerPlacementFailure("schema_error", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise GuardrailCheckerPlacementFailure("schema_error", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise GuardrailCheckerPlacementFailure("schema_error", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "audit_id" not in c:
            raise GuardrailCheckerPlacementFailure("schema_error", f"cases[{idx}] missing audit_id")
        aid = _require_strict_str(c["audit_id"], f"cases[{idx}].audit_id")
        if aid in seen_ids:
            raise GuardrailCheckerPlacementFailure("schema_error", f"Duplicate audit_id in manifest: {aid!r}")
        seen_ids.add(aid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise GuardrailCheckerPlacementFailure("policy_error", f"{aid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "audit_id": aid,
            "as_of_utc": eff_as_of,
            "ontology_record_kind": c.get("ontology_record_kind", "ontology_data"),
            "rule_ids": c.get("rule_ids", ()),
            "inventory": c.get("inventory"),
            "reference_inventory": c.get("reference_inventory"),
            "constraints": c.get("constraints"),
            "placements": c.get("placements"),
            "closed_checks": c.get("closed_checks"),
            "checked_facts": c.get("checked_facts"),
            "missing_facts": c.get("missing_facts"),
            "cardinalities": c.get("cardinalities"),
            "merge_candidates": c.get("merge_candidates"),
            "boundaries": c.get("boundaries"),
            "violations": c.get("violations"),
            "unknowns": c.get("unknowns"),
            "action_calls": c.get("action_calls"),
            "policy": c.get("policy"),
            "reference_policy": c.get("reference_policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
            "no_violations_claimed": c.get("no_violations_claimed", False),
        }
        report = evaluate_guardrail_checker_placement(**src_kwargs)
        kg = export_gcp_kg_triples(report, verify_source=src_kwargs)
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
                "placement_counts": report["placement_counts"],
                "boundary_coverage": report["boundary_coverage"],
                "unchecked_boundary_ids": report["unchecked_boundary_ids"],
                "missing_checker_boundary_ids": report["missing_checker_boundary_ids"],
                "merge_candidate_ids": report["merge_candidate_ids"],
                "blocked_action_ids": report["blocked_action_ids"],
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
        "schema": GCP_FACET_SCHEMA,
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
            "schema": "gcp.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "verification_mode": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_gcp_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for guardrail checker placement."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Guardrail checker placement manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="guardrail_checker_placement")
    manifest = _strict_loads(raw_text)
    evaluated = evaluate_gcp_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="gcp_manifest",
        facets={"guardrail_checker_placement": {"schema": GCP_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "audit_id": c["audit_id"],
            "surface": c["surface"],
            "verdict": c["verdict"],
            "total_constraints": c["coverage_denominator"]["total_constraints"],
            "placed_constraints": c["coverage_denominator"]["placed_constraints"],
            "active_loop_boundaries": c["coverage_denominator"]["active_loop_boundaries"],
            "unchecked_loop_boundaries": c["coverage_denominator"]["unchecked_loop_boundaries"],
            "missing_checker_boundaries": c["coverage_denominator"]["missing_checker_boundaries"],
            "merge_candidate_count": c["coverage_denominator"]["merge_candidate_count"],
            "blocked_action_count": c["coverage_denominator"]["blocked_action_count"],
            "report_seal": c["report_seal"],
            "verification_mode": c["verification_mode"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": GCP_REPORT_SCHEMA,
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
