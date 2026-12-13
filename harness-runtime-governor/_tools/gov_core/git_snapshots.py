"""Pure-stdlib metadata & exclusion rules for external private git undo snapshots (no subprocess in core)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .io_guard import TargetFailure

GIT_SAFE_PREFIX = (
    "git",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.quotePath=false",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "gc.auto=0",
)
GIT_IDENTITY = ("-c", "user.name=gov_snapshot", "-c", "user.email=snapshot@localhost")
ALWAYS_EXCLUDED = (
    ".git/",
    "node_modules/",
    ".venv/",
    "venv/",
    "__pycache__/",
    "*.pyc",
    ".mypy_cache/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".tox/",
    ".DS_Store",
)
MAX_SNAPSHOT_FILE_BYTES = 1024 * 1024


class SnapshotConflict(TargetFailure):
    """Raised when concurrent human edits collide with an automated turn rollback."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = list(paths)
        shown = ", ".join(paths[:10]) + (f" and {len(paths) - 10} more" if len(paths) > 10 else "")
        super().__init__(
            "conflict",
            f"Concurrent edits detected on {shown}; nothing restored without force=True",
            operation="snapshot_restore",
        )


def private_store_path(store_root: str | Path, workdir: str | Path) -> Path:
    """Compute an external git_dir path isolated from *workdir*."""
    w = Path(workdir).resolve()
    key = hashlib.sha256(str(w).encode("utf-8")).hexdigest()[:16]
    return Path(store_root).resolve() / f"{w.name or 'root'}-{key}"


def validate_snapshot_workdir(workdir: str | Path) -> Path:
    """Ensure snapshot workdir exists and is not $HOME or filesystem root."""
    w = Path(workdir).resolve()
    home_dir = Path.home().resolve()
    if w == home_dir or w.parent == w:
        raise TargetFailure("selection", f"Snapshot engine refuses to track {w} directly", operation="validate_snapshot_workdir")
    if not w.is_dir():
        raise TargetFailure("not_found", f"Working directory not found: {w}", operation="validate_snapshot_workdir")
    return w


def build_snapshot_exclude_lines(workdir: Path, *, max_file_bytes: int = MAX_SNAPSHOT_FILE_BYTES) -> list[str]:
    """Compute private info/exclude rules filtering caches and oversized blobs (>1 MiB)."""
    lines = list(ALWAYS_EXCLUDED)
    for p in sorted(workdir.rglob("*")):
        if not p.is_file() or ".git" in p.parts:
            continue
        try:
            if p.stat().st_size > max_file_bytes:
                lines.append("/" + p.relative_to(workdir).as_posix())
        except OSError:
            continue
    return list(dict.fromkeys(lines))


def build_snapshot_git_argv(git_dir: Path, workdir: Path, *args: str) -> list[str]:
    """Build hardened git command argv with fsmonitor=false and explicit git-dir/work-tree."""
    return [*GIT_SAFE_PREFIX, "--git-dir", str(git_dir), "--work-tree", str(workdir), *args]
