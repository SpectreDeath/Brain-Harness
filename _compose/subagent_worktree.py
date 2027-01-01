"""Subagent delegation and worktree parallelism guards (Item 1, kilo #7).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Delegated subagents run under declared agent/model/permission definitions from
  ``agents_registry`` (unknown agent or mode mismatch fails closed; never defaults to Code).
* Delegation depth bound (``MAX_DELEGATION_DEPTH = 2``) prevents spawn loops.
* Investigation-class material NEVER delegates to an external endpoint (may-train or not).
* Receipt-bound results: parent cannot claim subagent work ``complete`` without a valid,
  task-matching sealed receipt (``subr:<sha256>``, unkeyed SHA-256 tamper-evident) whose
  own verdict is ``complete``. Missing/mismatched/resealed receipt = ``unknown``/``blocked``.
* Worktree parallelism: two subagents may NEVER write the same worktree path; worktree
  paths reject traversal, symlinks, ``.git/``, and secret-named targets.
* Apply/discard binds ``(head_sha, diff_sha256)``; drift refuses. Discard with uncommitted
  changes refuses unless explicitly confirmed with changes named.
* Every worktree diff passes through ``path_guards.filter_secret_diff_hunks``.
* Registered in ``record_binding_guard.FAVOURABLE_SURFACE_REGISTRY``, ``absence_claimable: False``.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import agents_registry as ar
from . import permission_evaluator as pe
from .path_guards import filter_secret_diff_hunks, is_secret_file_path
from .record_binding_guard import guard_favourable_verdict

SCHEMA = "compose_core.subagent_worktree/1"
RECEIPT_SEAL_PREFIX = "subr:"
MAX_DELEGATION_DEPTH = 2
MAX_CONCURRENT_SUBAGENTS = 4


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_receipt_seal(receipt: dict[str, Any]) -> str:
    body = {k: v for k, v in receipt.items() if k != "receipt_seal"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return RECEIPT_SEAL_PREFIX + _sha256_text(canon)


def make_subagent_receipt(
    *,
    run_id: str,
    task_id: str,
    agent: str,
    agent_definition_digest: str,
    endpoint: str,
    actual_model: str | None,
    steps: int,
    tool_calls: int,
    diff_text: str,
    ledger_row_count: int,
    verdict: str,
    reason: str | None = None,
) -> dict[str, Any]:
    filtered_diff = filter_secret_diff_hunks(diff_text)
    rec: dict[str, Any] = {
        "schema": SCHEMA,
        "run_id": run_id,
        "task_id": task_id,
        "agent": agent,
        "agent_definition_digest": agent_definition_digest,
        "endpoint": endpoint,
        "actual_model": actual_model,
        "steps": steps,
        "tool_calls": tool_calls,
        "diff_digest": _sha256_text(filtered_diff),
        "diff_preview": filtered_diff[:4000],
        "ledger_row_count": ledger_row_count,
        "verdict": verdict,
        "reason": reason,
        "seal_kind": "unkeyed_sha256_tamper_evident",
        "absence_claimable": False,
    }
    rec["receipt_seal"] = compute_receipt_seal(rec)
    return rec


_LOCAL_DECL = {"kind": "local", "transport": "loopback_http", "may_train": False}


def _is_external_ep(may_train: bool, endpoint_record: dict[str, Any] | None) -> bool:
    """Locality from declared endpoint registry/kind (NEVER label prefix); unknown = external."""
    if may_train:
        return True
    if isinstance(endpoint_record, dict):
        return not (
            endpoint_record.get("kind") == "local"
            and endpoint_record.get("transport") == "loopback_http"
            and endpoint_record.get("may_train") is False
        )
    return True


def validate_delegation(
    *,
    agent_name: str,
    available_agents: dict[str, dict[str, Any]],
    depth: int,
    active_count: int,
    endpoint: str,
    endpoint_record: dict[str, Any] | None = None,
    may_train: bool = False,
    data_class: str = "general",
    parent_rules: list[dict[str, Any]] | None = None,
    session_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate one subagent delegation request before spawning."""
    if type(depth) is not int or depth < 0 or depth >= MAX_DELEGATION_DEPTH:
        return {"ok": False, "verdict": "blocked", "reason": "delegation_depth_exceeded", "absence_claimable": False}
    if type(active_count) is not int or active_count < 0 or active_count >= MAX_CONCURRENT_SUBAGENTS:
        return {"ok": False, "verdict": "blocked", "reason": "concurrency_bound_exceeded", "absence_claimable": False}
    ag = available_agents.get(agent_name) if isinstance(agent_name, str) else None
    ok_inv, inv_err = ar.validate_agent_invocation(ag, invoke_as="subagent")
    if not ok_inv or ag is None:
        return {"ok": False, "verdict": "blocked", "reason": inv_err, "absence_claimable": False}
    if data_class != "general" and _is_external_ep(may_train, endpoint_record):
        return {"ok": False, "verdict": "blocked", "reason": "investigation_external_absolute_deny", "absence_claimable": False}

    # Permission intersection: parent ∩ agent ∩ session (deny wins).
    combined = list(parent_rules or []) + list(session_rules or []) + list(ag.get("permission") or [])
    perm = pe.evaluate_permission(
        tool="subagent_delegate",
        endpoint=endpoint,
        may_train=may_train,
        data_class=data_class,
        rules=combined,
    )
    if perm["decision"] != "allow":
        return {"ok": False, "verdict": "blocked" if perm["decision"] == "deny" else "unknown", "reason": perm["reason_code"], "permission_decision": perm, "absence_claimable": False}
    return {
        "ok": True,
        "verdict": "complete",
        "reason": None,
        "agent": ag["name"],
        "agent_definition_digest": ag["definition_digest"],
        "next_depth": depth + 1,
        "permission_decision": perm,
        "absence_claimable": False,
    }


_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")


def _canon_task_id(raw: str) -> str:
    """Single canonicalization for declared, returned, and receipt task ids: strip + lowercase."""
    return raw.strip().lower()


def verify_subagent_result(
    *,
    task_id: str,
    parent_claimed_verdict: str,
    receipt: dict[str, Any] | None,
    available_agents: dict[str, dict[str, Any]] | None = None,
    available_endpoints: dict[str, dict[str, Any]] | None = None,
    allowed_models: set[str] | frozenset[str] | None = None,
    expected_ledger_row_count: int | None = None,
) -> dict[str, Any]:
    """Bind parent claim strictly to a valid, task-matching, registry- and ledger-bound child receipt."""
    if not isinstance(receipt, dict):
        return {"ok": False, "verdict": "unknown", "reason": "missing_subagent_receipt", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if receipt.get("absence_claimable") is not False:
        return {"ok": False, "verdict": "blocked", "reason": "absence_claimable_must_be_false", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    for int_f in ("steps", "tool_calls", "ledger_row_count"):
        val = receipt.get(int_f)
        if type(val) is not int or val < 0:
            return {"ok": False, "verdict": "blocked", "reason": f"invalid_receipt_field:{int_f}", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if receipt.get("verdict") not in ("complete", "partial", "unknown", "blocked"):
        return {"ok": False, "verdict": "blocked", "reason": "invalid_receipt_verdict", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if receipt.get("receipt_seal") != compute_receipt_seal(receipt):
        return {"ok": False, "verdict": "blocked", "reason": "receipt_seal_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    rec_tid = receipt.get("task_id")
    if not isinstance(task_id, str) or not isinstance(rec_tid, str) or _canon_task_id(rec_tid) != _canon_task_id(task_id):
        return {"ok": False, "verdict": "blocked", "reason": "receipt_task_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    child_verdict = str(receipt.get("verdict") or "unknown")
    if child_verdict == "complete":
        if type(receipt.get("steps")) is not int or receipt.get("steps", 0) <= 0:
            return {"ok": False, "verdict": "partial", "reason": "zero_steps_never_complete", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        ag_digest = receipt.get("agent_definition_digest")
        if not isinstance(ag_digest, str) or not _HEX64_RX.match(ag_digest):
            return {"ok": False, "verdict": "partial", "reason": "invalid_agent_definition_digest", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        if not isinstance(receipt.get("actual_model"), str) or not receipt["actual_model"].strip():
            return {"ok": False, "verdict": "partial", "reason": "missing_actual_model", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        # Registry binding is NOT opt-in: absence of registries demotes named unknown.
        if not isinstance(available_agents, dict) or not available_agents:
            return {"ok": False, "verdict": "unknown", "reason": "agent_registry_required", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        ag_map = {str(k).strip().lower(): v for k, v in available_agents.items() if isinstance(k, str)}
        ag_name = receipt.get("agent")
        ag_rec = ag_map.get(ag_name.strip().lower()) if isinstance(ag_name, str) else None
        if not isinstance(ag_rec, dict) or ag_rec.get("definition_digest") != ag_digest:
            return {"ok": False, "verdict": "blocked", "reason": "agent_registry_digest_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        if not isinstance(available_endpoints, dict) or not available_endpoints:
            return {"ok": False, "verdict": "unknown", "reason": "endpoint_registry_required", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        ep_map = {str(k).strip().lower(): v for k, v in available_endpoints.items() if isinstance(k, str)}
        ep_name = receipt.get("endpoint")
        if not isinstance(ep_name, str) or ep_name.strip().lower() not in ep_map:
            return {"ok": False, "verdict": "blocked", "reason": "unknown_endpoint", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        # Ledger / roster binding: unverified model or row count cannot stay complete.
        if allowed_models is None or receipt["actual_model"] not in allowed_models:
            return {"ok": False, "verdict": "partial", "reason": "actual_model_not_ledger_bound", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        if type(expected_ledger_row_count) is not int or receipt["ledger_row_count"] != expected_ledger_row_count:
            return {"ok": False, "verdict": "partial", "reason": "ledger_row_count_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if parent_claimed_verdict == "complete" and child_verdict != "complete":
        return {"ok": False, "verdict": child_verdict if child_verdict in ("partial", "unknown", "blocked") else "unknown", "reason": "child_verdict_not_complete", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    # Weakest verdict wins when parent/result claims weaker than receipt.
    verdict_order = {"blocked": 0, "unknown": 1, "partial": 2, "complete": 3}
    final_verdict = child_verdict
    reason = receipt.get("reason")
    if parent_claimed_verdict in verdict_order and verdict_order[parent_claimed_verdict] < verdict_order.get(child_verdict, 1):
        final_verdict = parent_claimed_verdict
        reason = f"verdict_mismatch:{parent_claimed_verdict}_vs_{child_verdict}"
    if final_verdict == "complete":
        final_verdict, _r, _l, _red = guard_favourable_verdict(
            surface="subagent_worktree",
            candidate_verdict=final_verdict,
            records={"task_id": _canon_task_id(task_id), "run_id": receipt.get("run_id"), "diff_digest": receipt.get("diff_digest")},
            declared_label=None,
            unknown_verdict="unknown",
            blocked_verdict="blocked",
            require_non_empty=True,
            check_text_polarity=False,
        )
    return {"ok": final_verdict == "complete", "verdict": final_verdict, "reason": reason, "receipt_seal": receipt.get("receipt_seal"), "seal_trust": "unkeyed_seal_only", "absence_claimable": False}


def reconcile_delegation_batch(
    tasks_declared: list[Any],
    results: list[dict[str, Any]],
    *,
    available_agents: dict[str, dict[str, Any]] | None = None,
    available_endpoints: dict[str, dict[str, Any]] | None = None,
    allowed_models: set[str] | frozenset[str] | None = None,
    expected_ledger_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Honest denominator with canonical strip/lower task ids, invalid declared ids named, weakest verdict wins."""
    declared_norm: set[str] = set()
    declared_dups: list[str] = []
    invalid_declared_ids: list[str] = []
    for idx, td in enumerate(tasks_declared):
        if not isinstance(td, str) or not td.strip():
            invalid_declared_ids.append(f"idx:{idx}:{type(td).__name__}")
            continue
        k = _canon_task_id(td)
        if k in declared_norm:
            declared_dups.append(k)
        declared_norm.add(k)
    seen: set[str] = set()
    duplicates: list[str] = []
    extras: list[str] = []
    malformed = 0
    unverified_receipts: list[str] = []
    verdict_mismatches: list[str] = []
    returned_valid: set[str] = set()
    returned_complete: set[str] = set()
    for r in results:
        if not isinstance(r, dict) or not isinstance(r.get("task_id"), str) or not r["task_id"].strip():
            malformed += 1
            continue
        tid = _canon_task_id(r["task_id"])
        if tid in seen:
            duplicates.append(tid)
            continue
        seen.add(tid)
        if tid not in declared_norm:
            extras.append(tid)
            continue
        returned_valid.add(tid)
        claimed_v = str(r.get("verdict") or "")
        if "receipt" in r:
            rec = r.get("receipt")
            rec_v = str(rec.get("verdict") or "") if isinstance(rec, dict) else ""
            if claimed_v and rec_v and claimed_v != rec_v:
                verdict_mismatches.append(f"{tid}:{claimed_v}_vs_{rec_v}")
            exp_count = expected_ledger_counts.get(tid) if isinstance(expected_ledger_counts, dict) else None
            vr = verify_subagent_result(
                task_id=tid,
                parent_claimed_verdict=claimed_v,
                receipt=rec,
                available_agents=available_agents,
                available_endpoints=available_endpoints,
                allowed_models=allowed_models,
                expected_ledger_row_count=exp_count,
            )
            if vr.get("ok") and vr.get("verdict") == "complete" and claimed_v == "complete":
                returned_complete.add(tid)
            else:
                unverified_receipts.append(tid)
        elif claimed_v == "complete":
            # Verdict-only result without receipt is never complete.
            unverified_receipts.append(tid)
    missing = sorted(declared_norm - returned_valid)
    all_complete = (
        bool(declared_norm)
        and not invalid_declared_ids
        and not declared_dups
        and not missing
        and not duplicates
        and not extras
        and not malformed
        and not unverified_receipts
        and not verdict_mismatches
        and returned_complete == declared_norm
    )
    verdict = "complete" if all_complete else ("partial" if returned_valid else "unknown")
    return {
        "schema": SCHEMA,
        "tasks_declared": len(declared_norm) + len(invalid_declared_ids),
        "tasks_valid_declared": len(declared_norm),
        "tasks_returned": len(returned_valid),
        "invalid_declared_ids": invalid_declared_ids,
        "declared_duplicates": sorted(set(declared_dups)),
        "missing_tasks": missing,
        "extra_tasks": sorted(set(extras)),
        "duplicate_tasks": sorted(set(duplicates)),
        "malformed_results": malformed,
        "unverified_receipts": sorted(set(unverified_receipts)),
        "verdict_mismatches": sorted(set(verdict_mismatches)),
        "verdict": verdict,
        "seal_trust": "unkeyed_seal_only",
        "absence_claimable": False,
    }


def validate_worktree_path(base_dir: Path, rel_path: Any) -> tuple[Path | None, str | None]:
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None, "invalid_worktree_path"
    raw = rel_path.strip().replace("\\", "/")
    p = Path(raw)
    if raw in (".", "./") or not p.parts:
        return None, "worktree_base_root_refused"
    if p.is_absolute() or raw.startswith("/") or ".." in p.parts:
        return None, "worktree_path_traversal_blocked"
    if ".git" in [part.rstrip(" .").lower() for part in p.parts]:
        return None, "worktree_git_dir_blocked"
    if is_secret_file_path(p, block_git_dir=True):
        return None, "worktree_secret_path_blocked"
    root = base_dir.resolve()
    cur = root
    for part in p.parts:
        cur = cur / part
        if cur.is_symlink():
            return None, "worktree_symlink_blocked"
    try:
        resolved = (root / p).resolve(strict=False)
        resolved.relative_to(root)
    except ValueError:
        return None, "worktree_outside_base_dir"
    if resolved == root:
        return None, "worktree_base_root_refused"
    return resolved, None


def check_worktree_isolation(assignments: dict[str, Any]) -> dict[str, Any]:
    """Refuse empty assignments, non-string paths, and same/ancestor/descendant paths (case-insensitive)."""
    if not isinstance(assignments, dict) or not assignments:
        return {"ok": False, "verdict": "unknown", "reason": "empty_assignments", "absence_claimable": False}
    resolved_list: list[tuple[str, str]] = []
    for sub_id, wt_path in sorted(assignments.items(), key=lambda kv: str(kv[0])):
        if not isinstance(sub_id, str) or not sub_id.strip() or not isinstance(wt_path, str) or not wt_path.strip():
            return {"ok": False, "verdict": "unknown", "reason": "invalid_worktree_path", "absence_claimable": False}
        cur = str(Path(wt_path).resolve()).replace("\\", "/").rstrip("/").lower()
        for prev_id, prev_p in resolved_list:
            if cur == prev_p or cur.startswith(prev_p + "/") or prev_p.startswith(cur + "/"):
                return {"ok": False, "verdict": "blocked", "reason": "shared_tree_write_refused", "conflict": [prev_id, sub_id], "absence_claimable": False}
        resolved_list.append((sub_id, cur))
    return {"ok": True, "verdict": "complete", "reason": None, "absence_claimable": False}


def check_worktree_apply(
    *,
    expected_head_sha: str,
    current_head_sha: str,
    expected_diff_sha256: str,
    current_diff_text: str,
) -> dict[str, Any]:
    if not expected_head_sha or not current_head_sha or not expected_diff_sha256 or not current_diff_text:
        return {"ok": False, "verdict": "unknown", "reason": "empty_head_or_diff", "absence_claimable": False}
    # Bind digest to UNFILTERED diff so secret-only drift cannot hide!
    raw_diff_sha = _sha256_text(current_diff_text)
    filtered = filter_secret_diff_hunks(current_diff_text)
    if expected_head_sha != current_head_sha or expected_diff_sha256 != raw_diff_sha:
        return {"ok": False, "verdict": "blocked", "reason": "worktree_drift_refused", "absence_claimable": False}
    return {"ok": True, "verdict": "complete", "reason": None, "diff_sha256": raw_diff_sha, "diff_preview": filtered[:4000], "absence_claimable": False}


def check_worktree_discard(
    *,
    uncommitted_files: list[str],
    confirm_uncommitted_discard: bool = False,
) -> dict[str, Any]:
    if uncommitted_files and confirm_uncommitted_discard is not True:
        return {
            "ok": False,
            "verdict": "blocked",
            "reason": "uncommitted_changes_named",
            "uncommitted_files": list(uncommitted_files),
            "absence_claimable": False,
        }
    return {"ok": True, "verdict": "complete", "reason": None, "discarded_uncommitted": list(uncommitted_files), "absence_claimable": False}


def subagent_worktree_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {"schema": SCHEMA, "verdict": "complete", "reason": None, "absence_claimable": False},
            "partial": {"schema": SCHEMA, "verdict": "partial", "reason": "child_verdict_not_complete", "absence_claimable": False},
            "unknown": {"schema": SCHEMA, "verdict": "unknown", "reason": "missing_subagent_receipt", "absence_claimable": False},
            "blocked": {"schema": SCHEMA, "verdict": "blocked", "reason": "shared_tree_write_refused", "absence_claimable": False},
        },
    }
