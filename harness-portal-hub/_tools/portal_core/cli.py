"""Pure-stdlib CLI entrypoint for harness-portal-hub."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.acp_bridge import route_acp_handoff, validate_agent_card  # noqa: E402
from portal_core.connectors import audit_connector_spec, fetch_local_source, query_sqlite_readonly  # noqa: E402
from portal_core.federated_hub_query import run_federated_hub_query_manifest  # noqa: E402
from portal_core.streamhouse_union import run_streamhouse_union_manifest  # noqa: E402
from portal_core.trust_tier_promotion import run_trust_tier_promotion_manifest  # noqa: E402
from portal_core.idempotent_merge import run_idempotent_merge_manifest  # noqa: E402
from portal_core.snapshot_asof import run_snapshot_asof_manifest  # noqa: E402
from portal_core.describe_before_query import run_describe_before_query_manifest  # noqa: E402
from portal_core.metric_caveat_semantics import run_metric_caveat_manifest  # noqa: E402
from portal_core.checkpointed_stream_ingest import run_stream_ingest_manifest  # noqa: E402
from portal_core.anti_rationalization_ledger import run_anti_rationalization_manifest  # noqa: E402
from portal_core.edge_provenance_tiers import run_edge_provenance_manifest  # noqa: E402
from portal_core.reuse_ladder_audit import run_reuse_ladder_manifest  # noqa: E402
from portal_core.doc_roundtrip_fidelity import run_doc_roundtrip_manifest  # noqa: E402
from portal_core.design_slop_detector import run_design_slop_manifest  # noqa: E402
from portal_core.compression_fidelity import run_compression_fidelity_manifest  # noqa: E402
from portal_core.guided_tour_coverage import run_guided_tour_manifest  # noqa: E402
from portal_core.skill_trigger_eval import run_skill_trigger_manifest  # noqa: E402
from portal_core.claim_citation_audit import run_claim_citation_manifest  # noqa: E402
from portal_core.knowledge_lifecycle import run_knowledge_lifecycle_manifest  # noqa: E402
from portal_core.contradiction_resolver import run_contradiction_resolver_manifest  # noqa: E402
from portal_core.retraction_derived_copies import run_retraction_manifest  # noqa: E402
from portal_core.adversarial_demotion_gate import run_demotion_manifest  # noqa: E402
from portal_core.ingest_scope_gate import run_ingest_scope_manifest  # noqa: E402
from portal_core.query_gap_honesty import run_query_gap_manifest  # noqa: E402
from portal_core.export_eligibility_guard import run_export_eligibility_manifest  # noqa: E402
from portal_core.vocabulary_elicitation import run_vocabulary_elicitation_manifest  # noqa: E402
from portal_core.reuse_audit import run_reuse_audit_manifest  # noqa: E402
from portal_core.ladder_rung_honesty import run_ladder_rung_manifest  # noqa: E402
from portal_core.competency_question_session import run_cqs_manifest  # noqa: E402
from portal_core.term_basket_import import run_tbi_manifest  # noqa: E402
from portal_core.vocab_overlap_mapping import run_vom_manifest  # noqa: E402
from portal_core.guardrail_checker_placement import run_gcp_manifest  # noqa: E402
from portal_core.relation_provenance_entity import run_rpe_manifest  # noqa: E402
from portal_core.conversion_loss_ledger import run_cll_manifest  # noqa: E402
from portal_core.unified_selector import run_us_manifest  # noqa: E402
from portal_core.selector_edit_plan import run_sep_manifest  # noqa: E402
from portal_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from portal_core.kinetic_actions import audit_action_catalog, evaluate_kinetic_action  # noqa: E402
from portal_core.mcp_bridge import audit_mcp_server, build_mcp_jsonrpc_frame  # noqa: E402
from portal_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402
from portal_core.registry import load_registry, register_portal  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness-portal-hub",
        description="Portal-Hub CLI: universal local/cloud storage, SQLite/DB connectors, MCP bridges & ACP/A2A handoffs.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run-pipeline")
    p_run.add_argument("manifest")
    p_run.add_argument("--detail", default="complete")

    p_fetch = sub.add_parser("fetch-source")
    p_fetch.add_argument("path")
    p_fetch.add_argument("--max-rows", type=int, default=200)

    p_sql = sub.add_parser("query-sqlite")
    p_sql.add_argument("database")
    p_sql.add_argument("--sql", required=True)
    p_sql.add_argument("--max-rows", type=int, default=200)

    p_conn = sub.add_parser("audit-connector")
    p_conn.add_argument("spec")

    p_mcp = sub.add_parser("audit-mcp")
    p_mcp.add_argument("spec")

    p_frame = sub.add_parser("mcp-frame")
    p_frame.add_argument("method")
    p_frame.add_argument("--params", default="{}")
    p_frame.add_argument("--correlation-id", default="mcp-corr-001")

    p_card = sub.add_parser("validate-agent-card")
    p_card.add_argument("card")

    p_acp = sub.add_parser("route-acp")
    p_acp.add_argument("handoff")

    p_reg = sub.add_parser("register-portal")
    p_reg.add_argument("name")
    p_reg.add_argument("--kind", required=True)
    p_reg.add_argument("--uri", required=True)
    p_reg.add_argument("--registry", default=None)

    p_list = sub.add_parser("list-portals")
    p_list.add_argument("--registry", default=None)

    p_ins = sub.add_parser("inspect-bundle")
    p_ins.add_argument("bundle")

    p_kg = sub.add_parser("kg-export")
    p_kg.add_argument("bundle")

    p_kcat = sub.add_parser("audit-actions")
    p_kcat.add_argument("catalog")

    p_kcall = sub.add_parser("eval-action")
    p_kcall.add_argument("call")
    p_kcall.add_argument("--catalog", required=True)

    p_fhq = sub.add_parser("federated-hub-query")
    p_fhq.add_argument("manifest")
    p_fhq.add_argument("--as-of", default=None)
    p_fhq.add_argument("--detail", default="summary")

    p_shu = sub.add_parser("streamhouse-union")
    p_shu.add_argument("manifest")
    p_shu.add_argument("--as-of", default=None)
    p_shu.add_argument("--detail", default="summary")

    p_ttp = sub.add_parser("trust-tier-promotion")
    p_ttp.add_argument("manifest")
    p_ttp.add_argument("--as-of", default=None)
    p_ttp.add_argument("--detail", default="summary")

    p_idm = sub.add_parser("idempotent-merge")
    p_idm.add_argument("manifest")
    p_idm.add_argument("--as-of", default=None)
    p_idm.add_argument("--detail", default="summary")

    p_snp = sub.add_parser("snapshot-asof")
    p_snp.add_argument("manifest")
    p_snp.add_argument("--as-of", default=None)
    p_snp.add_argument("--detail", default="summary")

    p_dbq = sub.add_parser("describe-before-query")
    p_dbq.add_argument("manifest")
    p_dbq.add_argument("--as-of", default=None)
    p_dbq.add_argument("--detail", default="summary")

    p_mcs = sub.add_parser("metric-caveat-semantics")
    p_mcs.add_argument("manifest")
    p_mcs.add_argument("--as-of", default=None)
    p_mcs.add_argument("--detail", default="summary")

    p_csi = sub.add_parser("checkpointed-stream-ingest")
    p_csi.add_argument("manifest")
    p_csi.add_argument("--as-of", default=None)
    p_csi.add_argument("--detail", default="summary")

    p_arl = sub.add_parser("anti-rationalization-ledger")
    p_arl.add_argument("manifest")
    p_arl.add_argument("--as-of", default=None)
    p_arl.add_argument("--detail", default="summary")

    p_ept = sub.add_parser("edge-provenance-tiers")
    p_ept.add_argument("manifest")
    p_ept.add_argument("--as-of", default=None)
    p_ept.add_argument("--detail", default="summary")

    p_rla = sub.add_parser("reuse-ladder-audit")
    p_rla.add_argument("manifest")
    p_rla.add_argument("--as-of", default=None)
    p_rla.add_argument("--detail", default="summary")

    p_drf = sub.add_parser("doc-roundtrip-fidelity")
    p_drf.add_argument("manifest")
    p_drf.add_argument("--as-of", default=None)
    p_drf.add_argument("--detail", default="summary")

    p_dsd = sub.add_parser("design-slop-detector")
    p_dsd.add_argument("manifest")
    p_dsd.add_argument("--as-of", default=None)
    p_dsd.add_argument("--detail", default="summary")

    p_cf = sub.add_parser("compression-fidelity")
    p_cf.add_argument("manifest")
    p_cf.add_argument("--as-of", default=None)
    p_cf.add_argument("--detail", default="summary")

    p_gtc = sub.add_parser("guided-tour-coverage")
    p_gtc.add_argument("manifest")
    p_gtc.add_argument("--as-of", default=None)
    p_gtc.add_argument("--detail", default="summary")

    p_ste = sub.add_parser("skill-trigger-eval")
    p_ste.add_argument("manifest")
    p_ste.add_argument("--as-of", default=None)
    p_ste.add_argument("--detail", default="summary")

    p_cca = sub.add_parser("claim-citation-audit")
    p_cca.add_argument("manifest")
    p_cca.add_argument("--as-of", default=None)
    p_cca.add_argument("--detail", default="summary")

    p_klc = sub.add_parser("knowledge-lifecycle")
    p_klc.add_argument("manifest")
    p_klc.add_argument("--as-of", default=None)
    p_klc.add_argument("--detail", default="summary")

    p_cr = sub.add_parser("contradiction-resolver")
    p_cr.add_argument("manifest")
    p_cr.add_argument("--as-of", default=None)
    p_cr.add_argument("--detail", default="summary")

    p_rdc = sub.add_parser("retraction-derived-copies")
    p_rdc.add_argument("manifest")
    p_rdc.add_argument("--as-of", default=None)
    p_rdc.add_argument("--detail", default="summary")

    p_adg = sub.add_parser("adversarial-demotion-gate")
    p_adg.add_argument("manifest")
    p_adg.add_argument("--as-of", default=None)
    p_adg.add_argument("--detail", default="summary")

    p_isg = sub.add_parser("ingest-scope-gate")
    p_isg.add_argument("manifest")
    p_isg.add_argument("--as-of", default=None)
    p_isg.add_argument("--detail", default="summary")

    p_qgh = sub.add_parser("query-gap-honesty")
    p_qgh.add_argument("manifest")
    p_qgh.add_argument("--as-of", default=None)
    p_qgh.add_argument("--detail", default="summary")

    p_eeg = sub.add_parser("export-eligibility-guard")
    p_eeg.add_argument("manifest")
    p_eeg.add_argument("--as-of", default=None)
    p_eeg.add_argument("--detail", default="summary")

    p_vel = sub.add_parser("vocabulary-elicitation")
    p_vel.add_argument("manifest")
    p_vel.add_argument("--as-of", default=None)
    p_vel.add_argument("--detail", default="summary")

    p_rau = sub.add_parser("reuse-audit")
    p_rau.add_argument("manifest")
    p_rau.add_argument("--as-of", default=None)
    p_rau.add_argument("--detail", default="summary")

    p_lrh = sub.add_parser("ladder-rung-honesty")
    p_lrh.add_argument("manifest")
    p_lrh.add_argument("--as-of", default=None)
    p_lrh.add_argument("--detail", default="summary")

    p_cqs = sub.add_parser("competency-question-session")
    p_cqs.add_argument("manifest")
    p_cqs.add_argument("--as-of", default=None)
    p_cqs.add_argument("--detail", default="summary")

    p_tbi = sub.add_parser("term-basket-import")
    p_tbi.add_argument("manifest")
    p_tbi.add_argument("--as-of", default=None)
    p_tbi.add_argument("--detail", default="summary")

    p_vom = sub.add_parser("vocab-overlap-mapping")
    p_vom.add_argument("manifest")
    p_vom.add_argument("--as-of", default=None)
    p_vom.add_argument("--detail", default="summary")

    p_gcp = sub.add_parser("guardrail-checker-placement")
    p_gcp.add_argument("manifest")
    p_gcp.add_argument("--as-of", default=None)
    p_gcp.add_argument("--detail", default="summary")

    p_rpe = sub.add_parser("relation-provenance-entity")
    p_rpe.add_argument("manifest")
    p_rpe.add_argument("--as-of", default=None)
    p_rpe.add_argument("--detail", default="summary")

    p_cll = sub.add_parser("conversion-loss-ledger")
    p_cll.add_argument("manifest")
    p_cll.add_argument("--as-of", default=None)
    p_cll.add_argument("--detail", default="summary")

    p_us = sub.add_parser("unified-selector")
    p_us.add_argument("manifest")
    p_us.add_argument("--as-of", default=None)
    p_us.add_argument("--detail", default="summary")

    p_sep = sub.add_parser("selector-edit-plan")
    p_sep.add_argument("manifest")
    p_sep.add_argument("--as-of", default=None)
    p_sep.add_argument("--detail", default="summary")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "run-pipeline":
            out = run_pipeline(args.manifest, detail=args.detail)
        elif args.cmd == "fetch-source":
            out = fetch_local_source(args.path, max_rows=args.max_rows)
        elif args.cmd == "query-sqlite":
            out = query_sqlite_readonly(args.database, args.sql, max_rows=args.max_rows)
        elif args.cmd == "audit-connector":
            out = audit_connector_spec(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "audit-mcp":
            out = audit_mcp_server(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "mcp-frame":
            out = build_mcp_jsonrpc_frame(args.method, json.loads(args.params), correlation_id=args.correlation_id)
        elif args.cmd == "validate-agent-card":
            out = validate_agent_card(bounded_read_json(args.card), target_path=str(args.card))
        elif args.cmd == "route-acp":
            out = route_acp_handoff(bounded_read_json(args.handoff), target_path=str(args.handoff))
        elif args.cmd == "register-portal":
            out = register_portal(args.name, args.kind, args.uri, registry_path=args.registry)
        elif args.cmd == "list-portals":
            out = load_registry(args.registry)
        elif args.cmd == "inspect-bundle":
            raw = bounded_read_json(args.bundle)
            out = verify_bundle(raw.get("bundle", raw))
        elif args.cmd == "audit-actions":
            out = audit_action_catalog(bounded_read_json(args.catalog), target_path=str(args.catalog))
        elif args.cmd == "eval-action":
            out = evaluate_kinetic_action(
                bounded_read_json(args.call),
                bounded_read_json(args.catalog),
                target_path=str(args.call),
            )
        elif args.cmd == "federated-hub-query":
            out = run_federated_hub_query_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "streamhouse-union":
            out = run_streamhouse_union_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "trust-tier-promotion":
            out = run_trust_tier_promotion_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "idempotent-merge":
            out = run_idempotent_merge_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "snapshot-asof":
            out = run_snapshot_asof_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "describe-before-query":
            out = run_describe_before_query_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "metric-caveat-semantics":
            out = run_metric_caveat_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "checkpointed-stream-ingest":
            out = run_stream_ingest_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "anti-rationalization-ledger":
            out = run_anti_rationalization_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "edge-provenance-tiers":
            out = run_edge_provenance_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "reuse-ladder-audit":
            out = run_reuse_ladder_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "doc-roundtrip-fidelity":
            out = run_doc_roundtrip_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "design-slop-detector":
            out = run_design_slop_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "compression-fidelity":
            out = run_compression_fidelity_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "guided-tour-coverage":
            out = run_guided_tour_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "skill-trigger-eval":
            out = run_skill_trigger_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "claim-citation-audit":
            out = run_claim_citation_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "knowledge-lifecycle":
            out = run_knowledge_lifecycle_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "contradiction-resolver":
            out = run_contradiction_resolver_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "retraction-derived-copies":
            out = run_retraction_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "adversarial-demotion-gate":
            out = run_demotion_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "ingest-scope-gate":
            out = run_ingest_scope_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "query-gap-honesty":
            out = run_query_gap_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "export-eligibility-guard":
            out = run_export_eligibility_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "vocabulary-elicitation":
            out = run_vocabulary_elicitation_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "reuse-audit":
            out = run_reuse_audit_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "ladder-rung-honesty":
            out = run_ladder_rung_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "competency-question-session":
            out = run_cqs_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "term-basket-import":
            out = run_tbi_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "vocab-overlap-mapping":
            out = run_vom_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "guardrail-checker-placement":
            out = run_gcp_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "relation-provenance-entity":
            out = run_rpe_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "conversion-loss-ledger":
            out = run_cll_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "unified-selector":
            out = run_us_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        elif args.cmd == "selector-edit-plan":
            out = run_sep_manifest(args.manifest, as_of_utc=args.as_of, detail=args.detail)
        else:
            raw = bounded_read_json(args.bundle)
            out = export_kg_triples(raw.get("bundle", raw))
    except (TargetFailure, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2), file=sys.stderr)
        return 2

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
