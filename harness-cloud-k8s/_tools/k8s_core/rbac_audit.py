"""Kubernetes RBAC least-privilege, container sandbox & image-hygiene auditor."""

from __future__ import annotations

import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex

_DANGEROUS_CAPS = frozenset({"ALL", "SYS_ADMIN", "NET_ADMIN", "SYS_PTRACE", "SYS_MODULE"})
_PRIV_VERBS = frozenset({"escalate", "bind", "impersonate"})


def _extract_pod_specs(res: dict[str, Any]) -> list[dict[str, Any]]:
    kind = str(res.get("kind") or "")
    spec = res.get("spec") or {}
    if kind == "Pod":
        return [spec]
    if kind in ("Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"):
        tmpl = (spec.get("template") or {}).get("spec") or {}
        return [tmpl] if isinstance(tmpl, dict) else []
    if kind == "CronJob":
        tmpl = (((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}).get("spec") or {}
        return [tmpl] if isinstance(tmpl, dict) else []
    return []


def audit_k8s_resources(
    resources: list[dict[str, Any]],
    *,
    source_label: str = "<k8s_manifests>",
) -> dict[str, Any]:
    """Audit Kubernetes resources for RBAC wildcards, container sandbox escapes & missing limits."""
    rbac_findings: list[dict[str, Any]] = []
    sandbox_findings: list[dict[str, Any]] = []

    for res in resources:
        kind = str(res.get("kind") or "Unknown")
        meta = res.get("metadata") or {}
        name = str(meta.get("name") or "unnamed")
        ns = str(meta.get("namespace") or "default")
        res_ref = f"{kind}/{ns}/{name}"

        if kind in ("Role", "ClusterRole"):
            for idx, rule in enumerate(res.get("rules") or []):
                if not isinstance(rule, dict):
                    continue
                groups = [str(g) for g in (rule.get("apiGroups") or [])]
                rsrcs = [str(r) for r in (rule.get("resources") or [])]
                verbs = [str(v) for v in (rule.get("verbs") or [])]
                if "*" in rsrcs or "*" in verbs or "*" in groups:
                    rbac_findings.append({"rule_id": "K8S-RBAC-001", "severity": "high", "resource": res_ref, "message": f"Rule[{idx}] uses wildcard '*' (apiGroups={groups}, resources={rsrcs}, verbs={verbs})."})
                bad_v = sorted(set(verbs) & _PRIV_VERBS)
                if bad_v:
                    rbac_findings.append({"rule_id": "K8S-RBAC-002", "severity": "high", "resource": res_ref, "message": f"Rule[{idx}] grants privilege-escalation verb(s): {bad_v}."})

        if kind in ("RoleBinding", "ClusterRoleBinding"):
            role_ref = res.get("roleRef") or {}
            if role_ref.get("name") == "cluster-admin":
                for subj in res.get("subjects") or []:
                    if not (str(subj.get("name", "")).startswith("system:")):
                        rbac_findings.append({"rule_id": "K8S-RBAC-003", "severity": "critical", "resource": res_ref, "message": f"Binds `cluster-admin` to subject `{subj.get('kind')}:{subj.get('name')}`."})

        for pspec in _extract_pod_specs(res):
            if pspec.get("hostNetwork") or pspec.get("hostPID") or pspec.get("hostIPC"):
                sandbox_findings.append({"rule_id": "K8S-SBX-001", "severity": "high", "resource": res_ref, "message": "Pod enables hostNetwork/hostPID/hostIPC namespace sharing."})
            for vol in pspec.get("volumes") or []:
                if isinstance(vol, dict) and "hostPath" in vol:
                    sandbox_findings.append({"rule_id": "K8S-SBX-002", "severity": "high", "resource": res_ref, "message": f"Pod mounts hostPath volume `{vol.get('name', 'unknown')}`."})
            pod_sc = pspec.get("securityContext") or {}
            containers = list(pspec.get("containers") or []) + list(pspec.get("initContainers") or [])
            for ctr in containers:
                if not isinstance(ctr, dict):
                    continue
                cname = str(ctr.get("name") or "container")
                img = str(ctr.get("image") or "")
                if img and (":" not in img or img.endswith(":latest")) and "@sha256:" not in img:
                    sandbox_findings.append({"rule_id": "K8S-IMG-001", "severity": "medium", "resource": res_ref, "message": f"Container `{cname}` image `{img}` is unpinned (`:latest` or no tag)."})
                sc = ctr.get("securityContext") or {}
                if sc.get("privileged") is True:
                    sandbox_findings.append({"rule_id": "K8S-SBX-003", "severity": "critical", "resource": res_ref, "message": f"Container `{cname}` runs `privileged: true`."})
                if sc.get("allowPrivilegeEscalation") is not False:
                    sandbox_findings.append({"rule_id": "K8S-SBX-004", "severity": "medium", "resource": res_ref, "message": f"Container `{cname}` does not enforce `allowPrivilegeEscalation: false`."})
                if not (sc.get("runAsNonRoot") is True or pod_sc.get("runAsNonRoot") is True):
                    sandbox_findings.append({"rule_id": "K8S-SBX-005", "severity": "medium", "resource": res_ref, "message": f"Container `{cname}` missing `runAsNonRoot: true`."})
                caps = ((sc.get("capabilities") or {}).get("add")) or []
                bad_caps = sorted({str(c).upper() for c in caps} & _DANGEROUS_CAPS)
                if bad_caps:
                    sandbox_findings.append({"rule_id": "K8S-SBX-006", "severity": "high", "resource": res_ref, "message": f"Container `{cname}` adds dangerous Linux capabilities: {bad_caps}."})
                limits = (ctr.get("resources") or {}).get("limits") or {}
                if not limits:
                    sandbox_findings.append({"rule_id": "K8S-RES-001", "severity": "low", "resource": res_ref, "message": f"Container `{cname}` lacks CPU/memory `resources.limits`."})

    facets = {
        "rbac_audit": make_facet(
            "rbac_audit",
            {"finding_count": len(rbac_findings), "findings": rbac_findings},
            coverage=CoverageDeclaration.complete("rbac"),
            item_count=len(rbac_findings),
        ),
        "sandbox_audit": make_facet(
            "sandbox_audit",
            {"finding_count": len(sandbox_findings), "findings": sandbox_findings},
            coverage=CoverageDeclaration.complete("sandbox"),
            item_count=len(sandbox_findings),
        ),
    }
    total = len(rbac_findings) + len(sandbox_findings)
    return make_envelope(
        target_path=source_label,
        detected_kind="k8s_posture_audit",
        facets=facets,
        signatures=[make_signature("k8s_posture", "clean" if total == 0 else "findings_detected", {"resources": len(resources), "findings": total})],
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps(resources, sort_keys=True, default=str)),
    )
