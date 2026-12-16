"""Tamper-evident ``stylo_core.bundle/2`` packing & declarative KG triple exports."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any, Callable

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


@dataclass(frozen=True, slots=True)
class _TripleSpec:
    facet: str
    required_key: str
    predicate: str
    subject_fn: Callable[[str, dict[str, Any]], str]
    object_fn: Callable[[dict[str, Any]], str]
    inferred: bool | Callable[[dict[str, Any]], bool]


def _root_subject(root: str, _data: dict[str, Any]) -> str:
    return root


def _extract_trust_score(vr: dict[str, Any]) -> dict[str, Any]:
    return vr.get("trust_score") if isinstance(vr.get("trust_score"), dict) else {}


_FACET_TRIPLE_SPECS: tuple[_TripleSpec, ...] = (
    _TripleSpec(
        facet="records_ingest",
        required_key="record_count",
        predicate="records_ingested_count",
        subject_fn=_root_subject,
        object_fn=lambda d: str(d["record_count"]),
        inferred=False,
    ),
    _TripleSpec(
        facet="fingerprint",
        required_key="type_token_ratio",
        predicate="linguistic_ttr",
        subject_fn=_root_subject,
        object_fn=lambda d: str(d["type_token_ratio"]),
        inferred=False,
    ),
    _TripleSpec(
        facet="stylometry",
        required_key="top_candidate",
        predicate="top_author_candidate",
        subject_fn=_root_subject,
        object_fn=lambda d: str(d["top_candidate"]),
        inferred=True,
    ),
    _TripleSpec(
        facet="stylometry",
        required_key="shift_detected",
        predicate="rolling_delta_shift_detected",
        subject_fn=_root_subject,
        object_fn=lambda d: str(d["shift_detected"]).lower(),
        inferred=True,
    ),
    _TripleSpec(
        facet="stylometry",
        required_key="suspect_author_id",
        predicate="impostors_verification",
        subject_fn=lambda _r, d: str(d["suspect_author_id"]),
        object_fn=lambda d: f"verified={d.get('verified')};confidence={d.get('confidence')}",
        inferred=True,
    ),
    _TripleSpec(
        facet="watermarks",
        required_key="status",
        predicate="watermark_scan_status",
        subject_fn=_root_subject,
        object_fn=lambda d: str(d["status"]),
        inferred=lambda d: bool(d.get("provider_signature") and not d.get("has_invisible_markers")),
    ),
    _TripleSpec(
        facet="rhetoric_logic",
        required_key="contradiction_count",
        predicate="claim_contradictions_found",
        subject_fn=_root_subject,
        object_fn=lambda d: str(d["contradiction_count"]),
        inferred=False,
    ),
)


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
    """Project verified stylometry, watermark, veracity, records & contradiction findings into ``kg_triples/1``."""
    root = str(bundle.get("bundle_id") or "stylo:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}

        for spec in _FACET_TRIPLE_SPECS:
            fdata = (facets.get(spec.facet) or {}).get("data") or {}
            if spec.required_key in fdata:
                inferred_flag = spec.inferred(fdata) if callable(spec.inferred) else spec.inferred
                triples.append({
                    "subject": spec.subject_fn(root, fdata),
                    "predicate": spec.predicate,
                    "object": spec.object_fn(fdata),
                    "provenance": ev_id,
                    "inferred": bool(inferred_flag),
                })

        vr_data = (facets.get("veracity") or {}).get("data") or {}
        ts = _extract_trust_score(vr_data)
        if "label" in ts:
            triples.append({
                "subject": root,
                "predicate": "epistemic_trust_classification",
                "object": f"{ts['label']} (NTS={ts.get('nts')})",
                "provenance": ev_id,
                "inferred": True,
            })

        rec_data = (facets.get("records_ingest") or {}).get("data") or {}
        for ent in rec_data.get("entities") or []:
            triples.append({"subject": root, "predicate": "analyzed_entity", "object": f"entity:{ent}", "provenance": ev_id, "inferred": False})
        for auth in rec_data.get("authors") or []:
            triples.append({"subject": root, "predicate": "analyzed_author", "object": f"person:{auth}", "provenance": ev_id, "inferred": False})
        for dom in rec_data.get("domains") or []:
            triples.append({"subject": root, "predicate": "analyzed_domain", "object": f"domain:{dom}", "provenance": ev_id, "inferred": False})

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
