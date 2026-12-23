"""Tamper-evident sec_core.bundle/2 packing, merged SARIF 2.1.0, KG triples & ICM record cards."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any
from .io_guard import TargetFailure, sanitize_path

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

SEC_BUNDLE_SCHEMA = "sec_core.bundle/2"

_SEV_TO_SARIF_LEVEL = {"high": "error", "medium": "warning", "low": "note", "info": "none"}


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("secb", core_body)


def pack_sec_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "sec-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=SEC_BUNDLE_SCHEMA, prefix="secb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_sec_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=SEC_BUNDLE_SCHEMA, prefix="secb", verify=verify, operation="inspect_sec_bundle", error_cls=TargetFailure)

def _collect_findings(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]], *, verify: bool = True) -> tuple[list[dict[str, Any]], str]:
    if isinstance(bundle_or_envelopes, dict) and bundle_or_envelopes.get("schema") == SEC_BUNDLE_SCHEMA:
        if verify:
            inspect_sec_bundle(bundle_or_envelopes, verify=True)
        envs = bundle_or_envelopes.get("envelopes") or []
        root = str(bundle_or_envelopes.get("bundle_id") or "sec:bundle")
    elif isinstance(bundle_or_envelopes, list):
        envs = bundle_or_envelopes
        root = "sec:collection"
    elif isinstance(bundle_or_envelopes, dict):
        envs = [bundle_or_envelopes]
        root = str(bundle_or_envelopes.get("evidence_id") or "sec:env")
    else:
        raise TargetFailure("malformed", "Expected sec_core bundle, envelope, or list of envelopes", operation="collect_findings", format="envelope")

    all_findings: list[dict[str, Any]] = []
    for env in envs:
        if verify:
            verify_envelope_integrity(env)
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


def export_knowledge_graph_triples(
    bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]],
    *,
    max_triples: int = 200,
) -> dict[str, Any]:
    """Emit ``sec_core.kg_triples/1`` triples for ``harness-knowledge-graph`` with explicit cap coverage."""
    from .envelope import CoverageDeclaration

    if isinstance(max_triples, bool) or not isinstance(max_triples, int) or max_triples < 1:
        raise TargetFailure("selection", f"max_triples must be a positive integer, got {max_triples!r}", operation="kg_export", format="kg_triples")
    findings, root = _collect_findings(bundle_or_envelopes)
    triples: list[dict[str, Any]] = []
    for f in findings[:max_triples]:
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
    omitted = max(0, len(findings) - len(triples))
    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="findings", truncated=True) if omitted else CoverageDeclaration.complete("findings")
    return {
        "schema": "sec_core.kg_triples/1",
        "subject": root,
        "triple_count": len(triples),
        "total_findings": len(findings),
        "truncated": omitted > 0,
        "omitted_count": omitted,
        "coverage": cov.to_dict(),
        "triples": triples,
    }


def render_finding_record_markdown(report: dict[str, Any], *, record_id: str = "finding-demo-sec") -> str:
    """Render an ICM record_library card with honest verification status derived from the report."""
    case_id = sanitize_path(str(report.get("case_id") or record_id))
    bundle_verified = False
    bundle_basis = "no_bundle_present"
    all_absence_claimable = False
    bundle = report.get("bundle")
    if isinstance(bundle, dict):
        try:
            inspect_sec_bundle(bundle, verify=True)
            bundle_verified = True
            bundle_basis = "bundle_checksum_verified"
            envs = bundle.get("envelopes") or []
            all_absence_claimable = bool(envs) and all(
                bool(((facet or {}).get("coverage") or {}).get("absence_claimable"))
                for env in envs
                if isinstance(env, dict)
                for facet in (env.get("facets") or {}).values()
            )
            if not all_absence_claimable:
                bundle_basis = "bundle_verified_partial_or_unknown_coverage"
        except TargetFailure as exc:
            bundle_basis = f"bundle_verification_failed: {exc.reason}"

    total_findings = int(report.get("total_findings") or 0)
    if bundle_verified and total_findings == 0 and all_absence_claimable:
        status = "verified"
    elif bundle_verified and total_findings > 0:
        status = "findings-open"
    else:
        status = "unverified"

    return "\n".join([
        "---",
        f"title: Security Forensics Triage ({case_id})",
        f"status: {status}",
        f"description: Aggregated SARIF, AST taint, commit diff, and containment triage for {case_id}.",
        "---",
        "",
        f"# Security Forensics Triage ({case_id})",
        "",
        f"- **Verification Status:** `{status}` (`{bundle_basis}`)",
        f"- **Bundle ID:** `{report.get('bundle_id', 'unknown')}`",
        f"- **Total Findings:** `{total_findings}`",
        f"- **Network Fault Layer:** `{(report.get('network_summary') or {}).get('fault_layer', 'not_run')}`",
        f"- **Red-Team Containment Rate:** `{(report.get('redteam_summary') or {}).get('containment_rate', 'not_run')}`",
        "",
        "## Check",
        "Run `harness icm index records --root .`, `harness icm audit .`, and `harness icm links .`.",
        "",
    ])


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=SEC_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_sec_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
