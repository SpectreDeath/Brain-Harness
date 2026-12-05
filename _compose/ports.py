"""Typed interchange port registry, compatibility checks, and payload extraction for ``_compose``."""

from __future__ import annotations

from typing import Any

from .io_guard import ComposeFailure, canonical_json, sha256_hex

VALID_PORTS = frozenset({
    "kg_triples/1",
    "bundle/2",
    "envelope/1",
    "sarif/2.1.0",
    "geojson/1",
    "pipeline_report/1",
    "json/any",
})


def ports_compatible(produced: str, consumed: str, *, has_extract: bool = False) -> bool:
    """Return True if an upstream output port can connect cleanly to a downstream consumer port."""
    if produced not in VALID_PORTS or consumed not in VALID_PORTS:
        return False
    if produced == consumed or consumed == "json/any":
        return True
    if produced == "pipeline_report/1" and has_extract:
        return True
    return False


def verify_artifact_schema(payload: Any, expected_port: str, *, source_label: str = "<artifact>") -> dict[str, Any]:
    """Validate an emitted JSON payload against its declared composition port schema."""
    if expected_port not in VALID_PORTS:
        raise ComposeFailure("unsupported", f"Unknown port schema {expected_port!r}", operation="verify_artifact_schema", path=source_label)

    if expected_port == "json/any":
        if not isinstance(payload, (dict, list)):
            raise ComposeFailure("malformed", f"Expected JSON dict/list for json/any in {source_label}", operation="verify_artifact_schema", path=source_label)
        return {"port": expected_port, "sha256": sha256_hex(canonical_json(payload))}

    if not isinstance(payload, dict):
        raise ComposeFailure("malformed", f"Expected JSON object for {expected_port} in {source_label}", operation="verify_artifact_schema", path=source_label)

    meta: dict[str, Any] = {"port": expected_port, "sha256": sha256_hex(canonical_json(payload))}

    if expected_port == "kg_triples/1":
        schema = str(payload.get("schema") or "")
        triples = payload.get("triples")
        if not isinstance(triples, list) or (schema and not schema.endswith("kg_triples/1")):
            raise ComposeFailure("malformed", f"Invalid kg_triples/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
        meta["triple_count"] = len(triples)
        return meta

    if expected_port == "bundle/2":
        bid = payload.get("bundle_id")
        has_items = isinstance(payload.get("envelopes"), list) or isinstance(payload.get("entries"), list)
        if not isinstance(bid, str) or not bid or not has_items:
            raise ComposeFailure("malformed", f"Invalid bundle/2 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
        meta["bundle_id"] = bid
        return meta

    if expected_port == "envelope/1":
        ev = payload.get("evidence_id")
        facets = payload.get("facets")
        if not isinstance(ev, str) or not ev.startswith("ev:") or not isinstance(facets, dict):
            raise ComposeFailure("malformed", f"Invalid envelope/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
        meta["evidence_id"] = ev
        return meta

    if expected_port == "sarif/2.1.0":
        runs = payload.get("runs")
        if payload.get("version") != "2.1.0" or not isinstance(runs, list):
            raise ComposeFailure("malformed", f"Invalid sarif/2.1.0 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
        meta["sarif_result_count"] = sum(len((r.get("results") or [])) for r in runs if isinstance(r, dict))
        return meta

    if expected_port == "geojson/1":
        if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
            raise ComposeFailure("malformed", f"Invalid geojson/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
        meta["feature_count"] = len(payload["features"])
        return meta

    # pipeline_report/1
    schema = str(payload.get("schema") or "")
    if not (schema.endswith("pipeline_report/1") or ("case_id" in payload and "bundle" in payload)):
        raise ComposeFailure("malformed", f"Invalid pipeline_report/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    if "bundle_id" in payload:
        meta["bundle_id"] = payload["bundle_id"]
    elif isinstance(payload.get("bundle"), dict) and payload["bundle"].get("bundle_id"):
        meta["bundle_id"] = payload["bundle"]["bundle_id"]
    return meta


def extract_port_payload(payload: Any, dot_path: str) -> Any:
    """Navigate dot-separated keys inside a step stdout JSON object (e.g., ``bundle`` or ``facets.fused_graph.data``)."""
    cur: Any = payload
    for seg in dot_path.split("."):
        if not isinstance(cur, dict) or seg not in cur:
            raise ComposeFailure("malformed", f"Missing extracted key {seg!r} in path {dot_path!r}", operation="extract_port_payload")
        cur = cur[seg]
    return cur
