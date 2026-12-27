"""Runtime-governor core seam for Pylibs #1 capability-metered execution.

Wires three live offline governance surfaces:
1. ``steering_inbox`` — host-decision suspension boundary visibility projection.
2. ``step_budget`` — deterministic fuel/call/suspension metering projection (never silent continue).
3. ``confinement`` — declared external-function surface projection (profile_only, never OS-enforced).

De-scoped (unwired) surfaces: ``live_monty_interpreter_runtime``,
``live_os_syscall_sandbox``, ``live_mcp_tool_interceptor``.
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
if (_REPO_ROOT / "_compose" / "capability_meter.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.capability_meter import (  # noqa: E402
    CAPABILITY_METER_LIMITATIONS,
    DE_SCOPED_SURFACES,
    WIRED_SURFACES,
    CapabilityMeterFailure,
    evaluate_capability_meter,
    export_capability_meter_kg_triples,
    project_to_confinement,
    project_to_steering_inbox,
    project_to_step_budget,
    strict_loads,
)

CAPABILITY_METER_MANIFEST_SCHEMA = "gov_core.capability_meter_manifest/1"
CAPABILITY_METER_FACET_SCHEMA = "gov_core.capability_meter/1"
CAPABILITY_METER_PIPELINE_REPORT_SCHEMA = "gov_core.capability_meter_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "session_id",
        "surface",
        "capability_id",
        "external_surface",
        "events",
        "checkpoint",
        "policy",
        "expected_end_sequence",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise CapabilityMeterFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_capability_meter_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case capability-meter manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise CapabilityMeterFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in capability-meter manifest: {unknown_manifest}")
    if manifest.get("schema") != CAPABILITY_METER_MANIFEST_SCHEMA:
        raise CapabilityMeterFailure("invalid_manifest_schema", f"schema must be {CAPABILITY_METER_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise CapabilityMeterFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise CapabilityMeterFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise CapabilityMeterFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise CapabilityMeterFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_sids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise CapabilityMeterFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "session_id" not in c:
            raise CapabilityMeterFailure("invalid_case", f"cases[{idx}] missing session_id")
        sid = _require_strict_str(c["session_id"], f"cases[{idx}].session_id")
        if sid in seen_sids:
            raise CapabilityMeterFailure("duplicate_session_id", f"Duplicate session_id in manifest: {sid!r}")
        seen_sids.add(sid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "steering_inbox"
        )
        if surface not in WIRED_SURFACES:
            raise CapabilityMeterFailure("unsupported_surface", f"{sid}: unsupported surface {surface!r}")

        cap_id = (
            _require_strict_str(c["capability_id"], f"cases[{idx}].capability_id")
            if ("capability_id" in c and c["capability_id"] is not None)
            else None
        )

        verify_source = {
            "session_id": sid,
            "surface": surface,
            "fleet_id": fleet_id,
            "capability_id": cap_id,
            "as_of_utc": eff_as_of,
            "external_surface": c.get("external_surface"),
            "events": c.get("events"),
            "checkpoint": c.get("checkpoint"),
            "policy": c.get("policy"),
            "expected_end_sequence": c.get("expected_end_sequence"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_capability_meter(**verify_source)
        kg_obj = export_capability_meter_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "session_id": sid,
                "surface": surface,
                "verdict": report["verdict"],
                "partial": report["partial"],
                "complete": report["complete"],
                "claim_blocked": report["claim_blocked"],
                "deny_all": report["deny_all"],
                "elevated_by_shape": report["elevated_by_shape"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "fuel_used": report["fuel_used"],
                "fuel_exhausted_dimensions": report["fuel_exhausted_dimensions"],
                "denominator": report["denominator"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "steering_inbox_projection": project_to_steering_inbox(report),
                "step_budget_projection": project_to_step_budget(report),
                "confinement_projection": project_to_confinement(report),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": CAPABILITY_METER_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(CAPABILITY_METER_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="capability_meter",
        facets={
            "capability_meter": make_facet(
                "capability_meter",
                facet_data,
                coverage=CoverageDeclaration(scope="capability_meter", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("capability_meter", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Capability-metered suspend/resume evaluations across steering_inbox, step_budget, and confinement (Pylibs #1)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": CAPABILITY_METER_PIPELINE_REPORT_SCHEMA,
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


def run_capability_meter_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_capability_meter_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_capability_meter_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, CapabilityMeterFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_capability_meter_manifest", path=str(mp)) from exc
