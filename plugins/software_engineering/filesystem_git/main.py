"""Filesystem & Git tools for Brain Harness autonomous agents."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any
import structlog

from harness.kernel.context import ServiceContext, ServiceKey
from harness.plugins.base import HarnessPlugin
from harness.services.filesystem_git import (
    FILESYSTEM_GIT_KEY,
    DirListResult,
    FileReadResult,
    FileWriteResult,
    FilesystemGitService,
    GitDiffResult,
    GitLogResult,
    GitStatusResult,
    SearchResult,
)

logger = structlog.get_logger(__name__)


def _resolve_contained(raw_path: str | Path, root: Path | None = None) -> Path:
    base = (root or Path.cwd()).resolve()
    p = Path(raw_path)
    candidate = p if p.is_absolute() else (base / p)
    resolved = candidate.resolve()
    if resolved != base and not resolved.is_relative_to(base):
        raise ValueError(f"Path escapes workspace root ({base}): {raw_path!r}")
    return resolved


def fs_read_file(path: str, start_line: int | None = None, end_line: int | None = None) -> dict[str, Any]:
    """Read file content with optional line-slice."""
    try:
        p = _resolve_contained(path)
        if not p.exists():
            return {"status": "error", "error": f"File not found: {path}"}
        if not p.is_file():
            return {"status": "error", "error": f"Path is not a file: {path}"}

        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        total_lines = len(lines)

        s_idx = max(0, (start_line - 1)) if start_line is not None else 0
        e_idx = min(total_lines, end_line) if end_line is not None else total_lines

        sliced_content = "\n".join(lines[s_idx:e_idx])
        return {
            "status": "ok",
            "path": str(p),
            "total_lines": total_lines,
            "start_line": s_idx + 1 if total_lines > 0 else 0,
            "end_line": e_idx,
            "content": sliced_content,
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


def fs_write_file(path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
    """Write or overwrite text content to a file."""
    try:
        p = _resolve_contained(path)
        if p.exists() and not overwrite:
            return {
                "status": "error",
                "error": f"File already exists: {path}. Set overwrite=true to replace.",
            }

        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {
            "status": "ok",
            "path": str(p),
            "bytes_written": len(content.encode("utf-8")),
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


def fs_list_dir(path: str = ".", max_depth: int = 2) -> dict[str, Any]:
    """List directory contents recursively up to max_depth."""
    try:
        root = _resolve_contained(path)
        if not root.exists():
            return {"status": "error", "error": f"Directory not found: {path}"}
        if not root.is_dir():
            return {"status": "error", "error": f"Path is not a directory: {path}"}

        entries: list[dict[str, Any]] = []

        def _scan(current: Path, depth: int) -> None:
            if depth > max_depth:
                return
            for item in sorted(current.iterdir()):
                if item.name.startswith(".") and item.name in (".git", ".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache"):
                    continue
                is_directory = item.is_dir()
                entry: dict[str, Any] = {
                    "name": item.name,
                    "rel_path": str(item.relative_to(root)),
                    "is_dir": is_directory,
                }
                if is_directory:
                    try:
                        entry["children_count"] = len(list(item.iterdir()))
                    except Exception:
                        entry["children_count"] = 0
                    entries.append(entry)
                    _scan(item, depth + 1)
                else:
                    try:
                        entry["size_bytes"] = item.stat().st_size
                    except Exception:
                        entry["size_bytes"] = 0
                    entries.append(entry)

        _scan(root, 1)
        return {"status": "ok", "root": str(root), "count": len(entries), "entries": entries}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def fs_search_text(pattern: str, search_path: str = ".", case_sensitive: bool = False) -> dict[str, Any]:
    """Search for pattern across text files."""
    try:
        root = _resolve_contained(search_path)
        if not root.exists():
            return {"status": "error", "error": f"Search path not found: {search_path}"}

        flags = 0 if case_sensitive else re.IGNORECASE
        regex = re.compile(pattern, flags)
        matches: list[dict[str, Any]] = []

        for current_root, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", "node_modules", "venv", ".venv")]

            for file_name in files:
                file_path = Path(current_root) / file_name
                if file_path.is_symlink():
                    continue
                try:
                    resolved_file = file_path.resolve()
                    if not resolved_file.is_relative_to(root):
                        continue
                    text = resolved_file.read_text(encoding="utf-8", errors="ignore")
                except (OSError, UnicodeDecodeError):
                    continue

                for line_no, line in enumerate(text.splitlines(), start=1):
                    if regex.search(line):
                        matches.append({
                            "file": str(file_path.relative_to(root)),
                            "line_number": line_no,
                            "line_content": line.strip()[:200],
                        })
                        if len(matches) >= 50:
                            break
                if len(matches) >= 50:
                    break

        return {"status": "ok", "pattern": pattern, "match_count": len(matches), "matches": matches}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def git_status(repo_path: str = ".") -> dict[str, Any]:
    """Get status of the git repository."""
    try:
        cwd = _resolve_contained(repo_path)
        res = subprocess.run(
            ["git", "status", "--porcelain=v1", "-b"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if res.returncode != 0:
            return {"status": "error", "error": res.stderr.strip() or "Git command failed"}

        lines = res.stdout.splitlines()
        branch_line = lines[0] if lines else "## unknown"
        modified_files = [line.strip() for line in lines[1:] if line.strip()]

        return {
            "status": "ok",
            "branch": branch_line.lstrip("# ").strip(),
            "dirty": len(modified_files) > 0,
            "changed_files_count": len(modified_files),
            "changes": modified_files,
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


def git_diff(repo_path: str = ".", target: str | None = None) -> dict[str, Any]:
    """Get git diff."""
    try:
        cwd = _resolve_contained(repo_path)
        cmd = ["git", "diff"]
        if target:
            if "\x00" in target or target.startswith("-") or target.startswith(":"):
                return {"status": "error", "error": f"Unsafe git diff target: {target!r}"}
            if ".." in target:
                parts = [pt for pt in re.split(r"\.{2,3}", target) if pt]
                rev_ok = bool(parts) and all(
                    subprocess.run(
                        ["git", "rev-parse", "--verify", "--quiet", pt],
                        cwd=str(cwd),
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    ).returncode == 0
                    for pt in parts
                )
            else:
                rev_ok = (
                    subprocess.run(
                        ["git", "rev-parse", "--verify", "--quiet", target],
                        cwd=str(cwd),
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    ).returncode == 0
                )
            if rev_ok:
                cmd.append(target)
            else:
                t_path = Path(target)
                resolved_t = (t_path if t_path.is_absolute() else (cwd / t_path)).resolve()
                if resolved_t != cwd and not resolved_t.is_relative_to(cwd):
                    return {"status": "error", "error": f"Diff target escapes repository root: {target!r}"}
                if not resolved_t.exists():
                    ls_res = subprocess.run(
                        ["git", "ls-files", "--", target],
                        cwd=str(cwd),
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    if ls_res.returncode != 0 or not ls_res.stdout.strip():
                        return {"status": "error", "error": f"Unknown diff revision or path: {target!r}"}
                cmd.extend(["--", target])

        res = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if res.returncode != 0:
            return {"status": "error", "error": res.stderr.strip() or "Git diff failed"}

        return {"status": "ok", "diff": res.stdout}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def git_log(repo_path: str = ".", max_commits: int = 10) -> dict[str, Any]:
    """Get git commit history."""
    try:
        cwd = _resolve_contained(repo_path)
        limit = max(1, min(int(max_commits), 500))
        res = subprocess.run(
            ["git", "log", f"-n{limit}", "--pretty=format:%H|%an|%ad|%s", "--date=short"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if res.returncode != 0:
            return {"status": "error", "error": res.stderr.strip() or "Git log failed"}

        commits: list[dict[str, str]] = []
        for line in res.stdout.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                commits.append({
                    "hash": parts[0],
                    "author": parts[1],
                    "date": parts[2],
                    "subject": parts[3],
                })

        return {"status": "ok", "count": len(commits), "commits": commits}
    except Exception as e:
        return {"status": "error", "error": str(e)}


class FilesystemGitPlugin(HarnessPlugin, FilesystemGitService):
    """Harness Plugin providing filesystem operations and Git integration."""

    name = "plugin.filesystem_git"
    version = "1.0.0"
    description = "Filesystem & Git tools for Brain Harness autonomous agents"
    trusted = True

    @property
    def provides(self) -> list[ServiceKey[Any]]:
        return [FILESYSTEM_GIT_KEY]

    @property
    def requires(self) -> list[ServiceKey[Any]]:
        return []

    async def on_load(self, ctx: ServiceContext) -> None:
        logger.info("loading_plugin", plugin=self.name)
        ctx.provide(FILESYSTEM_GIT_KEY, self, provider=self.name)

    async def on_enable(self) -> None:
        logger.info("enabling_plugin", plugin=self.name)

    async def on_disable(self) -> None:
        logger.info("disabling_plugin", plugin=self.name)

    async def on_unload(self) -> None:
        logger.info("unloading_plugin", plugin=self.name)

    # -------------------------------------------------------------------------
    # FilesystemGitService Protocol Implementation
    # -------------------------------------------------------------------------

    def read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> FileReadResult:
        res = fs_read_file(path=path, start_line=start_line, end_line=end_line)
        return FileReadResult(
            status=res["status"],
            path=res.get("path", path),
            total_lines=res.get("total_lines", 0),
            start_line=res.get("start_line", 0),
            end_line=res.get("end_line", 0),
            content=res.get("content", ""),
            error=res.get("error"),
        )

    def write_file(
        self,
        path: str,
        content: str,
        overwrite: bool = False,
    ) -> FileWriteResult:
        res = fs_write_file(path=path, content=content, overwrite=overwrite)
        return FileWriteResult(
            status=res["status"],
            path=res.get("path", path),
            bytes_written=res.get("bytes_written", 0),
            error=res.get("error"),
        )

    def list_dir(
        self,
        path: str = ".",
        max_depth: int = 2,
    ) -> DirListResult:
        res = fs_list_dir(path=path, max_depth=max_depth)
        return DirListResult(
            status=res["status"],
            root=res.get("root", path),
            count=res.get("count", 0),
            entries=res.get("entries", []),
            error=res.get("error"),
        )

    def search_text(
        self,
        pattern: str,
        search_path: str = ".",
        case_sensitive: bool = False,
    ) -> SearchResult:
        res = fs_search_text(pattern=pattern, search_path=search_path, case_sensitive=case_sensitive)
        return SearchResult(
            status=res["status"],
            pattern=res.get("pattern", pattern),
            match_count=res.get("match_count", 0),
            matches=res.get("matches", []),
            error=res.get("error"),
        )

    def git_status(self, repo_path: str = ".") -> GitStatusResult:
        res = git_status(repo_path=repo_path)
        return GitStatusResult(
            status=res["status"],
            branch=res.get("branch", ""),
            dirty=res.get("dirty", False),
            changed_files_count=res.get("changed_files_count", 0),
            changes=res.get("changes", []),
            error=res.get("error"),
        )

    def git_diff(self, repo_path: str = ".", target: str | None = None) -> GitDiffResult:
        res = git_diff(repo_path=repo_path, target=target)
        return GitDiffResult(
            status=res["status"],
            diff=res.get("diff", ""),
            error=res.get("error"),
        )

    def git_log(self, repo_path: str = ".", max_commits: int = 10) -> GitLogResult:
        res = git_log(repo_path=repo_path, max_commits=max_commits)
        return GitLogResult(
            status=res["status"],
            count=res.get("count", 0),
            commits=res.get("commits", []),
            error=res.get("error"),
        )

# Module-level plugin singleton (Rule 45)
plugin = FilesystemGitPlugin()
