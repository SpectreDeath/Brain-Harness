"""Dual-file Knowledge Item staging (.md narrative + .meta.json provenance) for reviewed adoption."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def stage_dual_ki_bundle(
    spec: dict[str, Any],
    *,
    isnad_verified: bool = False,
    source_label: str = "distill:ki_stage",
) -> dict[str, Any]:
    """Validate and render dual-file KI (.md + .meta.json) payloads staged for manual Prime review."""
    if not isinstance(spec, dict) or not spec.get("ki_id") or not spec.get("title"):
        raise TargetFailure("malformed", "KI spec requires 'ki_id' and 'title'", operation="stage_dual_ki_bundle")

    ki_id = str(spec["ki_id"]).strip()
    title = str(spec["title"]).strip()
    domain = str(spec.get("domain") or "memory_and_epistemics").strip()
    summary = str(spec.get("summary") or "").strip()
    sources = list(spec.get("sources") or [])
    if not summary:
        raise TargetFailure("malformed", f"KI {ki_id!r} requires a non-empty 'summary'", operation="stage_dual_ki_bundle")

    isnad_label = "VERIFIED" if isnad_verified and bool(sources) else "PENDING_REVIEW"
    narrative_md = (
        f"# {title}\n\n"
        f"- **KI ID:** `{ki_id}`\n"
        f"- **Domain:** `{domain}`\n"
        f"- **Isnad Status:** `{isnad_label}`\n\n"
        f"## Distilled Findings\n\n"
        f"{summary}\n\n"
        f"## Cited Sources\n\n"
        + "\n".join(f"- `{s}`" for s in (sources or ["<unassigned>"]))
        + "\n"
    )
    meta_json = {
        "ki_id": ki_id,
        "title": title,
        "domain": domain,
        "isnad_status": isnad_label,
        "auto_merge_blocked": True,
        "sources": sources,
        "narrative_sha256": sha256_hex(narrative_md),
    }

    data = {
        "ki_id": ki_id,
        "isnad_status": isnad_label,
        "staged_only": True,
        "narrative_md": narrative_md,
        "meta_json": meta_json,
    }
    sigs = [make_signature("dual_ki_stage", ki_id, {"isnad_status": isnad_label, "staged_only": True})]
    return make_envelope(
        target_path=source_label,
        detected_kind="dual_ki_staged_pair",
        facets={"dual_ki_stage": make_facet("dual_ki_stage", data, coverage=CoverageDeclaration.complete("dual_ki_stage"), item_count=1)},
        signatures=sigs,
        sha256=meta_json["narrative_sha256"],
    )
