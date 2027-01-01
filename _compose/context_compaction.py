"""Anchored context compaction honesty module (Item 1, kilo #6; hardened kilo #7 item 0).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Produces an anchored structured summary (``goal``, ``constraints``, ``progress``,
  ``decisions``, ``next_steps`` — every section present or explicitly empty) plus a
  verbatim recent tail that never splits a ``tool_call`` / ``tool_result`` pair.
* Tool outputs outside the recency window are replaced with named placeholders
  (``tool``, ``size_chars``, ``sha256``), never silently deleted.
* Summary text is inert model output, never executed. Every non-empty summary section
  must bind to a ledger/snapshot/history record id or is marked unverified (demoting
  verdict to ``partial``, never clean ``complete``).
* Secret-shaped literals are redacted across all summary sections before storage/return.
* Undeclared endpoint context window or invalid/NaN/non-positive threshold = ``unknown``.
* Malformed turns (non-dict, non-string content) fail closed with ``unknown`` (never crash).
* Compaction send gate defaults CLOSED (``permission_rules=None`` -> ``[]`` = ask/deny,
  never hardcoded allow). Investigation-class history compacts local-only or refuses on
  EVERY external endpoint (may-train or not).
* Loss ledger reconciles: ``kept_verbatim + summarized + pruned == total_turns``.
* Unkeyed SHA-256 tamper-evident seal (``comp:<sha256>``; explicitly NOT tamper-proof),
  registered in ``record_binding_guard``, ``absence_claimable: False``.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from . import permission_evaluator as pe
from .path_guards import is_credential_key_name
from .record_binding_guard import guard_favourable_verdict

SCHEMA = "compose_core.context_compaction/1"
SEAL_PREFIX = "comp:"
REQUIRED_SECTIONS: tuple[str, ...] = ("goal", "constraints", "progress", "decisions", "next_steps")
DEFAULT_THRESHOLD_PCT = 0.75
DEFAULT_KEEP_TAIL = 4
MAX_HISTORY_TURNS = 2000

_CRED_NAME_PAT = (
    r"(?:(?:[a-z0-9]+[\-_])*?"
    r"(?:password|passwd|api[\-_]?key|access[\-_]?token|auth[\-_]?token|id[\-_]?token|"
    r"refresh[\-_]?token|bearer[\-_]?token|token|secret|client[\-_]?secret|"
    r"private[\-_]?key|signing[\-_]?key|encryption[\-_]?key|authorization|auth|"
    r"set[\-_]?cookie|cookie|session[\-_]?(?:id|token|key|secret|cookie)|session|credentials?))"
)
_CRED_KEY_RE = re.compile(rf"^{_CRED_NAME_PAT}$", re.IGNORECASE)

_SECRET_RXS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b(?:gh[pousr]_|xox[abp]-|AKIA|AIza)[A-Za-z0-9_\-]{12,}"),
    re.compile(r"([Bb]earer\s+)\S{8,}"),
    # JSON-quoted key with quoted (possibly multi-word, escaped-quote) value: "api_key": "multi word \"secret\""
    re.compile(
        rf'(["\']{_CRED_NAME_PAT}["\']\s*:\s*")((?:\\.|[^"\\])*)(")',
        re.IGNORECASE,
    ),
    re.compile(
        rf'(["\']{_CRED_NAME_PAT}["\']\s*:\s*\')((?:\\.|[^\'\\])*)(\')',
        re.IGNORECASE,
    ),
    # Bare key with quoted multi-word value: api_key="multi word secret" or passwd: 'my secret'
    re.compile(
        rf"(\b{_CRED_NAME_PAT}\s*[:=]\s*\")((?:\\.|[^\"\\])*)(\")",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(\b{_CRED_NAME_PAT}\s*[:=]\s*')((?:\\.|[^'\\])*)(')",
        re.IGNORECASE,
    ),
    # Bare key with unquoted token value: api_key=abc123 or passwd: xyz
    re.compile(
        rf"(\b{_CRED_NAME_PAT}\s*[:=]\s*)([^\s\"',;}}]+)",
        re.IGNORECASE,
    ),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
)


def _redact_text(text: str) -> tuple[str, int]:
    hits = 0
    s = text
    # Nested JSON-in-string: parse and redact recursively, re-serialize only if a secret was found.
    stripped = s.strip()
    if (stripped.startswith("{") and stripped.endswith("}")) or (stripped.startswith("[") and stripped.endswith("]")):
        try:
            parsed = json.loads(stripped)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, (dict, list)):
            red_obj, n_obj = _redact_node(parsed)
            if n_obj > 0:
                return json.dumps(red_obj, ensure_ascii=False), n_obj
    for rx in _SECRET_RXS:
        if rx.groups == 3:
            s, n = rx.subn(r"\1[REDACTED]\3", s)
        elif rx.groups:
            s, n = rx.subn(r"\1[REDACTED]", s)
        else:
            s, n = rx.subn("[REDACTED]", s)
        hits += n
    return s, hits


def _redact_node(node: Any) -> tuple[Any, int]:
    """Recursively redact secret-shaped literals across dict KEYS, values, and credential-named fields."""
    if isinstance(node, str):
        return _redact_text(node)
    if isinstance(node, list):
        total = 0
        out_list: list[Any] = []
        for item in node:
            red, n = _redact_node(item)
            total += n
            out_list.append(red)
        return out_list, total
    if isinstance(node, dict):
        total = 0
        out_dict: dict[Any, Any] = {}
        for k, v in node.items():
            if isinstance(k, str):
                red_k, n_k = _redact_text(k)
                total += n_k
                if _CRED_KEY_RE.match(k.strip()) or is_credential_key_name(k):
                    # Credential-named key: redact entire value (string, multi-word, number, nested, etc.)
                    if v != "[REDACTED]":
                        total += 1
                    out_dict[red_k] = "[REDACTED]"
                    continue
            else:
                red_k = k
            red_v, n_v = _redact_node(v)
            total += n_v
            out_dict[red_k] = red_v
        return out_dict, total
    return node, 0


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
    threshold_pct: Any = DEFAULT_THRESHOLD_PCT,
) -> dict[str, Any]:
    """Check compaction trigger against declared context window; invalid/NaN/undeclared = unknown."""
    if type(context_window) is not int or context_window <= 0:
        return {"status": "unknown", "reason": "context_window_undeclared", "should_compact": False, "percent_used": None, "absence_claimable": False}
    if type(used_tokens) is not int or used_tokens < 0:
        return {"status": "unknown", "reason": "used_tokens_invalid", "should_compact": False, "percent_used": None, "absence_claimable": False}
    if isinstance(threshold_pct, bool) or not isinstance(threshold_pct, (int, float)) or not math.isfinite(float(threshold_pct)):
        return {"status": "unknown", "reason": "threshold_invalid", "should_compact": False, "percent_used": None, "absence_claimable": False}
    tp = float(threshold_pct)
    if tp <= 0.0 or tp > 1.0:
        return {"status": "unknown", "reason": "threshold_out_of_range", "should_compact": False, "percent_used": None, "absence_claimable": False}
    pct = round(used_tokens / context_window, 4)
    return {
        "status": "known",
        "reason": "threshold_reached" if pct >= tp else "below_threshold",
        "should_compact": pct >= tp,
        "percent_used": pct,
        "threshold_pct": tp,
        "context_window": context_window,
        "used_tokens": used_tokens,
        "absence_claimable": False,
    }


def _exact_id_bound(text: str, bound_record_ids: set[str] | None) -> bool:
    """Exact standalone token match: ``run-1.`` at sentence end binds; ``run-1.5``, ``x.run-1``, ``run-1.evil``, ``run-10`` do NOT."""
    if not bound_record_ids:
        return False
    valid_ids = [rid.strip() for rid in bound_record_ids if isinstance(rid, str) and rid.strip()]
    if not valid_ids:
        return False
    return any(
        re.search(
            rf"(?<![A-Za-z0-9_.\-]){re.escape(rid)}(?![A-Za-z0-9_\-])(?!(?:\.[A-Za-z0-9_\-]))",
            text,
        )
        for rid in valid_ids
    )


_REF_WORDS: frozenset[str] = frozenset({"see", "ref", "verified", "per", "from", "ok", "done", "status", "id"})
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]*")


def _claims_bound(
    text: str,
    bound_record_ids: set[str] | None,
    bound_records: dict[str, str] | None = None,
) -> bool:
    """Per-claim binding closing clause-escape (e.g. ``Invented all results, run-1`` / ``Invented: run-1``).

    * Every non-empty clause must contain an exact standalone bound id token.
    * When ``bound_records`` (id -> content) is supplied, every content word in the clause
      (excluding the id and ref words) must appear in the referenced record's content.
    * When only ``bound_record_ids`` is supplied, a clause binds ONLY if it is a bare citation
      (no unverified free-prose claim words alongside the id).
    """
    if not bound_record_ids:
        return False
    valid_ids = [rid.strip() for rid in bound_record_ids if isinstance(rid, str) and rid.strip()]
    if not valid_ids:
        return False
    clauses = [c.strip() for c in re.split(r"(?:[;\n]+|(?<=\S)\.\s+)", text) if c.strip()]
    if not clauses:
        return False
    for clause in clauses:
        if not _exact_id_bound(clause, bound_record_ids):
            return False
        matched_ids = [
            rid
            for rid in valid_ids
            if re.search(rf"(?<![A-Za-z0-9_.\-]){re.escape(rid)}(?![A-Za-z0-9_\-])(?!(?:\.[A-Za-z0-9_\-]))", clause)
        ]
        # Remove matched ids before checking remaining prose tokens.
        remainder = clause
        for rid in matched_ids:
            remainder = re.sub(
                rf"(?<![A-Za-z0-9_.\-]){re.escape(rid)}(?![A-Za-z0-9_\-])(?!(?:\.[A-Za-z0-9_\-]))",
                " ",
                remainder,
            )
        extra_words = [w.lower() for w in _WORD_RE.findall(remainder) if w.lower() not in _REF_WORDS]
        if not extra_words:
            continue
        if not bound_records:
            return False
        rec_blob = " ".join(str(bound_records.get(rid, "")).lower() for rid in matched_ids)
        rec_words = {w.lower() for w in _WORD_RE.findall(rec_blob)}
        if not all(w in rec_words for w in extra_words):
            return False
    return True


def validate_anchored_summary(
    summary: Any,
    *,
    bound_record_ids: set[str] | None = None,
    bound_records: dict[str, str] | None = None,
) -> tuple[bool, dict[str, Any], list[str], list[str], int]:
    """Validate all 5 required summary sections (no extra keys, not all empty), redact secrets, mark unbound unverified."""
    if not isinstance(summary, dict):
        return False, {}, ["summary_not_object"], [], 0
    extra = sorted(str(k) for k in summary if k not in REQUIRED_SECTIONS)
    if extra:
        return False, {}, [f"extra_summary_key:{extra[0]}"], [], 0
    missing = [s for s in REQUIRED_SECTIONS if s not in summary]
    if missing:
        return False, {}, [f"missing_section:{s}" for s in missing], [], 0
    clean: dict[str, Any] = {}
    unverified_sections: list[str] = []
    redactions = 0
    any_non_empty = False
    for sec in REQUIRED_SECTIONS:
        val = summary[sec]
        if val is None:
            clean[sec] = ""
        elif isinstance(val, str):
            red, n = _redact_text(val)
            redactions += n
            clean[sec] = red
            if red.strip():
                any_non_empty = True
                if not _claims_bound(red, bound_record_ids, bound_records):
                    unverified_sections.append(sec)
        elif isinstance(val, list) and all(isinstance(item, str) for item in val):
            red_list: list[str] = []
            for item in val:
                red, n = _redact_text(item)
                redactions += n
                red_list.append(red)
            clean[sec] = red_list
            if any(item.strip() for item in red_list):
                any_non_empty = True
                if not all(_claims_bound(item, bound_record_ids, bound_records) for item in red_list if item.strip()):
                    unverified_sections.append(sec)
        else:
            return False, {}, [f"invalid_section_type:{sec}"], [], 0
    if not any_non_empty:
        return False, clean, ["summary_empty"], unverified_sections, redactions
    return True, clean, [], unverified_sections, redactions


def _turn_text(turn: dict[str, Any]) -> str:
    return str(turn.get("content") or "")


def _split_tail_preserving_pairs(turns: list[dict[str, Any]], keep_tail: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep the last ``keep_tail`` turns verbatim without splitting a tool_call/tool_result pair."""
    if keep_tail <= 0 or not turns:
        return list(turns), []
    cut = max(0, len(turns) - keep_tail)
    while cut > 0 and turns[cut].get("role") == "tool_result" and turns[cut - 1].get("role") == "tool_call":
        cut -= 1
    return turns[:cut], turns[cut:]


def _is_external_endpoint(endpoint: str, may_train: bool, endpoint_record: dict[str, Any] | None = None) -> bool:
    """Determine locality from declared endpoint registry/kind (NEVER label prefix); unknown = external."""
    if may_train:
        return True
    if isinstance(endpoint_record, dict):
        return not (
            endpoint_record.get("kind") == "local"
            and endpoint_record.get("transport") == "loopback_http"
            and endpoint_record.get("may_train") is False
        )
    # Without a declared registry record, fail closed: treat as external.
    return True


def compact_history(
    turns: Any,
    *,
    summary_payload: dict[str, Any] | None = None,
    keep_tail: int = DEFAULT_KEEP_TAIL,
    endpoint: str = "local-qwen-coder",
    endpoint_record: dict[str, Any] | None = None,
    may_train: bool = False,
    data_class: str = "general",
    permission_rules: list[dict[str, Any]] | None = None,
    headless: bool = False,
    bound_record_ids: set[str] | None = None,
    bound_records: dict[str, str] | None = None,
    model_claimed_tokens_after: int | None = None,
    prior_original_total: int | None = None,
    actual_model: str | None = None,
    gateway_id: str | None = None,
) -> dict[str, Any]:
    """Compact conversation history with fail-closed gates, secret redaction, and reconciled loss ledger."""
    if not isinstance(turns, list):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "turns_not_list", "absence_claimable": False}
    if type(keep_tail) is not int or keep_tail < 0:
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "invalid_keep_tail", "kept_uncompacted": True, "absence_claimable": False}
    if prior_original_total is not None and (type(prior_original_total) is not int or prior_original_total < 0):
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "invalid_prior_original_total", "kept_uncompacted": True, "absence_claimable": False}
    if len(turns) > MAX_HISTORY_TURNS:
        return {"schema": SCHEMA, "ok": False, "verdict": "partial", "reason": "history_turn_bound_exceeded", "absence_claimable": False}
    for t in turns:
        if not isinstance(t, dict) or not isinstance(t.get("role"), str) or not isinstance(t.get("content", ""), str):
            return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "malformed_turn", "kept_uncompacted": True, "absence_claimable": False}

    # Investigation-class history compacts local-only or refuses on EVERY external endpoint (never label prefix).
    is_ext = _is_external_endpoint(endpoint, may_train, endpoint_record)
    if data_class != "general" and is_ext:
        res_inv: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "blocked",
            "reason": "investigation_external_absolute_deny",
            "seal_kind": "unkeyed_sha256_tamper_evident",
            "loss_ledger": {
                "total_turns": len(turns),
                "kept_verbatim": len(turns),
                "summarized": 0,
                "pruned": 0,
                "reconciled": True,
            },
            "absence_claimable": False,
        }
        res_inv["compaction_seal"] = compute_compaction_seal(res_inv)
        return res_inv

    # Fail-closed default: permission_rules=None -> [] (ask-all; headless = deny), NEVER hardcoded allow.
    effective_rules = [] if permission_rules is None else permission_rules
    perm = pe.evaluate_permission(
        tool="model_send",
        endpoint=endpoint,
        may_train=may_train,
        data_class=data_class,
        rules=effective_rules,
        headless=headless,
    )
    if perm["decision"] != "allow":
        res_blk: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "blocked" if perm["decision"] == "deny" else "unknown",
            "reason": perm["reason_code"],
            "seal_kind": "unkeyed_sha256_tamper_evident",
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
            "seal_kind": "unkeyed_sha256_tamper_evident",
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

    ok_sum, clean_sum, sum_errs, unverified_sections, secret_redactions = validate_anchored_summary(
        summary_payload, bound_record_ids=bound_record_ids, bound_records=bound_records
    )
    if not ok_sum:
        res_bad: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "unknown",
            "reason": sum_errs[0],
            "seal_kind": "unkeyed_sha256_tamper_evident",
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
    safe_tail: list[dict[str, Any]] = []
    for t in tail:
        red_t, n_t = _redact_node(t)
        secret_redactions += n_t
        safe_tail.append(red_t)
    tail = safe_tail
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
    original_total = max(prior_original_total, total_turns) if prior_original_total is not None else total_turns

    tokens_before = sum(_estimate_tokens(_turn_text(t)) for t in turns)
    summary_text = json.dumps(clean_sum, sort_keys=True, ensure_ascii=False)
    tokens_after = _estimate_tokens(summary_text) + sum(_estimate_tokens(_turn_text(t)) for t in tail)
    token_mismatch = model_claimed_tokens_after is not None and model_claimed_tokens_after != tokens_after
    summary_digest = _sha256_text(summary_text)

    verdict = "partial" if (unverified_sections or secret_redactions > 0) else "complete"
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

    reason = (
        "summary_sections_unverified" if unverified_sections
        else ("summary_secrets_redacted" if secret_redactions > 0 else None)
    )
    out: dict[str, Any] = {
        "schema": SCHEMA,
        "ok": True,
        "verdict": verdict,
        "reason": reason,
        "seal_kind": "unkeyed_sha256_tamper_evident",
        "summary": clean_sum,
        "summary_digest": summary_digest,
        "unverified_sections": unverified_sections,
        "progress_unverified": "progress" in unverified_sections,
        "secret_redactions_count": secret_redactions,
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
    if "summary" in record and "summary_digest" in record:
        recomputed = _sha256_text(json.dumps(record["summary"], sort_keys=True, ensure_ascii=False))
        if recomputed != record["summary_digest"]:
            return False, "summary_digest_mismatch"
    return True, None


def context_compaction_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {"schema": SCHEMA, "verdict": "complete", "reason": None, "absence_claimable": False},
            "partial": {"schema": SCHEMA, "verdict": "partial", "reason": "summary_sections_unverified", "absence_claimable": False},
            "unknown": {"schema": SCHEMA, "verdict": "unknown", "reason": "context_window_undeclared", "absence_claimable": False},
            "blocked": {"schema": SCHEMA, "verdict": "blocked", "reason": "investigation_external_absolute_deny", "absence_claimable": False},
        },
    }
