"""Anchored context compaction honesty module (Item 1, kilo #6).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Produces an anchored structured summary (``goal``, ``constraints``, ``progress``,
  ``decisions``, ``next_steps`` — every section present or explicitly empty) plus a
  verbatim recent tail that never splits a ``tool_call`` / ``tool_result`` pair.
* Tool outputs outside the recency window are replaced with named placeholders
  (``tool``, ``size_chars``, ``sha256``), never silently deleted.
* Summary text is inert model output, never executed and never treated as verified
  progress unless bound to a ledger/snapshot record.
* Undeclared endpoint context window = ``unknown`` (never assumed, never silent-off).
* Compaction routing checks ``permission_evaluator`` (``model_send``): investigation-class
  history NEVER compacts to an external may-train endpoint (absolute deny, zero posts).
* Loss ledger reconciles: ``kept_verbatim + summarized + pruned == total_turns``.
  Token counts are derived deterministically (never model-reported).
* Tamper-evident ``comp:<sha256>`` seal, registered in ``record_binding_guard``,
  ``absence_claimable: False``.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from . import permission_evaluator as pe
from .record_binding_guard import guard_favourable_verdict

SCHEMA = "compose_core.context_compaction/1"
SEAL_PREFIX = "comp:"
REQUIRED_SECTIONS: tuple[str, ...] = ("goal", "constraints", "progress", "decisions", "next_steps")
DEFAULT_THRESHOLD_PCT = 0.75
DEFAULT_KEEP_TAIL = 4
MAX_HISTORY_TURNS = 2000


def _estimate_tokens(text: str) -> int:
    return max(0, math.ceil(len(text) / 3))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_compaction_seal(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "compaction_seal"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return SEAL_PREFIX + _sha256_text(canon)


def check_compaction_threshold(
    used_tokens: Any,
    context_window: Any,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
) -> dict[str, Any]:
    """Check compaction trigger against declared context window; undeclared window = unknown."""
    if type(context_window) is not int or context_window <= 0:
        return {"status": "unknown", "reason": "context_window_undeclared", "should_compact": False, "percent_used": None, "absence_claimable": False}
    if type(used_tokens) is not int or used_tokens < 0:
        return {"status": "unknown", "reason": "used_tokens_invalid", "should_compact": False, "percent_used": None, "absence_claimable": False}
    pct = round(used_tokens / context_window, 4)
    return {
        "status": "known",
        "reason": "threshold_reached" if pct >= threshold_pct else "below_threshold",
        "should_compact": pct >= threshold_pct,
        "percent_used": pct,
        "threshold_pct": threshold_pct,
        "context_window": context_window,
        "used_tokens": used_tokens,
        "absence_claimable": False,
    }


def validate_anchored_summary(summary: Any, *, bound_record_ids: set[str] | None = None) -> tuple[bool, dict[str, Any], list[str]]:
    """Validate all 5 required summary sections; mark unbound progress claims as unverified."""
    if not isinstance(summary, dict):
        return False, {}, ["summary_not_object"]
    missing = [s for s in REQUIRED_SECTIONS if s not in summary]
    if missing:
        return False, {}, [f"missing_section:{s}" for s in missing]
    clean: dict[str, Any] = {}
    for sec in REQUIRED_SECTIONS:
        val = summary[sec]
        if val is None or isinstance(val, (str, list)):
            clean[sec] = val if val is not None else ""
        else:
            return False, {}, [f"invalid_section_type:{sec}"]
    # Progress claims must bind to a real ledger/snapshot id or read unverified.
    prog = clean.get("progress")
    prog_unverified = False
    if isinstance(prog, str) and prog.strip():
        if not bound_record_ids or not any(rid in prog for rid in bound_record_ids):
            prog_unverified = True
    elif isinstance(prog, list) and prog:
        if not bound_record_ids or not any(isinstance(item, str) and any(rid in item for rid in bound_record_ids) for item in prog):
            prog_unverified = True
    clean["_progress_unverified"] = prog_unverified
    return True, clean, []


def _turn_text(turn: dict[str, Any]) -> str:
    return str(turn.get("content") or "")


def _split_tail_preserving_pairs(turns: list[dict[str, Any]], keep_tail: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep the last ``keep_tail`` turns verbatim without splitting a tool_call/tool_result pair."""
    if keep_tail <= 0 or not turns:
        return list(turns), []
    cut = max(0, len(turns) - keep_tail)
    # Never start the tail on a tool_result without its preceding tool_call.
    while cut > 0 and turns[cut].get("role") == "tool_result" and turns[cut - 1].get("role") == "tool_call":
        cut -= 1
    return turns[:cut], turns[cut:]


def compact_history(
    turns: list[dict[str, Any]],
    *,
    summary_payload: dict[str, Any] | None = None,
    keep_tail: int = DEFAULT_KEEP_TAIL,
    endpoint: str = "local-qwen-coder",
    may_train: bool = False,
    data_class: str = "general",
    permission_rules: list[dict[str, Any]] | None = None,
    bound_record_ids: set[str] | None = None,
    model_claimed_tokens_after: int | None = None,
    prior_original_total: int | None = None,
    actual_model: str | None = None,
    gateway_id: str | None = None,
) -> dict[str, Any]:
    """Compact conversation history with reconciled loss ledger and privacy/evaluator enforcement."""
    if not isinstance(turns, list):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "turns_not_list", "absence_claimable": False}
    if len(turns) > MAX_HISTORY_TURNS:
        return {"schema": SCHEMA, "ok": False, "verdict": "partial", "reason": "history_turn_bound_exceeded", "absence_claimable": False}

    # Gate compaction send through the single permission_evaluator (investigation + may-train = absolute deny).
    perm = pe.evaluate_permission(
        tool="model_send",
        endpoint=endpoint,
        may_train=may_train,
        data_class=data_class,
        rules=permission_rules if permission_rules is not None else [{"decision": "allow", "tool": "model_send"}],
    )
    if perm["decision"] != "allow":
        res_blk: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "blocked" if perm["decision"] == "deny" else "unknown",
            "reason": perm["reason_code"],
            "permission_decision": perm,
            "loss_ledger": {
                "total_turns": len(turns),
                "kept_verbatim": len(turns),
                "summarized": 0,
                "pruned": 0,
                "reconciled": True,
            },
            "absence_claimable": False,
        }
        res_blk["compaction_seal"] = compute_compaction_seal(res_blk)
        return res_blk

    if summary_payload is None:
        res_fail: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "unknown",
            "reason": "summary_missing",
            "kept_uncompacted": True,
            "loss_ledger": {
                "total_turns": len(turns),
                "kept_verbatim": len(turns),
                "summarized": 0,
                "pruned": 0,
                "reconciled": True,
            },
            "absence_claimable": False,
        }
        res_fail["compaction_seal"] = compute_compaction_seal(res_fail)
        return res_fail

    ok_sum, clean_sum, sum_errs = validate_anchored_summary(summary_payload, bound_record_ids=bound_record_ids)
    if not ok_sum:
        res_bad: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "unknown",
            "reason": sum_errs[0],
            "kept_uncompacted": True,
            "loss_ledger": {
                "total_turns": len(turns),
                "kept_verbatim": len(turns),
                "summarized": 0,
                "pruned": 0,
                "reconciled": True,
            },
            "absence_claimable": False,
        }
        res_bad["compaction_seal"] = compute_compaction_seal(res_bad)
        return res_bad

    older, tail = _split_tail_preserving_pairs(turns, keep_tail)
    pruned_placeholders: list[dict[str, Any]] = []
    pruned_count = 0
    summarized_count = 0
    for t in older:
        if t.get("role") in ("tool", "tool_result"):
            txt = _turn_text(t)
            pruned_placeholders.append({
                "pruned": True,
                "tool": str(t.get("tool") or "tool"),
                "size_chars": len(txt),
                "sha256": _sha256_text(txt),
            })
            pruned_count += 1
        else:
            summarized_count += 1

    kept_count = len(tail)
    total_turns = len(turns)
    reconciled = (kept_count + summarized_count + pruned_count) == total_turns
    if prior_original_total is not None:
        original_total = max(prior_original_total, total_turns)
    else:
        original_total = total_turns

    tokens_before = sum(_estimate_tokens(_turn_text(t)) for t in turns)
    summary_text = json.dumps({k: v for k, v in clean_sum.items() if k != "_progress_unverified"}, sort_keys=True, ensure_ascii=False)
    tokens_after = _estimate_tokens(summary_text) + sum(_estimate_tokens(_turn_text(t)) for t in tail)
    token_mismatch = model_claimed_tokens_after is not None and model_claimed_tokens_after != tokens_after
    summary_digest = _sha256_text(summary_text)

    verdict = "partial" if clean_sum.get("_progress_unverified") else "complete"
    if verdict == "complete":
        verdict, _r, _l, _red = guard_favourable_verdict(
            surface="context_compaction",
            candidate_verdict=verdict,
            records={"summary_digest": summary_digest, "total_turns": total_turns, "reconciled": reconciled},
            declared_label=None,
            unknown_verdict="unknown",
            blocked_verdict="blocked",
            require_non_empty=True,
            check_text_polarity=False,
        )

    out: dict[str, Any] = {
        "schema": SCHEMA,
        "ok": True,
        "verdict": verdict,
        "reason": "progress_claims_unverified" if clean_sum.get("_progress_unverified") else None,
        "summary": {k: v for k, v in clean_sum.items() if k != "_progress_unverified"},
        "summary_digest": summary_digest,
        "progress_unverified": bool(clean_sum.get("_progress_unverified")),
        "verbatim_tail": tail,
        "pruned_placeholders": pruned_placeholders,
        "endpoint": endpoint,
        "gateway_id": gateway_id,
        "actual_model": actual_model,
        "permission_decision": perm,
        "loss_ledger": {
            "total_turns": total_turns,
            "original_total_turns": original_total,
            "kept_verbatim": kept_count,
            "summarized": summarized_count,
            "pruned": pruned_count,
            "tokens_before": tokens_before,
            "tokens_after": tokens_after,
            "token_count_source": "derived_estimate",
            "token_count_mismatch": token_mismatch,
            "reconciled": reconciled,
        },
        "absence_claimable": False,
    }
    out["compaction_seal"] = compute_compaction_seal(out)
    return out


def verify_compaction(record: dict[str, Any]) -> tuple[bool, str | None]:
    if not isinstance(record, dict):
        return False, "compaction_not_object"
    if record.get("absence_claimable") is not False:
        return False, "absence_claimable_must_be_false"
    if record.get("compaction_seal") != compute_compaction_seal(record):
        return False, "compaction_seal_mismatch"
    return True, None


def context_compaction_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {"schema": SCHEMA, "verdict": "complete", "reason": None, "absence_claimable": False},
            "partial": {"schema": SCHEMA, "verdict": "partial", "reason": "progress_claims_unverified", "absence_claimable": False},
            "unknown": {"schema": SCHEMA, "verdict": "unknown", "reason": "context_window_undeclared", "absence_claimable": False},
            "blocked": {"schema": SCHEMA, "verdict": "blocked", "reason": "investigation_external_absolute_deny", "absence_claimable": False},
        },
    }
