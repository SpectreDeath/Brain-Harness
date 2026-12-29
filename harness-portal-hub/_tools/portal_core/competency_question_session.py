"""Portal-Hub core seam for Onto #4 competency-question elicitation session ledger.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified session completion, gap counts, and missing question class counts.
2. ``model_gateway`` — mandates gap notices, budget-exhausted notices, and quarantine on unverified/blocked states.
3. ``policy_compile`` — enforces policy hash/floors, tracks refusal counts, missing classes, and secret-shaped content hits.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_onto20q_interactive_session_host``, ``live_llm_question_interviewer``,
``live_ontology_query_executor``, ``live_kg_session_persistence_store``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "competency_question_session.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.competency_question_session import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DETECTOR_LIMITATIONS,
    WIRED_SURFACES,
    CompetencySessionFailure,
    evaluate_competency_question_session,
    export_cqs_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
    strict_loads,
)

CQS_MANIFEST_SCHEMA = "portal_core.cqs_manifest/1"
CQS_FACET_SCHEMA = "portal_core.cqs/1"
CQS_REPORT_SCHEMA = "portal_core.cqs_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "session_id",
        "surface",
        "ontology_record_kind",
        "rule_ids",
        "inventory",
        "reference_inventory",
        "sessions",
        "questions",
        "question_classes",
        "model_elements",
        "answers",
        "gaps",
        "unknown_questions",
        "budgets",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "no_gaps_claimed",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise CompetencySessionFailure("type_error", f"{field} must be a non-empty strict str")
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


def evaluate_cqs_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case competency-question session manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise CompetencySessionFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise CompetencySessionFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != CQS_MANIFEST_SCHEMA:
        raise CompetencySessionFailure(
            "invalid_manifest_schema", f"schema must be {CQS_MANIFEST_SCHEMA!r}"
        )
    if "case_id" not in manifest:
        raise CompetencySessionFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise CompetencySessionFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise CompetencySessionFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "repo-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise CompetencySessionFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_sids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise CompetencySessionFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise CompetencySessionFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "session_id" not in c:
            raise CompetencySessionFailure("invalid_case", f"cases[{idx}] missing session_id")
        sid = _require_strict_str(c["session_id"], f"cases[{idx}].session_id")
        if sid in seen_sids:
            raise CompetencySessionFailure("duplicate_session_id", f"Duplicate session_id in manifest: {sid!r}")
        seen_sids.add(sid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise CompetencySessionFailure("unsupported_surface", f"{sid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "session_id": sid,
            "as_of_utc": eff_as_of,
            "ontology_record_kind": c.get("ontology_record_kind", "ontology_data"),
            "rule_ids": c.get("rule_ids"),
            "inventory": c.get("inventory"),
            "reference_inventory": c.get("reference_inventory"),
            "sessions": c.get("sessions"),
            "questions": c.get("questions"),
            "question_classes": c.get("question_classes"),
            "model_elements": c.get("model_elements"),
            "answers": c.get("answers"),
            "gaps": c.get("gaps"),
            "unknown_questions": c.get("unknown_questions"),
            "budgets": c.get("budgets"),
            "policy": c.get("policy"),
            "reference_policy": c.get("reference_policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
            "no_gaps_claimed": c.get("no_gaps_claimed", False),
        }
        report = evaluate_competency_question_session(**src_kwargs)
        kg = export_cqs_kg_triples(report, verify_source=src_kwargs)
        proj = {
            "portal_hub": project_to_portal_hub(report, verify_source=src_kwargs),
            "model_gateway": project_to_model_gateway(report, verify_source=src_kwargs),
            "policy_compile": project_to_policy_compile(report, verify_source=src_kwargs),
        }
        combined_triples.extend(kg["triples"])
        case_results.append(
            {
                "session_id": sid,
                "surface": surface,
                "verdict": report["verdict"],
                "coverage_denominator": report["coverage_denominator"],
                "budget_summary": report["budget_summary"],
                "budget_exhausted": report["budget_exhausted"],
                "missing_question_classes": report["missing_question_classes"],
                "gap_ids": report["gap_ids"],
                "unanswered_question_ids": report["unanswered_question_ids"],
                "denominator": report["denominator"],
                "refusals": report["refusals"],
                "reasons": report["reasons"],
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
    for res in case_results:
        v = res["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    return {
        "schema": CQS_FACET_SCHEMA,
        "case_id": case_id,
        "as_of_utc": eff_as_of,
        "node_id": node_id,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
        "kg_triples": {
            "schema": "cqs.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "export_verification": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_cqs_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for competency-question sessions."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Competency-question session manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="competency_question_session")
    manifest = strict_loads(raw_text)
    evaluated = evaluate_cqs_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="cqs_manifest",
        facets={"competency_question_session": {"schema": CQS_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "session_id": c["session_id"],
            "surface": c["surface"],
            "verdict": c["verdict"],
            "total_questions": c["coverage_denominator"]["total_questions"],
            "covered_questions": c["coverage_denominator"]["covered_questions"],
            "coverage_pct": c["coverage_denominator"]["coverage_pct"],
            "accounted_class_count": c["coverage_denominator"]["accounted_class_count"],
            "budget_exhausted": c["budget_exhausted"],
            "gap_count": c["denominator"]["gap_count"],
            "evaluation_seal": c["evaluation_seal"],
            "export_verification": c["export_verification"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": CQS_REPORT_SCHEMA,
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
        "live_probe_executed": False,
        "absence_claimable": False,
        "bundle_id": bundle["bundle_id"],
        "cases": summary_cases if detail == "summary" else evaluated["cases"],
    }
    if detail == "complete":
        out["kg_triples"] = evaluated["kg_triples"]
        out["bundle"] = bundle
        out["limitations"] = evaluated["limitations"]
    return out
