"""Shift-left pre-commit security gate: secrets, suppression hygiene & SAST sinks."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, bounded_read_text, redact_sensitive_text, sanitize_path

_SUPPRESSION_RX = re.compile(r"#\s*(?:noqa|type:\s*ignore|nosec|pylint:\s*disable)\b(.*)$", re.IGNORECASE)
_SAST_SINKS: tuple[tuple[str, str, re.Pattern[str], str], ...] = (
    ("KPD-SAST-001", "high", re.compile(r"\b(?:eval|exec)\s*\("), "Dynamic code execution (`eval`/`exec`) intercepted by shift-left gate."),
    ("KPD-SAST-002", "high", re.compile(r"\bshell\s*=\s*True\b"), "Subprocess `shell=True` intercepted by shift-left gate."),
    ("KPD-SAST-003", "high", re.compile(r"\bpickle\.(?:loads|load)\s*\("), "Unsafe pickle deserialization intercepted."),
)


def scan_shift_left_text(source_text: str, *, source_label: str = "<staged_file>") -> dict[str, Any]:
    """Scan a staged file for secrets, unjustified lint suppressions, and SAST sinks."""
    loc = sanitize_path(source_label)
    findings: list[dict[str, Any]] = []

    for idx, line in enumerate(source_text.splitlines(), 1):
        redacted, secret_hits = redact_sensitive_text(line)
        if secret_hits:
            findings.append({
                "rule_id": "KPD-SEC-001",
                "severity": "critical",
                "scanner": "secret_gitleaks",
                "location": loc,
                "line": idx,
                "message": f"Secret pattern intercepted ({secret_hits}): {redacted.strip()[:100]}",
            })
        m_sup = _SUPPRESSION_RX.search(line)
        if m_sup:
            tail = m_sup.group(1).strip()
            if len(tail) < 4:
                findings.append({
                    "rule_id": "KPD-SUP-001",
                    "severity": "medium",
                    "scanner": "suppression_hygiene",
                    "location": loc,
                    "line": idx,
                    "message": "Blank/unscoped suppression comment (`# noqa` / `# nosec` / `# type: ignore`) without rule code or rationale.",
                })
        for rid, sev, rx, msg in _SAST_SINKS:
            if rx.search(line):
                findings.append({
                    "rule_id": rid,
                    "severity": sev,
                    "scanner": "sast_devskim",
                    "location": loc,
                    "line": idx,
                    "message": msg,
                })

    passed = not any(f["severity"] in ("critical", "high") for f in findings)
    facets = {
        "shift_left_gate": make_facet(
            "shift_left_gate",
            {
                "passed": passed,
                "finding_count": len(findings),
                "findings": findings,
            },
            coverage=CoverageDeclaration.complete("shift_left"),
            item_count=len(findings),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="shift_left_scan",
        facets=facets,
        signatures=[make_signature("shift_left_gate", "pass" if passed else "blocked", {"findings": len(findings)})],
        source_mode="static_analysis",
        sha256=sha256_hex(source_text),
    )


def scan_shift_left_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    return scan_shift_left_text(bounded_read_text(path, b.max_bytes, operation="scan_shift_left_file"), source_label=str(path))
