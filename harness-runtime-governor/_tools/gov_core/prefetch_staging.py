"""Runtime-governor core seam for Strata #5 DAG lookahead / prefetch staging.

Wires two live offline staging surfaces:
1. ``dag_runner_lookahead`` — bounded lookahead staging of declared ``conn:`` /
   input needs for the next DAG step(s) (aligned with ``_compose.dag_runner.build_dag_prefetch_plan``).
2. ``knowledge_mount_prefetch`` — bounded read-only knowledge mount staging with
   digest staleness checks and threshold-gated chunked ingestion.

De-scoped (unwired) surfaces: ``live_gpu_expert_prefetch``,
``live_network_http_prefetch``, ``live_tool_subprocess_prewarm``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_bytes

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "prefetch_staging.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.prefetch_staging import (  # noqa: E402
    DE_SCOPED_SURFACES,
    PREFETCH_STAGING_LIMITATIONS,
    WIRED_SURFACES,
    PrefetchStagingFailure,
    evaluate_prefetch_staging,
    export_prefetch_staging_kg_triples,
    project_to_dag_runner_prefetch,
    project_to_knowledge_mount_prefetch,
    strict_loads,
)

PREFETCH_STAGING_MANIFEST_SCHEMA = "gov_core.prefetch_staging_manifest/1"
PREFETCH_STAGING_FACET_SCHEMA = "gov_core.prefetch_staging/1"
PREFETCH_STAGING_PIPELINE_REPORT_SCHEMA = "gov_core.prefetch_staging_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "case_id",
        "recipe_id",
        "recipe_class",
        "surface",
        "capability_id",
        "steps",
        "staging_items",
        "ingestion_bytes",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise PrefetchStagingFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_prefetch_staging_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case prefetch-staging manifest across wired surfaces and emit source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise PrefetchStagingFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise PrefetchStagingFailure("unknown_key", f"Unknown key(s) in prefetch-staging manifest: {unknown_manifest}")
    if manifest.get("schema") != PREFETCH_STAGING_MANIFEST_SCHEMA:
        raise PrefetchStagingFailure("invalid_manifest_schema", f"schema must be {PREFETCH_STAGING_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise PrefetchStagingFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise PrefetchStagingFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise PrefetchStagingFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise PrefetchStagingFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise PrefetchStagingFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise PrefetchStagingFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "case_id" not in c:
            raise PrefetchStagingFailure("invalid_case", f"cases[{idx}] missing case_id")
        cid = _require_strict_str(c["case_id"], f"cases[{idx}].case_id")
        if cid in seen_case_ids:
            raise PrefetchStagingFailure("duplicate_case_id", f"Duplicate case_id in manifest: {cid!r}")
        seen_case_ids.add(cid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "dag_runner_lookahead"
        )
        if surface not in WIRED_SURFACES:
            raise PrefetchStagingFailure("unsupported_surface", f"{cid}: unsupported surface {surface!r}")

        rid = _require_strict_str(c["recipe_id"], f"cases[{idx}].recipe_id") if c.get("recipe_id") is not None else None
        rclass = (
            _require_strict_str(c["recipe_class"], f"cases[{idx}].recipe_class")
            if c.get("recipe_class") is not None
            else "default_class"
        )
        cap_id = (
            _require_strict_str(c["capability_id"], f"cases[{idx}].capability_id")
            if ("capability_id" in c and c["capability_id"] is not None)
            else None
        )

        verify_source = {
            "case_id": cid,
            "recipe_id": rid,
            "recipe_class": rclass,
            "surface": surface,
            "fleet_id": fleet_id,
            "capability_id": cap_id,
            "as_of_utc": eff_as_of,
            "steps": c.get("steps"),
            "staging_items": c.get("staging_items"),
            "ingestion_bytes": c.get("ingestion_bytes"),
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_prefetch_staging(**verify_source)
        kg_obj = export_prefetch_staging_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "recipe_id": report["recipe_id"],
                "recipe_class": report["recipe_class"],
                "surface": surface,
                "verdict": report["verdict"],
                "prefetch_enabled": report["prefetch_enabled"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "staged_count": report["staged_count"],
                "used_count": report["used_count"],
                "unused_count": report["unused_count"],
                "stale_discarded_count": report["stale_discarded_count"],
                "unsealed_count": report["unsealed_count"],
                "missing_use_digest_count": report["missing_use_digest_count"],
                "duplicate_no_credit_count": report["duplicate_no_credit_count"],
                "undeclared_not_staged_count": report["undeclared_not_staged_count"],
                "waste_count": report["waste_count"],
                "total_staged_bytes": report["total_staged_bytes"],
                "used_bytes": report["used_bytes"],
                "waste_bytes": report["waste_bytes"],
                "total_staging_ms": report["total_staging_ms"],
                "hit_rate": report["hit_rate"],
                "hit_rate_interval": report["hit_rate_interval"],
                "ingestion_plan": report["ingestion_plan"],
                "dag_runner_projection": project_to_dag_runner_prefetch(report),
                "knowledge_mount_projection": project_to_knowledge_mount_prefetch(report),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": PREFETCH_STAGING_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PREFETCH_STAGING_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="prefetch_staging",
        facets={
            "prefetch_staging": make_facet(
                "prefetch_staging",
                facet_data,
                coverage=CoverageDeclaration(scope="prefetch_staging", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("prefetch_staging", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="DAG lookahead / prefetch staging evaluations across dag_runner_lookahead and knowledge_mount_prefetch (Strata #5)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": PREFETCH_STAGING_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_prefetch_staging_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_prefetch_staging_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_prefetch_staging_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, PrefetchStagingFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_prefetch_staging_manifest", path=str(mp)) from exc
