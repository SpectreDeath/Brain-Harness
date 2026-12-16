"""SARIF 2.1.0 ingestion & normalization (consumes re_core export_sarif_security_findings)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json, redact_sensitive_text, sanitize_path

_LEVEL_TO_SEVERITY = {
    "error": "high",
    "warning": "medium",
    "note": "low",
    "none": "info",
}


def ingest_sarif_payload(
    payload: dict[str, Any],
    *,
    source_label: str = "<sarif>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse and normalize a SARIF 2.1.0 document into a canonical ``sec_core.envelope/1``."""
    b = budgets or Budgets()
    if not isinstance(payload, dict) or str(payload.get("version") or "") != "2.1.0" or not isinstance(payload.get("runs"), list):
        raise TargetFailure("malformed", "Payload is not a valid SARIF 2.1.0 document", operation="ingest_sarif_payload", path=source_label, format="sarif")

    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, str]] = set()
    drivers: list[str] = []
    sev_counts: dict[str, int] = {"high": 0, "medium": 0, "low": 0, "info": 0}
    omitted = 0

    for run in payload["runs"]:
        if not isinstance(run, dict):
            continue
        driver = ((run.get("tool") or {}).get("driver") or {})
        d_name = str(driver.get("name") or "unknown")
        if d_name not in drivers:
            drivers.append(d_name)
        rule_meta = {
            str(r.get("id")): r for r in (driver.get("rules") or []) if isinstance(r, dict) and r.get("id")
        }
        for res in run.get("results") or []:
            if not isinstance(res, dict):
                continue
            rule_id = str(res.get("ruleId") or "unknown")
            level = str(res.get("level") or "warning").lower()
            severity = _LEVEL_TO_SEVERITY.get(level, "medium")
            raw_msg = str(((res.get("message") or {}).get("text")) or rule_meta.get(rule_id, {}).get("shortDescription", {}).get("text") or "")
            msg, _ = redact_sensitive_text(raw_msg)

            locs = res.get("locations") or []
            uri = "unknown"
            line = 0
            if locs and isinstance(locs[0], dict):
                phys = locs[0].get("physicalLocation") or {}
                raw_uri = str(((phys.get("artifactLocation") or {}).get("uri")) or "unknown").replace("\\", "/")
                if raw_uri and not raw_uri.startswith(("/", "http://", "https://")) and ".." not in Path(raw_uri).parts and ":" not in raw_uri:
                    uri = raw_uri
                else:
                    uri = sanitize_path(raw_uri)
                line = int(((phys.get("region") or {}).get("startLine")) or 0)

            key = (rule_id, uri, line, msg)
            if key in seen:
                continue
            if len(findings) >= b.max_findings:
                omitted += 1
                continue
            seen.add(key)
            sev_counts[severity] = sev_counts.get(severity, 0) + 1
            findings.append({
                "rule_id": rule_id,
                "severity": severity,
                "level": level,
                "driver": d_name,
                "location": uri,
                "line": line,
                "message": msg,
                "source": "sarif_2.1.0",
            })

    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="sarif") if omitted else CoverageDeclaration.complete("sarif")
    facets = {
        "sarif_findings": make_facet(
            "sarif_findings",
            {
                "drivers": drivers,
                "finding_count": len(findings),
                "severity_counts": sev_counts,
                "findings": findings,
            },
            coverage=cov,
            item_count=len(findings),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="sarif",
        facets=facets,
        signatures=[make_signature("sarif_2.1.0", ",".join(drivers) or "unknown", {"findings": len(findings)})],
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(payload, sort_keys=True, default=str)),
    )


def ingest_sarif_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    data = bounded_read_json(path, b.max_bytes, operation="ingest_sarif_file")
    return ingest_sarif_payload(data, source_label=str(path), budgets=b)
