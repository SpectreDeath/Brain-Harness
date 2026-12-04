"""Passive unified-diff / commit-history security triage (Mantis-style prioritization)."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, bounded_read_text, redact_sensitive_text, sanitize_path

_SENSITIVE_PATH_RX = re.compile(r"(?:\.env(?:\.|$)|id_rsa|\.pem$|docks\.json$|spawn_tree_digest\.json$|auth|permission|acl|rbac)", re.IGNORECASE)
_DIFF_RISK_PATTERNS: tuple[tuple[str, str, re.Pattern[str], str], ...] = (
    ("SEC-DIFF-001", "high", re.compile(r"\bverify\s*=\s*False\b"), "TLS certificate verification disabled (`verify=False`)."),
    ("SEC-DIFF-002", "high", re.compile(r"\bshell\s*=\s*True\b"), "Subprocess `shell=True` introduced in diff."),
    ("SEC-DIFF-003", "high", re.compile(r"\bchmod\s+(?:0?777|a\+rwx)\b"), "World-writable permission mask introduced."),
    ("SEC-DIFF-004", "medium", re.compile(r"(?i)\b(?:disable_auth|skip_verify|allow_all|no_verify)\b"), "Security guard bypass flag introduced."),
)


def triage_unified_diff(
    diff_text: str,
    *,
    source_label: str = "<diff>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Passively inspect a unified diff/patch for credential leaks, boundary edits & unsafe flags."""
    b = budgets or Budgets()
    lines = diff_text.splitlines()
    truncated = len(lines) > b.max_lines
    if truncated:
        lines = lines[: b.max_lines]

    current_file = "unknown"
    line_no = 0
    findings: list[dict[str, Any]] = []
    touched_files: list[str] = []

    for raw in lines:
        if raw.startswith("+++ "):
            cand = raw[4:].strip()
            if cand.startswith("b/"):
                cand = cand[2:]
            current_file = sanitize_path(cand)
            if current_file not in touched_files:
                touched_files.append(current_file)
            if _SENSITIVE_PATH_RX.search(current_file):
                findings.append({
                    "rule_id": "SEC-DIFF-BOUNDARY",
                    "severity": "medium",
                    "location": current_file,
                    "line": 0,
                    "message": f"Patch touches security/boundary-sensitive path `{current_file}`.",
                    "source": "commit_triage",
                })
            continue
        if raw.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw)
            line_no = int(m.group(1)) - 1 if m else 0
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            line_no += 1
            added = raw[1:]
            redacted, hits = redact_sensitive_text(added)
            if hits:
                findings.append({
                    "rule_id": "SEC-DIFF-SECRET",
                    "severity": "high",
                    "location": current_file,
                    "line": line_no,
                    "message": f"Added line contains credential/secret pattern ({hits}): {redacted.strip()[:120]}",
                    "source": "commit_triage",
                })
            for rid, sev, rx, msg in _DIFF_RISK_PATTERNS:
                if rx.search(added):
                    findings.append({
                        "rule_id": rid,
                        "severity": sev,
                        "location": current_file,
                        "line": line_no,
                        "message": msg,
                        "source": "commit_triage",
                    })
        elif not raw.startswith("-"):
            line_no += 1

    high_cnt = sum(1 for f in findings if f["severity"] == "high")
    priority = "critical" if high_cnt >= 2 else ("high" if high_cnt == 1 else ("medium" if findings else "low"))
    cov = CoverageDeclaration.partial(scope="commits") if truncated else CoverageDeclaration.complete("commits")
    facets = {
        "commit_triage": make_facet(
            "commit_triage",
            {
                "priority": priority,
                "touched_files": touched_files,
                "finding_count": len(findings),
                "findings": findings,
            },
            coverage=cov,
            item_count=len(findings),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="commit_diff",
        facets=facets,
        signatures=[make_signature("commit_triage", priority, {"files": len(touched_files), "findings": len(findings)})],
        source_mode="static_analysis",
        sha256=sha256_hex(diff_text),
    )


def triage_diff_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation="triage_diff_file")
    return triage_unified_diff(text, source_label=str(path), budgets=b)
