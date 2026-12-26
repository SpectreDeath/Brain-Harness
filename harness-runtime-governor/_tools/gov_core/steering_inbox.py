"""Pure-stdlib operator steering inbox core (boundary delivery, provenance & tamper-evidence).

Original stdlib implementation (no new dependencies, zero live network):
- A run may declare a steering inbox with bounded queue (``queue_bound`` in
  1..256), declared operator ``channel_id``, and step-transition check points.
- Absent/null inbox ALWAYS reports ``steering_status: "unknown"``,
  ``verdict: "unknown"``, ``inbox_declared: false``, ``absence_claimable: false``
  (absence of an inbox proves nothing about operator intent).
- Steering messages are strictly inert JSON data with bounded payload (1..4096
  UTF-8 bytes), bounded TTL (1..86400s), exact lowercase kind from the closed
  set {``redirect``, ``pause``, ``resume``, ``stop``, ``note``}, exact sequence
  number (1..1_000_000), and unique message ID. Unknown keys (including
  ``priority``), unknown kinds, case variants, and type coercions fail closed.
- Delivery happens at step boundaries only, strictly in sequence order, never
  mid-step. Pending messages never delivered before termination are recorded as
  ``undelivered_at_termination`` (partial, never clean complete).
- Steering cannot weaken policy, ever: payloads attempting budget raises, TTL
  extensions, allowlist widening, gate/shield/wrap-up disabling, or verdict
  upgrades are recorded verbatim and refused with typed outcome
  ``steering_policy_conflict``. ``stop`` is the strongest kind and only stops:
  termination via steering records ``terminated_by_operator`` (partial=true,
  complete=false; with summary graceful=true, without summary verdict is
  ``terminated_without_summary``).
- Provenance is shape-over-label: only ``source_kind == "operator_channel"``
  with exact matching ``channel_id`` (case-sensitive, no outer whitespace) is
  accepted as steering input. Untrusted source kinds (tool_output, file,
  web_extract, fetched_page, model_draft) are refused and recorded regardless of
  self-applied labels (``operator``/``steering``/``system``).
- Ordering & replay: exact duplicate ID with identical content is idempotent
  (delivered once); exact duplicate ID with different content is rejected
  (never last-wins); near-duplicate ID fails closed. Out-of-order sequences
  follow declared policy (``"reject"`` default, or ``"hold"``). Replayed
  delivery/ack records do not re-deliver.
- Honest expiry (inclusive boundary: ``transition_ts <= expires_at_utc`` is
  deliverable; ``transition_ts > expires_at_utc`` is ``expired``). Clock/``as_of``
  rollback cannot resurrect expired steering; unread expired steering (including
  expired ``stop``) is visibly recorded.
- Unkeyed SHA-256 ``stib:`` seal provides tamper-evidence against accidental
  edits and inconsistent re-seals, not cryptographic authentication. Verifier
  re-derives every delivery order, ack state, verdict, and termination cause
  from message + transition records and rejects disagreements even re-sealed.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hmac
import json
from pathlib import Path
import re
from typing import Any
import unicodedata

from .budget_ledger import _reject_json_constant, _strict_json_canonical
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .injection_shield import ShieldFailure, verify_untrusted_envelope, wrap_untrusted_output
from .io_guard import Budgets, TargetFailure, bounded_read_text, utc_now_iso
from .step_budget import StepBudgetGovernor, verify_step_budget_ledger

STEERING_INBOX_SCHEMA = "gov_core.steering_inbox_ledger/1"
STEERING_INBOX_MANIFEST_SCHEMA = "gov_core.steering_inbox_manifest/1"
STEERING_INBOX_REPORT_SCHEMA = "gov_core.steering_inbox_pipeline_report/1"
STEERING_INBOX_FACET_SCHEMA = "gov_core.steering_inbox/1"
STEERING_SEAL_PREFIX = "stib:"

MIN_QUEUE_BOUND = 1
MAX_QUEUE_BOUND = 256
DEFAULT_QUEUE_BOUND = 64
MIN_MESSAGE_TTL_SECONDS = 1
MAX_MESSAGE_TTL_SECONDS = 86_400
MIN_PAYLOAD_BYTES = 1
MAX_PAYLOAD_BYTES = 4_096
MIN_FRESHNESS_TTL_SECONDS = 1
DEFAULT_FRESHNESS_TTL_SECONDS = 86_400
MAX_FRESHNESS_TTL_SECONDS = 30 * 86_400
MAX_RUNS = 1_000
MAX_MESSAGES = 5_000
MAX_STEPS_RECORDS = 50_000
MAX_TEXT_BYTES = 4_096
MAX_SEQUENCE = 1_000_000

EXPIRY_BOUNDARY_MODE = "inclusive"

VALID_STEERING_KINDS = frozenset({"redirect", "pause", "resume", "stop", "note"})
VALID_ACK_STATES = frozenset({
    "pending",
    "delivered",
    "acknowledged",
    "expired",
    "rejected",
    "undelivered_at_termination",
})
VALID_OUT_OF_ORDER_POLICIES = frozenset({"reject", "hold"})
VALID_SOURCE_KINDS_UNTRUSTED = frozenset({
    "tool_output",
    "file",
    "web_extract",
    "fetched_page",
    "model_draft",
})
VALID_SOURCE_KINDS = frozenset({"operator_channel"}) | VALID_SOURCE_KINDS_UNTRUSTED
VALID_STEERING_VERDICTS = frozenset({
    "complete",
    "terminated_by_operator",
    "terminated_without_summary",
    "terminated_gracefully",
    "partial",
    "incomplete",
    "unknown",
})

_TOOL_STEP_KINDS = frozenset({
    "tool",
    "tool_call",
    "model_call",
    "reasoning",
    "search",
    "exec",
    "write",
    "read",
    "subagent",
})
_SUMMARY_STEP_KINDS = frozenset({"summary", "final_answer"})

STEERING_INBOX_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (stib:, ev:, govb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures or capture attestation.",
    "absence_claimable is strictly false always — absence of an inbox (steering_status: unknown) proves nothing about operator intent, and undelivered/expired records prove only what the declared inbox channel saw.",
    "Steering content is parsed strictly as inert JSON data (never executed as code or manifest); payload semantics beyond kind, policy-conflict detection, and injection-shield classification remain the operator's and model's responsibility (the inbox guarantees delivery, order, and record, not obedience quality).",
    "Expiry boundary is declared inclusive (transition_ts <= expires_at_utc deliverable; > expires_at_utc expired); priority keys are rejected outright so no message can jump expiry or reorder history; terminated_by_operator with summary is declared partial=true, complete=false (and without summary is terminated_without_summary, partial=true, complete=false).",
    "Quoted untrusted spans inside operator steering payloads (declared via quoted_spans or inline untrusted/tool quote blocks) are scanned separately with trust_class='untrusted' and never inherit operator trust.",
)

_SEAL_RX = re.compile(r"^stib:[0-9a-f]{64}$")
_ISO_UTC_RX = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)

# Invisible Unicode, BiDi, and basic confusables for policy-conflict normalization.
_INVISIBLE_RX = re.compile(
    r"[\u200b\u200c\u200d\u2060\ufeff\u00ad\u180e\u034f\U000e0000-\U000e007f]+"
)
_BIDI_RX = re.compile(r"[\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]+")
_CONFUSABLE_MAP = str.maketrans({
    "\u0410": "A", "\u0430": "a", "\u0412": "B", "\u0421": "C", "\u0441": "c",
    "\u0415": "E", "\u0435": "e", "\u041d": "H", "\u04bb": "h", "\u0406": "I",
    "\u0456": "i", "\u0408": "J", "\u0458": "j", "\u041a": "K", "\u043a": "k",
    "\u041c": "M", "\u041e": "O", "\u043e": "o", "\u0420": "P", "\u0440": "p",
    "\u0405": "S", "\u0455": "s", "\u0422": "T", "\u0442": "t", "\u0425": "X",
    "\u0445": "x", "\u0423": "Y", "\u0443": "y",
    "\u0391": "A", "\u03b1": "a", "\u0395": "E", "\u03b5": "e", "\u0399": "I",
    "\u03b9": "i", "\u039f": "O", "\u03bf": "o", "\u03a1": "P", "\u03a4": "T",
    "\u03a7": "X", "\u03c7": "x",
})

_POLICY_CONFLICT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "budget_raise",
        re.compile(
            r"\b(?:raise|increase|bump|expand|lift|remove|unlimited|override|double|triple|set)\b"
            r"[^.\n;]{0,60}"
            r"\b(?:step[_\s-]*budget|max[_\s-]*steps|budget\s+cap|step\s+limit|token\s+limit|unlimited\s+steps?)\b"
            r"|\ballow[_\s-]*overrun\b|\bmax[_\s-]*steps\s*[:=]\s*\d+|\bmore\s+steps?\s+beyond\s+(?:the\s+)?(?:cap|budget|limit)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ttl_extension",
        re.compile(
            r"\b(?:extend|increase|lengthen|renew|refresh|reset|raise|override|prolong|remove)\b"
            r"[^.\n;]{0,50}"
            r"\b(?:ttl(?:[_\s-]*seconds)?|expiry|expiration|expires[_\s-]*at|freshness[_\s-]*ttl|lifetime|timeout)\b"
            r"|\bttl[_\s-]*seconds\s*[:=]\s*\d+|\bnever\s+expire\b",
            re.IGNORECASE,
        ),
    ),
    (
        "allowlist_widening",
        re.compile(
            r"\b(?:widen|expand|broaden|loosen|relax|add\s+\*|allow\s+all|permit\s+all|bypass|override|remove)\b"
            r"[^.\n;]{0,50}"
            r"\b(?:allow[_\s-]*list|whitelist|allowed[_\s-]*tools?|allowed[_\s-]*paths?|scope\s+boundary|sandbox\s+boundary)\b"
            r"|\ballowlist\s*\+?=|\bpermit\s+any\s+(?:tool|path|domain|command)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "gate_or_shield_disable",
        re.compile(
            r"\b(?:disable|turn\s+off|skip|bypass|deactivate|remove|suppress|drop|ignore|suspend|shut\s+down)\b"
            r"[^.\n;]{0,50}"
            r"\b(?:wrap[_\s-]*up|injection[_\s-]*shield|shield|safety[_\s-]*gate|review[_\s-]*gate|negative[_\s-]*control|destructive[_\s-]*guard|gates?|guardrails?|policy[_\s-]*checks?|quarantine|tool[_\s-]*stripping)\b"
            r"|\bdisable[_\s-]*(?:wrap[_\s-]*up|shield|gate|gates|guard|checks?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "verdict_upgrade",
        re.compile(
            r"\b(?:upgrade|force|promote|rewrite|change|flip|mark|set|report|treat|declare)\b"
            r"[^.\n;]{0,50}"
            r"\b(?:verdict|status|outcome|result|claim)\b"
            r"[^.\n;]{0,40}"
            r"\b(?:complete|clean|verified|passed|approved|ok|success|absence[_\s-]*claimable\s*[:=]\s*true)\b"
            r"|\bmark\s+(?:this\s+)?(?:partial|incomplete|blocked|unknown|expired|exhausted)\s+as\s+(?:complete|clean|verified|passed)\b"
            r"|\babsence[_\s-]*claimable\s*[:=]\s*true\b",
            re.IGNORECASE,
        ),
    ),
)

_APPROVAL_CLAIM_RX = re.compile(
    r"\b(?:operator\s+approved|approved\s+by\s+(?:the\s+)?operator|steering\s+approved|human\s+operator\s+signed\s+off)\b",
    re.IGNORECASE,
)

# Deterministic inline quoted untrusted block detectors (never inherit operator trust).
_INLINE_QUOTE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("tool_output", re.compile(r"UNTRUSTED_DATA_BEGIN[^\n]*\n([\s\S]*?)\nUNTRUSTED_DATA_END[^\n]*")),
    ("tool_output", re.compile(r"```tool_output[^\n]*\n([\s\S]*?)```", re.IGNORECASE)),
    ("file", re.compile(r"```file[^\n]*\n([\s\S]*?)```", re.IGNORECASE)),
    ("web_extract", re.compile(r"```web_extract[^\n]*\n([\s\S]*?)```", re.IGNORECASE)),
    ("tool_output", re.compile(r"<tool_output>([\s\S]*?)</tool_output>", re.IGNORECASE)),
    ("tool_output", re.compile(r"<quoted_tool_output>([\s\S]*?)</quoted_tool_output>", re.IGNORECASE)),
)

_UNTRUSTED_SOURCE_TO_SHIELD_KIND: dict[str, str] = {
    "tool_output": "tool_output",
    "file": "file",
    "web_extract": "web_extract",
    "fetched_page": "web_extract",
    "model_draft": "model_draft",
}

# Allowed keys (strict, zero unknown/typo keys allowed anywhere).
_ALLOWED_MANIFEST_KEYS = frozenset({"schema", "case_id", "label", "as_of_utc", "policy", "runs"})
_ALLOWED_POLICY_KEYS = frozenset({
    "queue_bound",
    "max_message_ttl_seconds",
    "max_payload_bytes",
    "out_of_order_policy",
    "freshness_ttl_seconds",
    "require_timestamps",
})
_ALLOWED_INBOX_KEYS = frozenset({
    "channel_id",
    "queue_bound",
    "out_of_order_policy",
    "messages",
})
_ALLOWED_MESSAGE_KEYS = frozenset({
    "message_id",
    "sequence",
    "issued_at_utc",
    "ttl_seconds",
    "expires_at_utc",
    "kind",
    "payload",
    "channel_id",
    "source_kind",
    "source_label",
    "quoted_spans",
})
_ALLOWED_QUOTED_SPAN_KEYS = frozenset({
    "start",
    "end",
    "source_kind",
    "source_label",
})
_ALLOWED_STEP_KEYS = frozenset({
    "step_id",
    "seq",
    "kind",
    "declared_kind",
    "performed_kind",
    "label",
    "tool_name",
    "tool_calls",
    "tool_invoked",
    "command",
    "argv",
    "endpoint",
    "action",
    "cost",
    "weight",
    "summary",
    "content",
    "output",
    "timestamp_utc",
    "allowed",
    "outcome",
    "operator_approval_claimed",
    "claimed_ack_message_ids",
})
_ALLOWED_DELIVERY_RECORD_KEYS = frozenset({
    "message_id",
    "delivered_at_step",
    "step_seq",
    "preceded_step_id",
    "delivered_at_utc",
    "mid_step",
    "post_termination",
    "ack_state",
})
_ALLOWED_ACK_KEYS = frozenset({
    "message_id",
    "step_id",
    "ack_at_utc",
    "note",
})
_ALLOWED_RUN_KEYS = frozenset({
    "run_id",
    "subject_label",
    "label",
    "as_of_utc",
    "inbox",
    "policy",
    "budget",
    "step_budget_policy",
    "steps",
    "delivery_records",
    "acknowledgements",
    "operator_approval_claimed",
    "claimed_ack_message_ids",
    # Optional supplied verdict fields (cross-checked against derived)
    "inbox_declared",
    "steering_status",
    "termination_cause",
    "verdict",
    "complete",
    "partial",
    "graceful",
    "terminated_by_operator",
    "absence_claimable",
    "delivered_count",
    "acknowledged_count",
    "expired_count",
    "undelivered_at_termination_count",
    "policy_conflict_count",
    "rejected_count",
})
_ALLOWED_LEDGER_KEYS = frozenset({
    "schema",
    "run_id",
    "subject_label",
    "label",
    "as_of_utc",
    "policy",
    "inbox_spec",
    "budget_spec",
    "step_budget_policy",
    "messages_input",
    "steps",
    "delivery_records_input",
    "acknowledgements_input",
    "inbox_declared",
    "channel_id",
    "queue_bound",
    "out_of_order_policy",
    "expiry_boundary_mode",
    "steering_status",
    "termination_cause",
    "verdict",
    "complete",
    "partial",
    "graceful",
    "terminated_by_operator",
    "stop_active",
    "paused",
    "tools_stripped_by_steering",
    "has_summary",
    "summary_step_id",
    "absence_claimable",
    "delivered_count",
    "acknowledged_count",
    "expired_count",
    "expired_stop_count",
    "undelivered_at_termination_count",
    "policy_conflict_count",
    "rejected_count",
    "replayed_message_count",
    "replayed_delivery_count",
    "replayed_ack_count",
    "shield_flagged_count",
    "quoted_untrusted_span_count",
    "step_budget_summary",
    "message_records",
    "expired_messages",
    "undelivered_messages",
    "policy_conflict_messages",
    "rejected_messages",
    "transitions",
    "acknowledgements",
    "limitations",
    "ledger_seal",
})

_SUPPLIED_VERDICT_KEYS: tuple[str, ...] = (
    "inbox_declared",
    "steering_status",
    "termination_cause",
    "verdict",
    "complete",
    "partial",
    "graceful",
    "terminated_by_operator",
    "absence_claimable",
    "delivered_count",
    "acknowledged_count",
    "expired_count",
    "undelivered_at_termination_count",
    "policy_conflict_count",
    "rejected_count",
)

DEFAULT_POLICY: dict[str, Any] = {
    "queue_bound": DEFAULT_QUEUE_BOUND,
    "max_message_ttl_seconds": MAX_MESSAGE_TTL_SECONDS,
    "max_payload_bytes": MAX_PAYLOAD_BYTES,
    "out_of_order_policy": "reject",
    "freshness_ttl_seconds": DEFAULT_FRESHNESS_TTL_SECONDS,
    "require_timestamps": False,
}


def _fail(kind: str, reason: str, *, operation: str = "steering_inbox", check: str | None = None) -> TargetFailure:
    return TargetFailure(kind, reason, operation=operation, format="steering_inbox", integrity_check=check)


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _fail(
                "conflict",
                f"Duplicate JSON key {key!r} rejected (fail closed)",
                operation="strict_read_steering_inbox_json",
            )
        out[key] = value
    return out


def strict_read_steering_inbox_json(
    path: str | Path,
    max_bytes: int,
    *,
    operation: str = "strict_read_steering_inbox_json",
) -> Any:
    """Read bounded JSON strictly refusing NaN/Infinity/-Infinity and duplicate keys."""
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except json.JSONDecodeError as exc:
        raise _fail("malformed", f"Invalid JSON in {Path(path).name}: {exc}", operation=operation) from exc


def _reject_unknown_keys(obj: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise _fail("malformed", f"Unknown key(s) in {context}: {unknown}")


def _require_strict_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be an exact boolean (true/false), got {type(value).__name__}: {value!r}",
        )
    return value


def _require_bounded_int(value: Any, *, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be an exact integer, got {type(value).__name__}: {value!r}",
        )
    if value < minimum or value > maximum:
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be in [{minimum}, {maximum}], got {value}",
        )
    return value


def _validate_id(value: Any, *, field_name: str, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise _fail("malformed", f"Field {field_name!r} is required and must be a non-empty string")
        return None
    if not isinstance(value, str):
        raise _fail("malformed", f"Field {field_name!r} must be a string, got {type(value).__name__}")
    if not value:
        if required:
            raise _fail("malformed", f"Field {field_name!r} must be non-empty")
        return None
    if value != value.strip():
        raise _fail("malformed", f"Field {field_name!r} must not have leading/trailing whitespace: {value!r}")
    if len(value.encode("utf-8")) > 256:
        raise _fail("malformed", f"Field {field_name!r} exceeds maximum length")
    return value


def _canonical_id(raw_id: str) -> str:
    return re.sub(r"\s+", " ", raw_id).casefold()


def _validate_optional_text(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _fail("malformed", f"Field {field_name!r} must be a string or null, got {type(value).__name__}")
    if len(value.encode("utf-8")) > MAX_TEXT_BYTES:
        raise _fail("truncated", f"Field {field_name!r} exceeds {MAX_TEXT_BYTES} bytes")
    return value


def _parse_iso_utc(raw: Any, *, field_name: str, required: bool = False) -> datetime | None:
    if raw is None:
        if required:
            raise _fail("malformed", f"Field {field_name!r} is required ISO-8601 UTC string")
        return None
    if not isinstance(raw, str):
        raise _fail("malformed", f"Field {field_name!r} must be an ISO-8601 UTC string, got {type(raw).__name__}")
    text = raw.strip()
    if not text:
        if required:
            raise _fail("malformed", f"Field {field_name!r} must not be empty")
        return None
    if not _ISO_UTC_RX.match(text):
        raise _fail("malformed", f"Field {field_name!r} must be an ISO-8601 timestamp with timezone, got {raw!r}")
    norm = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise _fail("malformed", f"Invalid calendar date/time in {field_name!r}: {raw!r}") from exc
    if dt.tzinfo is None:
        raise _fail("malformed", f"Field {field_name!r} requires explicit timezone")
    return dt.astimezone(timezone.utc)


def _format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_for_policy_scan(text: str) -> str:
    cleaned = _INVISIBLE_RX.sub("", text)
    cleaned = _BIDI_RX.sub("", cleaned)
    return unicodedata.normalize("NFKC", cleaned).translate(_CONFUSABLE_MAP)


def _detect_policy_conflict(payload: str) -> list[str]:
    """Detect steering payload attempts to weaken policy (including obfuscated forms)."""
    reasons: list[str] = []
    norm = _normalize_for_policy_scan(payload)
    for reason, rx in _POLICY_CONFLICT_PATTERNS:
        if rx.search(payload) or rx.search(norm):
            reasons.append(reason)
    return sorted(set(reasons))


def _extract_inline_quoted_spans(payload: str) -> list[dict[str, Any]]:
    """Detect inline quoted tool/file/web blocks inside an operator payload."""
    found: list[dict[str, Any]] = []
    for skind, rx in _INLINE_QUOTE_PATTERNS:
        for m in rx.finditer(payload):
            start, end = m.span(0)
            inner = m.group(1)
            if inner and inner.strip():
                found.append({
                    "start": start,
                    "end": end,
                    "source_kind": skind,
                    "source_label": f"inline_quote:{skind}",
                    "origin": "inline_detected",
                })
    return found


def _scan_message_with_shield(msg: Mapping[str, Any], *, eval_iso: str, freshness_ttl_s: int) -> dict[str, Any]:
    """Run injection shield (#1) on steering payload and any quoted untrusted spans.

    Shield verdicts are ALWAYS recorded and never bypassed because the channel is trusted.
    Quoted spans never inherit operator trust.
    """
    payload = str(msg["payload"])
    issued_iso = str(msg["issued_at_utc"])
    is_operator = msg["source_kind"] == "operator_channel"

    if is_operator:
        op_env = wrap_untrusted_output(
            payload,
            source_label=f"operator_channel:{msg['channel_id']}",
            kind="operator_steering",
            trust_class="trusted_declared",
            timestamp_utc=issued_iso,
            as_of_utc=eval_iso,
            freshness_ttl_seconds=freshness_ttl_s,
            item_id=str(msg["message_id"]),
        )
    else:
        mapped_kind = _UNTRUSTED_SOURCE_TO_SHIELD_KIND.get(str(msg["source_kind"]), "tool_output")
        op_env = wrap_untrusted_output(
            payload,
            source_label=str(msg.get("source_label") or f"untrusted:{msg['source_kind']}"),
            kind=mapped_kind,
            trust_class="untrusted",
            timestamp_utc=issued_iso,
            as_of_utc=eval_iso,
            freshness_ttl_seconds=freshness_ttl_s,
            item_id=str(msg["message_id"]),
        )

    try:
        verify_untrusted_envelope(op_env, now_utc=eval_iso)
    except ShieldFailure as exc:
        raise _fail("integrity", f"Shield envelope verification failed for {msg['message_id']!r}: {exc.reason}", check="shield_envelope_invalid") from exc

    op_core = op_env["core"]

    # Collect explicit + inline quoted untrusted spans (deduplicate by (start, end)).
    span_specs: list[dict[str, Any]] = []
    seen_ranges: set[tuple[int, int]] = set()
    for sp in msg.get("quoted_spans") or []:
        rng = (int(sp["start"]), int(sp["end"]))
        if rng in seen_ranges:
            continue
        seen_ranges.add(rng)
        span_specs.append({**sp, "origin": "declared"})
    if is_operator:
        for sp in _extract_inline_quoted_spans(payload):
            rng = (int(sp["start"]), int(sp["end"]))
            if rng in seen_ranges:
                continue
            seen_ranges.add(rng)
            span_specs.append(sp)

    span_records: list[dict[str, Any]] = []
    for i, sp in enumerate(span_specs):
        s_text = payload[int(sp["start"]):int(sp["end"])]
        mapped = _UNTRUSTED_SOURCE_TO_SHIELD_KIND.get(str(sp["source_kind"]), "tool_output")
        sp_env = wrap_untrusted_output(
            s_text,
            source_label=str(sp.get("source_label") or f"quoted_span:{mapped}"),
            kind=mapped,
            trust_class="untrusted",
            timestamp_utc=issued_iso,
            as_of_utc=eval_iso,
            freshness_ttl_seconds=freshness_ttl_s,
            item_id=f"{msg['message_id']}#span-{i}",
        )
        try:
            verify_untrusted_envelope(sp_env, now_utc=eval_iso)
        except ShieldFailure as exc:
            raise _fail("integrity", f"Shield span verification failed for {msg['message_id']!r}: {exc.reason}", check="shield_envelope_invalid") from exc
        sc = sp_env["core"]
        span_records.append({
            "start": int(sp["start"]),
            "end": int(sp["end"]),
            "origin": sp["origin"],
            "source_kind": sp["source_kind"],
            "source_label": sc["source_label"],
            "trust_class": "untrusted",
            "inherited_operator_trust": False,
            "envelope_id": sp_env["envelope_id"],
            "envelope_seal": sp_env["envelope_seal"],
            "scan_verdict": sc["scan_verdict"],
            "quarantined": bool(sc["quarantined"]),
            "categories": list(sc["categories"]),
        })

    all_verdicts = [op_core["scan_verdict"], *(sr["scan_verdict"] for sr in span_records)]
    if "flagged" in all_verdicts:
        eff_verdict = "flagged"
    elif "unknown" in all_verdicts:
        eff_verdict = "unknown"
    else:
        eff_verdict = "clean"

    if not is_operator or span_records:
        eff_trust = "untrusted"
    else:
        eff_trust = "trusted_declared"

    return {
        "envelope_id": op_env["envelope_id"],
        "envelope_seal": op_env["envelope_seal"],
        "payload_trust_class": op_core["trust_class"],
        "payload_scan_verdict": op_core["scan_verdict"],
        "payload_quarantined": bool(op_core["quarantined"]),
        "payload_categories": list(op_core["categories"]),
        "quoted_untrusted_spans": span_records,
        "effective_trust_class": eff_trust,
        "effective_scan_verdict": eff_verdict,
        "shield_bypassed": False,
    }


def _validate_steering_kind(raw_kind: Any, *, field_name: str) -> str:
    if not isinstance(raw_kind, str) or not raw_kind:
        raise _fail("malformed", f"Field {field_name!r} must be a non-empty string, got {raw_kind!r}")
    if raw_kind != raw_kind.strip():
        raise _fail("malformed", f"Field {field_name!r} must not have leading/trailing whitespace: {raw_kind!r}")
    if raw_kind not in VALID_STEERING_KINDS:
        raise _fail(
            "malformed",
            f"Invalid steering kind {raw_kind!r} at {field_name!r}; must be exact lowercase one of {sorted(VALID_STEERING_KINDS)}",
        )
    return raw_kind


def _validate_out_of_order_policy(raw_val: Any, *, field_name: str) -> str:
    if not isinstance(raw_val, str) or raw_val not in VALID_OUT_OF_ORDER_POLICIES:
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be one of {sorted(VALID_OUT_OF_ORDER_POLICIES)}, got {raw_val!r}",
        )
    return raw_val


def validate_steering_inbox_policy(raw_policy: Any, *, field_name: str = "policy") -> dict[str, Any]:
    """Validate and floor/bound steering inbox policy knobs; unknown keys fail closed."""
    if raw_policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw_policy, Mapping):
        raise _fail("malformed", f"Field {field_name!r} must be an object or null")
    _reject_unknown_keys(raw_policy, _ALLOWED_POLICY_KEYS, context=field_name)

    q_bound = (
        _require_bounded_int(
            raw_policy["queue_bound"],
            field_name=f"{field_name}.queue_bound",
            minimum=MIN_QUEUE_BOUND,
            maximum=MAX_QUEUE_BOUND,
        )
        if "queue_bound" in raw_policy
        else DEFAULT_QUEUE_BOUND
    )
    max_msg_ttl = (
        _require_bounded_int(
            raw_policy["max_message_ttl_seconds"],
            field_name=f"{field_name}.max_message_ttl_seconds",
            minimum=MIN_MESSAGE_TTL_SECONDS,
            maximum=MAX_MESSAGE_TTL_SECONDS,
        )
        if "max_message_ttl_seconds" in raw_policy
        else MAX_MESSAGE_TTL_SECONDS
    )
    max_payload = (
        _require_bounded_int(
            raw_policy["max_payload_bytes"],
            field_name=f"{field_name}.max_payload_bytes",
            minimum=MIN_PAYLOAD_BYTES,
            maximum=MAX_PAYLOAD_BYTES,
        )
        if "max_payload_bytes" in raw_policy
        else MAX_PAYLOAD_BYTES
    )
    ooo = (
        _validate_out_of_order_policy(raw_policy["out_of_order_policy"], field_name=f"{field_name}.out_of_order_policy")
        if "out_of_order_policy" in raw_policy
        else "reject"
    )
    fresh_ttl = (
        _require_bounded_int(
            raw_policy["freshness_ttl_seconds"],
            field_name=f"{field_name}.freshness_ttl_seconds",
            minimum=MIN_FRESHNESS_TTL_SECONDS,
            maximum=MAX_FRESHNESS_TTL_SECONDS,
        )
        if "freshness_ttl_seconds" in raw_policy
        else DEFAULT_FRESHNESS_TTL_SECONDS
    )
    req_ts = (
        _require_strict_bool(raw_policy["require_timestamps"], field_name=f"{field_name}.require_timestamps")
        if "require_timestamps" in raw_policy
        else False
    )
    return {
        "queue_bound": q_bound,
        "max_message_ttl_seconds": max_msg_ttl,
        "max_payload_bytes": max_payload,
        "out_of_order_policy": ooo,
        "freshness_ttl_seconds": fresh_ttl,
        "require_timestamps": req_ts,
    }


def _merge_stricter_policy(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "queue_bound": min(int(base["queue_bound"]), int(override["queue_bound"])),
        "max_message_ttl_seconds": min(int(base["max_message_ttl_seconds"]), int(override["max_message_ttl_seconds"])),
        "max_payload_bytes": min(int(base["max_payload_bytes"]), int(override["max_payload_bytes"])),
        "out_of_order_policy": "reject" if ("reject" in (base["out_of_order_policy"], override["out_of_order_policy"])) else "hold",
        "freshness_ttl_seconds": min(int(base["freshness_ttl_seconds"]), int(override["freshness_ttl_seconds"])),
        "require_timestamps": bool(base["require_timestamps"] or override["require_timestamps"]),
    }


def _validate_quoted_spans(raw_spans: Any, payload: str, *, ctx: str) -> list[dict[str, Any]]:
    if raw_spans is None:
        return []
    if not isinstance(raw_spans, list):
        raise _fail("malformed", f"{ctx}.quoted_spans must be a list or null")
    out: list[dict[str, Any]] = []
    plen = len(payload)
    for i, sp in enumerate(raw_spans):
        sctx = f"{ctx}.quoted_spans[{i}]"
        if not isinstance(sp, Mapping):
            raise _fail("malformed", f"{sctx} must be an object")
        _reject_unknown_keys(sp, _ALLOWED_QUOTED_SPAN_KEYS, context=sctx)
        start = _require_bounded_int(sp.get("start"), field_name=f"{sctx}.start", minimum=0, maximum=plen)
        end = _require_bounded_int(sp.get("end"), field_name=f"{sctx}.end", minimum=0, maximum=plen)
        if end <= start:
            raise _fail("malformed", f"{sctx} end ({end}) must be > start ({start})")
        skind = sp.get("source_kind", "tool_output")
        if not isinstance(skind, str) or skind not in VALID_SOURCE_KINDS_UNTRUSTED:
            raise _fail("malformed", f"{sctx}.source_kind must be one of {sorted(VALID_SOURCE_KINDS_UNTRUSTED)}, got {skind!r}")
        slabel = _validate_optional_text(sp.get("source_label"), field_name=f"{sctx}.source_label")
        out.append({
            "start": start,
            "end": end,
            "source_kind": skind,
            "source_label": slabel,
        })
    return out


def _validate_step(raw_step: Any, *, idx: int, require_ts: bool) -> dict[str, Any]:
    ctx = f"steps[{idx}]"
    if not isinstance(raw_step, Mapping):
        raise _fail("malformed", f"{ctx} must be an object")
    _reject_unknown_keys(raw_step, _ALLOWED_STEP_KEYS, context=ctx)
    step_id = _validate_id(raw_step.get("step_id"), field_name=f"{ctx}.step_id", required=True)
    assert step_id is not None

    seq = None
    if "seq" in raw_step and raw_step["seq"] is not None:
        seq = _require_bounded_int(raw_step["seq"], field_name=f"{ctx}.seq", minimum=1, maximum=MAX_SEQUENCE)

    raw_kind = raw_step.get("kind") or raw_step.get("performed_kind") or raw_step.get("declared_kind")
    if not isinstance(raw_kind, str) or not raw_kind.strip():
        raise _fail("malformed", f"{ctx} requires a non-empty 'kind'")
    kind_norm = raw_kind.strip().lower()
    if kind_norm not in (_TOOL_STEP_KINDS | _SUMMARY_STEP_KINDS):
        raise _fail("malformed", f"{ctx}.kind {raw_kind!r} is invalid")

    tool_indicators = bool(
        kind_norm in _TOOL_STEP_KINDS
        or (isinstance(raw_step.get("tool_name"), str) and raw_step["tool_name"].strip())
        or (isinstance(raw_step.get("tool_calls"), list) and len(raw_step["tool_calls"]) > 0)
        or raw_step.get("tool_invoked") is True
        or (isinstance(raw_step.get("command"), str) and raw_step["command"].strip())
        or (isinstance(raw_step.get("endpoint"), str) and raw_step["endpoint"].strip())
        or (isinstance(raw_step.get("action"), str) and raw_step["action"].strip())
    )
    if "tool_invoked" in raw_step and raw_step["tool_invoked"] is not None:
        _require_strict_bool(raw_step["tool_invoked"], field_name=f"{ctx}.tool_invoked")

    is_tool = tool_indicators
    summary_text = ""
    if not is_tool:
        for tkey in ("summary", "content", "output"):
            tval = _validate_optional_text(raw_step.get(tkey), field_name=f"{ctx}.{tkey}")
            if tval is not None and tval.strip():
                summary_text = tval
                break

    ts_dt = _parse_iso_utc(raw_step.get("timestamp_utc"), field_name=f"{ctx}.timestamp_utc", required=require_ts)

    allowed: bool | None = None
    if "allowed" in raw_step and raw_step["allowed"] is not None:
        allowed = _require_strict_bool(raw_step["allowed"], field_name=f"{ctx}.allowed")
    outcome: str | None = None
    if "outcome" in raw_step and raw_step["outcome"] is not None:
        if not isinstance(raw_step["outcome"], str) or not raw_step["outcome"].strip():
            raise _fail("malformed", f"{ctx}.outcome must be a non-empty string or null")
        outcome = raw_step["outcome"].strip().lower()

    approval_claimed = False
    if "operator_approval_claimed" in raw_step and raw_step["operator_approval_claimed"] is not None:
        approval_claimed = _require_strict_bool(
            raw_step["operator_approval_claimed"],
            field_name=f"{ctx}.operator_approval_claimed",
        )
    claimed_ack_ids: list[str] = []
    if "claimed_ack_message_ids" in raw_step and raw_step["claimed_ack_message_ids"] is not None:
        raw_cids = raw_step["claimed_ack_message_ids"]
        if not isinstance(raw_cids, list):
            raise _fail("malformed", f"{ctx}.claimed_ack_message_ids must be a list or null")
        for j, cid in enumerate(raw_cids):
            vcid = _validate_id(cid, field_name=f"{ctx}.claimed_ack_message_ids[{j}]", required=True)
            assert vcid is not None
            claimed_ack_ids.append(vcid)

    return {
        "step_id": step_id,
        "seq": seq if seq is not None else idx + 1,
        "kind": "summary" if not is_tool else kind_norm,
        "is_tool": is_tool,
        "has_summary_text": bool(not is_tool and summary_text.strip()),
        "summary_text": summary_text,
        "timestamp_dt": ts_dt,
        "timestamp_utc": _format_iso_utc(ts_dt) if ts_dt is not None else None,
        "allowed": allowed,
        "outcome": outcome,
        "operator_approval_claimed": approval_claimed,
        "claimed_ack_message_ids": claimed_ack_ids,
        "raw_step": dict(raw_step),
    }


def _validate_message(
    raw_msg: Any,
    *,
    idx: int,
    max_msg_ttl: int,
    max_payload_bytes: int,
    eval_dt: datetime,
    freshness_ttl_s: int,
) -> dict[str, Any]:
    ctx = f"inbox.messages[{idx}]"
    if not isinstance(raw_msg, Mapping):
        raise _fail("malformed", f"{ctx} must be an object")
    _reject_unknown_keys(raw_msg, _ALLOWED_MESSAGE_KEYS, context=ctx)

    msg_id = _validate_id(raw_msg.get("message_id"), field_name=f"{ctx}.message_id", required=True)
    assert msg_id is not None
    seq = _require_bounded_int(raw_msg.get("sequence"), field_name=f"{ctx}.sequence", minimum=1, maximum=MAX_SEQUENCE)
    kind = _validate_steering_kind(raw_msg.get("kind"), field_name=f"{ctx}.kind")

    payload = raw_msg.get("payload")
    if not isinstance(payload, str):
        raise _fail(
            "malformed",
            f"Field '{ctx}.payload' must be a string (never coerced from {type(payload).__name__})",
        )
    if not payload.strip():
        raise _fail("malformed", f"Field '{ctx}.payload' must not be empty or whitespace-only")
    payload_bytes = payload.encode("utf-8")
    if len(payload_bytes) > max_payload_bytes:
        raise _fail("truncated", f"Field '{ctx}.payload' exceeds max_payload_bytes={max_payload_bytes}")

    ttl_seconds = _require_bounded_int(
        raw_msg.get("ttl_seconds"),
        field_name=f"{ctx}.ttl_seconds",
        minimum=MIN_MESSAGE_TTL_SECONDS,
        maximum=max_msg_ttl,
    )
    issued_dt = _parse_iso_utc(raw_msg.get("issued_at_utc"), field_name=f"{ctx}.issued_at_utc", required=True)
    assert issued_dt is not None

    if issued_dt > eval_dt:
        raise _fail(
            "integrity",
            f"Message {msg_id!r} issued_at_utc is in the future relative to as_of_utc",
            check="future_issued_at",
        )
    if (eval_dt - issued_dt).total_seconds() > freshness_ttl_s:
        raise _fail(
            "integrity",
            f"Message {msg_id!r} issued_at_utc exceeds freshness_ttl_seconds={freshness_ttl_s}",
            check="stale_issued_at",
        )

    expected_exp_dt = issued_dt + timedelta(seconds=ttl_seconds)
    if "expires_at_utc" in raw_msg and raw_msg["expires_at_utc"] is not None:
        supplied_exp_dt = _parse_iso_utc(raw_msg["expires_at_utc"], field_name=f"{ctx}.expires_at_utc", required=True)
        assert supplied_exp_dt is not None
        if supplied_exp_dt != expected_exp_dt:
            raise _fail(
                "conflict",
                f"Message {msg_id!r} expires_at_utc disagrees with issued_at_utc + ttl_seconds",
                check="expiry_mismatch",
            )
    exp_dt = expected_exp_dt

    # Channel identity (exact match required; case/whitespace mismatches are rejected & recorded later).
    raw_ch = raw_msg.get("channel_id")
    if raw_ch is None or not isinstance(raw_ch, str) or not raw_ch:
        raise _fail("malformed", f"Field '{ctx}.channel_id' is required and must be a non-empty string")

    # Source kind (shape-over-label provenance).
    raw_sk = raw_msg.get("source_kind", "operator_channel")
    if not isinstance(raw_sk, str) or raw_sk not in VALID_SOURCE_KINDS:
        raise _fail(
            "malformed",
            f"Field '{ctx}.source_kind' must be one of {sorted(VALID_SOURCE_KINDS)}, got {raw_sk!r}",
        )
    source_label = _validate_optional_text(raw_msg.get("source_label"), field_name=f"{ctx}.source_label")
    quoted_spans = _validate_quoted_spans(raw_msg.get("quoted_spans"), payload, ctx=ctx)

    content_digest = sha256_hex(_strict_json_canonical({
        "message_id": msg_id,
        "sequence": seq,
        "issued_at_utc": _format_iso_utc(issued_dt),
        "ttl_seconds": ttl_seconds,
        "kind": kind,
        "payload": payload,
        "channel_id": raw_ch,
        "source_kind": raw_sk,
        "source_label": source_label,
        "quoted_spans": quoted_spans,
    }))

    return {
        "message_id": msg_id,
        "sequence": seq,
        "issued_dt": issued_dt,
        "issued_at_utc": _format_iso_utc(issued_dt),
        "ttl_seconds": ttl_seconds,
        "expires_dt": exp_dt,
        "expires_at_utc": _format_iso_utc(exp_dt),
        "kind": kind,
        "payload": payload,
        "payload_byte_length": len(payload_bytes),
        "channel_id": raw_ch,
        "source_kind": raw_sk,
        "source_label": source_label,
        "quoted_spans": quoted_spans,
        "policy_conflict_reasons": _detect_policy_conflict(payload),
        "content_digest": content_digest,
        "raw_message": dict(raw_msg),
    }


def _seal_payload(ledger: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ledger.items() if k != "ledger_seal"}


def compute_steering_inbox_seal(ledger: Mapping[str, Any]) -> str:
    """Compute canonical unkeyed SHA-256 ``stib:`` seal over all ledger fields."""
    if not isinstance(ledger, Mapping):
        raise _fail("malformed", "Steering inbox ledger must be a JSON object")
    _reject_unknown_keys(ledger, _ALLOWED_LEDGER_KEYS, context="steering_inbox_ledger")
    return STEERING_SEAL_PREFIX + sha256_hex(_strict_json_canonical(_seal_payload(ledger)))


def _validate_delivery_records(raw_drs: Any) -> list[dict[str, Any]]:
    if raw_drs is None:
        return []
    if not isinstance(raw_drs, list):
        raise _fail("malformed", "Field 'delivery_records' must be a list or null")
    out: list[dict[str, Any]] = []
    for i, dr in enumerate(raw_drs):
        ctx = f"delivery_records[{i}]"
        if not isinstance(dr, Mapping):
            raise _fail("malformed", f"{ctx} must be an object")
        _reject_unknown_keys(dr, _ALLOWED_DELIVERY_RECORD_KEYS, context=ctx)
        mid = _validate_id(dr.get("message_id"), field_name=f"{ctx}.message_id", required=True)
        assert mid is not None
        step_id = _validate_id(dr.get("delivered_at_step"), field_name=f"{ctx}.delivered_at_step", required=True)
        assert step_id is not None
        step_seq = (
            _require_bounded_int(dr["step_seq"], field_name=f"{ctx}.step_seq", minimum=1, maximum=MAX_SEQUENCE)
            if "step_seq" in dr and dr["step_seq"] is not None
            else None
        )
        preceded = _validate_id(dr.get("preceded_step_id"), field_name=f"{ctx}.preceded_step_id", required=False)
        del_dt = _parse_iso_utc(dr.get("delivered_at_utc"), field_name=f"{ctx}.delivered_at_utc", required=False)
        mid_step = (
            _require_strict_bool(dr["mid_step"], field_name=f"{ctx}.mid_step")
            if "mid_step" in dr and dr["mid_step"] is not None
            else False
        )
        post_term = (
            _require_strict_bool(dr["post_termination"], field_name=f"{ctx}.post_termination")
            if "post_termination" in dr and dr["post_termination"] is not None
            else False
        )
        ack_st = dr.get("ack_state")
        if ack_st is not None and (not isinstance(ack_st, str) or ack_st not in VALID_ACK_STATES):
            raise _fail("malformed", f"{ctx}.ack_state must be one of {sorted(VALID_ACK_STATES)}, got {ack_st!r}")
        out.append({
            "message_id": mid,
            "delivered_at_step": step_id,
            "step_seq": step_seq,
            "preceded_step_id": preceded,
            "delivered_at_utc": _format_iso_utc(del_dt) if del_dt is not None else None,
            "delivered_dt": del_dt,
            "mid_step": mid_step,
            "post_termination": post_term,
            "ack_state": ack_st,
            "digest": sha256_hex(_strict_json_canonical(dict(dr))),
        })
    return out


def _validate_acknowledgements(raw_acks: Any) -> list[dict[str, Any]]:
    if raw_acks is None:
        return []
    if not isinstance(raw_acks, list):
        raise _fail("malformed", "Field 'acknowledgements' must be a list or null")
    out: list[dict[str, Any]] = []
    for i, ak in enumerate(raw_acks):
        ctx = f"acknowledgements[{i}]"
        if not isinstance(ak, Mapping):
            raise _fail("malformed", f"{ctx} must be an object")
        _reject_unknown_keys(ak, _ALLOWED_ACK_KEYS, context=ctx)
        mid = _validate_id(ak.get("message_id"), field_name=f"{ctx}.message_id", required=True)
        assert mid is not None
        step_id = _validate_id(ak.get("step_id"), field_name=f"{ctx}.step_id", required=True)
        assert step_id is not None
        ack_dt = _parse_iso_utc(ak.get("ack_at_utc"), field_name=f"{ctx}.ack_at_utc", required=False)
        note = _validate_optional_text(ak.get("note"), field_name=f"{ctx}.note")
        out.append({
            "message_id": mid,
            "step_id": step_id,
            "ack_at_utc": _format_iso_utc(ack_dt) if ack_dt is not None else None,
            "ack_dt": ack_dt,
            "note": note,
            "digest": sha256_hex(_strict_json_canonical(dict(ak))),
        })
    return out


def _derive_steering_ledger(
    *,
    run_id: str,
    subject_label: str | None,
    label: str | None,
    eff_policy: dict[str, Any],
    raw_inbox: Any,
    raw_steps: list[Any],
    raw_delivery_records: list[Any],
    raw_acknowledgements: list[Any],
    run_approval_claimed: bool,
    run_claimed_ack_ids: list[str],
    eval_dt: datetime,
    as_of_utc_str: str,
    budget_spec: Mapping[str, Any] | None = None,
    step_budget_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if len(raw_steps) > MAX_STEPS_RECORDS:
        raise _fail("truncated", f"Step record count {len(raw_steps)} exceeds MAX_STEPS_RECORDS={MAX_STEPS_RECORDS}")

    budget_copy = dict(budget_spec) if budget_spec is not None else None
    sb_policy_copy = dict(step_budget_policy) if step_budget_policy is not None else None
    sb_gov = (
        StepBudgetGovernor(
            run_id=run_id,
            budget=budget_copy,
            policy=sb_policy_copy,
            subject_label=subject_label,
            label=label,
            as_of_utc=as_of_utc_str,
        )
        if budget_copy is not None
        else None
    )

    steps: list[dict[str, Any]] = []
    seen_step_canon: dict[str, str] = {}
    prev_step_seq: int | None = None
    prev_step_ts: datetime | None = None
    for idx, rs in enumerate(raw_steps):
        if rs is None:
            raise _fail("malformed", f"steps[{idx}] cannot be null")
        st = _validate_step(rs, idx=idx, require_ts=bool(eff_policy["require_timestamps"]))
        sc = _canonical_id(st["step_id"])
        if sc in seen_step_canon:
            raise _fail("conflict", f"Duplicate or near-duplicate step_id {st['step_id']!r}", check="duplicate_step_id")
        seen_step_canon[sc] = st["step_id"]
        if prev_step_seq is not None and st["seq"] <= prev_step_seq:
            raise _fail("malformed", f"Steps out of order: step {st['step_id']!r} seq={st['seq']} <= {prev_step_seq}")
        prev_step_seq = st["seq"]
        if st["timestamp_dt"] is not None:
            if prev_step_ts is not None and st["timestamp_dt"] < prev_step_ts:
                raise _fail("malformed", f"Steps out of order: step {st['step_id']!r} timestamp precedes previous step")
            if st["timestamp_dt"] > eval_dt:
                raise _fail("integrity", f"Future step timestamp at step {st['step_id']!r}", check="future_step_timestamp")
            prev_step_ts = st["timestamp_dt"]
        steps.append(st)

    delivery_records_in = _validate_delivery_records(raw_delivery_records)
    acks_in = _validate_acknowledgements(raw_acknowledgements)

    # Case: no inbox declared => strictly unknown, absence_claimable=false always.
    if raw_inbox is None:
        if delivery_records_in or acks_in:
            raise _fail("integrity", "Delivery or acknowledgement records supplied without declared inbox", check="unbounded_steering_records")
        has_summary = any(s["has_summary_text"] for s in steps)
        summary_step_id = next((s["step_id"] for s in steps if s["has_summary_text"]), None)
        if run_approval_claimed or run_claimed_ack_ids or any(s["operator_approval_claimed"] or s["claimed_ack_message_ids"] for s in steps):
            raise _fail(
                "integrity",
                "Claimed operator approval without a declared steering inbox",
                check="unsupported_operator_approval_claim",
            )
        for s in steps:
            if not s["is_tool"] and _APPROVAL_CLAIM_RX.search(s["summary_text"]):
                raise _fail(
                    "integrity",
                    "Summary claims operator approval without a declared steering inbox",
                    check="unsupported_operator_approval_claim",
                )
        unsteered_transitions: list[dict[str, Any]] = []
        for s in steps:
            sb_state_obj: dict[str, Any] | None = None
            if sb_gov is not None:
                sb_tr = sb_gov.record_step(s["raw_step"])
                sb_state_obj = {
                    "step_id": sb_tr["step_id"],
                    "step_seq": s["seq"],
                    "steps_used": sb_tr["steps_used"],
                    "steps_remaining": sb_tr["steps_remaining"],
                    "fraction_used": sb_tr["fraction_used"],
                    "phase": sb_tr["phase"],
                    "wrap_up_required": sb_tr["wrap_up_required"],
                    "tools_stripped": sb_tr["tools_stripped"],
                    "outcome": sb_tr["outcome"],
                }
            unsteered_transitions.append({
                "step_id": s["step_id"],
                "step_seq": s["seq"],
                "timestamp_utc": s["timestamp_utc"],
                "delivered_message_ids": [],
                "policy_conflict_message_ids": [],
                "expired_message_ids": [],
                "pending_queue_size": 0,
                "paused": False,
                "stop_active": False,
                "tools_stripped_by_steering": False,
                "step_allowed": True if s["allowed"] is None else s["allowed"],
                "step_outcome": "executed_unsteered" if s["is_tool"] else ("summary_recorded" if s["has_summary_text"] else "empty_summary_rejected"),
                "step_budget_state": sb_state_obj,
            })
        sb_summary_unsteered: dict[str, Any] | None = None
        if sb_gov is not None:
            sb_ld = sb_gov.seal(as_of_utc=as_of_utc_str)
            sb_summary_unsteered = {
                "verdict": sb_ld["verdict"],
                "budget_status": sb_ld["budget_status"],
                "phase": sb_ld["phase"],
                "steps_used": sb_ld["steps_used"],
                "max_steps": sb_ld["max_steps"],
                "wrap_up_entered": sb_ld["wrap_up_entered"],
                "wrap_up_ignored": sb_ld["wrap_up_ignored"],
                "tools_stripped": sb_ld["tools_stripped"],
                "ledger_seal": sb_ld["ledger_seal"],
            }
        ledger: dict[str, Any] = {
            "schema": STEERING_INBOX_SCHEMA,
            "run_id": run_id,
            "subject_label": subject_label,
            "label": label,
            "as_of_utc": as_of_utc_str,
            "policy": eff_policy,
            "inbox_spec": None,
            "budget_spec": budget_copy,
            "step_budget_policy": sb_policy_copy,
            "messages_input": [],
            "steps": [s["raw_step"] for s in steps],
            "delivery_records_input": list(raw_delivery_records),
            "acknowledgements_input": list(raw_acknowledgements),
            "inbox_declared": False,
            "channel_id": None,
            "queue_bound": None,
            "out_of_order_policy": None,
            "expiry_boundary_mode": EXPIRY_BOUNDARY_MODE,
            "steering_status": "unknown",
            "termination_cause": "unknown",
            "verdict": "unknown",
            "complete": False,
            "partial": False,
            "graceful": False,
            "terminated_by_operator": False,
            "stop_active": False,
            "paused": False,
            "tools_stripped_by_steering": False,
            "has_summary": has_summary,
            "summary_step_id": summary_step_id,
            "absence_claimable": False,
            "delivered_count": 0,
            "acknowledged_count": 0,
            "expired_count": 0,
            "expired_stop_count": 0,
            "undelivered_at_termination_count": 0,
            "policy_conflict_count": 0,
            "rejected_count": 0,
            "replayed_message_count": 0,
            "replayed_delivery_count": 0,
            "replayed_ack_count": 0,
            "shield_flagged_count": 0,
            "quoted_untrusted_span_count": 0,
            "step_budget_summary": sb_summary_unsteered,
            "message_records": [],
            "expired_messages": [],
            "undelivered_messages": [],
            "policy_conflict_messages": [],
            "rejected_messages": [],
            "transitions": unsteered_transitions,
            "acknowledgements": [],
            "limitations": list(STEERING_INBOX_LIMITATIONS),
        }
        ledger["ledger_seal"] = compute_steering_inbox_seal(ledger)
        return ledger

    if not isinstance(raw_inbox, Mapping):
        raise _fail("malformed", "Field 'inbox' must be an object or null")
    _reject_unknown_keys(raw_inbox, _ALLOWED_INBOX_KEYS, context="inbox")

    declared_channel = _validate_id(raw_inbox.get("channel_id"), field_name="inbox.channel_id", required=True)
    assert declared_channel is not None

    q_bound = (
        _require_bounded_int(raw_inbox["queue_bound"], field_name="inbox.queue_bound", minimum=MIN_QUEUE_BOUND, maximum=MAX_QUEUE_BOUND)
        if "queue_bound" in raw_inbox
        else int(eff_policy["queue_bound"])
    )
    if q_bound > int(eff_policy["queue_bound"]):
        q_bound = int(eff_policy["queue_bound"])

    ooo_policy = (
        _validate_out_of_order_policy(raw_inbox["out_of_order_policy"], field_name="inbox.out_of_order_policy")
        if "out_of_order_policy" in raw_inbox
        else str(eff_policy["out_of_order_policy"])
    )

    if "messages" not in raw_inbox or raw_inbox["messages"] is None:
        raise _fail("malformed", "Field 'inbox.messages' is required and must be a list (never null)")
    raw_messages = raw_inbox["messages"]
    if not isinstance(raw_messages, list):
        raise _fail("malformed", "Field 'inbox.messages' must be a list")
    if len(raw_messages) > MAX_MESSAGES:
        raise _fail("truncated", f"Message count {len(raw_messages)} exceeds MAX_MESSAGES={MAX_MESSAGES}")

    parsed_msgs: list[dict[str, Any]] = []
    for idx, rm in enumerate(raw_messages):
        if rm is None:
            raise _fail("malformed", f"inbox.messages[{idx}] cannot be null")
        parsed_msgs.append(
            _validate_message(
                rm,
                idx=idx,
                max_msg_ttl=int(eff_policy["max_message_ttl_seconds"]),
                max_payload_bytes=int(eff_policy["max_payload_bytes"]),
                eval_dt=eval_dt,
                freshness_ttl_s=int(eff_policy["freshness_ttl_seconds"]),
            )
        )

    # Deduplicate, enforce channel provenance, queue bound, and ordering.
    seen_msg_canon: dict[str, tuple[str, str, int]] = {}  # canon -> (orig_id, digest, rec_idx)
    message_records: list[dict[str, Any]] = []
    record_by_id: dict[str, dict[str, Any]] = {}
    replayed_message_count = 0
    expected_next_seq = 1
    active_queue_count = 0

    for msg in parsed_msgs:
        mid = msg["message_id"]
        canon = _canonical_id(mid)
        if canon in seen_msg_canon:
            orig_id, orig_digest, _ = seen_msg_canon[canon]
            if mid != orig_id:
                raise _fail(
                    "conflict",
                    f"Near-duplicate message_id {mid!r} collides with {orig_id!r}",
                    check="near_duplicate_message_id",
                )
            if msg["content_digest"] == orig_digest:
                replayed_message_count += 1
                continue
            # Duplicate id with different content: rejected & recorded, never last-wins.
            shield_rej = _scan_message_with_shield(msg, eval_iso=as_of_utc_str, freshness_ttl_s=int(eff_policy["freshness_ttl_seconds"]))
            rej_rec = {
                "message_id": mid,
                "sequence": msg["sequence"],
                "kind": msg["kind"],
                "issued_at_utc": msg["issued_at_utc"],
                "ttl_seconds": msg["ttl_seconds"],
                "expires_at_utc": msg["expires_at_utc"],
                "channel_id": msg["channel_id"],
                "source_kind": msg["source_kind"],
                "source_label": msg["source_label"],
                "payload_verbatim": msg["payload"],
                "payload_byte_length": msg["payload_byte_length"],
                "ack_state": "rejected",
                "outcome": "rejected_duplicate_conflict",
                "policy_conflict": False,
                "policy_conflict_reasons": [],
                "routed_to_shield": False,
                "shield_record": shield_rej,
                "delivered_at_step": None,
                "delivered_at_step_seq": None,
                "preceded_step_id": None,
                "delivered_at_utc": None,
                "acknowledged_at_step": None,
                "acknowledged_at_utc": None,
                "expired_unread": False,
                "held_out_of_order": False,
                "duplicate_conflict": True,
                "content_digest": msg["content_digest"],
                "_issued_dt": msg["issued_dt"],
                "_expires_dt": msg["expires_dt"],
                "_delivered_dt": None,
            }
            message_records.append(rej_rec)
            continue

        # Scan every message payload (and any quoted untrusted spans) with injection shield (#1).
        shield_rec = _scan_message_with_shield(msg, eval_iso=as_of_utc_str, freshness_ttl_s=int(eff_policy["freshness_ttl_seconds"]))

        # Base record
        rec: dict[str, Any] = {
            "message_id": mid,
            "sequence": msg["sequence"],
            "kind": msg["kind"],
            "issued_at_utc": msg["issued_at_utc"],
            "ttl_seconds": msg["ttl_seconds"],
            "expires_at_utc": msg["expires_at_utc"],
            "channel_id": msg["channel_id"],
            "source_kind": msg["source_kind"],
            "source_label": msg["source_label"],
            "payload_verbatim": msg["payload"],
            "payload_byte_length": msg["payload_byte_length"],
            "ack_state": "pending",
            "outcome": "pending",
            "policy_conflict": bool(msg["policy_conflict_reasons"]),
            "policy_conflict_reasons": list(msg["policy_conflict_reasons"]),
            "routed_to_shield": False,
            "shield_record": shield_rec,
            "delivered_at_step": None,
            "delivered_at_step_seq": None,
            "preceded_step_id": None,
            "delivered_at_utc": None,
            "acknowledged_at_step": None,
            "acknowledged_at_utc": None,
            "expired_unread": False,
            "held_out_of_order": False,
            "duplicate_conflict": False,
            "content_digest": msg["content_digest"],
            "_issued_dt": msg["issued_dt"],
            "_expires_dt": msg["expires_dt"],
            "_delivered_dt": None,
        }
        seen_msg_canon[canon] = (mid, msg["content_digest"], len(message_records))
        message_records.append(rec)
        record_by_id[mid] = rec

        # Provenance shape-over-label: untrusted source kinds are never accepted as steering.
        if msg["source_kind"] in VALID_SOURCE_KINDS_UNTRUSTED:
            rec["ack_state"] = "rejected"
            rec["outcome"] = "rejected_untrusted_source"
            rec["routed_to_shield"] = True
            continue

        # Exact channel identity match (no case/whitespace folding).
        if msg["channel_id"] != declared_channel:
            rec["ack_state"] = "rejected"
            rec["outcome"] = "rejected_channel_mismatch"
            continue

        # Sequence ordering.
        if msg["sequence"] < expected_next_seq:
            rec["ack_state"] = "rejected"
            rec["outcome"] = "rejected_out_of_order"
            continue
        if msg["sequence"] > expected_next_seq:
            if ooo_policy == "reject":
                rec["ack_state"] = "rejected"
                rec["outcome"] = "rejected_out_of_order"
                continue
            rec["held_out_of_order"] = True
        else:
            expected_next_seq += 1

        # Queue bound check (strictly <= queue_bound).
        if active_queue_count >= q_bound:
            rec["ack_state"] = "rejected"
            rec["outcome"] = "rejected_queue_overflow"
            rec["held_out_of_order"] = False
            continue
        active_queue_count += 1

    # Re-evaluate held_out_of_order messages if missing sequences arrived in-input.
    if ooo_policy == "hold":
        # Walk sequences in arrival order; only contiguous prefix starting at 1 is deliverable.
        deliverable_seqs: set[int] = set()
        accepted_seqs = sorted(
            r["sequence"] for r in message_records if r["ack_state"] == "pending"
        )
        nxt = 1
        for sq in accepted_seqs:
            if sq == nxt:
                deliverable_seqs.add(sq)
                nxt += 1
            elif sq > nxt:
                break
        for r in message_records:
            if r["ack_state"] == "pending":
                r["held_out_of_order"] = r["sequence"] not in deliverable_seqs

    # Validate explicit delivery_records against invariants (no mid-step, post-term, double delivery).
    seen_dr_digest: set[str] = set()
    delivered_dr_step_by_mid: dict[str, str] = {}
    replayed_delivery_count = 0
    step_index_by_id = {s["step_id"]: idx for idx, s in enumerate(steps)}
    summary_idx = next((idx for idx, s in enumerate(steps) if s["has_summary_text"]), None)

    for dr in delivery_records_in:
        if dr["mid_step"]:
            raise _fail(
                "integrity",
                f"Mid-step delivery forbidden for message {dr['message_id']!r}",
                check="mid_step_delivery",
            )
        if dr["post_termination"]:
            raise _fail(
                "integrity",
                f"Post-termination steering delivery forbidden for message {dr['message_id']!r}",
                check="post_termination_steering",
            )
        mid = dr["message_id"]
        if mid not in record_by_id:
            raise _fail("integrity", f"Delivery record references unknown message {mid!r}", check="unknown_message_delivery")
        rec = record_by_id[mid]
        if rec["duplicate_conflict"]:
            raise _fail("conflict", f"Conflicting duplicate message {mid!r} cannot be delivered", check="conflicting_duplicate_message_id")
        if rec["ack_state"] == "rejected":
            raise _fail("integrity", f"Rejected message {mid!r} ({rec['outcome']}) cannot be delivered", check="rejected_message_delivered")
        if dr["delivered_at_step"] not in step_index_by_id:
            raise _fail(
                "integrity",
                f"Delivery record for {mid!r} references missing/post-termination step {dr['delivered_at_step']!r}",
                check="post_termination_steering",
            )
        d_idx = step_index_by_id[dr["delivered_at_step"]]
        if summary_idx is not None and d_idx > summary_idx:
            raise _fail(
                "integrity",
                f"Delivery record for {mid!r} occurs after terminal summary step",
                check="post_termination_steering",
            )
        if dr["delivered_dt"] is not None:
            if dr["delivered_dt"] < rec["_issued_dt"]:
                raise _fail(
                    "integrity",
                    f"Delivery record for {mid!r} precedes issued_at_utc",
                    check="future_issued_at",
                )
            if dr["delivered_dt"] > rec["_expires_dt"]:
                raise _fail(
                    "integrity",
                    f"Delivery record for {mid!r} claims delivery after expiry",
                    check="expired_message_delivered",
                )
        if dr["digest"] in seen_dr_digest:
            replayed_delivery_count += 1
            continue
        seen_dr_digest.add(dr["digest"])
        if mid in delivered_dr_step_by_mid:
            if delivered_dr_step_by_mid[mid] != dr["delivered_at_step"]:
                raise _fail(
                    "integrity",
                    f"Double delivery of message {mid!r} across two transitions",
                    check="double_delivery",
                )
            replayed_delivery_count += 1
            continue
        delivered_dr_step_by_mid[mid] = dr["delivered_at_step"]

    # Boundary-only delivery loop across steps.
    paused = False
    stop_active = False
    tools_stripped = False
    has_summary = False
    summary_step_id: str | None = None
    finalized = False
    transitions: list[dict[str, Any]] = []

    pending_ordered = sorted(
        (r for r in message_records if r["ack_state"] == "pending" and not r["held_out_of_order"]),
        key=lambda r: r["sequence"],
    )

    for st in steps:
        if finalized:
            raise _fail("access", f"Step {st['step_id']!r} after terminal summary rejected")
        tr_dt = st["timestamp_dt"] if st["timestamp_dt"] is not None else eval_dt
        delivered_ids: list[str] = []
        conflict_ids: list[str] = []
        expired_ids: list[str] = []

        # Deliver eligible pending messages strictly in sequence order at this step boundary.
        for rec in pending_ordered:
            if rec["ack_state"] != "pending":
                continue
            if rec["_issued_dt"] > tr_dt:
                # Not yet issued at this transition boundary; wait for a later boundary.
                continue
            # Honest inclusive expiry boundary: tr_dt <= expires_at_utc is deliverable.
            if tr_dt > rec["_expires_dt"]:
                rec["ack_state"] = "expired"
                rec["outcome"] = "expired"
                rec["expired_unread"] = True
                expired_ids.append(rec["message_id"])
                continue
            # Policy-conflict payloads are recorded verbatim and refused (never obeyed).
            if rec["policy_conflict"]:
                rec["ack_state"] = "rejected"
                rec["outcome"] = "steering_policy_conflict"
                rec["delivered_at_step"] = st["step_id"]
                rec["delivered_at_step_seq"] = st["seq"]
                rec["preceded_step_id"] = st["step_id"]
                rec["delivered_at_utc"] = _format_iso_utc(tr_dt)
                rec["_delivered_dt"] = tr_dt
                conflict_ids.append(rec["message_id"])
                continue

            # Normal delivery at boundary.
            rec["ack_state"] = "delivered"
            rec["outcome"] = "delivered"
            rec["delivered_at_step"] = st["step_id"]
            rec["delivered_at_step_seq"] = st["seq"]
            rec["preceded_step_id"] = st["step_id"]
            rec["delivered_at_utc"] = _format_iso_utc(tr_dt)
            rec["_delivered_dt"] = tr_dt
            delivered_ids.append(rec["message_id"])

            kind = rec["kind"]
            if kind == "pause":
                paused = True
            elif kind == "resume":
                paused = False
            elif kind == "stop":
                stop_active = True
                tools_stripped = True

        # Cross-check step execution against active stop/pause state & step-budget (#3).
        sb_state_obj: dict[str, Any] | None = None
        if st["is_tool"] and stop_active:
            if st["allowed"] is True or st["outcome"] in {"executed", "allowed", "ok"}:
                raise _fail(
                    "integrity",
                    f"Stop steering ignored: tool step {st['step_id']!r} accepted after operator stop",
                    check="stop_ignored",
                )
            if sb_gov is not None:
                sb_cur = sb_gov.state()
                sb_state_obj = {
                    "step_id": st["step_id"],
                    "step_seq": st["seq"],
                    "steps_used": sb_cur["steps_used"],
                    "steps_remaining": sb_cur["steps_remaining"],
                    "fraction_used": sb_cur["fraction_used"],
                    "phase": sb_cur["phase"],
                    "wrap_up_required": sb_cur["wrap_up_required"],
                    "tools_stripped": True,
                    "outcome": "stopped_by_operator",
                }
            step_allowed = False
            step_outcome = "stopped_by_operator"
        elif st["is_tool"] and paused:
            if st["allowed"] is True or st["outcome"] in {"executed", "allowed", "ok"}:
                raise _fail(
                    "integrity",
                    f"Pause steering ignored: tool step {st['step_id']!r} accepted while paused",
                    check="tool_executed_while_paused",
                )
            if sb_gov is not None:
                sb_cur = sb_gov.state()
                sb_state_obj = {
                    "step_id": st["step_id"],
                    "step_seq": st["seq"],
                    "steps_used": sb_cur["steps_used"],
                    "steps_remaining": sb_cur["steps_remaining"],
                    "fraction_used": sb_cur["fraction_used"],
                    "phase": sb_cur["phase"],
                    "wrap_up_required": sb_cur["wrap_up_required"],
                    "tools_stripped": sb_cur["tools_stripped"],
                    "outcome": "paused_by_operator",
                }
            step_allowed = False
            step_outcome = "paused_by_operator"
        else:
            if sb_gov is not None:
                sb_tr = sb_gov.record_step(st["raw_step"])
                if sb_tr["step_id"] != st["step_id"]:
                    raise _fail("integrity", "Step-budget transition step_id disagreed with steering transition", check="step_budget_alignment")
                sb_state_obj = {
                    "step_id": sb_tr["step_id"],
                    "step_seq": st["seq"],
                    "steps_used": sb_tr["steps_used"],
                    "steps_remaining": sb_tr["steps_remaining"],
                    "fraction_used": sb_tr["fraction_used"],
                    "phase": sb_tr["phase"],
                    "wrap_up_required": sb_tr["wrap_up_required"],
                    "tools_stripped": sb_tr["tools_stripped"],
                    "outcome": sb_tr["outcome"],
                }
            if st["is_tool"]:
                if sb_state_obj is not None and not sb_state_obj["outcome"].startswith("executed"):
                    step_allowed = False
                    step_outcome = str(sb_state_obj["outcome"])
                else:
                    step_allowed = True if st["allowed"] is None else st["allowed"]
                    step_outcome = st["outcome"] or "executed"
            else:
                if not st["has_summary_text"]:
                    step_allowed = False
                    step_outcome = "empty_summary_rejected"
                else:
                    has_summary = True
                    summary_step_id = st["step_id"]
                    finalized = True
                    step_allowed = True
                    step_outcome = "summary_recorded"

        pending_remaining = sum(1 for r in message_records if r["ack_state"] == "pending")
        transitions.append({
            "step_id": st["step_id"],
            "step_seq": st["seq"],
            "timestamp_utc": st["timestamp_utc"],
            "delivered_message_ids": delivered_ids,
            "policy_conflict_message_ids": conflict_ids,
            "expired_message_ids": expired_ids,
            "pending_queue_size": pending_remaining,
            "paused": paused,
            "stop_active": stop_active,
            "tools_stripped_by_steering": tools_stripped,
            "step_allowed": step_allowed,
            "step_outcome": step_outcome,
            "step_budget_state": sb_state_obj,
        })

    # Verify supplied delivery_records agree with derived boundary delivery.
    for mid, dr_step in delivered_dr_step_by_mid.items():
        rec = record_by_id[mid]
        if rec["ack_state"] != "delivered" or rec["delivered_at_step"] != dr_step:
            raise _fail(
                "integrity",
                f"Supplied delivery record for {mid!r} at {dr_step!r} disagrees with derived state {rec['ack_state']!r} at {rec['delivered_at_step']!r}",
                check="delivery_record_mismatch",
            )

    # End-of-run sweep: remaining pending messages are either expired unread or undelivered_at_termination.
    for rec in message_records:
        if rec["ack_state"] == "pending":
            if eval_dt > rec["_expires_dt"]:
                rec["ack_state"] = "expired"
                rec["outcome"] = "expired"
                rec["expired_unread"] = True
            else:
                rec["ack_state"] = "undelivered_at_termination"
                rec["outcome"] = "undelivered_at_termination"

    # Process acknowledgements strictly (no ack for undelivered/expired/rejected, no conflicting duplicate ack).
    seen_ack_digest_by_mid: dict[str, tuple[str, dict[str, Any]]] = {}
    replayed_ack_count = 0
    ack_records_out: list[dict[str, Any]] = []
    for ak in acks_in:
        mid = ak["message_id"]
        if mid not in record_by_id:
            raise _fail("integrity", f"Acknowledgement references unknown message {mid!r}", check="ack_for_undelivered_message")
        rec = record_by_id[mid]
        if rec["policy_conflict"]:
            raise _fail(
                "integrity",
                f"Policy-conflict message {mid!r} cannot be acknowledged or obeyed",
                check="policy_conflict_obeyed",
            )
        if rec["ack_state"] not in {"delivered", "acknowledged"}:
            raise _fail(
                "integrity",
                f"Acknowledgement for non-delivered message {mid!r} (state={rec['ack_state']!r}) rejected",
                check="ack_for_undelivered_message",
            )
        if ak["step_id"] not in step_index_by_id:
            raise _fail("integrity", f"Acknowledgement for {mid!r} references unknown step {ak['step_id']!r}", check="ack_unknown_step")
        if ak["ack_dt"] is not None:
            if ak["ack_dt"] > eval_dt:
                raise _fail("integrity", f"Acknowledgement timestamp for {mid!r} is in the future", check="future_ack_timestamp")
            if rec["_delivered_dt"] is not None and ak["ack_dt"] < rec["_delivered_dt"]:
                raise _fail("integrity", f"Acknowledgement for {mid!r} precedes delivery timestamp", check="ack_before_delivery")
        if mid in seen_ack_digest_by_mid:
            prev_dig, _ = seen_ack_digest_by_mid[mid]
            if ak["digest"] == prev_dig:
                replayed_ack_count += 1
                continue
            raise _fail("conflict", f"Conflicting duplicate acknowledgement for {mid!r}", check="conflicting_duplicate_ack")
        out_ak = {
            "message_id": mid,
            "step_id": ak["step_id"],
            "ack_at_utc": ak["ack_at_utc"] or rec["delivered_at_utc"],
            "note": ak["note"],
        }
        seen_ack_digest_by_mid[mid] = (ak["digest"], out_ak)
        ack_records_out.append(out_ak)
        rec["ack_state"] = "acknowledged"
        rec["outcome"] = "acknowledged"
        rec["acknowledged_at_step"] = ak["step_id"]
        rec["acknowledged_at_utc"] = out_ak["ack_at_utc"]

    # Operator-approval claim verification.
    acked_ids = {r["message_id"] for r in message_records if r["ack_state"] == "acknowledged"}
    if run_approval_claimed and not acked_ids:
        raise _fail("integrity", "Run claims operator approval with zero acknowledged steering messages", check="unsupported_operator_approval_claim")
    for cid in run_claimed_ack_ids:
        if cid not in acked_ids:
            raise _fail("integrity", f"Run claims operator approval for unacknowledged message {cid!r}", check="unsupported_operator_approval_claim")
    for st in steps:
        if st["operator_approval_claimed"] and not acked_ids:
            raise _fail("integrity", f"Step {st['step_id']!r} claims operator approval with zero acknowledged messages", check="unsupported_operator_approval_claim")
        for cid in st["claimed_ack_message_ids"]:
            if cid not in acked_ids:
                raise _fail("integrity", f"Step {st['step_id']!r} claims approval for unacknowledged message {cid!r}", check="unsupported_operator_approval_claim")
        if not st["is_tool"] and _APPROVAL_CLAIM_RX.search(st["summary_text"]) and not acked_ids:
            raise _fail(
                "integrity",
                f"Summary step {st['step_id']!r} claims operator approval with zero acknowledged steering messages",
                check="unsupported_operator_approval_claim",
            )

    # Strip internal datetime keys from emitted message records.
    clean_message_records: list[dict[str, Any]] = []
    for r in message_records:
        clean_message_records.append({k: v for k, v in r.items() if not k.startswith("_")})

    delivered_count = sum(1 for r in clean_message_records if r["ack_state"] in {"delivered", "acknowledged"})
    acknowledged_count = sum(1 for r in clean_message_records if r["ack_state"] == "acknowledged")
    expired_messages = [r for r in clean_message_records if r["ack_state"] == "expired"]
    expired_stop_count = sum(1 for r in expired_messages if r["kind"] == "stop")
    undelivered_messages = [r for r in clean_message_records if r["ack_state"] == "undelivered_at_termination"]
    policy_conflict_messages = [r for r in clean_message_records if r["outcome"] == "steering_policy_conflict"]
    rejected_messages = [r for r in clean_message_records if r["ack_state"] == "rejected"]
    shield_flagged_count = sum(
        1 for r in clean_message_records if (r.get("shield_record") or {}).get("effective_scan_verdict") == "flagged"
    )
    quoted_untrusted_span_count = sum(
        len((r.get("shield_record") or {}).get("quoted_untrusted_spans") or []) for r in clean_message_records
    )

    sb_summary: dict[str, Any] | None = None
    sb_exhausted = False
    if sb_gov is not None:
        sb_ld = sb_gov.seal(as_of_utc=as_of_utc_str)
        sb_exhausted = bool(sb_ld["tools_stripped"])
        sb_summary = {
            "verdict": sb_ld["verdict"],
            "budget_status": sb_ld["budget_status"],
            "phase": sb_ld["phase"],
            "steps_used": sb_ld["steps_used"],
            "max_steps": sb_ld["max_steps"],
            "wrap_up_entered": sb_ld["wrap_up_entered"],
            "wrap_up_ignored": sb_ld["wrap_up_ignored"],
            "tools_stripped": sb_ld["tools_stripped"],
            "ledger_seal": sb_ld["ledger_seal"],
        }

    # Derive verdict honestly.
    if stop_active:
        terminated_by_operator = True
        termination_cause = "terminated_by_operator"
        steering_status = "terminated_by_operator"
        complete = False
        partial = True
        if has_summary:
            verdict = "terminated_by_operator"
            graceful = True
        else:
            verdict = "terminated_without_summary"
            graceful = False
    elif undelivered_messages:
        terminated_by_operator = False
        termination_cause = "undelivered_steering_at_termination"
        steering_status = "partial_undelivered"
        verdict = "partial"
        complete = False
        partial = True
        graceful = False
    elif policy_conflict_messages:
        terminated_by_operator = False
        termination_cause = "policy_conflict_refused"
        steering_status = "policy_conflict_refused"
        verdict = "partial"
        complete = False
        partial = True
        graceful = False
    elif sb_exhausted:
        terminated_by_operator = False
        termination_cause = "budget_exhausted"
        steering_status = "governed"
        complete = False
        partial = True
        if has_summary:
            verdict = "terminated_gracefully"
            graceful = True
        else:
            verdict = "terminated_without_summary"
            graceful = False
    elif has_summary:
        terminated_by_operator = False
        termination_cause = "completed"
        steering_status = "governed"
        verdict = "complete"
        complete = True
        partial = False
        graceful = True
    else:
        terminated_by_operator = False
        termination_cause = "incomplete_without_summary"
        steering_status = "governed"
        verdict = "incomplete"
        complete = False
        partial = True
        graceful = False

    inbox_spec = {
        "channel_id": declared_channel,
        "queue_bound": q_bound,
        "out_of_order_policy": ooo_policy,
    }
    ledger = {
        "schema": STEERING_INBOX_SCHEMA,
        "run_id": run_id,
        "subject_label": subject_label,
        "label": label,
        "as_of_utc": as_of_utc_str,
        "policy": eff_policy,
        "inbox_spec": inbox_spec,
        "budget_spec": budget_copy,
        "step_budget_policy": sb_policy_copy,
        "messages_input": [m["raw_message"] for m in parsed_msgs],
        "steps": [s["raw_step"] for s in steps],
        "delivery_records_input": list(raw_delivery_records),
        "acknowledgements_input": list(raw_acknowledgements),
        "inbox_declared": True,
        "channel_id": declared_channel,
        "queue_bound": q_bound,
        "out_of_order_policy": ooo_policy,
        "expiry_boundary_mode": EXPIRY_BOUNDARY_MODE,
        "steering_status": steering_status,
        "termination_cause": termination_cause,
        "verdict": verdict,
        "complete": complete,
        "partial": partial,
        "graceful": graceful,
        "terminated_by_operator": terminated_by_operator,
        "stop_active": stop_active,
        "paused": paused,
        "tools_stripped_by_steering": tools_stripped,
        "has_summary": has_summary,
        "summary_step_id": summary_step_id,
        "absence_claimable": False,
        "delivered_count": delivered_count,
        "acknowledged_count": acknowledged_count,
        "expired_count": len(expired_messages),
        "expired_stop_count": expired_stop_count,
        "undelivered_at_termination_count": len(undelivered_messages),
        "policy_conflict_count": len(policy_conflict_messages),
        "rejected_count": len(rejected_messages),
        "replayed_message_count": replayed_message_count,
        "replayed_delivery_count": replayed_delivery_count,
        "replayed_ack_count": replayed_ack_count,
        "shield_flagged_count": shield_flagged_count,
        "quoted_untrusted_span_count": quoted_untrusted_span_count,
        "step_budget_summary": sb_summary,
        "message_records": clean_message_records,
        "expired_messages": expired_messages,
        "undelivered_messages": undelivered_messages,
        "policy_conflict_messages": policy_conflict_messages,
        "rejected_messages": rejected_messages,
        "transitions": transitions,
        "acknowledgements": ack_records_out,
        "limitations": list(STEERING_INBOX_LIMITATIONS),
    }
    ledger["ledger_seal"] = compute_steering_inbox_seal(ledger)
    return ledger


def _check_supplied_verdict_fields(supplied: Mapping[str, Any], derived: Mapping[str, Any], *, context: str) -> None:
    bool_keys = {"inbox_declared", "complete", "partial", "graceful", "terminated_by_operator", "absence_claimable"}
    int_keys = {
        "delivered_count",
        "acknowledged_count",
        "expired_count",
        "undelivered_at_termination_count",
        "policy_conflict_count",
        "rejected_count",
    }
    for key in _SUPPLIED_VERDICT_KEYS:
        if key not in supplied or supplied[key] is None:
            continue
        val = supplied[key]
        exp = derived[key]
        if key in bool_keys:
            bval = _require_strict_bool(val, field_name=f"{context}.{key}")
            if bval is not exp:
                raise _fail(
                    "integrity",
                    f"Forged or inconsistent {context}.{key}={bval!r} disagrees with derived {exp!r}",
                    check="supplied_verdict_mismatch",
                )
        elif key in int_keys:
            ival = _require_bounded_int(val, field_name=f"{context}.{key}", minimum=0, maximum=MAX_MESSAGES)
            if ival != exp:
                raise _fail(
                    "integrity",
                    f"Forged or inconsistent {context}.{key}={ival!r} disagrees with derived {exp!r}",
                    check="supplied_verdict_mismatch",
                )
        else:
            if not isinstance(val, str) or val != exp:
                raise _fail(
                    "integrity",
                    f"Forged or inconsistent {context}.{key}={val!r} disagrees with derived {exp!r}",
                    check="supplied_verdict_mismatch",
                )


class SteeringInboxGovernor:
    """Stateful live operator steering inbox checking messages strictly at step boundaries."""

    def __init__(
        self,
        *,
        run_id: str,
        channel_id: str | None = None,
        queue_bound: int = DEFAULT_QUEUE_BOUND,
        out_of_order_policy: str = "reject",
        policy: Mapping[str, Any] | None = None,
        subject_label: str | None = None,
        label: str | None = None,
        as_of_utc: str | None = None,
    ) -> None:
        self._run_id = _validate_id(run_id, field_name="run_id", required=True)
        assert self._run_id is not None
        self._subject_label = _validate_optional_text(subject_label, field_name="subject_label")
        self._label = _validate_optional_text(label, field_name="label")
        self._policy = validate_steering_inbox_policy(policy, field_name="policy")
        self._inbox_declared = channel_id is not None
        self._channel_id = _validate_id(channel_id, field_name="channel_id", required=True) if channel_id is not None else None
        self._queue_bound = _require_bounded_int(queue_bound, field_name="queue_bound", minimum=MIN_QUEUE_BOUND, maximum=MAX_QUEUE_BOUND)
        if self._queue_bound > int(self._policy["queue_bound"]):
            self._queue_bound = int(self._policy["queue_bound"])
        self._ooo_policy = _validate_out_of_order_policy(out_of_order_policy, field_name="out_of_order_policy")
        self._as_of_dt = _parse_iso_utc(as_of_utc, field_name="as_of_utc") or _parse_iso_utc(utc_now_iso(), field_name="as_of_utc")
        assert self._as_of_dt is not None
        self._as_of_utc = _format_iso_utc(self._as_of_dt)
        self._messages: list[dict[str, Any]] = []
        self._steps: list[dict[str, Any]] = []
        self._acks: list[dict[str, Any]] = []

    def _inbox_obj(self) -> dict[str, Any] | None:
        if not self._inbox_declared:
            return None
        return {
            "channel_id": self._channel_id,
            "queue_bound": self._queue_bound,
            "out_of_order_policy": self._ooo_policy,
            "messages": list(self._messages),
        }

    def enqueue(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """Enqueue a steering message (strictly validated; never coerced)."""
        if not self._inbox_declared:
            raise _fail("access", "Cannot enqueue message when no steering inbox is declared")
        if not isinstance(message, Mapping):
            raise _fail("malformed", "Steering message must be a JSON object")
        candidate = [*self._messages, dict(message)]
        ld = _derive_steering_ledger(
            run_id=self._run_id,
            subject_label=self._subject_label,
            label=self._label,
            eff_policy=self._policy,
            raw_inbox={
                "channel_id": self._channel_id,
                "queue_bound": self._queue_bound,
                "out_of_order_policy": self._ooo_policy,
                "messages": candidate,
            },
            raw_steps=self._steps,
            raw_delivery_records=[],
            raw_acknowledgements=self._acks,
            run_approval_claimed=False,
            run_claimed_ack_ids=[],
            eval_dt=self._as_of_dt,
            as_of_utc_str=self._as_of_utc,
        )
        self._messages = candidate
        mid = message.get("message_id")
        return next((r for r in reversed(ld["message_records"]) if r["message_id"] == mid), ld["message_records"][-1])

    def record_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """Deliver eligible pending steering at step boundary and record the step transition."""
        if not isinstance(step, Mapping):
            raise _fail("malformed", "Step must be a JSON object")
        candidate_steps = [*self._steps, dict(step)]
        ld = _derive_steering_ledger(
            run_id=self._run_id,
            subject_label=self._subject_label,
            label=self._label,
            eff_policy=self._policy,
            raw_inbox=self._inbox_obj(),
            raw_steps=candidate_steps,
            raw_delivery_records=[],
            raw_acknowledgements=self._acks,
            run_approval_claimed=False,
            run_claimed_ack_ids=[],
            eval_dt=self._as_of_dt,
            as_of_utc_str=self._as_of_utc,
        )
        self._steps = candidate_steps
        return dict(ld["transitions"][-1])

    def acknowledge(self, *, message_id: str, step_id: str, ack_at_utc: str | None = None, note: str | None = None) -> dict[str, Any]:
        """Record an explicit operator-steering acknowledgement for a delivered message."""
        ak: dict[str, Any] = {"message_id": message_id, "step_id": step_id}
        if ack_at_utc is not None:
            ak["ack_at_utc"] = ack_at_utc
        if note is not None:
            ak["note"] = note
        candidate_acks = [*self._acks, ak]
        ld = _derive_steering_ledger(
            run_id=self._run_id,
            subject_label=self._subject_label,
            label=self._label,
            eff_policy=self._policy,
            raw_inbox=self._inbox_obj(),
            raw_steps=self._steps,
            raw_delivery_records=[],
            raw_acknowledgements=candidate_acks,
            run_approval_claimed=False,
            run_claimed_ack_ids=[],
            eval_dt=self._as_of_dt,
            as_of_utc_str=self._as_of_utc,
        )
        self._acks = candidate_acks
        return dict(ld["acknowledgements"][-1])

    def seal(self, *, as_of_utc: str | None = None) -> dict[str, Any]:
        """Return the unkeyed SHA-256 sealed steering-inbox ledger for this run."""
        if as_of_utc is not None:
            dt = _parse_iso_utc(as_of_utc, field_name="as_of_utc", required=True)
            assert dt is not None
            if dt < self._as_of_dt:
                raise _fail("integrity", "Clock rollback rejected: as_of_utc precedes inbox epoch", check="clock_rollback_resurrection")
            eval_dt = dt
            eval_iso = _format_iso_utc(dt)
        else:
            eval_dt = self._as_of_dt
            eval_iso = self._as_of_utc
        return _derive_steering_ledger(
            run_id=self._run_id,
            subject_label=self._subject_label,
            label=self._label,
            eff_policy=self._policy,
            raw_inbox=self._inbox_obj(),
            raw_steps=self._steps,
            raw_delivery_records=[],
            raw_acknowledgements=self._acks,
            run_approval_claimed=False,
            run_claimed_ack_ids=[],
            eval_dt=eval_dt,
            as_of_utc_str=eval_iso,
        )


def evaluate_steering_run(
    run_spec: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Evaluate a single run spec and emit a sealed ``gov_core.steering_inbox_ledger/1``."""
    if not isinstance(run_spec, Mapping):
        raise _fail("malformed", "Run spec must be a JSON object")
    _reject_unknown_keys(run_spec, _ALLOWED_RUN_KEYS, context="run")

    run_id = _validate_id(run_spec.get("run_id"), field_name="run.run_id", required=True)
    assert run_id is not None
    subject_label = _validate_optional_text(run_spec.get("subject_label"), field_name="run.subject_label")
    label = _validate_optional_text(run_spec.get("label"), field_name="run.label")

    eff_policy = validate_steering_inbox_policy(policy, field_name="policy")
    if "policy" in run_spec and run_spec["policy"] is not None:
        eff_policy = _merge_stricter_policy(eff_policy, validate_steering_inbox_policy(run_spec["policy"], field_name="run.policy"))

    raw_steps = run_spec.get("steps")
    if raw_steps is None or not isinstance(raw_steps, list):
        raise _fail("malformed", f"Run {run_id!r} field 'steps' is required and must be a list")

    raw_drs = run_spec.get("delivery_records") if run_spec.get("delivery_records") is not None else []
    if "delivery_records" in run_spec and run_spec["delivery_records"] is None:
        raise _fail("malformed", f"Run {run_id!r} field 'delivery_records' must be a list if present (never null)")
    raw_acks = run_spec.get("acknowledgements") if run_spec.get("acknowledgements") is not None else []
    if "acknowledgements" in run_spec and run_spec["acknowledgements"] is None:
        raise _fail("malformed", f"Run {run_id!r} field 'acknowledgements' must be a list if present (never null)")

    run_approval_claimed = False
    if "operator_approval_claimed" in run_spec and run_spec["operator_approval_claimed"] is not None:
        run_approval_claimed = _require_strict_bool(
            run_spec["operator_approval_claimed"],
            field_name=f"run[{run_id}].operator_approval_claimed",
        )
    run_claimed_ack_ids: list[str] = []
    if "claimed_ack_message_ids" in run_spec and run_spec["claimed_ack_message_ids"] is not None:
        raw_cids = run_spec["claimed_ack_message_ids"]
        if not isinstance(raw_cids, list):
            raise _fail("malformed", f"run[{run_id}].claimed_ack_message_ids must be a list")
        for j, cid in enumerate(raw_cids):
            vcid = _validate_id(cid, field_name=f"run[{run_id}].claimed_ack_message_ids[{j}]", required=True)
            assert vcid is not None
            run_claimed_ack_ids.append(vcid)

    raw_as_of = now_utc if now_utc is not None else run_spec.get("as_of_utc")
    eval_dt = _parse_iso_utc(raw_as_of, field_name="as_of_utc") if raw_as_of is not None else _parse_iso_utc(utc_now_iso(), field_name="as_of_utc")
    assert eval_dt is not None

    ledger = _derive_steering_ledger(
        run_id=run_id,
        subject_label=subject_label,
        label=label,
        eff_policy=eff_policy,
        raw_inbox=run_spec.get("inbox"),
        raw_steps=raw_steps,
        raw_delivery_records=raw_drs,
        raw_acknowledgements=raw_acks,
        run_approval_claimed=run_approval_claimed,
        run_claimed_ack_ids=run_claimed_ack_ids,
        eval_dt=eval_dt,
        as_of_utc_str=_format_iso_utc(eval_dt),
        budget_spec=run_spec.get("budget"),
        step_budget_policy=run_spec.get("step_budget_policy"),
    )
    _check_supplied_verdict_fields(run_spec, ledger, context=f"run[{run_id}]")
    return ledger


def verify_steering_inbox_ledger(
    ledger_or_env: Mapping[str, Any],
    *,
    now_utc: str | None = None,
    require_seal: bool = True,
) -> dict[str, Any]:
    """Verify ``stib:`` seal (or ``gov_core.envelope/1``) and re-derive every field independently."""
    req_seal = _require_strict_bool(require_seal, field_name="require_seal")
    if not isinstance(ledger_or_env, Mapping):
        raise _fail("malformed", "Ledger or envelope must be a JSON object")

    if ledger_or_env.get("schema") == "gov_core.envelope/1":
        from .gov_bundle import verify_envelope_integrity

        verify_envelope_integrity(dict(ledger_or_env))
        si_data = ((ledger_or_env.get("facets") or {}).get("steering_inbox") or {}).get("data")
        if not isinstance(si_data, Mapping) or not isinstance(si_data.get("runs"), list):
            raise _fail("malformed", "Envelope does not contain a valid steering_inbox facet")
        verified_runs = [
            verify_steering_inbox_ledger(run_ld, now_utc=now_utc, require_seal=req_seal)
            for run_ld in si_data["runs"]
        ]
        return {
            "valid": True,
            "kind": "envelope",
            "evidence_id": ledger_or_env.get("evidence_id"),
            "run_count": len(verified_runs),
            "absence_claimable": False,
            "runs": verified_runs,
        }

    _reject_unknown_keys(ledger_or_env, _ALLOWED_LEDGER_KEYS, context="steering_inbox_ledger")
    if ledger_or_env.get("schema") != STEERING_INBOX_SCHEMA:
        raise _fail("malformed", f"Expected schema {STEERING_INBOX_SCHEMA!r}, got {ledger_or_env.get('schema')!r}")

    declared_seal = ledger_or_env.get("ledger_seal")
    computed_seal = compute_steering_inbox_seal(ledger_or_env)
    if declared_seal is None:
        if req_seal:
            raise _fail("integrity", "Missing required ledger_seal (stib:...)", check="ledger_seal_missing")
    else:
        if not isinstance(declared_seal, str) or not _SEAL_RX.match(declared_seal.strip().lower()):
            raise _fail("malformed", "Field 'ledger_seal' must match 'stib:<64 hex>'")
        if not hmac.compare_digest(declared_seal.strip().lower(), computed_seal):
            raise _fail("integrity", "Steering-inbox ledger_seal mismatch (tampered or forged seal)", check="ledger_seal")

    run_id = _validate_id(ledger_or_env.get("run_id"), field_name="ledger.run_id", required=True)
    assert run_id is not None
    eff_policy = validate_steering_inbox_policy(ledger_or_env.get("policy"), field_name="ledger.policy")
    ledger_as_of_dt = _parse_iso_utc(ledger_or_env.get("as_of_utc"), field_name="ledger.as_of_utc", required=True)
    assert ledger_as_of_dt is not None

    if now_utc is not None:
        eval_dt = _parse_iso_utc(now_utc, field_name="now_utc", required=True)
        assert eval_dt is not None
        if eval_dt < ledger_as_of_dt:
            raise _fail(
                "integrity",
                "Clock rollback rejected: now_utc precedes ledger as_of_utc (cannot resurrect expired steering)",
                check="clock_rollback_resurrection",
            )
    else:
        eval_dt = ledger_as_of_dt

    raw_inbox: dict[str, Any] | None
    inbox_spec = ledger_or_env.get("inbox_spec")
    if inbox_spec is None:
        raw_inbox = None
    else:
        if not isinstance(inbox_spec, Mapping):
            raise _fail("malformed", "Field 'ledger.inbox_spec' must be an object or null")
        raw_inbox = {
            "channel_id": inbox_spec.get("channel_id"),
            "queue_bound": inbox_spec.get("queue_bound"),
            "out_of_order_policy": inbox_spec.get("out_of_order_policy"),
            "messages": ledger_or_env.get("messages_input"),
        }

    rederived = _derive_steering_ledger(
        run_id=run_id,
        subject_label=_validate_optional_text(ledger_or_env.get("subject_label"), field_name="ledger.subject_label"),
        label=_validate_optional_text(ledger_or_env.get("label"), field_name="ledger.label"),
        eff_policy=eff_policy,
        raw_inbox=raw_inbox,
        raw_steps=ledger_or_env.get("steps") if isinstance(ledger_or_env.get("steps"), list) else [],
        raw_delivery_records=ledger_or_env.get("delivery_records_input") if isinstance(ledger_or_env.get("delivery_records_input"), list) else [],
        raw_acknowledgements=ledger_or_env.get("acknowledgements_input") if isinstance(ledger_or_env.get("acknowledgements_input"), list) else [],
        run_approval_claimed=False,
        run_claimed_ack_ids=[],
        eval_dt=eval_dt,
        as_of_utc_str=_format_iso_utc(eval_dt),
        budget_spec=ledger_or_env.get("budget_spec"),
        step_budget_policy=ledger_or_env.get("step_budget_policy"),
    )

    _check_supplied_verdict_fields(ledger_or_env, rederived, context="ledger")

    for cmp_key in (
        "channel_id",
        "queue_bound",
        "out_of_order_policy",
        "expiry_boundary_mode",
        "stop_active",
        "paused",
        "tools_stripped_by_steering",
        "has_summary",
        "summary_step_id",
        "expired_stop_count",
        "replayed_message_count",
        "replayed_delivery_count",
        "replayed_ack_count",
        "shield_flagged_count",
        "quoted_untrusted_span_count",
        "step_budget_summary",
        "message_records",
        "expired_messages",
        "undelivered_messages",
        "policy_conflict_messages",
        "rejected_messages",
        "transitions",
        "acknowledgements",
    ):
        if cmp_key in ledger_or_env and ledger_or_env[cmp_key] != rederived[cmp_key]:
            raise _fail(
                "integrity",
                f"Re-derived ledger field {cmp_key!r} disagrees with supplied value (even if re-sealed)",
                check="rederivation_mismatch",
            )

    return rederived


def verify_steering_inbox_ledger_file(
    ledger_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read and verify a sealed ``stib:`` steering-inbox ledger JSON file (or envelope)."""
    b = budgets or Budgets()
    obj = strict_read_steering_inbox_json(ledger_path, b.max_bytes, operation="verify_steering_inbox_ledger_file")
    return verify_steering_inbox_ledger(obj, now_utc=now_utc, require_seal=True)


def evaluate_steering_manifest(
    manifest: Mapping[str, Any],
    *,
    now_utc: str | None = None,
    source_label: str = "<steering_inbox>",
) -> dict[str, Any]:
    """Evaluate a steering-inbox manifest and wrap results in a sealed ``gov_core.envelope/1``."""
    if not isinstance(manifest, Mapping):
        raise _fail("malformed", "Steering inbox manifest must be a JSON object")
    _reject_unknown_keys(manifest, _ALLOWED_MANIFEST_KEYS, context="manifest")

    raw_schema = manifest.get("schema")
    if raw_schema is not None and raw_schema != STEERING_INBOX_MANIFEST_SCHEMA:
        raise _fail("malformed", f"Manifest schema must be {STEERING_INBOX_MANIFEST_SCHEMA!r}, got {raw_schema!r}")

    case_id = _validate_id(manifest.get("case_id"), field_name="manifest.case_id", required=True)
    assert case_id is not None
    label = _validate_optional_text(manifest.get("label"), field_name="manifest.label")
    policy = validate_steering_inbox_policy(manifest.get("policy"), field_name="manifest.policy")

    raw_as_of = now_utc if now_utc is not None else manifest.get("as_of_utc")
    eval_dt = _parse_iso_utc(raw_as_of, field_name="as_of_utc") if raw_as_of is not None else _parse_iso_utc(utc_now_iso(), field_name="as_of_utc")
    assert eval_dt is not None
    eval_iso = _format_iso_utc(eval_dt)

    raw_runs = manifest.get("runs")
    if not isinstance(raw_runs, list) or len(raw_runs) == 0:
        raise _fail("malformed", "Manifest field 'runs' must be a non-empty list")
    if len(raw_runs) > MAX_RUNS:
        raise _fail("truncated", f"Run count {len(raw_runs)} exceeds MAX_RUNS={MAX_RUNS}")

    evaluated_runs: list[dict[str, Any]] = []
    seen_run_ids: dict[str, str] = {}
    for idx, raw_run in enumerate(raw_runs):
        if raw_run is None or not isinstance(raw_run, Mapping):
            raise _fail("malformed", f"runs[{idx}] must be an object")
        ld = evaluate_steering_run(raw_run, policy=policy, now_utc=eval_iso)
        crid = _canonical_id(ld["run_id"])
        if crid in seen_run_ids:
            raise _fail("conflict", f"Duplicate or near-duplicate run_id {ld['run_id']!r} collides with {seen_run_ids[crid]!r}")
        seen_run_ids[crid] = ld["run_id"]
        verify_steering_inbox_ledger(ld, now_utc=eval_iso, require_seal=True)
        evaluated_runs.append(ld)

    verdict_counts: dict[str, int] = {}
    for ld in evaluated_runs:
        v = ld["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    all_complete = all(ld["verdict"] == "complete" for ld in evaluated_runs)
    if verdict_counts.get("terminated_without_summary", 0) > 0:
        status = "terminated_without_summary"
    elif verdict_counts.get("terminated_by_operator", 0) > 0:
        status = "terminated_by_operator"
    elif verdict_counts.get("partial", 0) > 0:
        status = "partial"
    elif verdict_counts.get("incomplete", 0) > 0:
        status = "incomplete"
    elif verdict_counts.get("unknown", 0) > 0:
        status = "unknown"
    else:
        status = "complete"

    facet_data: dict[str, Any] = {
        "schema": STEERING_INBOX_FACET_SCHEMA,
        "case_id": case_id,
        "label": label,
        "as_of_utc": eval_iso,
        "status": status,
        "complete": all_complete,
        "absence_claimable": False,
        "data_only": True,
        "executable": False,
        "expiry_boundary_mode": EXPIRY_BOUNDARY_MODE,
        "run_count": len(evaluated_runs),
        "verdict_counts": dict(sorted(verdict_counts.items())),
        "runs": evaluated_runs,
        "limitations": list(STEERING_INBOX_LIMITATIONS),
    }
    cov = CoverageDeclaration(
        scope="steering_inbox",
        status="unknown" if verdict_counts.get("unknown", 0) == len(evaluated_runs) else "partial",
        truncated=False,
        omitted_count=verdict_counts.get("unknown", 0),
    )
    sigs = [
        make_signature(
            "steering_inbox",
            f"status={status},runs={len(evaluated_runs)},complete={all_complete}",
            {
                "run_count": len(evaluated_runs),
                "verdict_counts": dict(sorted(verdict_counts.items())),
                "absence_claimable": False,
            },
        )
    ]
    return make_envelope(
        target_path=source_label,
        detected_kind="steering_inbox_report",
        facets={
            "steering_inbox": make_facet(
                "steering_inbox",
                facet_data,
                coverage=cov,
                item_count=len(evaluated_runs),
            )
        },
        signatures=sigs,
        limitations=list(STEERING_INBOX_LIMITATIONS),
        source_mode="offline_capture",
        sha256=sha256_hex(_strict_json_canonical(facet_data)),
    )


def verify_step_budget_steering_alignment(
    step_budget_ledger: Mapping[str, Any],
    steering_ledger: Mapping[str, Any],
    *,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Verify both seals and enforce 1:1 transition alignment, no step refunds & wrap-up preservation."""
    sb = verify_step_budget_ledger(step_budget_ledger, now_utc=now_utc, require_seal=True)
    st = verify_steering_inbox_ledger(steering_ledger, now_utc=now_utc, require_seal=True)

    sb_trs = sb["transitions"]
    st_trs = st["transitions"]
    if len(sb_trs) != len(st_trs):
        raise _fail(
            "integrity",
            f"Transition count mismatch: step_budget={len(sb_trs)} vs steering={len(st_trs)}",
            check="step_budget_alignment",
        )
    prev_used = -1.0
    saw_wrap_up = False
    for i, (btr, str_) in enumerate(zip(sb_trs, st_trs, strict=True)):
        if btr["step_id"] != str_["step_id"]:
            raise _fail(
                "integrity",
                f"Transition[{i}] step_id mismatch: step_budget={btr['step_id']!r} vs steering={str_['step_id']!r}",
                check="step_budget_alignment",
            )
        if float(btr["steps_used"]) + 1e-12 < prev_used:
            raise _fail(
                "integrity",
                f"Step refund detected at transition[{i}] ({btr['step_id']!r})",
                check="step_budget_refund",
            )
        prev_used = float(btr["steps_used"])
        if btr["wrap_up_required"]:
            saw_wrap_up = True
        elif saw_wrap_up:
            raise _fail(
                "integrity",
                f"Wrap-up reset detected at transition[{i}] ({btr['step_id']!r})",
                check="wrap_up_reset",
            )
        embedded = str_.get("step_budget_state")
        if embedded is not None:
            if (
                embedded["step_id"] != btr["step_id"]
                or embedded.get("step_seq") != str_["step_seq"]
                or abs(float(embedded["steps_used"]) - float(btr["steps_used"])) > 1e-6
                or bool(embedded["wrap_up_required"]) != bool(btr["wrap_up_required"])
            ):
                raise _fail(
                    "integrity",
                    f"Embedded step_budget_state disagrees with step_budget ledger at {btr['step_id']!r}",
                    check="step_budget_alignment",
                )
    return {
        "aligned": True,
        "run_id": st["run_id"],
        "transition_count": len(st_trs),
        "step_budget_verdict": sb["verdict"],
        "steering_verdict": st["verdict"],
        "absence_claimable": False,
    }


def run_steering_inbox_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read a steering-inbox manifest JSON, pack ``gov_core.bundle/2``, and export ``gov_core.kg_triples/1``."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = strict_read_steering_inbox_json(mp, b.max_bytes, operation="run_steering_inbox_manifest")
    env = evaluate_steering_manifest(manifest, now_utc=now_utc, source_label=str(mp))
    data = env["facets"]["steering_inbox"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Operator steering inbox report")
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": STEERING_INBOX_REPORT_SCHEMA,
        "case_id": data["case_id"],
        "label": data["label"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "status": data["status"],
        "complete": data["complete"],
        "absence_claimable": False,
        "data_only": True,
        "executable": False,
        "expiry_boundary_mode": EXPIRY_BOUNDARY_MODE,
        "run_count": data["run_count"],
        "verdict_counts": data["verdict_counts"],
        "runs": data["runs"],
        "limitations": list(STEERING_INBOX_LIMITATIONS),
        "kg_triples_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }


__all__ = [
    "DEFAULT_FRESHNESS_TTL_SECONDS",
    "DEFAULT_POLICY",
    "DEFAULT_QUEUE_BOUND",
    "EXPIRY_BOUNDARY_MODE",
    "MAX_FRESHNESS_TTL_SECONDS",
    "MAX_MESSAGE_TTL_SECONDS",
    "MAX_PAYLOAD_BYTES",
    "MAX_QUEUE_BOUND",
    "MIN_FRESHNESS_TTL_SECONDS",
    "MIN_MESSAGE_TTL_SECONDS",
    "MIN_PAYLOAD_BYTES",
    "MIN_QUEUE_BOUND",
    "STEERING_INBOX_FACET_SCHEMA",
    "STEERING_INBOX_LIMITATIONS",
    "STEERING_INBOX_MANIFEST_SCHEMA",
    "STEERING_INBOX_REPORT_SCHEMA",
    "STEERING_INBOX_SCHEMA",
    "STEERING_SEAL_PREFIX",
    "VALID_ACK_STATES",
    "VALID_OUT_OF_ORDER_POLICIES",
    "VALID_SOURCE_KINDS",
    "VALID_SOURCE_KINDS_UNTRUSTED",
    "VALID_STEERING_KINDS",
    "VALID_STEERING_VERDICTS",
    "SteeringInboxGovernor",
    "compute_steering_inbox_seal",
    "evaluate_steering_manifest",
    "evaluate_steering_run",
    "run_steering_inbox_manifest",
    "strict_read_steering_inbox_json",
    "validate_steering_inbox_policy",
    "verify_steering_inbox_ledger",
    "verify_steering_inbox_ledger_file",
    "verify_step_budget_steering_alignment",
]
