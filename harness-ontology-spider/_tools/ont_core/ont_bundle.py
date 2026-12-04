"""Tamper-evident ont_core.bundle/2 packing, KG triple exports & ICM system_map cards."""

from __future__ import annotations

from typing import Any

from .envelope import canonical_json, evidence_id, sha256_hex
from .io_guard import TargetFailure, sanitize_path, utc_now_iso

ONT_BUNDLE_SCHEMA = "ont_core.bundle/2"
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
    return "ontb:" + sha256_hex(canonical_json(core_body))


def pack_ont_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "ont-case", notes: str = "") -> dict[str, Any]:
    verified: list[dict[str, Any]] = []
    for env in envelopes:
        verify_envelope_integrity(env)
        verified.append(env)
    core_body = {
        "schema": ONT_BUNDLE_SCHEMA,
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "notes": notes,
        "envelope_count": len(verified),
        "evidence_ids": [e["evidence_id"] for e in verified],
        "envelopes": verified,
    }
    return {**core_body, "bundle_id": _bundle_checksum(core_body)}


def inspect_ont_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    if not isinstance(bundle, dict) or bundle.get("schema") != ONT_BUNDLE_SCHEMA:
        raise TargetFailure("malformed", "Not an ont_core.bundle/2 payload", operation="inspect_ont_bundle")
    envelopes = bundle.get("envelopes") or []
    if verify:
        expected_bid = _bundle_checksum({k: v for k, v in bundle.items() if k != "bundle_id"})
        if bundle.get("bundle_id") != expected_bid:
            raise TargetFailure("integrity", "Bundle checksum mismatch", operation="inspect_ont_bundle", integrity_check="bundle_id")
        for env in envelopes:
            verify_envelope_integrity(env)
    return {
        "schema": ONT_BUNDLE_SCHEMA,
        "bundle_id": bundle.get("bundle_id"),
        "case_id": bundle.get("case_id"),
        "envelope_count": len(envelopes),
        "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
        "evidence_ids": [e.get("evidence_id") for e in envelopes],
    }


def export_knowledge_graph_triples(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Emit ``ont_core.kg_triples/1`` triples (active SHACL-approved facts + PROV-O edges) for ``harness-knowledge-graph``."""
    if isinstance(bundle_or_envelopes, dict) and bundle_or_envelopes.get("schema") == ONT_BUNDLE_SCHEMA:
        envs = bundle_or_envelopes.get("envelopes") or []
        root = str(bundle_or_envelopes.get("bundle_id") or "ont:bundle")
    elif isinstance(bundle_or_envelopes, list):
        envs = bundle_or_envelopes
        root = "ont:collection"
    else:
        envs = [bundle_or_envelopes]
        root = str(bundle_or_envelopes.get("evidence_id") or "ont:env")

    triples: list[dict[str, Any]] = []
    for env in envs:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        shacl = (facets.get("shacl_af_filter") or {}).get("data") or {}
        for t in (shacl.get("allowed_triples") or [])[:100]:
            triples.append({
                "subject": t["subject"],
                "predicate": t["predicate"],
                "object": t["object"],
                "provenance": ev_id,
                "inferred": bool(t.get("inferred", False)),
            })
        provo = (facets.get("provo_named_graphs") or {}).get("data") or {}
        for pe in (provo.get("prov_edges") or [])[:50]:
            triples.append({
                "subject": pe["subject"],
                "predicate": pe["predicate"],
                "object": pe["object"],
                "provenance": ev_id,
                "inferred": pe.get("graph") == "urn:graph:inferred",
            })

    return {"schema": "ont_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def render_system_map_markdown(report: dict[str, Any]) -> str:
    case_id = sanitize_path(str(report.get("case_id") or "ont-pipeline"))
    dlg = report.get("dialog_summary") or {}
    shacl = report.get("shacl_summary") or {}
    provo = report.get("provo_summary") or {}
    return "\n".join([
        "---",
        f"title: Formal Ontology Reasoning Run ({case_id})",
        "status: verified",
        f"description: .dialog closure, Laya entropy, SHACL-AF filtering, and PROV-O trace for {case_id}.",
        "---",
        "",
        f"# Formal Ontology Reasoning Run ({case_id})",
        "",
        f"- **Bundle ID:** `{report.get('bundle_id', 'unknown')}`",
        f"- **.dialog Reachable Nodes:** `{dlg.get('reachable_count', 0)}` (cycles blocked: `{dlg.get('cycles_detected', 0)}`)",
        f"- **SHACL-AF Filter:** allowed=`{shacl.get('allowed_count', 0)}`, blocked=`{shacl.get('blocked_count', 0)}`",
        f"- **PROV-O Named Graphs:** observed=`{provo.get('observed_count', 0)}`, inferred=`{provo.get('inferred_count', 0)}`",
        "",
        "## Check",
        "Run `harness icm audit .` and `harness icm links .`.",
        "",
    ])


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    raw_bytes = len(canonical_json(payload).encode("utf-8"))
    if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
        return payload
    if payload.get("schema") == ONT_BUNDLE_SCHEMA:
        return {**inspect_ont_bundle(payload, verify=False), "budget_truncated": True, "full_bytes": raw_bytes}
    return payload
