"""Portal-Hub core seam for Dasel #2 unified selector with missing/null/empty denominator.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified selector completion and reconciled denominators.
2. ``model_gateway`` — gates selector-result consumption on verified source binding.
3. ``policy_compile`` — enforces policy floors, AST bounds, and non-stdlib unknowns.

De-scoped surfaces & parsers (unwired, pending separate bounds decision):
``dasel_go_binary``, ``yaml_hcl_kdl_parsers``, ``live_selector_runtime``.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "unified_selector.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.unified_selector import (  # noqa: E402
    DE_SCOPED_SURFACES,
    NON_STDLIB_DESCOPED_FORMATS,
    WIRED_SURFACES,
    UnifiedSelectorFailure,
    evaluate_unified_selector,
    export_us_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
)

US_MANIFEST_SCHEMA = "portal_core.us_manifest/1"
US_FACET_SCHEMA = "portal_core.us/1"
US_REPORT_SCHEMA = "portal_core.us_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "query_id",
        "surface",
        "selector_expr",
        "inventory",
        "reference_inventory",
        "formats",
        "ast_nodes",
        "documents",
        "matched_paths",
        "missing_records",
        "null_records",
        "empty_records",
        "wrong_type_records",
        "duplicate_key_records",
        "ambiguous_match_records",
        "parse_failure_records",
        "stale_digest_records",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "absence_claimed",
    }
)


def _strict_loads(text: str) -> Any:
    def _reject_const(val: str) -> Any:
        raise UnifiedSelectorFailure(f"Non-standard JSON constant refused: {val}")

    return json.loads(text, parse_constant=_reject_const)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise UnifiedSelectorFailure(f"{field} must be a non-empty strict str")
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


def evaluate_us_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case unified selector manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise UnifiedSelectorFailure("manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise UnifiedSelectorFailure(f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != US_MANIFEST_SCHEMA:
        raise UnifiedSelectorFailure(f"schema must be {US_MANIFEST_SCHEMA!r}")
    case_id = _require_strict_str(manifest.get("case_id"), "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise UnifiedSelectorFailure("manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of.strip():
        raise UnifiedSelectorFailure("manifest requires as_of_utc")
    node_id = _require_strict_str(manifest.get("node_id") or "node-portal-hub-1", "manifest.node_id")

    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise UnifiedSelectorFailure("manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    verdict_counts: dict[str, int] = {}
    all_triples: list[dict[str, str]] = []
    envelopes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, c in enumerate(raw_cases):
        if not isinstance(c, dict):
            raise UnifiedSelectorFailure(f"manifest.cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise UnifiedSelectorFailure(f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        surface = c.get("surface", "portal_hub")
        if surface not in WIRED_SURFACES:
            raise UnifiedSelectorFailure(f"cases[{idx}].surface unsupported surface: {surface!r}")
        kwargs = {k: v for k, v in c.items() if k != "surface"}
        kwargs["as_of_utc"] = eff_as_of
        rep = evaluate_unified_selector(**kwargs)
        qid = rep["query_id"]
        if qid in seen_ids:
            raise UnifiedSelectorFailure(f"Duplicate query_id in manifest: {qid}")
        seen_ids.add(qid)

        p_hub = project_to_portal_hub(rep, source_kwargs=kwargs)
        m_gw = project_to_model_gateway(rep, source_kwargs=kwargs)
        p_cmp = project_to_policy_compile(rep, source_kwargs=kwargs)
        kg = export_us_kg_triples(rep, source_kwargs=kwargs)
        all_triples.extend(kg["triples"])

        v = rep["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        case_results.append(
            {
                "query_id": qid,
                "verdict": v,
                "complete": rep["complete"],
                "absence_claimable": False,
                "denominator": rep["denominator"],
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
                target_path=f"us:{qid}",
                detected_kind="unified_selector",
                facets={
                    US_FACET_SCHEMA: {
                        "query_id": qid,
                        "verdict": v,
                        "absence_claimable": False,
                        "report_seal": rep["report_seal"],
                    }
                },
            )
        )

    bundle = _pack_portal_bundle(envelopes, case_id=case_id)
    kg_out = {
        "schema": "portal_core.us_kg_triples/1",
        "port": "kg_triples/1",
        "verification_mode": "source_rederived",
        "absence_claimable": False,
        "triple_count": len(all_triples),
        "triples": all_triples,
    }
    return {
        "schema": US_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": case_id,
        "node_id": node_id,
        "as_of_utc": eff_as_of,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "offline_records_only": True,
        "live_probe_executed": False,
        "absence_claimable": False,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "de_scoped_formats": sorted(NON_STDLIB_DESCOPED_FORMATS),
        "bundle_id": bundle["bundle_id"],
        "bundle": bundle,
        "cases": case_results,
        "kg_triples": kg_out,
    }


def run_us_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Load and evaluate a unified selector manifest file from disk."""
    p = Path(manifest_path)
    if str(p).startswith("conn:"):
        from .connections import resolve_connection_ref

        resolved = resolve_connection_ref(str(p))
        p = Path(resolved)
    raw_bytes = p.read_bytes()
    if len(raw_bytes) > Budgets().max_bytes:
        raise TargetFailure("bound_error", f"Manifest exceeds size budget: {len(raw_bytes)} bytes")
    data = _strict_loads(raw_bytes.decode("utf-8"))
    out = evaluate_us_manifest(data, as_of_utc=as_of_utc)
    out["detail"] = detail
    if detail == "summary":
        return {k: v for k, v in out.items() if k not in ("kg_triples", "bundle")}
    if detail == "complete":
        return out
    raise UnifiedSelectorFailure(f"Unsupported detail level: {detail!r}")
