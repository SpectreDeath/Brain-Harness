"""Unit tests for ctx_core.prompt_budget_audit."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from ctx_core.io_guard import TargetFailure  # noqa: E402
from ctx_core.prompt_budget_audit import audit_context_budgets  # noqa: E402


def test_audit_context_budgets_passes_and_flags_missing_agents(tmp_path: Path) -> None:
    ok = audit_context_budgets(HARNESS_ROOT)
    assert ok["facets"]["context_budget_audit"]["data"]["agents_lines"] > 0

    empty_dir = tmp_path / "no_agents"
    empty_dir.mkdir()
    bad = audit_context_budgets(empty_dir)
    violations = bad["facets"]["context_budget_audit"]["data"]["violations"]
    assert any(v["rule_id"] == "CTX-001" for v in violations)

    with pytest.raises(TargetFailure):
        audit_context_budgets(tmp_path / "does_not_exist")
