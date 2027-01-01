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
COMMAND_DIRS: frozenset[str] = frozenset({"commands", ".commands"})
_SECRET_STEM_RE = re.compile(
    r"(?:credentials?|secrets?|tokens?|passwords?|passwd|api[\s._\-]?keys?|private[\s._\-]?keys?|"
    r"[a-z0-9]+[_.\-]key\b|kubeconfig|"
    r"id_(?:rsa|ed25519|ecdsa|dsa)|\.env(?:rc)?\b|\.netrc\b|\.npmrc\b|\.pypirc\b|"
    r"service[\s._\-]?account|auth\.(?:json|ya?ml|toml|ini|cfg|txt|xml|env|conf|properties)\b|"
    r"session(?:[\s._\-]?id|s)?\b|cookie(?:s|[\s._\-]?jar)?\b|oauth|"
    r"\.(?:pem|key|p12|pfx|jks|keystore)(?:\.|$))",
    re.IGNORECASE,
)


def is_command_definition_path(rel_or_abs: Path) -> bool:
    """True when ``rel_or_abs`` points to a slash-command definition Markdown file (human-writable only)."""
    norm_parts = [p.rstrip(" .").lower() for p in rel_or_abs.parts if p and p not in (".", "/", "\\")]
    if not norm_parts:
        return False
    base = norm_parts[-1]
    return base.endswith(".md") and len(norm_parts) >= 2 and norm_parts[-2] in COMMAND_DIRS


def _unquote_diff_path(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1]
    if s.startswith(("a/", "b/")):
        s = s[2:]
    return s


def filter_secret_diff_hunks(diff_text: str) -> str:
    """Strip diff hunk contents for any secret-named file across all header spellings.

    Handles ``diff --git`` (incl. quoted paths), plain ``---``/``+++`` diffs, and
    ``rename from``/``rename to``. Non-empty diffs with no recognizable file headers fail
    closed with an exclusion placeholder (never clean passthrough).
    """
    if not diff_text or not diff_text.strip():
        return ""
    if "diff --git " in diff_text:
        chunks = re.split(r"(?m)(?=^diff --git )", diff_text)
        hdr_re = re.compile(r'^diff --git ("?(?:a/)?.+?"?) ("?(?:b/)?.+?"?)$', re.MULTILINE)
        ren_re = re.compile(r"^(?:rename|copy) (?:from|to) (.+?)$", re.MULTILINE)
        out: list[str] = []
        matched_any = False
        for chunk in chunks:
            if not chunk.strip():
                continue
            m = hdr_re.match(chunk)
            if m:
                matched_any = True
                p_a = _unquote_diff_path(m.group(1))
                p_b = _unquote_diff_path(m.group(2))
                ren_paths = [_unquote_diff_path(r) for r in ren_re.findall(chunk)]
                if any(is_secret_file_path(Path(p)) for p in [p_a, p_b, *ren_paths]):
                    out.append(f"diff --git a/{p_a} b/{p_b}\n[EXCLUDED: secret-named file ({p_b}); content omitted]\n")
                    continue
                out.append(chunk)
            else:
                out.append("[UNKNOWN_DIFF_HEADER: content omitted for safety]\n")
        return "".join(out) if matched_any else "[UNKNOWN_DIFF_HEADER: content omitted for safety]\n"

    # Plain ---/+++ unified diff without `diff --git`
    plain_chunks = re.split(r"(?m)(?=^--- )", diff_text)
    minus_re = re.compile(r"^--- (.+?)$", re.MULTILINE)
    plus_re = re.compile(r"^\+\+\+ (.+?)$", re.MULTILINE)
    out_plain: list[str] = []
    matched_plain = False
    for chunk in plain_chunks:
        if not chunk.strip():
            continue
        mm = minus_re.match(chunk)
        pm = plus_re.search(chunk)
        if mm and pm:
            matched_plain = True
            p_a = _unquote_diff_path(mm.group(1).split("\t", 1)[0])
            p_b = _unquote_diff_path(pm.group(1).split("\t", 1)[0])
            if (p_a != "/dev/null" and is_secret_file_path(Path(p_a))) or (p_b != "/dev/null" and is_secret_file_path(Path(p_b))):
                out_plain.append(f"--- a/{p_a}\n+++ b/{p_b}\n[EXCLUDED: secret-named file ({p_b}); content omitted]\n")
                continue
            out_plain.append(chunk)
        else:
            out_plain.append("[UNKNOWN_DIFF_HEADER: content omitted for safety]\n")
    return "".join(out_plain) if matched_plain else "[UNKNOWN_DIFF_HEADER: content omitted for safety]\n"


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


_SECRET_EXACT_STEM_RE = re.compile(r"^key(?:\.[a-z0-9]+)*$", re.IGNORECASE)

_CRED_TOKENS = frozenset({
    "password", "passwd", "pwd", "secret", "token", "apikey", "authorization", "auth",
    "cookie", "credentials", "credential", "privatekey", "signingkey", "encryptionkey",
    "clientsecret", "csrf", "xsrf", "bearer", "csrftoken", "xsrftoken",
    "phpsessid", "jsessionid", "aspsessionid", "sessid", "sessionid", "sid",
})
_SESS_STEMS = frozenset({"sess", "session"})
_CRED_REL_TOKENS = frozenset({"id", "key", "token", "secret", "cookie", "auth", "sid", "tok", "data", "csrf", "xsrf", "bearer"})
_SCALAR_META_SUFFIXES = frozenset({
    "count", "counts", "length", "len", "state", "status", "duration",
    "timeout", "ttl", "index", "limit", "size", "total",
    "started", "ended", "created", "updated", "version",
})
_SECRET_VALUE_TOKENS = frozenset({"id", "key", "data", "value", "val", "raw", "hash", "blob", "payload", "info", "metadata", "meta"})
_SESS_SUFFIX_RE = re.compile(r"(?:^|[^a-z0-9])(?:php|j|asp\.?net_?)?sess(?:ion)?(?:_?id)?$", re.IGNORECASE)
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")


def is_credential_key_name(key: str) -> bool:
    """Single shared relation-based classifier for credential / session-identifier key names.

    Splits camelCase, separator, and case boundaries into relation tokens so credential nouns
    (``secret``, ``token``, ``password``, ``auth``, ``credential``, ``session``, ``key``,
    ``cookie``, ``csrf``, ``bearer``) joined to value-bearing suffixes (``secret_info``,
    ``token_info``, ``password_info``, ``auth_info``, ``credential_metadata``,
    ``session_metadata_value``) remain ``True``.

    Strictly scalar metadata descriptors in final token position (``token_count``,
    ``secret_count``, ``password_length``, ``cookie_count``, ``session_count``,
    ``session_state``, ``session_duration``) pass unchanged when no secret-value relation
    (``id``, ``key``, ``data``, ``value``, ``info``, ``metadata``, ...) is present.
    """
    if not isinstance(key, str) or not key.strip():
        return False
    spaced = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", key.strip())
    low = spaced.lower()
    tokens = [t for t in re.split(r"[^a-z0-9]+", low) if t]
    if not tokens:
        return False
    tok_set = set(tokens)
    # Only strictly scalar trailing descriptors (never info/metadata/value/name) bypass credential matching.
    if tokens[-1] in _SCALAR_META_SUFFIXES and not (tok_set & _SECRET_VALUE_TOKENS):
        return False
    if tok_set & _CRED_TOKENS:
        return True
    if ("api" in tok_set and "key" in tok_set) or ("private" in tok_set and "key" in tok_set) or ("signing" in tok_set and "key" in tok_set) or ("encryption" in tok_set and "key" in tok_set):
        return True
    if ("set" in tok_set and "cookie" in tok_set) or ("client" in tok_set and "secret" in tok_set):
        return True
    if tok_set & _SESS_STEMS:
        if tok_set & _CRED_REL_TOKENS:
            return True
        if len(tokens) == 1 or (tok_set <= (_SESS_STEMS | {"x", "http", "user", "app", "web", "login"})):
            return True
        if tok_set & _SECRET_VALUE_TOKENS:
            return True
    compact = "".join(tokens)
    if compact in _CRED_TOKENS or ("sessid" in compact) or ("sessionid" in compact):
        return True
    if _SESS_SUFFIX_RE.search(key.strip().lower()) and tokens[-1] not in _SCALAR_META_SUFFIXES:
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
    # Check EVERY directory component and the basename for secret stems (incl. exact ``key`` stem:
    # ``key.txt`` blocked; ``keyboard.txt`` and ``keynote.md`` pass).
    for part in norm_parts:
        if _SECRET_STEM_RE.search(part) or _SECRET_EXACT_STEM_RE.match(part):
            return True
    return False
