"""Tamper-evident sec_core.bundle/2 packing, merged SARIF 2.1.0, KG triples & ICM record cards."""

from __future__ import annotations

from typing import Any

from .envelope import canonical_json, evidence_id, sha256_hex
from .io_guard import TargetFailure, sanitize_path, utc_now_iso

SEC_BUNDLE_SCHEMA = "sec_core.bundle/2"
DEFAULT_AGENT_RESULT_BUDGET_BYTES = 16_384

_SEV_TO_SARIF_LEVEL = {"high": "error", "medium": "warning", "low": "note", "info": "none"}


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
    return "secb:" + sha256_hex(canonical_json(core_body))


def pack_sec_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "sec-case", notes: str = "") -> dict[str, Any]:
    verified: list[dict[str, Any]] = []
    for env in envelopes:
        verify_envelope_integrity(env)
        verified.append(env)
    core_body = {
        "schema": SEC_BUNDLE_SCHEMA,
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "notes": notes,
        "envelope_count": len(verified),
        "evidence_ids": [e["evidence_id"] for e in verified],
        "envelopes": verified,
    }
    return {**core_body, "bundle_id": _bundle_checksum(core_body)}


def inspect_sec_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    if not isinstance(bundle, dict) or bundle.get("schema") != SEC_BUNDLE_SCHEMA:
        raise TargetFailure("malformed", "Not a sec_core.bundle/2 payload", operation="inspect_sec_bundle")
    envelopes = bundle.get("envelopes") or []
    if verify:
        expected_bid = _bundle_checksum({k: v for k, v in bundle.items() if k != "bundle_id"})
        if bundle.get("bundle_id") != expected_bid:
            raise TargetFailure("integrity", "Bundle checksum mismatch", operation="inspect_sec_bundle", integrity_check="bundle_id")
        for env in envelopes:
            verify_envelope_integrity(env)
    return {
        "schema": SEC_BUNDLE_SCHEMA,
        "bundle_id": bundle.get("bundle_id"),
        "case_id": bundle.get("case_id"),
        "envelope_count": len(envelopes),
        "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
        "evidence_ids": [e.get("evidence_id") for e in envelopes],
    }


def _collect_findings(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    if isinstance(bundle_or_envelopes, dict) and bundle_or_envelopes.get("schema") == SEC_BUNDLE_SCHEMA:
        envs = bundle_or_envelopes.get("envelopes") or []
        root = str(bundle_or_envelopes.get("bundle_id") or "sec:bundle")
    elif isinstance(bundle_or_envelopes, list):
        envs = bundle_or_envelopes
        root = "sec:collection"
    else:
        envs = [bundle_or_envelopes]
        root = str(bundle_or_envelopes.get("evidence_id") or "sec:env")

    all_findings: list[dict[str, Any]] = []
    for env in envs:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        for f_key in ("sarif_findings", "ast_taint_findings", "resilience_findings", "commit_triage"):
            data = (facets.get(f_key) or {}).get("data") or {}
            for item in data.get("findings") or []:
                all_findings.append({**item, "evidence_id": ev_id})
    return all_findings, root


def export_sarif_merged(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    findings, _ = _collect_findings(bundle_or_envelopes)
    rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for f in findings:
        rid = str(f.get("rule_id") or "SEC-000")
        if rid not in rules:
            rules[rid] = {"id": rid, "shortDescription": {"text": f.get("source", "sec_core")}}
        results.append({
            "ruleId": rid,
            "level": _SEV_TO_SARIF_LEVEL.get(str(f.get("severity", "medium")), "warning"),
            "message": {"text": str(f.get("message") or "")},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": sanitize_path(str(f.get("location") or "unknown"))},
                    "region": {"startLine": max(1, int(f.get("line") or 1))},
                }
            }],
        })
    return {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "harness-security-forensics", "version": "1.0", "rules": list(rules.values())}},
            "results": results,
        }],
    }


def export_knowledge_graph_triples(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Emit ``sec_core.kg_triples/1`` triples for ``harness-knowledge-graph``."""
    findings, root = _collect_findings(bundle_or_envelopes)
    triples: list[dict[str, Any]] = []
    for f in findings[:200]:
        ev_id = str(f.get("evidence_id") or "ev:unknown")
        loc = sanitize_path(str(f.get("location") or "unknown"))
        rid = str(f.get("rule_id") or "SEC-000")
        triples.append({
            "subject": f"target:{loc}",
            "predicate": "triggers_security_rule",
            "object": f"rule:{rid}",
            "provenance": ev_id,
            "inferred": False,
        })
    return {"schema": "sec_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def render_finding_record_markdown(report: dict[str, Any], *, record_id: str = "finding-demo-sec") -> str:
    """Render an ICM record_library card summarizing verified security triage findings."""
    case_id = sanitize_path(str(report.get("case_id") or record_id))
    return "\n".join([
        "---",
        f"title: Security Forensics Triage ({case_id})",
        "status: verified",
        f"description: Aggregated SARIF, AST taint, commit diff, and containment triage for {case_id}.",
        "---",
        "",
        f"# Security Forensics Triage ({case_id})",
        "",
        f"- **Bundle ID:** `{report.get('bundle_id', 'unknown')}`",
        f"- **Total Findings:** `{report.get('total_findings', 0)}`",
        f"- **Network Fault Layer:** `{(report.get('network_summary') or {}).get('fault_layer', 'not_run')}`",
        f"- **Red-Team Containment Rate:** `{(report.get('redteam_summary') or {}).get('containment_rate', 'not_run')}`",
        "",
        "## Check",
        "Run `harness icm index records --root .`, `harness icm audit .`, and `harness icm links .`.",
        "",
    ])


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    raw_bytes = len(canonical_json(payload).encode("utf-8"))
    if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
        return payload
    if payload.get("schema") == SEC_BUNDLE_SCHEMA:
        return {**inspect_sec_bundle(payload, verify=False), "budget_truncated": True, "full_bytes": raw_bytes}
    return payload
