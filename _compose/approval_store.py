"""Pure-stdlib persistent Human Approval Inbox store for kinetic action gating."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
from typing import Any, Callable

from .dag_runner import StepExecutor, invoke_harness_cli
from .io_guard import Budgets, ComposeFailure, atomic_write_json, bounded_read_json, canonical_json, sha256_hex, utc_now_iso
from .runtime_settings import SettingsRegistry

APPROVAL_STORE_SCHEMA = "compose_core.approval_store/1"
ActionEvaluator = Callable[[Path, dict[str, Any], Path], dict[str, Any]]
_DEFAULT_FIXTURE_RELDIR = Path("harness-portal-hub") / "fixtures" / "acme_silos"


def eval_portal_action(
    workspace_root: Path,
    call: dict[str, Any],
    catalog_path: Path,
    *,
    timeout_seconds: int = 30,
    budgets: Budgets | None = None,
    settings: SettingsRegistry | None = None,
    executor: StepExecutor | None = None,
) -> dict[str, Any]:
    """Evaluate a kinetic action call via ``harness-portal-hub`` CLI seam."""
    policy = SettingsRegistry.coerce_policy(settings, budgets=budgets)
    eff_timeout = timeout_seconds if (budgets is None and settings is None) else policy.budgets.step_timeout_seconds
    eff_budgets = Budgets(
        max_bytes=policy.budgets.max_bytes,
        max_steps=policy.budgets.max_steps,
        step_timeout_seconds=eff_timeout,
    )
    with tempfile.TemporaryDirectory(prefix="compose_eval_act_") as tmpdir:
        call_file = Path(tmpdir) / "call.json"
        call_file.write_text(json.dumps(call, ensure_ascii=False), encoding="utf-8")
        return invoke_harness_cli(
            workspace_root,
            "harness-portal-hub",
            ["eval-action", str(call_file), "--catalog", str(catalog_path)],
            budgets=eff_budgets,
            executor=executor,
            operation="portal_eval_action",
            label="eval_portal_action",
        )


def _validate_governance_policy(
    call: dict[str, Any],
    decision_payload: dict[str, Any],
) -> tuple[str, str, bool, str, str, str | None]:
    """Validate anti-self-approval and optional 3-party separation rules before decision execution."""
    caller = str(call.get("caller") or "agent").strip()
    reviewer = str(decision_payload.get("reviewer") or "operator").strip()
    approved = bool(decision_payload.get("approved", False))
    if approved and reviewer.lower() == caller.lower():
        raise ComposeFailure(
            "access",
            f"Conflict of interest: caller {caller!r} cannot self-approve kinetic action",
            operation="approval_store_record_decision",
        )

    risk_reviewer = str(decision_payload.get("risk_reviewer") or "").strip()
    risk_rec = str(decision_payload.get("risk_recommendation") or "").strip().lower()
    require_indep = bool(decision_payload.get("require_independent_review", False))
    if require_indep and not risk_reviewer:
        raise ComposeFailure(
            "access",
            "Independent risk_reviewer is required when require_independent_review=True",
            operation="approval_store_record_decision",
        )
    if risk_reviewer:
        if risk_reviewer.lower() in (caller.lower(), reviewer.lower()):
            raise ComposeFailure(
                "access",
                f"Risk reviewer {risk_reviewer!r} must be distinct from caller {caller!r} and reviewer {reviewer!r}",
                operation="approval_store_record_decision",
            )
        if approved and risk_rec == "do-not-proceed":
            raise ComposeFailure(
                "access",
                "Cannot approve action when independent risk review recommends 'do-not-proceed'",
                operation="approval_store_record_decision",
            )
    dissent = str(decision_payload.get("dissent") or "").strip() or None
    return caller, reviewer, approved, risk_reviewer, risk_rec, dissent


def _call_fingerprint(call: dict[str, Any]) -> str:
    core = {
        "action_id": str(call.get("action_id") or ""),
        "params": call.get("params") if isinstance(call.get("params"), dict) else {},
        "caller": str(call.get("caller") or ""),
    }
    return sha256_hex(canonical_json(core))


class ApprovalStore:
    """Tracks submitted kinetic calls and persisted human approval/deny decisions."""

    def __init__(
        self,
        workspace_root: Path,
        store_path: str | Path | None = None,
        *,
        evaluator: ActionEvaluator | None = None,
        catalog_path: str | Path | None = None,
        calls_path: str | Path | None = None,
        budgets: Budgets | None = None,
        settings: SettingsRegistry | None = None,
        executor: StepExecutor | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.store_path = Path(store_path).resolve() if store_path is not None else None
        self._budgets = SettingsRegistry.coerce_policy(settings, budgets=budgets).budgets
        self._executor = executor
        if evaluator is not None:
            self._evaluator: ActionEvaluator = evaluator
        else:
            self._evaluator = lambda ws_root, call_obj, cat_path: eval_portal_action(
                ws_root,
                call_obj,
                cat_path,
                budgets=self._budgets,
                executor=self._executor,
            )
        default_silos = self.workspace_root / _DEFAULT_FIXTURE_RELDIR
        self.catalog_path = Path(catalog_path).resolve() if catalog_path is not None else (default_silos / "acme_kinetic_catalog.json")
        self.calls_path = Path(calls_path).resolve() if calls_path is not None else (default_silos / "acme_kinetic_calls.json")
        self._fixture_evaluated: list[dict[str, Any]] | None = None
        self.submitted: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self._lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        if self.store_path is None or not self.store_path.is_file():
            return
        doc = bounded_read_json(self.store_path, self._budgets.max_bytes, operation="approval_store_load")
        if isinstance(doc, dict):
            self.submitted = list(doc.get("submitted") or [])
            self.decisions = list(doc.get("decisions") or [])

    def _save(self) -> bool:
        if self.store_path is None:
            return False
        atomic_write_json(
            self.store_path,
            {
                "schema": APPROVAL_STORE_SCHEMA,
                "updated_at_utc": utc_now_iso(),
                "submitted": self.submitted,
                "decisions": self.decisions,
            },
        )
        return True

    @property
    def persisted(self) -> bool:
        return self.store_path is not None

    def submit(self, call: dict[str, Any], evaluation: dict[str, Any]) -> dict[str, Any]:
        """Store an evaluated kinetic action submission and persist if backed by disk."""
        data = evaluation["facets"]["kinetic_action"]["data"]
        decision = str(data["decision"])
        now_utc = utc_now_iso()
        entry_body = {
            "submitted_at_utc": now_utc,
            "call": call,
            "decision": decision,
            "action_audit_id": str(data["action_audit_id"]),
            "evidence_id": str(evaluation["evidence_id"]),
        }
        entry = {
            "entry_id": "apr:" + sha256_hex(canonical_json(entry_body)),
            "fingerprint": _call_fingerprint(call),
            "status": "pending" if decision == "REQUIRE_HUMAN_APPROVAL" else "resolved",
            **entry_body,
            "envelope": evaluation,
        }
        with self._lock:
            self.submitted.append(entry)
            self._save()
        return entry

    def record_decision(self, call: dict[str, Any], decision_payload: dict[str, Any]) -> dict[str, Any]:
        """Record an operator decision (ALLOW_APPROVED / DENY) with anti-self-approval, optional 3-party separation, and dissent retention."""
        fp = _call_fingerprint(call)
        caller, reviewer, approved, risk_reviewer, risk_rec, dissent = _validate_governance_policy(call, decision_payload)

        rec = {
            "fingerprint": fp,
            "action_id": str(call.get("action_id") or ""),
            "caller": caller,
            "approved": approved,
            "reviewer": reviewer,
            "risk_reviewer": risk_reviewer or None,
            "risk_recommendation": risk_rec or None,
            "dissent": dissent,
            "decision": str(decision_payload.get("decision") or "DENY"),
            "action_audit_id": str(decision_payload.get("action_audit_id") or ""),
            "evidence_id": decision_payload.get("evidence_id"),
            "decided_at_utc": utc_now_iso(),
            "call": call,
        }
        with self._lock:
            self.decisions.append(rec)
            for item in self.submitted:
                if item.get("fingerprint") == fp and item.get("status") == "pending":
                    item["status"] = "resolved"
                    item["resolved_decision"] = rec["decision"]
            self._save()
        return rec

    def list_state(self, fixture_evaluated: list[dict[str, Any]]) -> dict[str, Any]:
        """Merge fixture-evaluated calls + submitted calls, filtering out already-resolved items from pending."""
        with self._lock:
            resolved_fps = {str(d.get("fingerprint") or "") for d in self.decisions}
            submitted_copy = list(self.submitted)
            decisions_rev = list(reversed(self.decisions))

        seen_fps: set[str] = set()
        merged_evaluated: list[dict[str, Any]] = []

        for source_item in [*fixture_evaluated, *submitted_copy]:
            call = source_item.get("call") if isinstance(source_item.get("call"), dict) else {}
            fp = str(source_item.get("fingerprint") or _call_fingerprint(call))
            item = {**source_item, "fingerprint": fp}
            merged_evaluated.append(item)
            seen_fps.add(fp)

        pending: list[dict[str, Any]] = []
        pending_fps: set[str] = set()
        for idx, item in enumerate(merged_evaluated):
            fp = item["fingerprint"]
            if item.get("decision") == "REQUIRE_HUMAN_APPROVAL" and fp not in resolved_fps and fp not in pending_fps:
                pending_fps.add(fp)
                pending.append({"index": idx, **item})

        return {
            "schema": "compose_core.approval_queue/1",
            "persisted": self.persisted,
            "pending_count": len(pending),
            "pending": pending,
            "evaluated": merged_evaluated,
            "decision_count": len(decisions_rev),
            "decisions": decisions_rev,
        }

    def _evaluate_fixture_calls(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if self._fixture_evaluated is not None and not force_refresh:
                return list(self._fixture_evaluated)
        if not self.calls_path.is_file():
            with self._lock:
                self._fixture_evaluated = []
            return []
        calls = bounded_read_json(self.calls_path, self._budgets.max_bytes, operation="approval_store_fixtures")
        evaluated: list[dict[str, Any]] = []
        for idx, call in enumerate(calls):
            env = self._evaluator(self.workspace_root, call, self.catalog_path)
            data = env["facets"]["kinetic_action"]["data"]
            evaluated.append({
                "index": idx,
                "call": call,
                "decision": data["decision"],
                "action_audit_id": data["action_audit_id"],
                "evidence_id": env["evidence_id"],
                "opinion": data.get("opinion"),
                "confidence_interval": data.get("confidence_interval"),
                "envelope": env,
            })
        with self._lock:
            self._fixture_evaluated = evaluated
            return list(evaluated)

    def load_queue(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """Evaluate default kinetic calls and return merged pending/resolved queue state."""
        return self.list_state(self._evaluate_fixture_calls(force_refresh=force_refresh))

    def submit_call(self, call: dict[str, Any]) -> dict[str, Any]:
        """Evaluate and enqueue an incoming kinetic action call."""
        env = self._evaluator(self.workspace_root, call, self.catalog_path)
        entry = self.submit(call, env)
        state = self.list_state(self._evaluate_fixture_calls())
        return {
            "schema": "compose_core.approval_submit/1",
            "persisted": self.persisted,
            "entry": entry,
            "pending_count": state["pending_count"],
        }

    def decide_call(
        self,
        call: dict[str, Any],
        *,
        approved: bool,
        reviewer: str = "operator",
        risk_reviewer: str | None = None,
        risk_recommendation: str | None = None,
        require_independent_review: bool = False,
        dissent: str | None = None,
    ) -> dict[str, Any]:
        """Validate governance separation, then record an operator approval/denial decision."""
        gov_payload = {
            "approved": bool(approved),
            "reviewer": reviewer,
            "risk_reviewer": risk_reviewer,
            "risk_recommendation": risk_recommendation,
            "require_independent_review": require_independent_review,
            "dissent": dissent,
        }
        # Enforce conflict-of-interest and 3-party policy BEFORE invoking external evaluator.
        _validate_governance_policy(call, gov_payload)
        if approved:
            updated_call = {**call, "human_approved": True, "reviewer": reviewer}
            env = self._evaluator(self.workspace_root, updated_call, self.catalog_path)
            data = env["facets"]["kinetic_action"]["data"]
            res = {
                "schema": "compose_core.approval_decision/1",
                "approved": True,
                "reviewer": reviewer,
                "risk_reviewer": risk_reviewer,
                "risk_recommendation": risk_recommendation,
                "require_independent_review": require_independent_review,
                "dissent": dissent,
                "decision": data["decision"],
                "action_audit_id": data["action_audit_id"],
                "evidence_id": env["evidence_id"],
                "envelope": env,
                "persisted": self.persisted,
            }
            self.record_decision(call, res)
            return res
        deny_core = {
            "action_id": str(call.get("action_id") or ""),
            "caller": str(call.get("caller") or "agent"),
            "decision": "DENY",
            "reviewer": reviewer,
            "approved": False,
            "reason": f"Rejected by human operator {reviewer!r}",
        }
        res = {
            "schema": "compose_core.approval_decision/1",
            "approved": False,
            "reviewer": reviewer,
            "risk_reviewer": risk_reviewer,
            "risk_recommendation": risk_recommendation,
            "require_independent_review": require_independent_review,
            "dissent": dissent,
            "decision": "DENY",
            "action_audit_id": "act:" + sha256_hex(canonical_json(deny_core)),
            "reason": deny_core["reason"],
            "persisted": self.persisted,
        }
        self.record_decision(call, res)
        return res
