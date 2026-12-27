"""Runtime-governor core seam for Pylibs #5 constraint queue scheduling.

Wires three live offline governance surfaces:
1. ``step_budget`` — scheduled task counts, horizon duration, solver steps & human checkpoint gate.
2. ``budget_ledger`` — conservative high cost totals (unknown never coerced to 0).
3. ``time_window`` — half-open resource cap-reset windows, slack, and infeasibility certificates.

De-scoped (unwired) surfaces: ``live_pyjobshop_runtime``,
``live_ortools_cpsat_solver``, ``live_queue_auto_executor``,
``live_quota_api_probe``.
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
if (_REPO_ROOT / "_compose" / "queue_scheduler.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.queue_scheduler import (  # noqa: E402
    DE_SCOPED_SURFACES,
    QUEUE_SCHEDULER_LIMITATIONS,
    WIRED_SURFACES,
    QueueSchedulerFailure,
    evaluate_queue_schedule,
    export_queue_schedule_kg_triples,
    project_to_budget_ledger,
    project_to_step_budget,
    project_to_time_window,
    strict_loads,
)

QUEUE_SCHEDULER_MANIFEST_SCHEMA = "gov_core.queue_scheduler_manifest/1"
QUEUE_SCHEDULER_FACET_SCHEMA = "gov_core.queue_scheduler/1"
QUEUE_SCHEDULER_PIPELINE_REPORT_SCHEMA = "gov_core.queue_scheduler_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "tasks",
        "resource_windows",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise QueueSchedulerFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_queue_scheduler_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case queue-scheduler manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise QueueSchedulerFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise QueueSchedulerFailure("unknown_key", f"Unknown key(s) in queue-scheduler manifest: {unknown_manifest}")
    if manifest.get("schema") != QUEUE_SCHEDULER_MANIFEST_SCHEMA:
        raise QueueSchedulerFailure("invalid_manifest_schema", f"schema must be {QUEUE_SCHEDULER_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise QueueSchedulerFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise QueueSchedulerFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise QueueSchedulerFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise QueueSchedulerFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise QueueSchedulerFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise QueueSchedulerFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise QueueSchedulerFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise QueueSchedulerFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "time_window"
        )
        if surface not in WIRED_SURFACES:
            raise QueueSchedulerFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "fleet_id": fleet_id,
            "as_of_utc": eff_as_of,
            "tasks": c.get("tasks"),
            "resource_windows": c.get("resource_windows"),
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_queue_schedule(**verify_source)
        kg_obj = export_queue_schedule_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "verdict": report["verdict"],
                "partial": report["partial"],
                "complete": report["complete"],
                "claim_blocked": report["claim_blocked"],
                "infeasible": report["infeasible"],
                "solver_timed_out": report["solver_timed_out"],
                "optimal_claimed": False,
                "human_checkpoint_required": True,
                "auto_executed": False,
                "total_duration_used": report["total_duration_used"],
                "total_cost_used": report["total_cost_used"],
                "total_cost_low_optimistic": report["total_cost_low_optimistic"],
                "infeasibility_certificate": report["infeasibility_certificate"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "step_budget_projection": project_to_step_budget(report, verify_source=verify_source),
                "budget_ledger_projection": project_to_budget_ledger(report, verify_source=verify_source),
                "time_window_projection": project_to_time_window(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": QUEUE_SCHEDULER_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(QUEUE_SCHEDULER_LIMITATIONS),
        "human_checkpoint_required": True,
        "auto_executed": False,
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="queue_scheduler",
        facets={
            "queue_scheduler": make_facet(
                "queue_scheduler",
                facet_data,
                coverage=CoverageDeclaration(scope="queue_scheduler", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("queue_scheduler", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Constraint queue scheduling with infeasibility certificates across step_budget, budget_ledger, and time_window (Pylibs #5)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": QUEUE_SCHEDULER_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "human_checkpoint_required": True,
        "auto_executed": False,
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_queue_scheduler_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_queue_scheduler_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_queue_scheduler_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, QueueSchedulerFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_queue_scheduler_manifest", path=str(mp)) from exc
