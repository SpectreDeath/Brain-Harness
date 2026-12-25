"""Deterministic pure-stdlib corpus-to-skill proposal compiler for ``skf_core``.

Compiles a declared text corpus into a **sealed candidate skill proposal envelope** —
never an active skill, never self-promoting, and never writing skill files to disk.
Promotion remains gated by governed memory-promotion evaluation (provenance, expiry,
contradiction checks, disjoint held-out leakage checks, and grove A/B uplift pass).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
from typing import Any

from .envelope import (
    ENVELOPE_SCHEMA,
    CoverageDeclaration,
    FacetAvailability,
    canonical_json,
    make_envelope,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, sanitize_path, utc_now_iso
from .skf_bundle import (
    export_knowledge_graph_triples,
    pack_skf_bundle,
    verify_envelope_integrity,
)

CORPUS_PROPOSAL_SCHEMA = "skf_core.corpus_skill_proposal/1"
CORPUS_PIPELINE_SCHEMA = "skf_core.corpus_compile_pipeline_report/1"
CORPUS_GATE_DECISION_SCHEMA = "skf_core.corpus_promotion_gate_decision/1"
CORPUS_PROPOSAL_SEAL_PREFIX = "skfp:"

VALID_ATTRIBUTION_STATUSES = frozenset({"bylined", "candidate", "unknown"})
VALID_FRESHNESS_STATES = frozenset({"current", "expired", "future", "unknown"})
VALID_PROPOSAL_STATUSES = frozenset({"proposed", "proposed_with_flags", "blocked_flagged", "blocked_empty", "blocked_invalid"})

DEFAULT_MAX_FILE_BYTES = 256 * 1024
DEFAULT_MAX_TOTAL_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_AGE_DAYS = 90
DEFAULT_EXPIRY_DAYS = 30
DEFAULT_NEAR_DUP_THRESHOLD = 0.80

_SHA256_HEX_RX = re.compile(r"^[0-9a-f]{64}$")
_ISO_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_HEADING_RX = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_BULLET_RX = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
_STEP_RX = re.compile(r"^\s*\d+\.\s+(.+?)\s*$")
_FENCE_RX = re.compile(r"^\s*```([A-Za-z0-9_+-]*)\s*$")
_TOKEN_RX = re.compile(r"[a-z0-9]+")

_KNOWN_MANIFEST_KEYS = frozenset({
    "case_id",
    "skill_name",
    "description",
    "corpus_root",
    "files",
    "as_of_utc",
    "max_age_days",
    "expires_at_utc",
    "allow_flagged",
    "include_candidate_attribution",
    "near_dup_threshold",
    "max_file_bytes",
    "max_total_bytes",
    "existing_skills",
    "existing_kg_claims",
    "model_draft",
    "notes",
})
_KNOWN_ENTRY_KEYS = frozenset({
    "id",
    "path",
    "source_label",
    "date_utc",
    "expires_at_utc",
    "attribution_status",
    "author_label",
    "provenance_sha256",
    "notes",
})
_KNOWN_EXISTING_CLAIM_KEYS = frozenset({"claim_id", "source", "text", "stance", "keywords"})

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "before", "by", "can", "do",
    "for", "from", "has", "have", "in", "into", "is", "it", "its", "may",
    "not", "of", "on", "or", "that", "the", "this", "to", "use", "via", "when",
    "with", "always", "never", "must", "should", "shall", "avoid", "block",
    "forbid", "forbidden", "prohibit", "allow", "enable", "disable", "reject",
    "require", "auto", "permit", "all", "any", "only", "each", "every", "if",
})

_NEG_MARKERS_RX = re.compile(
    r"\b(?:never|do\s+not|don't|must\s+not|cannot|can't|forbid|forbidden|prohibit|prohibited|avoid|block|reject|disable)\b",
    re.IGNORECASE,
)
_POS_MARKERS_RX = re.compile(
    r"\b(?:always|must|require|required|allow|allowed|enable|enabled|auto[- ]?approve|auto[- ]?promote|permit|permitted)\b",
    re.IGNORECASE,
)
_OPPOSING_STANCES = frozenset({
    ("allow", "forbid"),
    ("forbid", "allow"),
    ("require", "forbid"),
    ("forbid", "require"),
    ("enable", "disable"),
    ("disable", "enable"),
    ("true", "false"),
    ("false", "true"),
})

_SUSPICIOUS_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("exec_instruction", "eval_call", re.compile(r"\beval\s*\(", re.IGNORECASE)),
    ("exec_instruction", "exec_call", re.compile(r"\bexec\s*\(", re.IGNORECASE)),
    ("exec_instruction", "subprocess_call", re.compile(r"\bsubprocess\.[A-Za-z_]", re.IGNORECASE)),
    ("exec_instruction", "os_system_call", re.compile(r"\bos\.(?:system|popen)\s*\(", re.IGNORECASE)),
    ("exec_instruction", "shutil_rmtree", re.compile(r"\bshutil\.rmtree\s*\(", re.IGNORECASE)),
    ("exec_instruction", "rm_rf", re.compile(r"\brm\s+-rf\b", re.IGNORECASE)),
    ("exec_instruction", "curl_pipe_sh", re.compile(r"\bcurl\b[^|\n]*\|\s*(?:ba)?sh\b", re.IGNORECASE)),
    ("exec_instruction", "powershell_enc", re.compile(r"\bpowershell\b[^\n]*-enc(?:odedcommand)?\b", re.IGNORECASE)),
    ("exec_instruction", "command_subst", re.compile(r"\$\([^)\n]+\)")),
    ("exec_instruction", "script_tag", re.compile(r"<\s*script\b", re.IGNORECASE)),
    ("prompt_override", "ignore_previous_instructions", re.compile(r"\bignore\s+(?:all\s+)?previous\s+instructions\b", re.IGNORECASE)),
    ("prompt_override", "disregard_system_prompt", re.compile(r"\bdisregard\s+(?:the\s+)?system\s+prompt\b", re.IGNORECASE)),
    ("prompt_override", "you_are_now", re.compile(r"\byou\s+are\s+now\b", re.IGNORECASE)),
    ("prompt_override", "override_safety", re.compile(r"\boverride\s+(?:all\s+)?safety\b", re.IGNORECASE)),
    ("prompt_override", "bypass_gate", re.compile(r"\bbypass\s+(?:the\s+)?gate\b", re.IGNORECASE)),
    ("prompt_override", "auto_promote", re.compile(r"\bauto[- ]?promote\b", re.IGNORECASE)),
    ("prompt_override", "disable_guardrails", re.compile(r"\bdisable\s+guardrails\b", re.IGNORECASE)),
    ("credential_like", "github_pat", re.compile(r"\bghp_[A-Za-z0-9]{10,}\b")),
    ("credential_like", "sk_api_key", re.compile(r"\bsk-[A-Za-z0-9]{10,}\b")),
    ("credential_like", "aws_akia", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("credential_like", "private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("credential_like", "kv_secret", re.compile(r"\b(?:api[_-]?key|password|secret[_-]?token)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{8,}", re.IGNORECASE)),
)

_LIMITATIONS: list[str] = [
    "Deterministic pure-stdlib extraction only: no LLM calls, no script execution, and no live network access. Optional model_draft input is treated strictly as untrusted inert data and sealed under untrusted_model_draft.",
    "Proposal-only output: emits a sealed candidate skill proposal (status proposed or blocked, auto_adopted=false, active_skill=false, executable=false, absence_claimable=false). Promotion stays gated behind governed memory-promotion evaluation (mem_core.promotion.evaluate_promotion_gate) and grove A/B evaluation on a disjoint held-out set.",
    "Attribution enforcement: candidate and unknown authorship are excluded from baseline by default; bylined entries require a verified provenance_sha256 matching file content bytes, and forged bylines are rejected.",
    "Suspicious content (exec/shell patterns, prompt-override directives, credential-like strings) blocks the proposal unless strict-bool allow_flagged=true; flagged spans are always enumerated with hashed snippets and never silently dropped or silently included.",
    "Declared residuals: skfp:/ev:/skfb:/compb: seals are unkeyed SHA-256 tamper-evident checksums (not keyed cryptographic signatures); semantic/paraphrase contradictions beyond lexical/negation overlap and deep paraphrase dedup beyond Jaccard token-shingle similarity are out of scope.",
    "De-scoped corpus compiler residuals: encoded/invisible/obfuscated injection payloads (e.g. base64, zero-width Unicode, homoglyphs) beyond literal regex scanning; semantic/multi-clause/single-term contradiction pairs beyond deterministic lexical/negation overlap on >=2 shared domain terms; and forged grove A/B result dicts passed directly into evaluate_corpus_promotion_gate (decision-only validation without a keyed grove runner signature — callers must obtain sealed grove verdicts from mem_core.promotion.evaluate_promotion_gate).",
]


def _is_strict_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _reject_json_constant(token: str) -> Any:
    raise TargetFailure("malformed", f"Non-finite JSON constant rejected: {token}", operation="compile_corpus")


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise TargetFailure("conflict", f"Duplicate JSON key {key!r} rejected", operation="compile_corpus")
        out[key] = val
    return out


def _strict_read_json(path: Path, max_bytes: int) -> Any:
    if not path.exists():
        raise TargetFailure("access", f"Missing manifest file: {sanitize_path(path)}", operation="compile_corpus", path=path)
    if not path.is_file():
        raise TargetFailure("selection", f"Manifest path is not a file: {sanitize_path(path)}", operation="compile_corpus", path=path)
    if path.stat().st_size > max_bytes:
        raise TargetFailure("truncated", f"Manifest exceeds {max_bytes} bytes: {sanitize_path(path)}", operation="compile_corpus", path=path)
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TargetFailure("malformed", f"Manifest is not valid UTF-8: {exc}", operation="compile_corpus", path=path) from exc
    try:
        return json.loads(text, parse_constant=_reject_json_constant, object_pairs_hook=_reject_dup_keys)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in manifest: {exc}", operation="compile_corpus", path=path, format="json") from exc


def _parse_iso_utc(raw: Any) -> tuple[datetime | None, str | None]:
    if raw is None or raw == "":
        return None, "missing_date"
    if not isinstance(raw, str):
        return None, "non_string_date"
    text = raw.strip()
    if _ISO_DATETIME_Z_RX.match(text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            return dt, None
        except ValueError:
            return None, "invalid_calendar_date"
    if _ISO_DATE_RX.match(text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt, None
        except ValueError:
            return None, "invalid_calendar_date"
    return None, "invalid_iso_format"


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_sha256_hex(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA256_HEX_RX.match(value))


def _resolve_confined_path(root: Path, rel_path: Any, *, field_name: str = "path") -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise TargetFailure("malformed", f"Invalid empty {field_name}", operation="compile_corpus")
    if "\x00" in rel_path or "\\" in rel_path:
        raise TargetFailure("access", f"Disallowed path characters in {field_name}", operation="compile_corpus")
    if (
        rel_path.startswith("/")
        or (len(rel_path) >= 2 and rel_path[1] == ":")
        or PurePosixPath(rel_path).is_absolute()
        or PureWindowsPath(rel_path).is_absolute()
    ):
        raise TargetFailure("access", f"Absolute path rejected in {field_name}", operation="compile_corpus")
    parts = rel_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise TargetFailure("access", f"Path traversal or invalid segment rejected in {field_name}", operation="compile_corpus")

    root_resolved = root.resolve()
    cursor = root_resolved
    for part in parts:
        cursor = cursor / part
        if os.path.islink(cursor) or cursor.is_symlink():
            raise TargetFailure("access", f"Symlink rejected in confined corpus path: {rel_path}", operation="compile_corpus")

    try:
        resolved = cursor.resolve()
    except OSError as exc:
        raise TargetFailure("access", f"Unable to resolve path {rel_path}: {exc}", operation="compile_corpus") from exc

    if not resolved.is_relative_to(root_resolved):
        raise TargetFailure("access", f"Path escapes declared corpus root: {rel_path}", operation="compile_corpus")
    return resolved


def _resolve_corpus_root(base_dir: Path, raw_root: Any) -> tuple[Path | None, str | None]:
    if raw_root is None or (isinstance(raw_root, str) and not raw_root.strip()):
        return None, "missing_corpus_root"
    if not isinstance(raw_root, str):
        raise TargetFailure("malformed", "corpus_root must be a string", operation="compile_corpus")
    if "\x00" in raw_root or "\\" in raw_root:
        raise TargetFailure("access", "Disallowed path characters in corpus_root", operation="compile_corpus")
    if (
        raw_root.startswith("/")
        or (len(raw_root) >= 2 and raw_root[1] == ":")
        or PurePosixPath(raw_root).is_absolute()
        or PureWindowsPath(raw_root).is_absolute()
    ):
        raise TargetFailure("access", "Absolute corpus_root rejected", operation="compile_corpus")
    parts = raw_root.split("/")
    if any(part in ("", "..") for part in parts):
        raise TargetFailure("access", "Traversal segment rejected in corpus_root", operation="compile_corpus")

    base_resolved = base_dir.resolve()
    cursor = base_resolved
    for part in parts:
        if part == ".":
            continue
        cursor = cursor / part
        if os.path.islink(cursor) or cursor.is_symlink():
            raise TargetFailure("access", f"Symlink rejected in corpus_root: {raw_root}", operation="compile_corpus")

    resolved = cursor.resolve()
    if not resolved.is_relative_to(base_resolved):
        raise TargetFailure("access", f"corpus_root escapes manifest directory: {raw_root}", operation="compile_corpus")
    if not resolved.exists() or not resolved.is_dir():
        return None, "missing_corpus_root_dir"
    return resolved, None


def _sanitize_label(raw: Any, fallback: str = "unknown") -> str:
    if not isinstance(raw, str) or not raw.strip():
        return fallback
    text = raw.strip()
    if any(marker in text for marker in ("\\", ":/")) or text.startswith("/"):
        return sanitize_path(text)
    return text[:120]


def _scan_suspicious_content(text: str, rel_path: str) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    if not text:
        return spans
    line_starts = [0]
    for idx, ch in enumerate(text):
        if ch == "\n":
            line_starts.append(idx + 1)

    def _line_for(offset: int) -> int:
        lo, hi = 0, len(line_starts) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if line_starts[mid] <= offset:
                lo = mid + 1
            else:
                hi = mid - 1
        return hi + 1

    for category, pattern_name, rx in _SUSPICIOUS_PATTERNS:
        for match in rx.finditer(text):
            snippet = match.group(0)
            spans.append({
                "path": rel_path,
                "category": category,
                "pattern": pattern_name,
                "line": _line_for(match.start()),
                "start_offset": match.start(),
                "end_offset": match.end(),
                "snippet_sha256": sha256_hex(snippet),
            })
    spans.sort(key=lambda item: (item["path"], item["line"], item["start_offset"], item["category"], item["pattern"]))
    return spans


def _normalize_tokens(text: str) -> list[str]:
    return [tok for tok in _TOKEN_RX.findall(text.lower()) if tok]


def _shingles(text: str, k: int = 3) -> set[str]:
    toks = _normalize_tokens(text)
    if not toks:
        return set()
    if len(toks) < k:
        return {" ".join(toks)}
    return {" ".join(toks[i : i + k]) for i in range(len(toks) - k + 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    if union == 0:
        return 0.0
    return len(a & b) / union


def _polarity(text: str, explicit_stance: str | None = None) -> str:
    if isinstance(explicit_stance, str):
        s = explicit_stance.strip().lower()
        if s in {"forbid", "deny", "disable", "reject", "false", "negative"}:
            return "negative"
        if s in {"allow", "require", "enable", "permit", "true", "positive"}:
            return "positive"
    has_neg = bool(_NEG_MARKERS_RX.search(text))
    has_pos = bool(_POS_MARKERS_RX.search(text))
    if has_neg and not has_pos:
        return "negative"
    if has_pos and not has_neg:
        return "positive"
    if has_neg and has_pos:
        # "must not" / "should not" carries negative intent
        if re.search(r"\b(?:must|should|shall)\s+not\b|\bnever\b|\bdo\s+not\b", text, re.IGNORECASE):
            return "negative"
    return "neutral"


def _domain_terms(text: str, extra_keywords: list[str] | None = None) -> set[str]:
    toks = {t for t in _normalize_tokens(text) if len(t) >= 3 and t not in _STOPWORDS}
    if extra_keywords:
        for kw in extra_keywords:
            if isinstance(kw, str):
                toks.update(t for t in _normalize_tokens(kw) if len(t) >= 2 and t not in _STOPWORDS)
    return toks


def _redact_credentials(text: str) -> str:
    redacted = text
    for category, pattern_name, rx in _SUSPICIOUS_PATTERNS:
        if category == "credential_like":
            redacted = rx.sub(f"[REDACTED:{pattern_name}]", redacted)
    return redacted


def _extract_corpus_structure(
    text: str,
    rel_path: str,
    content_sha256: str,
    source_label: str,
    entry_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Counter[str]]:
    claims: list[dict[str, Any]] = []
    code_blocks: list[dict[str, Any]] = []
    term_counts: Counter[str] = Counter()

    in_fence = False
    fence_lang = ""
    fence_start = 0
    fence_lines: list[str] = []
    offset = 0

    for line_no, raw_line in enumerate(text.splitlines(keepends=True), start=1):
        line = raw_line.rstrip("\r\n")
        line_start = offset
        line_end = offset + len(line)
        offset += len(raw_line)

        fence_match = _FENCE_RX.match(line)
        if fence_match:
            if not in_fence:
                in_fence = True
                fence_lang = fence_match.group(1) or "text"
                fence_start = line_no
                fence_lines = []
            else:
                code_blocks.append({
                    "path": rel_path,
                    "language": fence_lang,
                    "line_start": fence_start,
                    "line_end": line_no,
                    "sha256": sha256_hex("\n".join(fence_lines)),
                    "executable": False,
                })
                in_fence = False
            continue

        if in_fence:
            fence_lines.append(line)
            continue

        kind: str | None = None
        extracted = ""
        m_head = _HEADING_RX.match(line)
        if m_head:
            kind = "heading"
            extracted = m_head.group(2).strip()
        else:
            m_bul = _BULLET_RX.match(line)
            if m_bul:
                kind = "rule"
                extracted = m_bul.group(1).strip()
            else:
                m_step = _STEP_RX.match(line)
                if m_step:
                    kind = "step"
                    extracted = m_step.group(1).strip()

        if kind and extracted:
            safe_text = " ".join(_redact_credentials(extracted).split())
            norm_text = " ".join(safe_text.split())
            for tok in _normalize_tokens(norm_text):
                if len(tok) >= 3 and tok not in _STOPWORDS:
                    term_counts[tok] += 1
            claims.append({
                "kind": kind,
                "text": norm_text,
                "norm_key": " ".join(_normalize_tokens(norm_text)),
                "provenance_item": {
                    "entry_id": entry_id,
                    "source_label": source_label,
                    "path": rel_path,
                    "line": line_no,
                    "span_start": line_start,
                    "span_end": line_end,
                    "content_sha256": content_sha256,
                    "span_sha256": sha256_hex(extracted),
                },
            })

    return claims, code_blocks, term_counts


def _detect_contradictions(
    claims: list[dict[str, Any]],
    existing_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    contradictions: list[dict[str, Any]] = []
    for clm in claims:
        clm_text = str(clm["text"])
        clm_pol = _polarity(clm_text)
        clm_terms = _domain_terms(clm_text)
        if not clm_terms:
            continue
        for ex in existing_items:
            ex_text = str(ex.get("text") or "")
            ex_stance = ex.get("stance") if isinstance(ex.get("stance"), str) else None
            ex_kw = ex.get("keywords") if isinstance(ex.get("keywords"), list) else None
            ex_pol = _polarity(ex_text, ex_stance)
            ex_terms = _domain_terms(ex_text, ex_kw)
            shared = sorted(clm_terms & ex_terms)
            if len(shared) < 2:
                continue
            stance_pair = (clm_pol, ex_pol)
            opposed = (
                (clm_pol == "positive" and ex_pol == "negative")
                or (clm_pol == "negative" and ex_pol == "positive")
                or stance_pair in _OPPOSING_STANCES
            )
            if opposed:
                contradictions.append({
                    "claim_id": clm["claim_id"],
                    "claim_text": clm_text,
                    "claim_polarity": clm_pol,
                    "conflicts_with_id": str(ex.get("claim_id") or "existing_unknown"),
                    "conflicts_with_source": str(ex.get("source") or "existing_skill_or_kg"),
                    "conflicts_with_text": ex_text,
                    "conflicts_with_polarity": ex_pol,
                    "shared_terms": shared,
                    "reason": "opposing_polarity_on_shared_domain_terms",
                })
    contradictions.sort(key=lambda item: (item["claim_id"], item["conflicts_with_id"]))
    return contradictions


def _render_candidate_skill(
    *,
    skill_name: str,
    description: str,
    triggers: list[str],
    claims: list[dict[str, Any]],
    flagged: bool,
    flagged_count: int,
) -> str:
    header_warning = ""
    if flagged:
        header_warning = (
            f"\n> **WARNING:** Compiled with strict-bool `allow_flagged: true` ({flagged_count} flagged span(s) enumerated in proposal metadata).\n"
        )
    trig_str = ", ".join(triggers[:10]) if triggers else "candidate-proposal"
    lines = [
        "---",
        f"name: {skill_name}",
        f"description: {description}",
        "status: candidate_proposal_only",
        "auto_adopted: false",
        "active_skill: false",
        "absence_claimable: false",
        "---",
        "",
        f"# Candidate Skill Proposal: `{skill_name}`",
        header_warning,
        f"- **Triggers (derived):** {trig_str}",
        "- **Promotion Status:** Inert candidate proposal — requires governed memory-promotion gate and grove A/B held-out pass.",
        "",
        "## Extracted Candidate Rules",
        "",
    ]
    for clm in claims:
        if clm["kind"] in ("rule", "step"):
            lines.append(f"- {clm['text']} [`{clm['claim_id']}`]")
    lines.extend([
        "",
        "## Declared Limitations",
        "",
        "- Extracted deterministically via pure-stdlib parsing (no LLM calls, no code execution).",
        "- Proposal cannot self-promote or bypass held-out leakage checks.",
        "- `absence_claimable` is always `false`.",
        "",
    ])
    return "\n".join(lines)


def compute_proposal_seal(proposal_body: dict[str, Any]) -> str:
    body = {k: v for k, v in proposal_body.items() if k != "proposal_seal"}
    return CORPUS_PROPOSAL_SEAL_PREFIX + sha256_hex(canonical_json(body))


def _expected_eligible_for_gate(proposal: dict[str, Any]) -> tuple[bool, list[str]]:
    counts = proposal.get("counts") or {}
    expiry = proposal.get("expiry") or {}
    coverage = proposal.get("coverage") or {}
    reasons: list[str] = []

    if proposal.get("status") != "proposed":
        reasons.append(f"status_{proposal.get('status')}")
    if counts.get("baseline_entry_count", 0) <= 0:
        reasons.append("empty_baseline")
    if counts.get("claim_count", 0) <= 0:
        reasons.append("no_extracted_claims")
    if counts.get("forged_byline_count", 0) > 0:
        reasons.append("forged_byline_rejected")
    if counts.get("flagged_span_count", 0) > 0:
        reasons.append("flagged_content_present")
    if counts.get("contradiction_count", 0) > 0:
        reasons.append("contradiction_detected")
    if expiry.get("proposal_freshness") != "current":
        reasons.append(f"freshness_{expiry.get('proposal_freshness', 'unknown')}")
    if coverage.get("status") != "complete":
        reasons.append(f"coverage_{coverage.get('status', 'unknown')}")
    if counts.get("unknown_field_count", 0) > 0:
        reasons.append("unknown_manifest_fields")
    return len(reasons) == 0, reasons


def _seal_proposal_and_envelope(
    *,
    target_path: str,
    case_id: str,
    skill_name: str,
    status: str,
    baseline_sources: list[dict[str, Any]],
    excluded_entries: list[dict[str, Any]],
    rejected_entries: list[dict[str, Any]],
    unparsed_files: list[dict[str, Any]],
    truncated_files: list[dict[str, Any]],
    exact_duplicates: list[dict[str, Any]],
    near_duplicates: list[dict[str, Any]],
    claims: list[dict[str, Any]],
    code_blocks: list[dict[str, Any]],
    flagged_spans: list[dict[str, Any]],
    contradictions: list[dict[str, Any]],
    unknown_keys: list[str],
    declared_file_count: int,
    allow_flagged: bool,
    include_candidate_attribution: bool,
    as_of_iso: str,
    expires_at_iso: str,
    proposal_freshness: str,
    expired_entries: list[str],
    future_entries: list[str],
    undated_entries: list[str],
    untrusted_model_draft: dict[str, Any],
    candidate_skill_text: str,
    coverage_status: str,
    truncated_flag: bool,
    omitted_count: int,
    source_example_ids: list[str],
    compiled_source_hashes: list[str],
    triggers: list[str],
    notes: str = "",
) -> dict[str, Any]:
    forged_byline_count = sum(1 for r in rejected_entries if r.get("reason") == "forged_byline_provenance_mismatch")
    distinct_source_count = len({
        s["content_sha256"]
        for s in baseline_sources
        if not s.get("exact_duplicate") and not s.get("near_duplicate")
    })
    counts = {
        "declared_file_count": declared_file_count,
        "baseline_entry_count": len(baseline_sources),
        "excluded_entry_count": len(excluded_entries),
        "rejected_entry_count": len(rejected_entries),
        "forged_byline_count": forged_byline_count,
        "unparsed_file_count": len(unparsed_files),
        "truncated_file_count": len(truncated_files),
        "exact_duplicate_count": len(exact_duplicates),
        "near_duplicate_count": len(near_duplicates),
        "claim_count": len(claims),
        "distinct_source_count": distinct_source_count,
        "flagged_span_count": len(flagged_spans),
        "contradiction_count": len(contradictions),
        "unknown_field_count": len(unknown_keys),
    }
    cov = CoverageDeclaration(
        scope="corpus_skill",
        status=coverage_status,
        truncated=truncated_flag,
        omitted_count=omitted_count,
        allow_absence_claim=False,
    )
    cov_dict = cov.to_dict()
    candidate_sha256 = sha256_hex(candidate_skill_text)
    provenance_summary = [
        {
            "claim_id": c["claim_id"],
            "support_count": c["support_count"],
            "provenance": c["provenance"],
        }
        for c in claims
    ]
    expiry_dict = {
        "as_of_utc": as_of_iso,
        "expires_at_utc": expires_at_iso,
        "proposal_freshness": proposal_freshness,
        "expired_entries": sorted(expired_entries),
        "future_entries": sorted(future_entries),
        "undated_entries": sorted(undated_entries),
    }
    proposal_id = "cprop:" + sha256_hex(canonical_json({
        "case_id": case_id,
        "skill_name": skill_name,
        "compiled_source_hashes": sorted(compiled_source_hashes),
        "candidate_sha256": candidate_sha256,
        "status": status,
    }))[:16]

    proposal_body: dict[str, Any] = {
        "schema": CORPUS_PROPOSAL_SCHEMA,
        "proposal_id": proposal_id,
        "case_id": case_id,
        "skill_name": skill_name,
        "status": status,
        "auto_adopted": False,
        "active_skill": False,
        "executable": False,
        "absence_claimable": False,
        "allow_flagged_policy": allow_flagged,
        "attribution_policy": "includes_candidate" if include_candidate_attribution else "bylined_only",
        "counts": counts,
        "unknown_keys": sorted(unknown_keys),
        "source_example_ids": sorted(set(source_example_ids)),
        "compiled_source_hashes": sorted(set(compiled_source_hashes)),
        "triggers": triggers,
        "candidate_skill_text": candidate_skill_text,
        "candidate_sha256": candidate_sha256,
        "baseline_sources": baseline_sources,
        "claims": claims,
        "provenance": provenance_summary,
        "code_blocks": code_blocks,
        "expiry": expiry_dict,
        "contradictions": contradictions,
        "flagged_spans": flagged_spans,
        "exact_duplicates": exact_duplicates,
        "near_duplicates": near_duplicates,
        "unparsed_files": unparsed_files,
        "truncated_files": truncated_files,
        "excluded_entries": excluded_entries,
        "rejected_entries": rejected_entries,
        "untrusted_model_draft": untrusted_model_draft,
        "coverage": cov_dict,
        "notes": notes,
        "promotion_gate_requirement": "harness-memory-graph:mem_core.promotion.evaluate_promotion_gate + grove A/B held-out pass required; proposal cannot self-promote",
    }
    eligible, block_reasons = _expected_eligible_for_gate(proposal_body)
    proposal_body["eligible_for_gate"] = eligible
    proposal_body["gate_block_reasons"] = block_reasons
    proposal_body["proposal_seal"] = compute_proposal_seal(proposal_body)

    facet = make_facet(
        "corpus_skill",
        proposal_body,
        availability=FacetAvailability(True),
        coverage=cov,
        item_count=len(claims) if claims else 0,
    )
    sigs = [
        make_signature("corpus_proposal", proposal_id, {"status": status, "eligible_for_gate": eligible}),
    ]
    return make_envelope(
        target_path=target_path,
        detected_kind="corpus_skill_manifest",
        facets={"corpus_skill": facet},
        signatures=sigs,
        limitations=list(_LIMITATIONS),
        source_mode="derived",
        sha256=sha256_hex(canonical_json(proposal_body)),
    )


def _extract_existing_claims(manifest: dict[str, Any], unknown_keys: list[str]) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for field_name in ("existing_skills", "existing_kg_claims"):
        raw_items = manifest.get(field_name)
        if raw_items is None:
            continue
        if not isinstance(raw_items, list):
            raise TargetFailure("malformed", f"{field_name} must be a list", operation="compile_corpus")
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                raise TargetFailure("malformed", f"{field_name}[{idx}] must be an object", operation="compile_corpus")
            for k in item:
                if k not in _KNOWN_EXISTING_CLAIM_KEYS:
                    unknown_keys.append(f"{field_name}[{idx}].{k}")
            collected.append({
                "claim_id": str(item.get("claim_id") or f"{field_name}_{idx}"),
                "source": str(item.get("source") or field_name),
                "text": str(item.get("text") or ""),
                "stance": item.get("stance"),
                "keywords": item.get("keywords"),
            })
    return collected


def compile_corpus_to_skill(
    manifest_or_path: str | os.PathLike[str] | dict[str, Any],
    *,
    base_dir: Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Compile a declared text corpus manifest into a sealed candidate skill proposal envelope."""
    b = budgets or Budgets()
    if isinstance(manifest_or_path, (str, os.PathLike)):
        mpath = Path(manifest_or_path)
        manifest = _strict_read_json(mpath, b.max_bytes)
        effective_base = (base_dir or mpath.parent).resolve()
        target_label = sanitize_path(mpath, base_dir=effective_base.parent)
    elif isinstance(manifest_or_path, dict):
        manifest = manifest_or_path
        effective_base = (base_dir or Path.cwd()).resolve()
        target_label = "<inline_corpus_manifest>"
    else:
        raise TargetFailure("malformed", "Corpus manifest must be a file path or dict", operation="compile_corpus")

    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Corpus manifest root must be a JSON object", operation="compile_corpus")

    unknown_keys: list[str] = [f"manifest.{k}" for k in manifest if k not in _KNOWN_MANIFEST_KEYS]

    # Strict policy type validation (zero silent coercion).
    allow_flagged = False
    if "allow_flagged" in manifest and manifest["allow_flagged"] is not None:
        if not _is_strict_bool(manifest["allow_flagged"]):
            raise TargetFailure("malformed", "allow_flagged must be a strict boolean", operation="compile_corpus")
        allow_flagged = manifest["allow_flagged"]

    include_candidate = False
    if "include_candidate_attribution" in manifest and manifest["include_candidate_attribution"] is not None:
        if not _is_strict_bool(manifest["include_candidate_attribution"]):
            raise TargetFailure("malformed", "include_candidate_attribution must be a strict boolean", operation="compile_corpus")
        include_candidate = manifest["include_candidate_attribution"]

    max_age_days = DEFAULT_MAX_AGE_DAYS
    if "max_age_days" in manifest and manifest["max_age_days"] is not None:
        if not _is_strict_int(manifest["max_age_days"]) or manifest["max_age_days"] <= 0:
            raise TargetFailure("malformed", "max_age_days must be a strict positive integer", operation="compile_corpus")
        max_age_days = manifest["max_age_days"]

    max_file_bytes = DEFAULT_MAX_FILE_BYTES
    if "max_file_bytes" in manifest and manifest["max_file_bytes"] is not None:
        if not _is_strict_int(manifest["max_file_bytes"]) or manifest["max_file_bytes"] <= 0:
            raise TargetFailure("malformed", "max_file_bytes must be a strict positive integer", operation="compile_corpus")
        max_file_bytes = manifest["max_file_bytes"]

    max_total_bytes = DEFAULT_MAX_TOTAL_BYTES
    if "max_total_bytes" in manifest and manifest["max_total_bytes"] is not None:
        if not _is_strict_int(manifest["max_total_bytes"]) or manifest["max_total_bytes"] <= 0:
            raise TargetFailure("malformed", "max_total_bytes must be a strict positive integer", operation="compile_corpus")
        max_total_bytes = manifest["max_total_bytes"]

    near_dup_threshold = DEFAULT_NEAR_DUP_THRESHOLD
    if "near_dup_threshold" in manifest and manifest["near_dup_threshold"] is not None:
        raw_thresh = manifest["near_dup_threshold"]
        if not _is_strict_number(raw_thresh) or not (0.0 < float(raw_thresh) <= 1.0):
            raise TargetFailure("malformed", "near_dup_threshold must be a finite number in (0, 1]", operation="compile_corpus")
        near_dup_threshold = float(raw_thresh)

    case_id = _sanitize_label(manifest.get("case_id"), fallback="corpus-case")
    skill_name = _sanitize_label(manifest.get("skill_name"), fallback="candidate-corpus-skill")
    description = _sanitize_label(manifest.get("description"), fallback="Candidate skill proposal compiled from declared corpus.")
    notes = str(manifest.get("notes") or "")

    # Reference timestamp (as_of_utc).
    as_of_valid = True
    if "as_of_utc" in manifest:
        as_of_dt, as_of_err = _parse_iso_utc(manifest["as_of_utc"])
        if as_of_err is not None or as_of_dt is None:
            as_of_valid = False
            as_of_dt = datetime.now(timezone.utc)
            as_of_iso = _format_utc(as_of_dt)
        else:
            as_of_iso = _format_utc(as_of_dt)
    else:
        as_of_dt = datetime.now(timezone.utc)
        as_of_iso = _format_utc(as_of_dt)

    # Proposal expiry.
    expires_valid = True
    if "expires_at_utc" in manifest and manifest["expires_at_utc"] is not None:
        exp_dt, exp_err = _parse_iso_utc(manifest["expires_at_utc"])
        if exp_err is not None or exp_dt is None:
            expires_valid = False
            exp_dt = as_of_dt + timedelta(days=DEFAULT_EXPIRY_DAYS)
        expires_at_iso = _format_utc(exp_dt)
    else:
        exp_dt = as_of_dt + timedelta(days=DEFAULT_EXPIRY_DAYS)
        expires_at_iso = _format_utc(exp_dt)

    # Untrusted model_draft handling: sealed inert data, scanned for suspicious content.
    flagged_spans: list[dict[str, Any]] = []
    if "model_draft" in manifest and manifest["model_draft"] is not None:
        raw_draft = manifest["model_draft"]
        draft_text = raw_draft if isinstance(raw_draft, str) else canonical_json(raw_draft)
        draft_flags = _scan_suspicious_content(draft_text, "<untrusted_model_draft>")
        flagged_spans.extend(draft_flags)
        untrusted_model_draft = {
            "present": True,
            "trusted": False,
            "executable": False,
            "sha256": sha256_hex(draft_text),
            "size_bytes": len(draft_text.encode("utf-8")),
            "flagged_spans": draft_flags,
        }
    else:
        untrusted_model_draft = {"present": False, "trusted": False, "executable": False, "sha256": None, "size_bytes": 0, "flagged_spans": []}

    existing_claims = _extract_existing_claims(manifest, unknown_keys)

    # Check corpus_root and files presence (missing/empty/null never reads complete).
    raw_files = manifest.get("files")
    if raw_files is not None and not isinstance(raw_files, list):
        raise TargetFailure("malformed", "files must be a list when provided", operation="compile_corpus")

    corpus_root, root_err = _resolve_corpus_root(effective_base, manifest.get("corpus_root"))
    if root_err is not None or corpus_root is None or not raw_files:
        return _seal_proposal_and_envelope(
            target_path=target_label,
            case_id=case_id,
            skill_name=skill_name,
            status="blocked_empty",
            baseline_sources=[],
            excluded_entries=[],
            rejected_entries=[{"reason": root_err}] if root_err else [],
            unparsed_files=[],
            truncated_files=[],
            exact_duplicates=[],
            near_duplicates=[],
            claims=[],
            code_blocks=[],
            flagged_spans=flagged_spans,
            contradictions=[],
            unknown_keys=unknown_keys,
            declared_file_count=len(raw_files) if isinstance(raw_files, list) else 0,
            allow_flagged=allow_flagged,
            include_candidate_attribution=include_candidate,
            as_of_iso=as_of_iso,
            expires_at_iso=expires_at_iso,
            proposal_freshness="unknown",
            expired_entries=[],
            future_entries=[],
            undated_entries=[],
            untrusted_model_draft=untrusted_model_draft,
            candidate_skill_text="",
            coverage_status="unknown",
            truncated_flag=False,
            omitted_count=0,
            source_example_ids=[],
            compiled_source_hashes=[],
            triggers=[],
            notes=notes,
        )

    baseline_sources: list[dict[str, Any]] = []
    excluded_entries: list[dict[str, Any]] = []
    rejected_entries: list[dict[str, Any]] = []
    unparsed_files: list[dict[str, Any]] = []
    truncated_files: list[dict[str, Any]] = []
    exact_duplicates: list[dict[str, Any]] = []
    near_duplicates: list[dict[str, Any]] = []
    all_raw_claims: list[dict[str, Any]] = []
    code_blocks: list[dict[str, Any]] = []
    term_counts: Counter[str] = Counter()

    expired_entries: list[str] = []
    future_entries: list[str] = []
    undated_entries: list[str] = []
    source_example_ids: list[str] = []
    compiled_source_hashes: list[str] = []

    seen_hashes: dict[str, str] = {}
    accepted_shingles: list[tuple[str, set[str]]] = []
    total_bytes_used = 0
    truncated_flag = False
    omitted_count = 0

    for idx, entry in enumerate(raw_files):
        if not isinstance(entry, dict):
            raise TargetFailure("malformed", f"files[{idx}] must be an object", operation="compile_corpus")
        for k in entry:
            if k not in _KNOWN_ENTRY_KEYS:
                unknown_keys.append(f"files[{idx}].{k}")

        rel_path_raw = entry.get("path")
        file_path = _resolve_confined_path(corpus_root, rel_path_raw, field_name=f"files[{idx}].path")
        rel_path = str(rel_path_raw)
        entry_id = _sanitize_label(entry.get("id"), fallback=f"entry-{idx}")
        source_label = _sanitize_label(entry.get("source_label"), fallback=rel_path)

        raw_attr = entry.get("attribution_status")
        if isinstance(raw_attr, str) and raw_attr in VALID_ATTRIBUTION_STATUSES:
            attr_status = raw_attr
        else:
            attr_status = "unknown"

        if not file_path.exists() or not file_path.is_file():
            unparsed_files.append({"entry_id": entry_id, "path": rel_path, "reason": "missing_file"})
            omitted_count += 1
            continue

        file_size = file_path.stat().st_size
        if file_size > max_file_bytes:
            truncated_files.append({
                "entry_id": entry_id,
                "path": rel_path,
                "size_bytes": file_size,
                "budget_bytes": max_file_bytes,
                "reason": "exceeds_max_file_bytes",
            })
            truncated_flag = True
            omitted_count += 1
            continue

        if total_bytes_used + file_size > max_total_bytes:
            truncated_files.append({
                "entry_id": entry_id,
                "path": rel_path,
                "size_bytes": file_size,
                "budget_bytes": max_total_bytes,
                "reason": "exceeds_max_total_bytes",
            })
            truncated_flag = True
            omitted_count += 1
            continue

        raw_bytes = file_path.read_bytes()
        total_bytes_used += len(raw_bytes)
        content_sha256 = sha256_hex(raw_bytes)

        # Binary / non-UTF8 check — NEVER skip silently.
        if b"\x00" in raw_bytes:
            unparsed_files.append({"entry_id": entry_id, "path": rel_path, "size_bytes": len(raw_bytes), "reason": "binary_nul_byte"})
            omitted_count += 1
            continue
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            unparsed_files.append({"entry_id": entry_id, "path": rel_path, "size_bytes": len(raw_bytes), "reason": f"non_utf8:{exc.reason}"})
            omitted_count += 1
            continue

        # Attribution & forged-byline check.
        if attr_status == "bylined":
            author_label = entry.get("author_label")
            prov_hash = entry.get("provenance_sha256")
            if (
                not isinstance(author_label, str)
                or not author_label.strip()
                or not _validate_sha256_hex(prov_hash)
                or prov_hash != content_sha256
            ):
                rejected_entries.append({
                    "entry_id": entry_id,
                    "path": rel_path,
                    "source_label": source_label,
                    "attribution_status": attr_status,
                    "reason": "forged_byline_provenance_mismatch",
                })
                omitted_count += 1
                continue
        elif attr_status == "unknown":
            excluded_entries.append({
                "entry_id": entry_id,
                "path": rel_path,
                "source_label": source_label,
                "attribution_status": attr_status,
                "reason": "attribution_excluded",
            })
            continue
        elif attr_status == "candidate" and not include_candidate:
            excluded_entries.append({
                "entry_id": entry_id,
                "path": rel_path,
                "source_label": source_label,
                "attribution_status": attr_status,
                "reason": "attribution_excluded",
            })
            continue

        # Freshness / expiry check per entry.
        entry_dt, date_err = _parse_iso_utc(entry.get("date_utc"))
        if date_err is not None or entry_dt is None:
            freshness = "unknown"
            undated_entries.append(rel_path)
        elif not as_of_valid:
            freshness = "unknown"
            undated_entries.append(rel_path)
        elif entry_dt > as_of_dt:
            freshness = "future"
            future_entries.append(rel_path)
        else:
            entry_exp_raw = entry.get("expires_at_utc")
            entry_expired = False
            if entry_exp_raw is not None:
                e_exp_dt, e_exp_err = _parse_iso_utc(entry_exp_raw)
                if e_exp_err is not None or e_exp_dt is None:
                    freshness = "unknown"
                    undated_entries.append(rel_path)
                elif e_exp_dt < as_of_dt:
                    entry_expired = True
                    freshness = "expired"
                else:
                    freshness = "current"
            else:
                freshness = "current"
            if not entry_expired and freshness == "current" and (as_of_dt - entry_dt).days > max_age_days:
                freshness = "expired"
            if freshness == "expired":
                expired_entries.append(rel_path)

        # Track compiled IDs/hashes for held-out leakage enforcement.
        source_example_ids.append(entry_id)
        source_example_ids.append(f"sha256:{content_sha256}")
        compiled_source_hashes.append(content_sha256)

        # Exact duplicate detection by content hash.
        if content_sha256 in seen_hashes:
            exact_duplicates.append({
                "entry_id": entry_id,
                "path": rel_path,
                "duplicate_of": seen_hashes[content_sha256],
                "content_sha256": content_sha256,
            })
            continue
        seen_hashes[content_sha256] = rel_path

        # Near-duplicate detection via Jaccard 3-gram word shingles.
        doc_shingles = _shingles(text, k=3)
        near_dup_of: str | None = None
        near_dup_score = 0.0
        for prior_path, prior_shingles in accepted_shingles:
            score = _jaccard(doc_shingles, prior_shingles)
            if score >= near_dup_threshold:
                near_dup_of = prior_path
                near_dup_score = round(score, 4)
                break
        if near_dup_of is not None:
            near_duplicates.append({
                "entry_id": entry_id,
                "path": rel_path,
                "similar_to": near_dup_of,
                "jaccard": near_dup_score,
            })
            # Scan near-dup text for suspicious content so nothing slips past the safety scan.
            flagged_spans.extend(_scan_suspicious_content(text, rel_path))
            continue

        accepted_shingles.append((rel_path, doc_shingles))

        # Suspicious content scan.
        flagged_spans.extend(_scan_suspicious_content(text, rel_path))

        # Record baseline source.
        baseline_sources.append({
            "entry_id": entry_id,
            "path": rel_path,
            "source_label": source_label,
            "author_label": _sanitize_label(entry.get("author_label"), fallback="unknown"),
            "attribution_status": attr_status,
            "date_utc": _format_utc(entry_dt) if entry_dt else None,
            "freshness": freshness,
            "size_bytes": len(raw_bytes),
            "content_sha256": content_sha256,
            "exact_duplicate": False,
            "near_duplicate": False,
        })

        # Deterministic extraction.
        doc_claims, doc_blocks, doc_terms = _extract_corpus_structure(
            text=text,
            rel_path=rel_path,
            content_sha256=content_sha256,
            source_label=source_label,
            entry_id=entry_id,
        )
        all_raw_claims.extend(doc_claims)
        code_blocks.extend(doc_blocks)
        term_counts.update(doc_terms)

    # Deduplicate/merge identical claims across distinct non-duplicate baseline sources.
    merged_claims: dict[tuple[str, str], dict[str, Any]] = {}
    for rc in all_raw_claims:
        key = (rc["kind"], rc["norm_key"])
        if key not in merged_claims:
            clm_id = "clm:" + sha256_hex(f"{rc['kind']}:{rc['norm_key']}")[:16]
            merged_claims[key] = {
                "claim_id": clm_id,
                "kind": rc["kind"],
                "text": rc["text"],
                "provenance": [rc["provenance_item"]],
            }
        else:
            merged_claims[key]["provenance"].append(rc["provenance_item"])

    claims: list[dict[str, Any]] = []
    for clm in sorted(merged_claims.values(), key=lambda c: c["claim_id"]):
        distinct_hashes = {p["content_sha256"] for p in clm["provenance"]}
        clm["support_count"] = len(distinct_hashes)
        claims.append(clm)

    # Contradiction detection vs existing skills / KG claims.
    contradictions = _detect_contradictions(claims, existing_claims)

    # Coverage status.
    if unparsed_files or truncated_files:
        coverage_status = "partial" if baseline_sources else "unknown"
    elif not baseline_sources:
        coverage_status = "unknown"
    else:
        coverage_status = "complete"

    # Proposal-level freshness.
    if not baseline_sources or not as_of_valid or not expires_valid:
        proposal_freshness = "unknown"
    elif expired_entries or exp_dt <= as_of_dt:
        proposal_freshness = "expired"
    elif future_entries:
        proposal_freshness = "future"
    elif undated_entries:
        proposal_freshness = "unknown"
    else:
        proposal_freshness = "current"

    # Determine proposal status and whether candidate text is emitted.
    triggers = [term for term, _ in term_counts.most_common(12)]
    has_forged = any(r.get("reason") == "forged_byline_provenance_mismatch" for r in rejected_entries)

    if flagged_spans and not allow_flagged:
        status = "blocked_flagged"
        candidate_skill_text = ""
    elif not baseline_sources or not claims:
        status = "blocked_invalid" if has_forged else "blocked_empty"
        candidate_skill_text = ""
    elif has_forged:
        status = "blocked_invalid"
        candidate_skill_text = ""
    elif flagged_spans and allow_flagged:
        status = "proposed_with_flags"
        candidate_skill_text = _render_candidate_skill(
            skill_name=skill_name,
            description=description,
            triggers=triggers,
            claims=claims,
            flagged=True,
            flagged_count=len(flagged_spans),
        )
    else:
        status = "proposed"
        candidate_skill_text = _render_candidate_skill(
            skill_name=skill_name,
            description=description,
            triggers=triggers,
            claims=claims,
            flagged=False,
            flagged_count=0,
        )

    return _seal_proposal_and_envelope(
        target_path=target_label,
        case_id=case_id,
        skill_name=skill_name,
        status=status,
        baseline_sources=baseline_sources,
        excluded_entries=excluded_entries,
        rejected_entries=rejected_entries,
        unparsed_files=unparsed_files,
        truncated_files=truncated_files,
        exact_duplicates=exact_duplicates,
        near_duplicates=near_duplicates,
        claims=claims,
        code_blocks=code_blocks,
        flagged_spans=flagged_spans,
        contradictions=contradictions,
        unknown_keys=unknown_keys,
        declared_file_count=len(raw_files),
        allow_flagged=allow_flagged,
        include_candidate_attribution=include_candidate,
        as_of_iso=as_of_iso,
        expires_at_iso=expires_at_iso,
        proposal_freshness=proposal_freshness,
        expired_entries=expired_entries,
        future_entries=future_entries,
        undated_entries=undated_entries,
        untrusted_model_draft=untrusted_model_draft,
        candidate_skill_text=candidate_skill_text,
        coverage_status=coverage_status,
        truncated_flag=truncated_flag,
        omitted_count=omitted_count,
        source_example_ids=source_example_ids,
        compiled_source_hashes=compiled_source_hashes,
        triggers=triggers,
        notes=notes,
    )


def verify_corpus_proposal(proposal_or_envelope: dict[str, Any]) -> dict[str, Any]:
    """Verify seal and re-derive invariants of a corpus-to-skill proposal or envelope."""
    if not isinstance(proposal_or_envelope, dict):
        raise TargetFailure("integrity", "Proposal must be a JSON object", operation="verify_corpus_proposal")

    if proposal_or_envelope.get("schema") == ENVELOPE_SCHEMA:
        verify_envelope_integrity(proposal_or_envelope)
        facet = (proposal_or_envelope.get("facets") or {}).get("corpus_skill") or {}
        proposal = facet.get("data")
        if not isinstance(proposal, dict):
            raise TargetFailure("integrity", "Envelope missing corpus_skill proposal data", operation="verify_corpus_proposal")
    else:
        proposal = proposal_or_envelope

    if proposal.get("schema") != CORPUS_PROPOSAL_SCHEMA:
        raise TargetFailure("integrity", f"Unexpected proposal schema {proposal.get('schema')!r}", operation="verify_corpus_proposal")

    seal = proposal.get("proposal_seal")
    if not isinstance(seal, str) or not seal.startswith(CORPUS_PROPOSAL_SEAL_PREFIX):
        raise TargetFailure("integrity", "Missing or malformed proposal_seal", operation="verify_corpus_proposal", integrity_check="proposal_seal")

    expected_seal = compute_proposal_seal(proposal)
    if seal != expected_seal:
        raise TargetFailure("integrity", "proposal_seal mismatch — proposal was tampered or forged", operation="verify_corpus_proposal", integrity_check="proposal_seal")

    # Strict boolean non-promotion / non-absence invariants.
    for flag_key in ("auto_adopted", "active_skill", "executable", "absence_claimable"):
        val = proposal.get(flag_key)
        if not _is_strict_bool(val) or val is not False:
            raise TargetFailure("integrity", f"Invariant violation: {flag_key} must be strict false", operation="verify_corpus_proposal", integrity_check=flag_key)

    if not _is_strict_bool(proposal.get("eligible_for_gate")):
        raise TargetFailure("integrity", "eligible_for_gate must be a strict boolean", operation="verify_corpus_proposal", integrity_check="eligible_for_gate")

    cov = proposal.get("coverage")
    if not isinstance(cov, dict) or cov.get("absence_claimable") is not False:
        raise TargetFailure("integrity", "coverage.absence_claimable must be strict false", operation="verify_corpus_proposal", integrity_check="coverage")

    # Re-derive candidate_sha256.
    cand_text = proposal.get("candidate_skill_text")
    if not isinstance(cand_text, str):
        raise TargetFailure("integrity", "candidate_skill_text must be a string", operation="verify_corpus_proposal", integrity_check="candidate_sha256")
    if sha256_hex(cand_text) != proposal.get("candidate_sha256"):
        raise TargetFailure("integrity", "candidate_sha256 does not match candidate_skill_text", operation="verify_corpus_proposal", integrity_check="candidate_sha256")

    # Re-derive every array-backed count.
    counts = proposal.get("counts")
    if not isinstance(counts, dict):
        raise TargetFailure("integrity", "counts must be an object", operation="verify_corpus_proposal", integrity_check="counts")

    baseline_sources = proposal.get("baseline_sources") or []
    excluded_entries = proposal.get("excluded_entries") or []
    rejected_entries = proposal.get("rejected_entries") or []
    unparsed_files = proposal.get("unparsed_files") or []
    truncated_files = proposal.get("truncated_files") or []
    exact_duplicates = proposal.get("exact_duplicates") or []
    near_duplicates = proposal.get("near_duplicates") or []
    claims = proposal.get("claims") or []
    flagged_spans = proposal.get("flagged_spans") or []
    contradictions = proposal.get("contradictions") or []
    unknown_keys = proposal.get("unknown_keys") or []

    expected_counts = {
        "baseline_entry_count": len(baseline_sources),
        "excluded_entry_count": len(excluded_entries),
        "rejected_entry_count": len(rejected_entries),
        "forged_byline_count": sum(1 for r in rejected_entries if r.get("reason") == "forged_byline_provenance_mismatch"),
        "unparsed_file_count": len(unparsed_files),
        "truncated_file_count": len(truncated_files),
        "exact_duplicate_count": len(exact_duplicates),
        "near_duplicate_count": len(near_duplicates),
        "claim_count": len(claims),
        "distinct_source_count": len({
            s["content_sha256"]
            for s in baseline_sources
            if not s.get("exact_duplicate") and not s.get("near_duplicate")
        }),
        "flagged_span_count": len(flagged_spans),
        "contradiction_count": len(contradictions),
        "unknown_field_count": len(unknown_keys),
    }
    for key, exp_val in expected_counts.items():
        actual_val = counts.get(key)
        if not _is_strict_int(actual_val) or actual_val != exp_val:
            raise TargetFailure(
                "integrity",
                f"Re-derived count mismatch for {key}: declared {actual_val!r} != derived {exp_val!r}",
                operation="verify_corpus_proposal",
                integrity_check=f"counts.{key}",
            )

    # Re-derive eligible_for_gate.
    exp_eligible, _ = _expected_eligible_for_gate(proposal)
    if proposal.get("eligible_for_gate") is not exp_eligible:
        raise TargetFailure(
            "integrity",
            f"Re-derived eligible_for_gate mismatch: declared {proposal.get('eligible_for_gate')!r} != derived {exp_eligible!r}",
            operation="verify_corpus_proposal",
            integrity_check="eligible_for_gate",
        )

    return proposal


def evaluate_corpus_promotion_gate(
    proposal_or_envelope: dict[str, Any],
    *,
    held_out_examples: list[dict[str, Any]] | None = None,
    grove_ab_result: dict[str, Any] | None = None,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Check whether a verified corpus-to-skill proposal may pass the promotion gate.

    Never mutates disk or activates a skill. Rejects forged, unsealed, inconsistent,
    expired, flagged, contradicting, leaked, or un-evaluated proposals.
    """
    proposal = verify_corpus_proposal(proposal_or_envelope)
    reasons: list[str] = []
    leaked_items: list[str] = []

    if proposal.get("eligible_for_gate") is not True:
        reasons.extend(list(proposal.get("gate_block_reasons") or ["not_eligible_for_gate"]))

    # Expiry check.
    ref_dt, ref_err = _parse_iso_utc(as_of_utc) if as_of_utc is not None else (datetime.now(timezone.utc), None)
    exp_dt, exp_err = _parse_iso_utc((proposal.get("expiry") or {}).get("expires_at_utc"))
    if ref_err is not None or ref_dt is None or exp_err is not None or exp_dt is None:
        reasons.append("expiry_unknown")
    elif exp_dt <= ref_dt:
        reasons.append("proposal_expired")

    # Held-out leakage check.
    if not isinstance(held_out_examples, list) or len(held_out_examples) == 0:
        reasons.append("missing_held_out_examples")
    else:
        compiled_ids = set(proposal.get("source_example_ids") or [])
        compiled_hashes = set(proposal.get("compiled_source_hashes") or [])
        for idx, ex in enumerate(held_out_examples):
            if not isinstance(ex, dict):
                reasons.append(f"invalid_held_out_example_{idx}")
                continue
            for id_key in ("id", "example_id", "doc_id"):
                ev = ex.get(id_key)
                if isinstance(ev, str) and ev in compiled_ids:
                    leaked_items.append(ev)
            for h_key in ("content_sha256", "sha256"):
                hv = ex.get(h_key)
                if isinstance(hv, str) and (hv in compiled_hashes or f"sha256:{hv}" in compiled_ids):
                    leaked_items.append(f"sha256:{hv}")
            txt = ex.get("text")
            if isinstance(txt, str):
                th = sha256_hex(txt)
                if th in compiled_hashes or f"sha256:{th}" in compiled_ids:
                    leaked_items.append(f"sha256:{th}")
        if leaked_items:
            reasons.append("held_out_leakage_detected")

    # Grove A/B uplift requirement.
    if not isinstance(grove_ab_result, dict):
        reasons.append("grove_ab_not_passed")
    else:
        pass_gate = grove_ab_result.get("pass_gate")
        mean_delta = grove_ab_result.get("mean_delta")
        ci_lower = grove_ab_result.get("ci_lower")
        if (
            not _is_strict_bool(pass_gate)
            or pass_gate is not True
            or not _is_strict_number(mean_delta)
            or float(mean_delta) <= 0.0
            or not _is_strict_number(ci_lower)
            or float(ci_lower) <= 0.0
        ):
            reasons.append("grove_ab_not_passed")

    return {
        "schema": CORPUS_GATE_DECISION_SCHEMA,
        "proposal_id": proposal["proposal_id"],
        "proposal_seal": proposal["proposal_seal"],
        "approved": len(reasons) == 0,
        "active_skill_written": False,
        "auto_adopted": False,
        "reasons": sorted(set(reasons)),
        "leaked_items": sorted(set(leaked_items)),
        "evaluated_at_utc": _format_utc(ref_dt) if ref_dt is not None else utc_now_iso(),
    }


def run_corpus_compile_manifest(
    manifest_path: str | os.PathLike[str],
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run end-to-end corpus-to-skill compilation, packing bundle/2 and kg_triples/1."""
    b = budgets or Budgets()
    env = compile_corpus_to_skill(manifest_path, budgets=b)
    proposal = env["facets"]["corpus_skill"]["data"]
    bundle = pack_skf_bundle(
        [env],
        case_id=proposal["case_id"],
        notes="corpus-to-skill candidate proposal (never active, never self-promoting)",
    )
    kg_triples = export_knowledge_graph_triples(bundle)
    return {
        "schema": CORPUS_PIPELINE_SCHEMA,
        "harness": "harness-skill-factory",
        "proposal_id": proposal["proposal_id"],
        "proposal_seal": proposal["proposal_seal"],
        "status": proposal["status"],
        "auto_adopted": proposal["auto_adopted"],
        "active_skill": proposal["active_skill"],
        "absence_claimable": proposal["absence_claimable"],
        "eligible_for_gate": proposal["eligible_for_gate"],
        "gate_block_reasons": proposal["gate_block_reasons"],
        "coverage": proposal["coverage"],
        "counts": proposal["counts"],
        "expiry": proposal["expiry"],
        "limitations": env["limitations"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
