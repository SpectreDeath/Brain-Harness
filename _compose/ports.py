"""Typed interchange port registry, cryptographic verification, and payload extraction for ``_compose``."""

from __future__ import annotations

from typing import Any, Callable

from .contracts import UNSEALED_ENVELOPE_KEYS, verify_bundle_checksum, verify_envelope_integrity
from .io_guard import ComposeFailure, canonical_json, sha256_hex

VALID_PORTS = frozenset({
    "kg_triples/1",
    "bundle/2",
    "envelope/1",
    "sarif/2.1.0",
    "geojson/1",
    "records/1",
    "action_proposal/1",
    "eval_report/1",
    "mcp_gateway/1",
    "pipeline_report/1",
    "json/any",
})


def ports_compatible(produced: str, consumed: str, *, has_extract: bool = False) -> bool:
    """Return True if an upstream output port can connect cleanly to a downstream consumer port."""
    del has_extract  # Retained for caller compatibility; extraction is resolved per output reference.
    if produced not in VALID_PORTS or consumed not in VALID_PORTS:
        return False
    return produced == consumed or consumed == "json/any"


def verify_envelope_checksum(payload: dict[str, Any], *, source_label: str = "<envelope>") -> None:
    """Verify SHA-256 ``evidence_id`` across all sealed fields (excluding unsealed metadata)."""
    verify_envelope_integrity(
        payload,
        required_keys=(),
        unsealed_keys=UNSEALED_ENVELOPE_KEYS,
        error_cls=ComposeFailure,
        operation="verify_envelope_checksum",
        source_label=source_label,
        integrity_check="evidence_id",
    )


def _port_digest(payload: Any) -> str:
    return sha256_hex(canonical_json(payload))


def _validate_json_any(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    if not isinstance(payload, (dict, list)):
        raise ComposeFailure("malformed", f"Expected JSON dict/list for json/any in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {"port": "json/any", "sha256": _port_digest(payload)}


def _require_dict(payload: Any, port: str, source_label: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ComposeFailure("malformed", f"Expected JSON object for {port} in {source_label}", operation="verify_artifact_schema", path=source_label)
    return payload


def _checked_schema_obj(
    payload: Any,
    port: str,
    source_label: str,
    *,
    schema_suffix: str | None = None,
) -> dict[str, Any]:
    obj = _require_dict(payload, port, source_label)
    if schema_suffix is not None:
        schema = obj.get("schema")
        if not isinstance(schema, str) or not schema.strip() or not schema.endswith(schema_suffix):
            raise ComposeFailure("malformed", f"Invalid {port} payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    return obj


def _validate_kg_triples(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    obj = _checked_schema_obj(payload, "kg_triples/1", source_label, schema_suffix="kg_triples/1")
    triples = obj.get("triples")
    if not isinstance(triples, list) or any(not isinstance(t, dict) for t in triples):
        raise ComposeFailure("malformed", f"Invalid kg_triples/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {"port": "kg_triples/1", "sha256": _port_digest(obj), "triple_count": len(triples)}


def _validate_bundle(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    obj = _require_dict(payload, "bundle/2", source_label)
    bid = obj.get("bundle_id")
    envelopes = obj.get("envelopes")
    entries = obj.get("entries")
    if not isinstance(bid, str) or not bid or not (isinstance(envelopes, list) or isinstance(entries, list)):
        raise ComposeFailure("malformed", f"Invalid bundle/2 payload in {source_label}", operation="verify_artifact_schema", path=source_label)

    if deep_verify:
        if ":" not in bid:
            raise ComposeFailure("integrity", f"Bundle missing prefix:digest bundle_id in {source_label}", operation="verify_artifact_schema", path=source_label, integrity_check="bundle_id")
        prefix, digest = bid.split(":", 1)
        is_known_hex = len(digest) == 64 and all(c in "0123456789abcdef" for c in digest.lower())
        valid_env_bundle = isinstance(envelopes, list) and prefix.endswith("b")
        valid_case_bundle = isinstance(entries, list) and prefix in ("case", "bnd")
        if not is_known_hex or not (valid_env_bundle or valid_case_bundle):
            raise ComposeFailure("integrity", f"Invalid bundle_id checksum format {bid!r} in {source_label}", operation="verify_artifact_schema", path=source_label, integrity_check="bundle_id")
        verify_bundle_checksum(
            obj,
            expected_prefix=prefix,
            error_cls=ComposeFailure,
            operation="verify_artifact_schema",
            source_label=source_label,
            integrity_check="bundle_id",
        )
        if isinstance(envelopes, list):
            for idx, env in enumerate(envelopes):
                if not isinstance(env, dict) or "schema" not in env or "artifact" not in env:
                    raise ComposeFailure("malformed", f"Invalid inner envelope in {source_label}[{idx}]", operation="verify_artifact_schema", path=source_label)
                verify_envelope_checksum(env, source_label=f"{source_label}[{idx}]")
        if isinstance(entries, list):
            for idx, entry in enumerate(entries):
                if not isinstance(entry, dict) or not isinstance(entry.get("envelope"), dict):
                    raise ComposeFailure("malformed", f"Invalid bundle entry in {source_label}.entries[{idx}]", operation="verify_artifact_schema", path=source_label)
                inner = entry["envelope"]
                if "schema" not in inner or "artifact" not in inner:
                    raise ComposeFailure("malformed", f"Invalid inner envelope in {source_label}.entries[{idx}]", operation="verify_artifact_schema", path=source_label)
                verify_envelope_checksum(inner, source_label=f"{source_label}.entries[{idx}]")

    return {"port": "bundle/2", "sha256": _port_digest(obj), "bundle_id": bid}


def _validate_envelope(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    obj = _require_dict(payload, "envelope/1", source_label)
    ev = obj.get("evidence_id")
    facets = obj.get("facets")
    if not isinstance(ev, str) or not ev.startswith("ev:") or not isinstance(facets, dict):
        raise ComposeFailure("malformed", f"Invalid envelope/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    if deep_verify:
        if "schema" not in obj or "artifact" not in obj:
            raise ComposeFailure("malformed", f"Envelope missing required schema/artifact in {source_label}", operation="verify_artifact_schema", path=source_label)
        verify_envelope_checksum(obj, source_label=source_label)
    return {"port": "envelope/1", "sha256": _port_digest(obj), "evidence_id": ev}


def _validate_sarif(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    obj = _require_dict(payload, "sarif/2.1.0", source_label)
    runs = obj.get("runs")
    if obj.get("version") != "2.1.0" or not isinstance(runs, list):
        raise ComposeFailure("malformed", f"Invalid sarif/2.1.0 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {
        "port": "sarif/2.1.0",
        "sha256": _port_digest(obj),
        "sarif_result_count": sum(len(r.get("results") or []) for r in runs if isinstance(r, dict)),
    }


def _validate_geojson(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    obj = _require_dict(payload, "geojson/1", source_label)
    features = obj.get("features")
    if obj.get("type") != "FeatureCollection" or not isinstance(features, list):
        raise ComposeFailure("malformed", f"Invalid geojson/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {"port": "geojson/1", "sha256": _port_digest(obj), "feature_count": len(features)}


def _validate_pipeline_report(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    obj = _require_dict(payload, "pipeline_report/1", source_label)
    schema = str(obj.get("schema") or "")
    has_case_bundle = bool(obj.get("case_id")) and isinstance(obj.get("bundle"), dict)
    if not (schema.endswith("pipeline_report/1") or has_case_bundle):
        raise ComposeFailure("malformed", f"Invalid pipeline_report/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    if deep_verify and isinstance(obj.get("bundle"), dict):
        _validate_bundle(obj["bundle"], f"{source_label}.bundle", deep_verify=True)
    meta: dict[str, Any] = {"port": "pipeline_report/1", "sha256": _port_digest(obj)}
    if "bundle_id" in obj:
        meta["bundle_id"] = obj["bundle_id"]
    elif isinstance(obj.get("bundle"), dict) and obj["bundle"].get("bundle_id"):
        meta["bundle_id"] = obj["bundle"]["bundle_id"]
    return meta


def _validate_records(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    obj = _checked_schema_obj(payload, "records/1", source_label, schema_suffix="records/1")
    records = obj.get("records")
    if not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
        raise ComposeFailure("malformed", f"Invalid records/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {"port": "records/1", "sha256": _port_digest(obj), "record_count": len(records)}


def _validate_action_proposal(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    obj = _checked_schema_obj(payload, "action_proposal/1", source_label, schema_suffix="action_proposal/1")
    action_id = obj.get("action_id")
    caller = obj.get("caller")
    if not isinstance(action_id, str) or not action_id.strip() or not isinstance(caller, str) or not caller.strip():
        raise ComposeFailure("malformed", f"Invalid action_proposal/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {"port": "action_proposal/1", "sha256": _port_digest(obj), "action_id": action_id}


def _validate_eval_report(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    obj = _checked_schema_obj(payload, "eval_report/1", source_label, schema_suffix="eval_report/1")
    cands = obj.get("candidates")
    if not isinstance(cands, list) or not cands or any(not isinstance(c, dict) for c in cands):
        raise ComposeFailure("malformed", f"Invalid eval_report/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {"port": "eval_report/1", "sha256": _port_digest(obj), "candidate_count": len(cands)}


_VALID_MCP_GW_TRANSPORTS = frozenset({"stdio", "streamable_http", "sse"})
_VALID_MCP_GW_STATUSES = frozenset({"reachable", "unreachable", "quarantined", "bound", "ok", "error"})


def _validate_mcp_gateway(payload: Any, source_label: str, *, deep_verify: bool) -> dict[str, Any]:
    del deep_verify
    obj = _checked_schema_obj(payload, "mcp_gateway/1", source_label, schema_suffix="mcp_gateway/1")
    conn_ref = obj.get("connection_ref")
    transport = obj.get("transport")
    status = obj.get("status")
    read_only = obj.get("read_only")
    bounds = obj.get("bounds")
    if (
        not isinstance(conn_ref, str)
        or not conn_ref.startswith("conn:")
        or len(conn_ref) <= 5
        or transport not in _VALID_MCP_GW_TRANSPORTS
        or status not in _VALID_MCP_GW_STATUSES
        or not isinstance(read_only, bool)
        or not isinstance(bounds, dict)
    ):
        raise ComposeFailure("malformed", f"Invalid mcp_gateway/1 payload in {source_label}", operation="verify_artifact_schema", path=source_label)
    timeout_s = bounds.get("timeout_s")
    max_bytes = bounds.get("max_bytes")
    max_tools = bounds.get("max_tools")
    if (
        isinstance(timeout_s, bool)
        or not isinstance(timeout_s, (int, float))
        or timeout_s <= 0
        or isinstance(max_bytes, bool)
        or not isinstance(max_bytes, int)
        or max_bytes <= 0
        or isinstance(max_tools, bool)
        or not isinstance(max_tools, int)
        or max_tools <= 0
    ):
        raise ComposeFailure("malformed", f"Invalid mcp_gateway/1 bounds in {source_label}", operation="verify_artifact_schema", path=source_label)
    tools = obj.get("tools")
    if tools is not None:
        if not isinstance(tools, list) or any(not isinstance(t, str) for t in tools) or len(tools) > max_tools:
            raise ComposeFailure("malformed", f"Invalid mcp_gateway/1 tools list in {source_label}", operation="verify_artifact_schema", path=source_label)
    response = obj.get("response")
    if response is not None and not isinstance(response, dict):
        raise ComposeFailure("malformed", f"Invalid mcp_gateway/1 response in {source_label}", operation="verify_artifact_schema", path=source_label)
    return {
        "port": "mcp_gateway/1",
        "sha256": _port_digest(obj),
        "connection_ref": conn_ref,
        "status": status,
    }


_PortValidator = Callable[..., dict[str, Any]]
_PORT_VALIDATORS: dict[str, _PortValidator] = {
    "json/any": _validate_json_any,
    "kg_triples/1": _validate_kg_triples,
    "bundle/2": _validate_bundle,
    "envelope/1": _validate_envelope,
    "sarif/2.1.0": _validate_sarif,
    "geojson/1": _validate_geojson,
    "records/1": _validate_records,
    "action_proposal/1": _validate_action_proposal,
    "eval_report/1": _validate_eval_report,
    "mcp_gateway/1": _validate_mcp_gateway,
    "pipeline_report/1": _validate_pipeline_report,
}


def verify_artifact_schema(
    payload: Any,
    expected_port: str,
    *,
    source_label: str = "<artifact>",
    deep_verify: bool = True,
) -> dict[str, Any]:
    """Validate an emitted JSON payload against its declared port schema and optional SHA-256 digests."""
    validator = _PORT_VALIDATORS.get(expected_port)
    if validator is None:
        raise ComposeFailure("unsupported", f"Unknown port schema {expected_port!r}", operation="verify_artifact_schema", path=source_label)
    return validator(payload, source_label, deep_verify=deep_verify)


def extract_port_payload(payload: Any, dot_path: str) -> Any:
    """Navigate dot-separated keys inside a step stdout JSON object (e.g., ``bundle`` or ``facets.fused_graph.data``)."""
    cur: Any = payload
    for seg in dot_path.split("."):
        if not isinstance(cur, dict) or seg not in cur:
            raise ComposeFailure("malformed", f"Missing extracted key {seg!r} in path {dot_path!r}", operation="extract_port_payload")
        cur = cur[seg]
    return cur
