"""Portal-Hub core seam for Dasel #4 explicit format binding (no ambient default, label vs shape).

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified explicit format bindings, shape checks, and downstream provenance.
2. ``model_gateway`` — gates format-ingest eligibility on explicit binding + zero ambient/config defaults.
3. ``policy_compile`` — enforces shape-over-label, alias/non-stdlib unknowns, and policy floors.

De-scoped surfaces & parsers (unwired, pending separate bounds decision):
``dasel_go_binary``, ``yaml_hcl_kdl_parsers``, ``live_format_ingest_runtime``.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "explicit_format_binding.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.explicit_format_binding import (  # noqa: E402
    DE_SCOPED_SURFACES,
    NON_STDLIB_DESCOPED_FORMATS,
    WIRED_SURFACES,
    ExplicitFormatBindingFailure,
    evaluate_explicit_format_binding,
    export_efb_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
)

EFB_MANIFEST_SCHEMA = "portal_core.efb_manifest/1"
EFB_FACET_SCHEMA = "portal_core.efb/1"
EFB_REPORT_SCHEMA = "portal_core.efb_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "binding_run_id",
        "surface",
        "inventory",
        "reference_inventory",
        "documents",
        "source_digests",
        "declared_formats",
        "determinations",
        "extensions",
        "sniff_evidence",
        "shape_checks",
        "parsed_nodes",
        "contradictions_records",
        "unknown_formats",
        "config_defaults",
        "downstream_provenance",
        "stale_bindings",
        "policy",
        "declared_label",
        "declared_scope",
        "absence_claimed",
    }
)


def _strict_loads(text: str) -> Any:
    def _reject_const(val: str) -> Any:
        raise ExplicitFormatBindingFailure(f"Non-standard JSON constant refused: {val}")

    return json.loads(text, parse_constant=_reject_const)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ExplicitFormatBindingFailure(f"{field} must be a non-empty strict str")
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


def evaluate_efb_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case explicit format binding manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise ExplicitFormatBindingFailure("manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise ExplicitFormatBindingFailure(f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != EFB_MANIFEST_SCHEMA:
        raise ExplicitFormatBindingFailure(f"schema must be {EFB_MANIFEST_SCHEMA!r}")
    case_id = _require_strict_str(manifest.get("case_id"), "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise ExplicitFormatBindingFailure("manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of.strip():
        raise ExplicitFormatBindingFailure("manifest requires as_of_utc")
    node_id = _require_strict_str(manifest.get("node_id") or "node-portal-hub-1", "manifest.node_id")

    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ExplicitFormatBindingFailure("manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    verdict_counts: dict[str, int] = {}
    all_triples: list[dict[str, str]] = []
    envelopes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, c in enumerate(raw_cases):
        if not isinstance(c, dict):
            raise ExplicitFormatBindingFailure(f"manifest.cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise ExplicitFormatBindingFailure(f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        surface = c.get("surface", "portal_hub")
        if surface not in WIRED_SURFACES:
            raise ExplicitFormatBindingFailure(f"cases[{idx}].surface unsupported surface: {surface!r}")
        kwargs = {k: v for k, v in c.items() if k != "surface"}
        kwargs["as_of_utc"] = eff_as_of
        rep = evaluate_explicit_format_binding(**kwargs)
        rid = rep["binding_run_id"]
        if rid in seen_ids:
            raise ExplicitFormatBindingFailure(f"Duplicate binding_run_id in manifest: {rid}")
        seen_ids.add(rid)

        p_hub = project_to_portal_hub(rep, source_kwargs=kwargs)
        m_gw = project_to_model_gateway(rep, source_kwargs=kwargs)
        p_cmp = project_to_policy_compile(rep, source_kwargs=kwargs)
        kg = export_efb_kg_triples(rep, source_kwargs=kwargs)
        all_triples.extend(kg["triples"])

        v = rep["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        case_results.append(
            {
                "binding_run_id": rid,
                "verdict": v,
                "complete": rep["complete"],
                "config_default_present": rep["config_default_present"],
                "bounded_default_format": None,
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
                target_path=f"efb:{rid}",
                detected_kind="explicit_format_binding",
                facets={
                    EFB_FACET_SCHEMA: {
                        "binding_run_id": rid,
                        "verdict": v,
                        "config_default_present": rep["config_default_present"],
                        "absence_claimable": False,
                        "report_seal": rep["report_seal"],
                    }
                },
            )
        )

    bundle = _pack_portal_bundle(envelopes, case_id=case_id)
    kg_out = {
        "schema": "portal_core.efb_kg_triples/1",
        "port": "kg_triples/1",
        "verification_mode": "source_rederived",
        "absence_claimable": False,
        "triple_count": len(all_triples),
        "triples": all_triples,
    }
    return {
        "schema": EFB_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": case_id,
        "node_id": node_id,
        "as_of_utc": eff_as_of,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "offline_records_only": True,
        "live_probe_executed": False,
        "bounded_default_format": None,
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


def run_efb_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Load and evaluate an explicit format binding manifest file from disk."""
    p = Path(manifest_path)
    if str(p).startswith("conn:"):
        from .connections import resolve_connection_ref

        resolved = resolve_connection_ref(str(p))
        p = Path(resolved)
    raw_bytes = p.read_bytes()
    if len(raw_bytes) > Budgets().max_bytes:
        raise TargetFailure("bound_error", f"Manifest exceeds size budget: {len(raw_bytes)} bytes")
    data = _strict_loads(raw_bytes.decode("utf-8"))
    out = evaluate_efb_manifest(data, as_of_utc=as_of_utc)
    out["detail"] = detail
    if detail == "summary":
        return {k: v for k, v in out.items() if k not in ("kg_triples", "bundle")}
    if detail == "complete":
        return out
    raise ExplicitFormatBindingFailure(f"Unsupported detail level: {detail!r}")
