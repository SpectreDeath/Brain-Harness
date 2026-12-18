"""Transactional transcript self-edit rollback (last_good) & overflow-only compaction planner."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .call_trace import ContentAddressedTrace
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import TargetFailure

DEFAULT_COMPACTION_SETTINGS = {
    "enabled": False,
    "threshold_tokens": None,
    "reserve_tokens": 16384,
    "keep_recent_tokens": 20000,
}


def _canonical_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _item_text(item: Any) -> str:
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return json.dumps(item, ensure_ascii=False)
    content = item.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(p.get("text") or "")
            for p in content
            if isinstance(p, dict) and p.get("type") in ("text", "input_text", "output_text")
        )
    return json.dumps(item, ensure_ascii=False)


def _estimate_items_tokens(items: list[Any]) -> int:
    return sum(max(1, len(_item_text(it)) // 4) for it in items)


def adopt_transcript_edit(
    session_dir: str | Path,
    *,
    in_memory_items: list[dict[str, Any]],
    saved_len: int,
    saved_sha: str,
    turn: int = 1,
    when: str = "mid-turn",
    trace: ContentAddressedTrace | None = None,
) -> dict[str, Any]:
    """Adopt an edited transcript.json while preserving post-edit turn tail items and marking edited_pending."""
    s_dir = Path(session_dir).resolve()
    t_path = s_dir / "transcript.json"
    if not t_path.is_file():
        return {"changed": False, "valid": True, "edited_pending": False, "items": list(in_memory_items), "saved_sha": saved_sha}

    raw = t_path.read_bytes()
    disk_sha = _canonical_sha(raw)
    if disk_sha == saved_sha:
        return {"changed": False, "valid": True, "edited_pending": False, "items": list(in_memory_items), "saved_sha": saved_sha}

    tail = list(in_memory_items[saved_len:])
    try:
        parsed = json.loads(raw.decode("utf-8"))
        edited_items = parsed["items"] if isinstance(parsed, dict) else parsed
        if not isinstance(edited_items, list) or not all(isinstance(it, dict) for it in edited_items):
            raise ValueError('expected {"items": [{...}, ...]}')
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError) as exc:
        return {
            "changed": True,
            "valid": False,
            "edited_pending": False,
            "error": str(exc),
            "items": list(in_memory_items),
            "saved_sha": disk_sha,
        }

    old_prefix = list(in_memory_items[:saved_len])
    edit_record = None
    if trace is not None:
        edit_record = trace.record_context_edit(turn=turn, when=when, old_items=old_prefix, new_items=edited_items)

    return {
        "changed": True,
        "valid": True,
        "edited_pending": True,
        "items": edited_items + tail,
        "items_before": len(old_prefix),
        "items_after": len(edited_items),
        "tail_preserved": len(tail),
        "saved_sha": disk_sha,
        "edit_record": edit_record,
    }


def commit_transcript_accepted(
    session_dir: str | Path,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Persist transcript and promote .state/transcript.last_good.json only after API acceptance."""
    s_dir = Path(session_dir).resolve()
    state_dir = s_dir / ".state"
    s_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"items": items}, indent=2, ensure_ascii=False).encode("utf-8")
    (s_dir / "transcript.json").write_bytes(payload)
    (state_dir / "transcript.last_good.json").write_bytes(payload)
    return {"committed": True, "item_count": len(items), "sha": _canonical_sha(payload)}


def rollback_transcript_to_last_good(session_dir: str | Path) -> dict[str, Any]:
    """Restore transcript.json from .state/transcript.last_good.json after an upstream rejection or crash."""
    s_dir = Path(session_dir).resolve()
    last_good = s_dir / ".state" / "transcript.last_good.json"
    if not last_good.is_file():
        raise TargetFailure("not_found", f"No transcript.last_good.json found under {s_dir / '.state'}", operation="rollback_transcript_to_last_good")
    raw = last_good.read_bytes()
    parsed = json.loads(raw.decode("utf-8"))
    (s_dir / "transcript.json").write_bytes(raw)
    items = list(parsed.get("items") or []) if isinstance(parsed, dict) else list(parsed)
    return {"rolled_back": True, "item_count": len(items), "sha": _canonical_sha(raw), "items": items}


def plan_overflow_compaction(
    items: list[Any],
    *,
    context_window: int,
    reserve_tokens: int = 16384,
    keep_recent_tokens: int = 20000,
    auto_compact: bool = False,
    threshold_tokens: int | None = None,
    overflow_error: bool = False,
    source_label: str = "<compaction_plan>",
) -> dict[str, Any]:
    """Plan overflow-only compaction (off by default unless model overflows context window)."""
    if context_window <= 0:
        raise TargetFailure("malformed", "context_window must be positive", operation="plan_overflow_compaction")

    current_tokens = _estimate_items_tokens(items)
    limit = max(1, context_window - max(0, reserve_tokens))
    effective_threshold = min(threshold_tokens, limit) if threshold_tokens is not None else limit

    if not auto_compact and not overflow_error and current_tokens <= limit:
        action = "MODEL_SELF_MANAGE"
    elif overflow_error or current_tokens > effective_threshold:
        action = "OVERFLOW_FALLBACK_COMPACT" if not auto_compact else "AUTO_COMPACT"
    else:
        action = "NO_OP"

    split_idx = 0
    if action in ("OVERFLOW_FALLBACK_COMPACT", "AUTO_COMPACT") and len(items) > 1:
        kept_tokens = 0
        split_idx = len(items)
        for idx in range(len(items) - 1, -1, -1):
            t_cost = max(1, len(_item_text(items[idx])) // 4)
            if kept_tokens + t_cost > keep_recent_tokens and split_idx < len(items):
                break
            kept_tokens += t_cost
            split_idx = idx
        if split_idx <= 0:
            split_idx = max(1, len(items) // 2)

    data = {
        "auto_compact_enabled": auto_compact,
        "overflow_error": overflow_error,
        "context_window": context_window,
        "effective_threshold_tokens": effective_threshold,
        "current_est_tokens": current_tokens,
        "action": action,
        "split_index": split_idx,
        "summarized_prefix_count": split_idx,
        "retained_recent_count": len(items) - split_idx,
        "isolated_summary_shares_cancel": True,
    }
    facets = {
        "overflow_compaction": make_facet(
            "overflow_compaction",
            data,
            coverage=CoverageDeclaration.complete("root"),
            item_count=len(items),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="overflow_compaction_plan",
        facets=facets,
        signatures=[make_signature("overflow_compaction", action, {"split": split_idx})],
        source_mode="derived",
        sha256=_canonical_sha(json.dumps(data, sort_keys=True).encode("utf-8")),
    )
