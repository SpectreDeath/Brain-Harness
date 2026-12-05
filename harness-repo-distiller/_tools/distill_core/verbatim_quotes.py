"""Exact verbatim quote-to-raw-source verification (Isnad audit)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path


def verify_verbatim_quotes(
    raw_dir: str | Path,
    quotes: list[dict[str, str]],
    *,
    budgets: Budgets | None = None,
    source_label: str = "distill:quotes",
) -> dict[str, Any]:
    """Verify exact substring alignment and line numbers for cited repo excerpts against raw captures."""
    b = budgets or Budgets()
    root = Path(raw_dir)
    if not root.exists() or not root.is_dir():
        raise TargetFailure("access", f"Raw sources directory missing: {sanitize_path(root)}", operation="verify_verbatim_quotes", path=root)
    if not quotes:
        raise TargetFailure("selection", "At least one verbatim quote entry is required", operation="verify_verbatim_quotes")

    results: list[dict[str, Any]] = []
    verified_count = 0
    for q in quotes:
        rel_file = str(q.get("file") or "").strip()
        excerpt = str(q.get("quote") or "")
        if not rel_file or not excerpt:
            raise TargetFailure("malformed", "Each quote requires non-empty 'file' and 'quote'", operation="verify_verbatim_quotes")
        raw_path = (root / rel_file).resolve()
        if root.resolve() not in raw_path.parents and raw_path != root.resolve():
            raise TargetFailure("access", f"Quote path escapes raw directory: {rel_file}", operation="verify_verbatim_quotes")
        text = bounded_read_text(raw_path, b.max_bytes, operation="quote_read")
        offset = text.find(excerpt)
        matched = offset >= 0
        line_no = text[:offset].count("\n") + 1 if matched else None
        if matched:
            verified_count += 1
        results.append({
            "file": rel_file,
            "matched": matched,
            "line": line_no,
            "quote_sha256": sha256_hex(excerpt),
        })

    isnad_verified = verified_count == len(results)
    data = {
        "quote_count": len(results),
        "verified_count": verified_count,
        "failed_count": len(results) - verified_count,
        "isnad_verified": isnad_verified,
        "quotes": results,
    }
    sigs = [make_signature("verbatim_quotes", source_label, {"isnad_verified": isnad_verified, "verified": verified_count})]
    return make_envelope(
        target_path=source_label,
        detected_kind="verbatim_quote_audit",
        facets={"verbatim_quotes": make_facet("verbatim_quotes", data, coverage=CoverageDeclaration.complete("verbatim_quotes"), item_count=len(results))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{verified_count}/{len(results)}"),
    )
