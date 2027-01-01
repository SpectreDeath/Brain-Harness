"""Shared single-source path and secret-file guard for executor & edit protocol (kilo #3 item 0.5).

Eliminates duplicated secret-name checks across ``executor_loop.py`` and ``edit_protocol.py``.
Secret-bearing stems (``credentials``, ``secret``, ``id_rsa``, ``.env``, ``key``, ``pem``,
``cert``, ``token``, ``password``, ``passwd``, ``.netrc``) are NEVER exempted by a ``-guide.md``
or ``-docs.md`` suffix. Only clean documentation names (e.g. ``setup-guide.md``,
``api-reference.md``) outside secret/VCS directories pass the narrow doc exemption.
"""

from __future__ import annotations

from pathlib import Path
import re

SECRET_DIRS: frozenset[str] = frozenset({".ssh", ".aws", ".gnupg"})
PERMISSION_CONFIG_BASENAMES: frozenset[str] = frozenset({
    "executor_permissions.json",
    "permissions.json",
    "permission_rules.json",
})
_BENIGN_DOC_SUFFIX_RE = re.compile(r"^[a-z0-9][a-z0-9._\-]*-(?:guide|docs|doc|reference)\.md$", re.IGNORECASE)
_SECRET_STEM_RE = re.compile(
    r"(?:credentials|secret|id_rsa|\.env|\.pem$|\.key$|\.netrc$|private[_-]?key|api[_-]?key|password|passwd|\bcert(?:ificate)?\b|\btoken\b|(?:-|_|\.)(?:key|pem|cert)(?:-|_|\.))",
    re.IGNORECASE,
)
_SECRET_BASENAME_RES = (
    re.compile(r"credentials", re.IGNORECASE),
    re.compile(r"secret", re.IGNORECASE),
    re.compile(r"\.pem$", re.IGNORECASE),
    re.compile(r"\.key$", re.IGNORECASE),
    re.compile(r"^id_rsa", re.IGNORECASE),
    re.compile(r"^\.env", re.IGNORECASE),
    re.compile(r"\.env", re.IGNORECASE),
    re.compile(r"^\.netrc$", re.IGNORECASE),
)


def is_permission_config_path(rel_or_abs: Path) -> bool:
    """True when ``rel_or_abs`` points to a permission-rules config file (agent may never write it)."""
    norm_parts = [p.rstrip(" .").lower() for p in rel_or_abs.parts if p and p not in (".", "/", "\\")]
    if not norm_parts:
        return False
    return norm_parts[-1] in PERMISSION_CONFIG_BASENAMES


def is_secret_file_path(rel_or_abs: Path, *, block_git_dir: bool = True) -> bool:
    """Single source of truth for denying secret-named files (and optionally ``.git/``)."""
    norm_parts = [p.rstrip(" .").lower() for p in rel_or_abs.parts if p and p not in (".", "/", "\\")]
    blocked_dirs = SECRET_DIRS | ({".git"} if block_git_dir else frozenset())
    if any(p in blocked_dirs for p in norm_parts):
        return True
    if not norm_parts:
        return False
    base = norm_parts[-1]
    # Narrow benign doc exemption: ONLY if suffix matches AND no secret-bearing stem appears anywhere.
    if (
        _BENIGN_DOC_SUFFIX_RE.match(base)
        and not base.startswith(".")
        and not _SECRET_STEM_RE.search(base)
    ):
        return False
    return any(rx.search(base) for rx in _SECRET_BASENAME_RES)
