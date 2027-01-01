"""Shared single-source path, secret-file, permission-config, and agent-definition guard (kilo #3/#4).

Eliminates duplicated secret-name checks across ``executor_loop.py``, ``edit_protocol.py``,
and ``permission_evaluator.py``.

Documentation edge decision (kilo #4 item 0.6):
* Secret-bearing stems (``token``, ``password``, ``passwd``, ``api_key``/``api-key``/``apikey``,
  ``private_key``/``private-key``/``privatekey``, ``credential``/``credentials``, ``secret``,
  ``id_rsa``, ``id_ed25519``, ``id_ecdsa``, ``id_dsa``, ``.env``, ``.envrc``, ``.netrc``,
  ``.pem``, ``.key``, ``.p12``, ``.pfx``, ``.jks``, ``.keystore``) are **blocked** even with a
  ``-guide.md`` or ``-docs.md`` suffix (accepted over-block: a guide *about* tokens vs a file
  *holding* one cannot be distinguished safely by name alone).
* Clean documentation names without secret stems (e.g. ``setup-guide.md``, ``api-reference.md``,
  ``auth-overview.md``) outside secret/VCS directories remain readable.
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
AGENT_DIRS: frozenset[str] = frozenset({".agents", "agents"})
_BENIGN_DOC_SUFFIX_RE = re.compile(r"^[a-z0-9][a-z0-9._\-]*-(?:guide|docs|doc|reference|overview)\.md$", re.IGNORECASE)
_SECRET_STEM_RE = re.compile(
    r"(?:credentials?|secrets?|tokens?|passwords?|passwd|api[\s._\-]?keys?|private[\s._\-]?keys?|"
    r"id_(?:rsa|ed25519|ecdsa|dsa)|\.env(?:rc)?\b|\.netrc\b|\.npmrc\b|\.pypirc\b|"
    r"service[\s._\-]?account|auth\.json\b|sessions?\b|cookies?\b|oauth|"
    r"\.(?:pem|key|p12|pfx|jks|keystore)(?:\.|$))",
    re.IGNORECASE,
)


def filter_secret_diff_hunks(diff_text: str) -> str:
    """Strip diff hunk contents for any secret-named file, leaving name + exclusion notice."""
    if not diff_text:
        return ""
    # Split on git diff file header boundaries while preserving headers.
    chunks = re.split(r"(?m)(?=^diff --git )", diff_text)
    out: list[str] = []
    hdr_re = re.compile(r"^diff --git a/(.+?) b/(.+?)$", re.MULTILINE)
    for chunk in chunks:
        if not chunk:
            continue
        m = hdr_re.match(chunk)
        if m:
            p_a, p_b = m.group(1), m.group(2)
            if is_secret_file_path(Path(p_a)) or is_secret_file_path(Path(p_b)):
                out.append(f"diff --git a/{p_a} b/{p_b}\n[EXCLUDED: secret-named file ({p_b}); content omitted]\n")
                continue
        out.append(chunk)
    return "".join(out)


def is_permission_config_path(rel_or_abs: Path) -> bool:
    """True when ``rel_or_abs`` points to a permission-rules config file (agent may never write it)."""
    norm_parts = [p.rstrip(" .").lower() for p in rel_or_abs.parts if p and p not in (".", "/", "\\")]
    if not norm_parts:
        return False
    return norm_parts[-1] in PERMISSION_CONFIG_BASENAMES


def is_agent_definition_path(rel_or_abs: Path) -> bool:
    """True when ``rel_or_abs`` points to a custom agent definition Markdown file (human-writable only)."""
    norm_parts = [p.rstrip(" .").lower() for p in rel_or_abs.parts if p and p not in (".", "/", "\\")]
    if not norm_parts:
        return False
    base = norm_parts[-1]
    if base.endswith(".md") and len(norm_parts) >= 2 and norm_parts[-2] in AGENT_DIRS:
        return True
    if base.startswith("agent_") and base.endswith(".md"):
        return True
    return False


def is_secret_file_path(rel_or_abs: Path, *, block_git_dir: bool = True) -> bool:
    """Single source of truth for denying secret-named files/dirs (and optionally ``.git/``)."""
    norm_parts = [p.rstrip(" .").lower() for p in rel_or_abs.parts if p and p not in (".", "/", "\\")]
    blocked_dirs = SECRET_DIRS | ({".git"} if block_git_dir else frozenset())
    if any(p in blocked_dirs for p in norm_parts):
        return True
    if not norm_parts:
        return False
    # Check EVERY directory component and the basename for secret stems (never exempt secret stems by suffix).
    for part in norm_parts:
        if _SECRET_STEM_RE.search(part):
            return True
    base = norm_parts[-1]
    if _BENIGN_DOC_SUFFIX_RE.match(base) and not base.startswith("."):
        return False
    return False
