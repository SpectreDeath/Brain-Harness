"""Tamper-evident sec_core.bundle/2 packing, merged SARIF 2.1.0, KG triples & ICM record cards."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
import sys
from typing import Any
from .envelope import canonical_json, sha256_hex
from .io_guard import TargetFailure, sanitize_path, utc_now_iso

_REPO_ROOT = Path(__file__).resolve().parents[3]
_HAS_COMPOSE = (_REPO_ROOT / "_compose" / "contracts.py").is_file()
if _HAS_COMPOSE and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    if not _HAS_COMPOSE:
        raise ImportError("_compose/contracts.py not found in standalone copy")
    from _compose.contracts import (  # noqa: E402
        DEFAULT_AGENT_RESULT_BUDGET_BYTES,
        bundle_checksum,
        deliver_budgeted_result as _deliver_budgeted_contract,
        inspect_standard_bundle,
        pack_standard_bundle,
        verify_envelope_integrity as _verify_envelope_contract,
    )
except ImportError:
    DEFAULT_AGENT_RESULT_BUDGET_BYTES = 16_384
    _STD_REQUIRED_KEYS = ("schema", "artifact", "facets", "signatures", "provider", "source_provenance")

    def bundle_checksum(prefix: str, core_body: dict[str, Any]) -> str:
        return f"{prefix.rstrip(':')}:{sha256_hex(canonical_json(core_body))}"

    def _verify_envelope_contract(
        envelope: dict[str, Any],
        *,
        required_keys: Sequence[str] = _STD_REQUIRED_KEYS,
        unsealed_keys: Sequence[str] = ("evidence_id", "budgets_applied"),
        error_cls: type[Exception] = ValueError,
        operation: str = "verify_envelope_integrity",
        source_label: str = "<envelope>",
        missing_kind: str = "malformed",
        format_name: str | None = None,
        integrity_check: str = "evidence_id",
    ) -> None:
        if not isinstance(envelope, dict):
            raise error_cls("malformed", f"Envelope must be a JSON object in {source_label}", operation=operation, format=format_name)  # type: ignore[call-arg]
        missing = [k for k in required_keys if k not in envelope]
        if missing:
            raise error_cls(missing_kind, f"Envelope missing required keys in {source_label}: {', '.join(missing)}", operation=operation, format=format_name)  # type: ignore[call-arg]
        ev = envelope.get("evidence_id")
        if not isinstance(ev, str) or not ev.startswith("ev:"):
            raise error_cls("integrity", f"Envelope missing ev: digest in {source_label}", operation=operation, integrity_check=integrity_check, format=format_name)  # type: ignore[call-arg]
        unsealed = set(unsealed_keys)
        expected = "ev:" + sha256_hex(canonical_json({k: v for k, v in envelope.items() if k not in unsealed}))
        if ev != expected:
            raise error_cls("integrity", f"Envelope evidence_id checksum mismatch in {source_label}: {ev} != {expected}", operation=operation, integrity_check=integrity_check, format=format_name)  # type: ignore[call-arg]

    def pack_standard_bundle(
        envelopes: Sequence[dict[str, Any]],
        *,
        schema: str,
        prefix: str,
        case_id: str = "case",
        notes: str = "",
        verify_integrity: bool = True,
        required_keys: Sequence[str] = _STD_REQUIRED_KEYS,
        error_cls: type[Exception] = ValueError,
    ) -> dict[str, Any]:
        verified: list[dict[str, Any]] = []
        for env in envelopes:
            if verify_integrity:
                _verify_envelope_contract(env, required_keys=required_keys, error_cls=error_cls)
            verified.append(env)
        core_body = {
            "schema": schema,
            "case_id": case_id,
            "created_at_utc": utc_now_iso(),
            "notes": notes,
            "envelope_count": len(verified),
            "evidence_ids": [e["evidence_id"] for e in verified],
            "envelopes": verified,
        }
        return {**core_body, "bundle_id": bundle_checksum(prefix, core_body)}

    def inspect_standard_bundle(
        bundle: dict[str, Any],
        *,
        expected_schema: str,
        prefix: str,
        verify: bool = True,
        operation: str = "inspect_bundle",
        required_keys: Sequence[str] = _STD_REQUIRED_KEYS,
        error_cls: type[Exception] = ValueError,
    ) -> dict[str, Any]:
        if not isinstance(bundle, dict) or bundle.get("schema") != expected_schema:
            raise error_cls("malformed", f"Not a {expected_schema} payload", operation=operation)  # type: ignore[call-arg]
        envelopes = bundle.get("envelopes") or []
        if verify:
            bid = bundle.get("bundle_id")
            if not isinstance(bid, str) or ":" not in bid:
                raise error_cls("integrity", "Bundle missing valid bundle_id in <bundle>", operation=operation, integrity_check="bundle_id")  # type: ignore[call-arg]
            expected = bundle_checksum(prefix, {k: v for k, v in bundle.items() if k != "bundle_id"})
            if bid != expected:
                raise error_cls("integrity", f"Bundle checksum mismatch in <bundle>: {bid} != {expected}", operation=operation, integrity_check="bundle_id")  # type: ignore[call-arg]
            for env in envelopes:
                _verify_envelope_contract(env, required_keys=required_keys, error_cls=error_cls, operation=operation)
        return {
            "schema": expected_schema,
            "bundle_id": bundle.get("bundle_id"),
            "case_id": bundle.get("case_id"),
            "envelope_count": len(envelopes),
            "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
            "evidence_ids": [e.get("evidence_id") for e in envelopes],
        }

    def _deliver_budgeted_contract(
        payload: dict[str, Any],
        *,
        bundle_schema: str,
        inspect_fn: Callable[[dict[str, Any]], dict[str, Any]],
        detail: str = "auto",
        max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    ) -> dict[str, Any]:
        raw_bytes = len(canonical_json(payload).encode("utf-8"))
        if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
            return payload
        if payload.get("schema") == bundle_schema:
            return {**inspect_fn(payload), "budget_truncated": True, "full_bytes": raw_bytes}
        return payload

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
        entry: dict[str, Any] = {
            "ruleId": rid,
            "level": _SEV_TO_SARIF_LEVEL.get(str(f.get("severity", "medium")), "warning"),
            "message": {"text": str(f.get("message") or "")},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": sanitize_path(str(f.get("location") or "unknown"))},
                    "region": {"startLine": max(1, int(f.get("line") or 1))},
                }
            }],
        }
        if f.get("fingerprints"):
            entry["fingerprints"] = f["fingerprints"]
        if f.get("partial_fingerprints"):
            entry["partialFingerprints"] = f["partial_fingerprints"]
        if f.get("suppressions"):
            entry["suppressions"] = f["suppressions"]
        if f.get("security_severity") is not None:
            entry["properties"] = {"security-severity": str(f["security_severity"])}
        results.append(entry)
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
