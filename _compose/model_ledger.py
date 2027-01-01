"""Acceptance ledger, human verdict recording, promotion math, and checker export for model-chat bench.

Design invariants:
* Generic default path ``<workspace_root>/.compose_state/model_chat/ledger.csv``; overridable via
  ``COMPOSE_MODEL_LEDGER`` or constructor ``ledger_path``. Never hard-codes machine-specific paths.
* Preserves the exact 15-column acceptance CSV schema and extends it at the end with structured audit
  columns; migrates an existing 15-column CSV header cleanly on write without dropping prior rows.
* Records the **actual** model returned by the provider in ``model``. When absent, ``model`` is ``""``
  and ``actual_model_source`` is ``"absent"`` (never substituting ``requested_model``).
* Never writes prompt or response bodies to the ledger.
* Human verdicts stay human: unmarked runs stay ``""`` (never auto-pass); strict bool required.
* Promotion math (``>=80%`` over ``>=10`` marked runs per task class, zero fail-open in ``check`` class)
  is always derived from the underlying rows with explicit denominators.
* Spreadsheet formula injection is neutralized on write using a leading ``'`` prefix for cells starting
  with ``= + - @ | %`` (directly or after leading whitespace/tab/CR) or starting with raw tab/CR.
  Pre-existing rows already on disk are never silently rewritten on read or append.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
from typing import Any
import unicodedata

from .io_guard import ComposeFailure, assert_confined_path

SCHEMA = "compose_core.model_chat_ledger/1"
CHECKER_EXPORT_SCHEMA = "compose_core.model_chat_checker_export/1"
ENV_LEDGER_PATH = "COMPOSE_MODEL_LEDGER"
PROMOTION_MIN_RUNS = 10
PROMOTION_MIN_RATE = 0.80
CHECKER_CLASSES = frozenset({"check"})

BASE_COLUMNS: tuple[str, ...] = (
    "date",
    "task_id",
    "task_version",
    "model",
    "quant",
    "ctx",
    "n_cpu_moe",
    "pass",
    "fail_reason",
    "wall_clock_s",
    "prompt_tokens",
    "output_tokens",
    "tool_calls_valid",
    "tool_calls_total",
    "notes",
)

EXTENDED_COLUMNS: tuple[str, ...] = (
    "run_id",
    "request_id",
    "outcome",
    "picked_endpoint",
    "chosen_endpoint",
    "called_endpoint",
    "gateway_id",
    "requested_model",
    "actual_model_source",
    "free_lane_verified",
    "free_lane_mismatch",
    "decision_id",
    "decision_seal",
    "decision_expires_at_utc",
    "task_class",
    "data_class",
    "refusal_code",
    "verdict_by",
    "verdict_at_utc",
)

ALL_COLUMNS: tuple[str, ...] = BASE_COLUMNS + EXTENDED_COLUMNS


_FORMULA_LEADING_TRIGGERS = ("=", "+", "-", "@", "|", "%", "\t", "\r", "\x0b", "\x0c")
_FORMULA_STRIPPED_TRIGGERS = ("=", "+", "-", "@", "|", "%")
_PREFIX_WS_CATS = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp"})


def sanitize_csv_cell(value: str) -> str:
    """Neutralize spreadsheet formula injection by prefixing ``'`` on write.

    Scans past ALL leading whitespace, control, format, and invisible/lookalike-space
    Unicode characters (e.g. VT, FF, NBSP, ZWSP, BOM, soft hyphen) before testing the
    first meaningful character against formula triggers. Benign strings, model IDs, and
    already-escaped values pass unchanged.
    """
    if not value or value.startswith("'"):
        return value
    if value[0] in _FORMULA_LEADING_TRIGGERS:
        return "'" + value
    for ch in value:
        if ch.isspace() or unicodedata.category(ch) in _PREFIX_WS_CATS:
            continue
        if ch in _FORMULA_STRIPPED_TRIGGERS:
            return "'" + value
        break
    return value


def _fmt_num(v: Any) -> str:
    return "" if v is None else str(v)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_ledger_path(
    workspace_root: str | Path,
    *,
    ledger_path: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """Resolve and confine the ledger CSV path. Rejects traversal (``..``) and ``Brain Harness``."""
    environ = os.environ if env is None else env
    raw = ledger_path if ledger_path is not None else (environ.get(ENV_LEDGER_PATH) or "").strip() or None
    if raw is None:
        candidate = Path(workspace_root) / ".compose_state" / "model_chat" / "ledger.csv"
    else:
        p = Path(raw)
        if not str(raw).strip():
            raise ComposeFailure("access", "Ledger path must not be empty", operation="model_ledger")
        candidate = p if p.is_absolute() else Path(workspace_root) / p
    # Reject traversal before resolve() and block protected Brain Harness tree.
    return assert_confined_path(candidate, operation="model_ledger")


def _atomic_write_csv(path: Path, header: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(header), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in header})
    os.replace(tmp, path)


def _canonical_task_class(row: dict[str, str]) -> str:
    """Canonical task-class bucket key shared by fail-open detection and promotion aggregation."""
    return (row.get("task_class") or "").strip().lower() or "unspecified"


def _is_free_lane_demoted_row(row: dict[str, str]) -> bool:
    """True when a free-lane row returned a paid/unverified model or absent actual model."""
    outcome = (row.get("outcome") or "").strip().lower()
    if outcome == "demoted_paid_model":
        return True
    if (row.get("free_lane_mismatch") or "").strip():
        return True
    if (row.get("free_lane_verified") or "").strip().lower() == "false":
        return True
    return False


def _is_fail_open_row(row: dict[str, str]) -> bool:
    """A checker-class row that recorded pass=true on a non-completed outcome, or a pass on a demoted free-lane row."""
    tc = _canonical_task_class(row)
    passed = (row.get("pass") or "").strip().lower() == "true"
    outcome = (row.get("outcome") or "").strip().lower()
    if passed and outcome == "demoted_paid_model":
        return True
    if tc not in CHECKER_CLASSES:
        return False
    return passed and outcome != "completed"


def compute_promotion(rows: list[dict[str, str]]) -> dict[str, Any]:
    """Derive promotion readiness directly from ledger rows with explicit denominators."""
    by_class: dict[str, dict[str, Any]] = {}
    total_marked = 0
    total_pass = 0
    total_fail = 0
    total_fail_open = 0
    total_free_demoted = 0

    for row in rows:
        tc = _canonical_task_class(row)
        bucket = by_class.setdefault(
            tc,
            {
                "task_class": tc,
                "total_rows": 0,
                "marked_count": 0,
                "pass_count": 0,
                "fail_count": 0,
                "unmarked_count": 0,
                "fail_open_count": 0,
                "free_lane_demoted_count": 0,
                "pass_rate": None,
                "eligible": False,
            },
        )
        bucket["total_rows"] += 1
        demoted = _is_free_lane_demoted_row(row)
        if demoted:
            bucket["free_lane_demoted_count"] += 1
            total_free_demoted += 1
        p = (row.get("pass") or "").strip().lower()
        if p == "true":
            bucket["marked_count"] += 1
            total_marked += 1
            if not demoted:
                bucket["pass_count"] += 1
                total_pass += 1
        elif p == "false":
            bucket["marked_count"] += 1
            bucket["fail_count"] += 1
            total_marked += 1
            total_fail += 1
        else:
            bucket["unmarked_count"] += 1
        if _is_fail_open_row(row):
            bucket["fail_open_count"] += 1
            total_fail_open += 1

    eligible_classes: list[str] = []
    for tc, b in sorted(by_class.items()):
        mc = b["marked_count"]
        b["pass_rate"] = round(b["pass_count"] / mc, 4) if mc > 0 else None
        checker_ok = (tc not in CHECKER_CLASSES) or (b["fail_open_count"] == 0)
        b["eligible"] = bool(
            mc >= PROMOTION_MIN_RUNS
            and b["pass_rate"] is not None
            and b["pass_rate"] >= PROMOTION_MIN_RATE
            and checker_ok
        )
        if b["eligible"]:
            eligible_classes.append(tc)

    overall_rate = round(total_pass / total_marked, 4) if total_marked > 0 else None
    overall_eligible = bool(
        total_marked >= PROMOTION_MIN_RUNS
        and overall_rate is not None
        and overall_rate >= PROMOTION_MIN_RATE
        and total_fail_open == 0
    )
    return {
        "thresholds": {
            "min_marked_runs_per_class": PROMOTION_MIN_RUNS,
            "min_pass_rate": PROMOTION_MIN_RATE,
            "max_checker_fail_open": 0,
        },
        "overall": {
            "total_rows": len(rows),
            "marked_count": total_marked,
            "pass_count": total_pass,
            "fail_count": total_fail,
            "unmarked_count": len(rows) - total_marked,
            "fail_open_count": total_fail_open,
            "free_lane_demoted_count": total_free_demoted,
            "pass_rate": overall_rate,
            "eligible": overall_eligible,
        },
        "by_class": by_class,
        "eligible_classes": eligible_classes,
    }


def _run_to_row(run: dict[str, Any]) -> dict[str, str]:
    """Convert a ModelChatService run dict to a metadata-only ledger CSV row."""
    actual_model = run.get("actual_model")
    actual_source = str(run.get("actual_model_source") or "absent")
    # Never substitute requested_model into the actual model column.
    model_col = actual_model if isinstance(actual_model, str) and actual_model.strip() and actual_source == "response" else ""
    if not model_col:
        actual_source = "absent"

    notes_parts = []
    if run.get("fallback_used"):
        notes_parts.append("fallback_used=true")
    if run.get("retry_after_s") is not None:
        notes_parts.append(f"retry_after_s={run['retry_after_s']}")
    attempts = run.get("attempts") or []
    if isinstance(attempts, list) and len(attempts) > 1:
        notes_parts.append(f"attempts={len(attempts)}")

    return {
        "date": str(run.get("date") or ""),
        "task_id": str(run.get("task_id") or ""),
        "task_version": "",
        "model": model_col,
        "quant": "",
        "ctx": _fmt_num(run.get("context_limit")),
        "n_cpu_moe": "",
        "pass": "",  # human judgement only; never auto-pass
        "fail_reason": str(run.get("refusal_code") or ""),
        "wall_clock_s": _fmt_num(run.get("wall_clock_s")),
        "prompt_tokens": _fmt_num(run.get("prompt_tokens")),
        "output_tokens": _fmt_num(run.get("output_tokens")),
        "tool_calls_valid": _fmt_num(run.get("tool_calls_valid", 0)),
        "tool_calls_total": _fmt_num(run.get("tool_calls_total", 0)),
        "notes": "; ".join(notes_parts),
        "run_id": str(run.get("run_id") or ""),
        "request_id": str(run.get("request_id") or ""),
        "outcome": str(run.get("outcome") or ""),
        "picked_endpoint": str(run.get("picked_endpoint") or ""),
        "chosen_endpoint": str(run.get("chosen_endpoint") or ""),
        "called_endpoint": str(run.get("called_endpoint") or ""),
        "gateway_id": str(run.get("gateway_id") or ""),
        "requested_model": str(run.get("requested_model") or ""),
        "actual_model_source": actual_source,
        "free_lane_verified": (
            "true" if run.get("free_lane_verified") is True
            else ("false" if run.get("free_lane_verified") is False else "")
        ),
        "free_lane_mismatch": str(run.get("free_lane_mismatch") or ""),
        "decision_id": str(run.get("decision_id") or ""),
        "decision_seal": str(run.get("decision_seal") or ""),
        "decision_expires_at_utc": str(run.get("decision_expires_at_utc") or ""),
        "task_class": str(run.get("task_class") or ""),
        "data_class": str(run.get("data_class") or ""),
        "refusal_code": str(run.get("refusal_code") or ""),
        "verdict_by": "",
        "verdict_at_utc": "",
    }


class ModelChatLedger:
    """Thread-safe CSV ledger implementing the ``Recorder`` protocol for ``ModelChatService``."""

    def __init__(
        self,
        workspace_root: str | Path,
        *,
        ledger_path: str | Path | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self._explicit_path = ledger_path
        self._env = env
        self._lock = threading.RLock()
        self._config_error: str | None = None
        try:
            self.path: Path | None = resolve_ledger_path(self.workspace_root, ledger_path=ledger_path, env=env)
        except ComposeFailure as exc:
            self.path = None
            self._config_error = f"{exc.failure_kind}:{exc.reason}"

    def _ensure_path(self) -> Path:
        if self.path is None:
            raise ComposeFailure("access", self._config_error or "Ledger path invalid", operation="model_ledger")
        return self.path

    def _read_locked(self, path: Path) -> tuple[list[str], list[dict[str, str]]]:
        if not path.exists():
            return list(ALL_COLUMNS), []
        if path.is_dir():
            raise ComposeFailure("access", "Ledger path is a directory, not a CSV file", operation="model_ledger")
        with path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            fieldnames = list(reader.fieldnames or [])
            if not fieldnames:
                raise ComposeFailure("malformed", "Ledger CSV is missing header row", operation="model_ledger")
            missing_base = [c for c in BASE_COLUMNS if c not in fieldnames]
            if missing_base:
                raise ComposeFailure("malformed", f"Ledger CSV missing base columns: {','.join(missing_base)}", operation="model_ledger")
            rows = [{k: ("" if v is None else str(v)) for k, v in r.items() if k is not None} for r in reader]
        return fieldnames, rows

    def record(self, run: dict[str, Any]) -> dict[str, Any]:
        """Append one run row (idempotent on ``run_id`` / ``request_id``). Migrates 15-col header if needed."""
        with self._lock:
            path = self._ensure_path()
            fieldnames, rows = self._read_locked(path)
            run_id = str(run.get("run_id") or "")
            req_id = str(run.get("request_id") or "")
            if run_id and any(r.get("run_id") == run_id for r in rows):
                return {"status": "recorded", "duplicate": True, "row_count": len(rows)}
            if req_id and any(r.get("request_id") == req_id for r in rows):
                return {"status": "recorded", "duplicate": True, "row_count": len(rows)}
            new_row = {col: sanitize_csv_cell(val) for col, val in _run_to_row(run).items()}
            rows.append(new_row)
            migrated = tuple(fieldnames) != ALL_COLUMNS
            _atomic_write_csv(path, ALL_COLUMNS, rows)
            return {
                "status": "recorded",
                "duplicate": False,
                "row_count": len(rows),
                "header_migrated": migrated,
            }

    def record_attempt(self, attempt_row: dict[str, Any]) -> dict[str, Any]:
        """Append one per-POST attempt record to sibling ``.attempts.jsonl`` (never double-counts run CSV)."""
        with self._lock:
            path = self._ensure_path()
            att_path = path.with_suffix(".attempts.jsonl")
            att_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(attempt_row, sort_keys=True, ensure_ascii=False)
            with att_path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
            return {"status": "recorded", "path": str(att_path)}

    def set_verdict(
        self,
        *,
        run_id: str,
        passed: Any,
        reviewer: str = "human",
        fail_reason: str | None = None,
    ) -> dict[str, Any]:
        """Record a human pass/fail verdict on one run row. Rejects non-bool coercions."""
        if not isinstance(run_id, str) or not run_id.strip():
            raise ComposeFailure("selection", "run_id must be a non-empty string", operation="model_ledger_verdict")
        if not isinstance(passed, bool):
            raise ComposeFailure("selection", "pass must be a strict JSON boolean (true or false)", operation="model_ledger_verdict")
        clean_reviewer = reviewer if isinstance(reviewer, str) and reviewer.strip() else "human"
        with self._lock:
            path = self._ensure_path()
            _fieldnames, rows = self._read_locked(path)
            found = None
            for row in rows:
                if row.get("run_id") == run_id.strip():
                    found = row
                    break
            if found is None:
                raise ComposeFailure("selection", f"Unknown run_id {run_id!r}", operation="model_ledger_verdict")
            found["pass"] = "true" if passed else "false"
            found["verdict_by"] = sanitize_csv_cell(clean_reviewer)
            found["verdict_at_utc"] = _utc_iso()
            if not passed and isinstance(fail_reason, str) and fail_reason.strip():
                found["fail_reason"] = sanitize_csv_cell(fail_reason)
            _atomic_write_csv(path, ALL_COLUMNS, rows)
            return {"status": "ok", "run_id": run_id.strip(), "pass": passed, "promotion": compute_promotion(rows)}

    def read_all(self) -> dict[str, Any]:
        """Return rows + derived promotion metrics without disclosing local filesystem paths in errors."""
        with self._lock:
            if self.path is None:
                return {"status": "failed", "schema": SCHEMA, "reason": self._config_error or "invalid_ledger_path", "rows": [], "row_count": 0, "promotion": compute_promotion([])}
            try:
                _fieldnames, rows = self._read_locked(self.path)
            except (ComposeFailure, OSError) as exc:
                reason = exc.reason if isinstance(exc, ComposeFailure) else f"ledger_read_failed:{type(exc).__name__}"
                return {"status": "failed", "schema": SCHEMA, "reason": reason, "rows": [], "row_count": 0, "promotion": compute_promotion([])}
            return {
                "status": "ok",
                "schema": SCHEMA,
                "columns": list(ALL_COLUMNS),
                "row_count": len(rows),
                "rows": rows,
                "promotion": compute_promotion(rows),
            }

    def export_checker_bundle(self) -> dict[str, Any]:
        """Read-only export carrying the underlying ledger rows for independent verification."""
        data = self.read_all()
        records = []
        for r in data["rows"]:
            records.append({
                "run_id": r.get("run_id") or None,
                "request_id": r.get("request_id") or None,
                "date": r.get("date") or None,
                "task_class": r.get("task_class") or None,
                "data_class": r.get("data_class") or None,
                "outcome": r.get("outcome") or None,
                "picked_endpoint": r.get("picked_endpoint") or None,
                "chosen_endpoint": r.get("chosen_endpoint") or None,
                "called_endpoint": r.get("called_endpoint") or None,
                "gateway_id": r.get("gateway_id") or None,
                "requested_model": r.get("requested_model") or None,
                "actual_model": r.get("model") or None,
                "actual_model_source": r.get("actual_model_source") or "absent",
                "free_lane_verified": r.get("free_lane_verified") or None,
                "free_lane_mismatch": r.get("free_lane_mismatch") or None,
                "decision_id": r.get("decision_id") or None,
                "decision_seal": r.get("decision_seal") or None,
                "decision_expires_at_utc": r.get("decision_expires_at_utc") or None,
                "prompt_tokens": r.get("prompt_tokens") or None,
                "output_tokens": r.get("output_tokens") or None,
                "wall_clock_s": r.get("wall_clock_s") or None,
                "pass": r.get("pass") if r.get("pass") in ("true", "false") else None,
                "verdict_by": r.get("verdict_by") or None,
                "verdict_at_utc": r.get("verdict_at_utc") or None,
                "refusal_code": r.get("refusal_code") or None,
            })
        return {
            "schema": CHECKER_EXPORT_SCHEMA,
            "exported_at_utc": _utc_iso(),
            "ledger_status": data["status"],
            "ledger_reason": data.get("reason"),
            "record_count": len(records),
            "records": records,
            "derived_promotion": data["promotion"],
            "note": "Independent checkers must verify against 'records', not 'derived_promotion'.",
        }
