"""Tests for AST-based Python type hygiene audit (KPD-TYPE-001..005) and audit-types CLI."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from kpd_core import audit_python_type_hygiene


def test_clean_typed_python_passes_and_private_helpers_skipped_by_default() -> None:
    clean_src = (
        "from __future__ import annotations\n\n"
        "class Widget:\n"
        "    def __init__(self, name: str) -> None:\n"
        "        self.name = name\n\n"
        "    def render(self, count: int) -> str:\n"
        "        return self.name * count\n\n"
        "def _internal_helper(x):\n"
        "    return x  # type: ignore[return-value]\n\n"
        "def public_api(item: Widget, df: object) -> str:\n"
        "    return str(df) + item.render(1)\n"
    )
    env = audit_python_type_hygiene(clean_src)
    data = env["facets"]["type_hygiene"]["data"]
    assert data["compliant"] is True
    assert data["finding_count"] == 0
    assert data["checked_function_count"] == 3

    strict_env = audit_python_type_hygiene(clean_src, include_private=True)
    strict_data = strict_env["facets"]["type_hygiene"]["data"]
    assert strict_data["compliant"] is False
    assert {f["rule_id"] for f in strict_data["findings"]} == {"KPD-TYPE-001", "KPD-TYPE-002"}


def test_flags_missing_annotations_any_leaks_cast_and_blind_type_ignore() -> None:
    bad_src = (
        "import typing\n"
        "from typing import Any, cast\n\n"
        "class Service:\n"
        "    @staticmethod\n"
        "    def parse(raw) -> dict[str, Any]:\n"
        "        val = cast(dict[str, Any], raw)\n"
        "        extra = typing.cast(int, raw.get('n'))  # type: ignore\n"
        "        return {'val': val, 'extra': extra}\n\n"
        "def untyped_return(x: int):\n"
        "    return x\n"
    )
    env = audit_python_type_hygiene(bad_src)
    data = env["facets"]["type_hygiene"]["data"]
    assert data["compliant"] is False
    rules = {f["rule_id"] for f in data["findings"]}
    assert rules == {
        "KPD-TYPE-001",
        "KPD-TYPE-002",
        "KPD-TYPE-003",
        "KPD-TYPE-004",
        "KPD-TYPE-005",
    }
    assert data["by_rule"]["KPD-TYPE-004"] == 2
    assert data["by_rule"]["KPD-TYPE-005"] == 1


def test_kpd_cli_audit_types(tmp_path: Path) -> None:
    cli = HARNESS_ROOT / ".agents" / "skills" / "plugin-seam-and-mirror-auditor" / "scripts" / "kpd_cli.py"
    target = tmp_path / "sample.py"
    target.write_text("from typing import Any\n\ndef handle(payload: Any) -> int:\n    return 1\n", encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(cli), "audit-types", str(target)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    res = json.loads(proc.stdout)
    assert res["facets"]["type_hygiene"]["data"]["by_rule"] == {"KPD-TYPE-003": 1}
