"""Pure-stdlib Typed Kinetic Action Gate ('Verbs') replacing raw SQL writes with permission/risk-gated actions."""

from __future__ import annotations

from typing import Any

from .connectors import scrub_uri_credentials
from .envelope import make_envelope
from .io_guard import TargetFailure, canonical_json, sha256_hex
from .opinions import Opinion, gate_opinion

VALID_RISK_TIERS = frozenset({"read_only", "auto_with_undo", "human_approval_gate"})
FORBIDDEN_RAW_VERBS = frozenset({"raw_sql", "exec_sql", "execute_sql", "drop_table", "shell_exec", "eval_code"})


def audit_action_catalog(actions: list[dict[str, Any]], *, target_path: str = "<kinetic_catalog>") -> dict[str, Any]:
    """Validate typed kinetic action verbs: zero raw write SQL, valid risk tiers, permissions & undo support."""
    if not isinstance(actions, list) or not actions:
        raise TargetFailure("malformed", "Kinetic action catalog must be a non-empty JSON list", operation="audit_action_catalog")

    violations: list[str] = []
    seen_ids: set[str] = set()
    validated_ids: list[str] = []

    for idx, act in enumerate(actions):
        if not isinstance(act, dict):
            violations.append(f"actions[{idx}] must be a JSON object")
            continue
        aid = str(act.get("action_id") or "").strip()
        target_obj = str(act.get("target_object") or "").strip()
        risk_tier = str(act.get("risk_tier") or "").strip().lower()
        req_perms = [str(p).strip() for p in (act.get("required_permissions") or []) if str(p).strip()]
        req_params = act.get("required_params")

        if not aid:
            violations.append(f"actions[{idx}] missing action_id")
            continue
        if aid in seen_ids:
            violations.append(f"Duplicate action_id {aid!r}")
        seen_ids.add(aid)

        if aid.lower() in FORBIDDEN_RAW_VERBS or bool(act.get("allows_raw_sql", False)):
            violations.append(f"Action {aid!r} violates typed verb boundary (raw write SQL / shell execution forbidden)")
        if not target_obj:
            violations.append(f"Action {aid!r} missing target_object")
        if risk_tier not in VALID_RISK_TIERS:
            violations.append(f"Action {aid!r} has invalid risk_tier {risk_tier!r}")
        if not req_perms:
            violations.append(f"Action {aid!r} must declare non-empty required_permissions")
        if not isinstance(req_params, (dict, list)):
            violations.append(f"Action {aid!r} must declare required_params schema")
        if risk_tier == "auto_with_undo" and act.get("undo_supported") is False:
            violations.append(f"Action {aid!r} declares auto_with_undo but undo_supported=False")
        validated_ids.append(aid)

    data = {
        "action_count": len(actions),
        "action_ids": validated_ids,
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_kinetic_catalog",
        facets={"kinetic_catalog": {"state": "available", "data": data}},
    )


def _scrub_params(params: dict[str, Any]) -> dict[str, Any]:
    return {str(k): scrub_uri_credentials(v) if isinstance(v, str) else v for k, v in params.items()}


def evaluate_kinetic_action(
    call: dict[str, Any],
    catalog: list[dict[str, Any]],
    *,
    target_path: str = "<kinetic_action>",
) -> dict[str, Any]:
    """Evaluate a proposed typed kinetic action against catalog contracts, caller permissions, params & risk tier."""
    if not isinstance(call, dict):
        raise TargetFailure("malformed", "Kinetic action call must be a JSON object", operation="evaluate_kinetic_action")
    if not isinstance(catalog, list):
        raise TargetFailure("malformed", "Kinetic catalog must be a JSON list", operation="evaluate_kinetic_action")

    action_id = str(call.get("action_id") or "").strip()
    caller = str(call.get("caller") or "agent").strip()
    caller_perms = {str(p).strip() for p in (call.get("caller_permissions") or []) if str(p).strip()}
    raw_params = call.get("params") if isinstance(call.get("params"), dict) else {}
    sanitized_params = _scrub_params(raw_params)
    evidence_refs = [str(r).strip() for r in (call.get("evidence_refs") or []) if str(r).strip()]
    human_approved = bool(call.get("human_approved", False))
    raw_op = call.get("opinion") or call.get("answerability_opinion")
    call_op = Opinion.from_dict(raw_op) if isinstance(raw_op, dict) and {"b", "d", "u"}.issubset(raw_op.keys()) else None
    interval_gate = gate_opinion(call_op, b_min=0.65, u_max=0.35, p_max=0.35) if call_op is not None else None

    by_id = {str(a.get("action_id") or "").strip(): a for a in catalog if isinstance(a, dict)}
    spec = by_id.get(action_id)

    reasons: list[str] = []
    missing_permissions: list[str] = []
    missing_params: list[str] = []
    risk_tier = "unknown"
    target_object = ""

    if str(call.get("answerable_verdict") or "") == "UNANSWERABLE_REFUSE":
        decision = "DENY"
        reasons.append("Refused by upstream semantic check-answerable gate (UNANSWERABLE_REFUSE)")
    elif interval_gate is not None and interval_gate["decision"] == "REFUSE":
        decision = "DENY"
        reasons.append(f"Refused by Subjective Logic upper-bound gate {interval_gate['interval']} <= 0.35")
    elif spec is None or action_id.lower() in FORBIDDEN_RAW_VERBS or bool(spec.get("allows_raw_sql", False)):
        decision = "DENY"
        reasons.append("action_not_in_catalog" if spec is None else "forbidden_raw_verb")
    else:
        target_object = str(spec.get("target_object") or "")
        risk_tier = str(spec.get("risk_tier") or "human_approval_gate").lower()
        req_perms = [str(p).strip() for p in (spec.get("required_permissions") or []) if str(p).strip()]
        req_params_raw = spec.get("required_params") or []
        req_param_names = list(req_params_raw.keys()) if isinstance(req_params_raw, dict) else [str(x) for x in req_params_raw]

        missing_permissions = [p for p in req_perms if p not in caller_perms]
        missing_params = [k for k in req_param_names if k not in sanitized_params or sanitized_params[k] in ("", None)]
        if missing_permissions:
            reasons.append(f"Caller lacks required_permissions: {missing_permissions}")
        if missing_params:
            reasons.append(f"Call missing required_params: {missing_params}")

        if reasons:
            decision = "DENY"
        elif risk_tier == "human_approval_gate":
            if human_approved:
                decision = "ALLOW_APPROVED"
            else:
                decision = "REQUIRE_HUMAN_APPROVAL"
                reasons.append("High-risk action requires explicit human_approved=true before execution")
        elif risk_tier == "auto_with_undo":
            if not evidence_refs:
                decision = "DENY"
                reasons.append("auto_with_undo requires non-empty evidence_refs provenance")
            elif interval_gate is not None and interval_gate["decision"] == "UNCERTAIN" and not human_approved:
                decision = "REQUIRE_HUMAN_APPROVAL"
                reasons.append(
                    f"Uncertainty interval {interval_gate['interval']} too wide for auto_with_undo; routed to human approval"
                )
            elif interval_gate is not None and interval_gate["decision"] == "UNCERTAIN" and human_approved:
                decision = "ALLOW_APPROVED"
            else:
                decision = "ALLOW_WITH_UNDO"
        elif risk_tier == "read_only":
            decision = "ALLOW"
        else:
            decision = "DENY"
            reasons.append(f"Invalid risk_tier {risk_tier!r}")

    audit_core = {
        "action_id": action_id,
        "target_object": target_object,
        "risk_tier": risk_tier,
        "caller": caller,
        "decision": decision,
        "params": sanitized_params,
        "evidence_refs": evidence_refs,
    }
    action_audit_id = "act:" + sha256_hex(canonical_json(audit_core))
    data: dict[str, Any] = {
        **audit_core,
        "action_audit_id": action_audit_id,
        "missing_permissions": missing_permissions,
        "missing_params": missing_params,
        "reasons": reasons,
    }
    if call_op is not None and interval_gate is not None:
        op_dict = call_op.to_dict()
        data["opinion"] = op_dict
        data["confidence_interval"] = op_dict["interval"]
        data["interval_gate"] = interval_gate
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_kinetic_action",
        facets={"kinetic_action": {"state": "available", "data": data}},
    )
