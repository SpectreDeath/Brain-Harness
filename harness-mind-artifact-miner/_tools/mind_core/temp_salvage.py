"""Read-only temp pytest/scratch artifact salvager with secret exclusion."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_SECRET_RE = re.compile(r"(ghp_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|BEGIN PRIVATE KEY)", re.IGNORECASE)


def salvage_temp_sandbox(sandbox_dir: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Scan an isolated temp/scratch sandbox read-only, classifying reusable utilities/notes and excluding secrets."""
    b = budgets or Budgets()
    root = Path(sandbox_dir)
    if not root.exists() or not root.is_dir():
        raise TargetFailure("access", f"Sandbox directory not found: {sanitize_path(root)}", operation="salvage_temp_sandbox", path=root)

    files = sorted(p for p in root.rglob("*") if p.is_file())
    omitted = max(0, len(files) - b.max_files)
    scanned = files[: b.max_files]

    salvaged: list[dict[str, Any]] = []
    skipped_ephemeral: list[str] = []
    quarantined_secrets: list[str] = []

    for f in scanned:
        rel = f.relative_to(root).as_posix()
        ext = f.suffix.lower()
        if ext in {".pyc", ".tmp", ".log"} or "__pycache__" in rel:
            skipped_ephemeral.append(rel)
            continue
        text = bounded_read_text(f, b.max_bytes, operation="salvage_read")
        if _SECRET_RE.search(text):
            quarantined_secrets.append(rel)
            continue
        if ext in {".py", ".md", ".json", ".yaml", ".yml"} and text.strip():
            salvaged.append({
                "path": rel,
                "kind": ext.lstrip("."),
                "lines": len(text.splitlines()),
                "sha256": sha256_hex(text),
            })
        else:
            skipped_ephemeral.append(rel)

    data = {
        "scanned_files": len(scanned),
        "salvaged_count": len(salvaged),
        "skipped_ephemeral_count": len(skipped_ephemeral),
        "quarantined_secret_count": len(quarantined_secrets),
        "salvaged_artifacts": salvaged,
        "quarantined_secrets": quarantined_secrets,
    }
    cov = CoverageDeclaration(scope="temp_salvage", status="partial" if omitted else "complete", truncated=bool(omitted), omitted_count=omitted)
    sigs = [make_signature("temp_salvage", sanitize_path(root), {"salvaged": len(salvaged), "quarantined": len(quarantined_secrets)})]
    return make_envelope(
        target_path=str(root),
        detected_kind="temp_salvage_report",
        facets={"temp_salvage": make_facet("temp_salvage", data, coverage=cov, item_count=len(salvaged))},
        signatures=sigs,
        sha256=sha256_hex(f"{sanitize_path(root)}:{len(salvaged)}:{len(quarantined_secrets)}"),
    )
