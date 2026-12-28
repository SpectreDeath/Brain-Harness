"""Portal-Hub core seam for Medallion #5 snapshot as-of query and before/after diff.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks as-of query usability and confirmed no-change writes (no new snapshot).
2. ``model_gateway`` — gates time-travel answer safety and mixed-age caveats.
3. ``policy_compile`` — enforces policy floors, parent-chain integrity, future-snapshot refusal, no-change snapshot refusal, and supplied-diff mismatch counts.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_iceberg_rest_catalog``, ``live_delta_transaction_log``,
``live_nessie_branch_catalog``, ``live_spark_time_travel_query``,
``live_kafka_compacted_topic_log``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "snapshot_asof.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.snapshot_asof import (  # noqa: E402
    DE_SCOPED_SURFACES,
    SNAPSHOT_ASOF_LIMITATIONS,
    WIRED_SURFACES,
    SnapshotAsOfFailure,
    evaluate_snapshot_asof,
    export_snapshot_asof_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
    strict_loads,
)

SNAPSHOT_ASOF_MANIFEST_SCHEMA = "portal_core.snapshot_asof_manifest/1"
SNAPSHOT_ASOF_FACET_SCHEMA = "portal_core.snapshot_asof/1"
SNAPSHOT_ASOF_REPORT_SCHEMA = "portal_core.snapshot_asof_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "snapshots",
        "current_pointers",
        "write_events",
        "query",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SnapshotAsOfFailure("type_error", f"{field} must be a non-empty strict str")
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


def evaluate_snapshot_asof_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case snapshot as-of manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise SnapshotAsOfFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != SNAPSHOT_ASOF_MANIFEST_SCHEMA:
        raise SnapshotAsOfFailure("invalid_manifest_schema", f"schema must be {SNAPSHOT_ASOF_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise SnapshotAsOfFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SnapshotAsOfFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise SnapshotAsOfFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "node-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise SnapshotAsOfFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise SnapshotAsOfFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SnapshotAsOfFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise SnapshotAsOfFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise SnapshotAsOfFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise SnapshotAsOfFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "run_id": rid,
            "surface": surface,
            "node_id": node_id,
            "snapshots": c.get("snapshots"),
            "current_pointers": c.get("current_pointers"),
            "write_events": c.get("write_events"),
            "query": c.get("query"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_snapshot_asof(**src_kwargs)
        kg = export_snapshot_asof_kg_triples(report, verify_source=src_kwargs)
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
                "query_id": report["query_id"],
                "query_mode": report["query_mode"],
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "partial": report["partial"],
                "is_stale": report["is_stale"],
                "mixed_age_sources": report["mixed_age_sources"],
                "single_instant_consistent": report["single_instant_consistent"],
                "age_spread_seconds": report["age_spread_seconds"],
                "no_new_snapshot": report["no_new_snapshot"],
                "source_resolutions": report["source_resolutions"],
                "diff_audit": report["diff_audit"],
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
        "schema": SNAPSHOT_ASOF_FACET_SCHEMA,
        "case_id": case_id,
        "as_of_utc": eff_as_of,
        "node_id": node_id,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SNAPSHOT_ASOF_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_connectors_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
        "kg_triples": {
            "schema": "snapshot_asof.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "export_verification": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_snapshot_asof_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for snapshot as-of."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Snapshot as-of manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="snapshot_asof")
    manifest = strict_loads(raw_text)
    evaluated = evaluate_snapshot_asof_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="snapshot_asof_manifest",
        facets={"snapshot_asof": {"schema": SNAPSHOT_ASOF_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "run_id": c["run_id"],
            "surface": c["surface"],
            "query_id": c["query_id"],
            "query_mode": c["query_mode"],
            "verdict": c["verdict"],
            "claim_blocked": c["claim_blocked"],
            "partial": c["partial"],
            "mixed_age_sources": c["mixed_age_sources"],
            "single_instant_consistent": c["single_instant_consistent"],
            "age_spread_seconds": c["age_spread_seconds"],
            "no_new_snapshot": c["no_new_snapshot"],
            "resolved_active_count": c["denominator"]["resolved_active_count"],
            "resolved_unknown_count": c["denominator"]["resolved_unknown_count"],
            "expired_or_compacted_count": c["denominator"]["expired_or_compacted_count"],
            "diff_added_count": c["diff_audit"]["added_count"],
            "diff_removed_count": c["diff_audit"]["removed_count"],
            "diff_changed_count": c["diff_audit"]["changed_count"],
            "evaluation_seal": c["evaluation_seal"],
            "export_verification": c["export_verification"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": SNAPSHOT_ASOF_REPORT_SCHEMA,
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
