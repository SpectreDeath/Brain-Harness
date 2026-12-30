"""Pure-stdlib shared secret-shape scanner for Synthadoc gates.

Centralizes credential/secret-shape detection across Synthadoc/Onto modules so
per-module pattern lists cannot drift (Item 0 fixes: GitHub PAT ``ghp_...`` /
``github_pat_...``, AWS access-key ``AKIA...`` / ``ASIA...`` and lowercase
``akia...``, GitLab ``glpat-...``, PyPI ``pypi-...``, SendGrid ``SG....``,
npm ``npm_...``, HuggingFace ``hf_...``, DigitalOcean ``dop_v1_...``, and
Shopify ``shpat_...`` shapes).

Zero third-party dependencies. Never executes input text and never echoes
raw matched values — callers receive only sorted pattern class names.
"""

from __future__ import annotations

import ipaddress as _ipaddress
import re

from .polarity_guard import _QUOTE_TRANS, decode_obfuscated_variants

SECRET_CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----begin\s+[a-z0-9\s]*private\s+key-----", re.IGNORECASE)),
    ("ssh_public_key", re.compile(r"\bssh-(?:rsa|ed25519|ecdsa)\s+[A-Za-z0-9+/=]{20,}")),
    ("bearer_token", re.compile(r"\bbearer\s+[a-z0-9._\-+/=]{8,}", re.IGNORECASE)),
    (
        "connection_string",
        re.compile(r"\b(?:postgres|postgresql|mysql|mongodb|redis|amqp)://[^\s:@]+:[^\s@]+@[^\s]+", re.IGNORECASE),
    ),
    # Provider credential prefixes (carefully bounded to avoid English-prose false positives).
    (
        "aws_access_key",
        re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA|ABIA|ACCA)(?:[\s\-_.]?[0-9A-Z]){16}(?![A-Za-z0-9])"),
    ),
    (
        "aws_access_key",
        re.compile(r"(?<![A-Za-z0-9])(?i:akia)(?:[\-_.]?[0-9A-Za-z]){16}(?![A-Za-z0-9])"),
    ),
    (
        "aws_access_key",
        re.compile(
            r"(?<![A-Za-z0-9])(?i:asia|abia|acca)(?=(?:[\-_.]?[0-9A-Za-z]){0,15}[\-_.]?[0-9])(?:[\-_.]?[0-9A-Za-z]){16}(?![A-Za-z0-9])"
        ),
    ),
    (
        "github_token",
        re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{20,})(?![A-Za-z0-9])"),
    ),
    (
        "github_token",
        re.compile(r"(?<![A-Za-z0-9])gh[pousr][\-_.][A-Za-z0-9](?:[\-_.]?[A-Za-z0-9]){11,}(?![A-Za-z0-9])"),
    ),
    (
        "gitlab_token",
        re.compile(r"(?<![A-Za-z0-9])glpat[\-_.][A-Za-z0-9_\-]{12,}(?![A-Za-z0-9_\-])"),
    ),
    (
        "pypi_token",
        re.compile(r"(?<![A-Za-z0-9])pypi-(?=[A-Za-z0-9_\-]*[0-9A-Z])[A-Za-z0-9_\-]{16,}(?![A-Za-z0-9_\-])"),
    ),
    (
        "sendgrid_key",
        re.compile(r"(?<![A-Za-z0-9])SG\.[A-Za-z0-9_\-]{12,}(?:\.[A-Za-z0-9_\-]{12,})?(?![A-Za-z0-9_\-.])"),
    ),
    ("npm_token", re.compile(r"(?<![A-Za-z0-9])npm_[A-Za-z0-9]{16,}(?![A-Za-z0-9])")),
    ("huggingface_token", re.compile(r"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{16,}(?![A-Za-z0-9])")),
    ("digitalocean_token", re.compile(r"(?<![A-Za-z0-9])dop_v1_[a-fA-F0-9]{32,}(?![A-Za-z0-9])")),
    ("shopify_token", re.compile(r"(?<![A-Za-z0-9])shpat_[a-fA-F0-9]{24,}(?![A-Za-z0-9])")),
    ("slack_token", re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[A-Za-z0-9\-]{10,}(?![A-Za-z0-9\-])")),
    ("google_api_key", re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_\-]{30,}(?![A-Za-z0-9_\-])")),
    ("openai_like_key", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{12,}(?![A-Za-z0-9_\-])")),
    (
        "api_key",
        re.compile(r"\b(?:api[_\-\s]?key|secret[_\-\s]?key|access[_\-\s]?key|sk|pk|ak)[=:\-_][a-z0-9_\-]{6,}", re.IGNORECASE),
    ),
    ("password", re.compile(r"\b(?:password|passwd|pwd)\s*[=:]\s*['\"]?[^\s'\";,]{4,}", re.IGNORECASE)),
    (
        "token",
        re.compile(
            r"\b(?:auth[_\-\s]?token|access[_\-\s]?token|secret[_\-\s]?token|session[_\-\s]?token|token)\s*[=:]\s*['\"]?[a-z0-9_\-.]{6,}",
            re.IGNORECASE,
        ),
    ),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("email", re.compile(r"\b[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}\b", re.IGNORECASE)),
    (
        "jwt",
        re.compile(r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{4,}\s*\.\s*eyJ[A-Za-z0-9_\-]{4,}\s*\.\s*[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])"),
    ),
    ("long_hex_token", re.compile(r"(?<![A-Za-z0-9_:])(?:0x)?[0-9a-fA-F]{32,}(?![A-Za-z0-9_])")),
)

COMPACT_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"begin[a-z]*privatekey", re.IGNORECASE)),
    ("bearer_token", re.compile(r"bearer[a-z0-9]{10,}", re.IGNORECASE)),
    ("api_key", re.compile(r"(?:apikey|secretkey|accesskey)[a-z0-9]{6,}", re.IGNORECASE)),
    ("password", re.compile(r"(?:password|passwd|pwd)[a-z0-9]{6,}", re.IGNORECASE)),
)

# Case-sensitive compact checks for separator-split provider prefixes.
_CASE_SENSITIVE_COMPACT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}(?![A-Za-z0-9])")),
)


def scan_secret_shapes(text: str) -> list[str]:
    """Return sorted secret pattern class names detected in raw, compact, or decoded text.

    Never echoes raw matched secret values. Non-string inputs return ``[]``.
    """
    if type(text) is not str or not text:
        return []
    decoded_parts, _, _ = decode_obfuscated_variants(text)
    candidates = [text.translate(_QUOTE_TRANS)] + decoded_parts
    hits: set[str] = set()
    for cand in candidates:
        for cls_name, pat in SECRET_CONTENT_PATTERNS:
            if pat.search(cand):
                hits.add(cls_name)
        compact_lower = re.sub(r"[^a-z0-9]", "", cand.lower())
        for cls_name, pat in COMPACT_SECRET_PATTERNS:
            if pat.search(compact_lower):
                hits.add(cls_name)
        compact_cs = re.sub(r"[^A-Za-z0-9]", "", cand)
        for cls_name, pat in _CASE_SENSITIVE_COMPACT_PATTERNS:
            if pat.search(compact_cs):
                hits.add(cls_name)
    return sorted(hits)


def contains_secret_shape(text: str) -> bool:
    """Return True iff any secret pattern class matches ``text``."""
    return bool(scan_secret_shapes(text))


# ---------------------------------------------------------------------------
# Shared identifier-shaped label detector & redactor (never echo IPv6/hosts)
# ---------------------------------------------------------------------------

REDACTED_IDENTIFIER_LABEL = "[REDACTED_IDENTIFIER_LABEL]"

_IDENTIFIER_LABEL_RE = re.compile(
    r"(?:\b(?:user|acct|account|cust|customer|client|patient|person|emp|employee)[_\-\s][A-Za-z0-9]{2,}\b"
    r"|\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|(?<![A-Za-z0-9])/(?:home|Users)/[A-Za-z0-9._\-]+(?:/[^\s]*)?"
    r"|(?<![A-Za-z0-9])~/[^\s]*"
    r"|\b[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9._\-]+(?:[\\/][^\s]*)?"
    r"|%[Uu][Ss][Ee][Rr][Pp][Rr][Oo][Ff][Ii][Ll][Ee]%[^\s]*"
    r"|\\\\[A-Za-z0-9._\-]+\\[A-Za-z0-9._$\-]+"
    r"|\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}(?::\d{1,5})?\b"
    r"|\b(?:host|srv|server|node|pod|vm|db|gw|svc|box|web|app|api|worker|cache|proxy|build|runner|jump|bastion|laptop|desktop|workstation|macbook|thinkpad|imac|win|ip|ec2|k8s|kube|devbox|wrk|pc)[_\-][A-Za-z0-9][A-Za-z0-9.\-]*\b"
    r"|\b(?:host|srv|server|node|pod|vm|db|gw|svc|box|web|app|api|worker|cache|proxy|build|runner|laptop|desktop|workstation|macbook|wrk|pc)\d+\b"
    r"|\b(?:prod|staging|stage|dev|qa|uat|corp|edge|core)[_\-](?:host|srv|server|node|pod|vm|db|gw|svc|box|web|app|api|worker|cache|proxy|sql|redis|kafka|k8s|jump|bastion|laptop|desktop|workstation)[A-Za-z0-9.\-]*\b"
    r"|\blocalhost(?::\d{1,5})?\b"
    r"|\[(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?:%[A-Za-z0-9_.\-]+)?\](?::\d{1,5})?"
    r"|(?<![A-Za-z0-9:])(?:(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}|(?:[0-9A-Fa-f]{1,4}:){1,7}:|(?:[0-9A-Fa-f]{1,4}:){1,6}:[0-9A-Fa-f]{1,4}|(?:[0-9A-Fa-f]{1,4}:){1,5}(?::[0-9A-Fa-f]{1,4}){1,2}|(?:[0-9A-Fa-f]{1,4}:){1,4}(?::[0-9A-Fa-f]{1,4}){1,3}|(?:[0-9A-Fa-f]{1,4}:){1,3}(?::[0-9A-Fa-f]{1,4}){1,4}|(?:[0-9A-Fa-f]{1,4}:){1,2}(?::[0-9A-Fa-f]{1,4}){1,5}|[0-9A-Fa-f]{1,4}:(?:(?::[0-9A-Fa-f]{1,4}){1,6})|:(?:(?::[0-9A-Fa-f]{1,4}){1,7}|:)|fe80:(?::[0-9A-Fa-f]{0,4}){0,4}%[0-9A-Za-z]{1,}|::(?:ffff(?::0{1,4})?:)?(?:(?:25[0-5]|(?:2[0-4]|1?\d)?\d)\.){3}(?:25[0-5]|(?:2[0-4]|1?\d)?\d)|(?:[0-9A-Fa-f]{1,4}:){1,4}:(?:(?:25[0-5]|(?:2[0-4]|1?\d)?\d)\.){3}(?:25[0-5]|(?:2[0-4]|1?\d)?\d))(?![A-Za-z0-9:])"
    r"|\b[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*\."
    r"(?:local|internal|lan|home|corp|priv|localdomain|arpa|com|net|org|io|dev|gov|edu|co|ai|cloud|app|svc|cluster|example|ts|mesh|k8s|localnet)(?::\d{1,5})?\b)",
    re.IGNORECASE,
)
_BARE_IPV6_TOKEN_RE = re.compile(r"\[?([0-9A-Fa-f:]{2,}(?:%[A-Za-z0-9_.\-]+)?)\]?(?::\d{1,5})?")
_STRICT_HOST_LABEL_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}(?::\d{1,5})?$"
)


def _has_ip_literal(text: str) -> bool:
    for m in _BARE_IPV6_TOKEN_RE.finditer(text):
        tok = m.group(1)
        if ":" not in tok:
            continue
        bare = tok.split("%", 1)[0]
        try:
            _ipaddress.IPv6Address(bare)
            return True
        except ValueError:
            continue
    return False


def contains_identifier_label(text: str) -> bool:
    """Return True if ``text`` contains an IPv4/IPv6, localhost[:port], hostname, email, or user-ID label.

    Checks raw, quote-normalized, and decoded obfuscation variants so encoded
    identifiers cannot evade redaction.
    """
    if type(text) is not str or not text.strip():
        return False
    decoded_parts, _, _ = decode_obfuscated_variants(text)
    candidates = [text.translate(_QUOTE_TRANS)] + decoded_parts
    for cand in candidates:
        s = cand.strip()
        if scan_secret_shapes(s):
            return True
        if _IDENTIFIER_LABEL_RE.search(s):
            return True
        if _has_ip_literal(s):
            return True
        # Whole-string FQDN-shaped hostname (catches uncommon TLDs like .xyz/.shop/.tech).
        if _STRICT_HOST_LABEL_RE.match(s) and not re.match(r"^[0-9]+(?:\.[0-9]+)+$", s):
            return True
    return False


def redact_identifier_label(text: str | None) -> tuple[str | None, bool]:
    """Redact identifier-shaped labels so IPv6/hostnames are never echoed verbatim.

    Returns ``(safe_value, was_redacted)``.
    """
    if text is None or type(text) is not str:
        return text, False
    if contains_identifier_label(text):
        return REDACTED_IDENTIFIER_LABEL, True
    return text, False
