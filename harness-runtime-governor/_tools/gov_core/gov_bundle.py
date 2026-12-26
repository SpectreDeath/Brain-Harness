"""Tamper-evident gov_core.bundle/2 packing & KG triple exports."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any
from .io_guard import TargetFailure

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

GOV_BUNDLE_SCHEMA = "gov_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("govb", core_body)


def pack_gov_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "gov-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=GOV_BUNDLE_SCHEMA, prefix="govb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_gov_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=GOV_BUNDLE_SCHEMA, prefix="govb", verify=verify, operation="inspect_gov_bundle", error_cls=TargetFailure)


def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "gov:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        rev = (facets.get("antagonistic_review") or {}).get("data") or {}
        if rev.get("verdict"):
            triples.append({"subject": root, "predicate": "has_review_verdict", "object": str(rev["verdict"]), "provenance": ev_id, "inferred": False})
        sbx = (facets.get("permission_sandbox") or {}).get("data") or {}
        for d in (sbx.get("decisions") or [])[:50]:
            if not d["allowed"]:
                triples.append({"subject": f"tool:{d['tool']}", "predicate": "denied_by_sandbox", "object": ",".join(d["reasons"]), "provenance": ev_id, "inferred": False})
        pb = (facets.get("patchbay_session_graph") or {}).get("data") or {}
        if pb:
            sid = str(pb.get("session_id") or root)
            sess_subj = f"session:{sid}"
            triples.append({"subject": root, "predicate": "has_patchbay_session", "object": sess_subj, "provenance": ev_id, "inferred": False})
            graph = pb.get("graph") or {}
            counts = graph.get("node_counts") or {}
            ecounts = graph.get("edge_counts") or {}
            triples.append({"subject": sess_subj, "predicate": "has_patchbay_node_count", "object": str(sum(counts.values())), "provenance": ev_id, "inferred": False})
            triples.append({"subject": sess_subj, "predicate": "has_patchbay_edge_count", "object": str(sum(ecounts.values())), "provenance": ev_id, "inferred": False})
            for node in (graph.get("nodes") or [])[:200]:
                nid = f"node:{node['id']}"
                triples.append({"subject": nid, "predicate": "has_node_type", "object": str(node["type"]), "provenance": ev_id, "inferred": False})
                if node.get("receipt_id"):
                    triples.append({"subject": nid, "predicate": "has_receipt_ref", "object": str(node["receipt_id"]), "provenance": ev_id, "inferred": False})
            for edge in (graph.get("edges") or [])[:400]:
                triples.append({"subject": f"node:{edge['source']}", "predicate": str(edge["type"]).replace("-", "_"), "object": f"node:{edge['target']}", "provenance": ev_id, "inferred": False})
            rep = pb.get("repeated_work") or {}
            for grp in (rep.get("groups") or [])[:100]:
                wk = str(grp["work_key"])
                triples.append({"subject": sess_subj, "predicate": "has_repeated_work_group", "object": f"work:{wk[:16]}", "provenance": ev_id, "inferred": False})
                for nid in grp.get("node_ids") or []:
                    triples.append({"subject": f"node:{nid}", "predicate": "repeats_work_key", "object": f"work:{wk[:16]}", "provenance": ev_id, "inferred": False})
        bl = (facets.get("budget_ledger") or {}).get("data") or {}
        if bl:
            lid = str(bl.get("ledger_id") or root)
            ledger_subj = f"budget_ledger:{lid}"
            triples.append({"subject": root, "predicate": "has_budget_ledger", "object": ledger_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": ledger_subj, "predicate": "has_ledger_status", "object": str(bl.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ledger_subj, "predicate": "has_spend_complete", "object": str(bool(bl.get("spend_complete", False))).lower(), "provenance": ev_id, "inferred": False})
            for bal in (bl.get("balances") or [])[:200]:
                bsubj = f"budget:{bal['scope_type']}:{bal['scope_id']}"
                triples.append({"subject": ledger_subj, "predicate": "has_budget_scope", "object": bsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": bsubj, "predicate": "has_coverage_status", "object": str(bal.get("coverage_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": bsubj, "predicate": "has_balance_known", "object": str(bool(bal.get("balance_known", False))).lower(), "provenance": ev_id, "inferred": False})
                for dim_name, dim_val in (bal.get("dimensions") or {}).items():
                    triples.append({"subject": bsubj, "predicate": f"has_{dim_name}_limit", "object": str(dim_val["limit"]), "provenance": ev_id, "inferred": False})
                    if dim_val.get("known_spend") is not None:
                        triples.append({"subject": bsubj, "predicate": f"has_{dim_name}_known_spend", "object": str(dim_val["known_spend"]), "provenance": ev_id, "inferred": False})
            for dbt in (bl.get("debits") or [])[:400]:
                dsubj = f"debit:{dbt['debit_id']}"
                bsubj = f"budget:{dbt['scope_type']}:{dbt['scope_id']}"
                triples.append({"subject": bsubj, "predicate": "has_debit", "object": dsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "debit_bound_to_receipt", "object": str(dbt["receipt_id"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_binding_verified", "object": str(bool(dbt.get("binding_verified", False))).lower(), "provenance": ev_id, "inferred": False})
        cp = (facets.get("change_packet") or {}).get("data") or {}
        if cp:
            pid = str(cp.get("packet_id") or root)
            packet_subj = f"change_packet:{pid}"
            triples.append({"subject": root, "predicate": "has_change_packet", "object": packet_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": packet_subj, "predicate": "has_packet_status", "object": str(cp.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": packet_subj, "predicate": "has_packet_complete", "object": str(bool(cp.get("complete", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": packet_subj, "predicate": "has_packet_seal", "object": str(cp.get("packet_seal") or ""), "provenance": ev_id, "inferred": False})
            triples.append({"subject": packet_subj, "predicate": "has_missing_negative_control_count", "object": str(len(cp.get("missing_negative_control_claims") or [])), "provenance": ev_id, "inferred": False})
            for fil in (cp.get("files") or [])[:400]:
                fsubj = f"packet_file:{pid}:{fil['path']}"
                triples.append({"subject": packet_subj, "predicate": "has_file_change", "object": fsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": fsubj, "predicate": "has_change_kind", "object": str(fil["change"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": fsubj, "predicate": "has_content_verified", "object": str(bool(fil.get("content_verified", False))).lower(), "provenance": ev_id, "inferred": False})
            for tst in (cp.get("tests") or [])[:400]:
                tsubj = f"packet_test:{pid}:{tst['test_id']}"
                triples.append({"subject": packet_subj, "predicate": "has_test", "object": tsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": tsubj, "predicate": "has_test_outcome", "object": str(tst["outcome"]), "provenance": ev_id, "inferred": False})
                if tst.get("receipt_id"):
                    triples.append({"subject": tsubj, "predicate": "test_bound_to_receipt", "object": str(tst["receipt_id"]), "provenance": ev_id, "inferred": False})
            for clm in (cp.get("claims") or [])[:400]:
                csubj = f"packet_claim:{pid}:{clm['claim_id']}"
                triples.append({"subject": packet_subj, "predicate": "has_claim", "object": csubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_claim_status", "object": str(clm["status"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_negative_control_verdict", "object": str(clm.get("negative_control_verdict") or "incomplete"), "provenance": ev_id, "inferred": False})
                for ref in clm.get("files") or []:
                    triples.append({"subject": csubj, "predicate": "cites_file", "object": f"packet_file:{pid}:{ref}", "provenance": ev_id, "inferred": False})
                for ref in clm.get("tests") or []:
                    triples.append({"subject": csubj, "predicate": "cites_test", "object": f"packet_test:{pid}:{ref}", "provenance": ev_id, "inferred": False})
        dg = (facets.get("destructive_guard") or {}).get("data") or {}
        if dg:
            gid = str(dg.get("guard_id") or root)
            guard_subj = f"destructive_guard:{gid}"
            triples.append({"subject": root, "predicate": "has_destructive_guard", "object": guard_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": guard_subj, "predicate": "has_guard_status", "object": str(dg.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": guard_subj, "predicate": "has_all_allowed", "object": str(bool(dg.get("all_allowed", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": guard_subj, "predicate": "has_blocked_count", "object": str(int(dg.get("blocked_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": guard_subj, "predicate": "has_obfuscated_count", "object": str(int(dg.get("obfuscated_count", 0))), "provenance": ev_id, "inferred": False})
            for dec in (dg.get("decisions") or [])[:400]:
                dsubj = f"guard_request:{gid}:{dec['request_id']}"
                triples.append({"subject": guard_subj, "predicate": "has_guard_decision", "object": dsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_decision_verdict", "object": str(dec["decision"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_decision_reason", "object": str(dec["reason"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_command_destructive", "object": str(bool(dec.get("destructive", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": dsubj, "predicate": "has_command_obfuscated", "object": str(bool(dec.get("obfuscated", False))).lower(), "provenance": ev_id, "inferred": False})
                if dec.get("approval") and dec["approval"].get("approval_id"):
                    triples.append({"subject": dsubj, "predicate": "approved_by_token", "object": f"approval:{dec['approval']['approval_id']}", "provenance": ev_id, "inferred": False})
        tw = (facets.get("task_workspace") or {}).get("data") or {}
        if tw:
            wid = str(tw.get("workspace_id") or root)
            ws_subj = f"task_workspace:{wid}"
            triples.append({"subject": root, "predicate": "has_task_workspace", "object": ws_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": ws_subj, "predicate": "has_workspace_status", "object": str(tw.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ws_subj, "predicate": "has_root_id", "object": str(tw.get("root_id") or ""), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ws_subj, "predicate": "has_manifest_seal", "object": str(tw.get("manifest_seal") or ""), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ws_subj, "predicate": "has_tree_sha256", "object": str(tw.get("tree_sha256") or ""), "provenance": ev_id, "inferred": False})
            cov = tw.get("coverage") or {}
            triples.append({"subject": ws_subj, "predicate": "has_coverage_status", "object": str(cov.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ws_subj, "predicate": "has_absence_claimable", "object": str(bool(tw.get("absence_claimable", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ws_subj, "predicate": "has_sandbox_claim", "object": str(bool(tw.get("sandbox_claim", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": ws_subj, "predicate": "has_roundtrip_verified", "object": str(bool(tw.get("roundtrip_verified", False))).lower(), "provenance": ev_id, "inferred": False})
            for rec in (tw.get("receipts") or [])[:200]:
                rsubj = f"workspace_receipt:{rec['receipt_id']}"
                triples.append({"subject": ws_subj, "predicate": "has_workspace_receipt", "object": rsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_receipt_action", "object": str(rec["action"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_receipt_seal", "object": str(rec["receipt_seal"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_actor", "object": str(rec["actor"]), "provenance": ev_id, "inferred": False})
            for ch in (tw.get("changed_files") or [])[:400]:
                fsubj = f"workspace_file:{wid}:{ch['path']}"
                triples.append({"subject": ws_subj, "predicate": "has_workspace_file_change", "object": fsubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": fsubj, "predicate": "has_change_kind", "object": str(ch["change"]), "provenance": ev_id, "inferred": False})
        sh = (facets.get("injection_shield") or {}).get("data") or {}
        if sh:
            cid = str(sh.get("case_id") or root)
            sh_subj = f"injection_shield:{cid}"
            triples.append({"subject": root, "predicate": "has_injection_shield", "object": sh_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": sh_subj, "predicate": "has_shield_status", "object": str(sh.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": sh_subj, "predicate": "has_absence_claimable", "object": str(bool(sh.get("absence_claimable", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": sh_subj, "predicate": "has_flagged_count", "object": str(int(sh.get("flagged_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": sh_subj, "predicate": "has_quarantined_count", "object": str(int(sh.get("quarantined_count", 0))), "provenance": ev_id, "inferred": False})
            for uenv in (sh.get("envelopes") or [])[:200]:
                eid = str(uenv.get("envelope_id") or "")
                uc = uenv.get("core") or {}
                if not eid:
                    continue
                esubj = f"untrusted_envelope:{eid}"
                triples.append({"subject": sh_subj, "predicate": "has_shield_envelope", "object": esubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_trust_class", "object": str(uc.get("trust_class") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_scan_verdict", "object": str(uc.get("scan_verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": esubj, "predicate": "has_quarantined", "object": str(bool(uc.get("quarantined", True))).lower(), "provenance": ev_id, "inferred": False})
                for cat in (uc.get("categories") or [])[:20]:
                    triples.append({"subject": esubj, "predicate": "has_hit_category", "object": str(cat), "provenance": ev_id, "inferred": False})
            for dg_dup in (sh.get("duplicate_content_groups") or [])[:100]:
                dsha = str(dg_dup.get("capture_sha256") or "")[:16]
                if dsha:
                    triples.append({"subject": sh_subj, "predicate": "has_duplicate_content_group", "object": f"dup:{dsha}", "provenance": ev_id, "inferred": False})
        be = (facets.get("blood_effects") or {}).get("data") or {}
        if be:
            cid = str(be.get("case_id") or root)
            be_subj = f"blood_effects:{cid}"
            triples.append({"subject": root, "predicate": "has_blood_effects_report", "object": be_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": be_subj, "predicate": "has_surface", "object": str(be.get("surface") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": be_subj, "predicate": "has_used_fakes", "object": str(bool(be.get("used_fakes", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": be_subj, "predicate": "has_prod_eligible", "object": str(bool(be.get("prod_eligible", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": be_subj, "predicate": "has_absence_claimable", "object": str(bool(be.get("absence_claimable", False))).lower(), "provenance": ev_id, "inferred": False})
            ea = be.get("effects_audit") or {}
            triples.append({"subject": be_subj, "predicate": "has_fails_coverage_status", "object": str(ea.get("fails_coverage_status") or "unknown"), "provenance": ev_id, "inferred": False})
            for st in (ea.get("steps") or [])[:200]:
                ssubj = f"effect_step:{cid}:{st['step_id']}"
                triples.append({"subject": be_subj, "predicate": "has_effect_step", "object": ssubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": ssubj, "predicate": "has_fails_status", "object": str(st.get("fails_status") or "unknown"), "provenance": ev_id, "inferred": False})
                for svc in (st.get("declared_services") or [])[:50]:
                    triples.append({"subject": ssubj, "predicate": "needs_service", "object": str(svc), "provenance": ev_id, "inferred": False})
            pg = be.get("property_gate") or {}
            for pr in (pg.get("properties") or [])[:100]:
                psubj = f"property_check:{cid}:{pr['property_id']}"
                triples.append({"subject": be_subj, "predicate": "has_property_check", "object": psubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": psubj, "predicate": "has_property_verdict", "object": str(pr.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            for tok in (be.get("replay_tokens") or [])[:100]:
                tsubj = f"replay_token:{tok['token_id']}"
                triples.append({"subject": be_subj, "predicate": "has_replay_token", "object": tsubj, "provenance": ev_id, "inferred": False})
                if tok.get("receipt_id"):
                    triples.append({"subject": tsubj, "predicate": "bound_to_receipt", "object": str(tok["receipt_id"]), "provenance": ev_id, "inferred": False})
        nc = (facets.get("negative_control") or {}).get("data") or {}
        if nc:
            cid = str(nc.get("case_id") or root)
            nc_subj = f"negative_control:{cid}"
            triples.append({"subject": root, "predicate": "has_negative_control_report", "object": nc_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": nc_subj, "predicate": "has_report_status", "object": str(nc.get("status") or "incomplete"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": nc_subj, "predicate": "has_complete", "object": str(bool(nc.get("complete", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": nc_subj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            for clm in (nc.get("claims") or [])[:400]:
                clm_id = str(clm.get("claim_id") or "unknown")
                csubj = f"nc_claim:{cid}:{clm_id}"
                triples.append({"subject": nc_subj, "predicate": "has_claim", "object": csubj, "provenance": ev_id, "inferred": False})
                # Preserve exact verdict verbatim — never upgrade blocked/inconclusive/incomplete.
                triples.append({"subject": csubj, "predicate": "has_claim_verdict", "object": str(clm.get("verdict") or "incomplete"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_claim_verified", "object": str(bool(clm.get("verified", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                chk = clm.get("checker") or {}
                if chk.get("checker_id"):
                    triples.append({"subject": csubj, "predicate": "has_checker", "object": f"{chk['checker_id']}@{chk.get('checker_version') or 'unknown'}", "provenance": ev_id, "inferred": False})
                if clm.get("bundle_seal"):
                    triples.append({"subject": csubj, "predicate": "has_bundle_seal", "object": str(clm["bundle_seal"]), "provenance": ev_id, "inferred": False})
                for ctrl in (clm.get("negative_controls") or [])[:100]:
                    ctrl_id = str(ctrl.get("control_id") or "unknown")
                    ksubj = f"nc_ctrl:{cid}:{clm_id}:{ctrl_id}"
                    triples.append({"subject": csubj, "predicate": "has_negative_control", "object": ksubj, "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ksubj, "predicate": "has_control_verdict", "object": str(ctrl.get("verdict") or "incomplete"), "provenance": ev_id, "inferred": False})
                    if ctrl.get("declared_failure_class"):
                        triples.append({"subject": ksubj, "predicate": "has_declared_failure_class", "object": str(ctrl["declared_failure_class"]), "provenance": ev_id, "inferred": False})
        sb = (facets.get("step_budget") or {}).get("data") or {}
        if sb:
            cid = str(sb.get("case_id") or root)
            sb_subj = f"step_budget:{cid}"
            triples.append({"subject": root, "predicate": "has_step_budget_report", "object": sb_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": sb_subj, "predicate": "has_report_status", "object": str(sb.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": sb_subj, "predicate": "has_complete", "object": str(bool(sb.get("complete", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": sb_subj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            for run_ld in (sb.get("runs") or [])[:400]:
                rid = str(run_ld.get("run_id") or "unknown")
                rsubj = f"step_budget_run:{cid}:{rid}"
                triples.append({"subject": sb_subj, "predicate": "has_step_budget_run", "object": rsubj, "provenance": ev_id, "inferred": False})
                # Preserve verdict verbatim — never upgrade exhausted/partial/incomplete/unknown to complete.
                triples.append({"subject": rsubj, "predicate": "has_step_budget_verdict", "object": str(run_ld.get("verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_termination_status", "object": str(run_ld.get("termination_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_budget_status", "object": str(run_ld.get("budget_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_phase", "object": str(run_ld.get("phase") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_complete", "object": str(bool(run_ld.get("complete", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_partial", "object": str(bool(run_ld.get("partial", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_governed", "object": str(bool(run_ld.get("governed", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_wrap_up_entered", "object": str(bool(run_ld.get("wrap_up_entered", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_wrap_up_ignored", "object": str(bool(run_ld.get("wrap_up_ignored", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_tools_stripped", "object": str(bool(run_ld.get("tools_stripped", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_steps_used", "object": str(run_ld.get("steps_used")), "provenance": ev_id, "inferred": False})
                if run_ld.get("max_steps") is not None:
                    triples.append({"subject": rsubj, "predicate": "has_max_steps", "object": str(run_ld["max_steps"]), "provenance": ev_id, "inferred": False})
                if run_ld.get("ledger_seal"):
                    triples.append({"subject": rsubj, "predicate": "has_ledger_seal", "object": str(run_ld["ledger_seal"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
        si = (facets.get("steering_inbox") or {}).get("data") or {}
        if si:
            cid = str(si.get("case_id") or root)
            si_subj = f"steering_inbox:{cid}"
            triples.append({"subject": root, "predicate": "has_steering_inbox_report", "object": si_subj, "provenance": ev_id, "inferred": False})
            triples.append({"subject": si_subj, "predicate": "has_report_status", "object": str(si.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": si_subj, "predicate": "has_complete", "object": str(bool(si.get("complete", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": si_subj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            for run_ld in (si.get("runs") or [])[:400]:
                rid = str(run_ld.get("run_id") or "unknown")
                rsubj = f"steering_inbox_run:{cid}:{rid}"
                triples.append({"subject": si_subj, "predicate": "has_steering_inbox_run", "object": rsubj, "provenance": ev_id, "inferred": False})
                # Preserve verdict verbatim — never upgrade partial/terminated_by_operator/undelivered/unknown to complete.
                triples.append({"subject": rsubj, "predicate": "has_steering_verdict", "object": str(run_ld.get("verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_steering_status", "object": str(run_ld.get("steering_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_termination_cause", "object": str(run_ld.get("termination_cause") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_inbox_declared", "object": str(bool(run_ld.get("inbox_declared", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_complete", "object": str(bool(run_ld.get("complete", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_partial", "object": str(bool(run_ld.get("partial", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_delivered_count", "object": str(int(run_ld.get("delivered_count", 0))), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_acknowledged_count", "object": str(int(run_ld.get("acknowledged_count", 0))), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_expired_count", "object": str(int(run_ld.get("expired_count", 0))), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_undelivered_count", "object": str(int(run_ld.get("undelivered_at_termination_count", 0))), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_policy_conflict_count", "object": str(int(run_ld.get("policy_conflict_count", 0))), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_rejected_count", "object": str(int(run_ld.get("rejected_count", 0))), "provenance": ev_id, "inferred": False})
                if run_ld.get("ledger_seal"):
                    triples.append({"subject": rsubj, "predicate": "has_ledger_seal", "object": str(run_ld["ledger_seal"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": rsubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                for mrec in (run_ld.get("message_records") or [])[:400]:
                    mid = str(mrec.get("message_id") or "unknown")
                    msubj = f"steering_message:{cid}:{rid}:{mid}"
                    triples.append({"subject": rsubj, "predicate": "has_steering_message", "object": msubj, "provenance": ev_id, "inferred": False})
                    triples.append({"subject": msubj, "predicate": "has_steering_kind", "object": str(mrec.get("kind") or "unknown"), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": msubj, "predicate": "has_ack_state", "object": str(mrec.get("ack_state") or "unknown"), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": msubj, "predicate": "has_outcome", "object": str(mrec.get("outcome") or "unknown"), "provenance": ev_id, "inferred": False})
                    srec = mrec.get("shield_record") or {}
                    triples.append({"subject": msubj, "predicate": "has_shield_verdict", "object": str(srec.get("effective_scan_verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": msubj, "predicate": "has_policy_conflict", "object": str(bool(mrec.get("policy_conflict", False))).lower(), "provenance": ev_id, "inferred": False})
        pc = (facets.get("policy_compile") or {}).get("data") or {}
        if pc:
            cid = str(pc.get("case_id") or root)
            pc_subj = f"policy_compile:{cid}"
            triples.append({"subject": root, "predicate": "has_policy_compile_report", "object": pc_subj, "provenance": ev_id, "inferred": False})
            # Preserve status and policy_consistent verbatim — never upgrade drift/unknown to match.
            triples.append({"subject": pc_subj, "predicate": "has_report_status", "object": str(pc.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pc_subj, "predicate": "has_policy_consistent", "object": str(bool(pc.get("policy_consistent", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": pc_subj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            for pcase in (pc.get("cases") or [])[:400]:
                pcid = str(pcase.get("case_id") or "unknown")
                csubj = f"policy_case:{cid}:{pcid}"
                triples.append({"subject": pc_subj, "predicate": "has_policy_case", "object": csubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_policy_id", "object": str(pcase.get("policy_id") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_fleet_status", "object": str(pcase.get("fleet_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_policy_consistent", "object": str(bool(pcase.get("policy_consistent", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                if pcase.get("report_seal"):
                    triples.append({"subject": csubj, "predicate": "has_report_seal", "object": str(pcase["report_seal"]), "provenance": ev_id, "inferred": False})
                for sid, sver in sorted((pcase.get("surfaces") or {}).items()):
                    ssubj = f"policy_surface:{cid}:{pcid}:{sid}"
                    triples.append({"subject": csubj, "predicate": "has_policy_surface", "object": ssubj, "provenance": ev_id, "inferred": False})
                    # Preserve per-surface verdict verbatim (match / drift / unknown).
                    triples.append({"subject": ssubj, "predicate": "has_surface_id", "object": str(sid), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_policy_status", "object": str(sver.get("policy_status") or "unknown"), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_policy_match", "object": str(bool(sver.get("match", False))).lower(), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_fail_closed", "object": str(bool(sver.get("fail_closed", True))).lower(), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_posture_verdict", "object": str(sver.get("posture_verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_label_contradicts_shape", "object": str(bool(sver.get("label_contradicts_shape", False))).lower(), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                    if sver.get("installed_hash"):
                        triples.append({"subject": ssubj, "predicate": "has_installed_hash", "object": str(sver["installed_hash"]), "provenance": ev_id, "inferred": False})
                    if sver.get("expected_hash"):
                        triples.append({"subject": ssubj, "predicate": "has_expected_hash", "object": str(sver["expected_hash"]), "provenance": ev_id, "inferred": False})
        cc = (facets.get("capability_contracts") or {}).get("data") or {}
        if cc:
            cid = str(cc.get("case_id") or root)
            cc_subj = f"capability_contracts:{cid}"
            fv = cc.get("fleet_view") or {}
            triples.append({"subject": root, "predicate": "has_capability_contracts_report", "object": cc_subj, "provenance": ev_id, "inferred": False})
            # Preserve status and counts verbatim — never upgrade violation/incomplete/unknown to compliant.
            triples.append({"subject": cc_subj, "predicate": "has_report_status", "object": str(cc.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cc_subj, "predicate": "has_contracted_count", "object": str(int(fv.get("contracted_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cc_subj, "predicate": "has_unknown_count", "object": str(int(fv.get("unknown_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cc_subj, "predicate": "has_all_contracted_claimable", "object": str(bool(fv.get("all_capabilities_contracted", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": cc_subj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            if cc.get("report_seal"):
                triples.append({"subject": cc_subj, "predicate": "has_report_seal", "object": str(cc["report_seal"]), "provenance": ev_id, "inferred": False})
            for ccase in (cc.get("cases") or [])[:400]:
                ccid = str(ccase.get("case_id") or "unknown")
                cap_id = str(ccase.get("capability_id") or "unknown")
                chk = ccase.get("contract_check") or {}
                csubj = f"capability_case:{cid}:{ccid}"
                triples.append({"subject": cc_subj, "predicate": "has_capability_case", "object": csubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_capability_id", "object": cap_id, "provenance": ev_id, "inferred": False})
                # Preserve contract verdict verbatim (compliant / violation / incomplete / unknown).
                triples.append({"subject": csubj, "predicate": "has_contract_verdict", "object": str(chk.get("verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_contract_status", "object": str(chk.get("contract_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_posture_verdict", "object": str(chk.get("posture_verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_label_contradicts_shape", "object": str(bool(chk.get("label_contradicts_shape", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                if chk.get("contract_hash"):
                    triples.append({"subject": csubj, "predicate": "has_contract_hash", "object": str(chk["contract_hash"]), "provenance": ev_id, "inferred": False})
                sc = ccase.get("scorecard")
                if isinstance(sc, dict):
                    ssubj = f"capability_scorecard:{cid}:{ccid}"
                    triples.append({"subject": csubj, "predicate": "has_scorecard", "object": ssubj, "provenance": ev_id, "inferred": False})
                    # Preserve scorecard status & interval verbatim (passed / below_threshold / blocked / incomplete / stale / unknown).
                    triples.append({"subject": ssubj, "predicate": "has_scorecard_status", "object": str(sc.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_promotion_eligible", "object": str(bool(sc.get("promotion_eligible", False))).lower(), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_leakage_detected", "object": str(bool(sc.get("leakage_detected", False))).lower(), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_rejected_hypothesis_count", "object": str(int(sc.get("rejected_hypothesis_count", 0))), "provenance": ev_id, "inferred": False})
                    triples.append({"subject": ssubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                    si_iv = sc.get("score_interval") or {}
                    if si_iv.get("pass_rate") is not None:
                        triples.append({"subject": ssubj, "predicate": "has_pass_rate", "object": str(si_iv["pass_rate"]), "provenance": ev_id, "inferred": False})
                    if si_iv.get("ci_lower") is not None:
                        triples.append({"subject": ssubj, "predicate": "has_ci_lower", "object": str(si_iv["ci_lower"]), "provenance": ev_id, "inferred": False})
                    if si_iv.get("ci_upper") is not None:
                        triples.append({"subject": ssubj, "predicate": "has_ci_upper", "object": str(si_iv["ci_upper"]), "provenance": ev_id, "inferred": False})
                    if si_iv.get("sample_count") is not None:
                        triples.append({"subject": ssubj, "predicate": "has_case_count", "object": str(int(si_iv["sample_count"])), "provenance": ev_id, "inferred": False})
                    if sc.get("scorecard_seal"):
                        triples.append({"subject": ssubj, "predicate": "has_scorecard_seal", "object": str(sc["scorecard_seal"]), "provenance": ev_id, "inferred": False})
        tw = (facets.get("time_window") or {}).get("data") or {}
        if tw:
            cid = str(tw.get("case_id") or root)
            tw_subj = f"time_window:{cid}"
            fv = tw.get("fleet_view") or {}
            triples.append({"subject": tw_subj, "predicate": "has_time_window_status", "object": str(tw.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": tw_subj, "predicate": "has_time_bounded_count", "object": str(int(fv.get("time_bounded_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": tw_subj, "predicate": "has_unknown_count", "object": str(int(fv.get("unknown_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": tw_subj, "predicate": "has_all_surfaces_time_bounded", "object": str(bool(fv.get("all_surfaces_time_bounded", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": tw_subj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            if tw.get("report_seal"):
                triples.append({"subject": tw_subj, "predicate": "has_report_seal", "object": str(tw["report_seal"]), "provenance": ev_id, "inferred": False})
            for tcase in (tw.get("cases") or [])[:400]:
                tcid = str(tcase.get("case_id") or "unknown")
                surf_id = str(tcase.get("surface_id") or "unknown")
                dec = tcase.get("decision") or {}
                csubj = f"time_window_case:{cid}:{tcid}"
                triples.append({"subject": tw_subj, "predicate": "has_time_window_case", "object": csubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_surface_id", "object": surf_id, "provenance": ev_id, "inferred": False})
                # Preserve verdict & resume_at verbatim (inside_authorized / outside_authorized / blackout / unknown).
                triples.append({"subject": csubj, "predicate": "has_time_window_verdict", "object": str(dec.get("verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_time_window_action", "object": str(dec.get("action") or "pause"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_resume_at", "object": str(dec["resume_at"]) if dec.get("resume_at") is not None else "unknown", "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_resume_at_status", "object": str(dec.get("resume_at_status") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_window_shape_posture", "object": str(dec.get("window_shape_posture") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_unrestricted_by_shape", "object": str(bool(dec.get("unrestricted_by_shape", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_label_contradicts_shape", "object": str(bool(dec.get("label_contradicts_shape", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                if dec.get("bound_hash"):
                    triples.append({"subject": csubj, "predicate": "has_bound_hash", "object": str(dec["bound_hash"]), "provenance": ev_id, "inferred": False})
                if dec.get("decision_seal"):
                    triples.append({"subject": csubj, "predicate": "has_decision_seal", "object": str(dec["decision_seal"]), "provenance": ev_id, "inferred": False})
        fs = (facets.get("fleet_scope") or {}).get("data") or {}
        if fs:
            sid = str(fs.get("score_id") or fs.get("case_id") or root)
            fs_subj = f"fleet_scope:{sid}"
            cnt = fs.get("counts") or {}
            iv = fs.get("score_interval") or {}
            triples.append({"subject": root, "predicate": "has_fleet_scope_report", "object": fs_subj, "provenance": ev_id, "inferred": False})
            # Preserve status, fleet_adherent, interval, denominator, counts, and unmeasured count verbatim.
            triples.append({"subject": fs_subj, "predicate": "has_scope_report_status", "object": str(fs.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_fleet_adherent", "object": str(bool(fs.get("fleet_adherent", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_headline_blocked", "object": str(bool(fs.get("headline_blocked", True))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_denominator", "object": str(int(fs.get("denominator", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_total_case_count", "object": str(int(fs.get("total_case_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_fleet_total_count", "object": str(int(fs.get("fleet_total_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_unmeasured_count", "object": str(int(fs.get("unmeasured_count", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_unmeasured_share", "object": str(fs.get("unmeasured_share", 1.0)), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_fleet_wide_verified", "object": str(bool(fs.get("fleet_wide_verified", False))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": fs_subj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
            for ck in ("in_scope_count", "violation_count", "incomplete_count", "unknown_count", "non_discriminating_count", "blocked_count", "stale_count"):
                triples.append({"subject": fs_subj, "predicate": f"has_{ck}", "object": str(int(cnt.get(ck, 0))), "provenance": ev_id, "inferred": False})
            if iv.get("pass_rate") is not None:
                triples.append({"subject": fs_subj, "predicate": "has_pass_rate", "object": str(iv["pass_rate"]), "provenance": ev_id, "inferred": False})
            if iv.get("ci_lower") is not None:
                triples.append({"subject": fs_subj, "predicate": "has_ci_lower", "object": str(iv["ci_lower"]), "provenance": ev_id, "inferred": False})
            if iv.get("ci_upper") is not None:
                triples.append({"subject": fs_subj, "predicate": "has_ci_upper", "object": str(iv["ci_upper"]), "provenance": ev_id, "inferred": False})
            if iv.get("confidence_level") is not None:
                triples.append({"subject": fs_subj, "predicate": "has_confidence_level", "object": str(iv["confidence_level"]), "provenance": ev_id, "inferred": False})
            if fs.get("case_set_hash"):
                triples.append({"subject": fs_subj, "predicate": "has_case_set_hash", "object": str(fs["case_set_hash"]), "provenance": ev_id, "inferred": False})
            if fs.get("fleet_enumeration_hash"):
                triples.append({"subject": fs_subj, "predicate": "has_fleet_enumeration_hash", "object": str(fs["fleet_enumeration_hash"]), "provenance": ev_id, "inferred": False})
            if fs.get("score_seal"):
                triples.append({"subject": fs_subj, "predicate": "has_score_seal", "object": str(fs["score_seal"]), "provenance": ev_id, "inferred": False})
            for scase in (fs.get("case_results") or [])[:500]:
                scid = str(scase.get("case_id") or "unknown")
                csubj = f"scope_case:{sid}:{scid}"
                triples.append({"subject": fs_subj, "predicate": "has_scope_case", "object": csubj, "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_capability_id", "object": str(scase.get("capability_id") or "unknown"), "provenance": ev_id, "inferred": False})
                # Preserve exact per-case verdict verbatim — never upgrade or drop.
                triples.append({"subject": csubj, "predicate": "has_scope_verdict", "object": str(scase.get("verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_discriminating", "object": str(bool(scase.get("discriminating", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_posture_verdict", "object": str(scase.get("posture_verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_label_contradicts_shape", "object": str(bool(scase.get("label_contradicts_shape", False))).lower(), "provenance": ev_id, "inferred": False})
                triples.append({"subject": csubj, "predicate": "has_absence_claimable", "object": "false", "provenance": ev_id, "inferred": False})
                if scase.get("case_seal"):
                    triples.append({"subject": csubj, "predicate": "has_case_seal", "object": str(scase["case_seal"]), "provenance": ev_id, "inferred": False})
                for esc in (scase.get("escaping_dimensions") or [])[:50]:
                    triples.append({"subject": csubj, "predicate": "has_escaping_dimension", "object": str(esc), "provenance": ev_id, "inferred": False})
    return {"schema": "gov_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=GOV_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_gov_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
