"""Tamper-evident ``stylo_core.bundle/2`` packing & KG triple exports."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import (  # noqa: E402
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    bundle_checksum,
    deliver_budgeted_result as _deliver_budgeted_contract,
    inspect_standard_bundle,
    pack_standard_bundle,
    verify_envelope_integrity as _verify_envelope_contract,
)
from .io_guard import TargetFailure  # noqa: E402

STYLO_BUNDLE_SCHEMA = "stylo_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("stylob", core_body)


def pack_stylo_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "stylo-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(
        envelopes,
        schema=STYLO_BUNDLE_SCHEMA,
        prefix="stylob",
        case_id=case_id,
        notes=notes,
        error_cls=TargetFailure,
    )


def inspect_stylo_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(
        bundle,
        expected_schema=STYLO_BUNDLE_SCHEMA,
        prefix="stylob",
        verify=verify,
        operation="inspect_stylo_bundle",
        error_cls=TargetFailure,
    )


def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    """Project verified stylometry, watermark, veracity, and contradiction findings into ``kg_triples/1``."""
    root = str(bundle.get("bundle_id") or "stylo:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}

        fp = (facets.get("fingerprint") or {}).get("data") or {}
        if "type_token_ratio" in fp:
            triples.append({
                "subject": root,
                "predicate": "linguistic_ttr",
                "object": str(fp["type_token_ratio"]),
                "provenance": ev_id,
                "inferred": False,
            })

        st = (facets.get("stylometry") or {}).get("data") or {}
        if "top_candidate" in st:
            triples.append({
                "subject": root,
                "predicate": "top_author_candidate",
                "object": str(st["top_candidate"]),
                "provenance": ev_id,
                "inferred": True,
            })
        if "shift_detected" in st:
            triples.append({
                "subject": root,
                "predicate": "rolling_delta_shift_detected",
                "object": str(st["shift_detected"]).lower(),
                "provenance": ev_id,
                "inferred": True,
            })
        if "suspect_author_id" in st:
            triples.append({
                "subject": str(st["suspect_author_id"]),
                "predicate": "impostors_verification",
                "object": f"verified={st.get('verified')};confidence={st.get('confidence')}",
                "provenance": ev_id,
                "inferred": True,
            })

        wm = (facets.get("watermarks") or {}).get("data") or {}
        if "status" in wm:
            triples.append({
                "subject": root,
                "predicate": "watermark_scan_status",
                "object": str(wm["status"]),
                "provenance": ev_id,
                "inferred": bool(wm.get("provider_signature") and not wm.get("has_invisible_markers")),
            })

        vr = (facets.get("veracity") or {}).get("data") or {}
        ts = vr.get("trust_score") or {}
        if "label" in ts:
            triples.append({
                "subject": root,
                "predicate": "epistemic_trust_classification",
                "object": f"{ts['label']} (NTS={ts.get('nts')})",
                "provenance": ev_id,
                "inferred": True,
            })

        rl = (facets.get("rhetoric_logic") or {}).get("data") or {}
        if "contradiction_count" in rl:
            triples.append({
                "subject": root,
                "predicate": "claim_contradictions_found",
                "object": str(rl["contradiction_count"]),
                "provenance": ev_id,
                "inferred": False,
            })

    return {"schema": "stylo_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(
    payload: dict[str, Any],
    *,
    detail: str = "auto",
    max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES,
) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=STYLO_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_stylo_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
