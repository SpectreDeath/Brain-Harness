"""Meta-Harness outer-loop primitives: blended frontier promotion, test-leakage guard, JSON repair & filesystem history indexing.

Grounded in:
- Lee et al., 'Meta-Harness: End-to-End Optimization of Model Harnesses' (arXiv:2603.28052)
- Joel Niklaus, 'Don't Train the Model, Evolve the Harness' (joelniklaus/harness-optimization)
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

MECHANISM_TRANSFER_MAP: dict[str, str] = {
    "code_deliverable_gate": "cross_family_likely",
    "code_reassembly_gate": "cross_family_likely",
    "code_matter_fidelity": "cross_family_likely",
    "code_loop_robustness": "cross_family_likely",
    "prompt_playbook": "model_specific_non_transferable",
    "mixed": "confounded_low_transfer",
}

DEFAULT_TEST_LEAKAGE_PATTERNS: tuple[str, ...] = (
    "test_split",
    "held_out",
    "holdout",
    "/test/",
    "\\test\\",
)

_TRACE_ERROR_RX = re.compile(r"(?:error|exception|traceback|failed|timeout|invalid)\b.*", re.IGNORECASE)


def assert_no_test_leakage(
    touched_paths: Sequence[str],
    *,
    forbidden_patterns: Sequence[str] = DEFAULT_TEST_LEAKAGE_PATTERNS,
) -> list[str]:
    """Enforce held-out split blindness (`_touched_test()` guard): reject any candidate reading test files."""
    lowered_pats = [p.lower() for p in forbidden_patterns if p]
    hits: list[str] = []
    for raw in touched_paths:
        norm = str(raw).strip()
        low = norm.lower().replace("\\", "/")
        for pat in lowered_pats:
            if pat.replace("\\", "/") in low:
                hits.append(norm)
                break
    if hits:
        raise TargetFailure(
            "integrity",
            f"Candidate touched held-out test split path(s): {hits[:4]}",
            operation="assert_no_test_leakage",
            integrity_check="held_out_split_isolation",
        )
    return []


def compute_blended_trial_metrics(
    trials: Sequence[dict[str, Any]],
    *,
    pooled_weight: float = 1.0,
    all_pass_weight: float = 0.5,
    token_cost_per_million: float = 0.005,
) -> dict[str, float | int]:
    """Compute multi-trial mean metrics and Joel Niklaus's blended promotion score."""
    if not trials:
        raise TargetFailure("selection", "At least one evaluation trial is required", operation="compute_blended_trial_metrics")
    pooled_vals: list[float] = []
    all_pass_vals: list[float] = []
    tokens_m_vals: list[float] = []
    for tr in trials:
        pooled_vals.append(float(tr.get("pooled_criterion_rate", 0.0)))
        all_pass_vals.append(float(tr.get("all_pass_rate", 0.0)))
        if "tokens_per_million" in tr and tr["tokens_per_million"] is not None:
            tokens_m_vals.append(float(tr["tokens_per_million"]))
        elif "total_tokens" in tr and tr["total_tokens"] is not None:
            tokens_m_vals.append(float(tr["total_tokens"]) / 1_000_000.0)
        else:
            tokens_m_vals.append(0.0)

    n = len(trials)
    mean_pooled = sum(pooled_vals) / n
    mean_all_pass = sum(all_pass_vals) / n
    mean_tokens_m = sum(tokens_m_vals) / n
    blended = (pooled_weight * mean_pooled) + (all_pass_weight * mean_all_pass) - (token_cost_per_million * mean_tokens_m)
    return {
        "trial_count": n,
        "mean_pooled_criterion_rate": round(mean_pooled, 4),
        "mean_all_pass_rate": round(mean_all_pass, 4),
        "mean_tokens_per_million": round(mean_tokens_m, 4),
        "blended_score": round(blended, 4),
    }


def evaluate_frontier_promotion(
    *,
    incumbent_trials: Sequence[dict[str, Any]],
    candidate_trials: Sequence[dict[str, Any]],
    candidate_id: str = "cand-001",
    mechanism_kind: str = "code_deliverable_gate",
    is_mixed_edit: bool = False,
    touched_paths: Sequence[str] = (),
    min_delta: float = 1.0,
    pooled_weight: float = 1.0,
    all_pass_weight: float = 0.5,
    token_cost_per_million: float = 0.005,
    source_label: str = "<meta_harness_promotion>",
) -> dict[str, Any]:
    """Compare candidate vs incumbent recomputed under the same formula, enforcing min_delta and leakage guards."""
    assert_no_test_leakage(touched_paths)
    if mechanism_kind not in MECHANISM_TRANSFER_MAP:
        raise TargetFailure(
            "selection",
            f"Unknown mechanism_kind {mechanism_kind!r}; expected one of {sorted(MECHANISM_TRANSFER_MAP)}",
            operation="evaluate_frontier_promotion",
        )

    eff_kind = "mixed" if is_mixed_edit else mechanism_kind
    inc_metrics = compute_blended_trial_metrics(
        incumbent_trials,
        pooled_weight=pooled_weight,
        all_pass_weight=all_pass_weight,
        token_cost_per_million=token_cost_per_million,
    )
    cand_metrics = compute_blended_trial_metrics(
        candidate_trials,
        pooled_weight=pooled_weight,
        all_pass_weight=all_pass_weight,
        token_cost_per_million=token_cost_per_million,
    )
    delta = round(float(cand_metrics["blended_score"]) - float(inc_metrics["blended_score"]), 4)
    promoted = delta >= min_delta

    warnings: list[str] = []
    if is_mixed_edit or eff_kind == "mixed":
        warnings.append(
            "Confounded mixed intervention (code + prompt edited together); isolate into one mechanism per copy-and-adapt step (arXiv:2603.28052 Appendix A.2)."
        )
    if int(cand_metrics["trial_count"]) < 3:
        warnings.append("Fewer than 3 evaluation trials; single/2-trial benchmark swings may reflect noise.")

    data = {
        "candidate_id": candidate_id,
        "mechanism_kind": eff_kind,
        "expected_transfer": MECHANISM_TRANSFER_MAP[eff_kind],
        "is_confounded_mixed_edit": bool(is_mixed_edit or eff_kind == "mixed"),
        "incumbent": inc_metrics,
        "candidate": cand_metrics,
        "min_delta": min_delta,
        "blended_delta": delta,
        "promoted": promoted,
        "warnings": warnings,
    }
    cov = CoverageDeclaration.complete("compass")
    sigs = [make_signature("frontier_promotion", candidate_id, {"promoted": promoted, "delta": delta, "mechanism": eff_kind})]
    return make_envelope(
        target_path=source_label,
        detected_kind="meta_harness_promotion",
        facets={"meta_harness_promotion": make_facet("meta_harness_promotion", data, coverage=cov, item_count=len(candidate_trials))},
        signatures=sigs,
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )


def repair_corrupted_toolcall_json(raw_text: str) -> tuple[Any, list[str]]:
    """Deterministically repair markdown-fenced, trailing-comma, or truncated tool-call JSON payloads."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise TargetFailure("malformed", "Tool-call payload is empty", operation="repair_corrupted_toolcall_json")

    repairs: list[str] = []
    text = raw_text.strip()

    # 1. Strip surrounding ```json ... ``` markdown fences
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
        repairs.append("stripped_markdown_fence")

    # 2. Drop leading/trailing non-JSON log chatter if first '{' or '[' follows chatter
    first_obj = text.find("{")
    first_arr = text.find("[")
    starts = [i for i in (first_obj, first_arr) if i >= 0]
    if starts:
        start_idx = min(starts)
        if start_idx > 0:
            text = text[start_idx:]
            repairs.append("trimmed_leading_noise")

    try:
        return json.loads(text), repairs
    except json.JSONDecodeError:
        pass

    # 3. Remove trailing commas before closing '}' or ']'
    no_trailing = re.sub(r",\s*([}\]])", r"\1", text)
    if no_trailing != text:
        text = no_trailing
        repairs.append("removed_trailing_commas")

    try:
        return json.loads(text), repairs
    except json.JSONDecodeError:
        pass

    # 4. Walk outside string literals to auto-close truncated braces/brackets
    stack: list[str] = []
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in ("}", "]") and stack and stack[-1] == ch:
            stack.pop()

    if in_str:
        text += '"'
        repairs.append("closed_unterminated_string")
        text = re.sub(r",\s*$", "", text)
    if stack:
        text = re.sub(r",\s*$", "", text) + "".join(reversed(stack))
        repairs.append(f"closed_{len(stack)}_unmatched_delimiters")

    try:
        return json.loads(text), repairs
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Could not salvage corrupted tool-call JSON: {exc}", operation="repair_corrupted_toolcall_json") from exc


def index_candidate_filesystem(
    archive_dir: str | Path,
    *,
    max_files: int = 256,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Build a selective filesystem experience index (code, scores, raw trace clues) for Meta-Harness proposers."""
    b = budgets or Budgets()
    root = Path(archive_dir)
    if not root.is_dir():
        raise TargetFailure("selection", f"Archive directory does not exist: {sanitize_path(root)}", operation="index_candidate_filesystem", path=root)

    all_files = sorted(p for p in root.rglob("*") if p.is_file())
    truncated = len(all_files) > max_files
    kept_files = all_files[:max_files]
    entries: list[dict[str, Any]] = []
    trace_clues: list[dict[str, Any]] = []
    candidates: set[str] = set()

    for fp in kept_files:
        rel = fp.relative_to(root).as_posix()
        top_seg = rel.split("/", 1)[0]
        if "/" in rel:
            candidates.add(top_seg)
        size = fp.stat().st_size
        role = "trace" if ("trace" in rel.lower() or fp.suffix.lower() in {".log", ".txt"}) else (
            "score" if ("score" in rel.lower() or "eval" in rel.lower() or fp.suffix.lower() == ".json") else "code"
        )
        entries.append({"path": rel, "candidate": top_seg if "/" in rel else None, "role": role, "size_bytes": size})
        if role in {"trace", "score"} and size <= b.max_bytes:
            snippet_txt = bounded_read_text(fp, b.max_bytes, operation="index_candidate_trace")
            err_lines = [m.group(0).strip()[:160] for m in _TRACE_ERROR_RX.finditer(snippet_txt)][:3]
            if err_lines:
                trace_clues.append({"path": rel, "error_snippets": err_lines})

    data = {
        "archive_root": sanitize_path(root),
        "candidate_count": len(candidates),
        "candidates": sorted(candidates),
        "indexed_files": len(entries),
        "total_files": len(all_files),
        "files": entries,
        "trace_clues": trace_clues[:64],
    }
    cov = (
        CoverageDeclaration.partial(omitted_count=len(all_files) - len(kept_files), scope="root")
        if truncated
        else CoverageDeclaration.complete("root")
    )
    sigs = [make_signature("history_index", sanitize_path(root), {"candidates": len(candidates), "files": len(entries)})]
    return make_envelope(
        target_path=str(root),
        detected_kind="meta_harness_history_index",
        facets={"history_index": make_facet("history_index", data, coverage=cov, item_count=len(entries))},
        signatures=sigs,
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps(entries, sort_keys=True)),
    )


def audit_evolution_rollback_safety(
    trial_spec: dict[str, Any],
    *,
    source_label: str = "<rollback_safety>",
) -> dict[str, Any]:
    """Verify autonomous self-evolution trials isolate undo snapshots outside target .git with fsmonitor=false."""
    if not isinstance(trial_spec, dict):
        raise TargetFailure("malformed", "trial_spec must be a JSON object", operation="audit_evolution_rollback_safety")

    work_dir = Path(str(trial_spec.get("workdir") or ".")).resolve()
    snap_dir_raw = trial_spec.get("snapshot_store_dir")
    snap_dir = Path(str(snap_dir_raw)).resolve() if snap_dir_raw else None
    core_fsmonitor_disabled = bool(trial_spec.get("core_fsmonitor_disabled", False))
    uses_alternates = bool(trial_spec.get("uses_alternates", False))
    touches_target_git = bool(trial_spec.get("writes_target_git", False))
    conflict_guard_enabled = bool(trial_spec.get("conflict_guard_enabled", True))

    violations: list[str] = []
    if snap_dir is None:
        violations.append("missing_external_snapshot_store_dir")
    else:
        try:
            snap_dir.relative_to(work_dir)
            violations.append("snapshot_store_inside_workdir")
        except ValueError:
            pass
    if touches_target_git:
        violations.append("trial_must_never_write_target_git_dir")
    if not core_fsmonitor_disabled:
        violations.append("core_fsmonitor_must_be_disabled")
    if not uses_alternates:
        violations.append("missing_git_alternates_object_sharing")
    if not conflict_guard_enabled:
        violations.append("missing_concurrent_edit_conflict_guard")

    data = {
        "workdir": sanitize_path(work_dir),
        "snapshot_store_dir": sanitize_path(snap_dir) if snap_dir else None,
        "core_fsmonitor_disabled": core_fsmonitor_disabled,
        "uses_alternates": uses_alternates,
        "writes_target_git": touches_target_git,
        "conflict_guard_enabled": conflict_guard_enabled,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="evo_rollback_safety",
        facets={"rollback_safety": make_facet("rollback_safety", data, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("evo_rollback_safety", str(data["valid"]), {"violations": len(violations)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
