"""Constraint queue scheduling with infeasibility certificate (Pylibs #5).

Concept mined from KDnuggets 12 Python libraries 2027 / ``PyJobShop``
(``pylibs-mining-2026-12-26.md`` #5):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no library adopted, no live auto-execution. All task specs, intervals,
  dependencies, resource windows, deadlines, and policies are parsed strictly
  as inert JSON data and are NEVER executed.
- Tasks declare ``duration_interval`` (``{low, high}`` strict ints >= 1 or
  ``null`` -> unknown, never zero), ``cost_interval`` (``{low, high}`` strict
  ints >= 0 or ``null`` -> unknown, never zero), ``depends_on``, ``release_at``,
  ``deadline``, and ``resource_id``.
- Conservative interval semantics: the solver schedules strictly using the
  pessimistic ``high`` duration and ``high`` cost bounds (never optimistic
  ``low`` bounds). Optimistic ``low`` totals are reported alongside for honesty.
- Own bounded pure-stdlib CP-lite backtracking solver:
  - Feasible: returns a complete schedule with derived per-task ``slack``
    (zero tasks silently dropped) and human checkpoint preserved
    (``human_checkpoint_required: true``, ``auto_executed: false``,
    ``optimal_claimed: false``).
  - Infeasible: returns an ``infeasibility_certificate`` naming
    ``conflict_kind`` and ``minimal_conflict_set`` (dependency cycle, deadline
    before window opens, deadline missed by duration/dependency chain, cost
    exceeding window capacity, no resource window, or backtracking-proven
    conflict). Never presents an empty schedule as complete.
  - Timeout: hitting ``max_solver_steps`` returns ``unknown_solver_timeout``
    (never claimed optimal or infeasible).
- Policy floors: unknown keys at every level block fail-closed; ``policy=None``
  uses bounded defaults (never weaker); strict types throughout (no
  string-bools, bool-as-int, floats/NaN/Infinity, negative/zero/huge bounds,
  or weakening keys).
- Unkeyed SHA-256 seals (``qspl:``, ``qstk:``, ``qswd:``, ``qsev:``) are
  tamper-evident checksums against accidental edits and inconsistent re-seals,
  not keyed cryptographic signatures. No-source verify, KG export, and all
  projections reject unknown/missing/null required fields, future timestamps,
  auto-execute flips, dropped tasks, optimistic-bound substitutions, and
  re-sealed disagreements.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  schedule entry, certificate, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "queue_scheduler.policy/1"
TASK_SCHEMA = "queue_scheduler.task/1"
WINDOW_SCHEMA = "queue_scheduler.window/1"
EVALUATION_SCHEMA = "queue_scheduler.evaluation/1"
KG_TRIPLES_SCHEMA = "queue_scheduler.kg_triples/1"

POLICY_SEAL_PREFIX = "qspl:"
TASK_SEAL_PREFIX = "qstk:"
WINDOW_SEAL_PREFIX = "qswd:"
EVAL_SEAL_PREFIX = "qsev:"

WIRED_SURFACES: tuple[str, ...] = (
    "step_budget",
    "budget_ledger",
    "time_window",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_pyjobshop_runtime",
    "live_ortools_cpsat_solver",
    "live_queue_auto_executor",
    "live_quota_api_probe",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

VERDICTS: tuple[str, ...] = (
    "scheduled_proposed",
    "infeasible_certified",
    "unknown_solver_timeout",
    "unknown_empty_queue",
    "stale_record",
    "incomplete",
)

CONFLICT_KINDS: tuple[str, ...] = (
    "dependency_cycle",
    "no_resource_window",
    "deadline_before_window",
    "deadline_missed_by_duration",
    "deadline_missed_by_dependency_chain",
    "cost_exceeds_window_capacity",
    "resource_capacity_exhausted",
    "backtrack_exhausted_conflict",
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "optimal",
        "best",
        "feasible",
        "full",
        "latest",
        "safe",
        "complete",
        "ok",
        "scheduled",
    }
)
OPTIMALITY_LABELS: frozenset[str] = frozenset(
    {
        "optimal",
        "best",
        "globallyoptimal",
        "provablyoptimal",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "wholefleet",
        "all",
        "allqueues",
        "alltasks",
        "allsurfaces",
        "everything",
        "entire",
        "fleetwide",
        "global",
        "sitewide",
        "complete",
        "full",
        "universe",
        "entirefleet",
        "wholesystem",
    }
)

QUEUE_SCHEDULER_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (qspl:/qstk:/qswd:/qsev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded task intervals, resource windows, dependencies, and deadlines are provenance claims, not live runtime/quota attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, schedule entry, certificate, projection, and KG triple; feasibility never proves no unmodeled conflict exists, and solver timeout never proves infeasibility.",
    "Own bounded pure-stdlib two-phase CP-lite solver (earliest-slot fast path + complete bounded integer start-time search over delayed placements; never claims global optimality: optimal_claimed=false). Bound exhaustion always returns unknown_solver_timeout, never infeasible_certified. live_pyjobshop_runtime, live_ortools_cpsat_solver, live_queue_auto_executor, and live_quota_api_probe are de-scoped pending a separate dependency/bounds decision.",
    "Human checkpoint is always preserved (human_checkpoint_required=true, auto_executed=false): the scheduler proposes an order and never auto-executes queue tasks.",
    "Schedules use pessimistic interval high bounds (duration_interval.high, cost_interval.high); unknown cost or duration intervals remain unknown (never coerced to 0) and block feasible scheduling.",
    "max_record_age_seconds is bounded to [60, 604800] (1 minute to 7 days); callers choosing a higher value within that ceiling accept older recorded claims.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_POLICY_SEAL_RX = re.compile(r"^qspl:[0-9a-f]{64}$")
_TASK_SEAL_RX = re.compile(r"^qstk:[0-9a-f]{64}$")
_WINDOW_SEAL_RX = re.compile(r"^qswd:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^qsev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800  # 7 days (tightened from 1 year)
MAX_SOLVER_STEPS_FLOOR = 10
MAX_SOLVER_STEPS_CEILING = 50_000
MAX_TASKS_CEILING = 1_000
MAX_WINDOWS_CEILING = 500
MAX_HORIZON_CEILING = 1_000_000
MAX_COST_CEILING = 1_000_000_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_drop_tasks": False,
    "allow_unknown_cost_as_zero": False,
    "allow_optimistic_bounds": False,
    "allow_auto_execute": False,
    "skip_human_checkpoint": False,
    "skip_deadline_check": False,
    "skip_dependency_check": False,
    "skip_stale_check": False,
    "trust_label": False,
    "max_solver_steps": 5_000,
    "max_tasks": 200,
    "max_windows": 100,
    "max_horizon": 100_000,
    "max_record_age_seconds": 86_400,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INTERVAL_KEYS: frozenset[str] = frozenset({"low", "high"})
ALLOWED_TASK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "task_id",
        "resource_id",
        "duration_interval",
        "cost_interval",
        "depends_on",
        "release_at",
        "deadline",
        "captured_at_utc",
        "declared_label",
        "task_seal",
    }
)
ALLOWED_WINDOW_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "window_id",
        "resource_id",
        "start",
        "end",
        "capacity",
        "captured_at_utc",
        "window_seal",
    }
)
REQUIRED_SCHEDULE_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "task_id",
        "resource_id",
        "window_id",
        "window_start",
        "window_end",
        "start",
        "end",
        "duration_used",
        "cost_used",
        "duration_interval",
        "cost_interval",
        "depends_on",
        "deadline",
        "slack",
        "absence_claimable",
    }
)
REQUIRED_CERTIFICATE_KEYS: frozenset[str] = frozenset(
    {
        "conflict_kind",
        "minimal_conflict_set",
        "resource_id",
        "window_ids",
        "explanation",
        "absence_claimable",
    }
)
REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "task_count",
        "scheduled_task_count",
        "unscheduled_task_count",
        "dropped_task_count",
        "unknown_cost_task_count",
        "unknown_duration_task_count",
        "unsealed_task_count",
        "unsealed_window_count",
        "window_count",
        "dependency_edge_count",
        "solver_steps_used",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "recorded_at_utc",
        "policy",
        "policy_hash",
        "verdict",
        "partial",
        "complete",
        "claim_blocked",
        "infeasible",
        "solver_timed_out",
        "optimal_claimed",
        "human_checkpoint_required",
        "auto_executed",
        "bound_mode_used",
        "schedule",
        "total_duration_used",
        "total_cost_used",
        "total_cost_low_optimistic",
        "infeasibility_certificate",
        "denominator",
        "declared_window_ids",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class QueueSchedulerFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise QueueSchedulerFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
    if isinstance(data, Mapping):
        for k, v in data.items():
            _assert_finite(v, f"{path}.{k}")
    elif isinstance(data, (list, tuple)):
        for idx, item in enumerate(data):
            _assert_finite(item, f"{path}[{idx}]")


def canonical_json(data: Any) -> str:
    _assert_finite(data)
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except ValueError as exc:
        raise QueueSchedulerFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise QueueSchedulerFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise QueueSchedulerFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise QueueSchedulerFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise QueueSchedulerFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except QueueSchedulerFailure:
        raise
    except Exception as exc:
        raise QueueSchedulerFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise QueueSchedulerFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise QueueSchedulerFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise QueueSchedulerFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise QueueSchedulerFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise QueueSchedulerFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise QueueSchedulerFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise QueueSchedulerFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise QueueSchedulerFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_task_seal(task: Mapping[str, Any]) -> str:
    body = {k: v for k, v in task.items() if k != "task_seal"}
    return f"{TASK_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_window_seal(win: Mapping[str, Any]) -> str:
    body = {k: v for k, v in win.items() if k != "window_seal"}
    return f"{WINDOW_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys & flips block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise QueueSchedulerFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise QueueSchedulerFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise QueueSchedulerFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise QueueSchedulerFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey in (
        "allow_drop_tasks",
        "allow_unknown_cost_as_zero",
        "allow_optimistic_bounds",
        "allow_auto_execute",
        "skip_human_checkpoint",
        "skip_deadline_check",
        "skip_dependency_check",
        "skip_stale_check",
        "trust_label",
    ):
        bval = _require_strict_bool(policy.get(bkey, False), f"policy.{bkey}")
        if bval is not False:
            raise QueueSchedulerFailure("policy_floor_violation", f"policy.{bkey} cannot be enabled (must be false)")

    return {
        "schema": POLICY_SCHEMA,
        "allow_drop_tasks": False,
        "allow_unknown_cost_as_zero": False,
        "allow_optimistic_bounds": False,
        "allow_auto_execute": False,
        "skip_human_checkpoint": False,
        "skip_deadline_check": False,
        "skip_dependency_check": False,
        "skip_stale_check": False,
        "trust_label": False,
        "max_solver_steps": _require_strict_int(
            policy.get("max_solver_steps", DEFAULT_POLICY["max_solver_steps"]),
            "policy.max_solver_steps",
            lo=MAX_SOLVER_STEPS_FLOOR,
            hi=MAX_SOLVER_STEPS_CEILING,
        ),
        "max_tasks": _require_strict_int(
            policy.get("max_tasks", DEFAULT_POLICY["max_tasks"]),
            "policy.max_tasks",
            lo=1,
            hi=MAX_TASKS_CEILING,
        ),
        "max_windows": _require_strict_int(
            policy.get("max_windows", DEFAULT_POLICY["max_windows"]),
            "policy.max_windows",
            lo=1,
            hi=MAX_WINDOWS_CEILING,
        ),
        "max_horizon": _require_strict_int(
            policy.get("max_horizon", DEFAULT_POLICY["max_horizon"]),
            "policy.max_horizon",
            lo=1,
            hi=MAX_HORIZON_CEILING,
        ),
        "max_record_age_seconds": _require_strict_int(
            policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
            "policy.max_record_age_seconds",
            lo=MAX_RECORD_AGE_FLOOR,
            hi=MAX_RECORD_AGE_CEILING,
        ),
    }


def _normalize_interval(raw: Any, field: str, *, lo: int, hi: int) -> dict[str, int] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise QueueSchedulerFailure("type_error", f"{field} must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_INTERVAL_KEYS)
    if uk:
        raise QueueSchedulerFailure("unknown_key", f"Unknown key(s) in {field}: {uk}")
    if "low" not in raw or "high" not in raw:
        raise QueueSchedulerFailure("missing_interval_field", f"{field} requires low and high")
    iv_lo = _require_strict_int(raw["low"], f"{field}.low", lo=lo, hi=hi)
    iv_hi = _require_strict_int(raw["high"], f"{field}.high", lo=lo, hi=hi)
    if iv_lo > iv_hi:
        raise QueueSchedulerFailure("invalid_interval", f"{field}.low={iv_lo} > high={iv_hi}")
    return {"low": iv_lo, "high": iv_hi}


def _normalize_deps(raw: Any, field: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise QueueSchedulerFailure("type_error", f"{field} must be a list of task IDs")
    out: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        tid = _check_clean_id(item, f"{field}[{i}]")
        nk = _norm_key(tid)
        if nk in seen:
            raise QueueSchedulerFailure("duplicate_dependency", f"Duplicate dependency {tid!r} in {field}")
        seen.add(nk)
        out.append(tid)
    out.sort()
    return out


def build_task(
    *,
    task_id: str,
    resource_id: str,
    duration_interval: Mapping[str, Any] | None,
    cost_interval: Mapping[str, Any] | None,
    captured_at_utc: str,
    depends_on: Sequence[str] | None = None,
    release_at: int = 0,
    deadline: int | None = None,
    declared_label: str | None = None,
    max_horizon: int = MAX_HORIZON_CEILING,
) -> dict[str, Any]:
    """Construct and seal an inert task record for constraint scheduling."""
    tid = _check_clean_id(task_id, "task_id")
    rid = _check_clean_id(resource_id, "resource_id")
    dur = _normalize_interval(duration_interval, "duration_interval", lo=1, hi=max_horizon)
    cost = _normalize_interval(cost_interval, "cost_interval", lo=0, hi=MAX_COST_CEILING)
    deps = _normalize_deps(depends_on, "depends_on")
    rel = _require_strict_int(release_at, "release_at", lo=0, hi=max_horizon)
    ddl = _require_strict_int(deadline, "deadline", lo=0, hi=max_horizon) if deadline is not None else None
    parse_iso_utc(captured_at_utc, "captured_at_utc")
    rec: dict[str, Any] = {
        "schema": TASK_SCHEMA,
        "task_id": tid,
        "resource_id": rid,
        "duration_interval": dur,
        "cost_interval": cost,
        "depends_on": deps,
        "release_at": rel,
        "deadline": ddl,
        "captured_at_utc": captured_at_utc,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
    }
    rec["task_seal"] = compute_task_seal(rec)
    return rec


def build_resource_window(
    *,
    window_id: str,
    resource_id: str,
    start: int,
    end: int,
    capacity: int,
    captured_at_utc: str,
    max_horizon: int = MAX_HORIZON_CEILING,
) -> dict[str, Any]:
    """Construct and seal a half-open ``[start, end)`` resource capacity window."""
    wid = _check_clean_id(window_id, "window_id")
    rid = _check_clean_id(resource_id, "resource_id")
    st = _require_strict_int(start, "start", lo=0, hi=max_horizon)
    en = _require_strict_int(end, "end", lo=1, hi=max_horizon)
    if en <= st:
        raise QueueSchedulerFailure("invalid_window", f"window {wid!r}: end={en} must be > start={st}")
    cap = _require_strict_int(capacity, "capacity", lo=0, hi=MAX_COST_CEILING)
    parse_iso_utc(captured_at_utc, "captured_at_utc")
    rec: dict[str, Any] = {
        "schema": WINDOW_SCHEMA,
        "window_id": wid,
        "resource_id": rid,
        "start": st,
        "end": en,
        "capacity": cap,
        "captured_at_utc": captured_at_utc,
    }
    rec["window_seal"] = compute_window_seal(rec)
    return rec


def _normalize_task_raw(raw: Any, idx: int, *, max_horizon: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise QueueSchedulerFailure("type_error", f"tasks[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_TASK_KEYS)
    if uk:
        raise QueueSchedulerFailure("unknown_key", f"Unknown key(s) in tasks[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != TASK_SCHEMA:
        raise QueueSchedulerFailure("invalid_schema", f"tasks[{idx}].schema must be {TASK_SCHEMA!r}")
    tid = _check_clean_id(raw.get("task_id"), f"tasks[{idx}].task_id")
    rid = _check_clean_id(raw.get("resource_id"), f"tasks[{idx}].resource_id") if raw.get("resource_id") is not None else None
    dur = _normalize_interval(raw.get("duration_interval"), f"tasks[{idx}].duration_interval", lo=1, hi=max_horizon)
    cost = _normalize_interval(raw.get("cost_interval"), f"tasks[{idx}].cost_interval", lo=0, hi=MAX_COST_CEILING)
    deps = _normalize_deps(raw.get("depends_on"), f"tasks[{idx}].depends_on")
    rel = _require_strict_int(raw.get("release_at", 0), f"tasks[{idx}].release_at", lo=0, hi=max_horizon)
    ddl = _require_strict_int(raw["deadline"], f"tasks[{idx}].deadline", lo=0, hi=max_horizon) if raw.get("deadline") is not None else None
    ts = raw.get("captured_at_utc")
    if ts is not None:
        parse_iso_utc(ts, f"tasks[{idx}].captured_at_utc")
    norm: dict[str, Any] = {
        "schema": TASK_SCHEMA,
        "task_id": tid,
        "resource_id": rid,
        "duration_interval": dur,
        "cost_interval": cost,
        "depends_on": deps,
        "release_at": rel,
        "deadline": ddl,
        "captured_at_utc": ts,
        "declared_label": _check_text_opt(raw.get("declared_label"), f"tasks[{idx}].declared_label", max_len=128),
    }
    seal = raw.get("task_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _TASK_SEAL_RX.match(seal):
            raise QueueSchedulerFailure("invalid_task_seal", f"tasks[{idx}].task_seal malformed")
        if compute_task_seal(norm) != seal:
            raise QueueSchedulerFailure("forged_task_seal", f"tasks[{idx}].task_seal mismatch")
        seal_ok = True
    norm["task_seal"] = seal
    return norm, seal_ok


def _normalize_window_raw(raw: Any, idx: int, *, max_horizon: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise QueueSchedulerFailure("type_error", f"resource_windows[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_WINDOW_KEYS)
    if uk:
        raise QueueSchedulerFailure("unknown_key", f"Unknown key(s) in resource_windows[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != WINDOW_SCHEMA:
        raise QueueSchedulerFailure("invalid_schema", f"resource_windows[{idx}].schema must be {WINDOW_SCHEMA!r}")
    wid = _check_clean_id(raw.get("window_id"), f"resource_windows[{idx}].window_id")
    rid = _check_clean_id(raw.get("resource_id"), f"resource_windows[{idx}].resource_id") if raw.get("resource_id") is not None else None
    st = _require_strict_int(raw.get("start"), f"resource_windows[{idx}].start", lo=0, hi=max_horizon)
    en = _require_strict_int(raw.get("end"), f"resource_windows[{idx}].end", lo=1, hi=max_horizon)
    if en <= st:
        raise QueueSchedulerFailure("invalid_window", f"window {wid!r}: end={en} must be > start={st}")
    cap = _require_strict_int(raw.get("capacity"), f"resource_windows[{idx}].capacity", lo=0, hi=MAX_COST_CEILING)
    ts = raw.get("captured_at_utc")
    if ts is not None:
        parse_iso_utc(ts, f"resource_windows[{idx}].captured_at_utc")
    norm: dict[str, Any] = {
        "schema": WINDOW_SCHEMA,
        "window_id": wid,
        "resource_id": rid,
        "start": st,
        "end": en,
        "capacity": cap,
        "captured_at_utc": ts,
    }
    seal = raw.get("window_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _WINDOW_SEAL_RX.match(seal):
            raise QueueSchedulerFailure("invalid_window_seal", f"resource_windows[{idx}].window_seal malformed")
        if compute_window_seal(norm) != seal:
            raise QueueSchedulerFailure("forged_window_seal", f"resource_windows[{idx}].window_seal mismatch")
        seal_ok = True
    norm["window_seal"] = seal
    return norm, seal_ok


def _make_cert(
    conflict_kind: str,
    minimal_conflict_set: Sequence[str],
    explanation: str,
    *,
    resource_id: str | None = None,
    window_ids: Sequence[str] = (),
) -> dict[str, Any]:
    dedup_members: list[str] = []
    seen_m: set[str] = set()
    for m in minimal_conflict_set:
        if m not in seen_m:
            seen_m.add(m)
            dedup_members.append(m)
    return {
        "conflict_kind": conflict_kind,
        "minimal_conflict_set": dedup_members,
        "resource_id": resource_id,
        "window_ids": sorted(set(window_ids)),
        "explanation": explanation,
        "absence_claimable": False,
    }


def _cert_scope_for_tasks(
    task_ids: Sequence[str],
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    windows_by_res: Mapping[str, list[dict[str, Any]]],
) -> tuple[str | None, list[str]]:
    res_set = sorted({tasks_by_id[t]["resource_id"] for t in task_ids if t in tasks_by_id and tasks_by_id[t]["resource_id"] is not None})
    resource_id = res_set[0] if len(res_set) == 1 else None
    window_ids = sorted({w["window_id"] for r in res_set for w in windows_by_res.get(r, [])})
    return resource_id, window_ids


def _minimal_over_capacity_subset(r_tasks: Sequence[Mapping[str, Any]], tot_cap: int) -> list[str]:
    """Return a set-inclusion minimal subset of tasks whose conservative cost sum strictly exceeds tot_cap."""
    desc = sorted(r_tasks, key=lambda t: (-t["cost_interval"]["high"], t["task_id"]))
    chosen: list[Mapping[str, Any]] = []
    running = 0
    for t in desc:
        chosen.append(t)
        running += t["cost_interval"]["high"]
        if running > tot_cap:
            break
    # Prune in ascending cost order so removing any member drops sum <= tot_cap.
    asc = sorted(chosen, key=lambda t: (t["cost_interval"]["high"], t["task_id"]))
    kept_ids = {t["task_id"] for t in chosen}
    for t in asc:
        c = t["cost_interval"]["high"]
        if running - c > tot_cap:
            kept_ids.remove(t["task_id"])
            running -= c
    return sorted(kept_ids)


def _find_cycle(tasks_by_id: Mapping[str, Mapping[str, Any]]) -> list[str] | None:
    color: dict[str, int] = {tid: 0 for tid in sorted(tasks_by_id)}
    stack: list[str] = []

    def _dfs(u: str) -> list[str] | None:
        color[u] = 1
        stack.append(u)
        for dep in tasks_by_id[u]["depends_on"]:
            if dep == u:
                return [u]
            if color[dep] == 1:
                idx = stack.index(dep)
                return list(stack[idx:])
            if color[dep] == 0:
                found = _dfs(dep)
                if found is not None:
                    return found
        stack.pop()
        color[u] = 2
        return None

    for tid in sorted(tasks_by_id):
        if color[tid] == 0:
            cyc = _dfs(tid)
            if cyc is not None:
                return cyc
    return None


def _topo_order(tasks_by_id: Mapping[str, Mapping[str, Any]]) -> list[str]:
    in_deg = {tid: len(tasks_by_id[tid]["depends_on"]) for tid in tasks_by_id}
    succs: dict[str, list[str]] = {tid: [] for tid in tasks_by_id}
    for tid, t in tasks_by_id.items():
        for d in t["depends_on"]:
            succs[d].append(tid)
    # Deterministic priority: earliest deadline first (None last), then release_at, then task_id.
    def _prio(tid: str) -> tuple[int, int, str]:
        t = tasks_by_id[tid]
        return (t["deadline"] if t["deadline"] is not None else 10**9, t["release_at"], tid)

    ready = sorted([tid for tid, deg in in_deg.items() if deg == 0], key=_prio)
    order: list[str] = []
    while ready:
        u = ready.pop(0)
        order.append(u)
        for v in succs[u]:
            in_deg[v] -= 1
            if in_deg[v] == 0:
                ready.append(v)
        ready.sort(key=_prio)
    return order


def _solve_earliest_slot(
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    windows_by_res: Mapping[str, list[dict[str, Any]]],
    order: Sequence[str],
    *,
    max_steps: int,
) -> tuple[str, dict[str, dict[str, Any]], int]:
    """Fast Phase-1 earliest-slot backtracking heuristic (never certifies infeasibility on its own)."""
    steps = 0
    timed_out = False
    placements: dict[str, dict[str, Any]] = {}
    win_used_cap: dict[str, int] = {w["window_id"]: 0 for ws in windows_by_res.values() for w in ws}
    win_intervals: dict[str, list[tuple[int, int]]] = {w["window_id"]: [] for ws in windows_by_res.values() for w in ws}

    def _earliest_slot(intervals: list[tuple[int, int]], start: int, end_limit: int, dur: int) -> int | None:
        cur = start
        for iv_s, iv_e in sorted(intervals):
            if cur + dur <= iv_s:
                return cur
            if iv_e > cur:
                cur = iv_e
        return cur if cur + dur <= end_limit else None

    def _bt(idx: int) -> bool:
        nonlocal steps, timed_out
        if idx == len(order):
            return True
        tid = order[idx]
        t = tasks_by_id[tid]
        rid = t["resource_id"]
        dur = t["duration_interval"]["high"]
        cost = t["cost_interval"]["high"]
        dep_end = max((placements[d]["end"] for d in t["depends_on"]), default=0)
        base_start = max(t["release_at"], dep_end)
        ws = windows_by_res.get(rid, [])

        for w in ws:
            steps += 1
            if steps > max_steps:
                timed_out = True
                return False
            if cost > w["capacity"] - win_used_cap[w["window_id"]]:
                continue
            w_start = max(base_start, w["start"])
            w_end = min(w["end"], t["deadline"]) if t["deadline"] is not None else w["end"]
            if w_start + dur > w_end:
                continue
            slot = _earliest_slot(win_intervals[w["window_id"]], w_start, w_end, dur)
            if slot is None:
                continue
            placements[tid] = {
                "task_id": tid,
                "resource_id": rid,
                "window_id": w["window_id"],
                "window_start": w["start"],
                "window_end": w["end"],
                "start": slot,
                "end": slot + dur,
                "duration_used": dur,
                "cost_used": cost,
                "duration_interval": dict(t["duration_interval"]),
                "cost_interval": dict(t["cost_interval"]),
                "depends_on": list(t["depends_on"]),
                "deadline": t["deadline"],
            }
            win_used_cap[w["window_id"]] += cost
            win_intervals[w["window_id"]].append((slot, slot + dur))
            if _bt(idx + 1):
                return True
            win_intervals[w["window_id"]].remove((slot, slot + dur))
            win_used_cap[w["window_id"]] -= cost
            del placements[tid]
            if timed_out:
                return False
        return False

    ok = _bt(0)
    if timed_out:
        return "timeout", {}, min(steps, max_steps)
    return ("feasible", placements, steps) if ok else ("exhausted", {}, steps)


def _solve_complete_integer(
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    windows_by_res: Mapping[str, list[dict[str, Any]]],
    order: Sequence[str],
    *,
    max_steps: int,
) -> tuple[str, dict[str, dict[str, Any]], int]:
    """Phase-2 sound complete integer start-time search (event points first, then all non-overlapping integer slots)."""
    if max_steps <= 0:
        return "timeout", {}, 0
    steps = 0
    timed_out = False
    placements: dict[str, dict[str, Any]] = {}
    win_used_cap: dict[str, int] = {w["window_id"]: 0 for ws in windows_by_res.values() for w in ws}
    win_intervals: dict[str, list[tuple[int, int]]] = {w["window_id"]: [] for ws in windows_by_res.values() for w in ws}

    # Precompute static event points per resource to find delayed feasible placements quickly.
    static_events_by_res: dict[str, list[int]] = {}
    for tid in order:
        t = tasks_by_id[tid]
        rid = t["resource_id"]
        ev = static_events_by_res.setdefault(rid, [])
        ev.append(t["release_at"])
        if t["deadline"] is not None:
            ev.append(t["deadline"])
            ev.append(t["deadline"] - t["duration_interval"]["high"])
    for rid, ev in static_events_by_res.items():
        static_events_by_res[rid] = sorted(set(ev))

    def _overlaps(intervals: list[tuple[int, int]], s: int, e: int) -> bool:
        for iv_s, iv_e in intervals:
            if s < iv_e and e > iv_s:
                return True
        return False

    def _iter_candidate_slots(intervals: list[tuple[int, int]], w_start: int, w_end: int, dur: int, rid: str):
        max_start = w_end - dur
        if w_start > max_start:
            return
        sorted_ivs = sorted(intervals)
        tried: set[int] = set()
        # 1. Event-point starts first (earliest gap, placed interval ends, deadline-aligned starts, end of window).
        prio: list[int] = [w_start]
        for _, iv_e in sorted_ivs:
            prio.append(iv_e)
        for ev in static_events_by_res.get(rid, ()):
            prio.append(ev)
        prio.append(max_start)
        for s in prio:
            if w_start <= s <= max_start and s not in tried and not _overlaps(sorted_ivs, s, s + dur):
                tried.add(s)
                yield s
        # 2. All remaining valid non-overlapping integer starts (guarantees completeness!).
        s = w_start
        iv_idx = 0
        while s <= max_start:
            while iv_idx < len(sorted_ivs) and sorted_ivs[iv_idx][1] <= s:
                iv_idx += 1
            if iv_idx < len(sorted_ivs) and s + dur > sorted_ivs[iv_idx][0]:
                s = sorted_ivs[iv_idx][1]
                iv_idx += 1
                continue
            if s not in tried:
                tried.add(s)
                yield s
            s += 1

    def _bt(idx: int) -> bool:
        nonlocal steps, timed_out
        if idx == len(order):
            return True
        tid = order[idx]
        t = tasks_by_id[tid]
        rid = t["resource_id"]
        dur = t["duration_interval"]["high"]
        cost = t["cost_interval"]["high"]
        dep_end = max((placements[d]["end"] for d in t["depends_on"]), default=0)
        base_start = max(t["release_at"], dep_end)
        ws = windows_by_res.get(rid, [])

        for w in ws:
            if cost > w["capacity"] - win_used_cap[w["window_id"]]:
                steps += 1
                if steps > max_steps:
                    timed_out = True
                    return False
                continue
            w_start = max(base_start, w["start"])
            w_end = min(w["end"], t["deadline"]) if t["deadline"] is not None else w["end"]
            if w_start + dur > w_end:
                steps += 1
                if steps > max_steps:
                    timed_out = True
                    return False
                continue
            for slot in _iter_candidate_slots(win_intervals[w["window_id"]], w_start, w_end, dur, rid):
                steps += 1
                if steps > max_steps:
                    timed_out = True
                    return False
                placements[tid] = {
                    "task_id": tid,
                    "resource_id": rid,
                    "window_id": w["window_id"],
                    "window_start": w["start"],
                    "window_end": w["end"],
                    "start": slot,
                    "end": slot + dur,
                    "duration_used": dur,
                    "cost_used": cost,
                    "duration_interval": dict(t["duration_interval"]),
                    "cost_interval": dict(t["cost_interval"]),
                    "depends_on": list(t["depends_on"]),
                    "deadline": t["deadline"],
                }
                win_used_cap[w["window_id"]] += cost
                win_intervals[w["window_id"]].append((slot, slot + dur))
                if _bt(idx + 1):
                    return True
                win_intervals[w["window_id"]].remove((slot, slot + dur))
                win_used_cap[w["window_id"]] -= cost
                del placements[tid]
                if timed_out:
                    return False
        return False

    ok = _bt(0)
    if timed_out:
        return "timeout", {}, min(steps, max_steps)
    return ("feasible", placements, steps) if ok else ("infeasible", {}, steps)


def _check_induced_feasibility(
    subset_ids: Sequence[str],
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    windows_by_res: Mapping[str, list[dict[str, Any]]],
    *,
    max_steps: int,
) -> tuple[str, int]:
    if not subset_ids:
        return "feasible", 0
    sub_set = set(subset_ids)
    sub_tasks = {
        tid: {**tasks_by_id[tid], "depends_on": [d for d in tasks_by_id[tid]["depends_on"] if d in sub_set]}
        for tid in subset_ids
    }
    sub_res = {sub_tasks[tid]["resource_id"] for tid in sub_tasks}
    sub_wins = {rid: windows_by_res[rid] for rid in sub_res if rid in windows_by_res}
    sub_order = _topo_order(sub_tasks)
    st1, _, s1 = _solve_earliest_slot(sub_tasks, sub_wins, sub_order, max_steps=max_steps)
    if st1 == "feasible":
        return "feasible", s1
    if st1 == "timeout":
        return "timeout", s1
    rem = max_steps - s1
    st2, _, s2 = _solve_complete_integer(sub_tasks, sub_wins, sub_order, max_steps=rem)
    return st2, min(s1 + s2, max_steps)


def _minimize_conflict_set(
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    windows_by_res: Mapping[str, list[dict[str, Any]]],
    order: Sequence[str],
    *,
    max_steps: int,
) -> tuple[str, list[str], str | None, list[str]]:
    """Deletion-based MUS extraction over the complete integer solver (every member proven necessary)."""
    core = list(order)
    # Fast narrowing: check single-resource subsets first.
    res_ids = sorted({tasks_by_id[tid]["resource_id"] for tid in core})
    if len(res_ids) > 1:
        for rid in res_ids:
            r_subset = [tid for tid in core if tasks_by_id[tid]["resource_id"] == rid]
            st, _ = _check_induced_feasibility(r_subset, tasks_by_id, windows_by_res, max_steps=max_steps)
            if st == "infeasible":
                core = r_subset
                break
            if st == "timeout":
                return "timeout", [], None, []

    # Try deleting tasks in ascending duration/cost order so smaller irrelevant tasks drop first.
    candidates = sorted(
        core,
        key=lambda tid: (
            tasks_by_id[tid]["duration_interval"]["high"],
            tasks_by_id[tid]["cost_interval"]["high"],
            tid,
        ),
    )
    core_set = set(core)
    for tid in candidates:
        if len(core_set) <= 1:
            break
        trial = sorted(core_set - {tid})
        st, _ = _check_induced_feasibility(trial, tasks_by_id, windows_by_res, max_steps=max_steps)
        if st == "timeout":
            return "timeout", [], None, []
        if st == "infeasible":
            core_set.remove(tid)
        # If "feasible", tid is strictly necessary and stays in core_set.

    final_core = sorted(core_set)
    res_id, win_ids = _cert_scope_for_tasks(final_core, tasks_by_id, windows_by_res)
    return "ok", final_core, res_id, win_ids


def _build_schedule_entries(
    placements: Mapping[str, dict[str, Any]],
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    windows_by_res: Mapping[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    succ_starts: dict[str, list[int]] = {tid: [] for tid in tasks_by_id}
    for tid, t in tasks_by_id.items():
        for d in t["depends_on"]:
            succ_starts[d].append(placements[tid]["start"])
    win_by_id = {w["window_id"]: w for ws in windows_by_res.values() for w in ws}
    schedule: list[dict[str, Any]] = []
    for tid in sorted(placements):
        p = placements[tid]
        t = tasks_by_id[tid]
        limits = [win_by_id[p["window_id"]]["end"]]
        if t["deadline"] is not None:
            limits.append(t["deadline"])
        if succ_starts[tid]:
            limits.append(min(succ_starts[tid]))
        slack = min(limits) - p["end"]
        schedule.append({**p, "slack": slack, "absence_claimable": False})
    schedule.sort(key=lambda e: (e["start"], e["task_id"]))
    return schedule


def _solve_bounded_cp(
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    windows_by_res: Mapping[str, list[dict[str, Any]]],
    order: Sequence[str],
    *,
    max_steps: int,
) -> tuple[str, list[dict[str, Any]], dict[str, Any] | None, int]:
    """Two-phase bounded CP-lite solver: earliest-slot fast path, then sound complete integer start search."""
    st1, placements1, s1 = _solve_earliest_slot(tasks_by_id, windows_by_res, order, max_steps=max_steps)
    if st1 == "feasible":
        return "feasible", _build_schedule_entries(placements1, tasks_by_id, windows_by_res), None, s1
    if st1 == "timeout":
        return "timeout", [], None, min(s1, max_steps)

    rem = max_steps - s1
    st2, placements2, s2 = _solve_complete_integer(tasks_by_id, windows_by_res, order, max_steps=rem)
    total_steps = min(s1 + s2, max_steps)
    if st2 == "feasible":
        return "feasible", _build_schedule_entries(placements2, tasks_by_id, windows_by_res), None, total_steps
    if st2 == "timeout":
        return "timeout", [], None, max_steps

    # Truly infeasible (all valid integer placements across all windows exhausted without hitting budget).
    m_st, conflict_set, res_id, win_ids = _minimize_conflict_set(
        tasks_by_id, windows_by_res, order, max_steps=max_steps
    )
    if m_st != "ok":
        # Never emit a non-minimal certificate claiming minimality when minimizer budget exhausts.
        return "timeout", [], None, max_steps
    return (
        "infeasible",
        [],
        _make_cert(
            "backtrack_exhausted_conflict",
            conflict_set,
            f"No feasible integer placement satisfies precedence, deadline, and window capacity constraints for {conflict_set}.",
            resource_id=res_id,
            window_ids=win_ids,
        ),
        total_steps,
    )


def evaluate_queue_schedule(
    *,
    run_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-gov-1",
    as_of_utc: str | None = None,
    tasks: Sequence[Mapping[str, Any]] | None = None,
    resource_windows: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Propose a conservative interval schedule or emit an infeasibility certificate (never auto-executes)."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf: str | None = None
    if surface is not None:
        eff_surf = _check_clean_id(surface, "surface")
        if eff_surf not in VALID_SURFACES:
            raise QueueSchedulerFailure("unsupported_surface", f"Unsupported surface {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise QueueSchedulerFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    reasons: list[str] = []
    contradictions: list[str] = []

    fleet_scope_claim = is_fleet_whole_scope(eff_scope)
    if fleet_scope_claim:
        contradictions.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    norm_tasks: list[tuple[dict[str, Any], bool]] = []
    if tasks is not None:
        if not isinstance(tasks, Sequence) or isinstance(tasks, (str, bytes)):
            raise QueueSchedulerFailure("type_error", "tasks must be a list or null")
        if len(tasks) > eff_policy["max_tasks"]:
            raise QueueSchedulerFailure("out_of_bounds", f"tasks exceeds max_tasks={eff_policy['max_tasks']}")
        seen_tids: set[str] = set()
        for idx, t in enumerate(tasks):
            nt, tok = _normalize_task_raw(t, idx, max_horizon=eff_policy["max_horizon"])
            nk = _norm_key(nt["task_id"])
            if nk in seen_tids:
                raise QueueSchedulerFailure("duplicate_task_id", f"Duplicate or colliding task_id: {nt['task_id']!r}")
            seen_tids.add(nk)
            norm_tasks.append((nt, tok))
    norm_tasks.sort(key=lambda pair: pair[0]["task_id"])

    norm_windows: list[tuple[dict[str, Any], bool]] = []
    if resource_windows is not None:
        if not isinstance(resource_windows, Sequence) or isinstance(resource_windows, (str, bytes)):
            raise QueueSchedulerFailure("type_error", "resource_windows must be a list or null")
        if len(resource_windows) > eff_policy["max_windows"]:
            raise QueueSchedulerFailure("out_of_bounds", f"resource_windows exceeds max_windows={eff_policy['max_windows']}")
        seen_wids: set[str] = set()
        for idx, w in enumerate(resource_windows):
            nw, wok = _normalize_window_raw(w, idx, max_horizon=eff_policy["max_horizon"])
            nk = _norm_key(nw["window_id"])
            if nk in seen_wids:
                raise QueueSchedulerFailure("duplicate_window_id", f"Duplicate or colliding window_id: {nw['window_id']!r}")
            seen_wids.add(nk)
            norm_windows.append((nw, wok))
    norm_windows.sort(key=lambda pair: (pair[0]["resource_id"] or "", pair[0]["start"], pair[0]["window_id"]))

    # Validate non-overlapping resource windows per resource_id.
    windows_by_res: dict[str, list[dict[str, Any]]] = {}
    for w, _ in norm_windows:
        if w["resource_id"] is not None:
            windows_by_res.setdefault(w["resource_id"], []).append(w)
    for rid, ws in windows_by_res.items():
        for a, b in zip(ws, ws[1:], strict=False):
            if b["start"] < a["end"]:
                raise QueueSchedulerFailure("overlapping_windows", f"Overlapping windows for resource {rid!r}: {a['window_id']} and {b['window_id']}")

    # Validate staleness / future timestamps across tasks & windows.
    timestamps: list[str] = []
    is_stale = False
    for t, _ in norm_tasks:
        if t["captured_at_utc"] is not None:
            timestamps.append(t["captured_at_utc"])
    for w, _ in norm_windows:
        if w["captured_at_utc"] is not None:
            timestamps.append(w["captured_at_utc"])
    recorded_at_utc = max(timestamps) if timestamps else None
    if as_of_dt is not None:
        for ts in timestamps:
            dt = parse_iso_utc(ts, "captured_at_utc")
            age_s = (as_of_dt - dt).total_seconds()
            if age_s < -MAX_FUTURE_SKEW_SECONDS:
                raise QueueSchedulerFailure("future_timestamp", "record captured_at_utc exceeds as_of_utc")
            if age_s > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_record")

    tasks_by_id = {t["task_id"]: t for t, _ in norm_tasks}
    unknown_cost_count = sum(1 for t, _ in norm_tasks if t["cost_interval"] is None)
    unknown_dur_count = sum(1 for t, _ in norm_tasks if t["duration_interval"] is None)
    unsealed_task_count = sum(1 for _, ok in norm_tasks if not ok)
    unsealed_win_count = sum(1 for _, ok in norm_windows if not ok)
    missing_task_fields = sum(1 for t, _ in norm_tasks if t["resource_id"] is None or t["captured_at_utc"] is None)
    missing_win_fields = sum(1 for w, _ in norm_windows if w["resource_id"] is None or w["captured_at_utc"] is None)
    dep_edge_count = sum(len(t["depends_on"]) for t, _ in norm_tasks)

    # Check unknown dependency targets.
    unknown_deps: list[str] = []
    for t, _ in norm_tasks:
        for dep in t["depends_on"]:
            if dep not in tasks_by_id:
                unknown_deps.append(f"{t['task_id']}->{dep}")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")
    if tasks is None:
        reasons.append("missing_tasks")
    if resource_windows is None:
        reasons.append("missing_resource_windows")
    if unknown_cost_count > 0:
        reasons.append("unknown_cost_interval")
    if unknown_dur_count > 0:
        reasons.append("unknown_duration_interval")
    if unsealed_task_count > 0:
        reasons.append("unsealed_task")
    if unsealed_win_count > 0:
        reasons.append("unsealed_resource_window")
    if missing_task_fields > 0 or missing_win_fields > 0:
        reasons.append("missing_required_item_fields")
    if unknown_deps:
        reasons.append("unknown_dependency_target")

    missing_top = (
        eff_rid is None
        or eff_surf is None
        or as_of_dt is None
        or tasks is None
        or resource_windows is None
        or unknown_cost_count > 0
        or unknown_dur_count > 0
        or unsealed_task_count > 0
        or unsealed_win_count > 0
        or missing_task_fields > 0
        or missing_win_fields > 0
        or bool(unknown_deps)
    )

    schedule: list[dict[str, Any]] = []
    cert: dict[str, Any] | None = None
    solver_steps_used = 0
    solver_timed_out = False
    infeasible = False

    if missing_top or fleet_scope_claim:
        verdict = "incomplete"
        partial, complete, claim_blocked = True, False, True
    elif is_stale:
        verdict = "stale_record"
        partial, complete, claim_blocked = True, False, True
    elif not norm_tasks:
        verdict = "unknown_empty_queue"
        partial, complete, claim_blocked = True, False, True
        reasons.append("empty_task_queue")
    else:
        # 1. Dependency cycle check -> minimal cycle certificate (no repeated start node).
        cycle = _find_cycle(tasks_by_id)
        if cycle is not None:
            verdict = "infeasible_certified"
            partial, complete, claim_blocked, infeasible = True, False, True, True
            cyc_res, cyc_wins = _cert_scope_for_tasks(cycle, tasks_by_id, windows_by_res)
            cert = _make_cert(
                "dependency_cycle",
                cycle,
                f"Dependency cycle prevents any valid execution order: {' -> '.join(cycle)} -> {cycle[0]}.",
                resource_id=cyc_res,
                window_ids=cyc_wins,
            )
            reasons.append("infeasible_dependency_cycle")
        else:
            order = _topo_order(tasks_by_id)
            # 2. Static per-task & per-resource infeasibility certificates (using conservative high bounds!).
            earliest_start: dict[str, int] = {}
            earliest_chain: dict[str, list[str]] = {}
            for tid in order:
                t = tasks_by_id[tid]
                rid = t["resource_id"]
                ws = windows_by_res.get(rid, [])
                if not ws:
                    cert = _make_cert(
                        "no_resource_window",
                        [tid],
                        f"Task {tid!r} requires resource {rid!r} which has no declared capacity windows.",
                        resource_id=rid,
                    )
                    reasons.append("infeasible_no_resource_window")
                    break
                dep_best = 0
                dep_chain: list[str] = []
                for d in t["depends_on"]:
                    cand = earliest_start[d] + tasks_by_id[d]["duration_interval"]["high"]
                    if cand > dep_best:
                        dep_best = cand
                        dep_chain = earliest_chain[d]
                base_own = max(t["release_at"], ws[0]["start"])
                if dep_best > base_own:
                    es = dep_best
                    earliest_chain[tid] = dep_chain + [tid]
                else:
                    es = base_own
                    earliest_chain[tid] = [tid]
                dur = t["duration_interval"]["high"]
                cost = t["cost_interval"]["high"]
                earliest_start[tid] = es
                if t["deadline"] is not None:
                    if t["deadline"] < ws[0]["start"]:
                        cert = _make_cert(
                            "deadline_before_window",
                            [tid],
                            f"Task {tid!r} deadline={t['deadline']} occurs before first {rid!r} window opens at {ws[0]['start']}.",
                            resource_id=rid,
                            window_ids=[ws[0]["window_id"]],
                        )
                        reasons.append("infeasible_deadline_before_window")
                        break
                    if es + dur > t["deadline"]:
                        chain = earliest_chain[tid]
                        ckind = "deadline_missed_by_dependency_chain" if len(chain) > 1 else "deadline_missed_by_duration"
                        ch_res, ch_wins = _cert_scope_for_tasks(chain, tasks_by_id, windows_by_res)
                        cert = _make_cert(
                            ckind,
                            chain,
                            f"Task {tid!r} earliest conservative finish={es + dur} exceeds deadline={t['deadline']}.",
                            resource_id=ch_res,
                            window_ids=ch_wins or [ws[0]["window_id"]],
                        )
                        reasons.append(f"infeasible_{ckind}")
                        break
                if all(cost > w["capacity"] for w in ws):
                    cert = _make_cert(
                        "cost_exceeds_window_capacity",
                        [tid],
                        f"Task {tid!r} conservative cost={cost} exceeds every window capacity on {rid!r}.",
                        resource_id=rid,
                        window_ids=[w["window_id"] for w in ws],
                    )
                    reasons.append("infeasible_cost_exceeds_window_capacity")
                    break

            if cert is None:
                for rid, ws in sorted(windows_by_res.items()):
                    r_tasks = [t for t, _ in norm_tasks if t["resource_id"] == rid]
                    tot_cost = sum(t["cost_interval"]["high"] for t in r_tasks)
                    tot_cap = sum(w["capacity"] for w in ws)
                    if tot_cost > tot_cap:
                        min_ids = _minimal_over_capacity_subset(r_tasks, tot_cap)
                        min_cost = sum(tasks_by_id[m]["cost_interval"]["high"] for m in min_ids)
                        cert = _make_cert(
                            "resource_capacity_exhausted",
                            min_ids,
                            f"Resource {rid!r} conservative demand for minimal conflict set {min_ids} ({min_cost}) exceeds total window capacity={tot_cap}.",
                            resource_id=rid,
                            window_ids=[w["window_id"] for w in ws],
                        )
                        reasons.append("infeasible_resource_capacity_exhausted")
                        break

            if cert is not None:
                verdict = "infeasible_certified"
                partial, complete, claim_blocked, infeasible = True, False, True, True
            else:
                status, schedule, cert, solver_steps_used = _solve_bounded_cp(
                    tasks_by_id,
                    windows_by_res,
                    order,
                    max_steps=eff_policy["max_solver_steps"],
                )
                if status == "timeout":
                    verdict = "unknown_solver_timeout"
                    partial, complete, claim_blocked, solver_timed_out = True, False, True, True
                    reasons.append("solver_step_budget_exhausted")
                elif status == "infeasible":
                    verdict = "infeasible_certified"
                    partial, complete, claim_blocked, infeasible = True, False, True, True
                    reasons.append("infeasible_backtrack_exhausted")
                else:
                    verdict = "scheduled_proposed"
                    partial, complete, claim_blocked = False, True, False

    if eff_lbl is not None:
        norm_eff_lbl = _norm_key(eff_lbl)
        if norm_eff_lbl in FAVOURABLE_LABELS and verdict != "scheduled_proposed":
            contradictions.append(f"favourable_label_{norm_eff_lbl}_contradicts_{verdict}")
        elif norm_eff_lbl in OPTIMALITY_LABELS:
            contradictions.append(f"optimality_label_{norm_eff_lbl}_contradicts_non_optimal_proposal")
    for t, _ in norm_tasks:
        if t["declared_label"] is not None:
            norm_t_lbl = _norm_key(t["declared_label"])
            if norm_t_lbl in FAVOURABLE_LABELS and verdict != "scheduled_proposed":
                contradictions.append(f"favourable_label_{norm_t_lbl}_contradicts_{verdict}:{t['task_id']}")
            elif norm_t_lbl in OPTIMALITY_LABELS:
                contradictions.append(f"optimality_label_{norm_t_lbl}_contradicts_non_optimal_proposal:{t['task_id']}")

    total_duration_used = sum(e["duration_used"] for e in schedule) if schedule else None
    total_cost_used = sum(e["cost_used"] for e in schedule) if schedule else None
    total_cost_low_optimistic = (
        sum(t["cost_interval"]["low"] for t, _ in norm_tasks)
        if (norm_tasks and unknown_cost_count == 0)
        else None
    )

    denom = {
        "task_count": len(norm_tasks),
        "scheduled_task_count": len(schedule),
        "unscheduled_task_count": len(norm_tasks) - len(schedule),
        "dropped_task_count": 0,
        "unknown_cost_task_count": unknown_cost_count,
        "unknown_duration_task_count": unknown_dur_count,
        "unsealed_task_count": unsealed_task_count,
        "unsealed_window_count": unsealed_win_count,
        "window_count": len(norm_windows),
        "dependency_edge_count": dep_edge_count,
        "solver_steps_used": solver_steps_used,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="queue_scheduler",
        candidate_verdict=verdict,
        records={"tasks": tasks, "resource_windows": resource_windows},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "fleet_id": eff_fleet or "unknown",
        "as_of_utc": as_of_utc,
        "recorded_at_utc": recorded_at_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "partial": partial,
        "complete": complete,
        "claim_blocked": claim_blocked,
        "infeasible": infeasible,
        "solver_timed_out": solver_timed_out,
        "optimal_claimed": False,
        "human_checkpoint_required": True,
        "auto_executed": False,
        "bound_mode_used": "conservative_high_interval",
        "schedule": schedule,
        "total_duration_used": total_duration_used,
        "total_cost_used": total_cost_used,
        "total_cost_low_optimistic": total_cost_low_optimistic,
        "infeasibility_certificate": cert,
        "denominator": denom,
        "declared_window_ids": sorted(w["window_id"] for w, _ in norm_windows),
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(QUEUE_SCHEDULER_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Reject unknown/missing/null keys, invalid seals, auto-execute flips, optimistic bounds, and inconsistent counts."""
    if not isinstance(report, Mapping):
        raise QueueSchedulerFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise QueueSchedulerFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise QueueSchedulerFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise QueueSchedulerFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise QueueSchedulerFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise QueueSchedulerFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise QueueSchedulerFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")
    if report["human_checkpoint_required"] is not True:
        raise QueueSchedulerFailure("human_checkpoint_violation", "human_checkpoint_required must be strictly true")
    if report["auto_executed"] is not False:
        raise QueueSchedulerFailure("auto_execute_violation", "auto_executed must be strictly false")
    if report["optimal_claimed"] is not False:
        raise QueueSchedulerFailure("optimality_claim_violation", "optimal_claimed must be strictly false")
    if report["bound_mode_used"] != "conservative_high_interval":
        raise QueueSchedulerFailure("bound_mode_violation", "bound_mode_used must be conservative_high_interval")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise QueueSchedulerFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise QueueSchedulerFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise QueueSchedulerFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise QueueSchedulerFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if not isinstance(report["limitations"], list) or not report["limitations"] or not all(
        isinstance(x, str) and x.strip() for x in report["limitations"]
    ):
        raise QueueSchedulerFailure("missing_report_fields", "report.limitations must be a non-empty list of strings")
    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise QueueSchedulerFailure("missing_report_fields", "report.wired_surfaces must match WIRED_SURFACES")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise QueueSchedulerFailure("missing_report_fields", "report.de_scoped_surfaces must match DE_SCOPED_SURFACES")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise QueueSchedulerFailure("missing_report_fields", "report.unwired_surfaces_status must map de-scoped surfaces to unknown")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise QueueSchedulerFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bf in ("partial", "complete", "claim_blocked", "infeasible", "solver_timed_out", "fleet_wide_verified", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise QueueSchedulerFailure("type_error", f"report.{bf} must be a strict bool")
    if report["fleet_wide_verified"] is not False:
        raise QueueSchedulerFailure("rederivation_mismatch", "fleet_wide_verified must be false")

    for sf in ("run_id", "surface", "fleet_id"):
        if not isinstance(report[sf], str) or not report[sf].strip():
            raise QueueSchedulerFailure("type_error", f"report.{sf} must be a non-empty str")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise QueueSchedulerFailure("unsupported_surface", f"report.surface cannot be de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "scheduled_proposed" or "missing_surface" not in report["reasons"]:
            raise QueueSchedulerFailure("unsupported_surface", f"report.surface invalid: {report['surface']!r}")
    if not isinstance(report["reasons"], list) or not all(isinstance(x, str) and x.strip() for x in report["reasons"]):
        raise QueueSchedulerFailure("type_error", "report.reasons must be a list of non-empty strings")
    if not isinstance(report["contradictions"], list) or not all(isinstance(x, str) and x.strip() for x in report["contradictions"]):
        raise QueueSchedulerFailure("type_error", "report.contradictions must be a list of non-empty strings")

    as_of_dt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise QueueSchedulerFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")
    if report["recorded_at_utc"] is not None:
        rec_dt = parse_iso_utc(report["recorded_at_utc"], "report.recorded_at_utc")
        if as_of_dt is not None and (rec_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise QueueSchedulerFailure("future_timestamp", "report.recorded_at_utc exceeds as_of_utc")

    sched = report["schedule"]
    if not isinstance(sched, list):
        raise QueueSchedulerFailure("type_error", "report.schedule must be a list")
    seen_tids: set[str] = set()
    sched_by_id: dict[str, Mapping[str, Any]] = {}
    entries_by_res: dict[str, list[Mapping[str, Any]]] = {}
    win_meta: dict[str, tuple[str, int, int]] = {}
    for e in sched:
        if not isinstance(e, Mapping) or set(e.keys()) != REQUIRED_SCHEDULE_ENTRY_KEYS:
            raise QueueSchedulerFailure("missing_report_fields", "Invalid schedule entry schema")
        if e["absence_claimable"] is not False:
            raise QueueSchedulerFailure("absence_claim_violation", "schedule entry absence_claimable must be false")
        tid = _check_clean_id(e["task_id"], "schedule.task_id")
        if _norm_key(tid) in seen_tids:
            raise QueueSchedulerFailure("rederivation_mismatch", f"Duplicate schedule task_id: {tid!r}")
        seen_tids.add(_norm_key(tid))
        rid = _check_clean_id(e["resource_id"], "schedule.resource_id")
        wid = _check_clean_id(e["window_id"], "schedule.window_id")
        w_st = _require_strict_int(e["window_start"], "schedule.window_start", lo=0, hi=eff_policy["max_horizon"])
        w_en = _require_strict_int(e["window_end"], "schedule.window_end", lo=1, hi=eff_policy["max_horizon"])
        if w_en <= w_st:
            raise QueueSchedulerFailure("rederivation_mismatch", "schedule entry window_end must be > window_start")
        if wid in win_meta and win_meta[wid] != (rid, w_st, w_en):
            raise QueueSchedulerFailure("rederivation_mismatch", f"Inconsistent window metadata for {wid!r}")
        win_meta[wid] = (rid, w_st, w_en)
        st = _require_strict_int(e["start"], "schedule.start", lo=0, hi=eff_policy["max_horizon"])
        en = _require_strict_int(e["end"], "schedule.end", lo=1, hi=eff_policy["max_horizon"])
        du = _require_strict_int(e["duration_used"], "schedule.duration_used", lo=1, hi=eff_policy["max_horizon"])
        cu = _require_strict_int(e["cost_used"], "schedule.cost_used", lo=0, hi=MAX_COST_CEILING)
        sl = _require_strict_int(e["slack"], "schedule.slack", lo=0, hi=eff_policy["max_horizon"])
        di = _normalize_interval(e["duration_interval"], "schedule.duration_interval", lo=1, hi=eff_policy["max_horizon"])
        ci = _normalize_interval(e["cost_interval"], "schedule.cost_interval", lo=0, hi=MAX_COST_CEILING)
        if di is None or ci is None:
            raise QueueSchedulerFailure("rederivation_mismatch", "schedule entry cannot have null intervals")
        if du != di["high"] or cu != ci["high"]:
            raise QueueSchedulerFailure("bound_mode_violation", "schedule entry must use pessimistic high bounds (not optimistic low)")
        if en != st + du:
            raise QueueSchedulerFailure("rederivation_mismatch", "schedule entry end != start + duration_used")
        if st < w_st or en > w_en:
            raise QueueSchedulerFailure("rederivation_mismatch", "schedule entry falls outside its declared window bounds")
        ddl = e["deadline"]
        if ddl is not None:
            ddl_val = _require_strict_int(ddl, "schedule.deadline", lo=0, hi=eff_policy["max_horizon"])
            if en > ddl_val:
                raise QueueSchedulerFailure("rederivation_mismatch", "schedule entry violates task deadline")
        deps = _normalize_deps(e["depends_on"], "schedule.depends_on")
        if deps != e["depends_on"]:
            raise QueueSchedulerFailure("rederivation_mismatch", "schedule.depends_on must be sorted and duplicate-free")
        _ = sl
        sched_by_id[tid] = e
        entries_by_res.setdefault(rid, []).append(e)

    # Cross-check non-overlapping schedule entries on each resource.
    for rid, r_entries in entries_by_res.items():
        ordered_r = sorted(r_entries, key=lambda x: (x["start"], x["end"], x["task_id"]))
        for a, b in zip(ordered_r, ordered_r[1:], strict=False):
            if b["start"] < a["end"]:
                raise QueueSchedulerFailure("rederivation_mismatch", f"Overlapping schedule entries on resource {rid!r}: {a['task_id']} and {b['task_id']}")

    # Cross-check dependency precedence & exact per-task slack!
    succ_starts: dict[str, list[int]] = {tid: [] for tid in sched_by_id}
    for tid, e in sched_by_id.items():
        for dep in e["depends_on"]:
            if dep not in sched_by_id:
                raise QueueSchedulerFailure("rederivation_mismatch", f"schedule entry {tid!r} references missing dependency {dep!r}")
            if sched_by_id[dep]["end"] > e["start"]:
                raise QueueSchedulerFailure("rederivation_mismatch", f"schedule entry {tid!r} violates dependency precedence against {dep!r}")
            succ_starts[dep].append(e["start"])
    for tid, e in sched_by_id.items():
        limits = [e["window_end"]]
        if e["deadline"] is not None:
            limits.append(e["deadline"])
        if succ_starts[tid]:
            limits.append(min(succ_starts[tid]))
        expected_slack = min(limits) - e["end"]
        if e["slack"] != expected_slack:
            raise QueueSchedulerFailure("rederivation_mismatch", f"forged slack for {tid!r}: {e['slack']} != {expected_slack}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise QueueSchedulerFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        if not _is_strict_int(dv) or dv < 0:
            raise QueueSchedulerFailure("type_error", f"denominator.{dk} must be non-negative strict int")
    if denom["task_count"] > eff_policy["max_tasks"]:
        raise QueueSchedulerFailure("rederivation_mismatch", "denominator.task_count exceeds policy.max_tasks")
    if denom["window_count"] > eff_policy["max_windows"]:
        raise QueueSchedulerFailure("rederivation_mismatch", "denominator.window_count exceeds policy.max_windows")
    if denom["solver_steps_used"] > eff_policy["max_solver_steps"]:
        raise QueueSchedulerFailure("rederivation_mismatch", "denominator.solver_steps_used exceeds policy.max_solver_steps")
    if denom["scheduled_task_count"] != len(sched):
        raise QueueSchedulerFailure("rederivation_mismatch", "denominator.scheduled_task_count disagrees with schedule")
    if denom["unscheduled_task_count"] != denom["task_count"] - len(sched):
        raise QueueSchedulerFailure("rederivation_mismatch", "denominator.unscheduled_task_count inconsistent")
    if denom["dropped_task_count"] != 0:
        raise QueueSchedulerFailure("rederivation_mismatch", "dropped_task_count must be 0")
    decl_wids = report["declared_window_ids"]
    if not isinstance(decl_wids, list):
        raise QueueSchedulerFailure("type_error", "report.declared_window_ids must be a list")
    seen_decl_wids: set[str] = set()
    for dw in decl_wids:
        dw_id = _check_clean_id(dw, "report.declared_window_ids")
        if dw_id in seen_decl_wids:
            raise QueueSchedulerFailure("rederivation_mismatch", f"Duplicate id in declared_window_ids: {dw_id!r}")
        seen_decl_wids.add(dw_id)
    if decl_wids != sorted(decl_wids):
        raise QueueSchedulerFailure("rederivation_mismatch", "report.declared_window_ids must be sorted")
    if denom["window_count"] != len(decl_wids):
        raise QueueSchedulerFailure("rederivation_mismatch", f"denominator.window_count ({denom['window_count']}) != len(declared_window_ids) ({len(decl_wids)})")
    for wid in win_meta:
        if wid not in seen_decl_wids:
            raise QueueSchedulerFailure("rederivation_mismatch", f"schedule window_id {wid!r} missing from declared_window_ids")

    cert = report["infeasibility_certificate"]
    if cert is not None:
        if not isinstance(cert, Mapping) or set(cert.keys()) != REQUIRED_CERTIFICATE_KEYS:
            raise QueueSchedulerFailure("missing_report_fields", "Invalid infeasibility_certificate schema")
        if cert["absence_claimable"] is not False or cert["conflict_kind"] not in CONFLICT_KINDS:
            raise QueueSchedulerFailure("rederivation_mismatch", "Invalid infeasibility_certificate conflict_kind/absence flag")
        mcs = cert["minimal_conflict_set"]
        if not isinstance(mcs, list) or not mcs:
            raise QueueSchedulerFailure("rederivation_mismatch", "infeasibility_certificate.minimal_conflict_set must be non-empty")
        seen_mcs: set[str] = set()
        for m in mcs:
            mid = _check_clean_id(m, "infeasibility_certificate.minimal_conflict_set")
            if mid in seen_mcs:
                raise QueueSchedulerFailure("rederivation_mismatch", f"Duplicate member in minimal_conflict_set: {mid!r}")
            seen_mcs.add(mid)
        c_rid = cert["resource_id"]
        if c_rid is not None:
            _check_clean_id(c_rid, "infeasibility_certificate.resource_id")
        c_wids = cert["window_ids"]
        if not isinstance(c_wids, list):
            raise QueueSchedulerFailure("rederivation_mismatch", "infeasibility_certificate.window_ids must be a list")
        seen_wids: set[str] = set()
        for w in c_wids:
            wid_c = _check_clean_id(w, "infeasibility_certificate.window_ids")
            if wid_c in seen_wids:
                raise QueueSchedulerFailure("rederivation_mismatch", f"Duplicate window_id in certificate: {wid_c!r}")
            seen_wids.add(wid_c)
        if c_wids != sorted(c_wids):
            raise QueueSchedulerFailure("rederivation_mismatch", "infeasibility_certificate.window_ids must be sorted")
        if not isinstance(cert["explanation"], str) or not cert["explanation"].strip():
            raise QueueSchedulerFailure("rederivation_mismatch", "infeasibility_certificate.explanation must be a non-empty str")
        ck = cert["conflict_kind"]
        if ck in (
            "resource_capacity_exhausted",
            "cost_exceeds_window_capacity",
            "deadline_before_window",
            "deadline_missed_by_duration",
        ):
            if c_rid is None or not c_wids:
                raise QueueSchedulerFailure("rederivation_mismatch", f"{ck} certificate requires resource_id and non-empty window_ids")
        elif ck == "no_resource_window":
            if c_rid is None or c_wids:
                raise QueueSchedulerFailure("rederivation_mismatch", "no_resource_window certificate requires resource_id and empty window_ids")
        elif ck == "backtrack_exhausted_conflict":
            if not c_wids:
                raise QueueSchedulerFailure("rederivation_mismatch", "backtrack_exhausted_conflict certificate requires non-empty window_ids")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise QueueSchedulerFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    decl_scope = report["declared_scope"]
    scope_is_fleet = is_fleet_whole_scope(decl_scope)
    if scope_is_fleet and not any("subset_presented_as_fleet_whole" in str(c) for c in report["contradictions"]):
        raise QueueSchedulerFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")

    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str):
        norm_decl_lbl = _norm_key(decl_lbl)
        if norm_decl_lbl in FAVOURABLE_LABELS and verdict != "scheduled_proposed":
            expected_c = f"favourable_label_{norm_decl_lbl}_contradicts_{verdict}"
            if expected_c not in report["contradictions"]:
                raise QueueSchedulerFailure("rederivation_mismatch", f"dropped label contradiction {expected_c!r}")
        elif norm_decl_lbl in OPTIMALITY_LABELS:
            expected_opt = f"optimality_label_{norm_decl_lbl}_contradicts_non_optimal_proposal"
            if expected_opt not in report["contradictions"]:
                raise QueueSchedulerFailure("rederivation_mismatch", f"dropped optimality contradiction {expected_opt!r}")

    if verdict == "scheduled_proposed":
        if (
            report["partial"] is not False
            or report["complete"] is not True
            or report["claim_blocked"] is not False
            or report["infeasible"] is not False
            or report["solver_timed_out"] is not False
            or cert is not None
            or not sched
            or len(sched) != denom["task_count"]
            or denom["unknown_cost_task_count"] != 0
            or denom["unknown_duration_task_count"] != 0
            or denom["unsealed_task_count"] != 0
            or denom["unsealed_window_count"] != 0
            or denom["window_count"] < len(win_meta)
            or denom["dependency_edge_count"] != sum(len(e["depends_on"]) for e in sched)
            or denom["solver_steps_used"] < len(sched)
            or report["as_of_utc"] is None
            or report["recorded_at_utc"] is None
            or scope_is_fleet
        ):
            raise QueueSchedulerFailure("rederivation_mismatch", "scheduled_proposed invariants violated")
        if report["total_duration_used"] != sum(e["duration_used"] for e in sched):
            raise QueueSchedulerFailure("rederivation_mismatch", "total_duration_used disagrees with schedule")
        if report["total_cost_used"] != sum(e["cost_used"] for e in sched):
            raise QueueSchedulerFailure("rederivation_mismatch", "total_cost_used disagrees with schedule")
        expected_low = sum(e["cost_interval"]["low"] for e in sched)
        if report["total_cost_low_optimistic"] != expected_low:
            raise QueueSchedulerFailure("rederivation_mismatch", f"total_cost_low_optimistic disagrees with schedule ({report['total_cost_low_optimistic']} != {expected_low})")
    else:
        if report["partial"] is not True or report["complete"] is not False or report["claim_blocked"] is not True:
            raise QueueSchedulerFailure("rederivation_mismatch", f"non-scheduled verdict {verdict!r} must be partial=true, complete=false, claim_blocked=true")
        if sched:
            raise QueueSchedulerFailure("rederivation_mismatch", f"non-scheduled verdict {verdict!r} must have empty schedule")
        if report["total_duration_used"] is not None or report["total_cost_used"] is not None:
            raise QueueSchedulerFailure("rederivation_mismatch", f"non-scheduled verdict {verdict!r} must have null total_duration_used and total_cost_used")
        if denom["unknown_cost_task_count"] > 0 or denom["task_count"] == 0:
            if report["total_cost_low_optimistic"] is not None:
                raise QueueSchedulerFailure("rederivation_mismatch", "total_cost_low_optimistic must be null when cost is unknown or queue is empty")
        elif report["total_cost_low_optimistic"] is not None:
            if not _is_strict_int(report["total_cost_low_optimistic"]) or report["total_cost_low_optimistic"] < 0:
                raise QueueSchedulerFailure("rederivation_mismatch", "total_cost_low_optimistic must be non-negative strict int or null")
        if not report["reasons"]:
            raise QueueSchedulerFailure("rederivation_mismatch", f"non-scheduled verdict {verdict!r} cannot drop reasons")
        if verdict == "infeasible_certified":
            if report["infeasible"] is not True or report["solver_timed_out"] is not False or cert is None:
                raise QueueSchedulerFailure("rederivation_mismatch", "infeasible_certified requires certificate and empty schedule")
        else:
            if cert is not None:
                raise QueueSchedulerFailure("rederivation_mismatch", f"non-infeasible verdict {verdict!r} cannot emit infeasibility_certificate")
        if verdict == "unknown_solver_timeout":
            if report["solver_timed_out"] is not True or report["infeasible"] is not False:
                raise QueueSchedulerFailure("rederivation_mismatch", "unknown_solver_timeout cannot claim infeasible or emit certificate")
            if denom["solver_steps_used"] != eff_policy["max_solver_steps"]:
                raise QueueSchedulerFailure("rederivation_mismatch", "unknown_solver_timeout solver_steps_used must equal policy.max_solver_steps")
        if verdict in ("incomplete", "stale_record", "unknown_empty_queue") and denom["solver_steps_used"] != 0:
            raise QueueSchedulerFailure("rederivation_mismatch", f"{verdict!r} cannot report non-zero solver_steps_used")


def verify_queue_schedule(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    as_of_utc: str | None = None,
    tasks: Sequence[Mapping[str, Any]] | None = None,
    resource_windows: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = tasks is not None or resource_windows is not None
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise QueueSchedulerFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    rederived = evaluate_queue_schedule(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        as_of_utc=as_of_utc,
        tasks=tasks,
        resource_windows=resource_windows,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise QueueSchedulerFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed schedule disagrees with re-derived schedule/certificate/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_queue_schedule_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before KG export."""
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise QueueSchedulerFailure("type_error", "verify_source must be a mapping or null")
        verify_queue_schedule(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"queue_scheduler:{report['run_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append({"subject": subject, "predicate": predicate, "object": obj, "provenance": prov, "inferred": False})

    d = report["denominator"]
    _add(subj, "qsch_run_id", str(report["run_id"]))
    _add(subj, "qsch_surface", str(report["surface"]))
    _add(subj, "qsch_verdict", str(report["verdict"]))
    _add(subj, "qsch_partial", str(bool(report["partial"])).lower())
    _add(subj, "qsch_complete", str(bool(report["complete"])).lower())
    _add(subj, "qsch_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "qsch_infeasible", str(bool(report["infeasible"])).lower())
    _add(subj, "qsch_solver_timed_out", str(bool(report["solver_timed_out"])).lower())
    _add(subj, "qsch_optimal_claimed", "false")
    _add(subj, "qsch_human_checkpoint_required", "true")
    _add(subj, "qsch_auto_executed", "false")
    _add(subj, "qsch_bound_mode_used", "conservative_high_interval")
    for k in (
        "task_count",
        "scheduled_task_count",
        "unscheduled_task_count",
        "dropped_task_count",
        "unknown_cost_task_count",
        "unknown_duration_task_count",
        "window_count",
        "dependency_edge_count",
        "solver_steps_used",
    ):
        _add(subj, f"qsch_{k}", str(d[k]))
    if report["infeasibility_certificate"] is not None:
        cert = report["infeasibility_certificate"]
        _add(subj, "qsch_conflict_kind", str(cert["conflict_kind"]))
        for item in cert["minimal_conflict_set"]:
            _add(subj, "qsch_conflict_member", str(item))
    _add(subj, "qsch_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "qsch_contradiction", str(c))
    _add(subj, "qsch_export_verification", export_verification)
    _add(subj, "qsch_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def _verify_for_projection(
    report: Mapping[str, Any],
    verify_source: Mapping[str, Any] | None,
) -> str:
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise QueueSchedulerFailure("type_error", "verify_source must be a mapping or null")
        verify_queue_schedule(report, **verify_source)
        return "source_rederived"
    return "seal_and_shape_only_not_source_rederived"


def project_to_step_budget(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified schedule step counts & human-checkpoint gate to ``step_budget``."""
    export_verification = _verify_for_projection(report, verify_source)
    d = report["denominator"]
    return {
        "schema": "queue_scheduler.step_budget_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "task_count": d["task_count"],
        "scheduled_task_count": d["scheduled_task_count"],
        "total_duration_used": report["total_duration_used"],
        "solver_steps_used": d["solver_steps_used"],
        "human_checkpoint_required": True,
        "auto_executed": False,
        "export_verification": export_verification,
        "absence_claimable": False,
    }


def project_to_budget_ledger(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project conservative high cost totals (unknown never coerced to 0) to ``budget_ledger``."""
    export_verification = _verify_for_projection(report, verify_source)
    d = report["denominator"]
    return {
        "schema": "queue_scheduler.budget_ledger_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "bound_mode_used": "conservative_high_interval",
        "total_cost_used": report["total_cost_used"],
        "total_cost_low_optimistic": report["total_cost_low_optimistic"],
        "unknown_cost_task_count": d["unknown_cost_task_count"],
        "export_verification": export_verification,
        "absence_claimable": False,
    }


def project_to_time_window(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project window counts, slack bounds, and infeasibility status to ``time_window``."""
    export_verification = _verify_for_projection(report, verify_source)
    d = report["denominator"]
    min_slack = min((e["slack"] for e in report["schedule"]), default=None)
    return {
        "schema": "queue_scheduler.time_window_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "infeasible": report["infeasible"],
        "window_count": d["window_count"],
        "min_slack": min_slack,
        "conflict_kind": report["infeasibility_certificate"]["conflict_kind"] if report["infeasibility_certificate"] else None,
        "export_verification": export_verification,
        "absence_claimable": False,
    }
