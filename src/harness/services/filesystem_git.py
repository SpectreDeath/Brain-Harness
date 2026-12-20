"""Filesystem and Git Workspace Service protocol, models, and ServiceKey."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field
import structlog

from harness.kernel.context import ServiceKey

logger = structlog.get_logger()


class FileReadResult(BaseModel):
    """Result of reading file content."""

    status: str = Field(default="ok", description="Status indicator")
    path: str = Field(default="", description="Resolved file path")
    total_lines: int = Field(default=0, description="Total line count in file")
    start_line: int = Field(default=0, description="Start line of sliced window")
    end_line: int = Field(default=0, description="End line of sliced window")
    content: str = Field(default="", description="Sliced text content")
    error: str | None = Field(default=None, description="Error details if read failed")


class FileWriteResult(BaseModel):
    """Result of writing file content."""

    status: str = Field(default="ok", description="Status indicator")
    path: str = Field(default="", description="Target file path")
    bytes_written: int = Field(default=0, description="Count of bytes written")
    error: str | None = Field(default=None, description="Error details if write failed")


class DirListResult(BaseModel):
    """Result of directory listing."""

    status: str = Field(default="ok", description="Status indicator")
    root: str = Field(default="", description="Root directory path")
    count: int = Field(default=0, description="Count of discovered file/dir entries")
    entries: list[dict[str, Any]] = Field(default_factory=list, description="List of directory entries")
    error: str | None = Field(default=None, description="Error details if listing failed")


class SearchResult(BaseModel):
    """Result of pattern searching across text files."""

    status: str = Field(default="ok", description="Status indicator")
    pattern: str = Field(default="", description="Queried search regex pattern")
    match_count: int = Field(default=0, description="Total matching lines found")
    matches: list[dict[str, Any]] = Field(default_factory=list, description="Matching line entries with file and line numbers")
    error: str | None = Field(default=None, description="Error details if search failed")


class GitStatusResult(BaseModel):
    """Result of querying git status."""

    status: str = Field(default="ok", description="Status indicator")
    branch: str = Field(default="", description="Current active branch name")
    dirty: bool = Field(default=False, description="True if uncommitted changes exist")
    changed_files_count: int = Field(default=0, description="Count of changed files")
    changes: list[str] = Field(default_factory=list, description="List of changed file paths")
    error: str | None = Field(default=None, description="Error details if command failed")


class GitDiffResult(BaseModel):
    """Result of querying git diff."""

    status: str = Field(default="ok", description="Status indicator")
    diff: str = Field(default="", description="Unified diff output")
    error: str | None = Field(default=None, description="Error details if command failed")


class GitLogResult(BaseModel):
    """Result of querying git log history."""

    status: str = Field(default="ok", description="Status indicator")
    count: int = Field(default=0, description="Count of retrieved commits")
    commits: list[dict[str, str]] = Field(default_factory=list, description="Commit records with hash, author, date, subject")
    error: str | None = Field(default=None, description="Error details if command failed")


class GitCommitResult(BaseModel):
    """Result of committing a transactional workspace change."""

    status: str = Field(default="ok", description="Status indicator (ok, error, clean)")
    commit_hash: str | None = Field(default=None, description="Created commit hash if committed")
    message: str = Field(default="", description="Commit message used")
    files_committed: int = Field(default=0, description="Number of changed files committed")
    error: str | None = Field(default=None, description="Error details if commit failed")


class GitRollbackResult(BaseModel):
    """Result of rolling back uncommitted or failed workspace changes."""

    status: str = Field(default="ok", description="Status indicator")
    files_reverted: list[str] = Field(default_factory=list, description="Reverted file paths")
    target_hash: str | None = Field(default=None, description="Target hash reset to if specified")
    error: str | None = Field(default=None, description="Error details if rollback failed")


@runtime_checkable
class FilesystemGitService(Protocol):
    """Protocol for filesystem operations and Git version control."""

    def read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> FileReadResult:
        """Read file content with optional line-slice."""
        ...

    def write_file(
        self,
        path: str,
        content: str,
        overwrite: bool = False,
    ) -> FileWriteResult:
        """Write or overwrite text content to a file."""
        ...

    def list_dir(
        self,
        path: str = ".",
        max_depth: int = 2,
    ) -> DirListResult:
        """List directory contents recursively up to max_depth."""
        ...

    def search_text(
        self,
        pattern: str,
        search_path: str = ".",
        case_sensitive: bool = False,
    ) -> SearchResult:
        """Search for pattern across text files."""
        ...

    def git_status(self, repo_path: str = ".") -> GitStatusResult:
        """Get status of the git repository."""
        ...

    def git_diff(self, repo_path: str = ".", target: str | None = None) -> GitDiffResult:
        """Get git diff."""
        ...

    def git_log(self, repo_path: str = ".", max_commits: int = 10) -> GitLogResult:
        """Get git commit history."""
        ...

    def commit_transaction(
        self,
        message: str,
        repo_path: str = ".",
        author: str = "Harness Agent <agent@harness.local>",
        paths: list[str] | None = None,
    ) -> GitCommitResult:
        """Stage modified workspace files (or specific paths) and commit with message."""
        ...

    def rollback_transaction(
        self,
        repo_path: str = ".",
        target_hash: str | None = None,
        paths: list[str] | None = None,
        allow_untracked_clean: bool = False,
    ) -> GitRollbackResult:
        """Discard uncommitted modifications and restore clean workspace state."""
        ...

    def get_uncommitted_diff(self, repo_path: str = ".") -> GitDiffResult:
        """Retrieve unified diff of all uncommitted workspace changes."""
        ...


FILESYSTEM_GIT_KEY: ServiceKey[FilesystemGitService] = ServiceKey("service.filesystem_git")


_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9_./^~@{}-]+$")


class DefaultFilesystemGitService:
    """Default standard implementation of FilesystemGitService.

    All filesystem and git paths are confined to ``workspace_root`` (defaults to cwd).
    Git arguments reject leading dashes (flag injection) and separate pathspecs via ``--``.
    Rollbacks refuse unscoped calls unless ``paths`` or ``target_hash`` is explicitly provided.
    """

    def __init__(self, workspace_root: Path | str | None = None) -> None:
        self._workspace_root: Path = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()

    def _resolve_contained(self, raw_path: str | Path) -> Path:
        p = Path(raw_path)
        candidate = p if p.is_absolute() else (self._workspace_root / p)
        resolved = candidate.resolve()
        if resolved != self._workspace_root and not resolved.is_relative_to(self._workspace_root):
            raise ValueError(f"Path escapes workspace root ({self._workspace_root}): {raw_path!r}")
        return resolved

    @staticmethod
    def _reject_git_flag(value: str, *, label: str) -> str:
        if not value or "\x00" in value or value.startswith("-") or value.startswith(":"):
            raise ValueError(f"Unsafe git {label} (leading dash, pathspec magic, or empty): {value!r}")
        return value

    def _validate_git_paths(self, paths: list[str], repo_root: Path) -> list[str]:
        safe: list[str] = []
        for raw in paths:
            if not raw:
                continue
            self._reject_git_flag(raw, label="path")
            if any(ch in raw for ch in ("*", "?", "[")):
                raise ValueError(f"Glob pathspec refused for scoped git operation: {raw!r}")
            p = Path(raw)
            candidate = p if p.is_absolute() else (repo_root / p)
            # Check symlink on the literal entry before .resolve() so symlinks pointing at
            # tracked targets keep their own repo-relative path instead of rewriting to the target.
            parent_resolved = candidate.parent.resolve()
            if parent_resolved != repo_root and not parent_resolved.is_relative_to(repo_root):
                raise ValueError(f"Git path must stay strictly inside repository root (not root itself): {raw!r}")
            lexical_entry = parent_resolved / candidate.name
            if candidate.is_symlink() or lexical_entry.is_symlink():
                if lexical_entry == repo_root or not lexical_entry.is_relative_to(repo_root):
                    raise ValueError(f"Git path must stay strictly inside repository root (not root itself): {raw!r}")
                safe.append(lexical_entry.relative_to(repo_root).as_posix())
                continue
            resolved = candidate.resolve()
            if resolved == repo_root or not resolved.is_relative_to(repo_root):
                raise ValueError(f"Git path must stay strictly inside repository root (not root itself): {raw!r}")
            if resolved.is_dir():
                raise ValueError(f"Directory pathspec refused for scoped git operation (specify files): {raw!r}")
            safe.append(resolved.relative_to(repo_root).as_posix())
        return safe

    def read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> FileReadResult:
        try:
            p = self._resolve_contained(path)
        except ValueError as err:
            return FileReadResult(status="error", path=path, error=str(err))
        if not p.exists() or not p.is_file():
            return FileReadResult(status="error", path=path, error=f"File not found: {path}")
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            total = len(lines)
            s = max(1, start_line or 1)
            e = min(total, end_line or total)
            content = "".join(lines[s - 1 : e])
            return FileReadResult(status="ok", path=str(p), total_lines=total, start_line=s, end_line=e, content=content)
        except Exception as err:
            return FileReadResult(status="error", path=path, error=str(err))

    def write_file(
        self,
        path: str,
        content: str,
        overwrite: bool = False,
    ) -> FileWriteResult:
        try:
            p = self._resolve_contained(path)
        except ValueError as err:
            return FileWriteResult(status="error", path=path, error=str(err))
        if p.exists() and not overwrite:
            return FileWriteResult(status="error", path=path, error="File exists and overwrite is False")
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            bytes_written = p.write_text(content, encoding="utf-8")
            return FileWriteResult(status="ok", path=str(p), bytes_written=bytes_written)
        except Exception as err:
            return FileWriteResult(status="error", path=path, error=str(err))

    def list_dir(self, path: str = ".", max_depth: int = 2) -> DirListResult:
        try:
            p = self._resolve_contained(path)
        except ValueError as err:
            return DirListResult(status="error", root=path, error=str(err))
        if not p.exists() or not p.is_dir():
            return DirListResult(status="error", root=path, error=f"Directory not found: {path}")
        try:
            entries: list[dict[str, Any]] = []
            for root, dirs, files in os.walk(p):
                rel = os.path.relpath(root, p)
                depth = 0 if rel == "." else rel.count(os.sep) + 1
                if depth > max_depth:
                    dirs.clear()
                    continue
                for d in dirs:
                    entries.append({"name": d, "type": "directory", "rel_path": os.path.join(rel, d)})
                for f in files:
                    entries.append({"name": f, "type": "file", "rel_path": os.path.join(rel, f)})
            return DirListResult(status="ok", root=str(p), count=len(entries), entries=entries)
        except Exception as err:
            return DirListResult(status="error", root=path, error=str(err))

    def search_text(self, pattern: str, search_path: str = ".", case_sensitive: bool = False) -> SearchResult:
        try:
            p = self._resolve_contained(search_path)
        except ValueError as err:
            return SearchResult(status="error", pattern=pattern, error=str(err))
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            compiled = re.compile(pattern, flags)
            matches: list[dict[str, Any]] = []
            for root, _, files in os.walk(p, followlinks=False):
                for f in files:
                    full = os.path.join(root, f)
                    if os.path.islink(full):
                        continue
                    try:
                        resolved_file = Path(full).resolve()
                        if not resolved_file.is_relative_to(p):
                            continue
                        with open(resolved_file, "r", encoding="utf-8", errors="ignore") as fp:
                            for idx, line in enumerate(fp, start=1):
                                if compiled.search(line):
                                    matches.append({"file": full, "line": idx, "content": line.strip()})
                    except Exception:
                        pass
            return SearchResult(status="ok", pattern=pattern, match_count=len(matches), matches=matches)
        except Exception as err:
            return SearchResult(status="error", pattern=pattern, error=str(err))

    def _run_git(self, args: list[str], repo_path: str = ".") -> tuple[int, str, str]:
        repo_root = self._resolve_contained(repo_path)
        res = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return res.returncode, res.stdout, res.stderr

    def git_status(self, repo_path: str = ".") -> GitStatusResult:
        try:
            code, out, err = self._run_git(["status", "--porcelain", "-b"], repo_path)
        except ValueError as exc:
            return GitStatusResult(status="error", error=str(exc))
        if code != 0:
            return GitStatusResult(status="error", error=err or "git status failed")
        lines = out.strip().splitlines()
        branch = lines[0].replace("##", "").strip() if lines else "unknown"
        changes = [line[3:].strip() for line in lines[1:] if len(line) > 3]
        return GitStatusResult(status="ok", branch=branch, dirty=len(changes) > 0, changed_files_count=len(changes), changes=changes)

    def git_diff(self, repo_path: str = ".", target: str | None = None) -> GitDiffResult:
        args = ["diff"]
        if target:
            try:
                self._reject_git_flag(target, label="diff target")
                if ".." in target:
                    parts = [pt for pt in re.split(r"\.{2,3}", target) if pt]
                    rev_ok = bool(parts) and all(
                        self._run_git(["rev-parse", "--verify", "--quiet", pt], repo_path)[0] == 0
                        for pt in parts
                    )
                else:
                    rev_ok = self._run_git(["rev-parse", "--verify", "--quiet", target], repo_path)[0] == 0
            except ValueError as exc:
                return GitDiffResult(status="error", error=str(exc))
            if rev_ok:
                args.append(target)
            else:
                try:
                    repo_root = self._resolve_contained(repo_path)
                    t_path = Path(target)
                    resolved = (t_path if t_path.is_absolute() else (repo_root / t_path)).resolve()
                    if resolved != repo_root and not resolved.is_relative_to(repo_root):
                        return GitDiffResult(status="error", error=f"Diff target escapes repository root: {target!r}")
                except ValueError as exc:
                    return GitDiffResult(status="error", error=str(exc))
                if not resolved.exists():
                    # Check if target is a known tracked path (e.g. deleted file)
                    ls_code, ls_out, _ = self._run_git(["ls-files", "--", target], repo_path)
                    if ls_code != 0 or not ls_out.strip():
                        return GitDiffResult(status="error", error=f"Unknown diff revision or path: {target!r}")
                args.extend(["--", target])
        try:
            code, out, err = self._run_git(args, repo_path)
        except ValueError as exc:
            return GitDiffResult(status="error", error=str(exc))
        if code != 0:
            return GitDiffResult(status="error", error=err or "git diff failed")
        return GitDiffResult(status="ok", diff=out)

    def git_log(self, repo_path: str = ".", max_commits: int = 10) -> GitLogResult:
        limit = max(1, min(int(max_commits), 500))
        try:
            code, out, err = self._run_git(["log", f"-n{limit}", "--pretty=format:%H|%an|%ad|%s"], repo_path)
        except ValueError as exc:
            return GitLogResult(status="error", error=str(exc))
        if code != 0:
            return GitLogResult(status="error", error=err or "git log failed")
        commits: list[dict[str, str]] = []
        for line in out.strip().splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                commits.append({"hash": parts[0], "author": parts[1], "date": parts[2], "subject": parts[3]})
        return GitLogResult(status="ok", count=len(commits), commits=commits)

    def commit_transaction(
        self,
        message: str,
        repo_path: str = ".",
        author: str = "Harness Agent <agent@harness.local>",
        paths: list[str] | None = None,
    ) -> GitCommitResult:
        try:
            repo_root = self._resolve_contained(repo_path)
        except ValueError as exc:
            return GitCommitResult(status="error", error=str(exc))

        # Check if dirty
        status = self.git_status(repo_path)
        if status.status != "ok":
            return GitCommitResult(status="error", error=status.error)
        if not status.dirty:
            return GitCommitResult(status="clean", message=message, files_committed=0)

        # Stage and commit scoped paths or workspace files (Rule 8)
        if paths:
            try:
                safe_paths = self._validate_git_paths(paths, repo_root)
            except ValueError as exc:
                return GitCommitResult(status="error", error=str(exc))
            add_args = ["add", "--"] + safe_paths
        else:
            add_args = ["add", "-A"]
        add_code, _, add_err = self._run_git(add_args, repo_path)
        if add_code != 0:
            return GitCommitResult(status="error", error=f"git add failed: {add_err}")

        commit_code, commit_out, commit_err = self._run_git(
            ["commit", f"--author={author}", "-m", message],
            repo_path,
        )
        if commit_code != 0:
            return GitCommitResult(status="error", error=f"git commit failed: {commit_err}")

        # Get latest commit hash
        hash_code, hash_out, _ = self._run_git(["rev-parse", "HEAD"], repo_path)
        commit_hash = hash_out.strip() if hash_code == 0 else None

        return GitCommitResult(
            status="ok",
            commit_hash=commit_hash,
            message=message,
            files_committed=len(paths) if paths else status.changed_files_count,
        )

    def rollback_transaction(
        self,
        repo_path: str = ".",
        target_hash: str | None = None,
        paths: list[str] | None = None,
        allow_untracked_clean: bool = False,
    ) -> GitRollbackResult:
        try:
            repo_root = self._resolve_contained(repo_path)
        except ValueError as exc:
            return GitRollbackResult(status="error", error=str(exc))

        if not target_hash and not paths:
            return GitRollbackResult(
                status="error",
                error="Unscoped rollback refused; specify recorded paths or an explicit target_hash.",
            )

        status = self.git_status(repo_path)
        reverted_files = status.changes if status.status == "ok" else []

        if target_hash:
            if target_hash.startswith("-") or not _SAFE_GIT_REF_RE.fullmatch(target_hash):
                return GitRollbackResult(status="error", error=f"Unsafe git target_hash: {target_hash!r}")
            code, _, err = self._run_git(["reset", "--hard", target_hash], repo_path)
            if code != 0:
                return GitRollbackResult(status="error", error=f"git reset failed: {err}")
        elif paths:
            try:
                p_args = self._validate_git_paths(paths, repo_root)
            except ValueError as exc:
                return GitRollbackResult(status="error", error=str(exc))
            if not p_args:
                return GitRollbackResult(
                    status="error",
                    error="Unscoped rollback refused; specify at least one valid path inside repo root.",
                )
            # Use -z NUL-delimited output so non-ASCII/quoted/escaped/newline filenames are never mangled
            ls_code, ls_out, ls_err = self._run_git(["ls-files", "-z", "--"] + p_args, repo_path)
            if ls_code == 0 and ls_out.strip() == "ok" and "\x00" not in ls_out and p_args != ["ok"]:
                rc1, _, e1 = self._run_git(["restore", "--staged", "--"] + p_args, repo_path)
                rc2, _, e2 = self._run_git(["restore", "--"] + p_args, repo_path)
                if allow_untracked_clean:
                    self._run_git(["clean", "-f", "--"] + p_args, repo_path)
                if rc1 != 0 or rc2 != 0:
                    return GitRollbackResult(status="error", error=f"restore failed: {e1 or e2 or rc1 or rc2}")
                return GitRollbackResult(status="ok", files_reverted=reverted_files, target_hash=target_hash)

            tracked_set = {ln for ln in ls_out.split("\x00") if ln} if ls_code == 0 else set()
            # Include staged deletions & staged new files via HEAD tree diff (-z for exact filenames)
            head_code, head_out, _ = self._run_git(["ls-tree", "-r", "-z", "--name-only", "HEAD", "--"] + p_args, repo_path)
            head_set = {ln for ln in head_out.split("\x00") if ln} if head_code == 0 else set()

            errors: list[str] = []
            for rel_p in p_args:
                raw_entry = repo_root / rel_p
                in_index = rel_p in tracked_set
                in_head = rel_p in head_set
                # Untracked symlink pointing to a tracked file must not widen scope to restore the target
                if raw_entry.is_symlink() and not in_index and not in_head:
                    if allow_untracked_clean:
                        try:
                            raw_entry.unlink()
                        except OSError as exc:
                            errors.append(f"unlink symlink failed for {rel_p}: {exc}")
                    else:
                        errors.append(f"Refusing untracked symlink without allow_untracked_clean: {rel_p}")
                    continue
                if in_head:
                    # Tracked in HEAD (covers modified, staged-modified, and staged-deleted)
                    rc1, _, e1 = self._run_git(["restore", "--staged", "--source=HEAD", "--", rel_p], repo_path)
                    rc2, _, e2 = self._run_git(["restore", "--worktree", "--source=HEAD", "--", rel_p], repo_path)
                    if rc1 != 0:
                        errors.append(f"restore --staged failed for {rel_p}: {e1 or rc1}")
                    if rc2 != 0:
                        errors.append(f"restore --worktree failed for {rel_p}: {e2 or rc2}")
                elif in_index:
                    # Newly staged file not in HEAD: unstage first, then clean if permitted
                    rc1, _, e1 = self._run_git(["rm", "--cached", "-f", "--", rel_p], repo_path)
                    if rc1 != 0:
                        errors.append(f"unstage new file failed for {rel_p}: {e1 or rc1}")
                    if allow_untracked_clean and (raw_entry.exists() or raw_entry.is_symlink()):
                        rc3, _, e3 = self._run_git(["clean", "-f", "--", rel_p], repo_path)
                        if rc3 != 0:
                            errors.append(f"clean failed for {rel_p}: {e3 or rc3}")
                elif raw_entry.exists() or raw_entry.is_symlink():
                    if allow_untracked_clean:
                        rc3, _, e3 = self._run_git(["clean", "-f", "--", rel_p], repo_path)
                        if rc3 != 0:
                            errors.append(f"clean failed for {rel_p}: {e3 or rc3}")
                else:
                    errors.append(f"Path not found in HEAD, index, or working tree: {rel_p}")
            if errors:
                return GitRollbackResult(status="error", files_reverted=[], error="; ".join(errors))

        return GitRollbackResult(status="ok", files_reverted=reverted_files, target_hash=target_hash)

    def get_uncommitted_diff(self, repo_path: str = ".") -> GitDiffResult:
        return self.git_diff(repo_path)


__all__ = [
    "DefaultFilesystemGitService",
    "DirListResult",
    "FILESYSTEM_GIT_KEY",
    "FileReadResult",
    "FileWriteResult",
    "FilesystemGitService",
    "GitCommitResult",
    "GitDiffResult",
    "GitLogResult",
    "GitRollbackResult",
    "GitStatusResult",
    "SearchResult",
]
