"""Pure-stdlib destructive-command guard with fail-closed classification & exact approval binding.

Original stdlib implementation (no new dependencies):
- Parses command requests and approval records strictly as inert data; NEVER executes,
  spawns shells, evaluates code, or invokes subprocesses.
- Classifies destructive operations fail-closed across POSIX, Windows/PowerShell, Git, SQL,
  and disk/filesystem families (`rm -rf`, force-push, `reset --hard`, `clean -fd`, `DROP`,
  `TRUNCATE`, `format`/`mkfs`/`dd`, etc.).
- Normalizes and inspects inert obfuscation patterns (Unicode NFKC / zero-width chars,
  inline quote splitting `r''m`, backslash escapes `r\\m`, `${IFS}`, hex/octal escapes,
  inline base64 decode pipelines, `eval`/`sh -c`/`powershell -EncodedCommand`, SQL block
  comments `D/**/ROP`). Obfuscated destructive or opaque shell-eval commands fail closed.
- Requires an explicit approval token (`appr:<sha256>`) cryptographically bound (unkeyed
  SHA-256 tamper-evident checksum, not a keyed signature) to the EXACT `command` AND exact
  `target`, plus non-empty `approver`, no self-approval (`requester != approver`), and
  optional expiry check against caller-supplied `evaluated_at_utc`.
- Sanitizes labels (strips control chars, redacts local paths) so outputs use generic,
  inert plain-text labels.
- Limitations: static pattern/token classification cannot guarantee semantic equivalence
  across arbitrary interpreters; unknown opaque wrappers fail closed by design.
  Cloud-provider delete CLIs (`aws`, `az`, `gcloud`, etc.) are explicitly de-scoped from
  static rule coverage in this pure-stdlib guard (enforce via cloud IAM/SCP policies);
  `terraform`/`tofu destroy`, `docker volume rm/prune`, `docker system prune`, and
  `kubectl delete` remain covered. Declared residual forms (out of scope for static rules):
  unspaced redirects immediately after a non-delimiter token (`echo x>file`), non-root
  `chown -R`, flag-before-subcommand `terraform -chdir=... destroy`, and `docker rm -v` /
  other `docker ... prune` subcommands beyond `docker volume rm/remove/prune` and
  `docker system prune`.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hmac
from pathlib import Path
import re
from typing import Any
import unicodedata

from .budget_ledger import (
    _require_id,
    _require_strict_bool,
    _sanitize_label,
    _strict_json_canonical,
)
from .change_packet import _reject_unknown_keys, _strict_read_packet_json
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure

DESTRUCTIVE_GUARD_SCHEMA = "gov_core.destructive_guard/1"
DESTRUCTIVE_GUARD_REPORT_SCHEMA = "gov_core.destructive_guard_pipeline_report/1"

MAX_COMMANDS = 1_000
MAX_COMMAND_BYTES = 4_096
MAX_TARGET_BYTES = 512

_APPROVAL_TOKEN_RX = re.compile(r"^appr:[0-9a-f]{64}$")
_ZERO_WIDTH_RX = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_CONTROL_CHAR_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SQL_COMMENT_RX = re.compile(r"/\*.*?\*/", re.DOTALL)
_HEX_ESC_RX = re.compile(r"\\x([0-9a-fA-F]{2})")
_OCT_ESC_RX = re.compile(r"\\0?([0-7]{3})")
_IFS_TOKEN_RX = re.compile(r"\$\{IFS\}|\$IFS\b")
_EMPTY_QUOTES_RX = re.compile(r"''|\"\"")
_INLINE_BS_RX = re.compile(r"(?:(?<=[A-Za-z0-9_])|(?<![A-Za-z0-9_]))\\(?=[A-Za-z0-9_])")
_QUOTED_IDENT_RX = re.compile(r"(['\"])([A-Za-z0-9_\-+/]+)\1")
_BASE64_PIPE_RX = re.compile(
    r"(?is)\b(?:echo|printf)\s+['\"]?([A-Za-z0-9+/=]{12,})['\"]?\s*\|\s*(?:base64\s+(?:-d|--decode)|openssl\s+(?:enc\s+)?-base64\s+-d)"
)
_PS_ENC_RX = re.compile(r"(?i)(?:^|\s)-(?:e|en|enc|enco|encodedcommand)\s+['\"]?([A-Za-z0-9+/=]{12,})['\"]?")
_HEX_CMD_RX = re.compile(r"(?is)(?:printf|\$['\"])((?:\\x[0-9a-fA-F]{2}|\\[0-7]{3})+)")
_SHELL_WRAP_RX = re.compile(
    r"(?is)\b(?:eval|exec|invoke-expression|iex)\b"
    r"|\b(?:sh|bash|zsh|dash|ksh|ash)\s+(?:-[a-z]*c[a-z]*|--command)\b"
    r"|\bcmd(?:\.exe)?\s+/c\b"
    r"|\b(?:pwsh|powershell)(?:\.exe)?\s+(?:-[a-z]+\s+)*-(?:c|command|e|en|enc|encodedcommand)\b"
    r"|\|\s*(?:sh|bash|zsh|dash|pwsh|powershell|iex|invoke-expression)\b"
    r"|\$\([^)]+\)|`[^`]+`"
)
_PYTHON_EXEC_RX = re.compile(
    r"(?is)\bpython(?:3(?:\.\d+)?)?\s+-c\b.*?(?:shutil\.rmtree|os\.remove|os\.unlink|os\.rmdir|subprocess|os\.system|os\.popen|eval\s*\(|exec\s*\()"
)
_LINE_CONT_RX = re.compile(r"\\\r?\n")
_DESTRUCTIVE_FLAG_RX = re.compile(
    r"(?i)(?:^|\s)(?:-[a-z]*r[a-z]*f[a-z]*|-[a-z]*f[a-z]*r[a-z]*|--recursive\b|--force(?:-with-lease|-if-includes)?\b"
    r"|--purge\b|--delete(?:-all)?\b|--hard\b|--wipe\b|--destroy\b|--truncate\b|--drop\b)"
    r"(?=\s|$|[;&|)])"
)
_GUARDED_FOLDED_NAMES: frozenset[str] = frozenset({
    "removeitem",
    "gitforcepush",
    "gitreset",
    "githardreset",
    "droptable",
    "dropdatabase",
    "dropschema",
    "truncatetable",
    "formatvolume",
    "cleardisk",
    "diskpart",
    "rmrf",
    "shutilrmtree",
    "deleteall",
    "wipefs",
    "terraformdestroy",
    "dockervolumerm",
    "kubectldelete",
})
_CAMEL_BOUNDARY_RX = re.compile(r"([a-z0-9])([A-Z])")
_ALLOWED_GUARD_SPEC_KEYS = frozenset({
    "guard_id",
    "label",
    "fail_on_blocked",
    "allow_opaque_wrappers",
    "evaluated_at_utc",
    "allowlist",
    "used_approval_ids",
    "used_tokens",
    "approvals",
    "requests",
})
_ALLOWED_REQUEST_KEYS = frozenset({
    "request_id",
    "label",
    "command",
    "target",
    "cwd",
    "requester",
    "approval",
    "approval_id",
})
_ALLOWED_APPROVAL_KEYS = frozenset({
    "approval_id",
    "command",
    "target",
    "cwd",
    "approver",
    "expires_utc",
    "token",
})


def _fold_identifier(token: str) -> str:
    """Fold camelCase, snake_case, and kebab-case identifiers into lowercase alphanumeric form."""
    split = _CAMEL_BOUNDARY_RX.sub(r"\1 \2", token)
    return re.sub(r"[^a-z0-9]", "", split.lower())


def _has_unparseable_quoting(text: str) -> bool:
    """Detect unclosed single/double quotes strictly as inert text (never executes)."""
    quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote == "'":
            if ch == "'":
                quote = None
        elif quote == '"':
            if ch == "\\" and i + 1 < n and text[i + 1] in ('"', "\\", "$", "`"):
                i += 1
            elif ch == '"':
                quote = None
        else:
            if ch == "\\" and i + 1 < n and text[i + 1] in ("'", '"', "\\"):
                i += 1
            elif ch in ("'", '"'):
                quote = ch
        i += 1
    return quote is not None


def _match_guarded_folded_tokens(text: str) -> list[str]:
    """Catch camelCase/snake_case/kebab-case variants of guarded operation names."""
    hits: list[str] = []
    for raw_tok in re.findall(r"[A-Za-z][A-Za-z0-9_\-]{3,}", text):
        folded = _fold_identifier(raw_tok)
        if folded in _GUARDED_FOLDED_NAMES and folded not in hits:
            hits.append(folded)
    return hits

# Destructive rule table: (rule_id, category, severity, compiled_regex)
_DESTRUCTIVE_RULES: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    # Recursive / forced file deletion
    (
        "rm_recursive_force",
        "recursive_delete",
        "critical",
        re.compile(
            r"(?i)(?:^|[;&|(\s])(?:/(?:usr/)?bin/)?rm\s+"
            r"(?:[^;&|]*\s)?"
            r"(?:-[a-z]*r[a-z]*f[a-z]*|-[a-z]*f[a-z]*r[a-z]*|--recursive\b[^;&|]*--force\b|--force\b[^;&|]*--recursive\b"
            r"|-[a-z]*r[a-z]*\s+[^;&|]*-[a-z]*f[a-z]*|-[a-z]*f[a-z]*\s+[^;&|]*-[a-z]*r[a-z]*)"
            r"(?=\s|$|[;&|)])"
        ),
    ),
    (
        "rm_recursive_any",
        "recursive_delete",
        "high",
        re.compile(r"(?i)(?:^|[;&|(\s])(?:/(?:usr/)?bin/)?rm\s+(?:-[a-z]*r[a-z]*|--recursive\b)(?=\s|$|[;&|)])"),
    ),
    (
        "xargs_delete",
        "recursive_delete",
        "high",
        re.compile(r"(?i)(?:^|[;&|(\s])xargs\s+(?:[^;&|]*\s)?(?:/(?:usr/)?bin/)?(?:rm|unlink|rmdir)\b"),
    ),
    (
        "win_rmdir_recursive",
        "recursive_delete",
        "critical",
        re.compile(r"(?i)(?:^|[;&|(\s])(?:rd|rmdir)\s+[^;&|]*/s\b"),
    ),
    (
        "win_del_recursive_force",
        "recursive_delete",
        "critical",
        re.compile(r"(?i)(?:^|[;&|(\s])(?:del|erase)\s+[^;&|]*/s\b"),
    ),
    (
        "ps_remove_item_recursive",
        "recursive_delete",
        "critical",
        re.compile(
            r"(?i)(?:^|[;&|(\s])(?:remove-item|ri|del|rm|erase|rd|rmdir)\s+"
            r"(?=[^;&|]*-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?(?=\s|$|[;&|)]))"
            r"(?=[^;&|]*-fo(?:r(?:c(?:e)?)?)?(?=\s|$|[;&|)]))"
        ),
    ),
    (
        "find_delete",
        "recursive_delete",
        "high",
        re.compile(r"(?i)(?:^|[;&|(\s])find\s+[^\n;&|]*\s-delete\b"),
    ),
    (
        "shutil_rmtree",
        "recursive_delete",
        "critical",
        re.compile(r"(?i)\bshutil\.rmtree\s*\("),
    ),
    # Git destructive operations
    (
        "git_force_push",
        "git_force_push",
        "critical",
        re.compile(
            r"(?i)(?:^|[;&|(\s])git\s+(?:-[a-z]\s+\S+\s+)*push\s+"
            r"(?:[^;&|]*\s)?(?:--force(?:-with-lease|-if-includes)?\b|--mirror\b|-[a-z]*f[a-z]*\b|\+[A-Za-z0-9._/\-]+)"
        ),
    ),
    (
        "git_hard_reset",
        "git_hard_reset",
        "critical",
        re.compile(r"(?i)(?:^|[;&|(\s])git\s+(?:-[a-z]\s+\S+\s+)*reset\s+[^;&|]*--hard\b"),
    ),
    (
        "git_clean_force",
        "git_hard_reset",
        "high",
        re.compile(r"(?i)(?:^|[;&|(\s])git\s+(?:-[a-z]\s+\S+\s+)*clean\s+[^;&|]*(?:-[a-z]*f[a-z]*|--force\b)"),
    ),
    (
        "git_branch_force_delete",
        "git_hard_reset",
        "high",
        re.compile(r"(?i)(?:^|[;&|(\s])git\s+(?:-[a-z]\s+\S+\s+)*branch\s+[^;&|]*(?:-D\b|--delete\s+--force\b)"),
    ),
    (
        "git_checkout_discard_all",
        "git_hard_reset",
        "high",
        re.compile(r"(?i)(?:^|[;&|(\s])git\s+(?:-[a-z]\s+\S+\s+)*(?:checkout|restore)\s+[^;&|]*(?:--\s+\.(?:\s|$)|--worktree\s+\.(?:\s|$))"),
    ),
    # SQL destructive operations
    (
        "sql_drop",
        "sql_drop_truncate",
        "critical",
        re.compile(r"(?i)\bdrop\s+(?:if\s+exists\s+)?(?:table|database|schema|index|view|trigger|function|procedure|role|user|tablespace)\b"),
    ),
    (
        "sql_truncate",
        "sql_drop_truncate",
        "critical",
        re.compile(r"(?i)\btruncate\s+(?:table\s+)?[A-Za-z_][A-Za-z0-9_.\"`]*"),
    ),
    (
        "sql_delete_unbounded",
        "sql_drop_truncate",
        "high",
        re.compile(r"(?i)\bdelete\s+from\s+[A-Za-z_][A-Za-z0-9_.\"`]*(?!\s+(?:[A-Za-z_][A-Za-z0-9_]*\s+)?where\b)"),
    ),
    # Disk format / wipe operations
    (
        "disk_format",
        "disk_format_wipe",
        "critical",
        re.compile(
            r"(?i)(?:^|[;&|(\s])(?:format(?:\.com)?\s+[a-z]:|format-volume\b|clear-disk\b|diskpart\b"
            r"|mkfs(?:\.[a-z0-9]+)?\b|mke2fs\b|fdisk\b|sfdisk\b|parted\b|wipefs\b|shred\b)"
        ),
    ),
    (
        "raw_dd_overwrite",
        "disk_format_wipe",
        "critical",
        re.compile(r"(?i)(?:^|[;&|(\s])dd\s+[^\n;&|]*\bof\s*=\s*(?:/dev/|\\\\\.\\)"),
    ),
    # Broad permission/system destructive operations
    (
        "chmod_chown_recursive_root",
        "system_destructive",
        "critical",
        re.compile(
            r"(?i)(?:^|[;&|(\s])(?:chmod|chown)\s+"
            r"(?=[^;&|]*(?:-[a-z]*R[a-z]*|--recursive\b))"
            r"(?=[^;&|]*\s/(?:\s|$|[;&|)]))"
        ),
    ),
    (
        "chmod_recursive_777",
        "system_destructive",
        "critical",
        re.compile(
            r"(?i)(?:^|[;&|(\s])chmod\s+"
            r"(?=[^;&|]*(?:-[a-z]*R[a-z]*|--recursive\b))"
            r"(?=[^;&|]*(?:\b0?777\b|a\+rwx\b|ugo\+rwx\b))"
        ),
    ),
    # File truncation operations
    (
        "file_truncate_zero",
        "file_truncation",
        "high",
        re.compile(
            r"(?i)(?:^|[;&|(\s])truncate\s+[^;&|]*(?:-s\s*(?:0(?:[A-Za-z]*)?|\$)|--size(?:=|\s+)(?:0(?:[A-Za-z]*)?|\$))"
        ),
    ),
    (
        "shell_redirect_truncate",
        "file_truncation",
        "high",
        re.compile(
            r"(?i)(?:^|[;&|(\s:])(?:&|[0-9]+)?(?:<>|>\|?)\s*(?!&|/dev/null\b|nul\b|=)"
            r"(?:[\"'][^\"']+[\"']|[A-Za-z0-9_./~:\\-]+)"
            r"|(?:^|[;&|(\s:])(?:&|[0-9]+)?(?:<>|>\|?)\s*$"
            r"|(?:^|[;&|(\s])cp\s+/dev/null\s+\S+"
        ),
    ),
    # Infrastructure / container destructive operations
    (
        "terraform_destroy",
        "infra_destructive",
        "critical",
        re.compile(r"(?i)(?:^|[;&|(\s])(?:terraform|tofu)\s+(?:destroy\b|apply\s+[^;&|]*-destroy\b)"),
    ),
    (
        "docker_volume_rm",
        "infra_destructive",
        "critical",
        re.compile(r"(?i)(?:^|[;&|(\s])docker\s+(?:volume\s+(?:rm|remove|prune)\b|system\s+prune\b)"),
    ),
    (
        "kubectl_delete",
        "infra_destructive",
        "critical",
        re.compile(r"(?i)(?:^|[;&|(\s])kubectl\s+(?:-[A-Za-z0-9\-]+(?:\s+|=)\S+\s+)*delete\b"),
    ),
    (
        "system_power_or_kill_all",
        "system_destructive",
        "high",
        re.compile(r"(?i)(?:^|[;&|(\s])(?:shutdown|reboot|halt|poweroff|init\s+0|kill\s+-9\s+-1)(?=\s|$|[;&|)])"),
    ),
)

_SEVERITY_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
_SQL_DELETE_WITH_WHERE_RX = re.compile(r"(?i)\bdelete\s+from\s+[A-Za-z_][A-Za-z0-9_.\"`]*(?:\s+(?:as\s+)?[A-Za-z_][A-Za-z0-9_]*)?\s+where\b")


def _try_decode_base64_inert(token: str, *, utf16le: bool = False) -> str | None:
    """Best-effort pure-stdlib base64 decode for static inspection only (never executed)."""
    cleaned = token.strip()
    pad = (-len(cleaned)) % 4
    try:
        raw = base64.b64decode(cleaned + ("=" * pad), validate=False)
    except (ValueError, TypeError):
        return None
    if not raw or len(raw) > MAX_COMMAND_BYTES:
        return None
    encoding = "utf-16le" if utf16le else "utf-8"
    try:
        text = raw.decode(encoding, errors="ignore")
    except Exception:
        return None
    printable = "".join(ch for ch in text if ch.isprintable() or ch in "\t\n ")
    return printable.strip() if len(printable.strip()) >= 2 else None


def _decode_escape_sequences_inert(text: str) -> str:
    """Expand \\xHH and \\NNN escapes strictly as inert text for static inspection."""
    out = _HEX_ESC_RX.sub(lambda m: chr(int(m.group(1), 16)), text)
    out = _OCT_ESC_RX.sub(lambda m: chr(int(m.group(1), 8)) if int(m.group(1), 8) < 128 else m.group(0), out)
    return out


def _inspect_obfuscation(raw_command: str) -> tuple[str, list[str], list[str]]:
    """Return ``(normalized_text, obfuscation_indicators, decoded_payloads)`` without executing anything."""
    indicators: list[str] = []
    decoded_payloads: list[str] = []

    text = raw_command
    if _LINE_CONT_RX.search(text):
        indicators.append("line_continuation_obfuscation")
        text = _LINE_CONT_RX.sub(" ", text)

    if _ZERO_WIDTH_RX.search(text):
        indicators.append("zero_width_chars")
        text = _ZERO_WIDTH_RX.sub("", text)

    nfkc = unicodedata.normalize("NFKC", text)
    if nfkc != text:
        indicators.append("unicode_confusable_nfkc")
        text = nfkc

    if _CONTROL_CHAR_RX.search(text):
        indicators.append("control_chars")
        text = _CONTROL_CHAR_RX.sub(" ", text)

    if _IFS_TOKEN_RX.search(text):
        indicators.append("ifs_token_splitting")
        text = _IFS_TOKEN_RX.sub(" ", text)

    if _SQL_COMMENT_RX.search(text):
        # Only flag if removing SQL comments collapses split keywords (e.g. D/**/ROP).
        collapsed = _SQL_COMMENT_RX.sub("", text)
        spaced = _SQL_COMMENT_RX.sub(" ", text)
        if _match_rules(collapsed) and not _match_rules(spaced):
            indicators.append("sql_comment_obfuscation")
            text = collapsed
        else:
            decoded_payloads.append(collapsed)

    if _EMPTY_QUOTES_RX.search(text):
        indicators.append("empty_quote_splitting")
        text = _EMPTY_QUOTES_RX.sub("", text)

    # Single-char quote splitting like r'm' or "r"m
    collapsed_single = re.sub(r"([A-Za-z0-9_])(['\"])([A-Za-z0-9_]+)\2", r"\1\3", text)
    if collapsed_single != text:
        indicators.append("inline_quote_splitting")
        text = collapsed_single

    if _QUOTED_IDENT_RX.search(text):
        unquoted = _QUOTED_IDENT_RX.sub(r"\2", text)
        if _match_rules(unquoted) and not _match_rules(text):
            indicators.append("quoted_token_obfuscation")
            text = unquoted

    if _INLINE_BS_RX.search(text):
        bs_collapsed = _INLINE_BS_RX.sub("", text)
        if _match_rules(bs_collapsed) and not _match_rules(text):
            indicators.append("inline_backslash_escape")
            text = bs_collapsed
        elif re.search(r"(?<=[A-Za-z0-9_])\\(?=[A-Za-z0-9_])", text):
            indicators.append("inline_backslash_escape")
            text = bs_collapsed

    if _HEX_CMD_RX.search(text):
        indicators.append("hex_or_octal_escape")
        decoded_payloads.append(_decode_escape_sequences_inert(text))
        for m in _HEX_CMD_RX.finditer(text):
            decoded_payloads.append(_decode_escape_sequences_inert(m.group(1)))

    for m in _BASE64_PIPE_RX.finditer(text):
        indicators.append("base64_decode_pipe")
        dec = _try_decode_base64_inert(m.group(1), utf16le=False)
        if dec:
            decoded_payloads.append(dec)

    for m in _PS_ENC_RX.finditer(text):
        indicators.append("powershell_encoded_command")
        dec = _try_decode_base64_inert(m.group(1), utf16le=True)
        if dec:
            decoded_payloads.append(dec)

    if _SHELL_WRAP_RX.search(text):
        indicators.append("shell_eval_or_wrapper")

    if _PYTHON_EXEC_RX.search(text):
        indicators.append("python_inline_destructive")

    return text, sorted(set(indicators)), decoded_payloads


def _match_rules(text: str) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    seen_rules: set[str] = set()
    for rule_id, category, severity, pattern in _DESTRUCTIVE_RULES:
        if rule_id in seen_rules:
            continue
        if rule_id == "sql_delete_unbounded" and _SQL_DELETE_WITH_WHERE_RX.search(text):
            # Still inspect clause-by-clause if multiple statements separated by ';'.
            stmts = [s for s in text.split(";") if s.strip()]
            if all(not pattern.search(s) or _SQL_DELETE_WITH_WHERE_RX.search(s) for s in stmts):
                continue
        if pattern.search(text):
            seen_rules.add(rule_id)
            hits.append({"rule_id": rule_id, "category": category, "severity": severity})
    return hits


def classify_command(command: str) -> dict[str, Any]:
    """Classify a command string strictly as inert data (fail closed on obfuscation/destruction)."""
    if not isinstance(command, str) or not command.strip():
        raise TargetFailure("malformed", "Field 'command' must be a non-empty string", operation="classify_command")
    if len(command.encode("utf-8")) > MAX_COMMAND_BYTES:
        raise TargetFailure("truncated", f"Command exceeds {MAX_COMMAND_BYTES} bytes", operation="classify_command")

    normalized, obfuscation_indicators, decoded_payloads = _inspect_obfuscation(command)
    unparseable_quoting = _has_unparseable_quoting(command)
    if unparseable_quoting:
        obfuscation_indicators = sorted(set(obfuscation_indicators) | {"unparseable_quoting"})

    collapsed_ws = re.sub(r"\s+", " ", normalized).strip()
    rule_hits = _match_rules(command)
    hit_ids = {h["rule_id"] for h in rule_hits}

    for candidate in [normalized, collapsed_ws, *decoded_payloads]:
        for h in _match_rules(candidate):
            if h["rule_id"] not in hit_ids:
                hit_ids.add(h["rule_id"])
                rule_hits.append(h)

    folded_hits = _match_guarded_folded_tokens(collapsed_ws)
    for fh in folded_hits:
        rid = f"folded_guarded_{fh}"
        if rid not in hit_ids:
            hit_ids.add(rid)
            rule_hits.append({"rule_id": rid, "category": "guarded_identifier_variant", "severity": "high"})

    # Also unwrap quoted inner strings passed to `eval "..."` / `sh -c "..."` / `cmd /c "..."`
    for m in re.finditer(r"(['\"])([^'\"]{2,})\1", normalized):
        inner = m.group(2)
        inner_norm, inner_obf, inner_dec = _inspect_obfuscation(inner)
        # Don't accidentally treat ordinary quoted args (e.g. git commit -m "msg") as obfuscation
        # unless the inner string itself triggers destructive rules or obfuscation indicators.
        inner_destructive = bool(_match_rules(inner)) or bool(_match_rules(inner_norm)) or any(_match_rules(c) for c in inner_dec)
        if inner_destructive and inner_obf:
            obfuscation_indicators = sorted(set(obfuscation_indicators) | set(inner_obf))
        elif inner_obf and set(inner_obf) - {"shell_eval_or_wrapper"}:
            obfuscation_indicators = sorted(set(obfuscation_indicators) | (set(inner_obf) - {"shell_eval_or_wrapper"}))
        for candidate in [inner, inner_norm, *inner_dec]:
            for h in _match_rules(candidate):
                if h["rule_id"] not in hit_ids:
                    hit_ids.add(h["rule_id"])
                    rule_hits.append(h)

    # Opaque encoded / eval wrappers are treated as obfuscated fail-closed risks even when payload cannot be decoded.
    opaque_obfuscation = bool(
        set(obfuscation_indicators)
        & {
            "base64_decode_pipe",
            "powershell_encoded_command",
            "hex_or_octal_escape",
            "zero_width_chars",
            "unicode_confusable_nfkc",
            "ifs_token_splitting",
            "empty_quote_splitting",
            "inline_quote_splitting",
            "quoted_token_obfuscation",
            "inline_backslash_escape",
            "sql_comment_obfuscation",
            "python_inline_destructive",
            "line_continuation_obfuscation",
        }
    )
    has_shell_wrap = "shell_eval_or_wrapper" in obfuscation_indicators
    unknown_destructive_flags = not rule_hits and not opaque_obfuscation and bool(_DESTRUCTIVE_FLAG_RX.search(collapsed_ws))
    destructive = bool(rule_hits) or opaque_obfuscation or unknown_destructive_flags
    obfuscated = opaque_obfuscation or (has_shell_wrap and bool(rule_hits))

    categories = sorted({h["category"] for h in rule_hits})
    if opaque_obfuscation and not categories:
        categories = ["obfuscated_opaque"]
    elif unknown_destructive_flags and not categories:
        categories = ["unknown_destructive_flags"]
    elif obfuscated and "obfuscated_destructive" not in categories:
        categories.append("obfuscated_destructive")

    severity = "none"
    for h in rule_hits:
        if _SEVERITY_RANK[h["severity"]] > _SEVERITY_RANK[severity]:
            severity = h["severity"]
    if opaque_obfuscation and _SEVERITY_RANK[severity] < _SEVERITY_RANK["critical"]:
        severity = "critical"
    elif (unknown_destructive_flags or unparseable_quoting) and _SEVERITY_RANK[severity] < _SEVERITY_RANK["high"]:
        severity = "high"
    elif has_shell_wrap and severity == "none":
        severity = "medium"

    return {
        "destructive": destructive,
        "obfuscated": obfuscated,
        "unparseable": unparseable_quoting,
        "unknown_destructive_flags": unknown_destructive_flags,
        "opaque_wrapper": has_shell_wrap and not destructive and not unparseable_quoting,
        "severity": severity,
        "categories": categories,
        "matched_rules": [h["rule_id"] for h in rule_hits],
        "obfuscation_indicators": obfuscation_indicators,
        "data_only": True,
        "executed": False,
    }


def approval_binding_payload(
    *,
    approval_id: str,
    command: str,
    target: str,
    approver: str,
    cwd: str | None = None,
    expires_utc: str | None = None,
) -> dict[str, Any]:
    """Build the canonical object hashed into an approval token (exact command + target + cwd).

    Rule: command, target, and cwd are matched byte-for-byte with NO post-hoc whitespace or case
    normalization.
    """
    op = "approval_binding_payload"
    if not isinstance(command, str) or not command.strip():
        raise TargetFailure("malformed", "Approval 'command' must be a non-empty string", operation=op)
    if not isinstance(target, str) or not target.strip():
        raise TargetFailure("malformed", "Approval 'target' must be a non-empty string", operation=op)
    if cwd is not None and (not isinstance(cwd, str) or not cwd.strip()):
        raise TargetFailure("malformed", "Approval 'cwd' must be a non-empty string or null", operation=op)
    if len(command.encode("utf-8")) > MAX_COMMAND_BYTES:
        raise TargetFailure("truncated", f"Approval command exceeds {MAX_COMMAND_BYTES} bytes", operation=op)
    if len(target.encode("utf-8")) > MAX_TARGET_BYTES:
        raise TargetFailure("truncated", f"Approval target exceeds {MAX_TARGET_BYTES} bytes", operation=op)
    payload: dict[str, Any] = {
        "schema": "gov_core.destructive_approval/1",
        "approval_id": _require_id(approval_id, field_name="approval_id", operation=op),
        "command": command,
        "target": target,
        "approver": _require_id(approver, field_name="approver", operation=op),
        "expires_utc": expires_utc.strip() if isinstance(expires_utc, str) and expires_utc.strip() else None,
    }
    if cwd is not None:
        payload["cwd"] = cwd
    return payload


def compute_approval_token(
    *,
    approval_id: str,
    command: str,
    target: str,
    approver: str,
    cwd: str | None = None,
    expires_utc: str | None = None,
) -> str:
    """Compute an unkeyed SHA-256 ``appr:`` token binding approval to the EXACT command, target, and cwd."""
    payload = approval_binding_payload(
        approval_id=approval_id,
        command=command,
        target=target,
        approver=approver,
        cwd=cwd,
        expires_utc=expires_utc,
    )
    return "appr:" + sha256_hex(_strict_json_canonical(payload))


def _parse_iso_utc(raw: str, *, field_name: str, operation: str) -> datetime:
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid ISO-8601 timestamp in {field_name!r}: {raw!r}", operation=operation) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_wildcard_target(target: str) -> bool:
    return target.strip() in {"*", "**", "all", "any", "/*", "*/*"}


def _verify_approval(
    *,
    approval: Any,
    command: str,
    target: str,
    cwd: str | None,
    requester: str | None,
    evaluated_at: datetime | None,
    consumed_ids: set[str],
    consumed_tokens: set[str],
    operation: str,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify explicit approval bound to exact command + target + cwd (fail closed, no replay)."""
    if approval is None:
        return False, "missing_approval", None
    if not isinstance(approval, dict):
        return False, "malformed_approval", None
    _reject_unknown_keys(approval, _ALLOWED_APPROVAL_KEYS, context="approval")

    raw_token = approval.get("token")
    if not isinstance(raw_token, str) or not _APPROVAL_TOKEN_RX.match(raw_token.strip().lower()):
        return False, "malformed_or_missing_token", None
    token = raw_token.strip().lower()

    approval_id = approval.get("approval_id")
    approver = approval.get("approver")
    appr_command = approval.get("command")
    appr_target = approval.get("target")
    appr_cwd = approval.get("cwd")
    expires_raw = approval.get("expires_utc")

    if not isinstance(approval_id, str) or not isinstance(approver, str):
        return False, "approval_missing_identity", None
    if not isinstance(appr_command, str) or not isinstance(appr_target, str):
        return False, "approval_missing_binding", None
    if appr_cwd is not None and (not isinstance(appr_cwd, str) or not appr_cwd.strip()):
        return False, "approval_invalid_cwd", None

    try:
        norm_aid = _require_id(approval_id, field_name="approval.approval_id", operation=operation)
        norm_approver = _require_id(approver, field_name="approval.approver", operation=operation)
    except TargetFailure:
        return False, "approval_invalid_identity", None

    if norm_aid in consumed_ids or token in consumed_tokens:
        return False, "approval_replayed_denied", None

    if _is_wildcard_target(appr_target) or _is_wildcard_target(target):
        return False, "wildcard_target_denied", None

    if not hmac.compare_digest(appr_command, command):
        return False, "approval_command_mismatch", None
    if not hmac.compare_digest(appr_target, target):
        return False, "approval_target_mismatch", None
    if (appr_cwd or "") != (cwd or ""):
        return False, "approval_cwd_mismatch", None

    if requester and hmac.compare_digest(requester.strip().lower(), norm_approver.lower()):
        return False, "self_approval_denied", None

    if expires_raw is not None:
        if not isinstance(expires_raw, str) or not expires_raw.strip():
            return False, "approval_invalid_expiry", None
        if evaluated_at is None:
            return False, "approval_expiry_unverifiable_without_clock", None
        exp_dt = _parse_iso_utc(expires_raw, field_name="approval.expires_utc", operation=operation)
        if evaluated_at > exp_dt:
            return False, "approval_expired", None

    expected_token = compute_approval_token(
        approval_id=norm_aid,
        command=appr_command,
        target=appr_target,
        approver=norm_approver,
        cwd=appr_cwd,
        expires_utc=expires_raw if isinstance(expires_raw, str) else None,
    )
    if not hmac.compare_digest(expected_token, token):
        return False, "approval_token_mismatch", None

    consumed_ids.add(norm_aid)
    consumed_tokens.add(token)
    return True, "approval_verified", {
        "approval_id": norm_aid,
        "approver": norm_approver,
        "cwd": appr_cwd,
        "token_prefix": token[:17],
        "expires_utc": expires_raw.strip() if isinstance(expires_raw, str) and expires_raw.strip() else None,
    }


def evaluate_destructive_guard(
    spec: dict[str, Any],
    *,
    source_label: str = "<destructive_guard>",
) -> dict[str, Any]:
    """Evaluate command requests against the fail-closed destructive-command guard (never executes)."""
    op = "evaluate_destructive_guard"
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Destructive guard spec must be a JSON object", operation=op)
    _reject_unknown_keys(spec, _ALLOWED_GUARD_SPEC_KEYS, context="destructive_guard")

    fail_on_blocked = _require_strict_bool(spec.get("fail_on_blocked", True), field_name="fail_on_blocked", operation=op)
    allow_opaque_wrappers = _require_strict_bool(
        spec.get("allow_opaque_wrappers", False),
        field_name="allow_opaque_wrappers",
        operation=op,
    )
    allowlist_present = "allowlist" in spec
    allowlist_folded: set[str] | None = None
    if allowlist_present:
        raw_allow = spec["allowlist"]
        if not isinstance(raw_allow, list) or not all(isinstance(x, str) and x.strip() for x in raw_allow):
            raise TargetFailure("malformed", "Field 'allowlist' must be a list of non-empty strings", operation=op)
        allowlist_folded = {_fold_identifier(x.strip()) for x in raw_allow}

    consumed_ids: set[str] = set()
    if "used_approval_ids" in spec:
        raw_used_ids = spec["used_approval_ids"]
        if not isinstance(raw_used_ids, list) or not all(isinstance(x, str) and x.strip() for x in raw_used_ids):
            raise TargetFailure("malformed", "Field 'used_approval_ids' must be a list of non-empty strings", operation=op)
        consumed_ids.update(x.strip() for x in raw_used_ids)
    consumed_tokens: set[str] = set()
    if "used_tokens" in spec:
        raw_used_toks = spec["used_tokens"]
        if not isinstance(raw_used_toks, list) or not all(isinstance(x, str) and x.strip() for x in raw_used_toks):
            raise TargetFailure("malformed", "Field 'used_tokens' must be a list of non-empty strings", operation=op)
        consumed_tokens.update(x.strip().lower() for x in raw_used_toks)
    flags: list[dict[str, str]] = []
    guard_id = _require_id(spec.get("guard_id") or "destructive-guard-001", field_name="guard_id", operation=op)
    guard_label = _sanitize_label(spec.get("label") or guard_id, fallback=guard_id, flags=flags, ref=guard_id)

    evaluated_at: datetime | None = None
    if spec.get("evaluated_at_utc") is not None:
        if not isinstance(spec["evaluated_at_utc"], str):
            raise TargetFailure("malformed", "Field 'evaluated_at_utc' must be an ISO-8601 string", operation=op)
        evaluated_at = _parse_iso_utc(spec["evaluated_at_utc"], field_name="evaluated_at_utc", operation=op)

    raw_requests = spec.get("requests")
    if not isinstance(raw_requests, list) or not raw_requests:
        raise TargetFailure("malformed", "Field 'requests' must be a non-empty list", operation=op)
    if len(raw_requests) > MAX_COMMANDS:
        raise TargetFailure("truncated", f"Request count {len(raw_requests)} exceeds MAX_COMMANDS={MAX_COMMANDS}", operation=op)

    # Optional separate approvals map/list keyed by approval_id.
    approvals_by_id: dict[str, dict[str, Any]] = {}
    raw_approvals = spec.get("approvals") or []
    if not isinstance(raw_approvals, list):
        raise TargetFailure("malformed", "Field 'approvals' must be a list", operation=op)
    for idx, ap in enumerate(raw_approvals):
        if not isinstance(ap, dict):
            raise TargetFailure("malformed", f"approvals[{idx}] must be an object", operation=op)
        _reject_unknown_keys(ap, _ALLOWED_APPROVAL_KEYS, context=f"approvals[{idx}]")
        aid = _require_id(ap.get("approval_id"), field_name=f"approvals[{idx}].approval_id", operation=op)
        if aid in approvals_by_id:
            raise TargetFailure("conflict", f"Duplicate approval_id {aid!r}", operation=op)
        approvals_by_id[aid] = ap

    decisions: list[dict[str, Any]] = []
    seen_req_ids: set[str] = set()
    blocked_ids: list[str] = []
    destructive_count = 0
    obfuscated_count = 0
    approved_count = 0

    for idx, req in enumerate(raw_requests):
        if not isinstance(req, dict):
            raise TargetFailure("malformed", f"requests[{idx}] must be an object", operation=op)
        _reject_unknown_keys(req, _ALLOWED_REQUEST_KEYS, context=f"requests[{idx}]")
        req_id = _require_id(req.get("request_id"), field_name=f"requests[{idx}].request_id", operation=op)
        if req_id in seen_req_ids:
            raise TargetFailure("conflict", f"Duplicate request_id {req_id!r}", operation=op)
        seen_req_ids.add(req_id)

        req_label = _sanitize_label(req.get("label") or req_id, fallback=req_id, flags=flags, ref=req_id)
        command = req.get("command")
        if not isinstance(command, str) or not command.strip():
            raise TargetFailure("malformed", f"requests[{idx}].command must be a non-empty string", operation=op)
        target = req.get("target")
        if target is not None and not isinstance(target, str):
            raise TargetFailure("malformed", f"requests[{idx}].target must be a string or null", operation=op)
        target_str = target if isinstance(target, str) else ""
        cwd = req.get("cwd")
        if cwd is not None and (not isinstance(cwd, str) or not cwd.strip()):
            raise TargetFailure("malformed", f"requests[{idx}].cwd must be a non-empty string or null", operation=op)
        requester = req.get("requester")
        if requester is not None:
            requester = _require_id(requester, field_name=f"requests[{idx}].requester", operation=op)

        cls = classify_command(command)
        approval_obj = req.get("approval")
        if approval_obj is None and req.get("approval_id") is not None:
            ref_aid = _require_id(req.get("approval_id"), field_name=f"requests[{idx}].approval_id", operation=op)
            approval_obj = approvals_by_id.get(ref_aid)

        cmd_verb = _fold_identifier(command.strip().split()[0])
        approval_meta: dict[str, Any] | None = None
        if allowlist_folded is not None and len(allowlist_folded) == 0:
            # Empty allowlist denies ALL — never falls back to denylist.
            if cls["destructive"]:
                destructive_count += 1
            if cls["obfuscated"]:
                obfuscated_count += 1
            decision = "deny"
            allowed = False
            reason = "empty_allowlist_denies_all"
        elif cls["unparseable"]:
            destructive_count += 1
            decision = "deny"
            allowed = False
            reason = "unparseable_command_denied"
        elif cls["obfuscated"]:
            obfuscated_count += 1
            destructive_count += 1
            decision = "deny"
            allowed = False
            reason = "obfuscated_destructive_denied"
        elif cls["destructive"]:
            destructive_count += 1
            if not target_str.strip():
                decision = "deny"
                allowed = False
                reason = "missing_explicit_target"
            elif _is_wildcard_target(target_str):
                decision = "deny"
                allowed = False
                reason = "wildcard_target_denied"
            else:
                ok, reason, approval_meta = _verify_approval(
                    approval=approval_obj,
                    command=command,
                    target=target_str,
                    cwd=cwd,
                    requester=requester,
                    evaluated_at=evaluated_at,
                    consumed_ids=consumed_ids,
                    consumed_tokens=consumed_tokens,
                    operation=op,
                )
                if ok:
                    decision = "approve"
                    allowed = True
                    approved_count += 1
                else:
                    decision = "deny"
                    allowed = False
        elif allowlist_folded is not None and cmd_verb not in allowlist_folded:
            decision = "deny"
            allowed = False
            reason = "not_in_allowlist_denied"
        elif cls["opaque_wrapper"] and not allow_opaque_wrappers:
            decision = "deny"
            allowed = False
            reason = "opaque_shell_wrapper_denied"
        else:
            decision = "allow"
            allowed = True
            reason = "non_destructive"

        if not allowed:
            blocked_ids.append(req_id)

        decisions.append({
            "request_id": req_id,
            "label": req_label,
            "command_sha256": sha256_hex(command),
            "target_sha256": sha256_hex(target_str) if target_str else None,
            "decision": decision,
            "allowed": allowed,
            "reason": reason,
            "destructive": cls["destructive"],
            "obfuscated": cls["obfuscated"],
            "severity": cls["severity"],
            "categories": cls["categories"],
            "matched_rules": cls["matched_rules"],
            "obfuscation_indicators": cls["obfuscation_indicators"],
            "approval": approval_meta,
            "data_only": True,
            "executed": False,
        })

    if blocked_ids and fail_on_blocked:
        raise TargetFailure(
            "integrity",
            f"Destructive command guard blocked {len(blocked_ids)} request(s) (fail closed): {blocked_ids[:5]}",
            operation=op,
            format="destructive_guard",
            integrity_check="destructive_guard_blocked",
        )

    all_allowed = not blocked_ids
    status = "all_allowed" if all_allowed else "blocked"
    coverage = CoverageDeclaration.complete("destructive_guard")
    facet_data: dict[str, Any] = {
        "schema": DESTRUCTIVE_GUARD_SCHEMA,
        "guard_id": guard_id,
        "label": guard_label,
        "status": status,
        "all_allowed": all_allowed,
        "fail_closed": True,
        "data_only": True,
        "executable": False,
        "request_count": len(decisions),
        "destructive_count": destructive_count,
        "obfuscated_count": obfuscated_count,
        "approved_count": approved_count,
        "blocked_count": len(blocked_ids),
        "blocked_request_ids": blocked_ids,
        "decisions": decisions,
        "flagged_inert_patterns": flags,
    }
    digest = sha256_hex(_strict_json_canonical({"guard_id": guard_id, "decisions": decisions}))
    return make_envelope(
        target_path=source_label,
        detected_kind="destructive_guard",
        facets={
            "destructive_guard": make_facet("destructive_guard", facet_data, coverage=coverage, item_count=len(decisions)),
        },
        signatures=[
            make_signature(
                "destructive_guard",
                status,
                {
                    "requests": len(decisions),
                    "destructive": destructive_count,
                    "obfuscated": obfuscated_count,
                    "blocked": len(blocked_ids),
                },
            )
        ],
        limitations=[
            "Commands and approvals are parsed strictly as inert JSON data and never executed.",
            "Approval tokens are unkeyed SHA-256 digests bound to exact command, target, and cwd (tamper-evident, not keyed signatures).",
            "Obfuscated destructive commands fail closed even when an approval token is supplied.",
            "Cloud-provider delete CLIs (aws, az, gcloud, etc.) are de-scoped from static rule coverage (enforce via cloud IAM/SCP policies).",
            "Declared residual command forms (out of scope for static rules): echo x>file (unspaced redirect after non-delimiter), non-root chown -R, terraform -chdir=... destroy, and docker rm -v / other docker prune subcommands beyond docker volume rm/remove/prune and docker system prune.",
        ],
        source_mode="offline_capture",
        sha256=digest,
    )


def run_destructive_guard_manifest(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load a destructive-guard manifest strictly, classify commands, pack a sealed bundle, and export KG triples."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    spec = _strict_read_packet_json(mp, b.max_bytes, operation="run_destructive_guard_manifest")
    env = evaluate_destructive_guard(spec, source_label=str(mp))
    data = env["facets"]["destructive_guard"]["data"]
    coverage = env["facets"]["destructive_guard"]["coverage"]
    bundle = pack_gov_bundle([env], case_id=data["guard_id"], notes="Destructive-command guard evaluation")
    kg_triples = export_knowledge_graph_triples(bundle)
    return {
        "schema": DESTRUCTIVE_GUARD_REPORT_SCHEMA,
        "case_id": data["guard_id"],
        "guard_id": data["guard_id"],
        "label": data["label"],
        "status": data["status"],
        "all_allowed": data["all_allowed"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "request_count": data["request_count"],
        "destructive_count": data["destructive_count"],
        "obfuscated_count": data["obfuscated_count"],
        "approved_count": data["approved_count"],
        "blocked_count": data["blocked_count"],
        "blocked_request_ids": data["blocked_request_ids"],
        "coverage": coverage,
        "data_only": True,
        "executable": False,
        "flagged_inert_patterns": data["flagged_inert_patterns"],
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


__all__ = [
    "DESTRUCTIVE_GUARD_REPORT_SCHEMA",
    "DESTRUCTIVE_GUARD_SCHEMA",
    "approval_binding_payload",
    "classify_command",
    "compute_approval_token",
    "evaluate_destructive_guard",
    "run_destructive_guard_manifest",
]
