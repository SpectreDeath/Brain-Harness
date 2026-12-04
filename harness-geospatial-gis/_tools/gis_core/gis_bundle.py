"""Tamper-evident gis_core.bundle/2 packing, GeoJSON/KG triple exports & ICM cards."""

from __future__ import annotations

import json
from typing import Any

from .envelope import canonical_json, evidence_id, sha256_hex
from .io_guard import TargetFailure, sanitize_path, utc_now_iso

GIS_BUNDLE_SCHEMA = "gis_core.bundle/2"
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
    return "gisb:" + sha256_hex(canonical_json(core_body))


def pack_gis_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "gis-case", notes: str = "") -> dict[str, Any]:
    verified: list[dict[str, Any]] = []
    for env in envelopes:
        verify_envelope_integrity(env)
        verified.append(env)
    core_body = {
        "schema": GIS_BUNDLE_SCHEMA,
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "notes": notes,
        "envelope_count": len(verified),
        "evidence_ids": [e["evidence_id"] for e in verified],
        "envelopes": verified,
    }
    return {**core_body, "bundle_id": _bundle_checksum(core_body)}


def inspect_gis_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    if not isinstance(bundle, dict) or bundle.get("schema") != GIS_BUNDLE_SCHEMA:
        raise TargetFailure("malformed", "Not a gis_core.bundle/2 payload", operation="inspect_gis_bundle")
    envelopes = bundle.get("envelopes") or []
    if verify:
        expected_bid = _bundle_checksum({k: v for k, v in bundle.items() if k != "bundle_id"})
        if bundle.get("bundle_id") != expected_bid:
            raise TargetFailure("integrity", "Bundle checksum mismatch", operation="inspect_gis_bundle", integrity_check="bundle_id")
        for env in envelopes:
            verify_envelope_integrity(env)
    return {
        "schema": GIS_BUNDLE_SCHEMA,
        "bundle_id": bundle.get("bundle_id"),
        "case_id": bundle.get("case_id"),
        "envelope_count": len(envelopes),
        "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
        "evidence_ids": [e.get("evidence_id") for e in envelopes],
    }


def export_knowledge_graph_triples(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Emit ``gis_core.kg_triples/1`` triples for ``harness-knowledge-graph``."""
    if isinstance(bundle_or_envelopes, dict) and bundle_or_envelopes.get("schema") == GIS_BUNDLE_SCHEMA:
        envs = bundle_or_envelopes.get("envelopes") or []
        root = str(bundle_or_envelopes.get("bundle_id") or "gis:bundle")
    elif isinstance(bundle_or_envelopes, list):
        envs = bundle_or_envelopes
        root = "gis:collection"
    else:
        envs = [bundle_or_envelopes]
        root = str(bundle_or_envelopes.get("evidence_id") or "gis:env")

    triples: list[dict[str, Any]] = []
    for env in envs:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        hygiene = (facets.get("geojson_hygiene") or {}).get("data") or {}
        if hygiene.get("bbox"):
            triples.append({"subject": root, "predicate": "covers_bbox", "object": json.dumps(hygiene["bbox"]), "provenance": ev_id, "inferred": False})
        norm_fc = (facets.get("normalized_features") or {}).get("data") or {}
        for feat in (norm_fc.get("features") or [])[:50]:
            props = feat.get("properties") or {}
            tgt = sanitize_path(str(props.get("target") or props.get("name") or "feature"))
            triples.append({"subject": root, "predicate": "locates_feature", "object": tgt, "provenance": ev_id, "inferred": False})
        prox = (facets.get("proximity_hypotheses") or {}).get("data") or {}
        for alert in (prox.get("alerts") or [])[:50]:
            triples.append({"subject": f"track:{alert['track_id']}", "predicate": "near_infrastructure", "object": f"site:{alert['site_id']}", "provenance": ev_id, "inferred": True})

    return {"schema": "gis_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    raw_bytes = len(canonical_json(payload).encode("utf-8"))
    if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
        return payload
    if payload.get("schema") == GIS_BUNDLE_SCHEMA:
        return {**inspect_gis_bundle(payload, verify=False), "budget_truncated": True, "full_bytes": raw_bytes}
    return payload
