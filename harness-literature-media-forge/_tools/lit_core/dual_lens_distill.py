"""Dual-lens cognitive partitioning from technical literature into SKILL.md + CARD.md drafts."""

from __future__ import annotations

import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

_HEADING_RE = re.compile(r"^#{1,3}\s+(.+?)\s*$", re.MULTILINE)
_STEP_RE = re.compile(r"^\s*(?:[-*]|\d+\.)\s+(.+?)\s*$", re.MULTILINE)


def distill_dual_lens_skill(
    source_text: str,
    *,
    skill_name: str,
    source_label: str = "lit:chapter",
) -> dict[str, Any]:
    """Partition source literature into conceptual claims and operational steps, emitting a SKILL/CARD draft."""
    clean = source_text.strip()
    if not clean:
        raise TargetFailure("selection", "Literature source text is empty", operation="distill_dual_lens_skill", path=source_label)

    headings = [m.group(1).strip() for m in _HEADING_RE.finditer(clean)]
    procedures = [m.group(1).strip() for m in _STEP_RE.finditer(clean)]
    concepts = headings[:8] if headings else [ln.strip() for ln in clean.splitlines()[:4] if ln.strip()]
    summary_desc = (
        f"Apply distilled patterns from {concepts[0][:80]} with explicit verification."
        if concepts
        else f"Apply distilled skill patterns for {skill_name}."
    )[:240]

    skill_md = (
        f"---\nname: {skill_name}\ndescription: {summary_desc}\n---\n\n"
        f"# {skill_name}\n\n"
        f"## Scope & Negative Boundaries\n\n"
        f"- Do not apply outside verified chapter/transcript context ({source_label}).\n\n"
        f"## Distilled Operational Rules\n\n"
        + "\n".join(f"- {step}" for step in (procedures[:6] or ["Verify source claims before emitting outputs."]))
        + "\n"
    )
    card_md = (
        f"# {skill_name}\n"
        f"Intent | {summary_desc}\n"
        f"Reads | {source_label}\n"
        f"Writes | vault_item.json\n"
        f"Requires | none\n"
        f"Produces | dual-lens skill draft\n"
    )
    data = {
        "skill_name": skill_name,
        "conceptual_anchors": concepts,
        "procedural_steps": procedures[:12],
        "card_ascii": card_md.isascii(),
        "skill_md": skill_md,
        "card_md": card_md,
    }
    sigs = [make_signature("dual_lens", skill_name, {"concepts": len(concepts), "steps": len(procedures)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="dual_lens_skill_draft",
        facets={"dual_lens": make_facet("dual_lens", data, coverage=CoverageDeclaration.complete("dual_lens"), item_count=len(concepts) + len(procedures))},
        signatures=sigs,
        sha256=sha256_hex(clean),
    )
