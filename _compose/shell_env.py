"""Pure-stdlib subprocess environment scrubbing & tempfile-backed user lifecycle hooks."""

from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any

from .io_guard import ComposeFailure

CORE_ENV = frozenset({
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "LOGNAME",
    "PATH",
    "SHELL",
    "TERM",
    "TMPDIR",
    "TEMP",
    "TMP",
    "USER",
    "USERNAME",
    "TZ",
    "SYSTEMROOT",
    "COMSPEC",
    "PYTHONIOENCODING",
})
DEFAULT_ENV_EXCLUDES = ("*KEY*", "*SECRET*", "*TOKEN*")
DEFAULT_HOOK_TIMEOUT_S = 15.0
MAX_HOOK_TIMEOUT_S = 120.0
VALID_HOOK_EVENTS = frozenset({"on_recipe_start", "pre_step", "post_step", "post_recipe"})


def filter_env(
    env: dict[str, str],
    env_policy: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Scrub subprocess environment variables according to shell_environment_policy."""
    if not isinstance(env_policy, dict) or not env_policy:
        return dict(env)

    inherit = str(env_policy.get("inherit") or "all").lower()
    if inherit == "none":
        out: dict[str, str] = {}
    elif inherit == "core":
        out = {k: v for k, v in env.items() if k.upper() in CORE_ENV or k in CORE_ENV}
    elif inherit == "all":
        out = dict(env)
    else:
        raise ComposeFailure("malformed", f"Unsupported env_policy inherit={inherit!r}", operation="filter_env")

    ignore_defaults = env_policy.get("ignore_default_excludes", True)
    excludes: list[str] = list(DEFAULT_ENV_EXCLUDES) if ignore_defaults is False else []
    for pat in env_policy.get("exclude") or ():
        if isinstance(pat, str) and pat.strip():
            excludes.append(pat.strip())
    if excludes:
        upper_pats = [p.upper() for p in excludes]
        out = {
            k: v
            for k, v in out.items()
            if not any(fnmatch.fnmatchcase(k.upper(), p) for p in upper_pats)
        }

    only = [str(p).upper() for p in (env_policy.get("include_only") or ()) if isinstance(p, str) and p.strip()]
    if only:
        out = {
            k: v
            for k, v in out.items()
            if any(fnmatch.fnmatchcase(k.upper(), p) for p in only)
        }

    for k, v in (env_policy.get("set") or {}).items():
        if isinstance(k, str) and k and v is not None:
            out[k] = str(v)

    return out


def build_subprocess_env(
    workspace_root: str | Path,
    env_policy: dict[str, Any] | None = None,
    *,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build scrubbed subprocess environment with UTF-8 stdio and workspace PYTHONPATH."""
    root = Path(workspace_root).resolve()
    raw_env = dict(os.environ if base_env is None else base_env)
    raw_env["PYTHONIOENCODING"] = "utf-8"
    env = filter_env(raw_env, env_policy)
    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [str(root), *(p for p in existing_pp.split(os.pathsep) if p and p != str(root))]
    env["PYTHONPATH"] = os.pathsep.join(pp_parts)
    return env


def _read_bounded_stream(stream: Any, limit: int = 64 * 1024) -> str:
    try:
        stream.seek(0)
        return stream.read(limit).decode("utf-8", "replace").strip()
    except OSError:
        return ""


def normalize_user_hooks(hooks_config: dict[str, Any] | None, event: str) -> list[dict[str, Any]]:
    """Validate and normalize user-only hook specs (refusing repository-sourced hooks)."""
    if not isinstance(hooks_config, dict) or not hooks_config:
        return []
    origin = str(hooks_config.get("source") or "user_config").lower()
    if origin in ("repo", "repository", "workspace", "untrusted"):
        raise ComposeFailure(
            "selection",
            f"Refusing untrusted lifecycle hook origin {origin!r}; hooks must come from user config only",
            operation="normalize_user_hooks",
        )
    if event not in VALID_HOOK_EVENTS:
        raise ComposeFailure("malformed", f"Unsupported hook event {event!r}", operation="normalize_user_hooks")

    entries = hooks_config.get(event)
    if isinstance(entries, (str, dict)):
        entries = [entries]
    if not isinstance(entries, list):
        return []

    out: list[dict[str, Any]] = []
    for item in entries:
        if isinstance(item, str) and item.strip():
            out.append({"command": item.strip(), "timeout_s": DEFAULT_HOOK_TIMEOUT_S})
        elif isinstance(item, dict) and isinstance(item.get("command"), str) and item["command"].strip():
            raw_t = item.get("timeout_s", DEFAULT_HOOK_TIMEOUT_S)
            try:
                t = max(1.0, min(float(raw_t), MAX_HOOK_TIMEOUT_S))
            except (TypeError, ValueError):
                t = DEFAULT_HOOK_TIMEOUT_S
            out.append({"command": item["command"].strip(), "timeout_s": t})
    return out


def run_lifecycle_hooks(
    event: str,
    payload: dict[str, Any],
    hooks_config: dict[str, Any] | None,
    *,
    cwd: Path | None = None,
    blocking: bool = False,
) -> str | None:
    """Execute user lifecycle hooks using TemporaryFiles (avoiding pipe-EOF hangs from daemons)."""
    specs = normalize_user_hooks(hooks_config, event)
    if not specs:
        return None
    body = (json.dumps({"event": event, **payload}, ensure_ascii=False) + "\n").encode("utf-8")

    for spec in specs:
        try:
            with tempfile.TemporaryFile() as stdin_f, tempfile.TemporaryFile() as stdout_f, tempfile.TemporaryFile() as stderr_f:
                stdin_f.write(body)
                stdin_f.seek(0)
                done = subprocess.run(
                    spec["command"],
                    shell=True,
                    stdin=stdin_f,
                    stdout=stdout_f,
                    stderr=stderr_f,
                    timeout=spec["timeout_s"],
                    cwd=str(cwd) if cwd and cwd.is_dir() else None,
                )
                reason = ""
                if blocking and done.returncode != 0:
                    err_txt = _read_bounded_stream(stderr_f)
                    out_txt = _read_bounded_stream(stdout_f)
                    reason = (err_txt or out_txt or f"hook exited with status {done.returncode}")[:1000]
        except subprocess.TimeoutExpired:
            if blocking:
                return f"hook timed out after {spec['timeout_s']:g}s"
            continue
        except OSError as exc:
            if blocking:
                return f"hook could not run ({exc})"
            continue
        if blocking and done.returncode != 0:
            return reason
    return None
