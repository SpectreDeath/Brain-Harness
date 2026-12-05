"""Synthetic compliant plugin module fixture for Rule 12 & mirror audits."""

from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class AuditRecord:
    plugin: str
    passed: bool

    def __post_init__(self) -> None:
        if not self.plugin:
            raise ValueError("plugin required")


def run_audit(target: str) -> AuditRecord:
    return AuditRecord(plugin=target, passed=True)


def emit_report(record: AuditRecord) -> dict[str, object]:
    return {"plugin": record.plugin, "passed": record.passed}
