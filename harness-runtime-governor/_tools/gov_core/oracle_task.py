"""Runtime-governor core seam for oracle-verified tasks, custody scan, evidence & budget interplay (Trend2 #8)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .budget_ledger import normalize_spend_status
from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "oracle_task.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.oracle_task import (  # noqa: E402
    EXPORT_SURFACES,
    ORACLE_TASK_LIMITATIONS,
    OracleTaskFailure,
    aggregate_trials,
    evaluate_task_packet,
    export_agent_packet_view,
    export_oracle_task_kg_triples,
    verify_task_verdict,
)

ORACLE_TASK_MANIFEST_SCHEMA = "gov_core.oracle_task_manifest/1"
ORACLE_TASK_FACET_SCHEMA = "gov_core.oracle_task/1"
ORACLE_TASK_PIPELINE_REPORT_SCHEMA = "gov_core.oracle_task_pipeline_report/1"


def build_budget_debit_summary(trial_aggregate: Mapping[str, Any]) -> dict[str, Any]:
    """Project a trial aggregate into budget-ledger spend fields without coercing ungraded/partial spend to 0/complete."""
    if not isinstance(trial_aggregate, Mapping):
        raise OracleTaskFailure("type_error", "trial_aggregate must be an object")
    raw_cov = str(trial_aggregate.get("spend_coverage") or "unknown")
    total_tokens = trial_aggregate.get("total_tokens")
    spend_status = normalize_spend_status(
        raw_cov if raw_cov in ("partial", "unknown") else "known",
        spend_pct=None,
        tokens=total_tokens if isinstance(total_tokens, int) and not isinstance(total_tokens, bool) else None,
        loops=None,
        operation="build_budget_debit_summary",
    )
    if int(trial_aggregate.get("ungraded_count") or 0) > 0 and spend_status == "known":
        spend_status = "partial"
    return {
        "spend_status": spend_status,
        "tokens": trial_aggregate.get("total_tokens") if spend_status == "known" else None,
        "known_tokens_subtotal": trial_aggregate.get("known_tokens_subtotal", 0),
        "total_duration_seconds": trial_aggregate.get("total_duration_seconds") if spend_status == "known" else None,
        "billing_status": "complete" if spend_status == "known" and trial_aggregate.get("billing_status") == "complete" else "partial_or_unknown",
        "ungraded_count": int(trial_aggregate.get("ungraded_count") or 0),
        "ungraded_coerced_to_zero": False,
        "absence_claimable": False,
    }


def evaluate_task_evidence_claim(
    packet: Mapping[str, Any] | None,
    oracle_record: Mapping[str, Any] | None,
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Bridge task verdict into negative-control evidence-claim vocabulary (no oracle => incomplete with gap named)."""
    verdict = evaluate_task_packet(packet, oracle_record, as_of_utc=as_of_utc)
    gap = "missing_oracle_record" if "missing_oracle_record" in verdict["reasons"] else None
    return {
        "claim_id": f"oracle-task:{verdict['task_id']}",
        "task_id": verdict["task_id"],
        "verdict": verdict["verdict"],
        "reasons": verdict["reasons"],
        "missing_oracle_gap": gap,
        "label_claims": verdict["label_claims"],
        "label_contradicts_verdict": verdict["label_contradicts_verdict"],
        "review_status": verdict["review_status"],
        "custody_status": verdict["custody_status"],
        "verdict_seal": verdict["verdict_seal"],
        "absence_claimable": False,
    }


def evaluate_oracle_task_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Evaluate an oracle-task manifest across honest, broken-verifier, ungraded, custody-leak, and unverified-label cases."""
    if not isinstance(manifest, dict):
        raise OracleTaskFailure("invalid_manifest", "manifest must be a JSON object")
    if manifest.get("schema") != ORACLE_TASK_MANIFEST_SCHEMA:
        raise OracleTaskFailure("invalid_manifest_schema", f"schema must be {ORACLE_TASK_MANIFEST_SCHEMA!r}")
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise OracleTaskFailure("missing_case_id", "manifest missing required case_id")
    eff_as_of = as_of_utc or manifest.get("as_of_utc")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise OracleTaskFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []

    for c in cases:
        if not isinstance(c, dict) or not str(c.get("case_id") or "").strip():
            raise OracleTaskFailure("invalid_case", "each case must be an object with case_id")
        cid = str(c["case_id"]).strip()
        pkt = c.get("packet")
        ora = c.get("oracle_record")
        trials = c.get("trials") or []

        verdict = evaluate_task_packet(pkt, ora, as_of_utc=eff_as_of)
        verify_task_verdict(verdict, pkt, ora, as_of_utc=eff_as_of)
        agg = aggregate_trials(trials)
        budget_summary = build_budget_debit_summary(agg)
        evidence_claim = evaluate_task_evidence_claim(pkt, ora, as_of_utc=eff_as_of)

        agent_view_exported = False
        if verdict["custody_status"] == "clean" and isinstance(pkt, Mapping):
            _ = export_agent_packet_view(pkt)
            agent_view_exported = True

        kg_obj = export_oracle_task_kg_triples(verdict, trial_aggregate=agg)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "task_id": verdict["task_id"],
                "verdict": verdict["verdict"],
                "reasons": verdict["reasons"],
                "custody_status": verdict["custody_status"],
                "custody_leak_count": verdict["custody_leak_count"],
                "review_status": verdict["review_status"],
                "label_contradicts_verdict": verdict["label_contradicts_verdict"],
                "agent_view_exported": agent_view_exported,
                "total_trials": agg["total_trials"],
                "pass_count": agg["pass_count"],
                "fail_count": agg["fail_count"],
                "ungraded_count": agg["ungraded_count"],
                "denominator_policy": agg["denominator_policy"],
                "spend_coverage": agg["spend_coverage"],
                "total_tokens": agg["total_tokens"],
                "billing_status": agg["billing_status"],
                "budget_debit_summary": budget_summary,
                "evidence_claim": evidence_claim,
                "verdict_seal": verdict["verdict_seal"],
                "absence_claimable": False,
                "custody_absence_claimable": False,
            }
        )

    facet_data = {
        "schema": ORACLE_TASK_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "export_surfaces": EXPORT_SURFACES,
        "limitations": list(ORACLE_TASK_LIMITATIONS),
        "absence_claimable": False,
        "custody_absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="oracle_task",
        facets={
            "oracle_task": make_facet(
                "oracle_task",
                facet_data,
                coverage=CoverageDeclaration(scope="oracle_task", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("oracle_task", case_id, {"case_count": len(case_results)})],
        source_mode="offline_capture",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle([env], case_id=case_id, notes="Oracle-verified task packets, custody scan & ungraded-first trials (Trend2 #8)")
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "custody_absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": ORACLE_TASK_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "absence_claimable": False,
        "custody_absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_oracle_task_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_oracle_task_manifest")
    try:
        return evaluate_oracle_task_manifest(manifest, as_of_utc=as_of_utc)
    except OracleTaskFailure as exc:
        raise TargetFailure("malformed", str(exc), operation="run_oracle_task_manifest", path=str(mp)) from exc
