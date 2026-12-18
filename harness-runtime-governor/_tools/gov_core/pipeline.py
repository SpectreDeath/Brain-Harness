"""End-to-end runtime governor pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .antagonistic_review import evaluate_elephant_goldfish_review
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .permission_sandbox import evaluate_4tier_permissions, resolve_4layer_skill_precedence
from .session_dag import audit_session_jsonl_file


def run_gov_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_gov_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_gov_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    session_summary: dict[str, Any] = {}
    if manifest.get("session_jsonl"):
        s_env = audit_session_jsonl_file(base / str(manifest["session_jsonl"]), budgets=b)
        session_summary = s_env["facets"]["session_dag"]["data"]
        envelopes.append(s_env)

    sandbox_summary: dict[str, Any] = {}
    if manifest.get("permission_requests"):
        p_env = evaluate_4tier_permissions(
            manifest["permission_requests"],
            max_allowed_tier=str(manifest.get("max_allowed_tier") or "WORKSPACE_WRITE"),
            workspace_root=str(manifest.get("workspace_root") or "/workspace"),
            source_label=f"{case_id}:permissions",
        )
        sandbox_summary = p_env["facets"]["permission_sandbox"]["data"]
        envelopes.append(p_env)

    review_summary: dict[str, Any] = {}
    stack_summary: dict[str, Any] = {}
    if manifest.get("review_spec"):
        r_env = evaluate_elephant_goldfish_review(manifest["review_spec"], source_label=f"{case_id}:review")
        review_summary = r_env["facets"]["antagonistic_review"]["data"]
        stack_summary = r_env["facets"]["context_stack_6layer"]["data"]
        envelopes.append(r_env)

    resolved_skills = resolve_4layer_skill_precedence(manifest.get("skill_layers") or [])
    bundle = pack_gov_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "gov_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "session_summary": session_summary,
        "sandbox_summary": {k: v for k, v in sandbox_summary.items() if k != "decisions"},
        "review_summary": {k: v for k, v in review_summary.items() if k != "stages"},
        "context_stack_summary": stack_summary,
        "resolved_skills": resolved_skills,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
