"""ROL v2 proof-applicability, owner-hash drift, dependency/unknown blockers, and authority gating (stdlib only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import canonical_json, sha256_hex
from .io_guard import Budgets, TargetFailure, sha256_file

VALID_AUTHORITIES = frozenset({"static", "process", "protocol", "external"})
AUTHORITY_RANK = {"static": 1, "protocol": 2, "process": 3, "external": 3}
_UNSEALED_EV_KEYS = frozenset({"evidence_id", "budgets_applied"})


def _verify_evidence_entry_envelope(ev_entry: Any) -> str | None:
    """Return an error reason if an evidence entry does not resolve to a checksum-verified envelope."""
    if not isinstance(ev_entry, dict):
        return "evidence_entry_not_object"
    norm_raw = ev_entry.get("normalized_result")
    if isinstance(norm_raw, str):
        try:
            norm = json.loads(norm_raw)
        except json.JSONDecodeError:
            return "evidence_normalized_result_invalid_json"
    elif isinstance(norm_raw, dict):
        norm = norm_raw
    else:
        return "evidence_missing_normalized_result"

    if not isinstance(norm, dict) or not isinstance(norm.get("facets"), dict) or not isinstance(norm.get("artifact"), dict):
        return "evidence_not_envelope_shape"

    claimed_id = norm.get("evidence_id")
    if not isinstance(claimed_id, str) or not claimed_id.startswith("ev:"):
        return "evidence_missing_evidence_id"
    core = {k: v for k, v in norm.items() if k not in _UNSEALED_EV_KEYS}
    expected_id = "ev:" + sha256_hex(canonical_json(core))
    if claimed_id != expected_id:
        return "evidence_id_checksum_mismatch"
    return None


def classify_evidence_authority(ev_entry: dict[str, Any], explicit_authority: str | None = None) -> str:
    """Determine observation authority tier (`static` vs `process`/`protocol`/`external`)."""
    if explicit_authority and explicit_authority in VALID_AUTHORITIES:
        return explicit_authority
    if isinstance(ev_entry.get("authority"), str) and ev_entry["authority"] in VALID_AUTHORITIES:
        return ev_entry["authority"]

    prov = str(ev_entry.get("provider_id") or "").lower()
    if prov in {"process", "controlled-replay", "lldb", "frida", "pwndbg"}:
        return "process"
    if prov in {"protocol", "mitmproxy", "tshark", "har"}:
        return "protocol"

    norm_raw = ev_entry.get("normalized_result")
    if isinstance(norm_raw, str):
        try:
            norm = json.loads(norm_raw)
        except Exception:
            norm = {}
    elif isinstance(norm_raw, dict):
        norm = norm_raw
    else:
        norm = {}

    if isinstance(norm, dict):
        p_info = norm.get("provider")
        if isinstance(p_info, dict) and p_info.get("execution_mode") == "controlled-replay":
            return "process"
    return "static"


def check_admission_binding(
    v2_meta: dict[str, Any],
    obligation_id: str,
    owner_path: str | None,
    owner_sha256: str | None,
    obligation_version: int,
) -> None:
    """Refuse contradictory owner hash bindings for the same obligation version at admission."""
    obs_meta = (v2_meta.get("obligations") or {}).get(obligation_id) or {}
    binding = obs_meta.get("proof_binding")
    if not isinstance(binding, dict):
        return
    prev_ver = int(binding.get("bound_obligation_version", 1))
    prev_path = binding.get("bound_owner_path")
    prev_sha = binding.get("bound_owner_sha256")
    if (
        owner_path
        and owner_sha256
        and prev_ver == obligation_version
        and prev_path == owner_path
        and prev_sha
        and prev_sha != owner_sha256
    ):
        raise TargetFailure(
            "conflict",
            f"contradictory owner_sha256 binding for {obligation_id}@{obligation_version} ({owner_path}): "
            f"existing {prev_sha[:12]} != {owner_sha256[:12]}; bump obligation_version to rebind",
            operation="rol-admission",
            format="rol-v2",
            inputs=[
                {"field": "existing_owner_sha256", "path": prev_sha},
                {"field": "new_owner_sha256", "path": owner_sha256},
            ],
        )


def evaluate_v2_governance(
    cert: dict[str, Any],
    *,
    root: Path | None = None,
    check_owners: bool = False,
) -> dict[str, Any]:
    """Audit ROL certificate against v2 applicability, dependencies, unknowns, and authority tiers."""
    v2_meta = cert.get("v2_meta") if isinstance(cert.get("v2_meta"), dict) else {}
    obs_v2 = v2_meta.get("obligations") if isinstance(v2_meta.get("obligations"), dict) else {}
    ev_v2 = v2_meta.get("evidence_authorities") if isinstance(v2_meta.get("evidence_authorities"), dict) else {}

    obligations = cert.get("obligations") or []
    evidence = cert.get("evidence") or {}
    by_id = {str(o.get("id")): o for o in obligations if isinstance(o, dict)}
    base_root = (root or Path.cwd()).resolve()
    budgets = Budgets()

    owner_drifts: list[dict[str, str]] = []
    blocked_dependencies: list[dict[str, str]] = []
    residual_unknowns: list[dict[str, Any]] = []
    authority_violations: list[dict[str, str]] = []
    incomplete_obligations: list[dict[str, str]] = []

    if not isinstance(obligations, list) or not obligations:
        incomplete_obligations.append({"obligation_id": "<ledger>", "reason": "no_obligations_declared"})

    for ob in obligations if isinstance(obligations, list) else []:
        if not isinstance(ob, dict):
            incomplete_obligations.append({"obligation_id": "<invalid>", "reason": "obligation_not_object"})
            continue
        oid = str(ob.get("id", ""))
        disp = str(ob.get("disposition", "unowned"))
        meta = obs_v2.get(oid) if isinstance(obs_v2.get(oid), dict) else {}
        ob_ver = int(meta.get("obligation_version", ob.get("obligation_version", 1)))

        if disp != "verified":
            incomplete_obligations.append({"obligation_id": oid, "reason": f"disposition_not_verified ({disp})"})
        else:
            if not str(ob.get("owner_path") or "").strip():
                incomplete_obligations.append({"obligation_id": oid, "reason": "missing_owner_path"})
            ev_ids_check = [str(eid) for eid in (ob.get("evidence_ids") or []) if str(eid).strip()]
            if not ev_ids_check:
                incomplete_obligations.append({"obligation_id": oid, "reason": "missing_evidence_ids"})
            else:
                for eid in ev_ids_check:
                    if eid not in evidence:
                        incomplete_obligations.append({"obligation_id": oid, "reason": f"unresolved_evidence_id ({eid})"})
                    else:
                        ev_err = _verify_evidence_entry_envelope(evidence[eid])
                        if ev_err:
                            incomplete_obligations.append({"obligation_id": oid, "reason": f"{ev_err} ({eid})"})

        # 1. Dependency obligations must exist and be verified
        deps = list(meta.get("dependency_obligation_ids") or ob.get("dependency_obligation_ids") or [])
        for dep_id in deps:
            dep_ob = by_id.get(dep_id)
            if dep_ob is None:
                blocked_dependencies.append({"obligation_id": oid, "dependency_id": dep_id, "reason": "missing_dependency"})
            elif dep_ob.get("disposition") != "verified":
                blocked_dependencies.append({
                    "obligation_id": oid,
                    "dependency_id": dep_id,
                    "reason": f"dependency_not_verified ({dep_ob.get('disposition')})",
                })

        # 2. Residual unknowns keep closure open
        res_unk = list(meta.get("residual_unknown_ids") or ob.get("residual_unknown_ids") or [])
        if res_unk:
            residual_unknowns.append({"obligation_id": oid, "unknown_ids": res_unk})

        # 3. Authority alignment check
        req_auth = meta.get("required_verifier_authority") or ob.get("required_verifier_authority")
        if req_auth in VALID_AUTHORITIES and disp in {"implemented", "verified"}:
            ev_ids = list(ob.get("evidence_ids") or [])
            observed_auths = [
                classify_evidence_authority(evidence.get(eid) or {}, ev_v2.get(eid))
                for eid in ev_ids
                if eid in evidence
            ]
            if req_auth == "static":
                satisfied = bool(observed_auths)
            elif req_auth in {"process", "protocol", "external"}:
                satisfied = req_auth in observed_auths or (req_auth == "external" and bool(set(observed_auths) & {"process", "protocol", "external"}))
            else:
                satisfied = False
            if not satisfied:
                authority_violations.append({
                    "obligation_id": oid,
                    "required_authority": str(req_auth),
                    "observed_authorities": ",".join(sorted(set(observed_auths))) or "none",
                })

        # 4. Live owner SHA-256 & proof-binding applicability check
        if check_owners and disp in {"implemented", "verified"}:
            owner_path = ob.get("owner_path")
            recorded_sha = ob.get("owner_sha256")
            binding = meta.get("proof_binding") if isinstance(meta.get("proof_binding"), dict) else {}
            if binding and int(binding.get("bound_obligation_version", ob_ver)) != ob_ver:
                owner_drifts.append({
                    "obligation_id": oid,
                    "reason": "obligation_version_drift",
                    "detail": f"bound v{binding.get('bound_obligation_version')} != current v{ob_ver}",
                })
            if owner_path:
                cand = Path(str(owner_path))
                target = cand if cand.is_absolute() else (base_root / cand)
                if not target.is_file():
                    owner_drifts.append({"obligation_id": oid, "reason": "missing_owner_file", "detail": str(owner_path)})
                elif recorded_sha:
                    live_sha = sha256_file(target, budgets.max_bytes, operation="rol-check-owner")
                    if live_sha != str(recorded_sha).lower():
                        owner_drifts.append({
                            "obligation_id": oid,
                            "reason": "owner_sha256_mismatch",
                            "detail": f"recorded {str(recorded_sha)[:12]} != live {live_sha[:12]}",
                        })

    v2_closed = not (
        owner_drifts
        or blocked_dependencies
        or residual_unknowns
        or authority_violations
        or incomplete_obligations
    )
    return {
        "v2_closed": v2_closed,
        "owner_drifts": owner_drifts,
        "blocked_dependencies": blocked_dependencies,
        "residual_unknowns": residual_unknowns,
        "authority_violations": authority_violations,
        "incomplete_obligations": incomplete_obligations,
    }
