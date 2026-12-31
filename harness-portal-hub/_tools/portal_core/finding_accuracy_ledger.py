"""Portal-Hub core seam for Trend3 #4 finding accuracy ledger & contradicting evidence.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified finding-accuracy verdicts, all four denominators, ``absence_claimable: false``, and ``forensic_proof_claimable: false``.
2. ``model_gateway`` — tracks verified findings, contradiction-capped findings, false alarms, and known misses.
3. ``policy_compile`` — gates policy safety on complete verdicts with zero degraded/weak-history signatures and zero unadjudicated findings.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_packet_capture``, ``live_network_probe``, ``live_shell_runner``, ``live_process_inspector``.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "finding_accuracy_ledger.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.finding_accuracy_ledger import (  # noqa: E402
    DE_SCOPED_SURFACES,
    WIRED_SURFACES,
    FindingAccuracyLedgerFailure,
    evaluate_finding_accuracy_ledger,
    export_fal_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
)

FAL_MANIFEST_SCHEMA = "portal_core.fal_manifest/1"
FAL_FACET_SCHEMA = "portal_core.fal/1"
FAL_REPORT_SCHEMA = "portal_core.fal_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "ledger_run_id",
        "surface",
        "fleet_id",
        "policy",
        "inventory",
        "reference_inventory",
        "capture",
        "signatures",
        "evidence",
        "findings",
        "adjudications",
        "accuracy_records",
        "declared_scope",
        "declared_label",
    }
)


def _strict_loads(text: str) -> Any:
    def _reject_const(val: str) -> Any:
        raise FindingAccuracyLedgerFailure("non_standard_json_constant", f"Non-standard JSON constant refused: {val}")

    return json.loads(text, parse_constant=_reject_const)


def _require_strict_str(val: Any, field: str) -> str:
    if type(val) is not str or not val.strip():
        raise FindingAccuracyLedgerFailure("type_error", f"{field} must be a non-empty strict str")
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


def evaluate_fal_manifest(manifest: dict[str, Any], *, as_of_utc: str | None = None) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise FindingAccuracyLedgerFailure("type_error", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != FAL_MANIFEST_SCHEMA:
        raise FindingAccuracyLedgerFailure("schema_mismatch", f"manifest.schema must be {FAL_MANIFEST_SCHEMA!r}")
    case_id = _require_strict_str(manifest.get("case_id"), "case_id")
    node_id = _require_strict_str(manifest.get("node_id"), "node_id")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise FindingAccuracyLedgerFailure("empty_cases", "manifest.cases must be a non-empty list")

    case_reports: list[dict[str, Any]] = []
    envelopes: list[dict[str, Any]] = []
    all_triples: list[dict[str, Any]] = []
    verdict_counts: dict[str, int] = {}
    projections: list[dict[str, Any]] = []

    for idx, raw_case in enumerate(raw_cases):
        if not isinstance(raw_case, dict):
            raise FindingAccuracyLedgerFailure("type_error", f"cases[{idx}] must be a JSON object")
        unk_case = sorted(set(raw_case.keys()) - ALLOWED_CASE_KEYS)
        if unk_case:
            raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unk_case}")
        source_kw = {
            **raw_case,
            "node_id": node_id,
            "as_of_utc": eff_as_of,
        }
        rep = evaluate_finding_accuracy_ledger(**source_kw)
        kg = export_fal_kg_triples(rep, source=source_kw)
        p_hub = project_to_portal_hub(rep, source=source_kw)
        p_gw = project_to_model_gateway(rep, source=source_kw)
        p_pol = project_to_policy_compile(rep, source=source_kw)

        ver = rep["verdict"]
        verdict_counts[ver] = verdict_counts.get(ver, 0) + 1
        case_reports.append(
            {
                "ledger_run_id": rep["ledger_run_id"],
                "ledger_phase": rep["ledger_phase"],
                "surface": rep["surface"],
                "verdict": ver,
                "absence_claimable": False,
                "forensic_proof_claimable": False,
                "verification_mode": "source_rederived",
                "report_seal": rep["report_seal"],
                "counts": rep["counts"],
                "signature_denominator": rep["signature_denominator"],
                "finding_denominator": rep["finding_denominator"],
                "adjudication_denominator": rep["adjudication_denominator"],
                "accuracy_denominator": rep["accuracy_denominator"],
                "per_signature_accuracy": rep["per_signature_accuracy"],
                "reasons": rep["reasons"],
            }
        )
        projections.append(
            {
                "ledger_run_id": rep["ledger_run_id"],
                "portal_hub": p_hub,
                "model_gateway": p_gw,
                "policy_compile": p_pol,
            }
        )
        all_triples.extend(kg["triples"])
        envelopes.append(
            make_envelope(
                target_path=f"fal:{rep['ledger_run_id']}",
                detected_kind="finding_accuracy_ledger",
                facets={
                    FAL_FACET_SCHEMA: {
                        "ledger_run_id": rep["ledger_run_id"],
                        "ledger_phase": rep["ledger_phase"],
                        "verdict": ver,
                        "absence_claimable": False,
                        "forensic_proof_claimable": False,
                        "report_seal": rep["report_seal"],
                        "counts": rep["counts"],
                        "signature_denominator": rep["signature_denominator"],
                        "finding_denominator": rep["finding_denominator"],
                        "adjudication_denominator": rep["adjudication_denominator"],
                        "accuracy_denominator": rep["accuracy_denominator"],
                    }
                },
            )
        )

    bundle = _pack_portal_bundle(envelopes, case_id=case_id)
    return {
        "schema": FAL_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": case_id,
        "node_id": node_id,
        "as_of_utc": eff_as_of,
        "absence_claimable": False,
        "forensic_proof_claimable": False,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "offline_records_only": True,
        "case_count": len(case_reports),
        "verdict_counts": dict(sorted(verdict_counts.items())),
        "bundle_id": bundle["bundle_id"],
        "cases": case_reports,
        "projections": projections,
        "bundle": bundle,
        "kg_triples": {
            "schema": "portal_core.fal_kg_triples/1",
            "port": "kg_triples/1",
            "case_id": case_id,
            "verification_mode": "source_rederived",
            "source_binding_verified": True,
            "absence_claimable": False,
            "forensic_proof_claimable": False,
            "triple_count": len(all_triples),
            "triples": all_triples,
        },
    }


def run_fal_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    path = Path(manifest_path)
    if str(manifest_path).startswith("conn:"):
        from .connections import resolve_connection_ref

        path = Path(resolve_connection_ref(str(manifest_path)))
    if not path.is_file():
        raise TargetFailure("io", f"FAL manifest not found: {path}", operation="run_fal_manifest")
    b = budgets or Budgets()
    raw_bytes = path.read_bytes()
    if len(raw_bytes) > b.max_bytes:
        raise TargetFailure("budget", f"manifest exceeds max_bytes={b.max_bytes}", operation="run_fal_manifest")
    doc = _strict_loads(raw_bytes.decode("utf-8"))
    report = evaluate_fal_manifest(doc, as_of_utc=as_of_utc)
    if detail == "summary":
        return {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}
    return report
