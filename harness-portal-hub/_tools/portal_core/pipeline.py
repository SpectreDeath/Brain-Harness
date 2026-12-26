"""Pure-stdlib Portal-Hub pipeline emitting pipeline_report/1, bundle/2 & kg_triples/1."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any
from .acp_bridge import route_acp_handoff, validate_agent_card
from .connectors import audit_connector_spec, fetch_local_source, query_sqlite_readonly
from .io_guard import TargetFailure, bounded_read_json, canonical_json, sha256_hex, utc_now_iso
from .kinetic_actions import audit_action_catalog, evaluate_kinetic_action
from .mcp_bridge import audit_mcp_server

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import bundle_checksum, confine_manifest_path, project_record_entity_triples, verify_bundle_checksum  # noqa: E402


def verify_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    bid = verify_bundle_checksum(payload, expected_prefix="portalb", error_cls=TargetFailure, operation="inspect_bundle")
    envelopes = payload.get("envelopes")
    if not isinstance(envelopes, list):
        raise TargetFailure("malformed", "Bundle 'envelopes' must be a list", operation="inspect_bundle")
    if "envelope_count" in payload and payload["envelope_count"] != len(envelopes):
        raise TargetFailure("integrity", "Bundle envelope_count mismatch", operation="inspect_bundle")
    for idx, env in enumerate(envelopes):
        if not isinstance(env, dict) or not str(env.get("evidence_id") or "").startswith("ev:"):
            raise TargetFailure("integrity", f"Envelope {idx} missing valid evidence_id", operation="inspect_bundle")
        exp_ev = "ev:" + sha256_hex(canonical_json({k: v for k, v in env.items() if k != "evidence_id"}))
        if env.get("evidence_id") != exp_ev:
            raise TargetFailure("integrity", f"Envelope {idx} checksum mismatch", operation="inspect_bundle")
    return {"valid": True, "bundle_id": bid, "envelope_count": len(envelopes)}


def export_kg_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    hname = str(bundle.get("harness") or "harness-portal-hub")
    bid = str(bundle.get("bundle_id") or "")
    triples: list[dict[str, Any]] = [
        {"subject": hname, "predicate": "emits_bundle", "object": bid, "provenance": bid, "inferred": False},
        {"subject": hname, "predicate": "domain", "object": "portal_and_connectors", "provenance": bid, "inferred": False},
    ]
    for env in bundle.get("envelopes") or []:
        ev = str(env.get("evidence_id") or "")
        kind = str(env.get("artifact", {}).get("detected_kind") or "")
        triples.append({"subject": bid, "predicate": "contains_evidence", "object": ev, "provenance": ev, "inferred": False})
        triples.append({"subject": ev, "predicate": "has_detected_kind", "object": kind, "provenance": ev, "inferred": False})
        facets = env.get("facets") or {}
        if "local_source" in facets:
            d = facets["local_source"]["data"]
            triples.append({"subject": f"source:{d['source_path']}", "predicate": "record_count", "object": str(d["record_count"]), "provenance": ev, "inferred": False})
            triples.extend(project_record_entity_triples(d.get("records") or [], subject=ev, provenance=ev))
        if "sqlite_query" in facets:
            d = facets["sqlite_query"]["data"]
            triples.append({"subject": f"db:{d['database']}", "predicate": "query_record_count", "object": str(d["record_count"]), "provenance": ev, "inferred": False})
            triples.extend(project_record_entity_triples(d.get("records") or [], subject=ev, provenance=ev))
        if "connector_audit" in facets:
            d = facets["connector_audit"]["data"]
            triples.append({"subject": f"portal:{d['name']}", "predicate": "connector_kind", "object": d["kind"], "provenance": ev, "inferred": False})
            triples.append({"subject": f"portal:{d['name']}", "predicate": "credentials_redacted", "object": str(d["credentials_redacted"]), "provenance": ev, "inferred": False})
        if "mcp_audit" in facets:
            d = facets["mcp_audit"]["data"]
            triples.append({"subject": f"mcp:{d['server_name']}", "predicate": "mcp_transport", "object": d["transport"], "provenance": ev, "inferred": False})
            for tool in d.get("exposed_tools") or []:
                triples.append({"subject": f"mcp:{d['server_name']}", "predicate": "exposes_tool", "object": tool, "provenance": ev, "inferred": False})
        if "acp_agent_card" in facets:
            d = facets["acp_agent_card"]["data"]
            triples.append({"subject": f"agent:{d['agent_id']}", "predicate": "speaks_protocol", "object": d["protocol"], "provenance": ev, "inferred": False})
        if "acp_handoff" in facets:
            d = facets["acp_handoff"]["data"]
            triples.append({"subject": f"agent:{d['sender_agent']}", "predicate": "handoffs_to", "object": f"agent:{d['recipient_agent']}", "provenance": ev, "inferred": False})
            triples.append({"subject": d["task_id"], "predicate": "uses_port", "object": d["payload_port"], "provenance": ev, "inferred": False})
        if "kinetic_action" in facets:
            d = facets["kinetic_action"]["data"]
            triples.append({"subject": f"caller:{d['caller']}", "predicate": "proposes_action", "object": d["action_id"], "provenance": ev, "inferred": False})
            triples.append({"subject": d["action_audit_id"], "predicate": "action_decision", "object": d["decision"], "provenance": ev, "inferred": False})
        if "api_surface" in facets:
            d = facets["api_surface"]["data"]
            surf = f"api_surface:{d['surface_id']}"
            triples.append({"subject": bid, "predicate": "has_api_surface", "object": surf, "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_surface_seal", "object": str(d.get("surface_seal") or ""), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_surface_complete", "object": str(bool(d.get("surface_complete", False))).lower(), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_absence_claimable", "object": str(bool(d.get("absence_claimable", False))).lower(), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_endpoint_count", "object": str(d.get("endpoint_count", 0)), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_mutating_count", "object": str(d.get("mutating_count", 0)), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_unknown_endpoint_count", "object": str(d.get("unknown_endpoint_count", 0)), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_unknown_field_count", "object": str(d.get("unknown_field_count", 0)), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_undeclared_mutating_count", "object": str(d.get("undeclared_mutating_count", 0)), "provenance": ev, "inferred": False})
            triples.append({"subject": surf, "predicate": "has_coverage_status", "object": str(d.get("coverage_status") or "unknown"), "provenance": ev, "inferred": False})
            for ur in (d.get("unknown_surface_reasons") or [])[:100]:
                triples.append({"subject": surf, "predicate": "has_unknown_surface_reason", "object": str(ur.get("reason") or "unknown"), "provenance": ev, "inferred": False})
            for ep in (d.get("endpoints") or [])[:400]:
                esubj = str(ep["endpoint_id"])
                ep_unk = int(ep.get("unknown_field_count", 0))
                is_fully_typed = bool(ep.get("declared", False)) and ep.get("safety_status") != "unknown" and ep_unk == 0
                triples.append({"subject": surf, "predicate": "exposes_endpoint", "object": esubj, "provenance": ev, "inferred": False})
                if is_fully_typed:
                    triples.append({"subject": surf, "predicate": "exposes_typed_port", "object": esubj, "provenance": ev, "inferred": False})
                    triples.append({"subject": esubj, "predicate": "has_typing_status", "object": "fully_typed", "provenance": ev, "inferred": False})
                else:
                    triples.append({"subject": surf, "predicate": "exposes_unknown_port", "object": esubj, "provenance": ev, "inferred": False})
                    triples.append({"subject": esubj, "predicate": "has_typing_status", "object": "unknown", "provenance": ev, "inferred": False})
                    triples.append({"subject": esubj, "predicate": "has_unknown_field_count", "object": str(ep_unk), "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_http_method", "object": str(ep["method"]), "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_mutating_flag", "object": "unknown" if ep["mutating"] is None else str(ep["mutating"]).lower(), "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_safety_status", "object": str(ep["safety_status"]), "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_auth_status", "object": str(ep["auth"]["status"]), "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_bounds_status", "object": str(ep["bounds"]["status"]), "provenance": ev, "inferred": False})
                for host in (ep.get("server_hosts") or [])[:50]:
                    triples.append({"subject": esubj, "predicate": "has_server_host", "object": str(host), "provenance": ev, "inferred": False})
            for uep in (d.get("undeclared_endpoints") or [])[:200]:
                usubj = str(uep["endpoint_id"])
                triples.append({"subject": surf, "predicate": "has_undeclared_endpoint", "object": usubj, "provenance": ev, "inferred": False})
                triples.append({"subject": usubj, "predicate": "has_safety_status", "object": "unknown", "provenance": ev, "inferred": False})
                triples.append({"subject": usubj, "predicate": "has_typing_status", "object": "unknown", "provenance": ev, "inferred": False})
                triples.append({"subject": usubj, "predicate": "has_http_method", "object": str(uep.get("method") or "UNKNOWN"), "provenance": ev, "inferred": False})
                triples.append({"subject": usubj, "predicate": "has_mutating_flag", "object": "unknown" if uep.get("mutating") is None else str(uep["mutating"]).lower(), "provenance": ev, "inferred": False})
        if "model_gateway" in facets:
            d = facets["model_gateway"]["data"]
            gw = f"model_gateway:{d['gateway_id']}"
            triples.append({"subject": bid, "predicate": "has_model_gateway", "object": gw, "provenance": ev, "inferred": False})
            triples.append({"subject": gw, "predicate": "has_absence_claimable", "object": str(bool(d.get("absence_claimable", False))).lower(), "provenance": ev, "inferred": False})
            triples.append({"subject": gw, "predicate": "has_live_inference_path", "object": str(bool(d.get("live_inference_path", False))).lower(), "provenance": ev, "inferred": False})
            if "policy_status" in d:
                # Preserve exact policy_status verbatim — never upgrade unknown/drift to match.
                triples.append({"subject": gw, "predicate": "has_policy_status", "object": str(d.get("policy_status") or "unknown"), "provenance": ev, "inferred": False})
            if d.get("policy_hash"):
                triples.append({"subject": gw, "predicate": "has_policy_hash", "object": str(d["policy_hash"]), "provenance": ev, "inferred": False})
            for ep in d.get("endpoints") or []:
                esubj = f"model_endpoint:{ep['label']}"
                triples.append({"subject": gw, "predicate": "exposes_model_endpoint", "object": esubj, "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_endpoint_kind", "object": str(ep["kind"]), "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_cost_class", "object": str(ep["cost_class"]), "provenance": ev, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_health_status", "object": str((ep.get("health") or {}).get("status") or "unknown"), "provenance": ev, "inferred": False})
                lc = (ep.get("bounds") or {}).get("loop_count")
                if lc is not None:
                    triples.append({"subject": esubj, "predicate": "has_loop_bound", "object": str(lc), "provenance": ev, "inferred": False})
            for dec in d.get("decisions") or []:
                dsubj = f"routing_decision:{dec['decision_id']}"
                triples.append({"subject": gw, "predicate": "has_routing_decision", "object": dsubj, "provenance": ev, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_decision_status", "object": str(dec["decision"]), "provenance": ev, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_decision_seal", "object": str(dec.get("decision_seal") or ""), "provenance": ev, "inferred": False})
                if "governed_run" in dec:
                    triples.append({"subject": dsubj, "predicate": "has_governed_run", "object": str(bool(dec.get("governed_run", False))).lower(), "provenance": ev, "inferred": False})
                if dec.get("step_budget_status") is not None:
                    triples.append({"subject": dsubj, "predicate": "has_step_budget_status", "object": str(dec["step_budget_status"]), "provenance": ev, "inferred": False})
                sb_max = ((dec.get("applied_bounds") or {}).get("step_budget") or {}).get("max_steps")
                if sb_max is not None:
                    triples.append({"subject": dsubj, "predicate": "has_step_budget_max_steps", "object": str(sb_max), "provenance": ev, "inferred": False})
                if dec.get("chosen_endpoint"):
                    triples.append({"subject": dsubj, "predicate": "routed_to_endpoint", "object": f"model_endpoint:{dec['chosen_endpoint']}", "provenance": ev, "inferred": False})
                deb = dec.get("ledger_debit") or {}
                if deb.get("debit_digest"):
                    triples.append({"subject": dsubj, "predicate": "has_debit_digest", "object": str(deb["debit_digest"]), "provenance": ev, "inferred": False})
                if d.get("fingerprint_declared") and dec.get("fingerprint_status") is not None:
                    # Verbatim: never upgrade uncertain/unknown to match; interval + bank digest preserved.
                    fiv = dec.get("fingerprint_interval") or {}
                    triples.append({"subject": dsubj, "predicate": "has_fingerprint_status", "object": str(dec["fingerprint_status"]), "provenance": ev, "inferred": False})
                    triples.append({"subject": dsubj, "predicate": "has_fingerprint_bank_digest", "object": str(dec.get("fingerprint_bank_digest")), "provenance": ev, "inferred": False})
                    triples.append({"subject": dsubj, "predicate": "has_fingerprint_interval_lower", "object": str(fiv.get("lower")), "provenance": ev, "inferred": False})
                    triples.append({"subject": dsubj, "predicate": "has_fingerprint_interval_upper", "object": str(fiv.get("upper")), "provenance": ev, "inferred": False})
                    triples.append({"subject": dsubj, "predicate": "has_fingerprint_absence_claimable", "object": "false", "provenance": ev, "inferred": False})
                    if dec["fingerprint_status"] == "mismatch":
                        for mep in dec.get("fingerprint_mismatch_endpoints") or []:
                            triples.append({"subject": dsubj, "predicate": "has_fingerprint_mismatch_endpoint", "object": str(mep), "provenance": ev, "inferred": False})
            for flabel, fv in sorted((d.get("fingerprint_verdicts") or {}).items()):
                fsubj = f"model_endpoint:{flabel}"
                fiv = fv.get("interval") or {}
                triples.append({"subject": fsubj, "predicate": "has_fingerprint_status", "object": str(fv.get("identity_status")), "provenance": ev, "inferred": False})
                triples.append({"subject": fsubj, "predicate": "has_fingerprint_bank_digest", "object": str(fv.get("bank_digest")), "provenance": ev, "inferred": False})
                triples.append({"subject": fsubj, "predicate": "has_fingerprint_interval_lower", "object": str(fiv.get("lower")), "provenance": ev, "inferred": False})
                triples.append({"subject": fsubj, "predicate": "has_fingerprint_interval_upper", "object": str(fiv.get("upper")), "provenance": ev, "inferred": False})
                triples.append({"subject": fsubj, "predicate": "has_fingerprint_verdict_seal", "object": str(fv.get("verdict_seal")), "provenance": ev, "inferred": False})
    return {"schema": "portal_core.kg_triples/1", "harness": hname, "triples": triples, "triple_count": len(triples)}


def _load_list_or_obj(val: Any, base: Path, *, allowed_root: Path | None = None) -> list[dict[str, Any]]:
    raw = (
        bounded_read_json(
            confine_manifest_path(base, val, allowed_root=allowed_root or base, operation="run_pipeline", error_cls=TargetFailure)
        )
        if isinstance(val, str)
        else val
    )
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict):
        return [raw]
    raise TargetFailure("malformed", "Manifest list section must be a JSON object or array", operation="run_pipeline")


def run_pipeline(manifest_path: str | Path, *, detail: str = "complete") -> dict[str, Any]:
    mpath = Path(manifest_path).resolve()
    manifest = bounded_read_json(mpath)
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Portal-Hub manifest must be a JSON object", operation="run_pipeline")
    base = mpath.parent
    harness_root = Path(__file__).resolve().parents[2]
    allowed_root = harness_root if base.is_relative_to(harness_root) else base
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    envelopes: list[dict[str, Any]] = []
    normalized_records: list[dict[str, Any]] = []

    if manifest.get("local_source"):
        src_path = confine_manifest_path(base, manifest["local_source"], allowed_root=allowed_root, operation="run_pipeline", error_cls=TargetFailure)
        env = fetch_local_source(src_path, max_rows=int(manifest.get("max_rows", 200)))
        envelopes.append(env)
        normalized_records.extend(env["facets"]["local_source"]["data"]["records"])

    for rel_src in (manifest.get("local_sources") or []):
        src_path = confine_manifest_path(base, rel_src, allowed_root=allowed_root, operation="run_pipeline", error_cls=TargetFailure)
        env = fetch_local_source(src_path, max_rows=int(manifest.get("max_rows", 200)))
        envelopes.append(env)
        normalized_records.extend(env["facets"]["local_source"]["data"]["records"])

    if manifest.get("sqlite_query"):
        sq = manifest["sqlite_query"]
        if not isinstance(sq, dict) or not sq.get("database") or not sq.get("sql"):
            raise TargetFailure("malformed", "sqlite_query requires 'database' and 'sql'", operation="run_pipeline")
        db_path = confine_manifest_path(base, sq["database"], allowed_root=allowed_root, operation="run_pipeline", error_cls=TargetFailure)
        env = query_sqlite_readonly(db_path, str(sq["sql"]), max_rows=int(manifest.get("max_rows", 200)))
        envelopes.append(env)
        normalized_records.extend(env["facets"]["sqlite_query"]["data"]["records"])

    if manifest.get("connectors"):
        for idx, spec in enumerate(_load_list_or_obj(manifest["connectors"], base, allowed_root=allowed_root)):
            envelopes.append(audit_connector_spec(spec, target_path=f"connector[{idx}]"))

    if manifest.get("mcp_servers"):
        for idx, spec in enumerate(_load_list_or_obj(manifest["mcp_servers"], base, allowed_root=allowed_root)):
            envelopes.append(audit_mcp_server(spec, target_path=f"mcp[{idx}]"))

    if manifest.get("acp_cards"):
        for idx, card in enumerate(_load_list_or_obj(manifest["acp_cards"], base)):
            envelopes.append(validate_agent_card(card, target_path=f"acp_card[{idx}]"))

    if manifest.get("acp_handoffs"):
        for idx, hf in enumerate(_load_list_or_obj(manifest["acp_handoffs"], base)):
            envelopes.append(route_acp_handoff(hf, target_path=f"acp_handoff[{idx}]"))

    catalog_actions: list[dict[str, Any]] = []
    if manifest.get("kinetic_catalog"):
        catalog_actions = _load_list_or_obj(manifest["kinetic_catalog"], base)
        envelopes.append(audit_action_catalog(catalog_actions, target_path=str(manifest["kinetic_catalog"])))

    if manifest.get("kinetic_calls"):
        for idx, call in enumerate(_load_list_or_obj(manifest["kinetic_calls"], base)):
            envelopes.append(evaluate_kinetic_action(call, catalog_actions, target_path=f"kinetic_call[{idx}]"))

    if not envelopes:
        envelopes = [audit_connector_spec({"name": "default-local", "kind": "local_fs", "uri": str(mpath)}, target_path=mpath.name)]

    bundle_body = {
        "schema": "portal_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-portal-hub",
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "envelope_count": len(envelopes),
        "envelopes": envelopes,
    }
    bundle_id = bundle_checksum("portalb", bundle_body)
    bundle = {**bundle_body, "bundle_id": bundle_id}
    kg_triples = export_kg_triples(bundle)
    return {
        "schema": "portal_core.pipeline_report/1",
        "harness": "harness-portal-hub",
        "case_id": case_id,
        "detail": detail,
        "bundle_id": bundle_id,
        "envelope_count": len(envelopes),
        "record_count": len(normalized_records),
        "records": normalized_records,
        "records_bundle": {
            "schema": "portal_core.records/1",
            "source": case_id,
            "record_count": len(normalized_records),
            "records": normalized_records,
        },
        "triple_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
