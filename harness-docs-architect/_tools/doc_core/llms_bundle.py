"""Pure-stdlib llms.txt & llms-full.txt bundle generator with comment stripping & byte-budget chunking."""

from __future__ import annotations

import json
import re
from typing import Any, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCED_BLOCK_RE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~)")
_DELIMITER_MAP = str.maketrans(
    {
        "\\": "\\\\",
        "<": "\\<",
        ">": "\\>",
        "$": "\\$",
        "`": "\\`",
        "{": "\\{",
        "}": "\\}",
    }
)


def strip_doc_comments(text: str) -> str:
    """Strip HTML/license comments outside fenced code blocks cleanly."""
    parts = _FENCED_BLOCK_RE.split(text)
    cleaned: list[str] = []
    for idx, chunk in enumerate(parts):
        if idx % 2 == 1:
            cleaned.append(chunk)
        else:
            stripped = _HTML_COMMENT_RE.sub("", chunk)
            cleaned.append(stripped)
    joined = "".join(cleaned)
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


def escape_llms_delimiters(text: str) -> str:
    """Escape template/math delimiters (< > $ ` { } \\) in llms.txt index prose."""
    return text.translate(_DELIMITER_MAP)


def sanitize_llms_summary(text: str, *, escape_delimiters: bool = True) -> str:
    """Strip HTML comments, normalize whitespace, and optionally escape delimiters for index lines."""
    no_comments = strip_doc_comments(text)
    collapsed = " ".join(no_comments.split())
    return escape_llms_delimiters(collapsed) if escape_delimiters else collapsed


def _split_oversized_text(text: str, max_bytes: int) -> list[str]:
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]
    pieces: list[str] = []
    current_lines: list[str] = []
    current_bytes = 0
    for line in text.splitlines(keepends=True):
        lb = len(line.encode("utf-8"))
        if lb > max_bytes:
            if current_lines:
                pieces.append("".join(current_lines).rstrip())
                current_lines = []
                current_bytes = 0
            # Hard-split a pathological single line cleanly by UTF-8 character budget.
            buf: list[str] = []
            buf_bytes = 0
            for ch in line:
                cb = len(ch.encode("utf-8"))
                if buf and buf_bytes + cb > max_bytes:
                    pieces.append("".join(buf))
                    buf = [ch]
                    buf_bytes = cb
                else:
                    buf.append(ch)
                    buf_bytes += cb
            if buf:
                pieces.append("".join(buf))
            continue
        if current_lines and current_bytes + lb > max_bytes:
            pieces.append("".join(current_lines).rstrip())
            current_lines = [line]
            current_bytes = lb
        else:
            current_lines.append(line)
            current_bytes += lb
    if current_lines:
        pieces.append("".join(current_lines).rstrip())
    return [p for p in pieces if p]


def build_llms_bundle(
    sections: Sequence[dict[str, Any]],
    *,
    title: str = "Documentation Index",
    description: str = "",
    max_chunk_bytes: int = 65_536,
    escape_summaries: bool = True,
    source_label: str = "<llms_bundle>",
) -> dict[str, Any]:
    """Build deterministic ``llms.txt`` index and byte-budgeted ``llms-full.txt`` chunks."""
    if max_chunk_bytes < 256:
        raise TargetFailure("selection", f"max_chunk_bytes must be >= 256, got {max_chunk_bytes}", operation="build_llms_bundle")
    if not sections:
        raise TargetFailure("selection", "sections must be non-empty for build_llms_bundle", operation="build_llms_bundle")

    clean_title = sanitize_llms_summary(title, escape_delimiters=escape_summaries)
    clean_desc = sanitize_llms_summary(description, escape_delimiters=escape_summaries) if description else ""

    llms_lines = [f"# {clean_title}"]
    if clean_desc:
        llms_lines.extend(["", f"> {clean_desc}"])

    by_category: dict[str, list[dict[str, str]]] = {}
    rendered_blocks: list[tuple[str, str]] = []

    for idx, sec in enumerate(sections):
        if not isinstance(sec, dict):
            raise TargetFailure("selection", f"Section index {idx} must be a dict", operation="build_llms_bundle")
        sid = str(sec.get("id") or f"section-{idx}")
        sec_title = sanitize_llms_summary(str(sec.get("title") or sid), escape_delimiters=escape_summaries)
        sec_path = str(sec.get("path") or sec.get("url") or f"{sid}.md")
        sec_cat = str(sec.get("category") or "Docs")
        raw_summary = str(sec.get("summary") or "")
        raw_body = str(sec.get("content") or sec.get("markdown") or raw_summary)

        clean_summary = sanitize_llms_summary(raw_summary, escape_delimiters=escape_summaries) if raw_summary else ""
        clean_body = strip_doc_comments(raw_body)
        if not clean_summary and clean_body:
            first_para = clean_body.split("\n\n", 1)[0]
            clean_summary = sanitize_llms_summary(first_para[:200], escape_delimiters=escape_summaries)

        by_category.setdefault(sec_cat, []).append(
            {"id": sid, "title": sec_title, "path": sec_path, "summary": clean_summary}
        )
        block = f"## {sec_title} ({sec_path})\n\n{clean_body}".strip()
        rendered_blocks.append((sid, block))

    for cat, items in by_category.items():
        llms_lines.extend(["", f"## {sanitize_llms_summary(cat, escape_delimiters=escape_summaries)}", ""])
        for it in items:
            suffix = f": {it['summary']}" if it["summary"] else ""
            llms_lines.append(f"- [{it['title']}]({it['path']}){suffix}")

    llms_txt = "\n".join(llms_lines) + "\n"

    chunks: list[dict[str, Any]] = []
    cur_ids: list[str] = []
    cur_parts: list[str] = []
    cur_bytes = 0

    def _flush() -> None:
        nonlocal cur_ids, cur_parts, cur_bytes
        if not cur_parts:
            return
        body = "\n\n---\n\n".join(cur_parts) + "\n"
        chunks.append(
            {
                "chunk_index": len(chunks),
                "section_ids": list(cur_ids),
                "byte_size": len(body.encode("utf-8")),
                "content": body,
                "sha256": sha256_hex(body),
            }
        )
        cur_ids = []
        cur_parts = []
        cur_bytes = 0

    sep_bytes = len("\n\n---\n\n".encode("utf-8"))
    for sid, block in rendered_blocks:
        sub_blocks = _split_oversized_text(block, max_chunk_bytes - 16)
        for sub_idx, piece in enumerate(sub_blocks):
            part_id = sid if len(sub_blocks) == 1 else f"{sid}#part{sub_idx + 1}"
            pb = len(piece.encode("utf-8"))
            needed = pb + (sep_bytes if cur_parts else 0) + 1
            if cur_parts and cur_bytes + needed > max_chunk_bytes:
                _flush()
            cur_ids.append(part_id)
            cur_parts.append(piece)
            cur_bytes += pb + (sep_bytes if len(cur_parts) > 1 else 0)
    _flush()

    data = {
        "title": clean_title,
        "section_count": len(rendered_blocks),
        "max_chunk_bytes": max_chunk_bytes,
        "llms_txt": llms_txt,
        "llms_txt_bytes": len(llms_txt.encode("utf-8")),
        "chunk_count": len(chunks),
        "chunks": chunks,
    }
    facets = {
        "llms_bundle": make_facet(
            "llms_bundle",
            data,
            coverage=CoverageDeclaration.complete("root"),
            item_count=len(rendered_blocks),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="llms_bundle",
        facets=facets,
        signatures=[make_signature("llms_bundle", f"chunks={len(chunks)}", {"sections": len(rendered_blocks), "chunks": len(chunks)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps({"llms_txt": llms_txt, "chunks": [c["sha256"] for c in chunks]}, sort_keys=True)),
    )
