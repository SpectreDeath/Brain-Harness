"""Tamper-evident OSINT case bundles (evidence_format=2) & KG/GeoJSON/Isnad interchange bridges."""

from __future__ import annotations

from collections.abc import Sequence
import json
from typing import Any

from .envelope import canonical_json, evidence_id as compute_evidence_id, sha256_hex
from .io_guard import BudgetExceededError, TargetFailure, sanitize_path

DEFAULT_AGENT_RESULT_BUDGET_BYTES = 32 * 1024
MIN_AGENT_RESULT_BUDGET_BYTES = 4096
CASE_BUNDLE_SCHEMA = "osint_core.case_bundle/2"


def _json_byte_size(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    """Verify ``evidence_id`` over the canonical envelope body (schema, artifact, facets, signatures, provider)."""
    if not isinstance(envelope, dict):
        raise TargetFailure("malformed", "envelope must be a JSON object", format="envelope")
    required = ("schema", "artifact", "facets", "signatures", "provider")
    missing = [k for k in required if k not in envelope]
    if missing:
        raise TargetFailure(
            "integrity",
            f"envelope missing fields for integrity check: {', '.join(missing)}",
            format="envelope",
            integrity_check="evidence_id_sha256",
        )
    body = {k: envelope[k] for k in required}
    expected = compute_evidence_id(body)
    recorded = envelope.get("evidence_id")
    if recorded != expected:
        raise TargetFailure(
            "integrity",
            f"envelope evidence_id mismatch (expected {expected}, got {recorded!r})",
            format="envelope",
            integrity_check="evidence_id_sha256",
        )


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return "case:" + sha256_hex(canonical_json(core_body))


def pack_case_bundle(
    envelopes: Sequence[dict[str, Any]],
    *,
    case_metadata: dict[str, Any] | None = None,
    verify_integrity: bool = True,
) -> dict[str, Any]:
    """Pack multiple OSINT evidence envelopes into a tamper-evident ``evidence_format: 2`` case bundle."""
    if not envelopes:
        raise TargetFailure("selection", "pack_case_bundle requires at least one envelope", format="case_bundle")
    entries: list[dict[str, Any]] = []
    for env in envelopes:
        if verify_integrity:
            verify_envelope_integrity(env)
        art = env.get("artifact") or {}
        entries.append({
            "evidence_id": env.get("evidence_id"),
            "artifact_sha256": art.get("sha256"),
            "detected_kind": art.get("detected_kind"),
            "target": sanitize_path(str(art.get("path") or "")),
            "source_provenance": env.get("source_provenance") or {},
            "envelope": env,
        })

    core_body = {
        "schema": CASE_BUNDLE_SCHEMA,
        "evidence_format": 2,
        "entry_count": len(entries),
        "case_metadata": dict(case_metadata or {}),
        "entries": entries,
    }
    return {**core_body, "bundle_id": _bundle_checksum(core_body)}


def inspect_case_bundle(
    bundle: dict[str, Any],
    *,
    kind: str | None = None,
    sha256: str | None = None,
    evidence_id_filter: str | None = None,
    verify_integrity: bool = True,
) -> dict[str, Any]:
    """Verify bundle + per-entry integrity and filter entries by kind, SHA-256 prefix, or evidence_id."""
    if not isinstance(bundle, dict) or bundle.get("evidence_format") != 2 or not isinstance(bundle.get("entries"), list):
        raise TargetFailure("malformed", "target is not a valid evidence_format=2 OSINT case bundle", format="case_bundle")

    entries = bundle["entries"]
    if verify_integrity:
        core_body = {
            "schema": bundle.get("schema", CASE_BUNDLE_SCHEMA),
            "evidence_format": 2,
            "entry_count": bundle.get("entry_count", len(entries)),
            "case_metadata": bundle.get("case_metadata") if isinstance(bundle.get("case_metadata"), dict) else {},
            "entries": entries,
        }
        expected_id = _bundle_checksum(core_body)
        if bundle.get("bundle_id") != expected_id:
            raise TargetFailure("integrity", f"case bundle_id mismatch (expected {expected_id})", format="case_bundle", integrity_check="bundle_id_sha256")
        for idx, entry in enumerate(entries):
            if not isinstance(entry, dict) or not isinstance(entry.get("envelope"), dict):
                raise TargetFailure("malformed", f"bundle entry {idx} missing envelope object", format="case_bundle")
            verify_envelope_integrity(entry["envelope"])
            if entry.get("evidence_id") != entry["envelope"].get("evidence_id"):
                raise TargetFailure("integrity", f"bundle entry {idx} evidence_id disagrees with embedded envelope", format="case_bundle", integrity_check="evidence_id_sha256")

    sha_q = sha256.lower() if sha256 else None
    matched: list[dict[str, Any]] = []
    for entry in entries:
        if kind is not None and entry.get("detected_kind") != kind:
            continue
        if sha_q is not None and not str(entry.get("artifact_sha256") or "").lower().startswith(sha_q):
            continue
        if evidence_id_filter is not None and entry.get("evidence_id") != evidence_id_filter:
            continue
        matched.append(entry)

    if evidence_id_filter is not None and not matched:
        raise TargetFailure("selection", f"evidence_id {evidence_id_filter!r} not found in case bundle", format="case_bundle")

    return {
        "schema": bundle.get("schema", CASE_BUNDLE_SCHEMA),
        "evidence_format": 2,
        "bundle_id": bundle.get("bundle_id"),
        "case_metadata": bundle.get("case_metadata") or {},
        "total_entries": len(entries),
        "matched_count": len(matched),
        "entries": matched,
    }


def summarize_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    facets_summary = {
        k: {
            "state": v.get("state"),
            "availability": v.get("availability"),
            "coverage": v.get("coverage"),
            "item_count": len(v.get("data")) if isinstance(v.get("data"), (list, dict)) else (1 if v.get("data") is not None else 0),
        }
        for k, v in sorted((envelope.get("facets") or {}).items())
    }
    return {
        "schema": envelope.get("schema"),
        "parent_evidence_id": envelope.get("evidence_id"),
        "artifact": envelope.get("artifact"),
        "source_provenance": envelope.get("source_provenance"),
        "facets_summary": facets_summary,
        "signature_count": len(envelope.get("signatures") or []),
    }


def deliver_budgeted_result(
    payload: dict[str, Any],
    *,
    detail: str = "auto",
    max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES,
) -> dict[str, Any]:
    """Respect agent-result byte budgets, downgrading to compact summary when ``detail='auto'`` or ``'summary'``."""
    if detail not in {"auto", "summary", "complete"}:
        raise TargetFailure("selection", f"invalid detail {detail!r}", format="delivery")
    if max_result_bytes < MIN_AGENT_RESULT_BUDGET_BYTES:
        raise TargetFailure("selection", f"max_result_bytes must be >= {MIN_AGENT_RESULT_BUDGET_BYTES}", format="delivery")

    complete_bytes = _json_byte_size(payload)
    if detail == "complete" or (detail == "auto" and complete_bytes <= max_result_bytes):
        return payload

    if payload.get("evidence_format") == 2 and isinstance(payload.get("entries"), list):
        compact_entries = [
            {
                "evidence_id": e.get("evidence_id"),
                "artifact_sha256": e.get("artifact_sha256"),
                "detected_kind": e.get("detected_kind"),
                "target": e.get("target"),
                "envelope_summary": summarize_envelope(e["envelope"]),
            }
            for e in payload["entries"]
        ]
        compact = {
            **{k: v for k, v in payload.items() if k != "entries"},
            "delivery_mode": "summary",
            "complete_bytes": complete_bytes,
            "agent_result_budget_bytes": max_result_bytes,
            "entries": compact_entries,
        }
    else:
        compact = {
            "delivery_mode": "summary",
            "complete_bytes": complete_bytes,
            "agent_result_budget_bytes": max_result_bytes,
            "summary": summarize_envelope(payload),
        }

    compact_bytes = _json_byte_size(compact)
    if compact_bytes > max_result_bytes:
        raise BudgetExceededError("max_result_bytes", max_result_bytes, compact_bytes, operation="delivery")
    return compact


def _iter_envelopes(envelope_or_bundle: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    if envelope_or_bundle.get("evidence_format") == 2 and isinstance(envelope_or_bundle.get("entries"), list):
        return [e["envelope"] for e in envelope_or_bundle["entries"] if isinstance(e, dict) and isinstance(e.get("envelope"), dict)], str(envelope_or_bundle.get("bundle_id") or "")
    return [envelope_or_bundle], None


def export_knowledge_graph_triples(envelope_or_bundle: dict[str, Any]) -> dict[str, Any]:
    """Emit (subject, predicate, object, provenance, inferred) triples for harness-knowledge-graph / ontology-spider."""
    envelopes, bundle_id = _iter_envelopes(envelope_or_bundle)
    triples: list[dict[str, Any]] = []
    first_subj = "artifact:unknown"

    for idx, env in enumerate(envelopes):
        art = env.get("artifact") or {}
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        subj = f"artifact:{art.get('sha256') or sanitize_path(str(art.get('path') or 'unknown'))}"
        if idx == 0:
            first_subj = subj
        if bundle_id:
            triples.append({"subject": bundle_id, "predicate": "contains_artifact", "object": subj, "provenance": ev_id, "inferred": False})
        triples.append({"subject": subj, "predicate": "has_kind", "object": str(art.get("detected_kind") or "unknown"), "provenance": ev_id, "inferred": False})

        facets = env.get("facets") or {}
        ind = (facets.get("osint_indicators") or {}).get("data") or {}
        for dom in (ind.get("domains") or [])[:50]:
            triples.append({"subject": subj, "predicate": "mentions_domain", "object": dom, "provenance": ev_id, "inferred": False})
        for h in (ind.get("social_handles") or [])[:50]:
            triples.append({"subject": subj, "predicate": "mentions_handle", "object": f"{h['platform']}:{h['handle']}", "provenance": ev_id, "inferred": False})
        ct = (facets.get("ct_certificates") or {}).get("data") or {}
        for sub in (ct.get("unique_subdomains") or [])[:50]:
            triples.append({"subject": subj, "predicate": "observed_ct_hostname", "object": sub, "provenance": ev_id, "inferred": False})
        piv = (facets.get("entity_pivots") or {}).get("data") or {}
        for p in (piv.get("pivots") or [])[:100]:
            for peid in p.get("evidence_ids") or []:
                triples.append({"subject": f"pivot:{p['pivot_type']}:{p['value']}", "predicate": "correlates_evidence", "object": peid, "provenance": ev_id, "inferred": True})

    return {"schema": "osint_core.kg_triples/1", "subject": bundle_id or first_subj, "triple_count": len(triples), "triples": triples}


def export_geospatial_geojson(envelope_or_bundle: dict[str, Any]) -> dict[str, Any]:
    """Emit GeoJSON FeatureCollection from EXIF GPS coordinates for harness-geospatial-gis / gods-eye-view."""
    envelopes, bundle_id = _iter_envelopes(envelope_or_bundle)
    features: list[dict[str, Any]] = []
    for env in envelopes:
        art = env.get("artifact") or {}
        gps = ((env.get("facets") or {}).get("gps_coordinates") or {}).get("data") or {}
        if isinstance(gps, dict) and gps.get("latitude") is not None and gps.get("longitude") is not None:
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(gps["longitude"]), float(gps["latitude"])]},
                "properties": {
                    "target": sanitize_path(str(art.get("path") or "")),
                    "evidence_id": env.get("evidence_id"),
                    "altitude_m": gps.get("altitude_m"),
                    "source_mode": (env.get("source_provenance") or {}).get("source_mode"),
                },
            })
    return {"type": "FeatureCollection", "bundle_id": bundle_id, "features": features}


def export_isnad_claims(envelope_or_bundle: dict[str, Any]) -> dict[str, Any]:
    """Project verified primary observations vs inferred pivots into an Isnad claim ledger."""
    envelopes, bundle_id = _iter_envelopes(envelope_or_bundle)
    claims: list[dict[str, Any]] = []
    idx = 1
    for env in envelopes:
        art = env.get("artifact") or {}
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        prov = env.get("source_provenance") or {}
        claims.append({
            "claim_id": f"OSINT-{idx:03d}",
            "proposition": f"Observed {art.get('detected_kind')}: {art.get('summary')} ({sanitize_path(str(art.get('path') or ''))})",
            "primary_source": f"{ev_id} ({prov.get('source_mode', 'offline_capture')})",
            "lineage_status": "VERIFIED",
        })
        idx += 1
        ws = ((env.get("facets") or {}).get("web_surface") or {}).get("data") or {}
        for tech in ws.get("tech_fingerprints") or []:
            claims.append({
                "claim_id": f"OSINT-{idx:03d}",
                "proposition": f"Inferred technology {tech['technology']} from {tech['evidence']}",
                "primary_source": ev_id,
                "lineage_status": "HYPOTHESIS [UNVERIFIED]",
            })
            idx += 1
        piv = ((env.get("facets") or {}).get("entity_pivots") or {}).get("data") or {}
        for p in piv.get("pivots") or []:
            claims.append({
                "claim_id": f"OSINT-{idx:03d}",
                "proposition": f"Entity pivot hypothesis ({p['pivot_type']}={p['value']}): {p['basis']}",
                "primary_source": ", ".join(p.get("evidence_ids") or [ev_id]),
                "lineage_status": "HYPOTHESIS [UNVERIFIED]",
            })
            idx += 1
    return {"schema": "osint_core.isnad_ledger/1", "bundle_id": bundle_id, "claim_count": len(claims), "claims": claims}
