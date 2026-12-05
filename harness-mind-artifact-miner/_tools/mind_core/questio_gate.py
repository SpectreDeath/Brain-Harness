"""Aquinas-style Questio dialectical reflection gate before irreversible architecture changes."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def evaluate_questio_gate(questio: dict[str, Any], *, source_label: str = "mind:questio") -> dict[str, Any]:
    """Validate Objections, Sed Contra, Respondeo, and ReplyToObjections completeness before release."""
    if not isinstance(questio, dict) or not questio.get("question"):
        raise TargetFailure("malformed", "Questio requires a 'question' field", operation="evaluate_questio_gate")

    objections = questio.get("objections") or []
    sed_contra = str(questio.get("sed_contra") or "").strip()
    respondeo = str(questio.get("respondeo") or "").strip()
    replies = questio.get("replies") or []

    defects: list[str] = []
    if not isinstance(objections, list) or not objections:
        defects.append("missing_objections")
    if not sed_contra:
        defects.append("missing_sed_contra")
    if len(respondeo) < 20:
        defects.append("insufficient_respondeo")
    if not isinstance(replies, list) or len(replies) < len(objections):
        defects.append("unanswered_objections")

    approved = len(defects) == 0
    data = {
        "question": str(questio["question"]).strip(),
        "objection_count": len(objections) if isinstance(objections, list) else 0,
        "reply_count": len(replies) if isinstance(replies, list) else 0,
        "has_sed_contra": bool(sed_contra),
        "defects": defects,
        "approved": approved,
    }
    sigs = [make_signature("questio_gate", data["question"][:64], {"approved": approved})]
    return make_envelope(
        target_path=source_label,
        detected_kind="questio_reflection_gate",
        facets={"questio_gate": make_facet("questio_gate", data, coverage=CoverageDeclaration.complete("questio_gate"), item_count=len(objections) if isinstance(objections, list) else 0)},
        signatures=sigs,
        sha256=sha256_hex(f"{data['question']}:{approved}:{len(defects)}"),
    )
