"""Diataxis 4-quadrant classification, heading hierarchy, link integrity, and OpenAPI doc lint."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text, sanitize_path

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
_LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)")

_QUADRANT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "tutorial": ("tutorial", "getting started", "walkthrough", "lesson", "quickstart"),
    "howto": ("how-to", "howto", "how to", "recipe", "guide", "troubleshooting"),
    "reference": ("reference", "api", "schema", "cli", "endpoint", "specification"),
    "explanation": ("explanation", "architecture", "concepts", "design", "rationale", "overview"),
}


def classify_diataxis_quadrant(markdown_text: str, rel_path: str = "") -> str:
    """Classify a Markdown document into Diataxis quadrant: tutorial, howto, reference, or explanation."""
    haystack = f"{rel_path}\n{markdown_text[:600]}".lower()
    scores = {q: sum(1 for kw in kws if kw in haystack) for q, kws in _QUADRANT_KEYWORDS.items()}
    best_q = max(sorted(scores), key=lambda q: scores[q])
    return best_q if scores[best_q] > 0 else "reference"


def _slugify(title: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s-]", "", title.strip().lower())
    return re.sub(r"\s+", "-", cleaned)


def lint_diataxis_docs(
    docs_dir: str | Path,
    *,
    openapi_path: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Lint Markdown docs for Diataxis balance, heading hierarchy, relative links, and OpenAPI endpoint coverage."""
    b = budgets or Budgets()
    root = Path(docs_dir)
    if not root.exists() or not root.is_dir():
        raise TargetFailure("access", f"Docs directory not found: {sanitize_path(root)}", operation="lint_diataxis_docs", path=root)

    md_files = sorted(root.rglob("*.md"))
    if not md_files:
        raise TargetFailure("selection", f"No Markdown files found under {sanitize_path(root)}", operation="lint_diataxis_docs", path=root)
    omitted = max(0, len(md_files) - b.max_files)
    scanned = md_files[: b.max_files]

    quadrant_counts: dict[str, int] = {"tutorial": 0, "howto": 0, "reference": 0, "explanation": 0}
    heading_skips: list[dict[str, Any]] = []
    broken_links: list[dict[str, str]] = []
    anchors_by_file: dict[Path, set[str]] = {}
    texts_by_file: dict[Path, str] = {}

    for mf in scanned:
        text = bounded_read_text(mf, b.max_bytes, operation="diataxis_read")
        texts_by_file[mf] = text
        rel = mf.relative_to(root).as_posix()
        q = classify_diataxis_quadrant(text, rel)
        quadrant_counts[q] += 1

        prev_level = 0
        anchors: set[str] = set()
        for m in _HEADING_RE.finditer(text):
            level = len(m.group(1))
            title = m.group(2)
            anchors.add(_slugify(title))
            if prev_level and level > prev_level + 1:
                heading_skips.append({"file": rel, "from_h": prev_level, "to_h": level, "heading": title})
            prev_level = level
        anchors_by_file[mf] = anchors

    for mf, text in texts_by_file.items():
        rel = mf.relative_to(root).as_posix()
        for _, target in _LINK_RE.findall(text):
            clean = target.split()[0].strip("<>")
            if not clean or clean.startswith(("http://", "https://", "mailto:", "file://")):
                continue
            if clean.startswith("#"):
                if clean[1:].lower() not in anchors_by_file[mf]:
                    broken_links.append({"file": rel, "target": clean})
                continue
            file_part, _, frag = clean.partition("#")
            resolved = (mf.parent / file_part).resolve()
            if not resolved.exists():
                broken_links.append({"file": rel, "target": clean})
            elif frag and resolved in anchors_by_file and frag.lower() not in anchors_by_file[resolved]:
                broken_links.append({"file": rel, "target": clean})

    undocumented_endpoints: list[str] = []
    if openapi_path is not None:
        spec = bounded_read_json(openapi_path, b.max_bytes, operation="openapi_read")
        paths = spec.get("paths") if isinstance(spec, dict) else None
        if isinstance(paths, dict):
            combined_docs = "\n".join(texts_by_file.values())
            for route, methods in sorted(paths.items()):
                if not isinstance(methods, dict):
                    continue
                for method in sorted(methods):
                    if method.lower() in {"get", "post", "put", "patch", "delete"}:
                        if route not in combined_docs:
                            undocumented_endpoints.append(f"{method.upper()} {route}")

    compliant = not broken_links and not heading_skips and not undocumented_endpoints
    data = {
        "doc_count": len(scanned),
        "quadrant_counts": quadrant_counts,
        "broken_links": broken_links,
        "heading_skips": heading_skips,
        "undocumented_endpoints": undocumented_endpoints,
        "compliant": compliant,
    }
    cov = CoverageDeclaration(scope="diataxis_lint", status="partial" if omitted else "complete", truncated=bool(omitted), omitted_count=omitted)
    sigs = [make_signature("diataxis_lint", f"docs={len(scanned)}", {"compliant": compliant})]
    return make_envelope(
        target_path=str(root),
        detected_kind="diataxis_lint_report",
        facets={"diataxis_lint": make_facet("diataxis_lint", data, coverage=cov, item_count=len(scanned))},
        signatures=sigs,
        sha256=sha256_hex(f"{sanitize_path(root)}:{len(scanned)}:{len(broken_links)}"),
    )
