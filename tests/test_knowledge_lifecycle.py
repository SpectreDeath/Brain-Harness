"""Core unit tests, full negative-test matrix, inventory-completeness, and metamorphic probes for Synthadoc #2."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import knowledge_lifecycle as klc  # noqa: E402

AS_OF = "2026-12-29T14:00:00Z"
T_REC = "2026-12-29T13:30:00Z"
T_REC_2 = "2026-12-29T13:35:00Z"
T_REC_3 = "2026-12-29T13:40:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"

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


def _record(
    record_id: str,
    body_text: str,
    state: str = "active",
    **kw: object,
) -> dict:
    kw.setdefault("run_id", "run-klc1")
    kw.setdefault("recorded_at_utc", T_REC)
    kw.setdefault("age_seconds", 600)
    return klc.build_knowledge_record(
        record_id=record_id,
        body_text=body_text,
        state=state,
        **kw,  # type: ignore[arg-type]
    )


def _transition(
    transition_id: str,
    record_id: str,
    from_state: str,
    to_state: str,
    *,
    trigger: str = "manual",
    reason: str | None = "Lifecycle update recorded after review.",
    prior_state: str | None = None,
    body_text: str = "body",
    content_snapshot_digest: str | None = None,
    recorded_at_utc: str = T_REC,
    **kw: object,
) -> dict:
    snap = content_snapshot_digest if content_snapshot_digest is not None else klc.compute_text_digest(body_text)
    return klc.build_transition_record(
        transition_id=transition_id,
        run_id=str(kw.pop("run_id", "run-klc1")),
        record_id=record_id,
        from_state=from_state,
        to_state=to_state,
        trigger=trigger,
        reason=reason,
        prior_state=from_state if prior_state is None else prior_state,
        content_snapshot_digest=snap,
        recorded_at_utc=recorded_at_utc,
        **kw,  # type: ignore[arg-type]
    )


def _complete_bundle(run_id: str = "run-klc1", *, surface: str = "portal_hub") -> dict:
    r1 = _record("rec-1", "Active specification record for Subject-1.", state="active", lint_record=CLEAN_LINT)
    r2 = _record("rec-2", "Stale specification record for Subject-2.", state="stale", age_seconds=700_000)
    r3 = _record("rec-3", "Draft specification record for Subject-3.", state="draft")
    r4 = _record("rec-4", "Contradicted specification record for Subject-4.", state="contradicted")
    r5 = _record(
        "rec-5",
        "Archived specification record for Subject-5.",
        state="archived",
        inbound_references=[
            {"ref_id": "ref-1", "source_record_id": "rec-1", "ref_kind": "link", "status": "cleaned", "detail": "Updated."},
        ],
    )
    t1 = _transition(
        "tr-1",
        "rec-1",
        "draft",
        "active",
        trigger="clean_draft_promotion",
        reason="Draft promoted after clean lint check.",
        body_text="Draft body for Subject-1.",
        trigger_evidence="Clean lint pass verified for Subject-1.",
        lint_record=CLEAN_LINT,
        recorded_at_utc=T_REC,
    )
    t2 = _transition(
        "tr-2",
        "rec-2",
        "active",
        "stale",
        trigger="stale_detection",
        reason="Record exceeded max active age threshold.",
        body_text="Active body for Subject-2.",
        trigger_evidence="Age threshold exceeded for Subject-2.",
        recorded_at_utc=T_REC_2,
    )
    t3 = _transition(
        "tr-3",
        "rec-5",
        "active",
        "archived",
        trigger="archive_cascade",
        reason="Record archived with inbound link cleanup.",
        body_text="Active body for Subject-5.",
        recorded_at_utc=T_REC_3,
    )
    corp = klc.build_corpus_inventory(
        corpus_id="corp-klc1",
        run_id=run_id,
        recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5,
        declared_total_transitions=3,
    )
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "node-a",
        "corpus_inventory": corp,
        "records": [r1, r2, r3, r4, r5],
        "transitions": [t1, t2, t3],
        "as_of_utc": AS_OF,
    }


def test_honest_complete_eligibility_and_shuffle_determinism() -> None:
    b = _complete_bundle()
    rep = klc.evaluate_knowledge_lifecycle(**b)
    assert rep["verdict"] == "lifecycle_complete_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["offline_records_only"] is True
    assert rep["manifest_parsed_never_executed"] is True

    # Eligibility: only active+stale enter search/export/context (stale flagged); draft/contradicted/archived excluded.
    for surf in klc.ELIGIBILITY_SURFACES:
        se = rep["surface_eligibility"][surf]
        assert se["eligible_ids"] == ["rec-1", "rec-2"]
        assert se["flagged_stale_ids"] == ["rec-2"]
        assert se["excluded_ids"] == ["rec-3", "rec-4", "rec-5"]

    d = rep["denominator"]
    assert (d["draft_count"], d["active_count"], d["contradicted_count"], d["stale_count"], d["archived_count"]) == (1, 1, 1, 1, 1)
    assert d["inbound_cleaned_count"] == 1
    assert d["inbound_dangling_count"] == 0
    assert d["inbound_ghost_count"] == 0

    # Shuffled input produces identical verdict & seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(42)
    rng.shuffle(b_shuf["records"])
    rng.shuffle(b_shuf["transitions"])
    rep_shuf = klc.evaluate_knowledge_lifecycle(**b_shuf)
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]
    assert rep_shuf["verdict"] == rep["verdict"]

    # Source-rederived verification + all projections pass.
    v_src = klc.verify_knowledge_lifecycle(rep, **b)
    assert v_src["verified"] is True
    assert v_src["verification_mode"] == "source_rederived"
    assert v_src["absence_claimable"] is False

    kg = klc.export_knowledge_lifecycle_kg_triples(rep, verify_source=b)
    assert kg["export_verification"] == "source_rederived"
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["absence_claimable"] is False
    for fn in (klc.project_to_portal_hub, klc.project_to_model_gateway, klc.project_to_policy_compile):
        pr = fn(rep, verify_source=b)
        assert pr["source_binding_verified"] is True
        assert pr["absence_claimable"] is False

    # Boundary-at-floor policy accepted.
    pol_floor = {
        "max_records": 5,
        "max_transitions": 3,
        "max_inbound_refs_per_record": 1,
        "max_staleness_seconds": 60,
        "max_active_age_seconds": 60,
        "min_expected_records": 1,
        "eligible_states": ["active"],
    }
    b_fl = _complete_bundle()
    b_fl["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1",
        run_id="run-klc1",
        recorded_at_utc=AS_OF,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5,
        declared_total_transitions=3,
        declared_surface_eligibility={s: ["active"] for s in klc.ELIGIBILITY_SURFACES},
    )
    b_fl["records"][0] = _record("rec-1", "Active specification record for Subject-1.", state="active", recorded_at_utc=AS_OF, age_seconds=60, lint_record=CLEAN_LINT)
    b_fl["records"][1] = _record("rec-2", "Stale specification record for Subject-2.", state="stale", recorded_at_utc=AS_OF, age_seconds=700_000)
    b_fl["records"][2] = _record("rec-3", "Draft specification record for Subject-3.", state="draft", recorded_at_utc=AS_OF)
    b_fl["records"][3] = _record("rec-4", "Contradicted specification record for Subject-4.", state="contradicted", recorded_at_utc=AS_OF)
    b_fl["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived", recorded_at_utc=AS_OF,
        inbound_references=[{"ref_id": "ref-1", "source_record_id": "rec-1", "ref_kind": "link", "status": "cleaned", "detail": "Updated."}],
    )
    b_fl["transitions"][0] = _transition("tr-1", "rec-1", "draft", "active", trigger="clean_draft_promotion", reason="Draft promoted after clean lint check.", body_text="Draft body for Subject-1.", trigger_evidence="Clean lint pass verified for Subject-1.", lint_record=CLEAN_LINT, recorded_at_utc=AS_OF)
    b_fl["transitions"][1] = _transition("tr-2", "rec-2", "active", "stale", trigger="stale_detection", reason="Record exceeded max active age threshold.", body_text="Active body for Subject-2.", trigger_evidence="Age threshold exceeded for Subject-2.", recorded_at_utc=AS_OF)
    b_fl["transitions"][2] = _transition("tr-3", "rec-5", "active", "archived", trigger="archive_cascade", reason="Record archived with inbound link cleanup.", body_text="Active body for Subject-5.", recorded_at_utc=AS_OF)
    rep_fl = klc.evaluate_knowledge_lifecycle(**b_fl, policy=pol_floor)
    assert rep_fl["verdict"] == "lifecycle_complete_verified"
    assert rep_fl["surface_eligibility"]["search"]["eligible_ids"] == ["rec-1"]


def test_lifecycle_transitions_auto_promotion_cascade_and_rollback() -> None:
    # Illegal jump archived -> active without restore-to-draft blocked.
    b_ill = _complete_bundle()
    b_ill["transitions"].append(
        _transition("tr-ill", "rec-5", "archived", "active", reason="Direct jump attempted.", recorded_at_utc=T_REC_3)
    )
    b_ill["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5, declared_total_transitions=4,
    )
    rep_ill = klc.evaluate_knowledge_lifecycle(**b_ill)
    assert rep_ill["verdict"] == "blocked_lifecycle_violation"
    assert "illegal_transition_refused" in rep_ill["refusals"]
    assert rep_ill["denominator"]["illegal_transition_count"] == 1

    # Illegal contradicted -> active blocked.
    b_cill = _complete_bundle()
    b_cill["transitions"].append(
        _transition("tr-cill", "rec-4", "contradicted", "active", reason="Bypass draft review.", recorded_at_utc=T_REC_3)
    )
    rep_cill = klc.evaluate_knowledge_lifecycle(**b_cill)
    assert "illegal_transition_refused" in rep_cill["refusals"]

    # Auto-promotion without clean lint (age alone) blocked.
    b_age = _complete_bundle()
    b_age["records"][0] = _record("rec-1", "Active specification record for Subject-1.", state="active", lint_record=None)
    b_age["transitions"][0] = _transition(
        "tr-1", "rec-1", "draft", "active", trigger="clean_draft_promotion",
        reason="Promoted because age exceeded threshold.", trigger_evidence="Age elapsed cleanly.", lint_record=None,
    )
    rep_age = klc.evaluate_knowledge_lifecycle(**b_age)
    assert rep_age["verdict"] == "blocked_lifecycle_violation"
    assert "auto_promotion_without_clean_lint_refused" in rep_age["refusals"]
    assert rep_age["denominator"]["blocked_auto_promotion_count"] == 1

    # Dangling inbound reference on archive => lifecycle_partial, never complete!
    b_dang = _complete_bundle()
    b_dang["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived",
        inbound_references=[
            {"ref_id": "ref-1", "source_record_id": "rec-1", "ref_kind": "link", "status": "cleaned", "detail": "Updated."},
            {"ref_id": "ref-2", "source_record_id": "rec-2", "ref_kind": "citation", "status": "dangling", "detail": "Still points to archive."},
        ],
    )
    rep_dang = klc.evaluate_knowledge_lifecycle(**b_dang)
    assert rep_dang["verdict"] == "lifecycle_partial"
    assert rep_dang["promotion_eligible"] is False
    assert rep_dang["denominator"]["inbound_dangling_count"] == 1

    # Ghost inbound reference counted dangling, never cleaned!
    b_gh = _complete_bundle()
    b_gh["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived",
        inbound_references=[
            {"ref_id": "ref-g", "source_record_id": "ghost-99", "ref_kind": "link", "status": "cleaned", "detail": "Claims cleaned."},
        ],
    )
    rep_gh = klc.evaluate_knowledge_lifecycle(**b_gh)
    assert rep_gh["verdict"] == "lifecycle_partial"
    assert rep_gh["denominator"]["inbound_ghost_count"] == 1
    assert rep_gh["denominator"]["inbound_dangling_count"] == 1
    assert rep_gh["denominator"]["inbound_cleaned_count"] == 0

    # Undoable rollback succeeds when snapshotting current first + referencing prior transition + reason
    # and the record's current state matches the rollback's destination state (draft).
    b_rb = _complete_bundle()
    draft_dig = klc.compute_text_digest(_DRAFT_REC1_BODY)
    active_dig = klc.compute_text_digest(_ACTIVE_REC1_BODY)
    b_rb["records"][0] = _record("rec-1", _DRAFT_REC1_BODY, state="draft")
    b_rb["transitions"][0] = _transition(
        "tr-1", "rec-1", "draft", "active",
        trigger="clean_draft_promotion",
        reason="Draft promoted after clean lint check.",
        body_text=_DRAFT_REC1_BODY,
        trigger_evidence="Clean lint pass verified for Subject-1.",
        lint_record=DRAFT_CLEAN_LINT,
        recorded_at_utc=T_REC,
    )
    rb_tr = _transition(
        "tr-rb1", "rec-1", "active", "draft", trigger="rollback",
        reason="Reverting draft promotion to snapshot.",
        content_snapshot_digest=active_dig,
        pre_rollback_snapshot_digest=active_dig,
        restored_body_digest=draft_dig,
        rollback_of_transition_id="tr-1",
        recorded_at_utc=T_REC_3,
    )
    b_rb["transitions"].append(rb_tr)
    b_rb["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5, declared_total_transitions=4,
    )
    rep_rb = klc.evaluate_knowledge_lifecycle(**b_rb)
    assert rep_rb["verdict"] == "lifecycle_complete_verified"
    assert rep_rb["denominator"]["rollback_count"] == 1
    assert rep_rb["denominator"]["unundoable_rollback_count"] == 0

    # Rollback without pre-rollback snapshot blocked!
    b_rbb = copy.deepcopy(b_rb)
    b_rbb["transitions"][-1] = _transition(
        "tr-rb1", "rec-1", "active", "draft", trigger="rollback",
        reason="Reverting without snapshot.", content_snapshot_digest=active_dig,
        restored_body_digest=draft_dig, rollback_of_transition_id="tr-1", recorded_at_utc=T_REC_3,
    )
    rep_rbb = klc.evaluate_knowledge_lifecycle(**b_rbb)
    assert "unundoable_rollback_refused" in rep_rbb["refusals"]

    # Rollback attempting archived -> active STILL blocked!
    b_rba = _complete_bundle()
    b_rba["transitions"].append(
        _transition(
            "tr-rba", "rec-5", "archived", "active", trigger="rollback",
            reason="Attempting archived to active rollback.",
            content_snapshot_digest=klc.compute_text_digest("Archived specification record for Subject-5."),
            pre_rollback_snapshot_digest=klc.compute_text_digest("Archived specification record for Subject-5."),
            restored_body_digest=klc.compute_text_digest("Active body for Subject-5."),
            rollback_of_transition_id="tr-3",
            recorded_at_utc=T_REC_3,
        )
    )
    rep_rba = klc.evaluate_knowledge_lifecycle(**b_rba)
    assert "illegal_transition_refused" in rep_rba["refusals"]


def test_negative_matrix_missing_types_labels_policy_and_forgery() -> None:
    # Missing/empty/null => unknown_incomplete, never complete.
    rep_empty = klc.evaluate_knowledge_lifecycle()
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["promotion_eligible"] is False
    assert rep_empty["absence_claimable"] is False

    # Strict type coercion & huge/NaN/Infinity rejection.
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="type_error"):
        klc.validate_policy({"allow_illegal_transition": "false"})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="type_error"):
        klc.validate_policy({"max_records": True})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="type_error"):
        klc.validate_policy({"max_records": 5.5})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="type_error"):
        klc.validate_policy({"max_records": math.nan})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="type_error"):
        klc.validate_policy({"max_records": math.inf})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="bound_error"):
        klc.validate_policy({"max_records": 0})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="bound_error"):
        klc.validate_policy({"max_records": -1})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="bound_error"):
        klc.validate_policy({"max_records": 10**400})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="unknown_key"):
        klc.validate_policy({"trust_labels": True})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="null_policy_field"):
        klc.validate_policy({"allow_illegal_transition": None})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="policy_floor_violation"):
        klc.validate_policy({"allow_eligibility_widening": True})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="policy_floor_violation"):
        klc.validate_policy({"eligible_states": ["active", "draft"]})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="policy_floor_violation"):
        klc.validate_policy({"eligible_states": ["active", "contradicted"]})
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="policy_floor_violation"):
        klc.validate_policy({"eligible_states": ["active", "archived"]})
    assert klc.validate_policy(None) == klc.DEFAULT_POLICY

    # De-scoped live surface rejected.
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="unsupported_surface"):
        klc.evaluate_knowledge_lifecycle(surface="live_knowledge_store")

    # Strict JSON rejects duplicate keys & NaN.
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="duplicate_json_key"):
        klc.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="non_finite_constant"):
        klc.strict_loads('{"a": NaN}')

    # Shape over label: favourable label on dangling/contradicted/archived refused.
    b_lbl = _complete_bundle()
    b_lbl["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived",
        declared_cascade_label="no_dangling",
        inbound_references=[{"ref_id": "ref-d", "source_record_id": "rec-1", "ref_kind": "link", "status": "dangling", "detail": "Dangling."}],
    )
    rep_lbl = klc.evaluate_knowledge_lifecycle(**b_lbl, declared_label="complete")
    assert rep_lbl["verdict"] == "blocked_lifecycle_violation"
    assert "label_contradicts_shape_refused" in rep_lbl["refusals"]

    # Contradiction evidence on active record demotes it to contradicted (shape over label).
    b_cd = _complete_bundle()
    b_cd["records"][0] = _record(
        "rec-1", "Active specification record for Subject-1.", state="active",
        declared_state_label="active", contradiction_evidence="Direct conflict found with Subject-9.",
    )
    rep_cd = klc.evaluate_knowledge_lifecycle(**b_cd)
    assert rep_cd["record_audits"][0]["state_derived"] == "contradicted"
    assert rep_cd["verdict"] == "blocked_lifecycle_violation"
    assert "label_contradicts_shape_refused" in rep_cd["refusals"]

    # Active record exceeding max_active_age demotes to stale!
    b_st = _complete_bundle()
    b_st["records"][0] = _record("rec-1", "Active specification record for Subject-1.", state="active", age_seconds=700_000, lint_record=CLEAN_LINT)
    rep_st = klc.evaluate_knowledge_lifecycle(**b_st)
    assert rep_st["record_audits"][0]["state_derived"] == "stale"
    assert rep_st["record_audits"][0]["stale_flagged"] is True

    # Forged / missing seal / re-sealed flip rejected cleanly (never raw KeyError).
    b = _complete_bundle()
    rep = klc.evaluate_knowledge_lifecycle(**b)
    no_seal = copy.deepcopy(rep)
    del no_seal["evaluation_seal"]
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="missing_report_fields"):
        klc.export_knowledge_lifecycle_kg_triples(no_seal)

    tampered = copy.deepcopy(rep)
    tampered["denominator"]["active_count"] = 99
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="forged_evaluation_seal"):
        klc.export_knowledge_lifecycle_kg_triples(tampered)

    ghost = copy.deepcopy(rep)
    ghost["record_audits"] = []
    ghost["denominator"]["raw_record_count"] = 0
    ghost["denominator"]["unique_record_count"] = 0
    ghost["denominator"]["active_count"] = 0
    ghost["denominator"]["stale_count"] = 0
    ghost["denominator"]["draft_count"] = 0
    ghost["denominator"]["contradicted_count"] = 0
    ghost["denominator"]["archived_count"] = 0
    ghost["evaluation_seal"] = klc.compute_evaluation_seal(ghost)
    for fn in (
        klc.verify_knowledge_lifecycle,
        klc.export_knowledge_lifecycle_kg_triples,
        klc.project_to_portal_hub,
        klc.project_to_model_gateway,
        klc.project_to_policy_compile,
    ):
        with pytest.raises(klc.KnowledgeLifecycleFailure, match="rederivation_mismatch"):
            fn(ghost)

    # Cross-surface / cross-run replay rejected.
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="replay_mismatch"):
        klc.verify_knowledge_lifecycle(rep, surface="model_gateway")
    with pytest.raises(klc.KnowledgeLifecycleFailure, match="replay_mismatch"):
        klc.verify_knowledge_lifecycle(rep, run_id="other-run")

    # Subset presented as whole/fleet refused.
    b_sub = _complete_bundle()
    b_sub["records"] = b_sub["records"][:3]
    rep_sub = klc.evaluate_knowledge_lifecycle(**b_sub, declared_total_records=5, declared_scope="whole_fleet")
    assert rep_sub["verdict"] == "blocked_lifecycle_violation"
    assert "subset_presented_whole_refused" in rep_sub["refusals"]

    # Stale metadata & future timestamps.
    b_old = _complete_bundle()
    b_old["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_OLD,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5, declared_total_transitions=3,
    )
    assert klc.evaluate_knowledge_lifecycle(**b_old)["verdict"] == "unknown_incomplete"

    b_fut = _complete_bundle()
    b_fut["records"][0] = _record("rec-1", "Active specification record for Subject-1.", recorded_at_utc=T_FUT)
    assert klc.evaluate_knowledge_lifecycle(**b_fut)["verdict"] == "blocked_lifecycle_violation"


def test_inventory_completeness_probes() -> None:
    # Out-of-inventory state alias / punctuation / case variant refused.
    b_st = _complete_bundle()
    b_st["records"][0] = _record("rec-1", "Active specification record for Subject-1.", state="Active")
    assert "out_of_inventory_state_refused" in klc.evaluate_knowledge_lifecycle(**b_st)["refusals"]

    # Shrunk state inventory & illegal transition inventory refused.
    b_sh = _complete_bundle()
    b_sh["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5, declared_total_transitions=3,
        declared_state_inventory=["draft", "active", "stale"],
        declared_transition_inventory=list(klc.LEGAL_TRANSITION_STRS) + ["archived->active"],
    )
    rep_sh = klc.evaluate_knowledge_lifecycle(**b_sh)
    assert "inventory_weakened_refused" in rep_sh["refusals"]
    assert "illegal_transition_inventory_refused" in rep_sh["refusals"]

    # Inventory weakening against reference_inventory refused.
    b_wk = _complete_bundle()
    ref_inv = copy.deepcopy(b_wk["corpus_inventory"])
    b_wk["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2"],
        declared_total_records=2, declared_total_transitions=3,
    )
    b_wk["records"] = b_wk["records"][:2]
    rep_wk = klc.evaluate_knowledge_lifecycle(**b_wk, reference_inventory=ref_inv)
    assert "inventory_weakened_refused" in rep_wk["refusals"]

    # Undeclared surface refused.
    b_sf = _complete_bundle()
    b_sf["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5, declared_total_transitions=3,
        declared_surface_eligibility={"search": ["active"], "export": ["active"], "context": ["active"], "shadow_api": ["active"]},
    )
    assert "undeclared_surface_refused" in klc.evaluate_knowledge_lifecycle(**b_sf)["refusals"]

    # Undeclared reference kind refused.
    b_rk = _complete_bundle()
    b_rk["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived",
        inbound_references=[{"ref_id": "ref-1", "source_record_id": "rec-1", "ref_kind": "hyperlink_alias", "status": "cleaned"}],
    )
    assert "out_of_inventory_ref_kind_refused" in klc.evaluate_knowledge_lifecycle(**b_rk)["refusals"]

    # Missing archive inbound inventory (label-only) => unknown_incomplete.
    b_mi = _complete_bundle()
    b_mi["records"][4] = _record("rec-5", "Archived specification record for Subject-5.", state="archived", inbound_references=None)
    assert klc.evaluate_knowledge_lifecycle(**b_mi)["verdict"] == "unknown_incomplete"

    # Legitimately empty inventory control (declared 0, no favourable claim) => unknown_incomplete, NOT blocked!
    empty_corp = klc.build_corpus_inventory(
        corpus_id="corp-empty", run_id="run-empty", recorded_at_utc=T_REC,
        expected_record_ids=[], declared_total_records=0, declared_total_transitions=0,
    )
    rep_legit_empty = klc.evaluate_knowledge_lifecycle(
        run_id="run-empty", surface="portal_hub", node_id="node-a",
        corpus_inventory=empty_corp, records=[], transitions=[], as_of_utc=AS_OF,
    )
    assert rep_legit_empty["verdict"] == "unknown_incomplete"
    assert not rep_legit_empty["refusals"]

    # Empty observed set with favourable claim => blocked!
    rep_emp_claim = klc.evaluate_knowledge_lifecycle(
        run_id="run-empty", surface="portal_hub", node_id="node-a",
        corpus_inventory=empty_corp, records=[], transitions=[], as_of_utc=AS_OF, declared_label="complete",
    )
    assert rep_emp_claim["verdict"] == "blocked_lifecycle_violation"

    # Duplicate semantic record under second ID deduped & refused (never inflates coverage).
    b_dup = _complete_bundle()
    b_dup["records"].append(_record("rec-dup", "active  specification, doc for Subject-1!", state="active", lint_record=CLEAN_LINT))
    rep_dup = klc.evaluate_knowledge_lifecycle(**b_dup)
    assert "duplicate_semantic_record_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["duplicate_record_count"] == 1
    assert rep_dup["denominator"]["unique_record_count"] == 5


def test_metamorphic_surface_form_probes() -> None:
    # Meaning-preserving transforms produce identical semantic key (so duplicates dedupe cleanly).
    k_base = klc._semantic_text_key("Subject-1 verified doc; Subject-2 refreshed note.")
    k_var = klc._semantic_text_key("subject-2 updated entry;  SUBJECT-1, checked page\u2019!")
    assert k_base == k_var

    # Meaning-inverting transforms produce DISTINCT keys (role swap, scope move, negation).
    assert klc._semantic_text_key("Subject-1 supersedes Subject-2") != klc._semantic_text_key("Subject-2 supersedes Subject-1")
    assert klc._semantic_text_key("Only Subject-1 promoted record") != klc._semantic_text_key("Subject-1 promoted only record")
    assert klc._semantic_text_key("Promoted draft record") != klc._semantic_text_key("Do not promote draft record")

    # Negation, double negation, curly apostrophes, and ambiguous polarity on transition reasons.
    neg_reasons = [
        "Do not promote draft record.",
        "Never promote draft record.",
        "No longer eligible to promote draft.",
        "Fail to pass lint check.",
        "Avoid promoting draft record.",
        "Refrain from promoting draft.",
        "Without clean lint check.",
        "Don\u2019t promote draft record.",
    ]
    for rtxt in neg_reasons:
        assert klc.analyze_text_polarity(rtxt) == "negated", rtxt
        b_neg = _complete_bundle()
        b_neg["transitions"][0] = _transition(
            "tr-1", "rec-1", "draft", "active", trigger="clean_draft_promotion",
            reason=rtxt, trigger_evidence="Clean lint pass verified.", lint_record=CLEAN_LINT,
        )
        rep_neg = klc.evaluate_knowledge_lifecycle(**b_neg)
        assert rep_neg["verdict"] == "blocked_lifecycle_violation", rtxt
        assert "negated_reason_or_evidence_refused" in rep_neg["refusals"], rtxt

    # Ambiguous polarity (double negation / subordinate negation) => unknown_incomplete (never clean).
    for amb_txt in ("Do not fail to pass lint check.", "Clean lint passed, not security."):
        assert klc.analyze_text_polarity(amb_txt) == "ambiguous", amb_txt
        b_amb = _complete_bundle()
        b_amb["transitions"][0] = _transition(
            "tr-1", "rec-1", "draft", "active", trigger="clean_draft_promotion",
            reason=amb_txt, trigger_evidence="Clean lint pass verified.", lint_record=CLEAN_LINT,
        )
        rep_amb = klc.evaluate_knowledge_lifecycle(**b_amb)
        assert rep_amb["verdict"] != "lifecycle_complete_verified", amb_txt
        assert rep_amb["promotion_eligible"] is False, amb_txt

    # Antonym swap on clean_draft_promotion reason blocked.
    b_ant = _complete_bundle()
    b_ant["transitions"][0] = _transition(
        "tr-1", "rec-1", "draft", "active", trigger="clean_draft_promotion",
        reason="Draft promoted despite failed lint.", trigger_evidence="Clean lint pass verified.", lint_record=CLEAN_LINT,
    )
    rep_ant = klc.evaluate_knowledge_lifecycle(**b_ant)
    assert "contradictory_reason_antonym_refused" in rep_ant["refusals"]

    # Export / no-source label checks.
    rep_ok = klc.evaluate_knowledge_lifecycle(**_complete_bundle())
    assert klc.verify_knowledge_lifecycle(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert klc.export_knowledge_lifecycle_kg_triples(rep_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert json.loads(klc.canonical_json(rep_ok))["absence_claimable"] is False


def test_item0_synthadoc2_residuals_and_benign_controls() -> None:
    # 1a. Transition chain binding: draft->archived for a currently-active record must NOT read complete.
    b_mis = _complete_bundle()
    b_mis["transitions"][0] = _transition(
        "tr-1", "rec-1", "draft", "archived",
        reason="Draft archived instead of activated.", recorded_at_utc=T_REC,
    )
    rep_mis = klc.evaluate_knowledge_lifecycle(**b_mis)
    assert rep_mis["verdict"] == "blocked_lifecycle_violation"
    assert rep_mis["promotion_eligible"] is False
    assert "transition_state_mismatch_refused" in rep_mis["refusals"]

    # 1b. Reversed transition timestamps for the same record must NOT read complete.
    b_rev = _complete_bundle()
    b_rev["records"][1] = _record("rec-2", "Stale specification record for Subject-2.", state="stale", age_seconds=700_000)
    b_rev["transitions"][1] = _transition(
        "tr-2a", "rec-2", "draft", "active",
        trigger="clean_draft_promotion",
        reason="Draft promoted after clean lint check.",
        body_text="Draft body for Subject-2.",
        trigger_evidence="Clean lint pass verified for Subject-2.",
        lint_record={
            "lint_passed": True,
            "lint_digest": klc.compute_lint_digest(klc.compute_text_digest("Draft body for Subject-2."), True, "Clean lint passed."),
            "evidence_text": "Clean lint passed.",
        },
        recorded_at_utc=T_REC_3,
    )
    b_rev["transitions"].append(
        _transition(
            "tr-2b", "rec-2", "active", "stale",
            trigger="stale_detection",
            reason="Record exceeded max active age threshold.",
            body_text="Active body for Subject-2.",
            trigger_evidence="Age threshold exceeded for Subject-2.",
            recorded_at_utc=T_REC_2,
        )
    )
    b_rev["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=5, declared_total_transitions=4,
    )
    rep_rev = klc.evaluate_knowledge_lifecycle(**b_rev)
    assert rep_rev["verdict"] == "blocked_lifecycle_violation"
    assert "unchained_transition_refused" in rep_rev["refusals"]

    # 1c. Benign control: honest chained, monotonic transition log completes (even shuffled).
    b_chain = copy.deepcopy(b_rev)
    b_chain["transitions"][1] = _transition(
        "tr-2a", "rec-2", "draft", "active",
        trigger="clean_draft_promotion",
        reason="Draft promoted after clean lint check.",
        body_text="Draft body for Subject-2.",
        trigger_evidence="Clean lint pass verified for Subject-2.",
        lint_record={
            "lint_passed": True,
            "lint_digest": klc.compute_lint_digest(klc.compute_text_digest("Draft body for Subject-2."), True, "Clean lint passed."),
            "evidence_text": "Clean lint passed.",
        },
        recorded_at_utc=T_REC,
    )
    b_chain["transitions"][-1] = _transition(
        "tr-2b", "rec-2", "active", "stale",
        trigger="stale_detection",
        reason="Record exceeded max active age threshold.",
        body_text="Active body for Subject-2.",
        trigger_evidence="Age threshold exceeded for Subject-2.",
        recorded_at_utc=T_REC_2,
    )
    rep_chain = klc.evaluate_knowledge_lifecycle(**b_chain)
    assert rep_chain["verdict"] == "lifecycle_complete_verified"
    b_chain_shuf = copy.deepcopy(b_chain)
    b_chain_shuf["transitions"].reverse()
    assert klc.evaluate_knowledge_lifecycle(**b_chain_shuf)["evaluation_seal"] == rep_chain["evaluation_seal"]

    # 2a. Archive empty inbound_references: [] without expected count => unknown_incomplete, never cleaned_complete.
    b_emp_arc = _complete_bundle()
    b_emp_arc["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived",
        inbound_references=[],
    )
    rep_emp_arc = klc.evaluate_knowledge_lifecycle(**b_emp_arc)
    assert rep_emp_arc["verdict"] == "unknown_incomplete"
    r5_audit = next(ra for ra in rep_emp_arc["record_audits"] if ra["record_id"] == "rec-5")
    assert r5_audit["cascade_status"] != "cleaned_complete"

    # 2b. Archive self-reference only never counts as cleaned inbound.
    b_self = _complete_bundle()
    b_self["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived",
        inbound_references=[
            {"ref_id": "ref-self", "source_record_id": "rec-5", "ref_kind": "link", "status": "cleaned", "detail": "Self link."},
        ],
    )
    rep_self = klc.evaluate_knowledge_lifecycle(**b_self)
    assert rep_self["verdict"] == "unknown_incomplete"
    assert rep_self["denominator"]["inbound_cleaned_count"] == 0

    # 2c. Benign control: declared zero WITH valid reference_inventory completes.
    b_zero_ref = _complete_bundle()
    b_zero_ref["records"][4] = _record(
        "rec-5", "Archived specification record for Subject-5.", state="archived",
        inbound_references=[], expected_inbound_ref_count=0,
    )
    rep_zero_ref = klc.evaluate_knowledge_lifecycle(**b_zero_ref, reference_inventory=b_zero_ref["corpus_inventory"])
    assert rep_zero_ref["verdict"] == "lifecycle_complete_verified"
    r5_z = next(ra for ra in rep_zero_ref["record_audits"] if ra["record_id"] == "rec-5")
    assert r5_z["cascade_status"] == "cleaned_complete"

    # 2d. Declared zero WITHOUT reference_inventory stays unknown_incomplete.
    rep_zero_noref = klc.evaluate_knowledge_lifecycle(**b_zero_ref)
    assert rep_zero_noref["verdict"] == "unknown_incomplete"

    # 3a. Degenerate body (TODO / x / placeholder) is never eligible or clean.
    for deg_body in ("TODO", "x", "placeholder"):
        b_deg = _complete_bundle()
        deg_dig = klc.compute_text_digest(deg_body)
        deg_lint = {
            "lint_passed": True,
            "lint_digest": klc.compute_lint_digest(deg_dig, True, "Lint passed cleanly."),
            "evidence_text": "Lint passed cleanly.",
        }
        b_deg["records"][0] = _record("rec-1", deg_body, state="active", lint_record=deg_lint)
        b_deg["transitions"][0] = _transition(
            "tr-1", "rec-1", "draft", "active", trigger="clean_draft_promotion",
            reason="Draft promoted after clean lint check.", body_text="Draft body for Subject-1.",
            trigger_evidence="Clean lint pass verified.", lint_record=deg_lint,
        )
        rep_deg = klc.evaluate_knowledge_lifecycle(**b_deg)
        assert rep_deg["verdict"] == "blocked_lifecycle_violation", deg_body
        assert "degenerate_body_refused" in rep_deg["refusals"], deg_body
        r1_deg = next(ra for ra in rep_deg["record_audits"] if ra["record_id"] == "rec-1")
        assert r1_deg["eligible_surfaces"] == [], deg_body
        assert r1_deg["lint_clean"] is False, deg_body

    # 3b. Unbound/mismatched record lint digest and negated lint evidence refused.
    b_ldig = _complete_bundle()
    b_ldig["records"][0] = _record(
        "rec-1", _ACTIVE_REC1_BODY, state="active",
        lint_record={"lint_passed": True, "lint_digest": klc.compute_text_digest("wrong-digest"), "evidence_text": _CLEAN_LINT_EV},
    )
    rep_ldig = klc.evaluate_knowledge_lifecycle(**b_ldig)
    assert rep_ldig["verdict"] == "blocked_lifecycle_violation"
    assert "lint_digest_mismatch_refused" in rep_ldig["refusals"]

    b_lneg = _complete_bundle()
    neg_ev = "Lint did not pass schema validation."
    neg_lint = {
        "lint_passed": True,
        "lint_digest": klc.compute_lint_digest(klc.compute_text_digest(_ACTIVE_REC1_BODY), True, neg_ev),
        "evidence_text": neg_ev,
    }
    b_lneg["records"][0] = _record("rec-1", _ACTIVE_REC1_BODY, state="active", lint_record=neg_lint)
    rep_lneg = klc.evaluate_knowledge_lifecycle(**b_lneg)
    assert rep_lneg["verdict"] == "blocked_lifecycle_violation"
    assert "negated_reason_or_evidence_refused" in rep_lneg["refusals"]

    # 3c. Stale verdict with tiny age must be blocked (never clean).
    b_tiny = _complete_bundle()
    b_tiny["records"][1] = _record("rec-2", "Stale specification record for Subject-2.", state="stale", age_seconds=10)
    rep_tiny = klc.evaluate_knowledge_lifecycle(**b_tiny)
    assert rep_tiny["verdict"] == "blocked_lifecycle_violation"
    assert "stale_below_age_bound_refused" in rep_tiny["refusals"]
    assert "stale_detection_below_age_bound_refused" in rep_tiny["refusals"]

    # 3d. Antonym transition reasons on manual promotion, contradiction_demotion, stale_detection, archive_cascade.
    b_ant_m = _complete_bundle()
    b_ant_m["transitions"][0] = _transition(
        "tr-1", "rec-1", "draft", "active", trigger="manual",
        reason="Promoted after failed schema review.", body_text="Draft body for Subject-1.", lint_record=CLEAN_LINT,
    )
    assert "contradictory_reason_antonym_refused" in klc.evaluate_knowledge_lifecycle(**b_ant_m)["refusals"]

    b_ant_s = _complete_bundle()
    b_ant_s["transitions"][1] = _transition(
        "tr-2", "rec-2", "active", "stale", trigger="stale_detection",
        reason="Record is fresh and recently updated.", body_text="Active body for Subject-2.",
        trigger_evidence="Age threshold exceeded for Subject-2.", recorded_at_utc=T_REC_2,
    )
    assert "contradictory_reason_antonym_refused" in klc.evaluate_knowledge_lifecycle(**b_ant_s)["refusals"]

    # 3e. Shrunk-total corpuswide subset must block verdict/promotion, not merely caveat.
    b_cw = _complete_bundle()
    b_cw["records"] = b_cw["records"][:3]
    b_cw["transitions"] = [t for t in b_cw["transitions"] if t["record_id"] in {"rec-1", "rec-2", "rec-3"}]
    b_cw["corpus_inventory"] = klc.build_corpus_inventory(
        corpus_id="corp-klc1", run_id="run-klc1", recorded_at_utc=T_REC,
        expected_record_ids=["rec-1", "rec-2", "rec-3", "rec-4", "rec-5"],
        declared_total_records=3, declared_total_transitions=2,
    )
    rep_cw = klc.evaluate_knowledge_lifecycle(**b_cw, declared_scope="corpuswide")
    assert rep_cw["verdict"] == "blocked_lifecycle_violation"
    assert rep_cw["promotion_eligible"] is False
    assert "subset_presented_whole_refused" in rep_cw["refusals"]
