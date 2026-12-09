"""Kubernetes workload resilience & SRE Four Golden Signals / P99 Prometheus audits (stdlib only)."""

from __future__ import annotations

import json
import re
from typing import Any

from .drift_diff import validate_prometheus_exposition
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .rbac_audit import _extract_pod_specs

_RATE_LIMIT_KEYS = ("limit-rps", "limit-rpm", "rate-limit", "ratelimit")
_TIMEOUT_KEYS = ("proxy-read-timeout", "proxy-send-timeout", "timeout")

_LATENCY_RX = re.compile(r"(?:latency|duration|response_time|elapsed)(?:_bucket|_seconds|_ms)?$", re.IGNORECASE)
_TRAFFIC_RX = re.compile(r"(?:requests_total|request_count|traffic_total|rps|http_requests)$", re.IGNORECASE)
_ERRORS_RX = re.compile(r"(?:errors?_total|failures?_total|failed_total|http_5xx|429_total)$", re.IGNORECASE)
_SATURATION_RX = re.compile(r"(?:cpu_utilization|cpu_usage|memory_utilization|memory_usage|queue_depth|in_flight|inflight|active_connections|worker_slots)$", re.IGNORECASE)


def audit_k8s_resilience(
    resources: list[dict[str, Any]],
    *,
    source_label: str = "<k8s_manifests>",
) -> dict[str, Any]:
    """Audit Kubernetes Deployments, StatefulSets, Services & Ingresses for availability and overload guards."""
    findings: list[dict[str, Any]] = []

    for res in resources:
        kind = str(res.get("kind") or "Unknown")
        meta = res.get("metadata") or {}
        name = str(meta.get("name") or "unnamed")
        ns = str(meta.get("namespace") or "default")
        res_ref = f"{kind}/{ns}/{name}"
        spec = res.get("spec") or {}

        if kind in ("Deployment", "StatefulSet", "ReplicaSet"):
            replicas = spec.get("replicas")
            if replicas is None or int(replicas) < 2:
                findings.append({
                    "rule_id": "K8S-REL-001",
                    "severity": "medium",
                    "resource": res_ref,
                    "message": f"{kind} declares replicas={replicas!r} (<2); single point of failure without horizontal redundancy.",
                })

        if kind in ("Deployment", "StatefulSet", "DaemonSet"):
            for pspec in _extract_pod_specs(res):
                for ctr in pspec.get("containers") or []:
                    if not isinstance(ctr, dict):
                        continue
                    cname = str(ctr.get("name") or "container")
                    if not ctr.get("readinessProbe"):
                        findings.append({
                            "rule_id": "K8S-REL-002",
                            "severity": "medium",
                            "resource": res_ref,
                            "message": f"Container `{cname}` lacks `readinessProbe`; load balancer cannot gate traffic to unready instances.",
                        })
                    if not ctr.get("livenessProbe"):
                        findings.append({
                            "rule_id": "K8S-REL-003",
                            "severity": "low",
                            "resource": res_ref,
                            "message": f"Container `{cname}` lacks `livenessProbe` for automatic unhealthy-pod recovery.",
                        })

        if kind == "Ingress":
            anns = {str(k).lower(): str(v) for k, v in (meta.get("annotations") or {}).items()}
            has_rl = any(any(rk in k for rk in _RATE_LIMIT_KEYS) for k in anns)
            has_to = any(any(tk in k for tk in _TIMEOUT_KEYS) for k in anns)
            if not has_rl:
                findings.append({
                    "rule_id": "K8S-REL-004",
                    "severity": "medium",
                    "resource": res_ref,
                    "message": "Ingress lacks edge rate-limiting annotation (e.g. `limit-rps`); vulnerable to bot/request floods.",
                })
            if not has_to:
                findings.append({
                    "rule_id": "K8S-REL-005",
                    "severity": "low",
                    "resource": res_ref,
                    "message": "Ingress lacks explicit upstream timeout annotation (`proxy-read-timeout`); risk of slot exhaustion.",
                })

    facets = {
        "resilience_audit": make_facet(
            "resilience_audit",
            {"finding_count": len(findings), "findings": findings},
            coverage=CoverageDeclaration.complete("root"),
            item_count=len(findings),
        )
    }
    sigs = [make_signature("k8s_resilience", "clean" if not findings else "findings_detected", {"resources": len(resources), "findings": len(findings)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="k8s_resilience_audit",
        facets=facets,
        signatures=sigs,
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps(resources, sort_keys=True, default=str)),
    )


def check_prometheus_golden_signals(
    text: str,
    *,
    source_label: str = "<metrics.prom>",
) -> dict[str, Any]:
    """Verify SRE Four Golden Signals (latency, traffic, errors, saturation) and P99 histogram buckets."""
    prom_env = validate_prometheus_exposition(text, source_label=source_label)
    pdata = prom_env["facets"]["prometheus_exposition"]["data"]
    declared_types: dict[str, str] = dict(pdata.get("declared_types") or {})

    metric_names: set[str] = set(declared_types.keys())
    bucket_series: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        mname = line.split("{", 1)[0].split(None, 1)[0].strip()
        if mname:
            metric_names.add(mname)
            if mname.endswith("_bucket") or "le=" in line:
                bucket_series.append(mname)

    latency_hits = sorted(m for m in metric_names if _LATENCY_RX.search(m) or declared_types.get(m) == "histogram")
    traffic_hits = sorted(m for m in metric_names if _TRAFFIC_RX.search(m))
    error_hits = sorted(m for m in metric_names if _ERRORS_RX.search(m))
    saturation_hits = sorted(m for m in metric_names if _SATURATION_RX.search(m))
    p99_histogram_ready = bool(bucket_series) or any(t == "histogram" for t in declared_types.values())

    signals = {
        "latency": bool(latency_hits),
        "traffic": bool(traffic_hits),
        "errors": bool(error_hits),
        "saturation": bool(saturation_hits),
    }
    missing = [k for k, present in signals.items() if not present]
    findings: list[dict[str, Any]] = []
    for idx, sig_name in enumerate(missing, 1):
        findings.append({
            "rule_id": f"K8S-SLO-{idx:03d}",
            "severity": "medium",
            "resource": source_label,
            "message": f"Missing Golden Signal metric coverage for `{sig_name}`.",
        })
    if not p99_histogram_ready:
        findings.append({
            "rule_id": "K8S-SLO-005",
            "severity": "low",
            "resource": source_label,
            "message": "No Prometheus `_bucket` histogram declared; cannot alert on P99 tail latency (`histogram_quantile(0.99, ...)`).",
        })

    golden_data = {
        "valid_exposition": bool(pdata.get("valid")),
        "signals": signals,
        "missing_signals": missing,
        "p99_histogram_ready": p99_histogram_ready,
        "matched_metrics": {
            "latency": latency_hits,
            "traffic": traffic_hits,
            "errors": error_hits,
            "saturation": saturation_hits,
        },
        "finding_count": len(findings),
        "findings": findings,
    }
    cov = CoverageDeclaration.complete("prometheus")
    facets = {
        "golden_signals": make_facet("golden_signals", golden_data, coverage=cov, item_count=sum(signals.values())),
        "resilience_audit": make_facet("resilience_audit", {"finding_count": len(findings), "findings": findings}, coverage=cov, item_count=len(findings)),
    }
    sigs = [make_signature("golden_signals", "complete" if not missing and p99_histogram_ready else "gaps_detected", {"missing": missing, "p99": p99_histogram_ready})]
    return make_envelope(
        target_path=source_label,
        detected_kind="prometheus_golden_signals",
        facets=facets,
        signatures=sigs,
        source_mode="static_analysis",
        sha256=sha256_hex(text),
    )
