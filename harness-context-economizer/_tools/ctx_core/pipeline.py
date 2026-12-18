"""End-to-end context-economizer pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .ctx_bundle import export_knowledge_graph_triples, pack_ctx_bundle
from .headroom_crusher import compress_tool_observation, rank_repomap_symbols
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text
from .prompt_budget_audit import audit_context_budgets

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
from _compose.contracts import confine_manifest_path  # noqa: E402


def run_ctx_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_ctx_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_ctx_pipeline", path=mp)

    base = mp.resolve().parent
    harness_root = Path(__file__).resolve().parents[2]
    allowed_root = harness_root if base.is_relative_to(harness_root) else base
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []

    budget_summary: dict[str, Any] = {}
    if manifest.get("target_harness"):
        tgt_path = confine_manifest_path(base, manifest["target_harness"], allowed_root=allowed_root, operation="run_ctx_pipeline", error_cls=TargetFailure)
        b_env = audit_context_budgets(tgt_path, budgets=b)
        budget_summary = b_env["facets"]["context_budget_audit"]["data"]
        envelopes.append(b_env)

    crusher_summary: dict[str, Any] = {}
    if manifest.get("observation_log"):
        obs_path = confine_manifest_path(base, manifest["observation_log"], allowed_root=allowed_root, operation="obs_read", error_cls=TargetFailure)
        obs_txt = bounded_read_text(obs_path, b.max_bytes, operation="obs_read")
        c_env = compress_tool_observation(obs_txt, max_lines=int(manifest.get("max_lines", 12)), source_label=str(manifest["observation_log"]))
        crusher_summary = c_env["facets"]["headroom_compression"]["data"]
        envelopes.append(c_env)

    repomap_summary: dict[str, Any] = {}
    if manifest.get("repomap_files"):
        r_env = rank_repomap_symbols(manifest["repomap_files"], token_budget=int(manifest.get("token_budget", 500)), source_label=f"{case_id}:repomap")
        repomap_summary = r_env["facets"]["repomap_packing"]["data"]
        envelopes.append(r_env)

    bundle = pack_ctx_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "ctx_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "budget_summary": {k: v for k, v in budget_summary.items() if k not in ("violations", "broken_links")},
        "crusher_summary": {k: v for k, v in crusher_summary.items() if k != "compressed_text"},
        "repomap_summary": {k: v for k, v in repomap_summary.items() if k != "packed"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
