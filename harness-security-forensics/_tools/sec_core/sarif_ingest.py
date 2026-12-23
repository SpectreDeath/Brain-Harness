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
_SEVERITY_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3}
_VALID_SUPPRESSION_STATUSES = frozenset({"accepted", "underReview", "rejected"})
_MAX_OCCURRENCES_PER_FINDING = 32


def _fail_malformed(reason: str, source_label: str) -> TargetFailure:
    return TargetFailure("malformed", reason, operation="ingest_sarif_payload", path=source_label, format="sarif")


def _parse_fingerprints(raw: Any, label: str) -> tuple[dict[str, str] | None, str | None]:
    if raw is None:
        return {}, None
    if not isinstance(raw, dict):
        return None, f"{label} must be an object"
    out: dict[str, str] = {}
    for k, v in sorted(raw.items()):
        if not isinstance(k, str) or not k.strip() or not isinstance(v, str):
            return None, f"{label}[{k!r}] must map non-empty string key to string value"
        out[k] = v
    return out, None


def _parse_suppressions(raw: Any, label: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return None, f"{label} must be a list"
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            return None, f"{label}[{idx}] must be an object"
        raw_status = entry.get("status")
        if raw_status is None:
            status = "accepted"
        elif isinstance(raw_status, str) and raw_status in _VALID_SUPPRESSION_STATUSES:
            status = raw_status
        else:
            return None, f"{label}[{idx}].status invalid value {raw_status!r}"
        raw_kind = entry.get("kind")
        kind = raw_kind if isinstance(raw_kind, str) and raw_kind.strip() else "inSource"
        raw_just = entry.get("justification")
        if raw_just is not None and not isinstance(raw_just, str):
            return None, f"{label}[{idx}].justification must be a string"
        justification, _ = redact_sensitive_text(raw_just or "")
        out.append({"kind": kind, "status": status, "justification": justification})
    return out, None


def _parse_security_severity(props: Any) -> float | None:
    if not isinstance(props, dict) or "security-severity" not in props:
        return None
    raw = props["security-severity"]
    if isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not (0.0 <= val <= 10.0):
        return None
    return round(val, 2)


def _severity_score_to_level(score: float) -> str:
    if score >= 7.0:
        return "error"
    if score >= 4.0:
        return "warning"
    if score > 0.0:
        return "note"
    return "none"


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
    suppressed_findings: list[dict[str, Any]] = []
    seen_active: dict[tuple[str, str, int, str], dict[str, Any]] = {}
    seen_suppressed: dict[tuple[str, str, int, str], dict[str, Any]] = {}
    drivers: list[str] = []
    sev_counts: dict[str, int] = {"high": 0, "medium": 0, "low": 0, "info": 0}
    suppressed_sev_counts: dict[str, int] = {"high": 0, "medium": 0, "low": 0, "info": 0}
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

            rule_obj = rule_meta.get(rule_id, {})
            sec_sev = _parse_security_severity(res.get("properties"))
            if sec_sev is None:
                sec_sev = _parse_security_severity(rule_obj.get("properties"))

            raw_level = res.get("level")
            if raw_level is not None:
                if isinstance(raw_level, str) and raw_level.strip().lower() in _LEVEL_TO_SEVERITY:
                    level = raw_level.strip().lower()
                else:
                    _reject(f"runs[{run_idx}].results[{res_idx}] invalid level {raw_level!r}")
                    continue
            else:
                def_cfg = rule_obj.get("defaultConfiguration")
                def_lvl = def_cfg.get("level") if isinstance(def_cfg, dict) else None
                if def_lvl is not None:
                    if isinstance(def_lvl, str) and def_lvl.strip().lower() in _LEVEL_TO_SEVERITY:
                        level = def_lvl.strip().lower()
                    else:
                        _reject(f"runs[{run_idx}].results[{res_idx}] rule defaultConfiguration.level invalid {def_lvl!r}")
                        continue
                elif sec_sev is not None:
                    level = _severity_score_to_level(sec_sev)
                else:
                    level = "warning"
            severity = _LEVEL_TO_SEVERITY[level]

            suppressions, sup_err = _parse_suppressions(res.get("suppressions"), f"runs[{run_idx}].results[{res_idx}].suppressions")
            if sup_err is not None or suppressions is None:
                _reject(sup_err or "invalid suppressions")
                continue
            is_suppressed = any(s["status"] == "accepted" for s in suppressions)

            fingerprints, fp_err = _parse_fingerprints(res.get("fingerprints"), f"runs[{run_idx}].results[{res_idx}].fingerprints")
            if fp_err is not None or fingerprints is None:
                _reject(fp_err or "invalid fingerprints")
                continue
            partial_fps, pfp_err = _parse_fingerprints(res.get("partialFingerprints"), f"runs[{run_idx}].results[{res_idx}].partialFingerprints")
            if pfp_err is not None or partial_fps is None:
                _reject(pfp_err or "invalid partialFingerprints")
                continue

            raw_msg_obj = res.get("message")
            if raw_msg_obj is not None and not isinstance(raw_msg_obj, dict):
                _reject(f"runs[{run_idx}].results[{res_idx}].message is not an object")
                continue
            msg_text = (raw_msg_obj or {}).get("text")
            if msg_text is not None and not isinstance(msg_text, str):
                _reject(f"runs[{run_idx}].results[{res_idx}].message.text is not a string")
                continue
            if not isinstance(msg_text, str):
                short_desc = rule_obj.get("shortDescription")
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
            bucket_map = seen_suppressed if is_suppressed else seen_active
            bucket_list = suppressed_findings if is_suppressed else findings
            bucket_sev = suppressed_sev_counts if is_suppressed else sev_counts

            if key in bucket_map:
                existing = bucket_map[key]
                if driver_name not in existing["drivers"]:
                    existing["drivers"].append(driver_name)
                    existing["drivers"].sort()
                existing["corroboration_count"] += 1
                existing["corroborated"] = len(existing["drivers"]) > 1
                if len(existing["occurrences"]) < _MAX_OCCURRENCES_PER_FINDING:
                    existing["occurrences"].append({"driver": driver_name, "run_index": run_idx})
                for fk, fv in fingerprints.items():
                    existing["fingerprints"].setdefault(fk, fv)
                for pfk, pfv in partial_fps.items():
                    existing["partial_fingerprints"].setdefault(pfk, pfv)
                if sec_sev is not None and (existing["security_severity"] is None or sec_sev > existing["security_severity"]):
                    existing["security_severity"] = sec_sev
                if _SEVERITY_RANK[severity] > _SEVERITY_RANK[existing["severity"]]:
                    old_sev = existing["severity"]
                    bucket_sev[old_sev] = max(0, bucket_sev.get(old_sev, 0) - 1)
                    bucket_sev[severity] = bucket_sev.get(severity, 0) + 1
                    existing["severity"] = severity
                    existing["level"] = level
                continue

            if len(findings) + len(suppressed_findings) >= b.max_findings:
                omitted += 1
                continue

            record: dict[str, Any] = {
                "rule_id": rule_id,
                "severity": severity,
                "level": level,
                "driver": driver_name,
                "drivers": [driver_name],
                "corroboration_count": 1,
                "corroborated": False,
                "occurrences": [{"driver": driver_name, "run_index": run_idx}],
                "location": uri,
                "line": line,
                "message": msg,
                "source": "sarif_2.1.0",
                "suppressed": is_suppressed,
                "suppressions": suppressions,
                "fingerprints": dict(sorted(fingerprints.items())),
                "partial_fingerprints": dict(sorted(partial_fps.items())),
                "security_severity": sec_sev,
            }
            bucket_map[key] = record
            bucket_list.append(record)
            bucket_sev[severity] = bucket_sev.get(severity, 0) + 1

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
                "suppressed_count": len(suppressed_findings),
                "rejected_count": rejected_count,
                "rejection_reasons": rejection_reasons,
                "invocation_failed": invocation_failed,
                "severity_counts": sev_counts,
                "suppressed_severity_counts": suppressed_sev_counts,
                "findings": findings,
                "suppressed_findings": suppressed_findings,
            },
            coverage=cov,
            item_count=len(findings),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="sarif",
        facets=facets,
        signatures=[make_signature("sarif_2.1.0", ",".join(drivers) or "unknown", {"findings": len(findings), "suppressed": len(suppressed_findings)})],
        limitations=limitations,
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(payload, sort_keys=True, default=str)),
    )


def ingest_sarif_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    data = bounded_read_json(path, b.max_bytes, operation="ingest_sarif_file")
    return ingest_sarif_payload(data, source_label=str(path), budgets=b)
