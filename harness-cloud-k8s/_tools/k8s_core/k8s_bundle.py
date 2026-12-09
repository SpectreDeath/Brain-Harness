"""Tamper-evident k8s_core.bundle/2 packing, SARIF 2.1.0 & KG triple exports & ICM cards."""

from __future__ import annotations

from typing import Any

from .envelope import canonical_json, evidence_id, sha256_hex
from .io_guard import TargetFailure, sanitize_path, utc_now_iso

K8S_BUNDLE_SCHEMA = "k8s_core.bundle/2"
DEFAULT_AGENT_RESULT_BUDGET_BYTES = 16_384
_SEV_TO_SARIF = {"critical": "error", "high": "error", "medium": "warning", "low": "note"}


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    required = ("schema", "artifact", "facets", "signatures", "provider", "source_provenance")
    missing = [k for k in required if k not in envelope]
    if missing:
        raise TargetFailure("malformed", f"Envelope missing required keys: {missing}", operation="verify_envelope_integrity")
    ev = envelope.get("evidence_id")
    if not ev:
        raise TargetFailure("integrity", "Envelope missing evidence_id", operation="verify_envelope_integrity")
    core = {k: v for k, v in envelope.items() if k != "evidence_id"}
    expected = evidence_id(core)
    if ev != expected:
        raise TargetFailure("integrity", f"Envelope evidence_id mismatch: {ev} != {expected}", operation="verify_envelope_integrity", integrity_check="evidence_id")


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return "k8sb:" + sha256_hex(canonical_json(core_body))


def pack_k8s_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "k8s-case", notes: str = "") -> dict[str, Any]:
    verified: list[dict[str, Any]] = []
    for env in envelopes:
        verify_envelope_integrity(env)
        verified.append(env)
    core_body = {
        "schema": K8S_BUNDLE_SCHEMA,
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "notes": notes,
        "envelope_count": len(verified),
        "evidence_ids": [e["evidence_id"] for e in verified],
        "envelopes": verified,
    }
    return {**core_body, "bundle_id": _bundle_checksum(core_body)}


def inspect_k8s_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    if not isinstance(bundle, dict) or bundle.get("schema") != K8S_BUNDLE_SCHEMA:
        raise TargetFailure("malformed", "Not a k8s_core.bundle/2 payload", operation="inspect_k8s_bundle")
    envelopes = bundle.get("envelopes") or []
    if verify:
        expected_bid = _bundle_checksum({k: v for k, v in bundle.items() if k != "bundle_id"})
        if bundle.get("bundle_id") != expected_bid:
            raise TargetFailure("integrity", "Bundle checksum mismatch", operation="inspect_k8s_bundle", integrity_check="bundle_id")
        for env in envelopes:
            verify_envelope_integrity(env)
    return {
        "schema": K8S_BUNDLE_SCHEMA,
        "bundle_id": bundle.get("bundle_id"),
        "case_id": bundle.get("case_id"),
        "envelope_count": len(envelopes),
        "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
        "evidence_ids": [e.get("evidence_id") for e in envelopes],
    }


def export_sarif_findings(bundle: dict[str, Any]) -> dict[str, Any]:
    """Emit SARIF 2.1.0 findings from RBAC and sandbox audits for ``harness-security-forensics``."""
    rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        facets = env.get("facets") or {}
        for fkey in ("rbac_audit", "sandbox_audit", "resilience_audit"):
            for f in ((facets.get(fkey) or {}).get("data") or {}).get("findings") or []:
                rid = str(f["rule_id"])
                if rid not in rules:
                    rules[rid] = {"id": rid, "shortDescription": {"text": f["message"]}}
                results.append({
                    "ruleId": rid,
                    "level": _SEV_TO_SARIF.get(str(f["severity"]), "warning"),
                    "message": {"text": f["message"]},
                    "locations": [{
                        "physicalLocation": {
                            "artifactLocation": {"uri": sanitize_path(str(f.get("resource") or "manifest.yaml"))},
                            "region": {"startLine": 1},
                        }
                    }],
                })
    return {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "harness-cloud-k8s", "version": "1.0", "rules": list(rules.values())}},
            "results": results,
        }],
    }


def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    """Emit ``k8s_core.kg_triples/1`` triples for ``harness-knowledge-graph``."""
    root = str(bundle.get("bundle_id") or "k8s:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        for fkey in ("rbac_audit", "sandbox_audit", "resilience_audit"):
            for f in ((facets.get(fkey) or {}).get("data") or {}).get("findings") or []:
                triples.append({"subject": f"k8s:{f['resource']}", "predicate": "violates_k8s_rule", "object": f["rule_id"], "provenance": ev_id, "inferred": False})
        drift = (facets.get("manifest_drift") or {}).get("data") or {}
        for mod in drift.get("modified") or []:
            triples.append({"subject": f"k8s:{mod['resource']}", "predicate": "has_live_drift", "object": f"diffs:{mod['diff_count']}", "provenance": ev_id, "inferred": False})
    return {"schema": "k8s_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def render_drift_record_markdown(report: dict[str, Any]) -> str:
    case_id = sanitize_path(str(report.get("case_id") or "k8s-drift"))
    return "\n".join([
        "---",
        f"title: Kubernetes Drift & RBAC Audit ({case_id})",
        "status: verified",
        f"description: RBAC, container sandbox, drift diff, and Prometheus posture for {case_id}.",
        "---",
        "",
        f"# Kubernetes Drift & RBAC Audit ({case_id})",
        "",
        f"- **Bundle ID:** `{report.get('bundle_id', 'unknown')}`",
        f"- **RBAC Findings:** `{report.get('rbac_findings', 0)}` | **Sandbox Findings:** `{report.get('sandbox_findings', 0)}`",
        f"- **Manifest Drift:** `{(report.get('drift_summary') or {}).get('drifted', False)}`",
        f"- **Prometheus Valid:** `{(report.get('prometheus_summary') or {}).get('valid', True)}`",
        "",
        "## Check",
        "Run `harness icm index records --root .`, `harness icm audit .`, and `harness icm links .`.",
        "",
    ])


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    raw_bytes = len(canonical_json(payload).encode("utf-8"))
    if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
        return payload
    if payload.get("schema") == K8S_BUNDLE_SCHEMA:
        return {**inspect_k8s_bundle(payload, verify=False), "budget_truncated": True, "full_bytes": raw_bytes}
    return payload
