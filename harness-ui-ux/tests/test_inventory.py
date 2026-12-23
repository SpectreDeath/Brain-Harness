"""Tests for read-only in-place design-token and component inventory over declared roots."""

from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from uiux_core.inventory import inventory_declared_roots  # noqa: E402
from uiux_core.io_guard import TargetFailure  # noqa: E402


def test_inventory_reads_sample_root_in_place() -> None:
    sample_root = HARNESS_ROOT / "fixtures" / "sample_ui_root"
    env = inventory_declared_roots(
        [{"id": "sample-ui", "path": "sample_ui_root"}],
        base_dir=HARNESS_ROOT / "fixtures",
        target_path="fixtures/sample_ui_root",
    )
    assert env["evidence_id"].startswith("ev:")
    data = env["facets"]["design_inventory"]["data"]
    assert data["read_only_in_place"] is True
    assert data["root_count"] == 1
    assert data["token_count"] == 8
    assert data["component_count"] == 1
    assert data["components"][0]["name"] == "Dialog"
    assert data["components"][0]["aria_roles"] == ["dialog"]
    assert data["components"][0]["has_reduced_motion"] is True
    # Paths are portable relative POSIX paths, never leaking absolute local paths
    for tok in data["tokens"]:
        assert not Path(tok["path"]).is_absolute()
        assert tok["file_sha256"].startswith("sha256:")
    # Verify root stayed clean (no extra files written)
    assert sorted(p.name for p in sample_root.iterdir()) == ["Dialog.tsx", "design.tokens.json", "tokens.css"]


def test_inventory_scrubs_secrets_and_enforces_budgets_and_missing_root(tmp_path: Path) -> None:
    root = tmp_path / "ui"
    root.mkdir()
    (root / "tokens.css").write_text(":root { --api-key: supersecret; --color-bg: #fff; }\n", encoding="utf-8")

    env = inventory_declared_roots([{"id": "demo", "path": str(root)}])
    data = env["facets"]["design_inventory"]["data"]
    assert data["redacted_token_count"] == 1
    by_name = {t["name"]: t["value"] for t in data["tokens"]}
    assert by_name["--api-key"] == "[redacted]"
    assert by_name["--color-bg"] == "#fff"

    # Empty roots rejected
    with pytest.raises(TargetFailure) as exc_empty:
        inventory_declared_roots([])
    assert exc_empty.value.failure_kind == "selection"

    # Missing root rejected
    with pytest.raises(TargetFailure) as exc_missing:
        inventory_declared_roots([{"id": "missing", "path": str(tmp_path / "nope")}])
    assert exc_missing.value.failure_kind == "selection"

    # Budget enforced
    with pytest.raises(TargetFailure) as exc_budget:
        inventory_declared_roots([{"id": "demo", "path": str(root)}], max_files=0)
    assert exc_budget.value.failure_kind == "selection"


def test_inventory_rejects_escaping_symlink(tmp_path: Path) -> None:
    outside = tmp_path / "outside.css"
    outside.write_text(":root { --leak: red; }\n", encoding="utf-8")
    root = tmp_path / "ui"
    root.mkdir()
    link = root / "escape.css"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")

    with pytest.raises(TargetFailure) as exc:
        inventory_declared_roots([{"id": "ui", "path": str(root)}])
    assert exc.value.failure_kind == "access"
