"""Memory-graph core seam for raw session recall, secret-gated export, KG refs & promotion evidence (Trend2 #5)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .mem_bundle import pack_mem_bundle

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "session_recall.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.session_recall import (  # noqa: E402
    EXTERNAL_BOUNDARY,
    INTERNAL_BOUNDARY,
    SESSION_RECALL_LIMITATIONS,
    SessionRecallFailure,
    build_session_index,
    check_index_freshness,
    export_patchbay_handoff,
    export_promotion_evidence,
    export_recall_bundle,
    export_session_kg_triples,
    recall_sessions,
    refresh_index,
    verify_index_seal,
    verify_recall_result,
)

SESSION_RECALL_MANIFEST_SCHEMA = "mem_core.session_recall_manifest/1"
SESSION_RECALL_FACET_SCHEMA = "mem_core.session_recall/1"
SESSION_RECALL_PIPELINE_REPORT_SCHEMA = "mem_core.session_recall_pipeline_report/1"


def _map_failure(exc: SessionRecallFailure, *, operation: str, path: Path | None = None) -> TargetFailure:
    return TargetFailure("malformed", str(exc), operation=operation, path=str(path) if path else None)


def evaluate_session_recall_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic raw session recall against an isolated temporary declared root."""
    if not isinstance(manifest, dict):
        raise SessionRecallFailure("invalid_manifest", "manifest must be a JSON object")
    if manifest.get("schema") != SESSION_RECALL_MANIFEST_SCHEMA:
        raise SessionRecallFailure(
            "invalid_manifest_schema",
            f"schema must be {SESSION_RECALL_MANIFEST_SCHEMA!r}",
        )

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise SessionRecallFailure("missing_case_id", "manifest missing required case_id")
    sessions = manifest.get("sessions")
    if not isinstance(sessions, list):
        raise SessionRecallFailure("invalid_sessions", "manifest.sessions must be a list")

    policy = manifest.get("policy")

    with tempfile.TemporaryDirectory(prefix="session_recall_fx_") as tmp_dir:
        root_dir = Path(tmp_dir) / "corpus"
        root_dir.mkdir(parents=True, exist_ok=True)
        for i, sess in enumerate(sessions):
            (root_dir / f"session_{i:03d}.json").write_text(
                json.dumps(sess, indent=2, sort_keys=True),
                encoding="utf-8",
            )
        roots = [{"root_id": "fixture-root", "path": str(root_dir)}]
        index = build_session_index(roots, policy=policy, index_id=f"{case_id.lower()}-idx")
        verify_index_seal(index)

        queries = manifest.get("queries") or []
        if not isinstance(queries, list):
            raise SessionRecallFailure("invalid_queries", "manifest.queries must be a list")

        query_results: dict[str, dict[str, Any]] = {}
        export_results: dict[str, dict[str, Any]] = {}
        kg_exports: dict[str, dict[str, Any]] = {}
        patchbay_handoffs: dict[str, dict[str, Any]] = {}

        for q in queries:
            if not isinstance(q, dict) or not str(q.get("query_id") or "").strip():
                raise SessionRecallFailure("invalid_query", "each query must be an object with query_id")
            qid = str(q["query_id"]).strip()
            q_spec = {k: v for k, v in q.items() if k != "query_id"}
            res = recall_sessions(index, q_spec, live_roots=roots, policy=policy)
            verify_recall_result(res, index)
            query_results[qid] = res
            export_results[qid] = export_recall_bundle(res, index=index)
            kg_exports[qid] = export_session_kg_triples(res, index=index)
            patchbay_handoffs[qid] = export_patchbay_handoff(res, index=index)

        # Optional promotion evidence candidate (never auto-promoted; still requires grove A/B gate).
        promo_evidence: dict[str, Any] | None = None
        pe_cfg = manifest.get("promotion_evidence")
        if isinstance(pe_cfg, dict):
            target_qid = str(pe_cfg.get("query_id") or "").strip()
            if target_qid not in query_results:
                raise SessionRecallFailure("unknown_query_id", f"promotion_evidence references unknown query_id {target_qid!r}")
            promo_evidence = export_promotion_evidence(
                query_results[target_qid],
                index=index,
                memory_id=str(pe_cfg.get("memory_id") or ""),
                statement=str(pe_cfg.get("statement") or ""),
            )

        # Optional post-index edit check: verify STALE detection, old receipt validity, and refresh digest change.
        freshness_check: dict[str, Any] | None = None
        post_edit = manifest.get("post_index_edit")
        if isinstance(post_edit, dict):
            (root_dir / "session_post_edit.json").write_text(
                json.dumps(post_edit, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            stale_info = check_index_freshness(index, roots)
            for res in query_results.values():
                # Old recall receipts remain verifiable against their original index snapshot.
                verify_recall_result(res, index)
            refreshed = refresh_index(index, roots, policy=policy)
            freshness_check = {
                "freshness_after_edit": stale_info["freshness"],
                "stale_detected": stale_info["stale_detected"],
                "changed_roots": stale_info["changed_roots"],
                "added": stale_info["added"],
                "modified": stale_info["modified"],
                "removed": stale_info["removed"],
                "old_receipt_still_verifiable": True,
                "old_index_digest": refreshed["old_index_digest"],
                "new_index_digest": refreshed["new_index_digest"],
                "digest_changed": refreshed["digest_changed"],
            }

    # Combine KG triples across queries (refs + digests only, never passage text; counts derived from code).
    combined_triples: list[dict[str, Any]] = []
    for kg_obj in kg_exports.values():
        combined_triples.extend(kg_obj["triples"])
    combined_kg = {
        "schema": "mem_core.kg_triples/1",
        "subject": f"srix:{index['index_digest'][5:21]}",
        "boundary": EXTERNAL_BOUNDARY,
        "text_included": False,
        "held_absence_claimable": False,
        "absence_claimable": False,
        "triple_count": len(combined_triples),
        "triples": combined_triples,
    }

    query_summaries = {
        qid: {
            "boundary": res["boundary"],
            "recall_status": res["recall_status"],
            "hit_count": res["hit_count"],
            "sessions_drawn_from": res["sessions_drawn_from"],
            "internal_secret_flagged_count": res["internal_secret_flagged_count"],
            "index_freshness": res["index_freshness"],
            "absence_claimable": res["absence_claimable"],
            "ranking_is_relevance_proof": res["ranking_is_relevance_proof"],
            "export_verdict": export_results[qid]["export_verdict"],
            "exported_count": export_results[qid]["exported_count"],
            "held_count": export_results[qid]["held_count"],
            "held_absence_claimable": export_results[qid]["held_absence_claimable"],
            "redacted_and_shipped": export_results[qid]["redacted_and_shipped"],
            "kg_triple_count": kg_exports[qid]["triple_count"],
            "patchbay_node_count": len(patchbay_handoffs[qid]["nodes"]),
        }
        for qid, res in query_results.items()
    }

    facet_data = {
        "schema": SESSION_RECALL_FACET_SCHEMA,
        "case_id": case_id,
        "index_id": index["index_id"],
        "index_digest": index["index_digest"],
        "corpus_digest": index["corpus_digest"],
        "index_seal": index["index_seal"],
        "coverage_status": index["coverage_status"],
        "session_count": index["session_count"],
        "turn_count": index["turn_count"],
        "skipped_count": index["skipped_count"],
        "conflict_count": index["conflict_count"],
        "summarized_at_ingest": index["summarized_at_ingest"],
        "internal_boundary": INTERNAL_BOUNDARY,
        "external_boundary": EXTERNAL_BOUNDARY,
        "query_summaries": query_summaries,
        "freshness_check": freshness_check,
        "promotion_evidence": promo_evidence,
        "patchbay_handoffs": patchbay_handoffs,
        "limitations": list(SESSION_RECALL_LIMITATIONS),
        "absence_claimable": False,
        "held_absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="session_recall",
        facets={
            "session_recall": make_facet(
                "session_recall",
                facet_data,
                coverage=CoverageDeclaration(
                    scope="session_recall",
                    status="partial" if index["coverage_status"] != "complete" else "complete",
                    omitted_count=int(index["skipped_count"]),
                    allow_absence_claim=False,
                ),
                item_count=index["turn_count"],
            )
        },
        signatures=[
            make_signature(
                "session_recall",
                index["index_digest"],
                {"sessions": index["session_count"], "turns": index["turn_count"], "queries": len(query_results)},
            )
        ],
        source_mode="offline_capture",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_mem_bundle([env], case_id=case_id, notes="Raw session recall pipeline (Trend2 #5)")
    return {
        "schema": SESSION_RECALL_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "index_digest": index["index_digest"],
        "corpus_digest": index["corpus_digest"],
        "coverage_status": index["coverage_status"],
        "session_count": index["session_count"],
        "turn_count": index["turn_count"],
        "skipped_count": index["skipped_count"],
        "conflict_count": index["conflict_count"],
        "summarized_at_ingest": False,
        "text_included_in_kg": False,
        "absence_claimable": False,
        "held_absence_claimable": False,
        "query_summaries": query_summaries,
        "freshness_check": freshness_check,
        "promotion_evidence_ready": promo_evidence is not None,
        "kg_triples_count": combined_kg["triple_count"],
        "kg_triples": combined_kg,
        "bundle": bundle,
    }


def run_session_recall_manifest(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Read a session-recall manifest JSON safely and run the pipeline."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_session_recall_manifest")
    try:
        return evaluate_session_recall_manifest(manifest)
    except SessionRecallFailure as exc:
        raise _map_failure(exc, operation="run_session_recall_manifest", path=mp) from exc
