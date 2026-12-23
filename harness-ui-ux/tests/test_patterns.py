"""Tests for pure-stdlib interaction pattern reference library (data parsed, never executed)."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from uiux_core.io_guard import TargetFailure  # noqa: E402
from uiux_core.patterns import load_pattern_index, lookup_pattern, search_patterns  # noqa: E402


def test_default_pattern_library_loads_and_matches_guidance() -> None:
    index = load_pattern_index()
    assert index["schema"] == "uiux_core.pattern_index/1"
    assert index["pattern_count"] == 12
    assert len(index["index_sha256"]) == 64

    dialog = lookup_pattern("dialog")
    assert dialog["pattern"]["aria_role"] == "dialog"
    assert "Escape" in dialog["pattern"]["keyboard_keys"]
    assert "prefers-reduced-motion" in dialog["guidance_markdown"]

    res = search_patterns("roving", category="navigation")
    ids = {m["id"] for m in res["matches"]}
    assert "tabs" in ids


def test_pattern_index_rejects_executable_keys_and_path_escapes(tmp_path: Path) -> None:
    pdir = tmp_path / "patterns"
    gdir = pdir / "guidance"
    gdir.mkdir(parents=True)
    (gdir / "safe.md").write_text("# Safe\n", encoding="utf-8")

    def _base_entry(**overrides: object) -> dict[str, object]:
        entry: dict[str, object] = {
            "id": "safe",
            "name": "Safe",
            "category": "action",
            "status": "stable",
            "summary": "Inert data entry",
            "guidance_file": "safe.md",
            "aria_role": "button",
            "keyboard_keys": ["Enter"],
            "min_touch_target_px": 44,
            "reduced_motion_requirement": "respect_media_query",
            "tags": ["safe"],
            "when_to_use": ["Testing"],
            "avoid_when": ["Never"],
        }
        entry.update(overrides)
        return entry

    # Executable key rejected
    (pdir / "index.json").write_text(
        json.dumps({"schema": "uiux_core.pattern_index/1", "patterns": [_base_entry(exec="__import__('os').system('echo bad')")]}),
        encoding="utf-8",
    )
    with pytest.raises(TargetFailure) as exc:
        load_pattern_index(pdir)
    assert exc.value.failure_kind == "malformed"

    # Path traversal rejected
    (pdir / "index.json").write_text(
        json.dumps({"schema": "uiux_core.pattern_index/1", "patterns": [_base_entry(guidance_file="../index.json")]}),
        encoding="utf-8",
    )
    with pytest.raises(TargetFailure) as exc2:
        load_pattern_index(pdir)
    assert exc2.value.failure_kind == "access"

    # Code-like strings in summary are parsed purely as inert data, never executed
    marker = tmp_path / "pwned.txt"
    payload_str = f"__import__('pathlib').Path({str(marker)!r}).write_text('x')"
    (pdir / "index.json").write_text(
        json.dumps({"schema": "uiux_core.pattern_index/1", "patterns": [_base_entry(summary=payload_str)]}),
        encoding="utf-8",
    )
    loaded = load_pattern_index(pdir)
    assert not marker.exists()
    assert loaded["patterns"][0]["summary"] == payload_str

    # Touch target below WCAG 24px floor rejected in index
    (pdir / "index.json").write_text(
        json.dumps({"schema": "uiux_core.pattern_index/1", "patterns": [_base_entry(min_touch_target_px=16)]}),
        encoding="utf-8",
    )
    with pytest.raises(TargetFailure) as exc3:
        load_pattern_index(pdir)
    assert exc3.value.failure_kind == "malformed"
