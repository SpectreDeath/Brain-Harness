"""Pure-stdlib persistent Human Approval Inbox store for kinetic action gating."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .io_guard import ComposeFailure, canonical_json, sha256_hex, utc_now_iso

APPROVAL_STORE_SCHEMA = "compose_core.approval_store/1"


def _call_fingerprint(call: dict[str, Any]) -> str:
    core = {
        "action_id": str(call.get("action_id") or ""),
        "params": call.get("params") if isinstance(call.get("params"), dict) else {},
        "caller": str(call.get("caller") or ""),
    }
    return sha256_hex(canonical_json(core))


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


class ApprovalStore:
    """Tracks submitted kinetic calls and persisted human approval/deny decisions."""

    def __init__(self, workspace_root: Path, store_path: str | Path | None = None) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.store_path = Path(store_path).resolve() if store_path is not None else None
        self.submitted: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if self.store_path is None or not self.store_path.is_file():
            return
        doc = json.loads(self.store_path.read_text(encoding="utf-8"))
        if isinstance(doc, dict):
            self.submitted = list(doc.get("submitted") or [])
            self.decisions = list(doc.get("decisions") or [])

    def _save(self) -> bool:
        if self.store_path is None:
            return False
        _atomic_write_json(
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
