"""Repository hygiene budgets: tracked-file size ceiling and external-bundle dedupe."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent

# Current largest tracked blobs on main (baseline snapshot):
#   experiments/spider_decisions/results/snapshots/grm.json (~2.58 MB)
#   experiments/spider_decisions/results/snapshots/vault.json (~1.80 MB)
#   uv.lock (~0.77 MB)
_MAX_TRACKED_FILE_BYTES = 3 * 1024 * 1024  # 3 MiB


@pytest.mark.unit
def test_tracked_files_stay_within_size_budget() -> None:
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=_REPO_ROOT,
        capture_output=True,
        check=True,
    )
    rel_paths = [p.decode("utf-8") for p in proc.stdout.split(b"\x00") if p]
    assert rel_paths, "Expected git ls-files to report tracked files"

    oversized: list[tuple[str, int]] = []
    for rel in rel_paths:
        fp = _REPO_ROOT / rel
        if not fp.is_file():
            continue
        size = fp.stat().st_size
        if size > _MAX_TRACKED_FILE_BYTES:
            oversized.append((rel, size))

    assert not oversized, f"Tracked files exceed {_MAX_TRACKED_FILE_BYTES} bytes: {oversized}"


@pytest.mark.unit
def test_no_nested_duplicate_pocock_skills_main() -> None:
    dup_dir = _REPO_ROOT / "plugins" / "external" / "Pocock-skills-main" / "skills-main"
    assert not dup_dir.exists(), f"Redundant nested duplicate directory present: {dup_dir}"
