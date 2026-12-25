"""Pure-stdlib streaming, bounded, offline HTML metadata and text extractor (`webxtract`).

Zero LLM calls, zero third-party dependencies, zero network access, and zero script execution.
All missing fields are honestly reported as ``"unknown"`` with ``absence_claimable=False``
because static offline HTML parsing cannot observe client-rendered DOM state or external assets.
"""

from __future__ import annotations

import codecs
from dataclasses import dataclass
from datetime import date as dt_date
import hashlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
import sys
from typing import Any, BinaryIO

from .envelope import (
    CoverageDeclaration,
    FacetAvailability,
    make_envelope,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import TargetFailure, sanitize_path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "injection_shield.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.injection_shield import wrap_untrusted_output  # noqa: E402

_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?(?:\s*;|\s*$)|font-size\s*:\s*0(?:px|pt|em|rem|%)?(?:\s*;|\s*$)|clip\s*:\s*rect\(\s*0|left\s*:\s*-\d{3,}px)",
    re.IGNORECASE,
)

WEBXTRACT_SCHEMA = "lit_core.webxtract/1"
WEBXTRACT_FIELDS = ("title", "authors", "date", "clean_text")

_DEFAULT_MAX_BYTES = 2 * 1024 * 1024
_DEFAULT_CHUNK_SIZE = 65536
_DEFAULT_MAX_TAGS = 25000
_DEFAULT_MAX_DEPTH = 128
_DEFAULT_MAX_TEXT_CHARS = 200_000
_DEFAULT_MAX_AUTHORS = 25
_DEFAULT_MAX_JSON_LD_BYTES = 256 * 1024
_DEFAULT_MAX_JSON_LD_BLOCKS = 10
_DEFAULT_MAX_FIELD_CHARS = 512
_DEFAULT_MAX_WARNINGS = 50
_MAX_BINARY_NULL_RATIO = 0.01

# Raw-text executable or non-content tags whose entire subtrees are dropped.
_SKIP_RAW_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "textarea",
        "xmp",
        "noembed",
        "noframes",
    }
)
_SKIP_SUBTREE_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "iframe",
        "object",
        "embed",
        "applet",
        "svg",
        "math",
        "canvas",
        "head",
        "form",
        "select",
        "option",
        "optgroup",
        "textarea",
        "button",
        "input",
        "video",
        "audio",
        "picture",
        "source",
        "track",
        "map",
        "area",
        "nav",
        "aside",
        "footer",
        "xmp",
        "noembed",
        "noframes",
    }
)
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "li",
        "main",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)
_TITLE_META_PRIORITY: dict[str, int] = {
    "og:title": 1,
    "twitter:title": 2,
    "dc.title": 3,
    "dcterms.title": 3,
    "title": 4,
}
_AUTHOR_META_KEYS = frozenset(
    {
        "author",
        "article:author",
        "og:article:author",
        "dc.creator",
        "dcterms.creator",
        "parsely-author",
        "sailthru.author",
    }
)
_DATE_META_PRIORITY: dict[str, int] = {
    "article:published_time": 1,
    "og:article:published_time": 1,
    "datepublished": 1,
    "publishdate": 2,
    "pubdate": 2,
    "dc.date.issued": 2,
    "dcterms.issued": 2,
    "dc.date": 3,
    "dcterms.date": 3,
    "dcterms.created": 3,
    "date": 4,
    "article:modified_time": 5,
    "og:updated_time": 5,
    "last-modified": 6,
}

_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ISO_DATE_RE = re.compile(
    r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"(?:[T ](?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2})(?:\.\d+)?)?"
    r"(?P<tz>Z|[+-](?P<tz_hour>\d{2}):?(?P<tz_minute>\d{2}))?)?$"
)


def _is_valid_iso_calendar_date(raw: str) -> bool:
    """Return True only when ``raw`` is ISO-like and represents a valid calendar date/time."""
    match = _ISO_DATE_RE.match(raw)
    if not match:
        return False
    year = int(match.group("year"))
    month = int(match.group("month"))
    day = int(match.group("day"))
    try:
        dt_date(year, month, day)
    except ValueError:
        return False
    hour_s = match.group("hour")
    if hour_s is not None:
        hour = int(hour_s)
        minute = int(match.group("minute"))
        second_s = match.group("second")
        second = int(second_s) if second_s is not None else 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
            return False
    tz_hour_s = match.group("tz_hour")
    if tz_hour_s is not None:
        tz_hour = int(tz_hour_s)
        tz_minute = int(match.group("tz_minute"))
        if not (0 <= tz_hour <= 23 and 0 <= tz_minute <= 59):
            return False
    return True
_JSON_LD_TYPE_RE = re.compile(r"^application/ld\+json(?:\s*;.*)?$", re.IGNORECASE)
_JS_SCHEME_RE = re.compile(r"^\s*(?:javascript|vbscript|data)\s*:", re.IGNORECASE)
_AUTHOR_SPLIT_RE = re.compile(r"\s*(?:;|,(?!\s*(?:jr|sr|phd|md|iii|ii)\b)|\band\b)\s*", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class WebxtractBudgets:
    """Bounds governing streaming HTML ingestion and extraction."""

    max_bytes: int = _DEFAULT_MAX_BYTES
    chunk_size: int = _DEFAULT_CHUNK_SIZE
    max_tags: int = _DEFAULT_MAX_TAGS
    max_depth: int = _DEFAULT_MAX_DEPTH
    max_text_chars: int = _DEFAULT_MAX_TEXT_CHARS
    max_authors: int = _DEFAULT_MAX_AUTHORS
    max_json_ld_bytes: int = _DEFAULT_MAX_JSON_LD_BYTES
    max_json_ld_blocks: int = _DEFAULT_MAX_JSON_LD_BLOCKS
    max_field_chars: int = _DEFAULT_MAX_FIELD_CHARS
    max_warnings: int = _DEFAULT_MAX_WARNINGS

    def __post_init__(self) -> None:
        for field_name in (
            "max_bytes",
            "chunk_size",
            "max_tags",
            "max_depth",
            "max_text_chars",
            "max_authors",
            "max_json_ld_bytes",
            "max_json_ld_blocks",
            "max_field_chars",
            "max_warnings",
        ):
            val = getattr(self, field_name)
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise ValueError(f"{field_name} must be a positive int (not bool/float/NaN/Infinity)")


def _clean_inline_text(value: str, *, max_chars: int = _DEFAULT_MAX_FIELD_CHARS) -> str:
    cleaned = _CTRL_RE.sub("", value)
    cleaned = _WS_RE.sub(" ", cleaned.replace("\n", " ")).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
    return cleaned


def _clean_block_text(chunks: list[str], *, max_chars: int) -> str:
    if not chunks:
        return ""
    joined = "".join(chunks)
    joined = _CTRL_RE.sub("", joined)
    lines = [_WS_RE.sub(" ", line).strip() for line in joined.splitlines()]
    normalized = "\n".join(line for line in lines if line)
    normalized = _MULTI_NL_RE.sub("\n\n", normalized).strip()
    if len(normalized) > max_chars:
        normalized = normalized[:max_chars].rstrip()
    return normalized


def _attr_map(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in attrs:
        if not k:
            continue
        key = k.lower().strip()
        if key and key not in out:
            out[key] = v or ""
    return out


def _is_author_attr_match(attr_map: dict[str, str]) -> bool:
    rel = attr_map.get("rel", "").lower().split()
    if "author" in rel:
        return True
    itemprop = attr_map.get("itemprop", "").lower().split()
    if "author" in itemprop:
        return True
    classes = attr_map.get("class", "").lower().split()
    if any(c in {"author", "byline-author", "entry-author"} for c in classes):
        return True
    return False


def _normalize_authors(raw: str, *, max_chars: int) -> list[str]:
    text = _clean_inline_text(raw, max_chars=max_chars)
    if not text:
        return []
    # Strip leading "By " prefix only when followed by a name token
    if re.match(r"^by\s+\S", text, re.IGNORECASE):
        text = text[3:].strip()
    parts = _AUTHOR_SPLIT_RE.split(text)
    out: list[str] = []
    for part in parts:
        item = _clean_inline_text(part, max_chars=128)
        if item:
            out.append(item)
    return out or ([text] if text else [])


def _json_ld_candidates(obj: Any, *, depth: int = 0) -> list[dict[str, Any]]:
    """Collect JSON-LD object dicts iteratively up to a safe nesting depth."""
    if depth > 8:
        return []
    found: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        found.append(obj)
        graph = obj.get("@graph")
        if isinstance(graph, list):
            for item in graph[:50]:
                found.extend(_json_ld_candidates(item, depth=depth + 1))
    elif isinstance(obj, list):
        for item in obj[:50]:
            found.extend(_json_ld_candidates(item, depth=depth + 1))
    return found


def _extract_json_ld_author_names(raw_author: Any) -> list[str]:
    names: list[str] = []
    if isinstance(raw_author, str):
        names.extend(_normalize_authors(raw_author, max_chars=_DEFAULT_MAX_FIELD_CHARS))
    elif isinstance(raw_author, dict):
        name = raw_author.get("name")
        if isinstance(name, str) and name.strip():
            names.append(_clean_inline_text(name, max_chars=128))
    elif isinstance(raw_author, list):
        for entry in raw_author[:25]:
            names.extend(_extract_json_ld_author_names(entry))
    return [n for n in names if n]


class _WebxtractParser(HTMLParser):
    """Streaming, non-executing HTMLParser extracting metadata and clean text."""

    def __init__(self, budgets: WebxtractBudgets) -> None:
        super().__init__(convert_charrefs=True)
        self.budgets = budgets

        self.tag_count = 0
        self.max_depth_seen = 0
        self.truncated = False
        self.omitted_count = 0

        self._open_stack: list[str] = []
        self._skip_stack: list[str] = []
        self._hidden_depth_stack: list[int] = []
        self._article_depth = 0
        self._main_depth = 0
        self._body_depth = 0
        self._in_title_tag = False
        self._in_h1_tag = False
        self._in_json_ld = False
        self._json_ld_buf: list[str] = []
        self._json_ld_buf_len = 0
        self._json_ld_blocks_seen = 0
        self._json_ld_overflow = False

        self._author_capture_depths: list[tuple[int, str]] = []
        self._author_capture_bufs: list[list[str]] = []
        self._time_capture_depth: int | None = None
        self._time_capture_buf: list[str] = []

        self._title_tag_buf: list[str] = []
        self._h1_buf: list[str] = []

        self.title_candidates: list[tuple[int, str, str]] = []
        self.authors: list[tuple[str, str]] = []  # (name, source)
        self._author_seen_lower: set[str] = set()
        self.date_candidates: list[tuple[int, str, str]] = []

        self._article_chunks: list[str] = []
        self._article_chars = 0
        self._main_chunks: list[str] = []
        self._main_chars = 0
        self._body_chunks: list[str] = []
        self._body_chars = 0
        self._fallback_chunks: list[str] = []
        self._fallback_chars = 0

        self.declared_charset: str | None = None
        self.warnings: list[str] = []
        self._warning_set: set[str] = set()

        # Observational safety counters (never executing anything)
        self.script_tags_skipped = 0
        self.style_tags_skipped = 0
        self.iframe_tags_skipped = 0
        self.active_embed_tags_skipped = 0
        self.noscript_tags_skipped = 0
        self.template_tags_skipped = 0
        self.event_handler_attrs_ignored = 0
        self.unsafe_urls_ignored = 0
        self.meta_refresh_ignored = 0
        self.comments_ignored = 0
        self.hidden_elements_seen = 0
        self.hidden_text_char_count = 0
        self.mismatched_end_tags = 0
        self.stray_end_tags = 0
        self.json_ld_blocks_parsed = 0
        self.json_ld_blocks_invalid = 0
        self._saw_any_tag = False

    def _warn(self, msg: str) -> None:
        if msg in self._warning_set:
            return
        self._warning_set.add(msg)
        if len(self.warnings) < self.budgets.max_warnings:
            self.warnings.append(msg)
        else:
            self.omitted_count += 1

    def _record_truncated(self) -> None:
        self.truncated = True
        self.omitted_count += 1

    def _add_author(self, name: str, source: str) -> None:
        cleaned = _clean_inline_text(name, max_chars=128)
        if not cleaned:
            return
        key = cleaned.lower()
        if key in self._author_seen_lower:
            return
        if len(self.authors) >= self.budgets.max_authors:
            self._record_truncated()
            self._warn("author_limit_exceeded")
            return
        self._author_seen_lower.add(key)
        self.authors.append((cleaned, source))

    def _append_text_target(self, target: list[str], current_len: int, text: str) -> int:
        remaining = self.budgets.max_text_chars - current_len
        if remaining <= 0:
            self._record_truncated()
            self._warn("text_char_limit_exceeded")
            return current_len
        if len(text) > remaining:
            target.append(text[:remaining])
            self._record_truncated()
            self._warn("text_char_limit_exceeded")
            return self.budgets.max_text_chars
        target.append(text)
        return current_len + len(text)

    def _emit_block_break(self) -> None:
        if self._skip_stack or self._in_title_tag:
            return
        if self._article_depth > 0 and self._article_chunks and not self._article_chunks[-1].endswith("\n"):
            self._article_chars = self._append_text_target(self._article_chunks, self._article_chars, "\n")
        if self._main_depth > 0 and self._main_chunks and not self._main_chunks[-1].endswith("\n"):
            self._main_chars = self._append_text_target(self._main_chunks, self._main_chars, "\n")
        if self._body_depth > 0 and self._body_chunks and not self._body_chunks[-1].endswith("\n"):
            self._body_chars = self._append_text_target(self._body_chunks, self._body_chars, "\n")
        if self._fallback_chunks and not self._fallback_chunks[-1].endswith("\n"):
            self._fallback_chars = self._append_text_target(self._fallback_chunks, self._fallback_chars, "\n")

    def _record_attr_safety(self, attrs: list[tuple[str, str | None]]) -> None:
        for k, v in attrs:
            key = (k or "").lower().strip()
            val = v or ""
            if key.startswith("on") and len(key) > 2:
                self.event_handler_attrs_ignored += 1
            elif key in {"href", "src", "action", "formaction", "xlink:href", "data"} and _JS_SCHEME_RE.match(val):
                self.unsafe_urls_ignored += 1

    def _handle_meta(self, amap: dict[str, str]) -> None:
        charset = amap.get("charset", "").strip()
        if charset and self.declared_charset is None:
            self.declared_charset = charset.lower()

        http_equiv = amap.get("http-equiv", "").strip().lower()
        if http_equiv == "refresh":
            self.meta_refresh_ignored += 1
            self._warn("meta_refresh_ignored")
            return
        if http_equiv == "content-type" and self.declared_charset is None:
            content = amap.get("content", "")
            m = re.search(r"charset=([^\s;\"']+)", content, re.IGNORECASE)
            if m:
                self.declared_charset = m.group(1).lower()

        content = amap.get("content", "").strip()
        if not content:
            return
        key = (amap.get("property") or amap.get("name") or "").strip().lower()
        if not key:
            return
        if key in _TITLE_META_PRIORITY:
            cleaned = _clean_inline_text(content, max_chars=self.budgets.max_field_chars)
            if cleaned:
                self.title_candidates.append((_TITLE_META_PRIORITY[key], cleaned, f"meta:{key}"))
        elif key in _AUTHOR_META_KEYS:
            for author in _normalize_authors(content, max_chars=self.budgets.max_field_chars):
                self._add_author(author, f"meta:{key}")
        elif key in _DATE_META_PRIORITY:
            cleaned = _clean_inline_text(content, max_chars=64)
            if cleaned:
                self.date_candidates.append((_DATE_META_PRIORITY[key], cleaned, f"meta:{key}"))

    def _parse_json_ld_block(self) -> None:
        raw = "".join(self._json_ld_buf).strip()
        self._json_ld_buf = []
        self._json_ld_buf_len = 0
        if self._json_ld_overflow:
            self._json_ld_overflow = False
            self._warn("json_ld_size_limit_exceeded")
            return
        if not raw:
            return
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            self.json_ld_blocks_invalid += 1
            self._warn("json_ld_invalid")
            return
        self.json_ld_blocks_parsed += 1
        for obj in _json_ld_candidates(payload):
            headline = obj.get("headline") or obj.get("name")
            if isinstance(headline, str):
                cleaned = _clean_inline_text(headline, max_chars=self.budgets.max_field_chars)
                if cleaned:
                    self.title_candidates.append((2, cleaned, "json-ld:headline"))
            if "author" in obj:
                for name in _extract_json_ld_author_names(obj["author"]):
                    self._add_author(name, "json-ld:author")
            for date_key, prio in (("datePublished", 1), ("dateCreated", 2), ("dateModified", 5)):
                dv = obj.get(date_key)
                if isinstance(dv, str):
                    cleaned = _clean_inline_text(dv, max_chars=64)
                    if cleaned:
                        self.date_candidates.append((prio, cleaned, f"json-ld:{date_key}"))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._saw_any_tag = True
        self.tag_count += 1
        if self.tag_count > self.budgets.max_tags:
            self._record_truncated()
            self._warn("tag_limit_exceeded")
            return

        t = tag.lower().strip()
        if "<" in t:
            self._warn("malformed_tag_name")
            inner = t.rsplit("<", 1)[-1].strip()
            if inner in _SKIP_RAW_TAGS:
                t = inner
        self._record_attr_safety(attrs)
        amap = _attr_map(attrs)

        if t == "meta":
            # Extract metadata even inside skipped <head>
            self._handle_meta(amap)
            return

        if t in _VOID_TAGS:
            if t == "embed":
                self.active_embed_tags_skipped += 1
            elif t == "br" and not self._skip_stack:
                self._emit_block_break()
            return

        # Count skipped / executable elements regardless of nesting
        if t == "script":
            self.script_tags_skipped += 1
        elif t == "style":
            self.style_tags_skipped += 1
        elif t == "iframe":
            self.iframe_tags_skipped += 1
        elif t in {"object", "embed", "applet"}:
            self.active_embed_tags_skipped += 1
        elif t == "noscript":
            self.noscript_tags_skipped += 1
        elif t == "template":
            self.template_tags_skipped += 1

        # Inside an active raw-text skip tag (e.g. unclosed <script>), ignore nested tags
        if self._skip_stack and self._skip_stack[-1] in _SKIP_RAW_TAGS:
            return

        if len(self._open_stack) >= self.budgets.max_depth:
            self._record_truncated()
            self._warn("max_depth_exceeded")
            return

        self._open_stack.append(t)
        if len(self._open_stack) > self.max_depth_seen:
            self.max_depth_seen = len(self._open_stack)

        # JSON-LD blocks are parsed as inert JSON data (never executed)
        if t == "script" and _JSON_LD_TYPE_RE.match(amap.get("type", "").strip()):
            if self._json_ld_blocks_seen < self.budgets.max_json_ld_blocks:
                self._json_ld_blocks_seen += 1
                self._in_json_ld = True
                self._json_ld_buf = []
                self._json_ld_buf_len = 0
                self._json_ld_overflow = False
            else:
                self._record_truncated()
                self._warn("json_ld_block_limit_exceeded")

        # Capture <title> even inside <head>
        if t == "title" and not self._skip_stack_has_non_head():
            self._in_title_tag = True
            self._title_tag_buf = []

        if t in _SKIP_SUBTREE_TAGS:
            self._skip_stack.append(t)
            return

        is_hidden_el = (
            "hidden" in amap
            or amap.get("aria-hidden", "").strip().lower() == "true"
            or bool(_HIDDEN_STYLE_RE.search(amap.get("style", "")))
        )
        if is_hidden_el:
            self.hidden_elements_seen += 1
            self._hidden_depth_stack.append(len(self._open_stack))

        if t == "body":
            self._body_depth += 1
        elif t == "main":
            self._main_depth += 1
        elif t == "article":
            self._article_depth += 1

        if t in _BLOCK_TAGS:
            self._emit_block_break()

        if not self._skip_stack:
            if t == "h1" and not self._h1_buf:
                self._in_h1_tag = True
            if _is_author_attr_match(amap):
                self._author_capture_depths.append((len(self._open_stack), f"tag:{t}[author]"))
                self._author_capture_bufs.append([])
            if t == "time":
                dt = _clean_inline_text(amap.get("datetime", ""), max_chars=64)
                if dt:
                    self.date_candidates.append((2, dt, "tag:time[datetime]"))
                elif self._time_capture_depth is None:
                    self._time_capture_depth = len(self._open_stack)
                    self._time_capture_buf = []

    def _skip_stack_has_non_head(self) -> bool:
        return any(item != "head" for item in self._skip_stack)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._saw_any_tag = True
        self.tag_count += 1
        if self.tag_count > self.budgets.max_tags:
            self._record_truncated()
            self._warn("tag_limit_exceeded")
            return
        t = tag.lower().strip()
        if "<" in t:
            self._warn("malformed_tag_name")
            inner = t.rsplit("<", 1)[-1].strip()
            if inner in _SKIP_RAW_TAGS:
                t = inner
        self._record_attr_safety(attrs)
        amap = _attr_map(attrs)
        if t == "meta":
            self._handle_meta(amap)
            return
        if t == "br" and not self._skip_stack:
            self._emit_block_break()
        elif t == "script":
            self.script_tags_skipped += 1
        elif t == "style":
            self.style_tags_skipped += 1
        elif t == "iframe":
            self.iframe_tags_skipped += 1
        elif t in {"object", "embed", "applet"}:
            self.active_embed_tags_skipped += 1
        elif t == "noscript":
            self.noscript_tags_skipped += 1
        elif t == "template":
            self.template_tags_skipped += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower().strip()
        if not self._open_stack:
            self.stray_end_tags += 1
            self._warn("stray_end_tag")
            return

        if self._skip_stack and self._skip_stack[-1] in _SKIP_RAW_TAGS and t != self._skip_stack[-1]:
            return

        if t not in self._open_stack:
            self.stray_end_tags += 1
            self._warn("stray_end_tag")
            return

        if self._open_stack[-1] != t:
            self.mismatched_end_tags += 1
            self._warn("mismatched_end_tag")

        while self._open_stack:
            popped = self._open_stack.pop()
            current_depth_after_pop = len(self._open_stack)

            if self._in_json_ld and popped == "script":
                self._in_json_ld = False
                self._parse_json_ld_block()

            if self._in_title_tag and popped == "title":
                self._in_title_tag = False
                title_val = _clean_inline_text("".join(self._title_tag_buf), max_chars=self.budgets.max_field_chars)
                if title_val:
                    self.title_candidates.append((5, title_val, "tag:title"))
                self._title_tag_buf = []

            if self._in_h1_tag and popped == "h1":
                self._in_h1_tag = False
                h1_val = _clean_inline_text("".join(self._h1_buf), max_chars=self.budgets.max_field_chars)
                if h1_val:
                    self.title_candidates.append((6, h1_val, "tag:h1"))

            if self._author_capture_depths and current_depth_after_pop < self._author_capture_depths[-1][0]:
                _, src = self._author_capture_depths.pop()
                buf = self._author_capture_bufs.pop()
                for author in _normalize_authors("".join(buf), max_chars=self.budgets.max_field_chars):
                    self._add_author(author, src)

            if self._time_capture_depth is not None and current_depth_after_pop < self._time_capture_depth:
                self._time_capture_depth = None
                tv = _clean_inline_text("".join(self._time_capture_buf), max_chars=64)
                if tv:
                    self.date_candidates.append((3, tv, "tag:time"))
                self._time_capture_buf = []

            if self._skip_stack and popped == self._skip_stack[-1]:
                self._skip_stack.pop()
            if self._hidden_depth_stack and current_depth_after_pop < self._hidden_depth_stack[-1]:
                self._hidden_depth_stack.pop()
            if popped == "body" and self._body_depth > 0:
                self._body_depth -= 1
            elif popped == "main" and self._main_depth > 0:
                self._main_depth -= 1
            elif popped == "article" and self._article_depth > 0:
                self._article_depth -= 1

            if popped in _BLOCK_TAGS:
                self._emit_block_break()

            if popped == t:
                break

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self._in_json_ld:
            if not self._json_ld_overflow:
                if self._json_ld_buf_len + len(data) > self.budgets.max_json_ld_bytes:
                    self._json_ld_overflow = True
                    self._record_truncated()
                else:
                    self._json_ld_buf.append(data)
                    self._json_ld_buf_len += len(data)
            return

        if self._in_title_tag:
            if sum(len(c) for c in self._title_tag_buf) < self.budgets.max_field_chars:
                self._title_tag_buf.append(data)

        if self._skip_stack or self._in_title_tag:
            return

        if self._hidden_depth_stack and data.strip():
            self.hidden_text_char_count += len(data.strip())
            self._warn("hidden_html_text_detected")

        if self._in_h1_tag and sum(len(c) for c in self._h1_buf) < self.budgets.max_field_chars:
            self._h1_buf.append(data)

        for buf in self._author_capture_bufs:
            if sum(len(c) for c in buf) < self.budgets.max_field_chars:
                buf.append(data)

        if self._time_capture_depth is not None and sum(len(c) for c in self._time_capture_buf) < 64:
            self._time_capture_buf.append(data)

        if self._article_depth > 0:
            self._article_chars = self._append_text_target(self._article_chunks, self._article_chars, data)
        if self._main_depth > 0:
            self._main_chars = self._append_text_target(self._main_chunks, self._main_chars, data)
        if self._body_depth > 0:
            self._body_chars = self._append_text_target(self._body_chunks, self._body_chars, data)
        self._fallback_chars = self._append_text_target(self._fallback_chunks, self._fallback_chars, data)

    def handle_comment(self, data: str) -> None:  # noqa: ARG002
        self.comments_ignored += 1

    def finalize(self) -> dict[str, Any]:
        # Detect unclosed raw/dangerous blocks at EOF (e.g. truncated or malformed <script>)
        for open_tag in self._skip_stack:
            if open_tag in _SKIP_RAW_TAGS:
                self._warn(f"unclosed_{open_tag}_tag")
        if self._in_json_ld:
            self._warn("unclosed_json_ld_block")
        if self._open_stack:
            # Unclosed structural tags are common in HTML5 but signal incomplete/malformed markup
            meaningful_unclosed = [t for t in self._open_stack if t not in {"html", "body", "head"}]
            if meaningful_unclosed:
                self._warn("unclosed_tags_at_eof")

        if self.declared_charset and self.declared_charset not in {"utf-8", "utf8", "us-ascii", "ascii"}:
            self._warn(f"non_utf8_declared_charset:{self.declared_charset}")
        if not self._saw_any_tag:
            self._warn("no_html_tags_detected")

        # Pick best title candidate by priority (preserving earliest on tie)
        title_val: str | None = None
        title_src: str | None = None
        if self.title_candidates:
            _, title_val, title_src = min(
                enumerate(self.title_candidates),
                key=lambda item: (item[1][0], item[0]),
            )[1]

        # Pick best valid calendar date candidate by priority (preserving earliest on tie).
        # Invalid calendar dates and non-ISO strings are never promoted to "available".
        date_val: str | None = None
        date_src: str | None = None
        date_format_valid: bool | None = None
        saw_invalid_date = False
        if self.date_candidates:
            for _, (_, cand_val, cand_src) in sorted(
                enumerate(self.date_candidates),
                key=lambda item: (item[1][0], item[0]),
            ):
                if _is_valid_iso_calendar_date(cand_val):
                    date_val = cand_val
                    date_src = cand_src
                    date_format_valid = True
                    break
                saw_invalid_date = True
                self._warn("invalid_date_ignored")
            if date_val is None and saw_invalid_date:
                date_format_valid = False

        # Prefer <article> > <main> > <body> > fallback
        article_txt = _clean_block_text(self._article_chunks, max_chars=self.budgets.max_text_chars)
        main_txt = _clean_block_text(self._main_chunks, max_chars=self.budgets.max_text_chars)
        body_txt = _clean_block_text(self._body_chunks, max_chars=self.budgets.max_text_chars)
        fallback_txt = _clean_block_text(self._fallback_chunks, max_chars=self.budgets.max_text_chars)

        if article_txt:
            clean_text, text_source = article_txt, "tag:article"
        elif main_txt:
            clean_text, text_source = main_txt, "tag:main"
        elif body_txt:
            clean_text, text_source = body_txt, "tag:body"
        elif fallback_txt:
            clean_text, text_source = fallback_txt, "document:fallback"
        else:
            clean_text, text_source = "", None

        author_names = [name for name, _ in self.authors]
        author_sources = sorted({src for _, src in self.authors})

        field_records: dict[str, dict[str, Any]] = {
            "title": {
                "state": "available" if title_val else "unknown",
                "value": title_val if title_val else None,
                "source": title_src,
                "absence_claimable": False,
                "reason": None if title_val else "Not found in parsed static HTML; absence not claimable.",
            },
            "authors": {
                "state": "available" if author_names else "unknown",
                "value": author_names if author_names else None,
                "sources": author_sources,
                "absence_claimable": False,
                "reason": None if author_names else "Not found in parsed static HTML; absence not claimable.",
            },
            "date": {
                "state": "available" if date_val else "unknown",
                "value": date_val if date_val else None,
                "source": date_src,
                "iso_like": date_format_valid,
                "absence_claimable": False,
                "reason": (
                    None
                    if date_val
                    else (
                        "Observed date candidate(s) were not valid calendar dates; absence not claimable."
                        if saw_invalid_date
                        else "Not found in parsed static HTML; absence not claimable."
                    )
                ),
            },
            "clean_text": {
                "state": "available" if clean_text else "unknown",
                "value": clean_text if clean_text else None,
                "source": text_source,
                "char_count": len(clean_text),
                "word_count": len(clean_text.split()) if clean_text else 0,
                "absence_claimable": False,
                "reason": None if clean_text else "No readable static text extracted; absence not claimable.",
            },
        }

        present_fields = [f for f in WEBXTRACT_FIELDS if field_records[f]["state"] == "available"]
        missing_fields = [f for f in WEBXTRACT_FIELDS if field_records[f]["state"] == "unknown"]

        return {
            "fields": field_records,
            "present_fields": present_fields,
            "missing_fields": missing_fields,
            "coverage_ratio": round(len(present_fields) / len(WEBXTRACT_FIELDS), 4),
            "clean_text_sha256": sha256_hex(clean_text) if clean_text else None,
            "truncated": self.truncated,
            "omitted_count": self.omitted_count,
            "parse_stats": {
                "tag_count": self.tag_count,
                "max_depth_seen": self.max_depth_seen,
                "saw_any_tag": self._saw_any_tag,
                "mismatched_end_tags": self.mismatched_end_tags,
                "stray_end_tags": self.stray_end_tags,
                "json_ld_blocks_parsed": self.json_ld_blocks_parsed,
                "json_ld_blocks_invalid": self.json_ld_blocks_invalid,
                "declared_charset": self.declared_charset,
            },
            "safety": {
                "script_execution": False,
                "network_access": False,
                "script_tags_skipped": self.script_tags_skipped,
                "style_tags_skipped": self.style_tags_skipped,
                "iframe_tags_skipped": self.iframe_tags_skipped,
                "active_embed_tags_skipped": self.active_embed_tags_skipped,
                "noscript_tags_skipped": self.noscript_tags_skipped,
                "template_tags_skipped": self.template_tags_skipped,
                "event_handler_attrs_ignored": self.event_handler_attrs_ignored,
                "unsafe_urls_ignored": self.unsafe_urls_ignored,
                "meta_refresh_ignored": self.meta_refresh_ignored,
                "comments_ignored": self.comments_ignored,
                "hidden_elements_seen": self.hidden_elements_seen,
                "hidden_text_char_count": self.hidden_text_char_count,
                "hidden_text_detected": self.hidden_text_char_count > 0,
            },
            "warnings": self.warnings,
        }


def extract_html_stream(
    stream: BinaryIO,
    *,
    source_label: str = "<stream>",
    budgets: WebxtractBudgets | None = None,
) -> dict[str, Any]:
    """Stream raw HTML bytes from ``stream`` under strict bounds into a sealed envelope."""
    b = budgets or WebxtractBudgets()
    parser = _WebxtractParser(b)
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    hasher = hashlib.sha256()

    total_bytes = 0
    total_nulls = 0
    saw_non_ws = False

    try:
        while True:
            remaining = b.max_bytes - total_bytes
            read_size = min(b.chunk_size, remaining + 1)
            chunk = stream.read(read_size)
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray)):
                raise TargetFailure(
                    "malformed",
                    "HTML stream must yield bytes",
                    operation="extract_html_stream",
                    path=source_label,
                    format="html",
                )
            total_bytes += len(chunk)
            if total_bytes > b.max_bytes:
                raise TargetFailure(
                    "truncated",
                    f"HTML stream exceeds byte budget {b.max_bytes}",
                    operation="extract_html_stream",
                    path=source_label,
                    format="html",
                )
            total_nulls += chunk.count(0)
            if total_bytes > 0 and (total_nulls / total_bytes) > _MAX_BINARY_NULL_RATIO:
                raise TargetFailure(
                    "malformed",
                    f"Input appears binary (null-byte ratio exceeds {_MAX_BINARY_NULL_RATIO:.0%})",
                    operation="extract_html_stream",
                    path=source_label,
                    format="html",
                )
            hasher.update(chunk)
            text_chunk = decoder.decode(chunk, final=False)
            if not saw_non_ws and text_chunk.strip():
                saw_non_ws = True
            parser.feed(text_chunk)
            if parser.truncated and parser.tag_count > b.max_tags:
                break
    except TargetFailure:
        raise
    except OSError as exc:
        raise TargetFailure(
            "io",
            f"Unable to stream HTML from {sanitize_path(source_label)}: {exc}",
            operation="extract_html_stream",
            path=source_label,
        ) from exc

    tail = decoder.decode(b"", final=True)
    if tail:
        if not saw_non_ws and tail.strip():
            saw_non_ws = True
        parser.feed(tail)

    if total_bytes == 0 or not saw_non_ws:
        raise TargetFailure(
            "selection",
            f"HTML input is empty: {sanitize_path(source_label)}",
            operation="extract_html_stream",
            path=source_label,
            format="html",
        )

    trailing_raw = getattr(parser, "rawdata", "")
    if isinstance(trailing_raw, str) and "<!--" in trailing_raw and "-->" not in trailing_raw:
        parser._warn("unclosed_comment_at_eof")
    parser.close()
    result = parser.finalize()
    content_sha = hasher.hexdigest()

    # Static offline HTML parsing can NEVER claim absence (JS/external assets are never executed).
    coverage = CoverageDeclaration(
        scope="webxtract",
        status="partial",
        truncated=bool(result["truncated"]),
        omitted_count=int(result["omitted_count"]),
    )

    limitations = [
        "Offline static html.parser extraction only; scripts are never executed and external resources are never fetched.",
        "Missing fields are reported as 'unknown'; absence is never claimable (client-rendered or stripped content cannot be ruled out).",
    ]
    if result["warnings"]:
        limitations.append(f"Parse warnings observed: {', '.join(result['warnings'][:10])}.")
    if result["truncated"]:
        limitations.append("Extraction stopped at a configured bound; output is truncated.")

    clean_text_val = result["fields"]["clean_text"]["value"]
    untrusted_env = wrap_untrusted_output(
        clean_text_val,
        source_label=sanitize_path(source_label),
        kind="web_extract",
        trust_class="untrusted",
        html_metadata=result["safety"],
        content_input_state_override="present" if clean_text_val else "empty",
    )
    if untrusted_env["core"]["scan_verdict"] == "flagged":
        limitations.append(
            f"Untrusted-output injection shield flagged {untrusted_env['core']['hit_count']} hit(s) "
            f"({', '.join(untrusted_env['core']['categories'])}); content fenced as data-only."
        )
    limitations.append("Untrusted-output shield is a deterministic classifier (not a sandbox); uenv:/ushield: seals are unkeyed SHA-256 tamper-evidence.")

    data: dict[str, Any] = {
        "schema": WEBXTRACT_SCHEMA,
        "source_label": sanitize_path(source_label),
        "bytes_read": total_bytes,
        "sha256": content_sha,
        "title": result["fields"]["title"]["value"],
        "authors": result["fields"]["authors"]["value"],
        "date": result["fields"]["date"]["value"],
        "clean_text": clean_text_val,
        "clean_text_sha256": result["clean_text_sha256"],
        "field_states": {f: result["fields"][f]["state"] for f in WEBXTRACT_FIELDS},
        "fields": result["fields"],
        "present_fields": result["present_fields"],
        "missing_fields": result["missing_fields"],
        "coverage_ratio": result["coverage_ratio"],
        "absence_claimable": coverage.absence_claimable,
        "parse_stats": result["parse_stats"],
        "safety": result["safety"],
        "warnings": result["warnings"],
        "untrusted_envelope": untrusted_env,
    }

    sigs = [
        make_signature(
            "webxtract",
            f"present={len(result['present_fields'])}/{len(WEBXTRACT_FIELDS)},missing={len(result['missing_fields'])}",
            {
                "truncated": bool(result["truncated"]),
                "script_tags_skipped": result["safety"]["script_tags_skipped"],
                "warnings": len(result["warnings"]),
            },
        )
    ]

    envelope = make_envelope(
        target_path=source_label,
        detected_kind="html_document",
        facets={
            "webxtract": make_facet(
                "webxtract",
                data,
                availability=FacetAvailability(True),
                coverage=coverage,
                item_count=len(result["present_fields"]),
            )
        },
        signatures=sigs,
        limitations=limitations,
        source_mode="static_analysis",
        sha256=content_sha,
        size_bytes=total_bytes,
    )
    return envelope


def extract_html_text(
    raw_html: str,
    *,
    source_label: str = "<memory>",
    budgets: WebxtractBudgets | None = None,
) -> dict[str, Any]:
    """Convenience helper wrapping ``extract_html_stream`` for in-memory HTML strings."""
    b = budgets or WebxtractBudgets()
    raw_bytes = raw_html.encode("utf-8", errors="replace")
    return extract_html_stream(io.BytesIO(raw_bytes), source_label=source_label, budgets=b)


def extract_html_file(
    html_path: str | Path,
    *,
    budgets: WebxtractBudgets | None = None,
) -> dict[str, Any]:
    """Stream an offline HTML file under strict byte bounds into a sealed envelope."""
    b = budgets or WebxtractBudgets()
    p = Path(html_path)
    if not p.exists():
        raise TargetFailure("access", f"Path does not exist: {sanitize_path(p)}", operation="extract_html_file", path=p)
    if not p.is_file():
        raise TargetFailure("selection", f"Expected file, got other: {sanitize_path(p)}", operation="extract_html_file", path=p)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise TargetFailure("io", f"Unable to stat {sanitize_path(p)}: {exc}", operation="extract_html_file", path=p) from exc
    if size > b.max_bytes:
        raise TargetFailure(
            "truncated",
            f"File size {size} exceeds budget {b.max_bytes}",
            operation="extract_html_file",
            path=p,
            format="html",
        )
    try:
        with p.open("rb") as fh:
            return extract_html_stream(fh, source_label=str(p), budgets=b)
    except TargetFailure:
        raise
    except OSError as exc:
        raise TargetFailure("io", f"Unable to read {sanitize_path(p)}: {exc}", operation="extract_html_file", path=p) from exc
