"""Subprocess adapters for gov_cli: tempfile lifecycle hooks and private git alternates snapshots."""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from typing import Any

_TOOLS = Path(__file__).resolve().parents[4] / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

from gov_core.git_snapshots import (  # noqa: E402
    GIT_IDENTITY,
    GIT_SAFE_PREFIX,
    MAX_SNAPSHOT_FILE_BYTES,
    SnapshotConflict,
    build_snapshot_exclude_lines,
    build_snapshot_git_argv,
    private_store_path,
    validate_snapshot_workdir,
)
from gov_core.io_guard import TargetFailure  # noqa: E402
from gov_core.lifecycle_hooks import normalize_user_hooks, prepare_hook_payload  # noqa: E402


def execute_lifecycle_hooks(
    event: str,
    payload: dict[str, Any],
    hooks_spec: dict[str, Any],
    *,
    cwd: Path | None = None,
    blocking: bool = False,
) -> dict[str, Any]:
    """Execute user-only hooks using tempfile stdio capture so spawned daemons never hang EOF."""
    ok, err_reason, entries = normalize_user_hooks(hooks_spec, event)
    if not ok:
        return {"event": event, "allowed": False, "reason": err_reason, "executed": 0}
    if not entries:
        return {"event": event, "allowed": True, "reason": None, "executed": 0}

    body = prepare_hook_payload(event, payload, cwd=cwd)
    executed = 0
    for spec in entries:
        try:
            raw_cmd = spec["command"]
            if isinstance(raw_cmd, str):
                argv = shlex.split(raw_cmd, posix=(os.name != "nt"))
                if os.name == "nt":
                    argv = [
                        tok[1:-1] if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")) else tok
                        for tok in argv
                    ]
            else:
                argv = list(raw_cmd)
            with tempfile.TemporaryFile() as stdin_f, tempfile.TemporaryFile() as stdout_f, tempfile.TemporaryFile() as stderr_f:
                stdin_f.write(body)
                stdin_f.seek(0)
                done = subprocess.run(
                    argv,
                    shell=False,
                    stdin=stdin_f,
                    stdout=stdout_f,
                    stderr=stderr_f,
                    timeout=spec["timeout_s"],
                    cwd=str(cwd) if cwd and cwd.is_dir() else None,
                )
                executed += 1
                if blocking and done.returncode != 0:
                    stderr_f.seek(0)
                    err_txt = stderr_f.read(64 * 1024).decode("utf-8", "replace").strip()
                    stdout_f.seek(0)
                    out_txt = stdout_f.read(64 * 1024).decode("utf-8", "replace").strip()
                    reason = (err_txt or out_txt or f"hook exited with status {done.returncode}")[:1000]
                    return {"event": event, "allowed": False, "reason": reason, "executed": executed}
        except subprocess.TimeoutExpired:
            if blocking:
                return {"event": event, "allowed": False, "reason": f"hook timed out after {spec['timeout_s']:g}s", "executed": executed}
        except OSError as exc:
            if blocking:
                return {"event": event, "allowed": False, "reason": f"hook could not run ({exc})", "executed": executed}

    return {"event": event, "allowed": True, "reason": None, "executed": executed}


class PrivateGitSnapshots:
    """Private separate git repo with alternates borrowing project objects (writes 0 bytes to project .git)."""

    def __init__(
        self,
        workdir: str | Path,
        *,
        store_root: str | Path,
        max_file_bytes: int = MAX_SNAPSHOT_FILE_BYTES,
    ) -> None:
        self.workdir = validate_snapshot_workdir(workdir)
        self.git_dir = private_store_path(store_root, self.workdir)
        self.max_file_bytes = max(1024, int(max_file_bytes))

    def _run_git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        cmd = build_snapshot_git_argv(self.git_dir, self.workdir, *args)
        try:
            res = subprocess.run(
                cmd,
                cwd=str(self.workdir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except OSError as exc:
            raise TargetFailure("io", f"git execution failed: {exc}", operation="git_snapshots") from exc
        if check and res.returncode != 0:
            raise TargetFailure(
                "io",
                f"git {' '.join(args[:2])} failed ({res.returncode}): {res.stderr.strip()[:400]}",
                operation="git_snapshots",
            )
        return res

    def _ensure_initialized(self) -> None:
        if not (self.git_dir / "HEAD").is_file():
            self.git_dir.parent.mkdir(parents=True, exist_ok=True)
            res = subprocess.run(
                [*GIT_SAFE_PREFIX, "init", "--bare", str(self.git_dir)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            if res.returncode != 0:
                raise TargetFailure("io", f"Failed to init private store: {res.stderr.strip()}", operation="git_snapshots")

            proj_objects = self.workdir / ".git" / "objects"
            if proj_objects.is_dir():
                alt = self.git_dir / "objects" / "info" / "alternates"
                alt.parent.mkdir(parents=True, exist_ok=True)
                alt.write_text(proj_objects.as_posix() + "\n", encoding="utf-8")

        exclude_file = self.git_dir / "info" / "exclude"
        exclude_file.parent.mkdir(parents=True, exist_ok=True)
        lines = build_snapshot_exclude_lines(self.workdir, max_file_bytes=self.max_file_bytes)
        exclude_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def checkpoint(self, label: str = "turn") -> dict[str, Any]:
        self._ensure_initialized()
        self._run_git("add", "-A", "--", ".")
        rev = self._run_git("rev-parse", "--verify", "HEAD", check=False)
        parent_sha = rev.stdout.strip() if rev.returncode == 0 else None
        status = self._run_git("status", "--porcelain", "--untracked-files=all").stdout.strip()

        if parent_sha and not status:
            return {"commit": parent_sha, "changed": False, "git_dir": str(self.git_dir)}

        commit_args = [*GIT_IDENTITY, "commit", "--allow-empty", "-m", f"snapshot:{label}"]
        self._run_git(*commit_args)
        new_sha = self._run_git("rev-parse", "HEAD").stdout.strip()
        return {"commit": new_sha, "changed": True, "git_dir": str(self.git_dir)}

    def changed_files_between(self, from_sha: str, to_sha: str | None = None) -> list[str]:
        self._ensure_initialized()
        args = ["diff", "--name-only", from_sha]
        if to_sha:
            args.append(to_sha)
        out = self._run_git(*args, "--").stdout
        return [ln.strip() for ln in out.splitlines() if ln.strip()]

    def restore(
        self,
        before_sha: str,
        *,
        after_sha: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        self._ensure_initialized()
        if after_sha and not force:
            turn_touched = set(self.changed_files_between(before_sha, after_sha))
            current_drift = set(self.changed_files_between(after_sha))
            conflicts = sorted(turn_touched & current_drift)
            if conflicts:
                raise SnapshotConflict(conflicts)

        self._run_git("checkout", before_sha, "--", ".")
        to_remove = [p for p in self.changed_files_between(before_sha) if (self.workdir / p).exists()]
        return {
            "restored": True,
            "target_commit": before_sha,
            "remaining_untracked": to_remove,
            "git_dir": str(self.git_dir),
        }
