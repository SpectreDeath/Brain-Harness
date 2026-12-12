"""Pure-stdlib span-safe unambiguous Markdown cross-linker for ``doc_core``.

Modeled on unambiguous reference linking:
- Never rewrites fenced code blocks, existing Markdown links/images, or raw HTML tags.
- Auto-links inline identifiers, related IDs, GitHub #PR/#issue numbers, and arXiv IDs
  only when resolution is 100% unique; ambiguous labels are left unlinked and reported.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex

_PROTECTED_RX = re.compile(
    r"(?P<fence>(?:^|\n)(?:```|~~~)[\s\S]*?(?:\n(?:```|~~~)[^\n]*|$))"
    r"|(?P<link>!?\[[^\]]*\]\([^\)]*\))"
    r"|(?P<inline>`[^`\n]+`)"
    r"|(?P<html><[^>\n]+>)"
)
_GH_ITEM_RX = re.compile(r"^/[^/]+/[^/]+/(?:pull|issues|discussions)/(\d+)(?:/|$)")
_ARXIV_RX = re.compile(r"\b(\d{4}\.\d{4,5})\b")


def _escape_label(label: str) -> str:
    return label.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _format_link(label: str, url: str) -> str:
    return f"[{_escape_label(label)}](<{url}>)" if (" " in url or "(" in url or ")" in url) else f"[{_escape_label(label)}]({url})"


def _collect_candidates(
    targets: Mapping[str, str | Sequence[str]] | None,
    related_ids: Mapping[str, str] | None,
    source_urls: Sequence[str],
) -> tuple[dict[str, str], dict[str, list[str]], set[str]]:
    candidates: dict[str, set[str]] = {}
    related_set: set[str] = set()

    def _add(label: str, url: str) -> None:
        lbl = str(label).strip()
        dest = str(url).strip()
        if not lbl or not dest:
            return
        candidates.setdefault(lbl, set()).add(dest)

    for lbl, val in (targets or {}).items():
        if isinstance(val, str):
            _add(lbl, val)
        else:
            for item in val:
                _add(lbl, str(item))

    for rid, url in (related_ids or {}).items():
        clean_rid = str(rid).strip()
        if clean_rid:
            related_set.add(clean_rid)
            _add(clean_rid, url)

    for raw_url in source_urls:
        url = str(raw_url).strip()
        if not url:
            continue
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host == "github.com":
            m = _GH_ITEM_RX.match(parsed.path)
            if m:
                _add(f"#{m.group(1)}", url)
        if host == "arxiv.org":
            am = _ARXIV_RX.search(parsed.path)
            if am:
                _add(am.group(1), url)

    unique: dict[str, str] = {}
    ambiguous: dict[str, list[str]] = {}
    for lbl, urls in sorted(candidates.items()):
        if len(urls) == 1:
            unique[lbl] = next(iter(urls))
        else:
            ambiguous[lbl] = sorted(urls)
    return unique, ambiguous, related_set


def link_markdown_references(
    markdown_text: str,
    *,
    targets: Mapping[str, str | Sequence[str]] | None = None,
    related_ids: Mapping[str, str] | None = None,
    source_urls: Sequence[str] = (),
    source_label: str = "<markdown_cross_link>",
) -> dict[str, Any]:
    """Deterministically link unique references in Markdown while skipping code/links/HTML and ambiguous labels."""
    unique, ambiguous, related_set = _collect_candidates(targets, related_ids, source_urls)

    ordered_labels = sorted(unique.keys(), key=len, reverse=True)
    text_pattern = (
        re.compile(r"(?<![A-Za-z0-9_-])(" + "|".join(re.escape(lbl) for lbl in ordered_labels) + r")(?![A-Za-z0-9_-])")
        if ordered_labels
        else None
    )

    edits: list[dict[str, Any]] = []
    out_parts: list[str] = []
    pos = 0

    def _link_plain_segment(segment: str) -> str:
        if not text_pattern or not segment:
            return segment

        def _repl(match: re.Match[str]) -> str:
            lbl = match.group(1)
            url = unique[lbl]
            edits.append({"label": lbl, "url": url, "kind": "text"})
            return _format_link(lbl, url)

        return text_pattern.sub(_repl, segment)

    for m in _PROTECTED_RX.finditer(markdown_text):
        start, end = m.span()
        if start > pos:
            out_parts.append(_link_plain_segment(markdown_text[pos:start]))
        inline_token = m.group("inline")
        if inline_token is not None:
            inner = inline_token[1:-1]
            if inner in related_set and inner in unique:
                url = unique[inner]
                edits.append({"label": inner, "url": url, "kind": "inline_related_id"})
                out_parts.append(_format_link(inner, url))
            else:
                out_parts.append(inline_token)
        else:
            out_parts.append(m.group(0))
        pos = end

    if pos < len(markdown_text):
        out_parts.append(_link_plain_segment(markdown_text[pos:]))

    linked_md = "".join(out_parts)
    data = {
        "changed": linked_md != markdown_text,
        "edit_count": len(edits),
        "unique_target_count": len(unique),
        "ambiguous_skipped_count": len(ambiguous),
        "ambiguous_skipped": ambiguous,
        "edits": edits,
        "linked_markdown": linked_md,
    }
    cov = CoverageDeclaration.complete("diataxis_lint")
    sigs = [make_signature("cross_link_audit", source_label, {"edits": len(edits), "ambiguous": len(ambiguous)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="cross_link_audit",
        facets={"cross_link_audit": make_facet("cross_link_audit", data, coverage=cov, item_count=len(edits))},
        signatures=sigs,
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps({"edits": edits, "ambiguous": ambiguous}, sort_keys=True)),
    )
