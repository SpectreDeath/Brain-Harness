"""Deterministic deep-module skill scaffolder (renders SKILL.md + CARD.md drafts)."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def build_skill_scaffold(spec: dict[str, Any], *, source_label: str = "skf:scaffold") -> dict[str, Any]:
    """Render compliant SKILL.md and ASCII CARD.md payloads from a skill specification."""
    if not isinstance(spec, dict) or not spec.get("name") or not spec.get("description"):
        raise TargetFailure("malformed", "Skill scaffold spec requires 'name' and 'description'", operation="build_skill_scaffold")

    name = str(spec["name"]).strip()
    desc = str(spec["description"]).strip()
    if len(desc) > 240:
        raise TargetFailure("malformed", f"Scaffold description ({len(desc)} chars) exceeds 240-char CTX-R44 budget", operation="build_skill_scaffold")

    negative = str(spec.get("negative_boundary") or "Do not use this skill for tasks outside its declared domain boundary.")
    reads = ", ".join(spec.get("reads") or ["manifest.json"])
    writes = ", ".join(spec.get("writes") or ["report.json"])
    requires = ", ".join(spec.get("requires") or ["none"])
    produces = ", ".join(spec.get("produces") or [f"{name} verdict"])

    skill_md = (
        f"---\n"
        f"name: {name}\n"
        f"description: {desc}\n"
        f"---\n\n"
        f"# {name}\n\n"
        f"## Scope & Negative Boundaries\n\n"
        f"- {negative}\n"
        f"- Never bypass bounded reads or deterministic envelope checks.\n\n"
        f"## Workflow\n\n"
        f"1. Read inputs (`{reads}`).\n"
        f"2. Emit structured artifact (`{writes}`).\n"
    )
    card_md = (
        f"# {name}\n"
        f"Intent | {desc}\n"
        f"Reads | {reads}\n"
        f"Writes | {writes}\n"
        f"Requires | {requires}\n"
        f"Produces | {produces}\n"
    )

    data = {
        "skill_name": name,
        "skill_md_lines": len(skill_md.splitlines()),
        "card_md_bytes": len(card_md.encode("utf-8")),
        "card_ascii": card_md.isascii(),
        "skill_md": skill_md,
        "card_md": card_md,
    }
    sigs = [make_signature("skill_scaffold", name, {"skill_md_lines": data["skill_md_lines"]})]
    return make_envelope(
        target_path=source_label,
        detected_kind="skill_scaffold_draft",
        facets={"skill_scaffold": make_facet("skill_scaffold", data, coverage=CoverageDeclaration.complete("skill_scaffold"), item_count=1)},
        signatures=sigs,
        sha256=sha256_hex(skill_md + card_md),
    )
