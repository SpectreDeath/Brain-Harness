"""Deterministic synthetic fixture generator for Synthadoc #2 knowledge lifecycle + retrieval eligibility."""

from __future__ import annotations

from typing import Any

from _compose import knowledge_lifecycle as klc

AS_OF = "2026-12-29T14:00:00Z"
T_REC = "2026-12-29T13:30:00Z"
T_REC_2 = "2026-12-29T13:35:00Z"
T_REC_3 = "2026-12-29T13:40:00Z"

_ACTIVE_REC1_BODY = "Active specification record for Subject-1."
_DRAFT_REC1_BODY = "Draft body for Subject-1."
_CLEAN_LINT_EV = "Schema and link lint passed cleanly for Subject-1."
CLEAN_LINT = {
    "lint_passed": True,
    "lint_digest": klc.compute_lint_digest(klc.compute_text_digest(_ACTIVE_REC1_BODY), True, _CLEAN_LINT_EV),
    "evidence_text": _CLEAN_LINT_EV,
}
DRAFT_CLEAN_LINT = {
    "lint_passed": True,
    "lint_digest": klc.compute_lint_digest(klc.compute_text_digest(_DRAFT_REC1_BODY), True, _CLEAN_LINT_EV),
    "evidence_text": _CLEAN_LINT_EV,
}


def _rec(record_id: str, run_id: str, body_text: str, state: str, **kw: Any) -> dict[str, Any]:
    kw.setdefault("recorded_at_utc", T_REC)
    kw.setdefault("age_seconds", 600)
    return klc.build_knowledge_record(
        record_id=record_id,
        run_id=run_id,
        body_text=body_text,
        state=state,
        **kw,
    )


def _tr(
    transition_id: str,
    run_id: str,
    record_id: str,
    from_state: str,
    to_state: str,
    *,
    trigger: str = "manual",
    reason: str | None = "Lifecycle update recorded after review.",
    body_text: str = "prior body",
    content_snapshot_digest: str | None = None,
    recorded_at_utc: str = T_REC,
    **kw: Any,
) -> dict[str, Any]:
    snap = content_snapshot_digest if content_snapshot_digest is not None else klc.compute_text_digest(body_text)
    return klc.build_transition_record(
        transition_id=transition_id,
        run_id=run_id,
        record_id=record_id,
        from_state=from_state,
        to_state=to_state,
        trigger=trigger,
        reason=reason,
        prior_state=from_state,
        content_snapshot_digest=snap,
        recorded_at_utc=recorded_at_utc,
        **kw,
    )


def _base_records(run_id: str, *, archived_refs: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    refs = (
        [{"ref_id": "ref-1", "source_record_id": "rec-1", "ref_kind": "link", "status": "cleaned", "detail": "Updated."}]
        if archived_refs is None
        else archived_refs
    )
    return [
        _rec("rec-1", run_id, "Active specification record for Subject-1.", "active", lint_record=CLEAN_LINT),
        _rec("rec-2", run_id, "Stale specification record for Subject-2.", "stale", age_seconds=700_000),
        _rec("rec-3", run_id, "Draft specification record for Subject-3.", "draft"),
        _rec("rec-4", run_id, "Contradicted specification record for Subject-4.", "contradicted"),
        _rec("rec-5", run_id, "Archived specification record for Subject-5.", "archived", inbound_references=refs),
    ]


def _base_transitions(run_id: str) -> list[dict[str, Any]]:
    return [
        _tr(
            "tr-1", run_id, "rec-1", "draft", "active",
            trigger="clean_draft_promotion",
            reason="Draft promoted after clean lint check.",
            body_text="Draft body for Subject-1.",
            trigger_evidence="Clean lint pass verified for Subject-1.",
            lint_record=CLEAN_LINT,
            recorded_at_utc=T_REC,
        ),
        _tr(
            "tr-2", run_id, "rec-2", "active", "stale",
            trigger="stale_detection",
            reason="Record exceeded max active age threshold.",
            body_text="Active body for Subject-2.",
            trigger_evidence="Age threshold exceeded for Subject-2.",
            recorded_at_utc=T_REC_2,
        ),
        _tr(
            "tr-3", run_id, "rec-5", "active", "archived",
            trigger="archive_cascade",
            reason="Record archived with inbound link cleanup.",
            body_text="Active body for Subject-5.",
            recorded_at_utc=T_REC_3,
        ),
    ]


def _corp(run_id: str, expected_ids: list[str], total_tr: int, *, total_rec: int | None = None) -> dict[str, Any]:
    return klc.build_corpus_inventory(
        corpus_id=f"corp-{run_id}",
        run_id=run_id,
        recorded_at_utc=T_REC,
        expected_record_ids=expected_ids,
        declared_total_records=len(expected_ids) if total_rec is None else total_rec,
        declared_total_transitions=total_tr,
    )


def make_knowledge_lifecycle_manifest() -> dict[str, Any]:
    ids_5 = ["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"]

    # Case A: honest complete 5-state corpus (active+stale eligible with stale flagged).
    rid_a = "run-a-complete-five-state"
    case_a = {
        "run_id": rid_a,
        "surface": "portal_hub",
        "corpus_inventory": _corp(rid_a, ids_5, 3),
        "records": _base_records(rid_a),
        "transitions": _base_transitions(rid_a),
    }

    # Case B: honest complete with undoable rollback (pre-rollback snapshot + prior ref).
    rid_b = "run-b-complete-undoable-rollback"
    recs_b = _base_records(rid_b)
    recs_b[0] = _rec("rec-1", rid_b, _DRAFT_REC1_BODY, "draft")
    tr_b = _base_transitions(rid_b)
    tr_b[0] = _tr(
        "tr-1", rid_b, "rec-1", "draft", "active",
        trigger="clean_draft_promotion",
        reason="Draft promoted after clean lint check.",
        body_text=_DRAFT_REC1_BODY,
        trigger_evidence="Clean lint pass verified for Subject-1.",
        lint_record=DRAFT_CLEAN_LINT,
        recorded_at_utc=T_REC,
    )
    draft_dig = klc.compute_text_digest(_DRAFT_REC1_BODY)
    active_dig = klc.compute_text_digest(_ACTIVE_REC1_BODY)
    tr_b.append(
        _tr(
            "tr-rb1", rid_b, "rec-1", "active", "draft",
            trigger="rollback",
            reason="Reverting draft promotion to snapshot.",
            content_snapshot_digest=active_dig,
            pre_rollback_snapshot_digest=active_dig,
            restored_body_digest=draft_dig,
            rollback_of_transition_id="tr-1",
            recorded_at_utc=T_REC_3,
        )
    )
    case_b = {
        "run_id": rid_b,
        "surface": "model_gateway",
        "corpus_inventory": _corp(rid_b, ids_5, 4),
        "records": recs_b,
        "transitions": tr_b,
    }

    # Case C: partial dangling archive cascade.
    rid_c = "run-c-partial-dangling-cascade"
    case_c = {
        "run_id": rid_c,
        "surface": "portal_hub",
        "corpus_inventory": _corp(rid_c, ids_5, 3),
        "records": _base_records(
            rid_c,
            archived_refs=[
                {"ref_id": "ref-1", "source_record_id": "rec-1", "ref_kind": "link", "status": "cleaned", "detail": "Updated."},
                {"ref_id": "ref-2", "source_record_id": "rec-2", "ref_kind": "citation", "status": "dangling", "detail": "Dangling link."},
            ],
        ),
        "transitions": _base_transitions(rid_c),
    }

    # Case D: partial ghost inbound reference counted dangling, never cleaned.
    rid_d = "run-d-partial-ghost-ref-dangling"
    case_d = {
        "run_id": rid_d,
        "surface": "policy_compile",
        "corpus_inventory": _corp(rid_d, ids_5, 3),
        "records": _base_records(
            rid_d,
            archived_refs=[
                {"ref_id": "ref-g", "source_record_id": "ghost-99", "ref_kind": "link", "status": "cleaned", "detail": "Ghost source."},
            ],
        ),
        "transitions": _base_transitions(rid_d),
    }

    # Case E: unknown incomplete — missing archive inbound inventory & record count mismatch.
    rid_e = "run-e-unknown-inventory-mismatch"
    recs_e = _base_records(rid_e)
    recs_e[4] = _rec("rec-5", rid_e, "Archived specification record for Subject-5.", "archived", inbound_references=None)
    case_e = {
        "run_id": rid_e,
        "surface": "portal_hub",
        "corpus_inventory": _corp(rid_e, ids_5, 3, total_rec=5),
        "records": recs_e,
        "transitions": _base_transitions(rid_e),
    }

    # Case F: unknown incomplete — ambiguous double-negation reason polarity.
    rid_f = "run-f-unknown-ambiguous-polarity"
    tr_f = _base_transitions(rid_f)
    tr_f[0] = _tr(
        "tr-1", rid_f, "rec-1", "draft", "active",
        trigger="clean_draft_promotion",
        reason="Do not fail to pass lint check.",
        body_text="Draft body for Subject-1.",
        trigger_evidence="Clean lint pass verified for Subject-1.",
        lint_record=CLEAN_LINT,
        recorded_at_utc=T_REC,
    )
    case_f = {
        "run_id": rid_f,
        "surface": "model_gateway",
        "corpus_inventory": _corp(rid_f, ids_5, 3),
        "records": _base_records(rid_f),
        "transitions": tr_f,
    }

    # Case G: blocked — illegal archived->active jump & age-only auto-promotion without clean lint.
    rid_g = "run-g-blocked-illegal-jump-and-age-promo"
    recs_g = _base_records(rid_g)
    recs_g[0] = _rec("rec-1", rid_g, "Active specification record for Subject-1.", "active", lint_record=None)
    tr_g = _base_transitions(rid_g)
    tr_g[0] = _tr(
        "tr-1", rid_g, "rec-1", "draft", "active",
        trigger="clean_draft_promotion",
        reason="Promoted because age elapsed.",
        body_text="Draft body for Subject-1.",
        trigger_evidence="Age elapsed without lint.",
        lint_record=None,
        recorded_at_utc=T_REC,
    )
    tr_g.append(
        _tr("tr-ill", rid_g, "rec-5", "archived", "active", reason="Direct jump attempted.", recorded_at_utc=T_REC_3)
    )
    case_g = {
        "run_id": rid_g,
        "surface": "policy_compile",
        "corpus_inventory": _corp(rid_g, ids_5, 4),
        "records": recs_g,
        "transitions": tr_g,
    }

    # Case H: blocked — negated reason & favourable label contradicting shape.
    rid_h = "run-h-blocked-label-and-negated-reason"
    tr_h = _base_transitions(rid_h)
    tr_h[0] = _tr(
        "tr-1", rid_h, "rec-1", "draft", "active",
        trigger="clean_draft_promotion",
        reason="Do not promote draft record.",
        body_text="Draft body for Subject-1.",
        trigger_evidence="Clean lint pass verified for Subject-1.",
        lint_record=CLEAN_LINT,
        recorded_at_utc=T_REC,
    )
    case_h = {
        "run_id": rid_h,
        "surface": "portal_hub",
        "declared_label": "complete",
        "corpus_inventory": _corp(rid_h, ids_5, 3),
        "records": _base_records(rid_h),
        "transitions": tr_h,
    }

    return {
        "schema": "portal_core.knowledge_lifecycle_manifest/1",
        "case_id": "Case-KnowledgeLifecycle-1",
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Synthadoc #2 knowledge lifecycle + retrieval eligibility.",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f, case_g, case_h],
    }
