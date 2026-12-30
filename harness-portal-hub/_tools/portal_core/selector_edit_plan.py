"""Portal-Hub core seam for Dasel #3 selector-bound edit plan (preview diff, no write without consent).

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified edit-plan previews, diff accounting, and plan-bound consent.
2. ``model_gateway`` — gates edit-plan apply eligibility on verified source binding + consent.
3. ``policy_compile`` — enforces type preservation, conflict blocking, policy floors, and non-stdlib unknowns.

De-scoped surfaces & parsers (unwired, pending separate bounds decision):
``dasel_go_binary``, ``yaml_hcl_kdl_parsers``, ``live_file_edit_runtime``.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "selector_edit_plan.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.selector_edit_plan import (  # noqa: E402
    DE_SCOPED_SURFACES,
    NON_STDLIB_DESCOPED_FORMATS,
    WIRED_SURFACES,
    SelectorEditPlanFailure,
    evaluate_selector_edit_plan,
    export_sep_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
)

SEP_MANIFEST_SCHEMA = "portal_core.sep_manifest/1"
SEP_FACET_SCHEMA = "portal_core.sep/1"
SEP_REPORT_SCHEMA = "portal_core.sep_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "plan_id",
        "surface",
        "inventory",
        "reference_inventory",
        "formats",
        "source_digests",
        "ast_nodes",
        "documents",
        "edit_ops",
        "target_paths",
        "before_values",
        "after_values",
        "changed_paths",
        "unchanged_remainders",
        "conflicting_edits",
        "applied_records",
        "unapplied_records",
        "consent_records",
        "stale_plan_records",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "absence_claimed",
        "apply_requested",
    }
)


def _strict_loads(text: str) -> Any:
    def _reject_const(val: str) -> Any:
        raise SelectorEditPlanFailure(f"Non-standard JSON constant refused: {val}")

    return json.loads(text, parse_constant=_reject_const)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SelectorEditPlanFailure(f"{field} must be a non-empty strict str")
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


def evaluate_sep_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case selector-bound edit plan manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise SelectorEditPlanFailure("manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SelectorEditPlanFailure(f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != SEP_MANIFEST_SCHEMA:
        raise SelectorEditPlanFailure(f"schema must be {SEP_MANIFEST_SCHEMA!r}")
    case_id = _require_strict_str(manifest.get("case_id"), "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SelectorEditPlanFailure("manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of.strip():
        raise SelectorEditPlanFailure("manifest requires as_of_utc")
    node_id = _require_strict_str(manifest.get("node_id") or "node-portal-hub-1", "manifest.node_id")

    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise SelectorEditPlanFailure("manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    verdict_counts: dict[str, int] = {}
    all_triples: list[dict[str, str]] = []
    envelopes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, c in enumerate(raw_cases):
        if not isinstance(c, dict):
            raise SelectorEditPlanFailure(f"manifest.cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SelectorEditPlanFailure(f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        surface = c.get("surface", "portal_hub")
        if surface not in WIRED_SURFACES:
            raise SelectorEditPlanFailure(f"cases[{idx}].surface unsupported surface: {surface!r}")
        kwargs = {k: v for k, v in c.items() if k != "surface"}
        kwargs["as_of_utc"] = eff_as_of
        rep = evaluate_selector_edit_plan(**kwargs)
        pid = rep["plan_id"]
        if pid in seen_ids:
            raise SelectorEditPlanFailure(f"Duplicate plan_id in manifest: {pid}")
        seen_ids.add(pid)

        p_hub = project_to_portal_hub(rep, source_kwargs=kwargs)
        m_gw = project_to_model_gateway(rep, source_kwargs=kwargs)
        p_cmp = project_to_policy_compile(rep, source_kwargs=kwargs)
        kg = export_sep_kg_triples(rep, source_kwargs=kwargs)
        all_triples.extend(kg["triples"])

        v = rep["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        case_results.append(
            {
                "plan_id": pid,
                "verdict": v,
                "complete": rep["complete"],
                "consent_bound": rep["consent_bound"],
                "source_mutated": False,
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
                target_path=f"sep:{pid}",
                detected_kind="selector_edit_plan",
                facets={
                    SEP_FACET_SCHEMA: {
                        "plan_id": pid,
                        "verdict": v,
                        "consent_bound": rep["consent_bound"],
                        "absence_claimable": False,
                        "report_seal": rep["report_seal"],
                    }
                },
            )
        )

    bundle = _pack_portal_bundle(envelopes, case_id=case_id)
    kg_out = {
        "schema": "portal_core.sep_kg_triples/1",
        "port": "kg_triples/1",
        "verification_mode": "source_rederived",
        "absence_claimable": False,
        "triple_count": len(all_triples),
        "triples": all_triples,
    }
    return {
        "schema": SEP_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": case_id,
        "node_id": node_id,
        "as_of_utc": eff_as_of,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "offline_records_only": True,
        "live_probe_executed": False,
        "source_mutated": False,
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


def run_sep_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Load and evaluate a selector-bound edit plan manifest file from disk."""
    p = Path(manifest_path)
    if str(p).startswith("conn:"):
        from .connections import resolve_connection_ref

        resolved = resolve_connection_ref(str(p))
        p = Path(resolved)
    raw_bytes = p.read_bytes()
    if len(raw_bytes) > Budgets().max_bytes:
        raise TargetFailure("bound_error", f"Manifest exceeds size budget: {len(raw_bytes)} bytes")
    data = _strict_loads(raw_bytes.decode("utf-8"))
    out = evaluate_sep_manifest(data, as_of_utc=as_of_utc)
    out["detail"] = detail
    if detail == "summary":
        return {k: v for k, v in out.items() if k not in ("kg_triples", "bundle")}
    if detail == "complete":
        return out
    raise SelectorEditPlanFailure(f"Unsupported detail level: {detail!r}")
