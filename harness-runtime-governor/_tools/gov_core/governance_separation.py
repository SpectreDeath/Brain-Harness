"""Three-party separation of duties, conflict-of-interest resolution & append-only audit guard for ``gov_core``.

Grounded in Open Recursion's machine-checked governance rules (AUTHZ, RISK, CONSQ, OBJ, APPEND).
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

HUMAN_ONLY_PERMISSIONS = frozenset({"merge", "amend_governance", "authorize_consequential", "resolve_objections"})


def _check_consequential_auth(
    auth_spec: dict[str, Any],
    part_map: Mapping[str, dict[str, Any]],
    grants: Sequence[dict[str, Any]],
    violations: list[dict[str, str]],
) -> tuple[bool, int]:
    risk_class = str(auth_spec.get("risk_class") or "consequential").strip().lower()
    if risk_class == "routine":
        return True, 0

    requested_by = str(auth_spec.get("requested_by") or "").strip()
    authorized_by = str(auth_spec.get("authorized_by") or "").strip()
    status = str(auth_spec.get("status") or "granted").strip().lower()
    reviews = list(auth_spec.get("risk_reviews") or ())

    def _pkind(pid: str) -> str:
        return str((part_map.get(pid) or {}).get("kind") or "").strip().lower()

    def _holds(pid: str, perm: str) -> bool:
        if not grants:
            return _pkind(pid) == "human"
        return any(
            str(g.get("participant") or "") == pid
            and str(g.get("permission") or "") == perm
            and str(g.get("status") or "active") == "active"
            for g in grants
        )

    if status != "granted":
        violations.append({"code": "CONSQ", "message": f"Consequential action authorization has status {status!r}, not 'granted'"})
        return False, 0

    if not authorized_by:
        violations.append({"code": "RISK", "message": "authorized_by is required for granted consequential work"})
    else:
        if _pkind(authorized_by) != "human":
            violations.append({"code": "AUTHZ", "message": f"authorized_by {authorized_by!r} must be a human"})
        if not _holds(authorized_by, "authorize_consequential"):
            violations.append({"code": "AUTHZ", "message": f"{authorized_by!r} does not hold 'authorize_consequential'"})
        if requested_by and authorized_by == requested_by:
            violations.append({"code": "RISK", "message": f"Requester {requested_by!r} cannot self-authorize consequential work"})

    independent_human_reviews = []
    for r in reviews:
        if not isinstance(r, dict):
            continue
        rev = str(r.get("reviewer") or "").strip()
        rkind = str(r.get("reviewer_kind") or _pkind(rev)).lower()
        ind_cls = str((r.get("independence") or {}).get("class") if isinstance(r.get("independence"), dict) else (r.get("independence") or "")).lower()
        if rkind == "model" and ind_cls in ("human-affiliated", "human-external", "external-institution"):
            violations.append({"code": "IND", "message": f"Model risk reviewer {rev!r} cannot claim {ind_cls!r}"})
        if rkind == "human" and rev and rev not in (authorized_by, requested_by):
            independent_human_reviews.append(r)

    if not independent_human_reviews:
        violations.append({"code": "RISK", "message": "Consequential authorization requires a human risk review independent of requester and authorizer"})
    elif any(str(r.get("recommendation") or "").strip().lower() == "do-not-proceed" for r in independent_human_reviews):
        violations.append({"code": "RISK", "message": "An independent human risk review recommends 'do-not-proceed'"})

    return len(violations) == 0, len(independent_human_reviews)


def _check_objections(
    objections: Sequence[dict[str, Any]],
    part_map: Mapping[str, dict[str, Any]],
    grants: Sequence[dict[str, Any]],
    violations: list[dict[str, str]],
) -> None:
    def _pkind(pid: str) -> str:
        return str((part_map.get(pid) or {}).get("kind") or "").strip().lower()

    def _holds(pid: str, perm: str) -> bool:
        if not grants:
            return _pkind(pid) == "human"
        return any(
            str(g.get("participant") or "") == pid
            and str(g.get("permission") or "") == perm
            and str(g.get("status") or "active") == "active"
            for g in grants
        )

    for idx, obj in enumerate(objections):
        if not isinstance(obj, dict):
            continue
        oid = str(obj.get("id") or f"OBJ-{idx + 1:04d}")
        status = str(obj.get("status") or "open").strip().lower()
        raised_by = str(obj.get("raised_by") or "").strip()
        parties = {str(p).strip() for p in (obj.get("parties_objected_to") or ()) if str(p).strip()}
        res = obj.get("resolution") if isinstance(obj.get("resolution"), dict) else {}
        resolver = str(res.get("resolved_by") or "").strip()

        if status == "withdrawn":
            if resolver and raised_by and resolver != raised_by:
                violations.append({"code": "OBJ", "message": f"{oid}: only {raised_by!r} may withdraw this objection"})
            continue

        if status in ("resolved-upheld", "resolved-rejected"):
            if not resolver:
                violations.append({"code": "OBJ", "message": f"{oid}: resolved objection missing resolved_by"})
                continue
            if raised_by and resolver == raised_by:
                violations.append({"code": "OBJ", "message": f"{oid}: resolver {resolver!r} raised the objection"})
            if resolver in parties:
                violations.append({"code": "OBJ", "message": f"{oid}: {resolver!r} is an objected-to party and cannot resolve it"})
            if _pkind(resolver) != "human" or not _holds(resolver, "resolve_objections"):
                violations.append({"code": "OBJ", "message": f"{oid}: {resolver!r} is not a human holding 'resolve_objections'"})
            if status == "resolved-rejected" and not str(res.get("dissent") or "").strip():
                violations.append({"code": "OBJ", "message": f"{oid}: rejected objection must preserve non-empty dissent"})


def evaluate_separation_of_duties(
    action_spec: dict[str, Any],
    *,
    objections: Sequence[dict[str, Any]] = (),
    append_only_diff: Sequence[dict[str, Any]] = (),
    participants: Mapping[str, dict[str, Any]] | None = None,
    authority_grants: Sequence[dict[str, Any]] = (),
    source_label: str = "<governance_separation>",
) -> dict[str, Any]:
    """Audit three-party consequential authorization, objection conflict-of-interest/dissent, and append-only records."""
    if not isinstance(action_spec, dict):
        raise TargetFailure("malformed", "action_spec must be a JSON object", operation="evaluate_separation_of_duties")

    part_map = dict(participants or {})
    violations: list[dict[str, str]] = []

    _, indep_reviews = _check_consequential_auth(action_spec, part_map, authority_grants, violations)
    _check_objections(objections, part_map, authority_grants, violations)

    for diff in append_only_diff:
        if not isinstance(diff, dict):
            continue
        st = str(diff.get("status") or "").strip().upper()
        path = str(diff.get("path") or "").strip()
        if st.startswith("D"):
            violations.append({"code": "APPEND", "message": f"Append-only record deleted: {path}"})
        elif st.startswith("R"):
            violations.append({"code": "APPEND", "message": f"Append-only record renamed: {path}"})

    compliant = len(violations) == 0
    data = {
        "compliant": compliant,
        "verdict": "APPROVED" if compliant else "BLOCKED",
        "independent_human_reviews": indep_reviews,
        "objection_count": len(objections),
        "append_diff_checked": len(append_only_diff),
        "violation_count": len(violations),
        "violations": violations,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="governance_separation",
        facets={"governance_separation": make_facet("governance_separation", data, coverage=CoverageDeclaration.complete("review"), item_count=len(violations))},
        signatures=[make_signature("governance_separation", data["verdict"], {"violations": len(violations)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
