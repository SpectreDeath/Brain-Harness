"""Portal-Hub core seam for Dasel #8 selector dialect / version migration honesty.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified migration verdicts, trap/diff/untranslatable counts, and ``absence_claimable: false``.
2. ``model_gateway`` — tracks declared dialects, versions, per-version counts, and selector denominators.
3. ``policy_compile`` — gates migration policy safety on zero blocked/unknown/untranslatable/trap cases.

De-scoped surfaces & parsers (unwired, pending separate bounds decision):
``dasel_go_binary``, ``yaml_hcl_kdl_parsers``, ``live_selector_migration_runtime``.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "selector_dialect_migration.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.selector_dialect_migration import (  # noqa: E402
    DE_SCOPED_SURFACES,
    NON_STDLIB_DESCOPED_FORMATS,
    WIRED_SURFACES,
    SelectorDialectMigrationFailure,
    evaluate_selector_dialect_migration,
    export_sdm_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
)

SDM_MANIFEST_SCHEMA = "portal_core.sdm_manifest/1"
SDM_FACET_SCHEMA = "portal_core.sdm/1"
SDM_REPORT_SCHEMA = "portal_core.sdm_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "migration_run_id",
        "surface",
        "inventory",
        "dialects",
        "versions",
        "selectors",
        "constructs",
        "translated_selectors",
        "partial_selectors",
        "blocked_selectors",
        "untranslatable_constructs",
        "traps",
        "fixture_documents",
        "semantic_differences",
        "unknown_dialects",
        "policy",
        "reference_inventory",
        "declared_label",
        "declared_scope",
    }
)


def _strict_loads(text: str) -> Any:
    def _reject_const(val: str) -> Any:
        raise SelectorDialectMigrationFailure(f"Non-standard JSON constant refused: {val}")

    return json.loads(text, parse_constant=_reject_const)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SelectorDialectMigrationFailure(f"{field} must be a non-empty strict str")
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


def evaluate_sdm_manifest(manifest: dict[str, Any], *, as_of_utc: str | None = None) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise SelectorDialectMigrationFailure("manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SelectorDialectMigrationFailure(f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != SDM_MANIFEST_SCHEMA:
        raise SelectorDialectMigrationFailure(f"schema must be {SDM_MANIFEST_SCHEMA!r}")
    case_id = _require_strict_str(manifest.get("case_id"), "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SelectorDialectMigrationFailure("manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of.strip():
        raise SelectorDialectMigrationFailure("manifest requires as_of_utc")
    node_id = _require_strict_str(manifest.get("node_id") or "node-portal-hub-1", "manifest.node_id")

    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise SelectorDialectMigrationFailure("manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    verdict_counts: dict[str, int] = {}
    all_triples: list[dict[str, str]] = []
    envelopes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, c in enumerate(raw_cases):
        if not isinstance(c, dict):
            raise SelectorDialectMigrationFailure(f"manifest.cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SelectorDialectMigrationFailure(f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        surface = c.get("surface", "portal_hub")
        if surface not in WIRED_SURFACES:
            raise SelectorDialectMigrationFailure(f"cases[{idx}].surface unsupported surface: {surface!r}")
        kwargs = {k: v for k, v in c.items() if k != "surface"}
        kwargs["as_of_utc"] = eff_as_of
        rep = evaluate_selector_dialect_migration(**kwargs)
        rid = rep["migration_run_id"]
        if rid in seen_ids:
            raise SelectorDialectMigrationFailure(f"Duplicate migration_run_id in manifest: {rid}")
        seen_ids.add(rid)

        p_hub = project_to_portal_hub(rep, source_kwargs=kwargs)
        m_gw = project_to_model_gateway(rep, source_kwargs=kwargs)
        p_cmp = project_to_policy_compile(rep, source_kwargs=kwargs)
        kg = export_sdm_kg_triples(rep, source_kwargs=kwargs)
        all_triples.extend(kg["triples"])

        v = rep["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        case_results.append(
            {
                "migration_run_id": rid,
                "verdict": v,
                "complete": rep["complete"],
                "equivalent_in_migrated_scope": rep["equivalent_in_migrated_scope"],
                "absence_claimable": False,
                "denominator": rep["denominator"],
                "version_counts": rep["version_counts"],
                "refusals": rep["refusals"],
                "reasons": rep["reasons"],
                "contradictions": rep["contradictions"],
                "report_seal": rep["report_seal"],
                "surfaces": {
                    "portal_hub": p_hub,
                    "model_gateway": m_gw,
                    "policy_compile": p_cmp,
                },
            }
        )
        envelopes.append(
            make_envelope(
                target_path=f"sdm:{rid}",
                detected_kind="selector_dialect_migration",
                facets={
                    SDM_FACET_SCHEMA: {
                        "migration_run_id": rid,
                        "verdict": v,
                        "complete": rep["complete"],
                        "absence_claimable": False,
                        "report_seal": rep["report_seal"],
                    }
                },
            )
        )

    bundle = _pack_portal_bundle(envelopes, case_id=case_id)
    kg_out = {
        "schema": "portal_core.sdm_kg_triples/1",
        "port": "kg_triples/1",
        "verification_mode": "source_rederived",
        "source_binding_verified": True,
        "absence_claimable": False,
        "triple_count": len(all_triples),
        "triples": all_triples,
    }
    return {
        "schema": SDM_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": case_id,
        "node_id": node_id,
        "as_of_utc": eff_as_of,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
        "offline_records_only": True,
        "live_migration_executed": False,
        "absence_claimable": False,
        "bundle_id": bundle["bundle_id"],
        "bundle": bundle,
        "cases": case_results,
        "kg_triples": kg_out,
    }


def run_sdm_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(manifest_path)
    if str(p).startswith("conn:"):
        from .connections import resolve_connection_ref

        p = Path(resolve_connection_ref(str(p)))
    if not p.is_file():
        raise TargetFailure("io", f"SDM manifest not found: {p}", operation="run_sdm_manifest")
    raw = p.read_bytes()
    if len(raw) > b.max_bytes:
        raise TargetFailure("budget", f"SDM manifest exceeds {b.max_bytes} bytes", operation="run_sdm_manifest")
    manifest = _strict_loads(raw.decode("utf-8"))
    report = evaluate_sdm_manifest(manifest, as_of_utc=as_of_utc)
    if detail == "summary":
        return {
            k: v
            for k, v in report.items()
            if k not in ("bundle", "kg_triples")
        }
    return report
