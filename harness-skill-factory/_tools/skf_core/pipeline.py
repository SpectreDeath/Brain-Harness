"""End-to-end skill-factory pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_guard import Budgets, TargetFailure, bounded_read_json
from .skf_bundle import export_knowledge_graph_triples, pack_skf_bundle
from .skill_linter import lint_skill_dir
from .skill_scaffolder import build_skill_scaffold
from .wilson_assurance import evaluate_wilson_uplift


def run_skf_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_skf_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_skf_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    lint_summary: dict[str, Any] = {}
    if manifest.get("target_skill_dir"):
        l_env = lint_skill_dir(base / str(manifest["target_skill_dir"]), budgets=b)
        lint_summary = l_env["facets"]["skill_lint"]["data"]
        envelopes.append(l_env)

    assurance_summary: dict[str, Any] = {}
    if isinstance(manifest.get("assurance"), dict):
        a = manifest["assurance"]
        w_env = evaluate_wilson_uplift(
            skill_name=str(a.get("skill_name") or lint_summary.get("skill_name") or case_id),
            baseline_passed=int(a["baseline_passed"]),
            baseline_total=int(a["baseline_total"]),
            candidate_passed=int(a["candidate_passed"]),
            candidate_total=int(a["candidate_total"]),
            min_uplift=float(a.get("min_uplift", 0.1)),
            source_label=f"{case_id}:wilson",
        )
        assurance_summary = w_env["facets"]["wilson_assurance"]["data"]
        envelopes.append(w_env)

    scaffold_summary: dict[str, Any] = {}
    if isinstance(manifest.get("scaffold_spec"), dict):
        s_env = build_skill_scaffold(manifest["scaffold_spec"], source_label=f"{case_id}:scaffold")
        scaffold_summary = s_env["facets"]["skill_scaffold"]["data"]
        envelopes.append(s_env)

    bundle = pack_skf_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "skf_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "lint_summary": lint_summary,
        "assurance_summary": assurance_summary,
        "scaffold_summary": {k: v for k, v in scaffold_summary.items() if k not in ("skill_md", "card_md")},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
