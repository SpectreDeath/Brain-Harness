"""Tamper-evident k8s_core.bundle/2 packing, SARIF 2.1.0 & KG triple exports & ICM cards."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import (  # noqa: E402
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    bundle_checksum,
    deliver_budgeted_result as _deliver_budgeted_contract,
    inspect_standard_bundle,
    pack_standard_bundle,
    verify_envelope_integrity as _verify_envelope_contract,
)
from .io_guard import TargetFailure, sanitize_path

K8S_BUNDLE_SCHEMA = "k8s_core.bundle/2"
_SEV_TO_SARIF = {"critical": "error", "high": "error", "medium": "warning", "low": "note"}


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("k8sb", core_body)


def pack_k8s_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "k8s-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=K8S_BUNDLE_SCHEMA, prefix="k8sb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_k8s_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=K8S_BUNDLE_SCHEMA, prefix="k8sb", verify=verify, operation="inspect_k8s_bundle", error_cls=TargetFailure)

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
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=K8S_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_k8s_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
