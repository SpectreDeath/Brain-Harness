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


def _fail_malformed(reason: str, source_label: str) -> TargetFailure:
    return TargetFailure("malformed", reason, operation="ingest_sarif_payload", path=source_label, format="sarif")


def ingest_sarif_payload(
    payload: dict[str, Any],
    *,
    source_label: str = "<sarif>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse and normalize a SARIF 2.1.0 document into a canonical ``sec_core.envelope/1``."""
    b = budgets or Budgets()
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("version"), str)
        or payload.get("version") != "2.1.0"
        or not isinstance(payload.get("runs"), list)
    ):
        raise _fail_malformed("Payload is not a valid SARIF 2.1.0 document", source_label)

    runs = payload["runs"]
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, str]] = set()
    drivers: list[str] = []
    sev_counts: dict[str, int] = {"high": 0, "medium": 0, "low": 0, "info": 0}
    limitations: list[str] = []
    omitted = 0
    rejected_count = 0
    rejection_reasons: list[str] = []
    valid_runs = 0
    invocation_failed = False

    def _reject(reason: str) -> None:
        nonlocal rejected_count
        rejected_count += 1
        if len(rejection_reasons) < 20:
            rejection_reasons.append(reason)

    for run_idx, run in enumerate(runs):
        if not isinstance(run, dict):
            raise _fail_malformed(f"SARIF runs[{run_idx}] must be an object", source_label)

        tool_obj = run.get("tool")
        if tool_obj is not None and not isinstance(tool_obj, dict):
            raise _fail_malformed(f"SARIF runs[{run_idx}].tool must be an object", source_label)
        driver = (tool_obj or {}).get("driver")
        if driver is not None and not isinstance(driver, dict):
            raise _fail_malformed(f"SARIF runs[{run_idx}].tool.driver must be an object", source_label)
        driver = driver or {}

        raw_rules = driver.get("rules")
        if raw_rules is not None and not isinstance(raw_rules, list):
            raise _fail_malformed(f"SARIF runs[{run_idx}].tool.driver.rules must be a list", source_label)

        raw_invocations = run.get("invocations")
        if raw_invocations is not None and not isinstance(raw_invocations, list):
            raise _fail_malformed(f"SARIF runs[{run_idx}].invocations must be a list", source_label)
        for inv_idx, inv in enumerate(raw_invocations or []):
            if not isinstance(inv, dict):
                raise _fail_malformed(f"SARIF runs[{run_idx}].invocations[{inv_idx}] must be an object", source_label)
            exec_ok = inv.get("executionSuccessful")
            if exec_ok is not None and not isinstance(exec_ok, bool):
                raise _fail_malformed(f"SARIF runs[{run_idx}].invocations[{inv_idx}].executionSuccessful must be a boolean", source_label)
            if exec_ok is False:
                invocation_failed = True
                limitations.append(f"SARIF run {run_idx} invocation {inv_idx} reported executionSuccessful=false")

        raw_results = run.get("results")
        if raw_results is None:
            results_list: list[Any] = []
        elif isinstance(raw_results, list):
            results_list = raw_results
        else:
            raise _fail_malformed(f"SARIF runs[{run_idx}].results must be a list", source_label)

        valid_runs += 1
        d_name = driver.get("name")
        if d_name is not None and not isinstance(d_name, str):
            raise _fail_malformed(f"SARIF runs[{run_idx}].tool.driver.name must be a string", source_label)
        driver_name = d_name.strip() if isinstance(d_name, str) and d_name.strip() else "unknown"
        if driver_name not in drivers:
            drivers.append(driver_name)

        rule_meta = {
            str(r["id"]): r
            for r in (raw_rules or [])
            if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"].strip()
        }

        for res_idx, res in enumerate(results_list):
            if not isinstance(res, dict):
                _reject(f"runs[{run_idx}].results[{res_idx}] is not an object")
                continue

            raw_rule_id = res.get("ruleId")
            if not isinstance(raw_rule_id, str) or not raw_rule_id.strip():
                _reject(f"runs[{run_idx}].results[{res_idx}] missing non-empty string ruleId")
                continue
            rule_id = raw_rule_id.strip()

            raw_level = res.get("level")
            if raw_level is None:
                level = "warning"
            elif isinstance(raw_level, str) and raw_level.strip().lower() in _LEVEL_TO_SEVERITY:
                level = raw_level.strip().lower()
            else:
                _reject(f"runs[{run_idx}].results[{res_idx}] invalid level {raw_level!r}")
                continue
            severity = _LEVEL_TO_SEVERITY[level]

            raw_msg_obj = res.get("message")
            if raw_msg_obj is not None and not isinstance(raw_msg_obj, dict):
                _reject(f"runs[{run_idx}].results[{res_idx}].message is not an object")
                continue
            msg_text = (raw_msg_obj or {}).get("text")
            if msg_text is not None and not isinstance(msg_text, str):
                _reject(f"runs[{run_idx}].results[{res_idx}].message.text is not a string")
                continue
            if not isinstance(msg_text, str):
                short_desc = rule_meta.get(rule_id, {}).get("shortDescription")
                msg_text = short_desc.get("text") if isinstance(short_desc, dict) and isinstance(short_desc.get("text"), str) else ""
            msg, _ = redact_sensitive_text(msg_text)

            raw_locs = res.get("locations")
            if raw_locs is not None and not isinstance(raw_locs, list):
                _reject(f"runs[{run_idx}].results[{res_idx}].locations is not a list")
                continue
            uri = "unknown"
            line = 0
            if raw_locs:
                loc0 = raw_locs[0]
                if not isinstance(loc0, dict):
                    _reject(f"runs[{run_idx}].results[{res_idx}].locations[0] is not an object")
                    continue
                phys = loc0.get("physicalLocation")
                if phys is not None and not isinstance(phys, dict):
                    _reject(f"runs[{run_idx}].results[{res_idx}].locations[0].physicalLocation is not an object")
                    continue
                phys = phys or {}
                art_loc = phys.get("artifactLocation")
                if art_loc is not None and not isinstance(art_loc, dict):
                    _reject(f"runs[{run_idx}].results[{res_idx}].locations[0].physicalLocation.artifactLocation is not an object")
                    continue
                raw_uri_val = (art_loc or {}).get("uri")
                if raw_uri_val is not None and not isinstance(raw_uri_val, str):
                    _reject(f"runs[{run_idx}].results[{res_idx}] artifactLocation.uri is not a string")
                    continue
                raw_uri = (raw_uri_val or "unknown").replace("\\", "/")
                if raw_uri and not raw_uri.startswith(("/", "http://", "https://")) and ".." not in Path(raw_uri).parts and ":" not in raw_uri:
                    uri = raw_uri
                else:
                    uri = sanitize_path(raw_uri)
                region = phys.get("region")
                if region is not None and not isinstance(region, dict):
                    _reject(f"runs[{run_idx}].results[{res_idx}].locations[0].physicalLocation.region is not an object")
                    continue
                raw_line = (region or {}).get("startLine")
                if raw_line is not None:
                    if isinstance(raw_line, bool) or not isinstance(raw_line, int) or raw_line < 0:
                        _reject(f"runs[{run_idx}].results[{res_idx}] invalid startLine {raw_line!r}")
                        continue
                    line = raw_line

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
                "driver": driver_name,
                "location": uri,
                "line": line,
                "message": msg,
                "source": "sarif_2.1.0",
            })

    if valid_runs == 0:
        limitations.append("SARIF document contains zero runs; absence cannot be claimed.")
        cov = CoverageDeclaration(scope="sarif", status="unknown", truncated=False, omitted_count=omitted + rejected_count)
    elif invocation_failed:
        cov = CoverageDeclaration(scope="sarif", status="unknown", truncated=omitted > 0, omitted_count=omitted + rejected_count)
    elif omitted > 0 or rejected_count > 0:
        if rejected_count:
            limitations.append(f"Rejected {rejected_count} malformed SARIF result(s).")
        cov = CoverageDeclaration.partial(omitted_count=omitted + rejected_count, scope="sarif", truncated=omitted > 0)
    else:
        cov = CoverageDeclaration.complete("sarif")

    facets = {
        "sarif_findings": make_facet(
            "sarif_findings",
            {
                "drivers": drivers,
                "finding_count": len(findings),
                "rejected_count": rejected_count,
                "rejection_reasons": rejection_reasons,
                "invocation_failed": invocation_failed,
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
        limitations=limitations,
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(payload, sort_keys=True, default=str)),
    )


def ingest_sarif_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    data = bounded_read_json(path, b.max_bytes, operation="ingest_sarif_file")
    return ingest_sarif_payload(data, source_label=str(path), budgets=b)
