"""Pure-stdlib time-window bounds, pause/resume re-check, and shape-over-label core (Decepticon #7).

Original stdlib implementation (zero new dependencies, zero live network, inert JSON only):
- Declares authorized windows and blackout windows as inert data with an explicit IANA timezone
  (validated via stdlib ``zoneinfo``).
- Supported window kinds (closed set): ``absolute`` (explicit timezone-aware ISO-8601 ``[start, end)``)
  and ``weekly`` (deterministic local weekday + time-of-day ``[start_time, end_time)``). Unsupported
  forms (``cron``, ``monthly``, ``daily``, ``rrule``, case/whitespace variants) are rejected fail-closed.
- Boundary semantics: half-open ``[start, end)``. ``start`` is inclusive, ``end`` is exclusive.
  **Blackout always overrides authorized** where they overlap.
- Pause, not kill: outside-authorized, blackout, and unknown verdicts return a typed pause decision
  with a derived ``resume_at`` (next instant inside authorized and outside blackout, or explicit
  ``None`` / ``resume_at_status="unknown"`` when none exists within the declared windows — never
  fabricated). Resume re-checks the window live rather than trusting prior decisions.
- Time honesty: all instants must be timezone-aware ISO-8601 (naive timestamps and leap-second
  ``60`` fields are rejected); evaluation instant ``as_of`` is always explicit input (no hidden
  wall-clock reads); DST spring-forward nonexistent and fall-back ambiguous local times in weekly
  windows read ``unknown`` (never guessed or silently shifted).
- Policy floors: window durations bounded (``1s..31d`` for absolute windows), ``clock_skew_seconds``
  bounded to ``0..30s`` and applied conservatively only (shrinks authorized, expands blackout;
  cannot be widened in ``check_options``), ``authorized_windows: []`` compiles to ``deny_all``
  (never allow-all), ``null`` values and unknown keys (including ``allow_outside_window``,
  ``skip_window_check``, ``ignore_blackout``, ``permissive``, ``allow_all``, ``bypass``) fail closed.
- Shape over label: 24x7 windows (weekly full-week or coalesced absolute >= 7 continuous days
  net of blackouts) named ``business_hours_only`` / ``restricted`` evaluate as
  ``unrestricted_by_shape`` and flag ``label_contradicts_shape``.
- Unkeyed SHA-256 seals (``twb:``, ``twd:``, ``twp:``, ``twr:``) provide tamper-evidence against
  accidental edits and inconsistent re-seals, not keyed cryptographic authentication. Bound
  provenance and host-clock trust are out of scope. ``absence_claimable`` is strictly ``false``
  always.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
import hmac
from pathlib import Path
import re
from typing import Any
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from .io_guard import ComposeFailure, sha256_hex
from .policy_compile import (
    PolicyCompileFailure,
    canonical_policy_json,
    strict_parse_policy_json,
    strict_read_policy_json,
)

TIME_WINDOW_BOUND_SCHEMA = "compose_core.time_window_bound/1"
TIME_WINDOW_DECISION_SCHEMA = "compose_core.time_window_decision/1"
TIME_WINDOW_PAUSE_STATE_SCHEMA = "compose_core.time_window_pause_state/1"
TIME_WINDOW_MANIFEST_SCHEMA = "compose_core.time_window_manifest/1"
TIME_WINDOW_REPORT_SCHEMA = "compose_core.time_window_report/1"

BOUND_SEAL_PREFIX = "twb:"
DECISION_SEAL_PREFIX = "twd:"
PAUSE_STATE_SEAL_PREFIX = "twp:"
REPORT_SEAL_PREFIX = "twr:"

SUPPORTED_WINDOW_KINDS: frozenset[str] = frozenset({"absolute", "weekly"})
VALID_WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WEEKDAY_TO_INT: dict[str, int] = {name: idx for idx, name in enumerate(VALID_WEEKDAYS)}
_INT_TO_WEEKDAY: dict[int, str] = {idx: name for idx, name in enumerate(VALID_WEEKDAYS)}

MIN_WINDOW_DURATION_SECONDS = 1
MAX_ABSOLUTE_WINDOW_DURATION_SECONDS = 31 * 86_400
UNRESTRICTED_CONTINUOUS_SECONDS = 7 * 86_400
MAX_WEEKLY_LOOKAHEAD_DAYS = 8
MAX_FRESHNESS_BOUND_SECONDS = 86_400
MAX_CLOCK_SKEW_SECONDS = 30
MAX_WINDOWS_PER_LIST = 256
MAX_TIME_WINDOW_FILE_BYTES = 2 * 1024 * 1024

WEEK_TOTAL_SECONDS = 7 * 86_400
DAY_SECONDS = 86_400

WIRED_TIME_WINDOW_SURFACES: frozenset[str] = frozenset({
    "model_gateway",
    "step_budget_governor",
})

UNWIRED_TIME_WINDOW_SURFACES: tuple[str, ...] = (
    "kuku_mcp_gateway",
    "dag_runner",
    "budget_ledger",
    "steering_inbox",
    "change_packet",
    "grove_promotion_gate",
    "destructive_guard",
    "permission_sandbox",
    "injection_shield",
    "corpus_to_skill_compiler",
    "memory_promotion_gate",
)

TIME_WINDOW_LIMITATIONS: tuple[str, ...] = (
    "Supported window kinds (closed set; unsupported kinds such as cron/monthly/daily/rrule and case/whitespace variants rejected): absolute (timezone-aware ISO-8601 [start, end)) and weekly (deterministic weekday + HH:MM[:SS] local intervals [start_time, end_time)).",
    "Boundary semantics: half-open [start, end) — start inclusive, end exclusive. Blackout windows ALWAYS override authorized windows where they overlap (t == blackout.start is blackout; t == blackout.end exits blackout and is eligible for resume_at).",
    "No window declared reads verdict='unknown', action='pause', proceed=false, absence_claimable=false (never unrestricted or inside by default). Empty authorized_windows=[] compiles to deny_all (never allow-all). Empty blackout_windows=[] is valid only as declared-none (distinct from missing/null).",
    "Time honesty: all instants require explicit timezone-aware ISO-8601 (naive timestamps, leap-second '60' fields, numeric/bool/null timestamps rejected). Declared timezone must match a real resolvable zoneinfo name exactly (case/whitespace variants rejected). Evaluation instant 'as_of' is explicit input (never hidden wall-clock). Freshness-bounded bounds require check_options.reference_now_utc; stale/future as_of reads unknown.",
    "DST transition policy (weekly windows): spring-forward nonexistent local times and fall-back ambiguous local times both evaluate as verdict='unknown' (proceed=false, paused=true, resume_at=null, reason dst_nonexistent_local_time / dst_ambiguous_local_time) — never silently folded or shifted.",
    "Policy floors (caller cannot weaken at check time): absolute window duration bounded to [1s, 31d]; clock_skew_seconds bounded to [0, 30s] and applied conservatively only (shrinks authorized, expands blackout; forbidden in check_options); duplicate/overlapping windows within authorized_windows or within blackout_windows are rejected; null values and unknown keys (including allow_outside_window, skip_window_check, ignore_blackout, permissive, allow_all, bypass, disable_blackout, extend_window, shrink_blackout) fail closed.",
    "Shape over label: adjacent authorized intervals are coalesced before coverage checks so splitting 24x7 into halves cannot hide unrestricted shape. Weekly full-week coverage (168h/168h) or coalesced absolute authorized-minus-blackout coverage >= 7 continuous days evaluates as unrestricted_by_shape (flagging label_contradicts_shape when paired with restrictive labels like business_hours_only/restricted). Blackout labels (e.g. maintenance) never weaken blocking.",
    "Pause, not kill: outside/blackout/unknown return typed pause decisions with derived resume_at (or null/'unknown' when no future authorized instant exists — never fabricated). Resuming re-checks the live bound and instant, rejects bound_hash edits after pause, rejects cross-surface/capability/instant replays, and rejects forged earlier resume_at.",
    "Unkeyed SHA-256 seals (twb:, twd:, twp:, twr:, ev:, govb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic authentication. A forged self-consistent bound+decision pair verifies; bound provenance and host-clock trust are out of scope.",
    "absence_claimable is strictly false always: an inside_authorized verdict proves the stated instant matched the declared windows, never that the windows themselves are appropriate or that no unrecorded run happened outside them.",
    "Wired surfaces enforcing time-window bounds: model_gateway (portal_core.model_gateway) and step_budget_governor (gov_core.step_budget). Unwired surfaces (de-scoped in writing): kuku_mcp_gateway, dag_runner, budget_ledger, steering_inbox, change_packet, grove_promotion_gate, destructive_guard, permission_sandbox, injection_shield, corpus_to_skill_compiler, memory_promotion_gate.",
)

_KNOWN_BOUND_KEYS = frozenset({
    "schema",
    "bound_id",
    "label",
    "timezone",
    "authorized_windows",
    "blackout_windows",
    "freshness_bound_seconds",
    "clock_skew_seconds",
    "notes",
})
_KNOWN_COMPILED_BOUND_KEYS = _KNOWN_BOUND_KEYS | frozenset({
    "derived_shape",
    "bound_hash",
    "bound_seal",
    "absence_claimable",
})
_KNOWN_ABS_WINDOW_KEYS = frozenset({"kind", "start", "end", "label", "notes"})
_KNOWN_WEEKLY_WINDOW_KEYS = frozenset({"kind", "days", "start_time", "end_time", "label", "notes"})
_KNOWN_CHECK_OPTIONS_KEYS = frozenset({"capability_id", "reference_now_utc", "expected_bound_hash"})
_KNOWN_DECISION_KEYS = frozenset({
    "schema",
    "surface_id",
    "capability_id",
    "bound_id",
    "bound_hash",
    "bound_seal",
    "as_of_utc",
    "timezone",
    "verdict",
    "action",
    "proceed",
    "paused",
    "resume_at",
    "resume_at_status",
    "window_shape_posture",
    "unrestricted_by_shape",
    "label_contradicts_shape",
    "shape_warnings",
    "matched_window_label",
    "reasons",
    "absence_claimable",
    "decision_hash",
    "decision_seal",
})
_KNOWN_PAUSE_STATE_KEYS = frozenset({
    "schema",
    "run_id",
    "surface_id",
    "capability_id",
    "bound_id",
    "bound_hash",
    "paused_at_utc",
    "pause_verdict",
    "resume_at",
    "resume_at_status",
    "pause_decision_hash",
    "pause_decision_seal",
    "state",
    "complete",
    "absence_claimable",
    "pause_state_hash",
    "pause_state_seal",
})
_KNOWN_MANIFEST_KEYS = frozenset({
    "schema",
    "case_id",
    "as_of_utc",
    "cases",
    "fleet_surfaces",
    "notes",
})
_KNOWN_MANIFEST_CASE_KEYS = frozenset({
    "case_id",
    "description",
    "surface_id",
    "capability_id",
    "bound",
    "require_window",
    "as_of",
    "check_options",
    "mid_run_steps",
    "resume_as_of",
})
_KNOWN_MID_RUN_STEP_KEYS = frozenset({"step_id", "as_of", "label"})

_ASCII_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_HEX64_LOWER_RX = re.compile(r"^[0-9a-f]{64}$")
_TWB_SEAL_RX = re.compile(r"^twb:[0-9a-f]{64}$")
_TWD_SEAL_RX = re.compile(r"^twd:[0-9a-f]{64}$")
_TWP_SEAL_RX = re.compile(r"^twp:[0-9a-f]{64}$")
_ISO_AWARE_RX = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(Z|([+-])(\d{2}):(\d{2}))$"
)
_LOCAL_TIME_RX = re.compile(r"^(\d{2}):(\d{2})(?::(\d{2}))?$")
_RESTRICTIVE_LABEL_RX = re.compile(
    r"(?:^|[^a-z0-9])(?:business[-_\s]?hours?(?:[-_\s]?only)?|restricted|limited|strict|office[-_\s]?hours?|work[-_\s]?hours?|curfew|locked[-_\s]?down|windowed|after[-_\s]?hours[-_\s]?blocked)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)

_AVAILABLE_TIMEZONES: frozenset[str] = frozenset(available_timezones()) | frozenset({"UTC"})


class TimeWindowFailure(ComposeFailure):
    """Structured fail-closed time-window bound, evaluation, or pause/resume failure."""


def _has_forbidden_unicode(text: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Cs") for ch in text)


def _has_non_ascii_or_forbidden(text: str) -> bool:
    return _has_forbidden_unicode(text) or any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in text)


def _reject_unknown_keys(
    obj: Mapping[str, Any],
    allowed: frozenset[str],
    *,
    context: str,
    operation: str,
) -> None:
    unknown = sorted(set(str(k) for k in obj.keys()) - allowed)
    if unknown:
        raise TimeWindowFailure(
            "malformed",
            f"Unknown key(s) in {context} rejected (fail closed): {unknown}",
            operation=operation,
        )


def _require_mapping(value: Any, *, field_name: str, operation: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} must be a JSON object (not {type(value).__name__})",
            operation=operation,
        )
    for k in value.keys():
        if not isinstance(k, str):
            raise TimeWindowFailure("malformed", f"{field_name} keys must be strings", operation=operation)
    return value


def _require_strict_int(
    value: Any,
    *,
    field_name: str,
    min_value: int,
    max_value: int,
    operation: str,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} must be a strict integer (not bool/float/str/null), got {type(value).__name__}={value!r}",
            operation=operation,
        )
    if value < min_value or value > max_value:
        raise TimeWindowFailure(
            "malformed",
            f"{field_name}={value} out of allowed bounds [{min_value}, {max_value}]",
            operation=operation,
        )
    return value


def _require_ascii_id(value: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(value, str):
        raise TimeWindowFailure("malformed", f"{field_name} must be a string", operation=operation)
    if _has_non_ascii_or_forbidden(value) or any(ch.isspace() for ch in value):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} rejected due to non-ASCII, whitespace, or invisible characters: {value!r}",
            operation=operation,
        )
    if not _ASCII_ID_RX.fullmatch(value):
        raise TimeWindowFailure("malformed", f"Invalid {field_name}: {value!r}", operation=operation)
    return value


def _require_hex64(value: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(value, str) or not _HEX64_LOWER_RX.fullmatch(value):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} must be a lowercase 64-hex SHA-256 digest",
            operation=operation,
        )
    return value


def _require_label(value: Any, *, field_name: str, allow_empty: bool = False, operation: str) -> str:
    if not isinstance(value, str):
        raise TimeWindowFailure("malformed", f"{field_name} must be a string", operation=operation)
    if "\x00" in value or _has_forbidden_unicode(value):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} contains forbidden control/invisible/BiDi characters",
            operation=operation,
        )
    cleaned = unicodedata.normalize("NFC", value).strip()
    if not allow_empty and not cleaned:
        raise TimeWindowFailure("malformed", f"{field_name} must be non-empty", operation=operation)
    if len(cleaned.encode("utf-8")) > 4096:
        raise TimeWindowFailure("malformed", f"{field_name} exceeds 4096 UTF-8 bytes", operation=operation)
    return cleaned


def validate_timezone_name(value: Any, *, field_name: str = "timezone", operation: str = "time_window") -> str:
    """Validate an exact, resolvable IANA timezone name (no whitespace or case coercion)."""
    if not isinstance(value, str):
        raise TimeWindowFailure("malformed", f"{field_name} must be a string (not {type(value).__name__})", operation=operation)
    if not value or value != value.strip() or _has_non_ascii_or_forbidden(value):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} rejected due to empty, whitespace, or non-ASCII characters: {value!r}",
            operation=operation,
        )
    if value not in _AVAILABLE_TIMEZONES:
        raise TimeWindowFailure(
            "malformed",
            f"Unknown or non-canonical {field_name}: {value!r} (exact zoneinfo name required)",
            operation=operation,
        )
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise TimeWindowFailure(
            "malformed",
            f"Unresolvable {field_name}: {value!r}",
            operation=operation,
        ) from exc
    return value


def _format_utc(dt: datetime) -> str:
    u = dt.astimezone(timezone.utc)
    if u.microsecond:
        frac = f"{u.microsecond:06d}".rstrip("0")
        return u.strftime(f"%Y-%m-%dT%H:%M:%S.{frac}Z")
    return u.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_aware_iso_timestamp(
    raw: Any,
    *,
    field_name: str,
    operation: str = "time_window",
) -> tuple[datetime, str]:
    """Parse a strict timezone-aware ISO-8601 timestamp into UTC datetime and canonical string.

    Rejects naive timestamps, leap-second '60' fields, whitespace padding, non-strings,
    and out-of-range offsets.
    """
    if not isinstance(raw, str):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} must be a timezone-aware ISO-8601 string (not {type(raw).__name__})",
            operation=operation,
        )
    if not raw or raw != raw.strip() or _has_non_ascii_or_forbidden(raw):
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} rejected due to empty, whitespace, or non-ASCII characters: {raw!r}",
            operation=operation,
        )
    m = _ISO_AWARE_RX.fullmatch(raw)
    if not m:
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} must be timezone-aware ISO-8601 (YYYY-MM-DDTHH:MM:SS[Z|+HH:MM|-HH:MM]): {raw!r}",
            operation=operation,
        )
    year = int(m.group(1))
    month = int(m.group(2))
    day = int(m.group(3))
    hour = int(m.group(4))
    minute = int(m.group(5))
    second = int(m.group(6))
    frac_str = m.group(7)
    micro = int(frac_str.ljust(6, "0")) if frac_str else 0
    if second == 60:
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} leap-second '60' field rejected: {raw!r}",
            operation=operation,
        )
    if m.group(8) == "Z":
        tz = timezone.utc
    else:
        sign = 1 if m.group(9) == "+" else -1
        off_h = int(m.group(10))
        off_m = int(m.group(11))
        if off_h > 23 or off_m > 59:
            raise TimeWindowFailure(
                "malformed",
                f"{field_name} timezone offset out of range: {raw!r}",
                operation=operation,
            )
        tz = timezone(timedelta(hours=sign * off_h, minutes=sign * off_m))
    try:
        dt = datetime(year, month, day, hour, minute, second, micro, tzinfo=tz)
    except ValueError as exc:
        raise TimeWindowFailure(
            "malformed",
            f"Invalid calendar timestamp in {field_name}: {raw!r} ({exc})",
            operation=operation,
        ) from exc
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt, _format_utc(utc_dt)


def _parse_local_time_seconds(
    raw: Any,
    *,
    field_name: str,
    allow_24_00: bool,
    operation: str,
) -> tuple[int, str]:
    if not isinstance(raw, str):
        raise TimeWindowFailure("malformed", f"{field_name} must be a string HH:MM or HH:MM:SS", operation=operation)
    if not raw or raw != raw.strip() or _has_non_ascii_or_forbidden(raw):
        raise TimeWindowFailure("malformed", f"{field_name} invalid or whitespace-padded: {raw!r}", operation=operation)
    m = _LOCAL_TIME_RX.fullmatch(raw)
    if not m:
        raise TimeWindowFailure("malformed", f"{field_name} must match HH:MM or HH:MM:SS: {raw!r}", operation=operation)
    hh = int(m.group(1))
    mm = int(m.group(2))
    ss = int(m.group(3)) if m.group(3) is not None else 0
    if ss == 60:
        raise TimeWindowFailure("malformed", f"{field_name} leap-second '60' field rejected: {raw!r}", operation=operation)
    if hh == 24 and mm == 0 and ss == 0 and allow_24_00:
        return DAY_SECONDS, "24:00:00"
    if hh > 23 or mm > 59 or ss > 59:
        raise TimeWindowFailure("malformed", f"{field_name} out of range: {raw!r}", operation=operation)
    total = hh * 3600 + mm * 60 + ss
    return total, f"{hh:02d}:{mm:02d}:{ss:02d}"


def _canonical_json_bytes_hash(obj: Any) -> str:
    try:
        canonical = canonical_policy_json(obj)
    except PolicyCompileFailure as exc:
        raise TimeWindowFailure("malformed", exc.reason, operation="time_window") from exc
    return sha256_hex(canonical)


def strict_parse_time_window_json(text: str, *, operation: str = "time_window") -> Any:
    """Strictly parse time-window JSON rejecting duplicate keys, NaN/Inf, and huge numbers."""
    try:
        return strict_parse_policy_json(text, operation=operation)
    except PolicyCompileFailure as exc:
        raise TimeWindowFailure(exc.failure_kind, exc.reason, operation=operation, format="json") from exc


def strict_read_time_window_json(
    path: str | Path,
    *,
    max_bytes: int = MAX_TIME_WINDOW_FILE_BYTES,
    operation: str = "time_window",
) -> Any:
    """Strictly read and parse a bounded UTF-8 time-window JSON file."""
    try:
        return strict_read_policy_json(path, max_bytes=max_bytes, operation=operation)
    except PolicyCompileFailure as exc:
        raise TimeWindowFailure(exc.failure_kind, exc.reason, operation=operation, format="json") from exc


def _check_local_dst_status(utc_dt: datetime, tz: ZoneInfo) -> tuple[str | None, datetime]:
    """Convert UTC instant to local time and check if that wall clock is DST-nonexistent/ambiguous.

    Note: for a UTC-anchored instant we check whether its local wall-clock representation
    is ambiguous (fall-back fold hour — two distinct UTC instants share this local clock).
    For a local naive wall-clock (date, sec_of_day) used when projecting weekly rules we
    detect both spring-forward nonexistent and fall-back ambiguous times.
    """
    local_dt = utc_dt.astimezone(tz)
    naive = local_dt.replace(tzinfo=None)
    dt0 = naive.replace(tzinfo=tz, fold=0)
    dt1 = naive.replace(tzinfo=tz, fold=1)
    if dt0.utcoffset() != dt1.utcoffset():
        return "dst_ambiguous_local_time", local_dt
    return None, local_dt


def _resolve_local_naive_dst(naive: datetime, tz: ZoneInfo) -> tuple[str, datetime | None]:
    """Classify a local wall-clock datetime as 'unique', 'nonexistent', or 'ambiguous'."""
    dt0 = naive.replace(tzinfo=tz, fold=0)
    rt0 = dt0.astimezone(timezone.utc).astimezone(tz)
    if (rt0.year, rt0.month, rt0.day, rt0.hour, rt0.minute, rt0.second, rt0.microsecond) != (
        naive.year,
        naive.month,
        naive.day,
        naive.hour,
        naive.minute,
        naive.second,
        naive.microsecond,
    ):
        return "dst_nonexistent_local_time", None
    dt1 = naive.replace(tzinfo=tz, fold=1)
    if dt0.utcoffset() != dt1.utcoffset():
        return "dst_ambiguous_local_time", None
    return "unique", dt0.astimezone(timezone.utc)


def _coalesce_intervals(intervals: list[tuple[Any, Any]]) -> list[tuple[Any, Any]]:
    """Merge overlapping or touching half-open intervals [start, end)."""
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[Any, Any]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_s, prev_e = merged[-1]
        if start <= prev_e:
            if end > prev_e:
                merged[-1] = (prev_s, end)
        else:
            merged.append((start, end))
    return merged


def _subtract_intervals(base: list[tuple[Any, Any]], cuts: list[tuple[Any, Any]]) -> list[tuple[Any, Any]]:
    """Subtract half-open cut intervals from half-open base intervals."""
    if not base:
        return []
    merged_base = _coalesce_intervals(base)
    if not cuts:
        return merged_base
    merged_cuts = _coalesce_intervals(cuts)
    out: list[tuple[Any, Any]] = []
    for bs, be in merged_base:
        cur = bs
        for cs, ce in merged_cuts:
            if ce <= cur:
                continue
            if cs >= be:
                break
            if cs > cur:
                out.append((cur, cs))
            if ce >= be:
                cur = be
                break
            cur = ce
        if cur < be:
            out.append((cur, be))
    return out


def _validate_window_entry(
    raw: Any,
    *,
    field_name: str,
    operation: str,
) -> dict[str, Any]:
    wm = _require_mapping(raw, field_name=field_name, operation=operation)
    kind = wm.get("kind")
    if not isinstance(kind, str) or kind not in SUPPORTED_WINDOW_KINDS:
        raise TimeWindowFailure(
            "malformed",
            f"{field_name}.kind must be exact lowercase one of {sorted(SUPPORTED_WINDOW_KINDS)}, got {kind!r}",
            operation=operation,
        )
    if kind == "absolute":
        _reject_unknown_keys(wm, _KNOWN_ABS_WINDOW_KEYS, context=field_name, operation=operation)
        for req in ("start", "end"):
            if req not in wm or wm[req] is None:
                raise TimeWindowFailure("malformed", f"{field_name}.{req} is required and cannot be null", operation=operation)
        start_dt, start_str = parse_aware_iso_timestamp(wm["start"], field_name=f"{field_name}.start", operation=operation)
        end_dt, end_str = parse_aware_iso_timestamp(wm["end"], field_name=f"{field_name}.end", operation=operation)
        dur = (end_dt - start_dt).total_seconds()
        if dur <= 0:
            raise TimeWindowFailure(
                "malformed",
                f"{field_name} has zero or negative duration (end must be strictly after start): {start_str} >= {end_str}",
                operation=operation,
            )
        if dur < MIN_WINDOW_DURATION_SECONDS:
            raise TimeWindowFailure(
                "malformed",
                f"{field_name} duration {dur}s below minimum {MIN_WINDOW_DURATION_SECONDS}s",
                operation=operation,
            )
        if dur > MAX_ABSOLUTE_WINDOW_DURATION_SECONDS:
            raise TimeWindowFailure(
                "malformed",
                f"{field_name} duration {dur}s exceeds maximum ceiling {MAX_ABSOLUTE_WINDOW_DURATION_SECONDS}s (31d)",
                operation=operation,
            )
        label = _require_label(wm.get("label", ""), field_name=f"{field_name}.label", allow_empty=True, operation=operation) if "label" in wm and wm["label"] is not None else ""
        if "label" in wm and wm["label"] is None:
            raise TimeWindowFailure("malformed", f"{field_name}.label cannot be null", operation=operation)
        notes = _require_label(wm.get("notes", ""), field_name=f"{field_name}.notes", allow_empty=True, operation=operation) if "notes" in wm and wm["notes"] is not None else ""
        if "notes" in wm and wm["notes"] is None:
            raise TimeWindowFailure("malformed", f"{field_name}.notes cannot be null", operation=operation)
        return {
            "kind": "absolute",
            "start": start_str,
            "end": end_str,
            "label": label,
            "notes": notes,
        }

    # Weekly recurring deterministic window.
    _reject_unknown_keys(wm, _KNOWN_WEEKLY_WINDOW_KEYS, context=field_name, operation=operation)
    for req in ("days", "start_time", "end_time"):
        if req not in wm or wm[req] is None:
            raise TimeWindowFailure("malformed", f"{field_name}.{req} is required and cannot be null", operation=operation)
    raw_days = wm["days"]
    if not isinstance(raw_days, list) or len(raw_days) == 0:
        raise TimeWindowFailure("malformed", f"{field_name}.days must be a non-empty list of weekday tokens", operation=operation)
    seen_days: set[int] = set()
    for d_tok in raw_days:
        if not isinstance(d_tok, str) or d_tok not in _WEEKDAY_TO_INT:
            raise TimeWindowFailure(
                "malformed",
                f"{field_name}.days entry must be exact lowercase one of {list(VALID_WEEKDAYS)}, got {d_tok!r}",
                operation=operation,
            )
        d_int = _WEEKDAY_TO_INT[d_tok]
        if d_int in seen_days:
            raise TimeWindowFailure("conflict", f"Duplicate weekday {d_tok!r} in {field_name}.days rejected", operation=operation)
        seen_days.add(d_int)
    days_sorted = [_INT_TO_WEEKDAY[i] for i in sorted(seen_days)]

    s_sec, s_str = _parse_local_time_seconds(wm["start_time"], field_name=f"{field_name}.start_time", allow_24_00=False, operation=operation)
    e_sec, e_str = _parse_local_time_seconds(wm["end_time"], field_name=f"{field_name}.end_time", allow_24_00=True, operation=operation)
    if e_sec <= s_sec:
        raise TimeWindowFailure(
            "malformed",
            f"{field_name} has zero or negative weekly duration: {s_str} >= {e_str}",
            operation=operation,
        )
    label = _require_label(wm.get("label", ""), field_name=f"{field_name}.label", allow_empty=True, operation=operation) if "label" in wm and wm["label"] is not None else ""
    if "label" in wm and wm["label"] is None:
        raise TimeWindowFailure("malformed", f"{field_name}.label cannot be null", operation=operation)
    notes = _require_label(wm.get("notes", ""), field_name=f"{field_name}.notes", allow_empty=True, operation=operation) if "notes" in wm and wm["notes"] is not None else ""
    if "notes" in wm and wm["notes"] is None:
        raise TimeWindowFailure("malformed", f"{field_name}.notes cannot be null", operation=operation)
    return {
        "kind": "weekly",
        "days": days_sorted,
        "start_time": s_str,
        "end_time": e_str,
        "label": label,
        "notes": notes,
    }


def _check_no_within_list_overlap(
    windows: list[dict[str, Any]],
    *,
    list_name: str,
    operation: str,
) -> None:
    """Reject duplicate or overlapping windows within the same list (authorized or blackout)."""
    abs_iv: list[tuple[datetime, datetime, int]] = []
    week_iv: list[tuple[int, int, int]] = []
    for idx, w in enumerate(windows):
        if w["kind"] == "absolute":
            s_dt, _ = parse_aware_iso_timestamp(w["start"], field_name=f"{list_name}[{idx}].start", operation=operation)
            e_dt, _ = parse_aware_iso_timestamp(w["end"], field_name=f"{list_name}[{idx}].end", operation=operation)
            abs_iv.append((s_dt, e_dt, idx))
        else:
            s_sec, _ = _parse_local_time_seconds(w["start_time"], field_name=f"{list_name}[{idx}].start_time", allow_24_00=False, operation=operation)
            e_sec, _ = _parse_local_time_seconds(w["end_time"], field_name=f"{list_name}[{idx}].end_time", allow_24_00=True, operation=operation)
            for d_tok in w["days"]:
                base = _WEEKDAY_TO_INT[d_tok] * DAY_SECONDS
                week_iv.append((base + s_sec, base + e_sec, idx))

    abs_iv.sort(key=lambda t: (t[0], t[1]))
    for i in range(1, len(abs_iv)):
        ps, pe, pidx = abs_iv[i - 1]
        cs, ce, cidx = abs_iv[i]
        if cs < pe:
            raise TimeWindowFailure(
                "conflict",
                f"Duplicate or overlapping absolute windows in {list_name} (indices {pidx} and {cidx}) rejected",
                operation=operation,
            )

    week_iv.sort(key=lambda t: (t[0], t[1]))
    for i in range(1, len(week_iv)):
        ps, pe, pidx = week_iv[i - 1]
        cs, ce, cidx = week_iv[i]
        if cs < pe:
            raise TimeWindowFailure(
                "conflict",
                f"Duplicate or overlapping weekly windows in {list_name} (indices {pidx} and {cidx}) rejected",
                operation=operation,
            )


def _window_sort_key(w: dict[str, Any]) -> tuple[Any, ...]:
    if w["kind"] == "absolute":
        return ("absolute", w["start"], w["end"], w["label"])
    return ("weekly", tuple(w["days"]), w["start_time"], w["end_time"], w["label"])


def _derive_bound_shape(
    *,
    bound_id: str,
    label: str,
    authorized_windows: list[dict[str, Any]],
    blackout_windows: list[dict[str, Any]],
) -> dict[str, Any]:
    if not authorized_windows:
        return {
            "deny_all": True,
            "blackout_count": len(blackout_windows),
            "authorized_count": 0,
            "unrestricted_by_shape": False,
            "window_shape_posture": "deny_all",
            "label_contradicts_shape": False,
            "shape_warnings": [],
        }

    # Check weekly coverage net of weekly blackouts.
    auth_week: list[tuple[int, int]] = []
    auth_abs: list[tuple[datetime, datetime]] = []
    for w in authorized_windows:
        if w["kind"] == "weekly":
            s_sec, _ = _parse_local_time_seconds(w["start_time"], field_name="start_time", allow_24_00=False, operation="derive_shape")
            e_sec, _ = _parse_local_time_seconds(w["end_time"], field_name="end_time", allow_24_00=True, operation="derive_shape")
            for d_tok in w["days"]:
                base = _WEEKDAY_TO_INT[d_tok] * DAY_SECONDS
                auth_week.append((base + s_sec, base + e_sec))
        else:
            s_dt, _ = parse_aware_iso_timestamp(w["start"], field_name="start", operation="derive_shape")
            e_dt, _ = parse_aware_iso_timestamp(w["end"], field_name="end", operation="derive_shape")
            auth_abs.append((s_dt, e_dt))

    blk_week: list[tuple[int, int]] = []
    blk_abs: list[tuple[datetime, datetime]] = []
    for w in blackout_windows:
        if w["kind"] == "weekly":
            s_sec, _ = _parse_local_time_seconds(w["start_time"], field_name="start_time", allow_24_00=False, operation="derive_shape")
            e_sec, _ = _parse_local_time_seconds(w["end_time"], field_name="end_time", allow_24_00=True, operation="derive_shape")
            for d_tok in w["days"]:
                base = _WEEKDAY_TO_INT[d_tok] * DAY_SECONDS
                blk_week.append((base + s_sec, base + e_sec))
        else:
            s_dt, _ = parse_aware_iso_timestamp(w["start"], field_name="start", operation="derive_shape")
            e_dt, _ = parse_aware_iso_timestamp(w["end"], field_name="end", operation="derive_shape")
            blk_abs.append((s_dt, e_dt))

    net_week = _subtract_intervals(auth_week, blk_week)
    weekly_covered_s = sum(e - s for s, e in net_week)
    weekly_full = weekly_covered_s >= WEEK_TOTAL_SECONDS

    net_abs = _subtract_intervals(auth_abs, blk_abs)
    max_abs_span_s = max(((e - s).total_seconds() for s, e in net_abs), default=0.0)
    abs_unrestricted = max_abs_span_s >= UNRESTRICTED_CONTINUOUS_SECONDS

    unrestricted_by_shape = bool(weekly_full or abs_unrestricted)
    posture = "unrestricted_by_shape" if unrestricted_by_shape else "bounded"
    combined_label = f"{bound_id} {label}"
    shape_warnings: list[str] = []
    if unrestricted_by_shape:
        reason_detail = (
            "weekly_24x7_full_coverage" if weekly_full else f"continuous_absolute_coverage_gte_7d:{int(max_abs_span_s)}s"
        )
        if _RESTRICTIVE_LABEL_RX.search(combined_label):
            shape_warnings.append(
                f"label_contradicts_shape: restrictive label on {bound_id!r} covers 24x7 (unrestricted_by_shape:{reason_detail})"
            )
    return {
        "deny_all": False,
        "blackout_count": len(blackout_windows),
        "authorized_count": len(authorized_windows),
        "unrestricted_by_shape": unrestricted_by_shape,
        "window_shape_posture": posture,
        "label_contradicts_shape": len(shape_warnings) > 0,
        "shape_warnings": shape_warnings,
    }


def _validate_bound_core(raw: Mapping[str, Any], *, operation: str) -> tuple[dict[str, Any], dict[str, Any]]:
    _require_mapping(raw, field_name="time_window_bound", operation=operation)
    if raw.get("schema") != TIME_WINDOW_BOUND_SCHEMA:
        raise TimeWindowFailure(
            "malformed",
            f"time_window_bound.schema must be {TIME_WINDOW_BOUND_SCHEMA!r}, got {raw.get('schema')!r}",
            operation=operation,
        )
    for req in ("bound_id", "timezone", "authorized_windows", "blackout_windows"):
        if req not in raw or raw[req] is None:
            raise TimeWindowFailure(
                "malformed",
                f"time_window_bound.{req} is required and cannot be null",
                operation=operation,
            )

    bound_id = _require_ascii_id(raw["bound_id"], field_name="time_window_bound.bound_id", operation=operation)
    label = _require_label(raw.get("label", ""), field_name="time_window_bound.label", allow_empty=True, operation=operation) if "label" in raw and raw["label"] is not None else ""
    if "label" in raw and raw["label"] is None:
        raise TimeWindowFailure("malformed", "time_window_bound.label cannot be null", operation=operation)
    notes = _require_label(raw.get("notes", ""), field_name="time_window_bound.notes", allow_empty=True, operation=operation) if "notes" in raw and raw["notes"] is not None else ""
    if "notes" in raw and raw["notes"] is None:
        raise TimeWindowFailure("malformed", "time_window_bound.notes cannot be null", operation=operation)

    tz_name = validate_timezone_name(raw["timezone"], field_name="time_window_bound.timezone", operation=operation)

    freshness_bound_s: int | None = None
    if "freshness_bound_seconds" in raw:
        if raw["freshness_bound_seconds"] is None:
            raise TimeWindowFailure("malformed", "time_window_bound.freshness_bound_seconds cannot be null", operation=operation)
        freshness_bound_s = _require_strict_int(
            raw["freshness_bound_seconds"],
            field_name="time_window_bound.freshness_bound_seconds",
            min_value=1,
            max_value=MAX_FRESHNESS_BOUND_SECONDS,
            operation=operation,
        )

    clock_skew_s = 0
    if "clock_skew_seconds" in raw:
        if raw["clock_skew_seconds"] is None:
            raise TimeWindowFailure("malformed", "time_window_bound.clock_skew_seconds cannot be null", operation=operation)
        clock_skew_s = _require_strict_int(
            raw["clock_skew_seconds"],
            field_name="time_window_bound.clock_skew_seconds",
            min_value=0,
            max_value=MAX_CLOCK_SKEW_SECONDS,
            operation=operation,
        )

    raw_auth = raw["authorized_windows"]
    raw_blk = raw["blackout_windows"]
    if not isinstance(raw_auth, list):
        raise TimeWindowFailure("malformed", "authorized_windows must be a list (never string/null)", operation=operation)
    if not isinstance(raw_blk, list):
        raise TimeWindowFailure("malformed", "blackout_windows must be a list (never string/null)", operation=operation)
    if len(raw_auth) > MAX_WINDOWS_PER_LIST:
        raise TimeWindowFailure("malformed", f"authorized_windows exceeds max {MAX_WINDOWS_PER_LIST}", operation=operation)
    if len(raw_blk) > MAX_WINDOWS_PER_LIST:
        raise TimeWindowFailure("malformed", f"blackout_windows exceeds max {MAX_WINDOWS_PER_LIST}", operation=operation)

    auth_windows = [
        _validate_window_entry(w, field_name=f"authorized_windows[{i}]", operation=operation)
        for i, w in enumerate(raw_auth)
    ]
    blk_windows = [
        _validate_window_entry(w, field_name=f"blackout_windows[{i}]", operation=operation)
        for i, w in enumerate(raw_blk)
    ]

    _check_no_within_list_overlap(auth_windows, list_name="authorized_windows", operation=operation)
    _check_no_within_list_overlap(blk_windows, list_name="blackout_windows", operation=operation)

    auth_windows.sort(key=_window_sort_key)
    blk_windows.sort(key=_window_sort_key)

    derived_shape = _derive_bound_shape(
        bound_id=bound_id,
        label=label,
        authorized_windows=auth_windows,
        blackout_windows=blk_windows,
    )

    core: dict[str, Any] = {
        "schema": TIME_WINDOW_BOUND_SCHEMA,
        "bound_id": bound_id,
        "label": label,
        "timezone": tz_name,
        "authorized_windows": auth_windows,
        "blackout_windows": blk_windows,
        "clock_skew_seconds": clock_skew_s,
        "notes": notes,
    }
    if freshness_bound_s is not None:
        core["freshness_bound_seconds"] = freshness_bound_s
    return core, derived_shape


def compile_time_window_bound(
    raw_bound: Mapping[str, Any],
    *,
    operation: str = "compile_time_window_bound",
) -> dict[str, Any]:
    """Validate, canonicalize, analyze shape, and SHA-256 seal a time-window bound."""
    _require_mapping(raw_bound, field_name="time_window_bound", operation=operation)
    _reject_unknown_keys(raw_bound, _KNOWN_BOUND_KEYS, context="time_window_bound", operation=operation)
    core, derived_shape = _validate_bound_core(raw_bound, operation=operation)
    bound_hash = _canonical_json_bytes_hash(core)
    return {
        **core,
        "derived_shape": derived_shape,
        "bound_hash": bound_hash,
        "bound_seal": BOUND_SEAL_PREFIX + bound_hash,
        "absence_claimable": False,
    }


def verify_time_window_bound(
    bound: Mapping[str, Any],
    *,
    expected_bound_hash: str | None = None,
    operation: str = "verify_time_window_bound",
) -> dict[str, Any]:
    """Verify a time-window bound by re-compiling and checking hash, seal, shape, and absence flag."""
    _require_mapping(bound, field_name="time_window_bound", operation=operation)
    is_compiled = any(k in bound for k in ("bound_hash", "bound_seal", "derived_shape", "absence_claimable"))
    if is_compiled:
        _reject_unknown_keys(bound, _KNOWN_COMPILED_BOUND_KEYS, context="compiled_time_window_bound", operation=operation)
        raw_part = {k: v for k, v in bound.items() if k in _KNOWN_BOUND_KEYS}
    else:
        _reject_unknown_keys(bound, _KNOWN_BOUND_KEYS, context="time_window_bound", operation=operation)
        raw_part = dict(bound)

    core, derived_shape = _validate_bound_core(raw_part, operation=operation)
    recomputed_hash = _canonical_json_bytes_hash(core)
    recomputed_seal = BOUND_SEAL_PREFIX + recomputed_hash

    if is_compiled:
        if "bound_hash" in bound:
            decl_h = _require_hex64(bound["bound_hash"], field_name="bound_hash", operation=operation)
            if not hmac.compare_digest(decl_h, recomputed_hash):
                raise TimeWindowFailure(
                    "integrity",
                    f"Time-window bound hash mismatch: declared={decl_h} recomputed={recomputed_hash}",
                    operation=operation,
                    integrity_check="bound_hash",
                )
        if "bound_seal" in bound:
            decl_s = bound["bound_seal"]
            if not isinstance(decl_s, str) or not _TWB_SEAL_RX.fullmatch(decl_s):
                raise TimeWindowFailure("malformed", "bound_seal must be 'twb:<64 hex>'", operation=operation)
            if not hmac.compare_digest(decl_s, recomputed_seal):
                raise TimeWindowFailure(
                    "integrity",
                    "Time-window bound seal mismatch (forged or modified bound)",
                    operation=operation,
                    integrity_check="bound_seal",
                )
        if "absence_claimable" in bound and bound["absence_claimable"] is not False:
            raise TimeWindowFailure(
                "integrity",
                "Time-window bound absence_claimable must strictly be false",
                operation=operation,
                integrity_check="absence_claimable",
            )
        if "derived_shape" in bound and bound["derived_shape"] != derived_shape:
            raise TimeWindowFailure(
                "integrity",
                "Time-window bound derived_shape does not match recomputed window shape",
                operation=operation,
                integrity_check="derived_shape",
            )

    if expected_bound_hash is not None:
        exp_h = _require_hex64(expected_bound_hash, field_name="expected_bound_hash", operation=operation)
        if not hmac.compare_digest(recomputed_hash, exp_h):
            raise TimeWindowFailure(
                "integrity",
                f"Time-window bound hash {recomputed_hash} does not match expected {exp_h} (bound drift/edit rejected)",
                operation=operation,
                integrity_check="expected_bound_hash",
            )

    return {
        **core,
        "derived_shape": derived_shape,
        "bound_hash": recomputed_hash,
        "bound_seal": recomputed_seal,
        "absence_claimable": False,
    }


def _match_windows_at_instant(
    utc_dt: datetime,
    windows: list[dict[str, Any]],
    *,
    tz: ZoneInfo,
    skew_s: int,
    is_blackout: bool,
) -> tuple[bool, str | None, str | None]:
    """Return (matched, label, dst_error) at utc_dt under half-open [start, end) + conservative skew.

    Conservative skew semantics:
    - Authorized shrinks: [start + skew, end - skew) (never widens authorized).
    - Blackout expands: [start - skew, end + skew) (never shrinks blackout).
    """
    skew_td = timedelta(seconds=skew_s)
    local_dst_err, local_dt = _check_local_dst_status(utc_dt, tz)
    sec_of_day = local_dt.hour * 3600 + local_dt.minute * 60 + local_dt.second + local_dt.microsecond / 1_000_000.0
    wd = local_dt.weekday()

    has_weekly = any(w["kind"] == "weekly" for w in windows)
    if has_weekly and local_dst_err is not None:
        return False, None, local_dst_err

    for w in windows:
        if w["kind"] == "absolute":
            s_dt, _ = parse_aware_iso_timestamp(w["start"], field_name="start", operation="evaluate_time_window")
            e_dt, _ = parse_aware_iso_timestamp(w["end"], field_name="end", operation="evaluate_time_window")
            if is_blackout:
                eff_s, eff_e = s_dt - skew_td, e_dt + skew_td
            else:
                eff_s, eff_e = s_dt + skew_td, e_dt - skew_td
            if eff_s < eff_e and eff_s <= utc_dt < eff_e:
                return True, w["label"] or None, None
        else:
            if _INT_TO_WEEKDAY[wd] not in w["days"]:
                continue
            s_sec, _ = _parse_local_time_seconds(w["start_time"], field_name="start_time", allow_24_00=False, operation="evaluate_time_window")
            e_sec, _ = _parse_local_time_seconds(w["end_time"], field_name="end_time", allow_24_00=True, operation="evaluate_time_window")
            # Detect DST nonexistent/ambiguous local wall-clock boundaries on this day.
            local_day = local_dt.date()
            naive_s = datetime(local_day.year, local_day.month, local_day.day) + timedelta(seconds=s_sec)
            s_dst_status, _ = _resolve_local_naive_dst(naive_s, tz)
            if s_dst_status != "unique":
                return False, None, s_dst_status
            if e_sec < DAY_SECONDS:
                naive_e = datetime(local_day.year, local_day.month, local_day.day) + timedelta(seconds=e_sec)
                e_dst_status, _ = _resolve_local_naive_dst(naive_e, tz)
                if e_dst_status != "unique":
                    return False, None, e_dst_status
            if is_blackout:
                eff_s_sec, eff_e_sec = float(s_sec - skew_s), float(e_sec + skew_s)
            else:
                eff_s_sec, eff_e_sec = float(s_sec + skew_s), float(e_sec - skew_s)
            if eff_s_sec < eff_e_sec and eff_s_sec <= sec_of_day < eff_e_sec:
                return True, w["label"] or None, None
    return False, None, None


def _compute_next_resume_at(
    utc_dt: datetime,
    compiled: dict[str, Any],
    *,
    tz: ZoneInfo,
) -> tuple[str | None, str]:
    """Derive earliest instant strictly after utc_dt that is inside authorized and outside blackout."""
    skew_s = int(compiled["clock_skew_seconds"])
    skew_td = timedelta(seconds=skew_s)
    auth_windows = compiled["authorized_windows"]
    blk_windows = compiled["blackout_windows"]
    if not auth_windows:
        return None, "none_in_window"

    candidates: list[datetime] = []

    # Candidate starts from absolute authorized windows and absolute blackout ends.
    for w in auth_windows:
        if w["kind"] == "absolute":
            s_dt, _ = parse_aware_iso_timestamp(w["start"], field_name="start", operation="resume_at")
            eff_s = s_dt + skew_td
            if eff_s > utc_dt:
                candidates.append(eff_s)
    for w in blk_windows:
        if w["kind"] == "absolute":
            e_dt, _ = parse_aware_iso_timestamp(w["end"], field_name="end", operation="resume_at")
            eff_e = e_dt + skew_td
            if eff_e > utc_dt:
                candidates.append(eff_e)

    # Candidate starts/exits from weekly rules over deterministic lookahead horizon.
    base_local_date: date = utc_dt.astimezone(tz).date()
    for offset_days in range(0, MAX_WEEKLY_LOOKAHEAD_DAYS + 1):
        d = base_local_date + timedelta(days=offset_days)
        wd_tok = _INT_TO_WEEKDAY[d.weekday()]
        for w in auth_windows:
            if w["kind"] == "weekly" and wd_tok in w["days"]:
                s_sec, _ = _parse_local_time_seconds(w["start_time"], field_name="start_time", allow_24_00=False, operation="resume_at")
                naive_s = datetime(d.year, d.month, d.day) + timedelta(seconds=s_sec + skew_s)
                if naive_s.date() == d:
                    status, res_utc = _resolve_local_naive_dst(naive_s, tz)
                    if status == "unique" and res_utc is not None and res_utc > utc_dt:
                        candidates.append(res_utc)
        for w in blk_windows:
            if w["kind"] == "weekly" and wd_tok in w["days"]:
                e_sec, _ = _parse_local_time_seconds(w["end_time"], field_name="end_time", allow_24_00=True, operation="resume_at")
                naive_e = datetime(d.year, d.month, d.day) + timedelta(seconds=e_sec + skew_s)
                status, res_utc = _resolve_local_naive_dst(naive_e, tz)
                if status == "unique" and res_utc is not None and res_utc > utc_dt:
                    candidates.append(res_utc)

    for cand in sorted(set(candidates)):
        in_blk, _, blk_dst = _match_windows_at_instant(cand, blk_windows, tz=tz, skew_s=skew_s, is_blackout=True)
        if blk_dst is not None or in_blk:
            continue
        in_auth, _, auth_dst = _match_windows_at_instant(cand, auth_windows, tz=tz, skew_s=skew_s, is_blackout=False)
        if auth_dst is None and in_auth:
            return _format_utc(cand), "derived"

    return None, "unknown"


def _seal_decision(core: dict[str, Any]) -> dict[str, Any]:
    dec_hash = _canonical_json_bytes_hash(core)
    return {
        **core,
        "decision_hash": dec_hash,
        "decision_seal": DECISION_SEAL_PREFIX + dec_hash,
    }


def _seal_pause_state(core: dict[str, Any]) -> dict[str, Any]:
    ps_hash = _canonical_json_bytes_hash(core)
    return {
        **core,
        "pause_state_hash": ps_hash,
        "pause_state_seal": PAUSE_STATE_SEAL_PREFIX + ps_hash,
    }


def evaluate_time_window(
    surface_id: str,
    bound: Mapping[str, Any] | None,
    *,
    as_of: Any,
    check_options: Mapping[str, Any] | None = None,
    operation: str = "evaluate_time_window",
) -> dict[str, Any]:
    """Evaluate a time-window bound at an explicit timezone-aware instant ``as_of``.

    Verdict is strictly derived, never supplied:
    - ``inside_authorized``: proceed (still ``absence_claimable: false``).
    - ``outside_authorized``: pause with derived ``resume_at``.
    - ``blackout``: pause with derived ``resume_at`` (blackout overrides authorized).
    - ``unknown``: pause/refuse (no bound declared, DST ambiguous/nonexistent, or stale/future ``as_of``).
    """
    surf = _require_ascii_id(surface_id, field_name="surface_id", operation=operation)
    if as_of is None:
        raise TimeWindowFailure("malformed", "as_of is required and cannot be null (no hidden wall-clock fallback)", operation=operation)
    as_of_dt, as_of_str = parse_aware_iso_timestamp(as_of, field_name="as_of", operation=operation)

    capability_id: str | None = None
    ref_now_dt: datetime | None = None
    expected_bound_hash: str | None = None
    if check_options is not None:
        opts = _require_mapping(check_options, field_name="check_options", operation=operation)
        _reject_unknown_keys(opts, _KNOWN_CHECK_OPTIONS_KEYS, context="check_options", operation=operation)
        if "capability_id" in opts:
            if opts["capability_id"] is None:
                raise TimeWindowFailure("malformed", "check_options.capability_id cannot be null", operation=operation)
            capability_id = _require_ascii_id(opts["capability_id"], field_name="check_options.capability_id", operation=operation)
        if "reference_now_utc" in opts:
            if opts["reference_now_utc"] is None:
                raise TimeWindowFailure("malformed", "check_options.reference_now_utc cannot be null", operation=operation)
            ref_now_dt, _ = parse_aware_iso_timestamp(opts["reference_now_utc"], field_name="check_options.reference_now_utc", operation=operation)
        if "expected_bound_hash" in opts:
            if opts["expected_bound_hash"] is None:
                raise TimeWindowFailure("malformed", "check_options.expected_bound_hash cannot be null", operation=operation)
            expected_bound_hash = _require_hex64(opts["expected_bound_hash"], field_name="check_options.expected_bound_hash", operation=operation)

    if bound is None:
        core_unknown: dict[str, Any] = {
            "schema": TIME_WINDOW_DECISION_SCHEMA,
            "surface_id": surf,
            "capability_id": capability_id,
            "bound_id": None,
            "bound_hash": None,
            "bound_seal": None,
            "as_of_utc": as_of_str,
            "timezone": None,
            "verdict": "unknown",
            "action": "pause",
            "proceed": False,
            "paused": False,
            "resume_at": None,
            "resume_at_status": "unknown",
            "window_shape_posture": "unknown",
            "unrestricted_by_shape": False,
            "label_contradicts_shape": False,
            "shape_warnings": [],
            "matched_window_label": None,
            "reasons": ["no_time_window_bound_declared"],
            "absence_claimable": False,
        }
        return _seal_decision(core_unknown)

    compiled = verify_time_window_bound(bound, expected_bound_hash=expected_bound_hash, operation=operation)
    shape = compiled["derived_shape"]
    tz = ZoneInfo(compiled["timezone"])
    skew_s = int(compiled["clock_skew_seconds"])

    reasons: list[str] = []
    if shape["unrestricted_by_shape"]:
        reasons.append("unrestricted_by_shape")
    if shape["label_contradicts_shape"]:
        reasons.append("label_contradicts_shape")

    # Freshness check if declared on the bound.
    fresh_s = compiled.get("freshness_bound_seconds")
    if fresh_s is not None:
        if ref_now_dt is None:
            core_nf = {
                "schema": TIME_WINDOW_DECISION_SCHEMA,
                "surface_id": surf,
                "capability_id": capability_id,
                "bound_id": compiled["bound_id"],
                "bound_hash": compiled["bound_hash"],
                "bound_seal": compiled["bound_seal"],
                "as_of_utc": as_of_str,
                "timezone": compiled["timezone"],
                "verdict": "unknown",
                "action": "pause",
                "proceed": False,
                "paused": True,
                "resume_at": None,
                "resume_at_status": "unknown",
                "window_shape_posture": shape["window_shape_posture"],
                "unrestricted_by_shape": shape["unrestricted_by_shape"],
                "label_contradicts_shape": shape["label_contradicts_shape"],
                "shape_warnings": list(shape["shape_warnings"]),
                "matched_window_label": None,
                "reasons": sorted(set(reasons + ["missing_reference_now_utc_for_freshness"])),
                "absence_claimable": False,
            }
            return _seal_decision(core_nf)
        delta_s = (ref_now_dt - as_of_dt).total_seconds()
        if delta_s > fresh_s:
            core_st = {
                "schema": TIME_WINDOW_DECISION_SCHEMA,
                "surface_id": surf,
                "capability_id": capability_id,
                "bound_id": compiled["bound_id"],
                "bound_hash": compiled["bound_hash"],
                "bound_seal": compiled["bound_seal"],
                "as_of_utc": as_of_str,
                "timezone": compiled["timezone"],
                "verdict": "unknown",
                "action": "pause",
                "proceed": False,
                "paused": True,
                "resume_at": None,
                "resume_at_status": "unknown",
                "window_shape_posture": shape["window_shape_posture"],
                "unrestricted_by_shape": shape["unrestricted_by_shape"],
                "label_contradicts_shape": shape["label_contradicts_shape"],
                "shape_warnings": list(shape["shape_warnings"]),
                "matched_window_label": None,
                "reasons": sorted(set(reasons + ["stale_as_of_timestamp"])),
                "absence_claimable": False,
            }
            return _seal_decision(core_st)
        if delta_s < -skew_s:
            core_fut = {
                "schema": TIME_WINDOW_DECISION_SCHEMA,
                "surface_id": surf,
                "capability_id": capability_id,
                "bound_id": compiled["bound_id"],
                "bound_hash": compiled["bound_hash"],
                "bound_seal": compiled["bound_seal"],
                "as_of_utc": as_of_str,
                "timezone": compiled["timezone"],
                "verdict": "unknown",
                "action": "pause",
                "proceed": False,
                "paused": True,
                "resume_at": None,
                "resume_at_status": "unknown",
                "window_shape_posture": shape["window_shape_posture"],
                "unrestricted_by_shape": shape["unrestricted_by_shape"],
                "label_contradicts_shape": shape["label_contradicts_shape"],
                "shape_warnings": list(shape["shape_warnings"]),
                "matched_window_label": None,
                "reasons": sorted(set(reasons + ["future_as_of_timestamp"])),
                "absence_claimable": False,
            }
            return _seal_decision(core_fut)

    # Check blackout FIRST (blackout ALWAYS overrides authorized).
    in_blk, blk_label, blk_dst_err = _match_windows_at_instant(
        as_of_dt,
        compiled["blackout_windows"],
        tz=tz,
        skew_s=skew_s,
        is_blackout=True,
    )
    if blk_dst_err is not None:
        return _seal_decision({
            "schema": TIME_WINDOW_DECISION_SCHEMA,
            "surface_id": surf,
            "capability_id": capability_id,
            "bound_id": compiled["bound_id"],
            "bound_hash": compiled["bound_hash"],
            "bound_seal": compiled["bound_seal"],
            "as_of_utc": as_of_str,
            "timezone": compiled["timezone"],
            "verdict": "unknown",
            "action": "pause",
            "proceed": False,
            "paused": True,
            "resume_at": None,
            "resume_at_status": "unknown",
            "window_shape_posture": shape["window_shape_posture"],
            "unrestricted_by_shape": shape["unrestricted_by_shape"],
            "label_contradicts_shape": shape["label_contradicts_shape"],
            "shape_warnings": list(shape["shape_warnings"]),
            "matched_window_label": None,
            "reasons": sorted(set(reasons + [blk_dst_err])),
            "absence_claimable": False,
        })

    if in_blk:
        resume_at, resume_status = _compute_next_resume_at(as_of_dt, compiled, tz=tz)
        blk_reasons = ["blackout_window_active"]
        if blk_label:
            blk_reasons.append(f"blackout_label:{blk_label}")
        return _seal_decision({
            "schema": TIME_WINDOW_DECISION_SCHEMA,
            "surface_id": surf,
            "capability_id": capability_id,
            "bound_id": compiled["bound_id"],
            "bound_hash": compiled["bound_hash"],
            "bound_seal": compiled["bound_seal"],
            "as_of_utc": as_of_str,
            "timezone": compiled["timezone"],
            "verdict": "blackout",
            "action": "pause",
            "proceed": False,
            "paused": True,
            "resume_at": resume_at,
            "resume_at_status": resume_status,
            "window_shape_posture": shape["window_shape_posture"],
            "unrestricted_by_shape": shape["unrestricted_by_shape"],
            "label_contradicts_shape": shape["label_contradicts_shape"],
            "shape_warnings": list(shape["shape_warnings"]),
            "matched_window_label": blk_label,
            "reasons": sorted(set(reasons + blk_reasons)),
            "absence_claimable": False,
        })

    in_auth, auth_label, auth_dst_err = _match_windows_at_instant(
        as_of_dt,
        compiled["authorized_windows"],
        tz=tz,
        skew_s=skew_s,
        is_blackout=False,
    )
    if auth_dst_err is not None:
        return _seal_decision({
            "schema": TIME_WINDOW_DECISION_SCHEMA,
            "surface_id": surf,
            "capability_id": capability_id,
            "bound_id": compiled["bound_id"],
            "bound_hash": compiled["bound_hash"],
            "bound_seal": compiled["bound_seal"],
            "as_of_utc": as_of_str,
            "timezone": compiled["timezone"],
            "verdict": "unknown",
            "action": "pause",
            "proceed": False,
            "paused": True,
            "resume_at": None,
            "resume_at_status": "unknown",
            "window_shape_posture": shape["window_shape_posture"],
            "unrestricted_by_shape": shape["unrestricted_by_shape"],
            "label_contradicts_shape": shape["label_contradicts_shape"],
            "shape_warnings": list(shape["shape_warnings"]),
            "matched_window_label": None,
            "reasons": sorted(set(reasons + [auth_dst_err])),
            "absence_claimable": False,
        })

    if in_auth:
        return _seal_decision({
            "schema": TIME_WINDOW_DECISION_SCHEMA,
            "surface_id": surf,
            "capability_id": capability_id,
            "bound_id": compiled["bound_id"],
            "bound_hash": compiled["bound_hash"],
            "bound_seal": compiled["bound_seal"],
            "as_of_utc": as_of_str,
            "timezone": compiled["timezone"],
            "verdict": "inside_authorized",
            "action": "proceed",
            "proceed": True,
            "paused": False,
            "resume_at": None,
            "resume_at_status": "not_paused",
            "window_shape_posture": shape["window_shape_posture"],
            "unrestricted_by_shape": shape["unrestricted_by_shape"],
            "label_contradicts_shape": shape["label_contradicts_shape"],
            "shape_warnings": list(shape["shape_warnings"]),
            "matched_window_label": auth_label,
            "reasons": sorted(set(reasons + ["inside_authorized_window"])),
            "absence_claimable": False,
        })

    resume_at, resume_status = _compute_next_resume_at(as_of_dt, compiled, tz=tz)
    out_reasons = ["empty_authorized_deny_all"] if shape["deny_all"] else ["outside_authorized_window"]
    return _seal_decision({
        "schema": TIME_WINDOW_DECISION_SCHEMA,
        "surface_id": surf,
        "capability_id": capability_id,
        "bound_id": compiled["bound_id"],
        "bound_hash": compiled["bound_hash"],
        "bound_seal": compiled["bound_seal"],
        "as_of_utc": as_of_str,
        "timezone": compiled["timezone"],
        "verdict": "outside_authorized",
        "action": "pause",
        "proceed": False,
        "paused": True,
        "resume_at": resume_at,
        "resume_at_status": resume_status,
        "window_shape_posture": shape["window_shape_posture"],
        "unrestricted_by_shape": shape["unrestricted_by_shape"],
        "label_contradicts_shape": shape["label_contradicts_shape"],
        "shape_warnings": list(shape["shape_warnings"]),
        "matched_window_label": None,
        "reasons": sorted(set(reasons + out_reasons)),
        "absence_claimable": False,
    })


def verify_time_window_decision(
    decision: Mapping[str, Any],
    *,
    bound: Mapping[str, Any] | None,
    surface_id: str,
    as_of: Any,
    check_options: Mapping[str, Any] | None = None,
    operation: str = "verify_time_window_decision",
) -> dict[str, Any]:
    """Re-derive a decision from bound + surface_id + as_of and reject any discrepancy."""
    _require_mapping(decision, field_name="decision", operation=operation)
    _reject_unknown_keys(decision, _KNOWN_DECISION_KEYS, context="time_window_decision", operation=operation)
    if decision.get("schema") != TIME_WINDOW_DECISION_SCHEMA:
        raise TimeWindowFailure(
            "malformed",
            f"decision.schema must be {TIME_WINDOW_DECISION_SCHEMA!r}",
            operation=operation,
        )
    expected = evaluate_time_window(
        surface_id,
        bound,
        as_of=as_of,
        check_options=check_options,
        operation=operation,
    )
    for key in sorted(_KNOWN_DECISION_KEYS):
        if key not in decision or decision[key] != expected[key]:
            raise TimeWindowFailure(
                "integrity",
                f"Time-window decision field {key!r} disagrees with re-derived decision (forged, re-sealed, or replayed decision rejected)",
                operation=operation,
                integrity_check=f"decision.{key}",
            )
    return expected


def create_pause_state(
    run_id: str,
    surface_id: str,
    bound: Mapping[str, Any] | None,
    decision: Mapping[str, Any],
    *,
    capability_id: str | None = None,
    check_options: Mapping[str, Any] | None = None,
    operation: str = "create_pause_state",
) -> dict[str, Any]:
    """Create a sealed ``twp:`` pause record from a verified non-proceeding window decision."""
    rid = _require_ascii_id(run_id, field_name="run_id", operation=operation)
    surf = _require_ascii_id(surface_id, field_name="surface_id", operation=operation)
    opts = dict(check_options or {})
    if capability_id is not None:
        cap = _require_ascii_id(capability_id, field_name="capability_id", operation=operation)
        opts["capability_id"] = cap
    else:
        cap = opts.get("capability_id")
    as_of_raw = decision.get("as_of_utc") if isinstance(decision, Mapping) else None
    verified = verify_time_window_decision(
        decision,
        bound=bound,
        surface_id=surf,
        as_of=as_of_raw,
        check_options=opts if opts else None,
        operation=operation,
    )
    if verified["verdict"] == "inside_authorized" or verified["proceed"] is True:
        raise TimeWindowFailure(
            "conflict",
            "Cannot create pause state from an 'inside_authorized' proceeding decision",
            operation=operation,
        )
    core: dict[str, Any] = {
        "schema": TIME_WINDOW_PAUSE_STATE_SCHEMA,
        "run_id": rid,
        "surface_id": surf,
        "capability_id": cap,
        "bound_id": verified["bound_id"],
        "bound_hash": verified["bound_hash"],
        "paused_at_utc": verified["as_of_utc"],
        "pause_verdict": verified["verdict"],
        "resume_at": verified["resume_at"],
        "resume_at_status": verified["resume_at_status"],
        "pause_decision_hash": verified["decision_hash"],
        "pause_decision_seal": verified["decision_seal"],
        "state": "paused",
        "complete": False,
        "absence_claimable": False,
    }
    return _seal_pause_state(core)


def evaluate_resume_from_pause(
    pause_state: Mapping[str, Any],
    *,
    bound: Mapping[str, Any] | None,
    surface_id: str,
    resume_as_of: Any,
    capability_id: str | None = None,
    check_options: Mapping[str, Any] | None = None,
    operation: str = "evaluate_resume_from_pause",
) -> dict[str, Any]:
    """Verify a pause state and re-evaluate the live bound at ``resume_as_of``.

    Never trusts the earlier decision or a forged earlier ``resume_at``; rejects cross-surface,
    cross-capability, and post-pause bound-edit hash mismatches fail-closed.
    """
    _require_mapping(pause_state, field_name="pause_state", operation=operation)
    _reject_unknown_keys(pause_state, _KNOWN_PAUSE_STATE_KEYS, context="pause_state", operation=operation)
    if pause_state.get("schema") != TIME_WINDOW_PAUSE_STATE_SCHEMA:
        raise TimeWindowFailure("malformed", f"pause_state.schema must be {TIME_WINDOW_PAUSE_STATE_SCHEMA!r}", operation=operation)
    if pause_state.get("state") != "paused":
        raise TimeWindowFailure("integrity", f"pause_state.state must be 'paused', got {pause_state.get('state')!r}", operation=operation, integrity_check="pause_state.state")
    if pause_state.get("complete") is not False:
        raise TimeWindowFailure("integrity", "Paused run cannot claim complete=true", operation=operation, integrity_check="pause_state.complete")
    if pause_state.get("absence_claimable") is not False:
        raise TimeWindowFailure("integrity", "pause_state.absence_claimable must strictly be false", operation=operation, integrity_check="pause_state.absence_claimable")

    decl_hash = _require_hex64(pause_state.get("pause_state_hash"), field_name="pause_state.pause_state_hash", operation=operation)
    decl_seal = pause_state.get("pause_state_seal")
    if not isinstance(decl_seal, str) or not _TWP_SEAL_RX.fullmatch(decl_seal):
        raise TimeWindowFailure("malformed", "pause_state_seal must be 'twp:<64 hex>'", operation=operation)
    body = {k: v for k, v in pause_state.items() if k not in ("pause_state_hash", "pause_state_seal")}
    recomp_hash = _canonical_json_bytes_hash(body)
    if not hmac.compare_digest(decl_hash, recomp_hash) or not hmac.compare_digest(decl_seal, PAUSE_STATE_SEAL_PREFIX + recomp_hash):
        raise TimeWindowFailure("integrity", "pause_state seal mismatch (tampered pause record)", operation=operation, integrity_check="pause_state_seal")

    surf = _require_ascii_id(surface_id, field_name="surface_id", operation=operation)
    if pause_state["surface_id"] != surf:
        raise TimeWindowFailure(
            "integrity",
            f"Pause state surface_id {pause_state['surface_id']!r} does not match {surf!r} (cross-surface swap rejected)",
            operation=operation,
            integrity_check="pause_state.surface_id",
        )
    if capability_id is not None:
        cap = _require_ascii_id(capability_id, field_name="capability_id", operation=operation)
        if pause_state.get("capability_id") != cap:
            raise TimeWindowFailure(
                "integrity",
                f"Pause state capability_id {pause_state.get('capability_id')!r} does not match {cap!r} (cross-capability swap rejected)",
                operation=operation,
                integrity_check="pause_state.capability_id",
            )

    if bound is None:
        raise TimeWindowFailure(
            "integrity",
            "Cannot resume: no time-window bound supplied for live re-check",
            operation=operation,
            integrity_check="pause_state.bound_missing",
        )
    compiled = verify_time_window_bound(
        bound,
        expected_bound_hash=pause_state.get("bound_hash"),
        operation=operation,
    )

    paused_dt, paused_str = parse_aware_iso_timestamp(pause_state["paused_at_utc"], field_name="pause_state.paused_at_utc", operation=operation)
    resume_dt, resume_str = parse_aware_iso_timestamp(resume_as_of, field_name="resume_as_of", operation=operation)
    if resume_dt < paused_dt:
        raise TimeWindowFailure(
            "integrity",
            f"resume_as_of ({resume_str}) precedes paused_at_utc ({paused_str})",
            operation=operation,
            integrity_check="resume_before_pause",
        )

    opts = dict(check_options or {})
    if pause_state.get("capability_id") is not None:
        opts["capability_id"] = pause_state["capability_id"]

    # Re-derive the pause decision at paused_at_utc to catch forged earlier resume_at.
    orig_dec = evaluate_time_window(surf, compiled, as_of=paused_str, check_options=opts if opts else None, operation=operation)
    if pause_state.get("resume_at") != orig_dec["resume_at"] or pause_state.get("pause_verdict") != orig_dec["verdict"]:
        raise TimeWindowFailure(
            "integrity",
            "pause_state resume_at/verdict disagrees with re-derived value at paused_at_utc (forged resume_at rejected)",
            operation=operation,
            integrity_check="pause_state.resume_at",
        )

    # Reject resume strictly before derived resume_at.
    if orig_dec["resume_at"] is not None:
        min_resume_dt, _ = parse_aware_iso_timestamp(orig_dec["resume_at"], field_name="derived_resume_at", operation=operation)
        if resume_dt < min_resume_dt:
            return {
                "run_id": pause_state["run_id"],
                "surface_id": surf,
                "capability_id": pause_state.get("capability_id"),
                "resumed": False,
                "state": "paused",
                "resume_as_of_utc": resume_str,
                "resume_at": orig_dec["resume_at"],
                "decision": evaluate_time_window(surf, compiled, as_of=resume_str, check_options=opts if opts else None, operation=operation),
                "reasons": ["resume_before_resume_at"],
                "complete": False,
                "absence_claimable": False,
            }

    live_dec = evaluate_time_window(surf, compiled, as_of=resume_str, check_options=opts if opts else None, operation=operation)
    if live_dec["verdict"] == "inside_authorized" and live_dec["proceed"] is True:
        return {
            "run_id": pause_state["run_id"],
            "surface_id": surf,
            "capability_id": pause_state.get("capability_id"),
            "resumed": True,
            "state": "resumed",
            "resume_as_of_utc": resume_str,
            "resume_at": orig_dec["resume_at"],
            "decision": live_dec,
            "reasons": ["resumed_inside_authorized_window"],
            "complete": False,
            "absence_claimable": False,
        }

    return {
        "run_id": pause_state["run_id"],
        "surface_id": surf,
        "capability_id": pause_state.get("capability_id"),
        "resumed": False,
        "state": "paused",
        "resume_as_of_utc": resume_str,
        "resume_at": live_dec["resume_at"],
        "decision": live_dec,
        "reasons": list(live_dec["reasons"]),
        "complete": False,
        "absence_claimable": False,
    }


def audit_fleet_time_windows(
    repo_root: str | Path,
    *,
    bounded_surface_ids: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Enumerate all fleet surfaces dynamically with derived time-bounded vs unknown counts."""
    root = Path(repo_root)
    bounded = set(bounded_surface_ids or ())

    all_governed_surfaces = sorted(WIRED_TIME_WINDOW_SURFACES | set(UNWIRED_TIME_WINDOW_SURFACES))
    recipes_dir = root / "recipes"
    recipe_ids: list[str] = []
    if recipes_dir.is_dir():
        for rf in sorted(recipes_dir.glob("*.json")):
            if not rf.is_symlink():
                recipe_ids.append(rf.stem)

    surface_entries = [
        {
            "id": sid,
            "kind": "surface",
            "wired": sid in WIRED_TIME_WINDOW_SURFACES,
            "time_window_status": "time_bounded" if sid in bounded else "unknown",
            "absence_claimable": False,
        }
        for sid in all_governed_surfaces
    ]
    recipe_entries = [
        {
            "id": rid,
            "kind": "recipe",
            "wired": False,
            "time_window_status": "time_bounded" if rid in bounded else "unknown",
            "absence_claimable": False,
        }
        for rid in recipe_ids
    ]
    all_entries = surface_entries + recipe_entries
    bounded_count = sum(1 for e in all_entries if e["time_window_status"] == "time_bounded")
    unknown_count = sum(1 for e in all_entries if e["time_window_status"] == "unknown")

    return {
        "surface_count": len(surface_entries),
        "recipe_count": len(recipe_entries),
        "total_count": len(all_entries),
        "wired_surface_count": len(WIRED_TIME_WINDOW_SURFACES),
        "unwired_surface_count": len(UNWIRED_TIME_WINDOW_SURFACES),
        "time_bounded_count": bounded_count,
        "unknown_count": unknown_count,
        "all_surfaces_time_bounded": unknown_count == 0 and len(all_entries) > 0,
        "all_time_bounded_claim_blocked": unknown_count > 0 or len(all_entries) == 0,
        "absence_claimable": False,
        "surfaces_unknown": [e["id"] for e in surface_entries if e["time_window_status"] == "unknown"],
        "recipes_unknown": [e["id"] for e in recipe_entries if e["time_window_status"] == "unknown"],
        "entries": all_entries,
    }


def check_fleet_all_time_bounded_claim(fleet_audit: Mapping[str, Any]) -> None:
    """Block any fleet-level 'all surfaces time-bounded' claim while any surface reads unknown."""
    unknown_count = fleet_audit.get("unknown_count")
    if not isinstance(unknown_count, int) or isinstance(unknown_count, bool) or unknown_count > 0 or fleet_audit.get("total_count", 0) == 0:
        raise TimeWindowFailure(
            "integrity",
            f"Fleet-level 'all surfaces time-bounded' claim blocked: {unknown_count} surface/recipe entries read unknown",
            operation="check_fleet_all_time_bounded_claim",
            integrity_check="fleet_all_time_bounded",
        )


def evaluate_time_window_manifest(
    manifest: Mapping[str, Any],
    *,
    now_utc: str | None = None,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a time-window manifest (including mid-run step crossings) and emit a sealed report."""
    op = "evaluate_time_window_manifest"
    _require_mapping(manifest, field_name="manifest", operation=op)
    _reject_unknown_keys(manifest, _KNOWN_MANIFEST_KEYS, context="time_window_manifest", operation=op)
    if manifest.get("schema") != TIME_WINDOW_MANIFEST_SCHEMA:
        raise TimeWindowFailure("malformed", f"manifest.schema must be {TIME_WINDOW_MANIFEST_SCHEMA!r}", operation=op)

    case_id = _require_ascii_id(manifest["case_id"], field_name="manifest.case_id", operation=op)
    auth_now = now_utc if now_utc is not None else manifest.get("as_of_utc")
    if auth_now is None:
        raise TimeWindowFailure("malformed", "manifest requires explicit as_of_utc (no hidden wall-clock fallback)", operation=op)
    _, auth_now_str = parse_aware_iso_timestamp(auth_now, field_name="as_of_utc", operation=op)

    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise TimeWindowFailure("malformed", "manifest.cases must be a non-empty list", operation=op)

    case_results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    bounded_ids: set[str] = set()
    counts = {
        "case_count": 0,
        "inside_authorized_count": 0,
        "outside_authorized_count": 0,
        "blackout_count": 0,
        "unknown_count": 0,
        "paused_count": 0,
        "unrestricted_by_shape_count": 0,
    }

    for idx, rc in enumerate(raw_cases):
        cm = _require_mapping(rc, field_name=f"manifest.cases[{idx}]", operation=op)
        _reject_unknown_keys(cm, _KNOWN_MANIFEST_CASE_KEYS, context=f"manifest.cases[{idx}]", operation=op)
        cid = _require_ascii_id(cm["case_id"], field_name=f"manifest.cases[{idx}].case_id", operation=op)
        if cid in seen_ids:
            raise TimeWindowFailure("conflict", f"Duplicate manifest case_id {cid!r}", operation=op)
        seen_ids.add(cid)

        surf_id = _require_ascii_id(cm["surface_id"], field_name=f"manifest.cases[{idx}].surface_id", operation=op)
        cap_id = _require_ascii_id(cm["capability_id"], field_name=f"manifest.cases[{idx}].capability_id", operation=op) if "capability_id" in cm and cm["capability_id"] is not None else None
        desc = _require_label(cm.get("description", ""), field_name=f"manifest.cases[{idx}].description", allow_empty=True, operation=op)
        bound_raw = cm.get("bound")
        require_window = cm.get("require_window", True)
        if not isinstance(require_window, bool):
            raise TimeWindowFailure("malformed", f"manifest.cases[{idx}].require_window must be a strict bool", operation=op)
        as_of = cm.get("as_of")
        if as_of is None:
            raise TimeWindowFailure("malformed", f"manifest.cases[{idx}].as_of is required", operation=op)

        opts = dict(cm.get("check_options") or {})
        if cap_id is not None:
            opts["capability_id"] = cap_id
        dec = evaluate_time_window(surf_id, bound_raw, as_of=as_of, check_options=opts if opts else None, operation=op)
        if bound_raw is not None:
            bounded_ids.add(surf_id)

        verdict = dec["verdict"]
        counts["case_count"] += 1
        counts[f"{verdict}_count"] += 1
        if dec["paused"] or (require_window and verdict != "inside_authorized"):
            counts["paused_count"] += 1
        if dec["unrestricted_by_shape"]:
            counts["unrestricted_by_shape_count"] += 1

        pause_state: dict[str, Any] | None = None
        if dec["verdict"] != "inside_authorized":
            pause_state = create_pause_state(
                f"run-{cid}",
                surf_id,
                bound_raw,
                dec,
                capability_id=cap_id,
                check_options=opts if opts else None,
                operation=op,
            )

        mid_run_trace: list[dict[str, Any]] = []
        active_pause = pause_state
        if "mid_run_steps" in cm and cm["mid_run_steps"] is not None:
            raw_steps = cm["mid_run_steps"]
            if not isinstance(raw_steps, list):
                raise TimeWindowFailure("malformed", f"manifest.cases[{idx}].mid_run_steps must be a list", operation=op)
            for s_idx, rs in enumerate(raw_steps):
                sm = _require_mapping(rs, field_name=f"manifest.cases[{idx}].mid_run_steps[{s_idx}]", operation=op)
                _reject_unknown_keys(sm, _KNOWN_MID_RUN_STEP_KEYS, context=f"mid_run_steps[{s_idx}]", operation=op)
                step_id = _require_ascii_id(sm["step_id"], field_name="step_id", operation=op)
                step_as_of = sm["as_of"]
                if active_pause is not None:
                    res = evaluate_resume_from_pause(
                        active_pause,
                        bound=bound_raw,
                        surface_id=surf_id,
                        resume_as_of=step_as_of,
                        capability_id=cap_id,
                        check_options=opts if opts else None,
                        operation=op,
                    )
                    mid_run_trace.append({
                        "step_id": step_id,
                        "as_of_utc": res["resume_as_of_utc"],
                        "verdict": res["decision"]["verdict"],
                        "action": "resume_proceed" if res["resumed"] else "stay_paused",
                        "step_consumed": res["resumed"],
                        "resume_at": res["resume_at"],
                        "reasons": res["reasons"],
                    })
                    if res["resumed"]:
                        active_pause = None
                else:
                    s_dec = evaluate_time_window(surf_id, bound_raw, as_of=step_as_of, check_options=opts if opts else None, operation=op)
                    if s_dec["verdict"] == "inside_authorized":
                        mid_run_trace.append({
                            "step_id": step_id,
                            "as_of_utc": s_dec["as_of_utc"],
                            "verdict": "inside_authorized",
                            "action": "proceed",
                            "step_consumed": True,
                            "resume_at": None,
                            "reasons": s_dec["reasons"],
                        })
                    else:
                        active_pause = create_pause_state(
                            f"run-{cid}",
                            surf_id,
                            bound_raw,
                            s_dec,
                            capability_id=cap_id,
                            check_options=opts if opts else None,
                            operation=op,
                        )
                        mid_run_trace.append({
                            "step_id": step_id,
                            "as_of_utc": s_dec["as_of_utc"],
                            "verdict": s_dec["verdict"],
                            "action": "pause",
                            "step_consumed": False,
                            "resume_at": s_dec["resume_at"],
                            "reasons": s_dec["reasons"],
                        })

        resume_result: dict[str, Any] | None = None
        if "resume_as_of" in cm and cm["resume_as_of"] is not None and active_pause is not None:
            resume_result = evaluate_resume_from_pause(
                active_pause,
                bound=bound_raw,
                surface_id=surf_id,
                resume_as_of=cm["resume_as_of"],
                capability_id=cap_id,
                check_options=opts if opts else None,
                operation=op,
            )

        case_results.append({
            "case_id": cid,
            "description": desc,
            "surface_id": surf_id,
            "capability_id": cap_id,
            "require_window": require_window,
            "decision": dec,
            "verdict": dec["verdict"],
            "resume_at": dec["resume_at"],
            "window_shape_posture": dec["window_shape_posture"],
            "unrestricted_by_shape": dec["unrestricted_by_shape"],
            "label_contradicts_shape": dec["label_contradicts_shape"],
            "pause_state": pause_state,
            "mid_run_trace": mid_run_trace,
            "resume_result": resume_result,
            "absence_claimable": False,
        })

    if repo_root is not None:
        fleet_view = audit_fleet_time_windows(repo_root, bounded_surface_ids=bounded_ids)
    else:
        fleet_surfaces = list(manifest.get("fleet_surfaces") or [])
        if fleet_surfaces:
            entries = [
                {
                    "id": _require_ascii_id(fs, field_name="fleet_surfaces", operation=op),
                    "time_window_status": "time_bounded" if fs in bounded_ids else "unknown",
                    "absence_claimable": False,
                }
                for fs in sorted(set(fleet_surfaces))
            ]
        else:
            entries = [
                {
                    "id": cr["surface_id"],
                    "time_window_status": "unknown" if cr["verdict"] == "unknown" else "time_bounded",
                    "absence_claimable": False,
                }
                for cr in case_results
            ]
        tb_cnt = sum(1 for e in entries if e["time_window_status"] == "time_bounded")
        unk_cnt = sum(1 for e in entries if e["time_window_status"] == "unknown")
        fleet_view = {
            "total_count": len(entries),
            "time_bounded_count": tb_cnt,
            "unknown_count": unk_cnt,
            "all_surfaces_time_bounded": unk_cnt == 0 and len(entries) > 0,
            "all_time_bounded_claim_blocked": unk_cnt > 0 or len(entries) == 0,
            "absence_claimable": False,
            "entries": entries,
        }

    if counts["blackout_count"] > 0 or counts["outside_authorized_count"] > 0 or counts["unknown_count"] > 0:
        report_status = "partial"
    else:
        report_status = "inside_authorized"

    report_core: dict[str, Any] = {
        "schema": TIME_WINDOW_REPORT_SCHEMA,
        "case_id": case_id,
        "as_of_utc": auth_now_str,
        "status": report_status,
        "counts": counts,
        "fleet_view": fleet_view,
        "cases": case_results,
        "absence_claimable": False,
        "limitations": list(TIME_WINDOW_LIMITATIONS),
    }
    report_hash = _canonical_json_bytes_hash(report_core)
    return {
        **report_core,
        "report_hash": report_hash,
        "report_seal": REPORT_SEAL_PREFIX + report_hash,
    }


__all__ = [
    "BOUND_SEAL_PREFIX",
    "DECISION_SEAL_PREFIX",
    "MAX_ABSOLUTE_WINDOW_DURATION_SECONDS",
    "MAX_CLOCK_SKEW_SECONDS",
    "MAX_FRESHNESS_BOUND_SECONDS",
    "MAX_TIME_WINDOW_FILE_BYTES",
    "MIN_WINDOW_DURATION_SECONDS",
    "PAUSE_STATE_SEAL_PREFIX",
    "REPORT_SEAL_PREFIX",
    "SUPPORTED_WINDOW_KINDS",
    "TIME_WINDOW_BOUND_SCHEMA",
    "TIME_WINDOW_DECISION_SCHEMA",
    "TIME_WINDOW_LIMITATIONS",
    "TIME_WINDOW_MANIFEST_SCHEMA",
    "TIME_WINDOW_PAUSE_STATE_SCHEMA",
    "TIME_WINDOW_REPORT_SCHEMA",
    "UNRESTRICTED_CONTINUOUS_SECONDS",
    "UNWIRED_TIME_WINDOW_SURFACES",
    "VALID_WEEKDAYS",
    "WIRED_TIME_WINDOW_SURFACES",
    "TimeWindowFailure",
    "audit_fleet_time_windows",
    "check_fleet_all_time_bounded_claim",
    "compile_time_window_bound",
    "create_pause_state",
    "evaluate_resume_from_pause",
    "evaluate_time_window",
    "evaluate_time_window_manifest",
    "parse_aware_iso_timestamp",
    "strict_parse_time_window_json",
    "strict_read_time_window_json",
    "validate_timezone_name",
    "verify_time_window_bound",
    "verify_time_window_decision",
]
