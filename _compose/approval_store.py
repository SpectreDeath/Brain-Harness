"""Pure-stdlib persistent Human Approval Inbox store for kinetic action gating."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Callable

from .io_guard import Budgets, ComposeFailure, atomic_write_json, bounded_read_json, canonical_json, parse_json_stdout, sha256_hex, utc_now_iso

APPROVAL_STORE_SCHEMA = "compose_core.approval_store/1"
ActionEvaluator = Callable[[Path, dict[str, Any], Path], dict[str, Any]]
_DEFAULT_FIXTURE_RELDIR = Path("harness-portal-hub") / "fixtures" / "acme_silos"


def eval_portal_action(
    workspace_root: Path,
    call: dict[str, Any],
    catalog_path: Path,
    *,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    """Evaluate a kinetic action call via ``harness-portal-hub`` CLI seam."""
    portal_cli = workspace_root / "harness-portal-hub" / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
    with tempfile.TemporaryDirectory(prefix="compose_eval_act_") as tmpdir:
        call_file = Path(tmpdir) / "call.json"
        call_file.write_text(json.dumps(call, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(portal_cli), "eval-action", str(call_file), "--catalog", str(catalog_path)],
            cwd=str(workspace_root / "harness-portal-hub"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_seconds,
        )
    if proc.returncode != 0:
        raise ComposeFailure("io", f"portal_cli eval-action failed: {proc.stderr or proc.stdout}", operation="portal_eval_action")
    return parse_json_stdout(proc.stdout, label="eval_portal_action", operation="portal_eval_action")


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
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.store_path = Path(store_path).resolve() if store_path is not None else None
        self._evaluator: ActionEvaluator = evaluator or eval_portal_action
        default_silos = self.workspace_root / _DEFAULT_FIXTURE_RELDIR
        self.catalog_path = Path(catalog_path).resolve() if catalog_path is not None else (default_silos / "acme_kinetic_catalog.json")
        self.calls_path = Path(calls_path).resolve() if calls_path is not None else (default_silos / "acme_kinetic_calls.json")
        self._fixture_evaluated: list[dict[str, Any]] | None = None
        self.submitted: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if self.store_path is None or not self.store_path.is_file():
            return
        doc = bounded_read_json(self.store_path, Budgets().max_bytes, operation="approval_store_load")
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
        self.submitted.append(entry)
        self._save()
        return entry

    def record_decision(self, call: dict[str, Any], decision_payload: dict[str, Any]) -> dict[str, Any]:
        """Record an operator decision (ALLOW_APPROVED / DENY) with anti-self-approval, optional 3-party separation, and dissent retention."""
        fp = _call_fingerprint(call)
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
            raise ComposeFailure("access", "Independent risk_reviewer is required when require_independent_review=True", operation="approval_store_record_decision")
        if risk_reviewer:
            if risk_reviewer.lower() in (caller.lower(), reviewer.lower()):
                raise ComposeFailure(
                    "access",
                    f"Risk reviewer {risk_reviewer!r} must be distinct from caller {caller!r} and reviewer {reviewer!r}",
                    operation="approval_store_record_decision",
                )
            if approved and risk_rec == "do-not-proceed":
                raise ComposeFailure("access", "Cannot approve action when independent risk review recommends 'do-not-proceed'", operation="approval_store_record_decision")

        rec = {
            "fingerprint": fp,
            "action_id": str(call.get("action_id") or ""),
            "caller": caller,
            "approved": approved,
            "reviewer": reviewer,
            "risk_reviewer": risk_reviewer or None,
            "risk_recommendation": risk_rec or None,
            "dissent": str(decision_payload.get("dissent") or "").strip() or None,
            "decision": str(decision_payload.get("decision") or "DENY"),
            "action_audit_id": str(decision_payload.get("action_audit_id") or ""),
            "evidence_id": decision_payload.get("evidence_id"),
            "decided_at_utc": utc_now_iso(),
            "call": call,
        }
        self.decisions.append(rec)
        for item in self.submitted:
            if item.get("fingerprint") == fp and item.get("status") == "pending":
                item["status"] = "resolved"
                item["resolved_decision"] = rec["decision"]
        self._save()
        return rec

    def list_state(self, fixture_evaluated: list[dict[str, Any]]) -> dict[str, Any]:
        """Merge fixture-evaluated calls + submitted calls, filtering out already-resolved items from pending."""
        resolved_fps = {str(d.get("fingerprint") or "") for d in self.decisions}
        seen_fps: set[str] = set()
        merged_evaluated: list[dict[str, Any]] = []

        for source_item in [*fixture_evaluated, *self.submitted]:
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
            "decision_count": len(self.decisions),
            "decisions": list(reversed(self.decisions)),
        }

    def _evaluate_fixture_calls(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        if self._fixture_evaluated is not None and not force_refresh:
            return self._fixture_evaluated
        if not self.calls_path.is_file():
            self._fixture_evaluated = []
            return self._fixture_evaluated
        calls = bounded_read_json(self.calls_path, Budgets().max_bytes, operation="approval_store_fixtures")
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
        self._fixture_evaluated = evaluated
        return evaluated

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

    def decide_call(self, call: dict[str, Any], *, approved: bool, reviewer: str = "operator") -> dict[str, Any]:
        """Record an operator approval/denial decision against a kinetic action call."""
        if approved:
            updated_call = {**call, "human_approved": True, "reviewer": reviewer}
            env = self._evaluator(self.workspace_root, updated_call, self.catalog_path)
            data = env["facets"]["kinetic_action"]["data"]
            res = {
                "schema": "compose_core.approval_decision/1",
                "approved": True,
                "reviewer": reviewer,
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
            "decision": "DENY",
            "action_audit_id": "act:" + sha256_hex(canonical_json(deny_core)),
            "reason": deny_core["reason"],
            "persisted": self.persisted,
        }
        self.record_decision(call, res)
        return res
