"""Tamper-evident OSINT case bundles (evidence_format=2) & KG/GeoJSON/Isnad interchange bridges."""

from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path
import sys
from typing import Any
from .ach_matrix import render_ach_markdown_table
from .io_guard import BudgetExceededError, TargetFailure, sanitize_path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import (  # noqa: E402
    UNSEALED_ENVELOPE_KEYS,
    bundle_checksum,
    verify_bundle_checksum,
    verify_envelope_integrity as _verify_envelope_contract,
)

DEFAULT_AGENT_RESULT_BUDGET_BYTES = 32 * 1024
MIN_AGENT_RESULT_BUDGET_BYTES = 4096
CASE_BUNDLE_SCHEMA = "osint_core.case_bundle/2"


def _json_byte_size(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    """Verify ``evidence_id`` over the canonical envelope body (including sealed source_provenance)."""
    _verify_envelope_contract(
        envelope,
        required_keys=("schema", "artifact", "facets", "signatures", "provider", "source_provenance"),
        unsealed_keys=UNSEALED_ENVELOPE_KEYS,
        error_cls=TargetFailure,
        operation="verify_envelope_integrity",
        missing_kind="integrity",
        format_name="envelope",
        integrity_check="evidence_id_sha256",
    )


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("case", core_body)


def load_verified_case_evidence(path: str | Path, *, expected_evidence_id: str | None = None) -> dict[str, Any]:
    """Authenticate a retained OSInt envelope or case bundle file before reuse."""
    p = Path(path)
    if not p.is_file():
        raise TargetFailure("selection", f"retained evidence file not found: {sanitize_path(p)}", path=p)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid retained OSInt JSON: {exc}", format="envelope", path=p) from exc
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "retained OSInt document must be a JSON object", format="envelope", path=p)
    if doc.get("evidence_format") == 2 and isinstance(doc.get("entries"), list):
        for entry in doc["entries"]:
            if not isinstance(entry, dict) or not isinstance(entry.get("envelope"), dict):
                raise TargetFailure("malformed", "bundle entry missing envelope", format="case_bundle", path=p)
            verify_envelope_integrity(entry["envelope"])
            if expected_evidence_id and entry.get("evidence_id") == expected_evidence_id:
                return entry["envelope"]
        if expected_evidence_id:
            raise TargetFailure("selection", f"evidence_id {expected_evidence_id!r} not in bundle", path=p)
        return doc
    verify_envelope_integrity(doc)
    if expected_evidence_id and doc.get("evidence_id") != expected_evidence_id:
        raise TargetFailure(
            "integrity",
            f"retained evidence_id {doc.get('evidence_id')!r} != expected {expected_evidence_id!r}",
            format="envelope",
            path=p,
            integrity_check="evidence_id_sha256",
        )
    return doc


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
        if "entry_count" in bundle and bundle["entry_count"] != len(entries):
            raise TargetFailure("integrity", "bundle entry_count disagrees with entries length", format="case_bundle", integrity_check="bundle_id_sha256")
        verify_bundle_checksum(
            {
                "schema": bundle.get("schema", CASE_BUNDLE_SCHEMA),
                "evidence_format": 2,
                "entry_count": bundle.get("entry_count", len(entries)),
                "case_metadata": bundle.get("case_metadata") if isinstance(bundle.get("case_metadata"), dict) else {},
                "entries": entries,
                "bundle_id": bundle.get("bundle_id"),
            },
            expected_prefix="case",
            error_cls=TargetFailure,
            operation="inspect_case_bundle",
            format_name="case_bundle",
            integrity_check="bundle_id_sha256",
        )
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


def _append_case_record_triples(record: dict[str, Any], prov: str, triples: list[dict[str, Any]]) -> str:
    cid = str(record.get("case_id") or "unknown")
    case_subj = f"case:{cid}"
    created_ts = str(record.get("created_at_utc") or record.get("updated_at_utc") or "").strip() or None
    updated_ts = str(record.get("updated_at_utc") or created_ts or "").strip() or None

    def _emit(
        subj: str,
        pred: str,
        obj: str,
        *,
        valid_from: str | None = None,
        confidence: float | None = None,
    ) -> None:
        item: dict[str, Any] = {"subject": subj, "predicate": pred, "object": obj, "provenance": prov, "inferred": False}
        if valid_from:
            item["valid_from"] = valid_from
        if confidence is not None:
            conf = max(0.0, min(1.0, float(confidence)))
            item["confidence"] = round(conf, 4)
            u = 0.40
            scale = 1.0 - u
            b = round(conf * scale, 4)
            d = round((1.0 - conf) * scale, 4)
            item["opinion"] = {
                "b": b,
                "d": d,
                "u": u,
                "u_basis": "assumed_fixed",
                "a": 0.5,
                "projected_p": round(b + 0.5 * u, 4),
                "claim_type": "case_entity",
            }
        triples.append(item)

    if record.get("status"):
        _emit(case_subj, "has_status", str(record["status"]), valid_from=updated_ts)
    for tag in record.get("tags") or []:
        t = str(tag).strip()
        if t:
            _emit(case_subj, "has_tag", t, valid_from=created_ts)
    for ev in (record.get("evidence") or [])[:100]:
        if isinstance(ev, dict):
            ref = str(ev.get("evidence_ref") or sanitize_path(str(ev.get("path") or ""))).strip()
            if ref:
                _emit(case_subj, "cites_evidence", ref, valid_from=str(ev.get("added_at_utc") or created_ts or "").strip() or None)
    for cl in (record.get("cloud_links") or [])[:50]:
        if isinstance(cl, dict):
            uri = str(cl.get("canonical_uri") or cl.get("remote_id") or "").strip()
            if uri:
                _emit(case_subj, "linked_cloud_vault", uri, valid_from=str(cl.get("linked_at_utc") or created_ts or "").strip() or None)
    for ent in (record.get("entities") or [])[:200]:
        if isinstance(ent, dict) and ent.get("value"):
            etype = str(ent.get("entity_type") or "other").strip()
            ent_node = f"{etype}:{str(ent['value']).strip()}"
            ent_ts = str(ent.get("added_at_utc") or updated_ts or "").strip() or None
            ent_conf: float | None = None
            raw_conf = ent.get("confidence")
            if raw_conf is not None:
                try:
                    ent_conf = float(raw_conf)
                except (TypeError, ValueError):
                    ent_conf = None
            _emit(case_subj, "tracks_entity", ent_node, valid_from=ent_ts, confidence=ent_conf)
            if ent.get("role"):
                _emit(ent_node, "has_role", str(ent["role"]).strip(), valid_from=ent_ts, confidence=ent_conf)
    return case_subj


def _build_case_node_map(reasoning: dict[str, Any]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for row in reasoning.get("ranked_containers") or []:
        if isinstance(row, dict) and row.get("container_kind") == "case" and row.get("case_id") and row.get("node_id"):
            mapping[str(row["node_id"])] = f"case:{row['case_id']}"
    for cl in reasoning.get("clusters") or []:
        if isinstance(cl, dict):
            for mem in cl.get("members") or []:
                if isinstance(mem, dict) and mem.get("container_kind") == "case" and mem.get("case_id") and mem.get("node_id"):
                    mapping[str(mem["node_id"])] = f"case:{mem['case_id']}"
    return mapping


def _append_reasoning_triples(
    reasoning: dict[str, Any],
    prov: str,
    triples: list[dict[str, Any]],
    *,
    default_valid_from: str | None = None,
) -> None:
    case_map = _build_case_node_map(reasoning)
    ts = str(default_valid_from or "").strip() or None

    def _emit(subj: str, pred: str, obj: str, *, inferred: bool) -> None:
        item: dict[str, Any] = {"subject": subj, "predicate": pred, "object": obj, "provenance": prov, "inferred": inferred}
        if ts:
            item["valid_from"] = ts
        triples.append(item)

    bridges = reasoning.get("cross_container_bridges") or reasoning.get("cross_source_bridges") or []
    for br in bridges[:150]:
        if not isinstance(br, dict) or not br.get("value"):
            continue
        ktype = str(br.get("entity_type") or "other").strip()
        br_node = f"{ktype}:{str(br['value']).strip()}"
        pred = f"mentions_{ktype}"
        inferred = bool(br.get("inferred", True))
        for cid in (br.get("containers") or [])[:50]:
            _emit(case_map.get(str(cid), str(cid)), pred, br_node, inferred=inferred)

    for cl in (reasoning.get("clusters") or [])[:50]:
        if not isinstance(cl, dict) or not cl.get("cluster_id"):
            continue
        cl_node = f"cluster:{cl['cluster_id']}"
        for mem in (cl.get("members") or [])[:50]:
            if isinstance(mem, dict) and mem.get("node_id"):
                nid = str(mem["node_id"])
                _emit(cl_node, "groups_node", case_map.get(nid, nid), inferred=True)
        for sb in (cl.get("shared_bridges") or [])[:50]:
            if isinstance(sb, dict) and sb.get("value"):
                _emit(cl_node, "shared_bridge", f"{sb.get('entity_type', 'other')}:{sb['value']}", inferred=True)


def _append_corroboration_triples(
    corr: dict[str, Any],
    prov: str,
    triples: list[dict[str, Any]],
    *,
    default_valid_from: str | None = None,
) -> None:
    case_id = str(corr.get("case_id") or "unknown").strip() or "unknown"
    claim = corr.get("claim") or {}
    claim_id = str(claim.get("claim_id") or "unknown").strip() or "unknown"
    case_node = f"case:{case_id}"
    claim_node = f"claim:{claim_id}"
    ts = str(corr.get("as_of_utc") or default_valid_from or "").strip() or None
    gate_verdict = str(corr.get("gate_verdict") or "UNCERTAIN")
    eff_units = int(corr.get("effective_independent_units") or 0)
    claim_op = corr.get("claim_opinion")
    u_basis = corr.get("u_basis") or {}

    def _emit_corr(
        subj: str,
        pred: str,
        obj: str,
        *,
        inferred: bool,
        opinion: dict[str, Any] | None = None,
        corroborated: bool | None = None,
        indep_count: int | None = None,
        u_basis_kind: str | None = None,
    ) -> None:
        item: dict[str, Any] = {
            "subject": subj,
            "predicate": pred,
            "object": obj,
            "provenance": prov,
            "inferred": inferred,
        }
        if ts:
            item["valid_from"] = ts
        if isinstance(opinion, dict):
            op_copy = dict(opinion)
            if u_basis_kind:
                op_copy["u_basis"] = u_basis_kind
            item["opinion"] = op_copy
            if "projected_p" in op_copy:
                item["confidence"] = round(float(op_copy["projected_p"]), 4)
        if corroborated is not None:
            item["corroborated"] = bool(corroborated)
        # kg_core.triple_ingest clamps independent_source_count with max(1, ...),
        # so omit the field whenever effective independent units == 0.
        if indep_count is not None and indep_count >= 1:
            item["independent_source_count"] = int(indep_count)
        triples.append(item)

    ub_kind = str(u_basis.get("kind") or "derived_from_prior_and_epistemic_penalties")
    _emit_corr(case_node, "evaluates_claim", claim_node, inferred=False)
    _emit_corr(
        claim_node,
        "corroboration_verdict",
        gate_verdict,
        inferred=True,
        opinion=claim_op if isinstance(claim_op, dict) else None,
        corroborated=(gate_verdict == "ALLOW"),
        indep_count=eff_units if eff_units >= 1 else None,
        u_basis_kind=ub_kind,
    )
    c_subj = str(claim.get("subject") or "").strip()
    c_pred = str(claim.get("predicate") or "").strip()
    c_obj = str(claim.get("object") or "").strip()
    if c_subj and c_pred and c_obj:
        _emit_corr(
            c_subj,
            c_pred,
            c_obj,
            inferred=True,
            opinion=claim_op if isinstance(claim_op, dict) else None,
            corroborated=(gate_verdict == "ALLOW"),
            indep_count=eff_units if eff_units >= 1 else None,
            u_basis_kind=ub_kind,
        )
    for unit in (corr.get("independent_units") or [])[:200]:
        if isinstance(unit, dict) and unit.get("unit_id"):
            _emit_corr(claim_node, "independent_evidence_unit", str(unit["unit_id"]), inferred=False)

    id_assess = corr.get("identity_assessment")
    if isinstance(id_assess, dict):
        id_claim = id_assess.get("identity_claim") or {}
        id_cid = str(id_claim.get("claim_id") or f"{claim_id}-ID").strip()
        id_node = f"identity_claim:{id_cid}"
        id_verdict = str(id_assess.get("gate_verdict") or "UNCERTAIN")
        id_op = id_assess.get("identity_opinion")
        id_eff = int(id_assess.get("effective_independent_units") or 0)
        id_ub = str((id_assess.get("u_basis") or {}).get("kind") or "derived_from_prior_and_epistemic_penalties")
        _emit_corr(
            id_node,
            "identity_corroboration_verdict",
            id_verdict,
            inferred=True,
            opinion=id_op if isinstance(id_op, dict) else None,
            corroborated=(id_verdict == "ALLOW"),
            indep_count=id_eff if id_eff >= 1 else None,
            u_basis_kind=id_ub,
        )
        subj_for_cand = str(id_claim.get("subject") or c_subj or claim_node).strip()
        for cand in (id_assess.get("identity_candidates") or [])[:100]:
            if isinstance(cand, dict) and cand.get("item_id"):
                _emit_corr(
                    subj_for_cand,
                    "name_match_candidate",
                    f"candidate:{cand['item_id']}",
                    inferred=True,
                    corroborated=False,
                )


def _dedup_triples(triples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str, str, bool]] = set()
    out: list[dict[str, Any]] = []
    for t in triples:
        key = (str(t["subject"]), str(t["predicate"]), str(t["object"]), str(t["provenance"]), bool(t["inferred"]))
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def export_knowledge_graph_triples(envelope_or_bundle: dict[str, Any]) -> dict[str, Any]:
    """Emit (subject, predicate, object, provenance, inferred) triples for harness-knowledge-graph / ontology-spider."""
    if isinstance(envelope_or_bundle, dict) and envelope_or_bundle.get("schema") == "osint_core.case_record/1":
        raw_triples: list[dict[str, Any]] = []
        prov = f"case_head:{envelope_or_bundle.get('head_sha256') or 'unknown'}"
        root_subj = _append_case_record_triples(envelope_or_bundle, prov, raw_triples)
        deduped = _dedup_triples(raw_triples)
        return {"schema": "osint_core.kg_triples/1", "subject": root_subj, "triple_count": len(deduped), "triples": deduped}

    envelopes, bundle_id = _iter_envelopes(envelope_or_bundle)
    triples: list[dict[str, Any]] = []
    first_subj = "artifact:unknown"

    def _env_emit(subj: str, pred: str, obj: str, ev_id: str, inferred: bool, ts: str | None) -> None:
        item: dict[str, Any] = {"subject": subj, "predicate": pred, "object": obj, "provenance": ev_id, "inferred": inferred}
        if ts:
            item["valid_from"] = ts
        triples.append(item)

    for idx, env in enumerate(envelopes):
        art = env.get("artifact") or {}
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        fetched_ts = str((env.get("source_provenance") or {}).get("fetched_at_utc") or "").strip() or None
        subj = f"artifact:{art.get('sha256') or sanitize_path(str(art.get('path') or 'unknown'))}"
        facets = env.get("facets") or {}
        case_rec = (facets.get("case_record") or {}).get("data")
        if idx == 0:
            first_subj = f"case:{case_rec['case_id']}" if isinstance(case_rec, dict) and case_rec.get("case_id") else subj
        if bundle_id:
            _env_emit(bundle_id, "contains_artifact", subj, ev_id, False, fetched_ts)
        _env_emit(subj, "has_kind", str(art.get("detected_kind") or "unknown"), ev_id, False, fetched_ts)

        ind = (facets.get("osint_indicators") or {}).get("data") or {}
        for dom in (ind.get("domains") or [])[:50]:
            _env_emit(subj, "mentions_domain", dom, ev_id, False, fetched_ts)
        for h in (ind.get("social_handles") or [])[:50]:
            _env_emit(subj, "mentions_handle", f"{h['platform']}:{h['handle']}", ev_id, False, fetched_ts)
        ct = (facets.get("ct_certificates") or {}).get("data") or {}
        for sub in (ct.get("unique_subdomains") or [])[:50]:
            _env_emit(subj, "observed_ct_hostname", sub, ev_id, False, fetched_ts)
        piv = (facets.get("entity_pivots") or {}).get("data") or {}
        for p in (piv.get("pivots") or [])[:100]:
            for peid in p.get("evidence_ids") or []:
                _env_emit(f"pivot:{p['pivot_type']}:{p['value']}", "correlates_evidence", peid, ev_id, True, fetched_ts)
        corp = (facets.get("corporate_filing") or {}).get("data") or {}
        if corp.get("legal_name"):
            _env_emit(subj, "registers_legal_entity", f"org:{corp['legal_name']}", ev_id, False, fetched_ts)
        fed = (facets.get("federal_awards") or {}).get("data") or {}
        for awd in (fed.get("awards") or [])[:50]:
            if isinstance(awd, dict) and awd.get("recipient_name"):
                _env_emit(subj, "awards_recipient_entity", f"org:{awd['recipient_name']}", ev_id, False, fetched_ts)
        if isinstance(case_rec, dict):
            _append_case_record_triples(case_rec, ev_id, triples)
        reasoning = (facets.get("cross_source_reasoning") or {}).get("data")
        if isinstance(reasoning, dict):
            _append_reasoning_triples(reasoning, ev_id, triples, default_valid_from=fetched_ts)
        corr = (facets.get("corroboration") or {}).get("data")
        if isinstance(corr, dict):
            if idx == 0 and isinstance(corr.get("claim"), dict) and corr["claim"].get("claim_id"):
                first_subj = f"claim:{corr['claim']['claim_id']}"
            _append_corroboration_triples(corr, ev_id, triples, default_valid_from=fetched_ts)

    deduped = _dedup_triples(triples)
    return {"schema": "osint_core.kg_triples/1", "subject": bundle_id or first_subj, "triple_count": len(deduped), "triples": deduped}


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
            "lineage_status": "VERIFIED" if prov.get("verified") is True else "OBSERVED [LOCAL]",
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


def project_retained_view(
    envelope: dict[str, Any],
    *,
    collection: str,
    offset: int = 0,
    limit: int = 64,
    fields: list[str] | None = None,
    max_response_bytes: int | None = None,
) -> dict[str, Any]:
    """Deterministic offset/limit/field/byte-budget paging over an already-retained OSINT envelope."""
    if offset < 0 or limit <= 0:
        raise TargetFailure("selection", "offset must be >= 0 and limit > 0", format="retained-view")
    if max_response_bytes is not None and max_response_bytes < MIN_AGENT_RESULT_BUDGET_BYTES:
        raise TargetFailure(
            "selection",
            f"max_response_bytes must be >= {MIN_AGENT_RESULT_BUDGET_BYTES}",
            format="retained-view",
        )

    facets = envelope.get("facets") or {}
    rows: list[Any] | None = None
    fentry = facets.get(collection)
    if isinstance(fentry, dict):
        fdata = fentry.get("data")
        if isinstance(fdata, list):
            rows = fdata
        elif isinstance(fdata, dict):
            # Look for primary list inside dict or wrap dict as single row
            for val in fdata.values():
                if isinstance(val, list):
                    rows = val
                    break
            if rows is None:
                rows = [fdata]
    if rows is None:
        for val in facets.values():
            fdata = val.get("data") if isinstance(val, dict) else None
            if isinstance(fdata, dict) and isinstance(fdata.get(collection), list):
                rows = fdata[collection]
                break
    if rows is None:
        raise TargetFailure("selection", f"Collection {collection!r} not found in envelope facets", format="retained-view")

    total = len(rows)
    sliced = rows[offset : offset + limit]
    if fields:
        projected = [{k: item.get(k) for k in fields if k in item} if isinstance(item, dict) else item for item in sliced]
    else:
        projected = list(sliced)

    def _build(items: list[Any]) -> dict[str, Any]:
        ret = len(items)
        return {
            "schema": "osint_core.retained_view/1",
            "parent_evidence_id": envelope.get("evidence_id"),
            "collection": collection,
            "total": total,
            "items": items,
            "page": {
                "offset": offset,
                "limit": len(items),
                "returned": ret,
                "has_more": offset + ret < total,
                "next_offset": (offset + ret) if (offset + ret < total) else None,
            },
        }

    result = _build(projected)
    if max_response_bytes is not None and _json_byte_size(result) > max_response_bytes and projected:
        lo, hi, best = 1, len(projected), 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if _json_byte_size(_build(projected[:mid])) <= max_response_bytes:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if best == 0:
            needed = _json_byte_size(_build(projected[:1]))
            raise BudgetExceededError("max_response_bytes", max_response_bytes, needed, operation="retained-view")
        result = _build(projected[:best])
        result["budget_trimmed"] = True
    return result


def render_case_record_markdown(
    envelope_or_bundle: dict[str, Any],
    *,
    case_id: str = "OSINT-CASE-001",
    title: str | None = None,
) -> str:
    """Render an ICM-compliant OSINT investigation Markdown card from a verified envelope or case bundle."""
    envelopes, bundle_id = _iter_envelopes(envelope_or_bundle)
    if bundle_id:
        inspect_case_bundle(envelope_or_bundle, verify_integrity=True)
    else:
        verify_envelope_integrity(envelope_or_bundle)

    isnad = export_isnad_claims(envelope_or_bundle)
    geo = export_geospatial_geojson(envelope_or_bundle)
    card_title = title or f"OSINT Investigation {case_id}"
    bid_str = bundle_id or str(envelope_or_bundle.get("evidence_id") or "ev:unknown")
    modes = sorted({str((e.get("source_provenance") or {}).get("source_mode") or "offline_capture") for e in envelopes})

    verified_rows: list[str] = []
    hypo_rows: list[str] = []
    for cl in isnad["claims"]:
        prop = str(cl["proposition"]).replace("|", "\\|")
        src = str(cl["primary_source"]).replace("|", "\\|")
        if cl["lineage_status"] == "VERIFIED":
            verified_rows.append(f"| `{cl['claim_id']}` | {prop} | `{src}` |")
        else:
            hypo_rows.append(f"| `{cl['claim_id']}` | {prop} | `{src}` |")

    v_table = "\n".join(verified_rows) or "| *(none)* | No verified captures | - |"
    h_table = "\n".join(hypo_rows) or "| *(none)* | No inferred pivots emitted | - |"
    geo_lines = "\n".join(
        f"- `{f['properties'].get('target')}`: `{f['geometry']['coordinates'][1]}, {f['geometry']['coordinates'][0]}` (`{f['properties'].get('evidence_id')}`)"
        for f in geo.get("features") or []
    ) or "- No EXIF/metadata GPS coordinates observed."

    extra_sections: list[str] = []
    cluster_rows: list[str] = []
    ind_lines: list[str] = []
    ach_tables: list[str] = []
    for env in envelopes:
        ef = env.get("facets") or {}
        ec_d = (ef.get("entity_clusters") or {}).get("data") or {}
        for cl in ec_d.get("clusters") or []:
            rules = ", ".join(sorted({str(r.get("rule")) for r in (cl.get("linking_rules") or [])}))
            raw_s = ", ".join(str(n).replace("|", "\\|") for n in (cl.get("raw_names") or [])[:4]) or "-"
            iv = cl.get("confidence_interval")
            conf_s = f"`{cl.get('confidence')}` (`[{iv[0]:.2f}, {iv[1]:.2f}]`)" if isinstance(iv, list) and len(iv) == 2 else f"`{cl.get('confidence')}`"
            cluster_rows.append(
                f"| `{cl.get('cluster_id')}` | `{cl.get('canonical_name')}` | {raw_s} | {conf_s} | `{rules}` |"
            )
        si_d = (ef.get("source_independence") or {}).get("data") or {}
        if si_d:
            ind_lines.append(
                f"- **Effective Independent Sources:** `{si_d.get('effective_independent_sources')}` / "
                f"`{si_d.get('raw_capture_count')}` capture(s) — **Circular Risk:** `{si_d.get('circular_reporting_risk')}`"
            )
            for cc in si_d.get("circular_clusters") or []:
                ind_lines.append(
                    f"  - Circular cluster `{cc.get('group_id')}` ({cc.get('raw_capture_count')} captures, "
                    f"signals: `{', '.join(cc.get('circular_indicators') or [])}`)"
                )
        ach_d = (ef.get("ach_matrix") or {}).get("data") or {}
        if ach_d:
            ach_tables.append(render_ach_markdown_table(ach_d))

    if cluster_rows:
        extra_sections.append(
            "## Entity Clusters (`HYPOTHESIS [UNVERIFIED]`)\n"
            "| Cluster ID | Canonical Key | Raw Surface Names | Confidence | Linking Rules |\n"
            "|---|---|---|---|---|\n" + "\n".join(cluster_rows)
        )
    if ind_lines:
        extra_sections.append("## Source Independence & Circular Reporting\n" + "\n".join(ind_lines))
    if ach_tables:
        extra_sections.append("## Analysis of Competing Hypotheses (`ACH`)\n" + "\n\n".join(ach_tables))

    extra_block = ("\n\n" + "\n\n".join(extra_sections)) if extra_sections else ""

    return f"""---
title: {card_title}
status: active
description: Tamper-verified OSINT investigation record for {case_id} ({len(envelopes)} capture(s)).
case_id: {case_id}
bundle_id: {bid_str}
opsec_mode: {", ".join(modes)}
redaction_verified: true
---

# {card_title}

## Context & Provenance
- **Case ID:** `{case_id}`
- **Sealed Reference:** `{bid_str}`
- **Captures:** {len(envelopes)} (`{", ".join(modes)}`)

## Verified Primary Observations (`VERIFIED`)
| Claim ID | Observation | Provenance |
|---|---|---|
{v_table}

## Pivot Hypotheses (`HYPOTHESIS [UNVERIFIED]`)
| Claim ID | Hypothesis | Corroborating Evidence IDs |
|---|---|---|
{h_table}

## Geospatial Summary
{geo_lines}{extra_block}
"""
