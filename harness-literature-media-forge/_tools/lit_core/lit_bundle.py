"""Tamper-evident lit_core.bundle/2 packing & KG triple exports."""

from __future__ import annotations

from typing import Any

from .envelope import canonical_json, evidence_id, sha256_hex
from .io_guard import TargetFailure, utc_now_iso

LIT_BUNDLE_SCHEMA = "lit_core.bundle/2"
DEFAULT_AGENT_RESULT_BUDGET_BYTES = 16_384


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    required = ("schema", "artifact", "facets", "signatures", "provider", "source_provenance")
    missing = [k for k in required if k not in envelope]
    if missing:
        raise TargetFailure("malformed", f"Envelope missing required keys: {missing}", operation="verify_envelope_integrity")
    ev = envelope.get("evidence_id")
    if not ev:
        raise TargetFailure("integrity", "Envelope missing evidence_id", operation="verify_envelope_integrity")
    core = {k: v for k, v in envelope.items() if k != "evidence_id"}
    expected = evidence_id(core)
    if ev != expected:
        raise TargetFailure("integrity", f"Envelope evidence_id mismatch: {ev} != {expected}", operation="verify_envelope_integrity", integrity_check="evidence_id")


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return "litb:" + sha256_hex(canonical_json(core_body))


def pack_lit_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "lit-case", notes: str = "") -> dict[str, Any]:
    verified: list[dict[str, Any]] = []
    for env in envelopes:
        verify_envelope_integrity(env)
        verified.append(env)
    core_body = {
        "schema": LIT_BUNDLE_SCHEMA,
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "notes": notes,
        "envelope_count": len(verified),
        "evidence_ids": [e["evidence_id"] for e in verified],
        "envelopes": verified,
    }
    return {**core_body, "bundle_id": _bundle_checksum(core_body)}


def inspect_lit_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    if not isinstance(bundle, dict) or bundle.get("schema") != LIT_BUNDLE_SCHEMA:
        raise TargetFailure("malformed", "Not a lit_core.bundle/2 payload", operation="inspect_lit_bundle")
    envelopes = bundle.get("envelopes") or []
    if verify:
        expected_bid = _bundle_checksum({k: v for k, v in bundle.items() if k != "bundle_id"})
        if bundle.get("bundle_id") != expected_bid:
            raise TargetFailure("integrity", "Bundle checksum mismatch", operation="inspect_lit_bundle", integrity_check="bundle_id")
        for env in envelopes:
            verify_envelope_integrity(env)
    return {
        "schema": LIT_BUNDLE_SCHEMA,
        "bundle_id": bundle.get("bundle_id"),
        "case_id": bundle.get("case_id"),
        "envelope_count": len(envelopes),
        "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
        "evidence_ids": [e.get("evidence_id") for e in envelopes],
    }


def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "lit:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        dl = (facets.get("dual_lens") or {}).get("data") or {}
        if "skill_name" in dl:
            triples.append({"subject": root, "predicate": "distilled_literature_skill", "object": str(dl["skill_name"]), "provenance": ev_id, "inferred": False})
        tv = (facets.get("transcript_vault") or {}).get("data") or {}
        if "isnad_status" in tv:
            triples.append({"subject": root, "predicate": "vault_isnad_status", "object": str(tv["isnad_status"]), "provenance": ev_id, "inferred": False})
        tf = (facets.get("isnad_tfidf") or {}).get("data") or {}
        if "link_count" in tf:
            triples.append({"subject": root, "predicate": "cross_brain_tfidf_links", "object": str(tf["link_count"]), "provenance": ev_id, "inferred": True})
    return {"schema": "lit_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    raw_bytes = len(canonical_json(payload).encode("utf-8"))
    if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
        return payload
    if payload.get("schema") == LIT_BUNDLE_SCHEMA:
        return {**inspect_lit_bundle(payload, verify=False), "budget_truncated": True, "full_bytes": raw_bytes}
    return payload
