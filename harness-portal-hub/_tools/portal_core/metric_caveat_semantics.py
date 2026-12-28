"""Portal-Hub core seam for Medallion #7 metric definitions with caveats and unknown-cause nulling.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks usable caveated metrics and honest unknown-cause nullings (value + caveat inseparable).
2. ``model_gateway`` — gates whether a metric is safe to serve and requires caveats and null reasons to travel with it.
3. ``policy_compile`` — enforces policy floors, stripped-caveat refusal, unknown-excluded-from-denominator refusal, known-subset-whole refusal, definition-drift merge refusal, regime-mix merge refusal, and nulling counts.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_semantic_layer_catalog``, ``live_bi_metric_store``,
``live_spark_metric_pipeline``, ``live_iceberg_stats_collector``,
``live_llm_metric_explainer``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "metric_caveat_semantics.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.metric_caveat_semantics import (  # noqa: E402
    DE_SCOPED_SURFACES,
    METRIC_CAVEAT_LIMITATIONS,
    WIRED_SURFACES,
    MetricCaveatFailure,
    evaluate_metric_caveat_semantics,
    export_metric_caveat_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
    strict_loads,
)

METRIC_CAVEAT_MANIFEST_SCHEMA = "portal_core.metric_caveat_semantics_manifest/1"
METRIC_CAVEAT_FACET_SCHEMA = "portal_core.metric_caveat_semantics/1"
METRIC_CAVEAT_REPORT_SCHEMA = "portal_core.metric_caveat_semantics_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "definitions",
        "caveats",
        "observations",
        "aggregates",
        "policy",
        "declared_label",
        "declared_scope",
        "declared_total_metrics",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise MetricCaveatFailure("type_error", f"{field} must be a non-empty strict str")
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


def evaluate_metric_caveat_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case metric caveat semantics manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise MetricCaveatFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise MetricCaveatFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != METRIC_CAVEAT_MANIFEST_SCHEMA:
        raise MetricCaveatFailure("invalid_manifest_schema", f"schema must be {METRIC_CAVEAT_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise MetricCaveatFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise MetricCaveatFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise MetricCaveatFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "node-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise MetricCaveatFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise MetricCaveatFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise MetricCaveatFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise MetricCaveatFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise MetricCaveatFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise MetricCaveatFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "run_id": rid,
            "surface": surface,
            "node_id": node_id,
            "definitions": c.get("definitions"),
            "caveats": c.get("caveats"),
            "observations": c.get("observations"),
            "aggregates": c.get("aggregates"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
            "declared_total_metrics": c.get("declared_total_metrics"),
        }
        report = evaluate_metric_caveat_semantics(**src_kwargs)
        kg = export_metric_caveat_kg_triples(report, verify_source=src_kwargs)
        proj = {
            "portal_hub": project_to_portal_hub(report, verify_source=src_kwargs),
            "model_gateway": project_to_model_gateway(report, verify_source=src_kwargs),
            "policy_compile": project_to_policy_compile(report, verify_source=src_kwargs),
        }
        combined_triples.extend(kg["triples"])
        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "partial": report["partial"],
                "is_stale": report["is_stale"],
                "distinct_metric_keys": report["distinct_metric_keys"],
                "observation_audits": report["observation_audits"],
                "aggregate_audits": report["aggregate_audits"],
                "denominator": report["denominator"],
                "refusals": report["refusals"],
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
    for cr in case_results:
        v = cr["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    return {
        "schema": METRIC_CAVEAT_FACET_SCHEMA,
        "case_id": case_id,
        "as_of_utc": eff_as_of,
        "node_id": node_id,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(METRIC_CAVEAT_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_connectors_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
        "kg_triples": {
            "schema": "metric_caveat_semantics.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "export_verification": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_metric_caveat_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for metric caveat semantics."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Metric caveat semantics manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="metric_caveat_semantics")
    manifest = strict_loads(raw_text)
    evaluated = evaluate_metric_caveat_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="metric_caveat_semantics_manifest",
        facets={"metric_caveat_semantics": {"schema": METRIC_CAVEAT_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "run_id": c["run_id"],
            "surface": c["surface"],
            "verdict": c["verdict"],
            "claim_blocked": c["claim_blocked"],
            "partial": c["partial"],
            "nulled_metric_count": c["denominator"]["nulled_metric_count"],
            "regime_mismatch_count": c["denominator"]["regime_mismatch_count"],
            "caveat_stripped_count": c["denominator"]["caveat_stripped_count"],
            "unknown_excluded_count": c["denominator"]["unknown_excluded_count"],
            "known_subset_whole_count": c["denominator"]["known_subset_whole_count"],
            "definition_drift_merge_count": c["denominator"]["definition_drift_merge_count"],
            "evaluation_seal": c["evaluation_seal"],
            "export_verification": c["export_verification"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": METRIC_CAVEAT_REPORT_SCHEMA,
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
        "live_connectors_executed": False,
        "absence_claimable": False,
        "bundle_id": bundle["bundle_id"],
        "cases": summary_cases if detail == "summary" else evaluated["cases"],
        "kg_triples": evaluated["kg_triples"],
    }
    if detail == "complete":
        out["bundle"] = bundle
        out["limitations"] = evaluated["limitations"]
    return out
