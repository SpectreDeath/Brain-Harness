"""Command safety guards and environment scrubbing helpers for Repository Dock."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .models import DockBoundaries


_CATASTROPHIC_PATTERNS: list[tuple[str, str]] = [
    (r"\brm\s+-[rR]f\s+(?:/|/\*|~|\$HOME)", "Filesystem root deletion"),
    (r"\bmkfs(?:\.[a-z0-9]+)?\s+", "Filesystem format"),
    (r"\bdd\s+if=.*of=/dev/[sh]d", "Direct disk overwrite"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "Fork bomb DoS"),
    (r"\b(?:curl|wget|fetch)\b.*\|\s*(?:bash|sh|zsh|python|perl|powershell)", "Unchecked remote script execution"),
    (r"\bgit\s+push\s+.*--force\b", "Prohibited git push --force"),
    (r"\bgit\s+push\s+.*-f\b", "Prohibited git push -f"),
    (r"\bgit\s+reset\s+--hard\b", "Prohibited git reset --hard"),
    (r"\bgit\s+clean\s+-[a-zA-Z]*f", "Prohibited git clean -f"),
    (r"\bshutdown\b", "System shutdown"),
    (r"\breboot\b", "System reboot"),
]


_CREDENTIAL_ACCESS_PATTERNS: list[tuple[str, str]] = [
    (r"\b(?:cat|type|more|less|head|tail)\s+.*\.env\b", "Attempted .env file read"),
    (r"\b(?:cat|type)\s+.*\.git-credentials\b", "Attempted .git-credentials read"),
    (r"\bprintenv\b", "Attempted environment variable dump"),
    (r"\b(?:get-childitem|gci)\s+env:\b", "Attempted PowerShell env dump"),
]


def check_command_safety(
    command: str,
    boundaries: DockBoundaries,
) -> tuple[bool, str]:
    """Check command string against catastrophic patterns, credentials, and boundaries."""
    clean_cmd = command.strip()
    if not clean_cmd:
        return True, ""

    # 1. Catastrophic patterns
    for pat, desc in _CATASTROPHIC_PATTERNS:
        if re.search(pat, clean_cmd, re.IGNORECASE):
            return False, f"Triggered catastrophic security rule: {desc}"

    # 2. Credential access patterns
    for pat, desc in _CREDENTIAL_ACCESS_PATTERNS:
        if re.search(pat, clean_cmd, re.IGNORECASE):
            return False, f"Prohibited credential inspection: {desc}"

    # 3. Manifest operation boundaries
    for op in boundaries.operations:
        op_clean = op.strip()
        if op_clean and op_clean.lower() in clean_cmd.lower():
            return False, f"Command matches prohibited boundary operation: '{op_clean}'"

    # 4. Manifest path boundaries
    for bp in boundaries.paths:
        bp_clean = bp.strip().replace("\\", "/").rstrip("/")
        if not bp_clean:
            continue
        # Check if boundary path token appears in command
        cmd_normalized = clean_cmd.replace("\\", "/")
        if re.search(rf"(?:^|[\s\"'/]){re.escape(bp_clean)}(?:$|[\s\"'/])", cmd_normalized, re.IGNORECASE):
            return False, f"Command references prohibited boundary path: '{bp_clean}'"

    return True, ""


def _resolve_prime_pythonpath() -> Path:
    """Resolve Prime's package parent directory (`src/` in source checkout or `site-packages`)."""
    harness_mod = sys.modules.get("harness")
    mod_file = getattr(harness_mod, "__file__", None)
    if mod_file:
        return Path(mod_file).resolve().parent.parent
    return Path(__file__).resolve().parents[3]


def _build_scrubbed_env(repo_path: Path) -> dict[str, str]:
    """Prepare credential-scrubbed subprocess environment with absolute PYTHONPATH/venv (Rules 15, 23, 50)."""
    env = dict(os.environ)
    for k in list(env.keys()):
        ku = k.upper()
        if "TOKEN" in ku or "SECRET" in ku or "PASSWORD" in ku or ("KEY" in ku and "PATH" not in ku):
            env.pop(k, None)
    env["PYTHONIOENCODING"] = "utf-8"

    parent_cwd = Path.cwd().resolve()
    raw_inherited = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p.strip()]
    resolved_inherited = [
        str(Path(p).resolve() if Path(p).is_absolute() else (parent_cwd / p).resolve()) for p in raw_inherited
    ]
    repo_root = repo_path.resolve()
    prime_pkg_root = _resolve_prime_pythonpath()
    candidates = [
        str(repo_root / "src"),
        str(repo_root),
        *resolved_inherited,
        str(prime_pkg_root),
    ]
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(candidates))

    # Do not resolve() sys.executable: in a venv it is a symlink chain to the
    # system interpreter, and the resolved dir may not contain a bare `python`
    # entry point — the unresolved parent dir does by definition.
    exe_bin = Path(sys.executable).parent
    venv_bin = repo_root / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    path_parts: list[str] = []
    if venv_bin.is_dir():
        path_parts.append(str(venv_bin))
    if exe_bin.is_dir():
        path_parts.append(str(exe_bin))
    if env.get("PATH"):
        path_parts.append(env["PATH"])
    env["PATH"] = os.pathsep.join(dict.fromkeys(path_parts))
    return env


__all__ = ["_CATASTROPHIC_PATTERNS", "_CREDENTIAL_ACCESS_PATTERNS", "check_command_safety", "_build_scrubbed_env"]
