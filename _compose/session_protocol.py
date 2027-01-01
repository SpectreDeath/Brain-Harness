"""Versioned session protocol and slash commands as declared data (Item 1, kilo #8).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Single engine protocol: versioned message envelopes (``PROTOCOL_VERSION = "1.0"``),
  closed-set fields; version mismatch, unknown keys, or policy-flip keys fail closed
  (never silent downgrade).
* Sessions bind ``session_id``, ``history_digest``, ``agent_definition_digest``,
  ``endpoint``, and ``config_sha256``. Resume after config/agent/history drift re-asks.
  Investigation-class sessions NEVER resume onto an external endpoint (locality strictly
  from declared ``endpoint_record``, never label prefix).
* Fork creates a new ``session_id``, marks ``fork_diverged=True``, and clears inherited
  receipts (a fork can never claim its parent's receipt).
* Slash commands are Markdown files with closed-set frontmatter (``name``, ``description``,
  ``agent``, ``model``, ``subtask``), parsed as inert data, never executed. Unknown command,
  unknown agent, policy-flip key, or non-bool ``subtask`` fails closed (never default-to-Code).
* Unkeyed SHA-256 tamper-evident ``session_seal`` (``sess:<sha256>``; never claimed tamper-proof),
  registered in ``record_binding_guard.FAVOURABLE_SURFACE_REGISTRY``, ``absence_claimable: False``.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from . import agents_registry as ar
from . import model_registry as mr
from .record_binding_guard import guard_favourable_verdict

SCHEMA = "compose_core.session_protocol/1"
PROTOCOL_VERSION = "1.0"
SEAL_PREFIX = "sess:"
VALID_OPS = frozenset({"create", "resume", "fork", "rename", "status"})
KNOWN_ENVELOPE_KEYS = frozenset({"version", "op", "session_id", "payload"})
POLICY_FLIP_KEYS = frozenset({
    "bypass_engine", "skip_evaluator", "allow_downgrade", "allow_all", "allow_external_investigation",
    "inherit_parent_receipts", "ignore_drift", "default_to_code",
})
KNOWN_COMMAND_KEYS = frozenset({"name", "description", "agent", "model", "subtask"})
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,79}$")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_session_seal(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "session_seal"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return SEAL_PREFIX + _sha256_text(canon)


def _is_external_ep(endpoint_record: dict[str, Any] | None) -> bool:
    if isinstance(endpoint_record, dict):
        return not (
            endpoint_record.get("kind") == "local"
            and endpoint_record.get("transport") == "loopback_http"
            and endpoint_record.get("may_train") is False
        )
    return True


_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")
_VALID_DATA_CLASSES = frozenset({"general", "investigation"})


def _find_policy_flip_nested(node: Any) -> str | None:
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(k, str) and k in POLICY_FLIP_KEYS:
                return k
            hit = _find_policy_flip_nested(v)
            if hit:
                return hit
    elif isinstance(node, list):
        for item in node:
            hit = _find_policy_flip_nested(item)
            if hit:
                return hit
    return None


def validate_envelope(envelope: Any) -> tuple[bool, str | None]:
    if not isinstance(envelope, dict):
        return False, "envelope_not_object"
    nested_flip = _find_policy_flip_nested(envelope)
    if nested_flip:
        return False, f"policy_flip_key:{nested_flip}"
    unk = sorted(str(k) for k in envelope if k not in KNOWN_ENVELOPE_KEYS)
    if unk:
        return False, f"unknown_envelope_key:{','.join(unk)}"
    if envelope.get("version") != PROTOCOL_VERSION:
        return False, "protocol_version_mismatch"
    op = envelope.get("op")
    if not isinstance(op, str) or op not in VALID_OPS:
        return False, "unknown_protocol_op"
    sid = envelope.get("session_id")
    if not isinstance(sid, str) or not _SAFE_ID_RX.match(sid) or ".." in sid:
        return False, "invalid_session_id"
    if not isinstance(envelope.get("payload", {}), dict):
        return False, "payload_not_object"
    return True, None


def _canon_id(raw: str) -> str:
    """Single canonicalization matching subagent_worktree: strip + lowercase."""
    return raw.strip().lower()


def _endpoint_matches_record(endpoint: str, endpoint_record: dict[str, Any] | None) -> tuple[bool, str | None]:
    """Bind endpoint string to declared endpoint_record label and locality."""
    ep_norm = _canon_id(endpoint)
    if endpoint_record is None:
        return True, None
    if not isinstance(endpoint_record, dict):
        return False, "invalid_endpoint_record"
    rec_label = endpoint_record.get("label")
    if isinstance(rec_label, str) and rec_label.strip() and _canon_id(rec_label) != ep_norm:
        return False, "endpoint_record_label_mismatch"
    if ep_norm.startswith(("local", "loopback", "127.0.0.1")) and _is_external_ep(endpoint_record):
        return False, "endpoint_label_contradicts_locality"
    return True, None


def create_session(
    *,
    session_id: str,
    name: str,
    data_class: str,
    agent: str,
    agent_definition_digest: str,
    endpoint: str,
    endpoint_record: dict[str, Any] | None,
    config_sha256: str,
    history_digest: str,
    available_agents: dict[str, dict[str, Any]] | None = None,
    available_endpoints: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not isinstance(session_id, str) or not _SAFE_ID_RX.match(session_id) or ".." in session_id:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "invalid_session_id", "absence_claimable": False}
    if not isinstance(data_class, str) or data_class not in _VALID_DATA_CLASSES:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "invalid_data_class", "absence_claimable": False}
    if not isinstance(agent, str) or not agent.strip():
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "invalid_agent", "absence_claimable": False}
    if not isinstance(endpoint, str) or not endpoint.strip():
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "invalid_endpoint", "absence_claimable": False}
    for dname, dval in (("agent_definition_digest", agent_definition_digest), ("config_sha256", config_sha256), ("history_digest", history_digest)):
        if not isinstance(dval, str) or not _HEX64_RX.match(dval):
            return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": f"invalid_{dname}", "absence_claimable": False}
    # Registry binding is NOT opt-in: both registries are required (absent or empty refuses).
    if not isinstance(available_agents, dict) or not available_agents:
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "agent_registry_required", "absence_claimable": False}
    ag_map = {_canon_id(k): v for k, v in available_agents.items() if isinstance(k, str)}
    ag_rec = ag_map.get(_canon_id(agent))
    if not isinstance(ag_rec, dict):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "unknown_agent", "absence_claimable": False}
    if ag_rec.get("definition_digest") != agent_definition_digest:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "agent_registry_digest_mismatch", "absence_claimable": False}
    if not isinstance(available_endpoints, dict) or not available_endpoints:
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "endpoint_registry_required", "absence_claimable": False}
    ep_map = {_canon_id(k): v for k, v in available_endpoints.items() if isinstance(k, str)}
    if _canon_id(endpoint) not in ep_map:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "unknown_endpoint", "absence_claimable": False}
    if endpoint_record is None:
        endpoint_record = ep_map[_canon_id(endpoint)]
    ok_ep, ep_err = _endpoint_matches_record(endpoint, endpoint_record)
    if not ok_ep:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": ep_err, "absence_claimable": False}
    if data_class != "general" and _is_external_ep(endpoint_record):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "investigation_external_absolute_deny", "absence_claimable": False}
    rec: dict[str, Any] = {
        "schema": SCHEMA,
        "ok": True,
        "version": PROTOCOL_VERSION,
        "session_id": session_id,
        "name": str(name or session_id)[:120],
        "data_class": data_class,
        "agent": agent.strip(),
        "agent_definition_digest": agent_definition_digest,
        "endpoint": endpoint.strip(),
        "config_sha256": config_sha256,
        "history_digest": history_digest,
        "parent_session_id": None,
        "fork_diverged": False,
        "receipts": [],
        "seal_kind": "unkeyed_sha256_tamper_evident",
        "seal_trust": "unkeyed_seal_only",
        "verdict": "complete",
        "reason": None,
        "absence_claimable": False,
    }
    rec["verdict"], _r, _l, _red = guard_favourable_verdict(
        surface="session_protocol",
        candidate_verdict=rec["verdict"],
        records={"session_id": session_id, "history_digest": history_digest, "config_sha256": config_sha256},
        declared_label=None,
        unknown_verdict="unknown",
        blocked_verdict="blocked",
        require_non_empty=True,
        check_text_polarity=False,
    )
    rec["session_seal"] = compute_session_seal(rec)
    return rec


def resume_session(
    session: dict[str, Any],
    *,
    current_config_sha256: str,
    current_agent_definition_digest: str,
    current_history_digest: str,
    target_endpoint_record: dict[str, Any] | None,
    target_endpoint: str | None = None,
    ledger_store: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not isinstance(session, dict) or session.get("session_seal") != compute_session_seal(session):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "session_seal_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if not isinstance(target_endpoint, str) or not target_endpoint.strip():
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "target_endpoint_required", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    ok_ep, ep_err = _endpoint_matches_record(target_endpoint, target_endpoint_record)
    if not ok_ep:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": ep_err, "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    sess_ep = session.get("endpoint")
    if not isinstance(sess_ep, str) or _canon_id(sess_ep) != _canon_id(target_endpoint):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "session_endpoint_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if session.get("data_class") != "general" and _is_external_ep(target_endpoint_record):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "investigation_external_absolute_deny", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if session.get("config_sha256") != current_config_sha256:
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "session_config_drift_reask", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if session.get("agent_definition_digest") != current_agent_definition_digest:
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "session_agent_drift_reask", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if session.get("history_digest") != current_history_digest:
        return {"schema": SCHEMA, "ok": False, "verdict": "unknown", "reason": "session_history_drift_reask", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    # Resealed-record honesty: unkeyed seal alone demotes to partial unless ledger_store confirms data_class + seal.
    sid = session.get("session_id")
    if isinstance(ledger_store, dict) and isinstance(sid, str):
        stored = ledger_store.get(_canon_id(sid)) or ledger_store.get(sid)
        if not isinstance(stored, dict):
            return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "session_not_in_ledger_store", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        if stored.get("data_class") != session.get("data_class") or stored.get("session_seal") != session.get("session_seal"):
            return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "session_ledger_record_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
        return {"schema": SCHEMA, "ok": True, "verdict": "complete", "reason": None, "session": session, "seal_trust": "ledger_bound", "absence_claimable": False}
    return {"schema": SCHEMA, "ok": True, "verdict": "partial", "reason": "unkeyed_seal_only", "session": session, "seal_trust": "unkeyed_seal_only", "absence_claimable": False}


def fork_session(parent: dict[str, Any], *, new_session_id: str, new_name: str = "") -> dict[str, Any]:
    if not isinstance(parent, dict) or parent.get("session_seal") != compute_session_seal(parent):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "session_seal_mismatch", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    if not isinstance(new_session_id, str) or not _SAFE_ID_RX.match(new_session_id) or ".." in new_session_id:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "invalid_session_id", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    parent_sid = parent.get("session_id")
    if isinstance(parent_sid, str) and _canon_id(new_session_id) == _canon_id(parent_sid):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "fork_same_id_refused", "seal_trust": "unkeyed_seal_only", "absence_claimable": False}
    child = {
        **{k: v for k, v in parent.items() if k != "session_seal"},
        "session_id": new_session_id,
        "name": (new_name or f"fork-of-{parent.get('session_id')}")[:120],
        "parent_session_id": parent.get("session_id"),
        "fork_diverged": True,
        "seal_trust": "unkeyed_seal_only",
        "verdict": "partial",  # Never inherit parent complete verdict.
        "reason": "fork_diverged",
        "receipts": [],  # Fork NEVER inherits parent receipts.
    }
    child["session_seal"] = compute_session_seal(child)
    return {"schema": SCHEMA, "ok": True, "verdict": "complete", "reason": None, "session": child, "seal_trust": "unkeyed_seal_only", "absence_claimable": False}


def parse_command_markdown(
    md_text: str,
    *,
    available_agents: dict[str, dict[str, Any]],
    endpoint_record: dict[str, Any] | None = None,
    discovered_ids: set[str] | frozenset[str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Parse a slash-command Markdown file as inert declared data (never executed)."""
    if not isinstance(md_text, str) or not md_text.startswith("---"):
        return None, "missing_frontmatter"
    parts = md_text.split("---", 2)
    if len(parts) < 3:
        return None, "unclosed_frontmatter"
    fm, err = ar._parse_frontmatter_json_or_kv(parts[1])
    if err or fm is None:
        return None, err or "malformed_frontmatter"
    flip = sorted(k for k in fm if k in POLICY_FLIP_KEYS)
    if flip:
        return None, f"policy_flip_key:{','.join(flip)}"
    unk = sorted(str(k) for k in fm if k not in KNOWN_COMMAND_KEYS)
    if unk:
        return None, f"unknown_command_key:{','.join(unk)}"
    name = fm.get("name")
    if not isinstance(name, str) or not _SAFE_ID_RX.match(name):
        return None, "invalid_command_name"
    desc = fm.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return None, "invalid_command_description"
    agent_name = fm.get("agent")
    if not isinstance(agent_name, str) or agent_name not in available_agents:
        return None, "unknown_command_agent"
    subtask = fm.get("subtask", False)
    if type(subtask) is not bool:
        return None, "invalid_command_subtask"
    model = fm.get("model")
    if model is not None:
        if not isinstance(model, str) or not model.strip():
            return None, "invalid_command_model"
        if endpoint_record is None:
            return None, "command_model_requires_endpoint_record"
        ok_m, m_err = mr.is_model_allowed_on_endpoint(endpoint_record, model, discovered_ids=discovered_ids)
        if not ok_m:
            return None, m_err
    return {
        "schema": SCHEMA,
        "name": name,
        "description": desc.strip()[:300],
        "agent": agent_name,
        "model": model.strip() if isinstance(model, str) else None,
        "subtask": subtask,
        "prompt": parts[2].strip()[:4000],
        "absence_claimable": False,
    }, None


def session_protocol_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {"schema": SCHEMA, "verdict": "complete", "reason": None, "absence_claimable": False},
            "partial": {"schema": SCHEMA, "verdict": "partial", "reason": "fork_diverged", "absence_claimable": False},
            "unknown": {"schema": SCHEMA, "verdict": "unknown", "reason": "session_config_drift_reask", "absence_claimable": False},
            "blocked": {"schema": SCHEMA, "verdict": "blocked", "reason": "protocol_version_mismatch", "absence_claimable": False},
        },
    }
