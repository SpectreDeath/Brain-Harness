"""Tamper-evident kg_core.bundle/2 packing, byte-budget paging, Cypher/SQL/Mermaid exports & ICM cards."""

from __future__ import annotations

import html
from typing import Any

from .envelope import canonical_json, evidence_id, sha256_hex
from .io_guard import TargetFailure, sanitize_path, utc_now_iso

KG_BUNDLE_SCHEMA = "kg_core.bundle/2"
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
        raise TargetFailure(
            "integrity",
            f"Envelope evidence_id mismatch: {ev} != {expected}",
            operation="verify_envelope_integrity",
            integrity_check="evidence_id",
        )


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return "kgb:" + sha256_hex(canonical_json(core_body))


def pack_kg_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "kg-case", notes: str = "") -> dict[str, Any]:
    verified: list[dict[str, Any]] = []
    for env in envelopes:
        verify_envelope_integrity(env)
        verified.append(env)
    core_body = {
        "schema": KG_BUNDLE_SCHEMA,
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "notes": notes,
        "envelope_count": len(verified),
        "evidence_ids": [e["evidence_id"] for e in verified],
        "envelopes": verified,
    }
    return {**core_body, "bundle_id": _bundle_checksum(core_body)}


def inspect_kg_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    if not isinstance(bundle, dict) or bundle.get("schema") != KG_BUNDLE_SCHEMA:
        raise TargetFailure("malformed", "Not a kg_core.bundle/2 payload", operation="inspect_kg_bundle")
    envelopes = bundle.get("envelopes") or []
    if verify:
        expected_bid = _bundle_checksum({k: v for k, v in bundle.items() if k != "bundle_id"})
        if bundle.get("bundle_id") != expected_bid:
            raise TargetFailure("integrity", "Bundle checksum mismatch", operation="inspect_kg_bundle", integrity_check="bundle_id")
        for env in envelopes:
            verify_envelope_integrity(env)
    return {
        "schema": KG_BUNDLE_SCHEMA,
        "bundle_id": bundle.get("bundle_id"),
        "case_id": bundle.get("case_id"),
        "envelope_count": len(envelopes),
        "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
        "evidence_ids": [e.get("evidence_id") for e in envelopes],
    }


def summarize_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    art = envelope.get("artifact") or {}
    facets = envelope.get("facets") or {}
    return {
        "schema": envelope.get("schema"),
        "evidence_id": envelope.get("evidence_id"),
        "artifact": {"path": art.get("path"), "detected_kind": art.get("detected_kind")},
        "facet_states": {k: v.get("state") for k, v in facets.items() if isinstance(v, dict)},
        "signatures": envelope.get("signatures") or [],
    }


def deliver_budgeted_result(
    payload: dict[str, Any],
    *,
    detail: str = "auto",
    max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES,
) -> dict[str, Any]:
    raw_bytes = len(canonical_json(payload).encode("utf-8"))
    if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
        return payload
    if payload.get("schema") == KG_BUNDLE_SCHEMA:
        return {**inspect_kg_bundle(payload, verify=False), "budget_truncated": True, "full_bytes": raw_bytes}
    if payload.get("schema") == "kg_core.envelope/1":
        return {**summarize_envelope(payload), "budget_truncated": True, "full_bytes": raw_bytes}
    return payload


def export_mermaid_graph(fused_envelope: dict[str, Any], *, max_edges: int = 40) -> str:
    """Render an escaped Mermaid flowchart from a ``kg_fusion`` or ``kg_triples`` envelope."""
    facets = fused_envelope.get("facets") or {}
    triples = (
        ((facets.get("fused_graph") or {}).get("data") or {}).get("triples")
        or ((facets.get("normalized_triples") or {}).get("data") or {}).get("triples")
        or []
    )
    node_ids: dict[str, str] = {}

    def _nid(label: str) -> str:
        if label not in node_ids:
            node_ids[label] = f"N{len(node_ids) + 1}"
        return node_ids[label]

    def _esc(text: str) -> str:
        return html.escape(text, quote=True).replace('"', "'")

    lines = ["flowchart LR"]
    for t in triples[:max_edges]:
        s = str(t["subject"])
        p = str(t["predicate"])
        o = str(t["object"])
        sid = _nid(s)
        oid = _nid(o)
        arrow = "-.->" if t.get("inferred") else "-->"
        tag = f"{_esc(p)} [inferred]" if t.get("inferred") else _esc(p)
        lines.append(f'  {sid}["{_esc(s)}"] {arrow}|{tag}| {oid}["{_esc(o)}"]')
    return "\n".join(lines) + "\n"


def export_kg_triples(fused_envelope: dict[str, Any]) -> dict[str, Any]:
    """Emit standardized ``kg_core.kg_triples/1`` payload."""
    facets = fused_envelope.get("facets") or {}
    triples = (
        ((facets.get("fused_graph") or {}).get("data") or {}).get("triples")
        or ((facets.get("normalized_triples") or {}).get("data") or {}).get("triples")
        or []
    )
    out = []
    for t in triples:
        item = {
            "subject": t["subject"],
            "predicate": t["predicate"],
            "object": t["object"],
            "provenance": (t.get("provenances") or [t.get("provenance", "ev:unknown")])[0],
            "inferred": bool(t.get("inferred", False)),
        }
        if t.get("valid_from") is not None:
            item["valid_from"] = t["valid_from"]
        if t.get("valid_to") is not None:
            item["valid_to"] = t["valid_to"]
        out.append(item)
    return {
        "schema": "kg_core.kg_triples/1",
        "subject": fused_envelope.get("evidence_id") or "kg:unknown",
        "triple_count": len(out),
        "triples": out,
    }


def render_concept_markdown(report: dict[str, Any]) -> str:
    """Render an ICM knowledge_bundle concept card summarizing a verified KG pipeline run."""
    case_id = sanitize_path(str(report.get("case_id") or "kg-pipeline"))
    fusion = report.get("fusion_summary") or {}
    ont = report.get("ontology_summary") or {}
    cte = report.get("sql_cte_summary") or {}
    return "\n".join([
        "---",
        f"title: Cross-Harness Knowledge Graph Fusion ({case_id})",
        "status: verified",
        "source_key: kg_gruber_rules",
        "---",
        "",
        f"# Cross-Harness Knowledge Graph Fusion ({case_id})",
        "",
        "## Verbatim Gruber Grounding",
        '- "Definitions and axioms must be logically consistent; inferences must never lead to contradictions." (kg_gruber_rules)',
        '- "An ontology should make as few claims as possible about the world being modeled, giving parties the freedom to specialize and instantiate according to their local needs." (kg_gruber_rules)',
        "",
        "## Pipeline Verification Summary",
        f"- Bundle ID: `{report.get('bundle_id', 'unknown')}`",
        f"- Fused triples: `{fusion.get('total_triples', 0)}` (observed=`{fusion.get('observed_count', 0)}`, inferred=`{fusion.get('inferred_count', 0)}`, cross-harness corroborated=`{fusion.get('cross_harness_corroborated_count', 0)}`)",
        f"- Gruber ontology validation: valid=`{ont.get('valid')}`, errors=`{ont.get('error_count', 0)}`, warnings=`{ont.get('warning_count', 0)}`",
        f"- Recursive SQL CTE verification: rows=`{cte.get('row_count', 0)}`, cycles_blocked=`{cte.get('cycles_blocked', 0)}`, max_depth=`{cte.get('max_depth_observed', 0)}`",
        "",
        "## Check",
        "Run `harness icm quotes .`, `harness icm audit .`, and `harness icm links .`.",
        "",
    ])
