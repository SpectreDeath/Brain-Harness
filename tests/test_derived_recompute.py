"""Core unit tests & full negative-test matrix for Pylibs #2 incremental derived-artifact recomputation."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import derived_recompute as dr  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
T2 = "2026-12-27T11:40:00Z"
T3 = "2026-12-27T11:50:00Z"
STALE_T = "2026-12-20T00:00:00Z"
FUTURE_T = "2026-12-28T12:00:00Z"


def _dig(label: str) -> str:
    return f"sha256:{dr.sha256_hex(label)}"


def _base_graph() -> tuple[list[dict], list[dict]]:
    """Diamond-free graph: src-a -> art-a -> art-b; independent src-c -> art-c."""
    sources = [
        dr.build_source_input(input_id="src-a", digest=_dig("src-a-v1"), updated_at_utc=T1),
        dr.build_source_input(input_id="src-c", digest=_dig("src-c-v1"), updated_at_utc=T1),
    ]
    artifacts = [
        dr.build_artifact(
            artifact_id="art-a",
            inputs=[{"input_id": "src-a", "kind": "source"}],
            transform=dr.build_transform(transform_id="tr-a", version="v1", kind="compute", digest=_dig("tr-a-v1")),
        ),
        dr.build_artifact(
            artifact_id="art-b",
            inputs=[{"input_id": "art-a", "kind": "artifact"}],
            transform=dr.build_transform(transform_id="tr-b", version="v1", kind="prompt", digest=_dig("tr-b-v1")),
        ),
        dr.build_artifact(
            artifact_id="art-c",
            inputs=[{"input_id": "src-c", "kind": "source"}],
            transform=dr.build_transform(transform_id="tr-c", version="v1", kind="model", digest=_dig("tr-c-v1")),
        ),
    ]
    return sources, artifacts


def _recomp_for(
    report: dict,
    aid: str,
    ph: str,
    *,
    surface: str = "dag_runner",
    out_label: str,
    total_rows: int = 10,
    error_rows: int = 0,
    error_details: list[str] | None = None,
    ts: str = T2,
) -> dict:
    audit = next(a for a in report["artifact_audits"] if a["artifact_id"] == aid)
    return dr.build_recompute_record(
        artifact_id=aid,
        surface=surface,
        policy_hash=ph,
        inputs_digest=audit["inputs_digest"],
        transform_binding=audit["transform_binding"],
        output_digest=_dig(out_label),
        total_rows=total_rows,
        succeeded_rows=total_rows - error_rows,
        error_rows=error_rows,
        error_details=error_details,
        computed_at_utc=ts,
    )


def _initial_state(surface: str = "dag_runner") -> tuple[dict, str, dict, list[dict], list[dict]]:
    pol = dr.validate_policy(None)
    ph = dr.compute_policy_hash(pol)
    sources, artifacts = _base_graph()
    # Plan pass to get exact inputs_digest / transform_binding for art-a & art-c (roots).
    plan = dr.evaluate_derived_recompute(
        run_id="run-init-plan", surface=surface, as_of_utc=AS_OF, artifacts=artifacts, source_inputs=sources, policy=pol
    )
    rr_a = _recomp_for(plan, "art-a", ph, surface=surface, out_label="out-a-v1", ts=T1)
    rr_c = _recomp_for(plan, "art-c", ph, surface=surface, out_label="out-c-v1", ts=T1)
    step1 = dr.evaluate_derived_recompute(
        run_id="run-init-1",
        surface=surface,
        as_of_utc=AS_OF,
        artifacts=artifacts,
        source_inputs=sources,
        recompute_records=[rr_a, rr_c],
        policy=pol,
    )
    rr_b = _recomp_for(step1, "art-b", ph, surface=surface, out_label="out-b-v1", ts=T1)
    step2 = dr.evaluate_derived_recompute(
        run_id="run-init-2",
        surface=surface,
        as_of_utc=AS_OF,
        artifacts=artifacts,
        source_inputs=sources,
        previous_state=step1["state_out"],
        recompute_records=[rr_b],
        policy=pol,
    )
    assert step2["verdict"] == "completed_incremental"
    return pol, ph, step2["state_out"], sources, artifacts


# ---------------------------------------------------------------------------
# 1. Core incremental propagation, transform change, error rows, rollback
# ---------------------------------------------------------------------------


def test_core_incremental_propagation_cache_retention_transform_and_rollback() -> None:
    pol, ph, state0, sources0, artifacts0 = _initial_state("dag_runner")
    prior_c_seal = state0["artifacts"]["art-c"]["receipt_seal"]

    # Source change on src-a invalidates ONLY art-a and art-b; art-c stays valid_cache_hit with exact prior seal!
    sources1 = [
        dr.build_source_input(input_id="src-a", digest=_dig("src-a-v2"), updated_at_utc=T2),
        sources0[1],
    ]
    r_inv = dr.evaluate_derived_recompute(
        run_id="run-inv-1",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=artifacts0,
        source_inputs=sources1,
        previous_state=state0,
        policy=pol,
    )
    assert r_inv["verdict"] == "partial_invalidated"
    assert r_inv["valid_cached_artifact_ids"] == ["art-c"]
    assert r_inv["invalidated_artifact_ids"] == ["art-a", "art-b"]
    c_audit = next(a for a in r_inv["artifact_audits"] if a["artifact_id"] == "art-c")
    assert c_audit["receipt_seal"] == prior_c_seal
    assert c_audit["retained_receipt"] is True
    assert r_inv["absence_claimable"] is False

    # Recompute art-a with 2 error rows -> error rows tracked, NOT dropped, propagate to art-b!
    rr_a2_err = _recomp_for(
        r_inv, "art-a", ph, out_label="out-a-v2-err", total_rows=10, error_rows=2, error_details=["row-3-err", "row-7-err"], ts=T2
    )
    r_err = dr.evaluate_derived_recompute(
        run_id="run-err-1",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=artifacts0,
        source_inputs=sources1,
        previous_state=state0,
        recompute_records=[rr_a2_err],
        policy=pol,
    )
    assert r_err["verdict"] == "partial_with_errors"
    assert r_err["denominator"]["error_rows"] == 2
    assert r_err["denominator"]["total_rows"] == 20  # art-c (10) + art-a (10)
    assert r_err["denominator"]["succeeded_rows"] == 18
    assert r_err["error_artifact_ids"] == ["art-a"]
    assert r_err["valid_cached_artifact_ids"] == ["art-c"]
    b_audit = next(a for a in r_err["artifact_audits"] if a["artifact_id"] == "art-b")
    assert b_audit["status"] == "invalidated_needs_recompute"
    assert "upstream_has_errors" in b_audit["reasons"]

    # Transform change (prompt v2) on art-b invalidates ONLY art-b; art-a and art-c stay cached!
    artifacts_tr = copy.deepcopy(artifacts0)
    artifacts_tr[1]["transform"] = dr.build_transform(
        transform_id="tr-b", version="v2", kind="prompt", digest=_dig("tr-b-v2")
    )
    r_tr = dr.evaluate_derived_recompute(
        run_id="run-tr-1",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=artifacts_tr,
        source_inputs=sources0,
        previous_state=state0,
        policy=pol,
    )
    assert r_tr["verdict"] == "partial_invalidated"
    assert r_tr["valid_cached_artifact_ids"] == ["art-a", "art-c"]
    assert r_tr["invalidated_artifact_ids"] == ["art-b"]
    b_tr_audit = next(a for a in r_tr["artifact_audits"] if a["artifact_id"] == "art-b")
    assert "transform_changed:prompt" in b_tr_audit["recompute_reasons"]

    # Explicit rollback of art-a from error state (v2) back to v1 appends v3 (history preserved, NEVER truncated)!
    rb_req = dr.build_rollback_request(
        artifact_id="art-a",
        surface="dag_runner",
        target_version=1,
        explicit_rollback=True,
        reason="restore-clean-v1",
        requested_by="op-1",
        requested_at_utc=T3,
    )
    r_rb = dr.evaluate_derived_recompute(
        run_id="run-rb-1",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=artifacts0,
        source_inputs=sources0,
        previous_state=r_err["state_out"],
        rollback_requests=[rb_req],
        policy=pol,
    )
    assert r_rb["rollback_artifact_ids"] == ["art-a"]
    assert len(r_rb["state_out"]["version_history"]["art-a"]) == 3
    tip = r_rb["state_out"]["version_history"]["art-a"][-1]
    assert tip["version"] == 3
    assert tip["restored_from_version"] == 1
    assert r_rb["rollback_receipts"][0]["history_preserved_count"] == 3


# ---------------------------------------------------------------------------
# 2. Missing / empty / null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_and_unsealed() -> None:
    r_none = dr.evaluate_derived_recompute()
    assert r_none["verdict"] == "incomplete"
    assert r_none["complete"] is False
    assert r_none["claim_blocked"] is True
    assert r_none["absence_claimable"] is False

    r_empty = dr.evaluate_derived_recompute(
        run_id="run-empty", surface="dag_runner", as_of_utc=AS_OF, artifacts=[], source_inputs=[]
    )
    assert r_empty["verdict"] == "unknown"
    assert "empty_artifact_graph" in r_empty["reasons"]

    # Missing source input & dangling artifact dependency -> incomplete (never cache hit!).
    art_dangle = [
        dr.build_artifact(
            artifact_id="art-x",
            inputs=[{"input_id": "missing-src", "kind": "source"}, {"input_id": "missing-art", "kind": "artifact"}],
            transform=dr.build_transform(transform_id="tr-x", version="v1", kind="compute", digest=_dig("tr-x")),
        )
    ]
    r_dng = dr.evaluate_derived_recompute(
        run_id="run-dng", surface="knowledge_image", as_of_utc=AS_OF, artifacts=art_dangle, source_inputs=[]
    )
    assert r_dng["verdict"] == "incomplete"
    assert "missing_source_input:missing-src" in r_dng["reasons"]
    assert "missing_artifact_dependency:missing-art" in r_dng["reasons"]

    # Null source digest & unsealed source input -> incomplete.
    pol, ph, state0, sources0, artifacts0 = _initial_state("dag_runner")
    null_src = copy.deepcopy(sources0)
    null_src[0]["digest"] = None
    null_src[0]["input_seal"] = dr.compute_input_seal(null_src[0])
    r_null_dig = dr.evaluate_derived_recompute(
        run_id="run-nd", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=null_src, previous_state=state0, policy=pol
    )
    assert r_null_dig["verdict"] == "incomplete"
    assert "null_source_digest:src-a" in r_null_dig["reasons"]

    unsealed_src = copy.deepcopy(sources0)
    del unsealed_src[0]["input_seal"]
    r_uns = dr.evaluate_derived_recompute(
        run_id="run-uns", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=unsealed_src, previous_state=state0, policy=pol
    )
    assert r_uns["verdict"] == "incomplete"
    assert "unsealed_source_input:src-a" in r_uns["reasons"]

    # Empty recompute rows (total_rows == 0) -> unknown, never completed_incremental!
    r_plan = dr.evaluate_derived_recompute(
        run_id="run-zr-plan", surface="dag_runner", as_of_utc=AS_OF, artifacts=[artifacts0[0]], source_inputs=[sources0[0]], policy=pol
    )
    rr_zero = _recomp_for(r_plan, "art-a", ph, out_label="out-zero", total_rows=0, error_rows=0, ts=T2)
    r_zero = dr.evaluate_derived_recompute(
        run_id="run-zr",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=[artifacts0[0]],
        source_inputs=[sources0[0]],
        recompute_records=[rr_zero],
        policy=pol,
    )
    assert r_zero["verdict"] == "unknown"
    assert "empty_recompute_rows" in r_zero["reasons"]


# ---------------------------------------------------------------------------
# 3. Type coercion, non-finite floats, huge bounds, policy flips
# ---------------------------------------------------------------------------


def test_type_coercion_non_finite_and_policy_flips_blocked() -> None:
    for bad_k in (
        "skip_lineage",
        "trust_cache_claim",
        "drop_error_rows",
        "allow_cycle",
        "allow_silent_rollback",
        "trust_label",
        "skip_stale_check",
    ):
        with pytest.raises(dr.DerivedRecomputeFailure, match="policy_floor_violation"):
            dr.validate_policy({bad_k: True})
        with pytest.raises(dr.DerivedRecomputeFailure, match="type_error"):
            dr.validate_policy({bad_k: "false"})
    with pytest.raises(dr.DerivedRecomputeFailure, match="unknown_policy_key"):
        dr.validate_policy({"bypass_lineage": True})
    with pytest.raises(dr.DerivedRecomputeFailure, match="null_policy_field"):
        dr.validate_policy({"max_artifacts": None})
    with pytest.raises(dr.DerivedRecomputeFailure, match="type_error"):
        dr.validate_policy({"max_artifacts": True})
    for bad_b in (0, -3, 10**400, 2.5):
        with pytest.raises(dr.DerivedRecomputeFailure):
            dr.validate_policy({"max_artifacts": bad_b})

    with pytest.raises(dr.DerivedRecomputeFailure, match="non_finite_json"):
        dr.strict_loads('{"x": NaN}')
    with pytest.raises(dr.DerivedRecomputeFailure, match="non_finite_json"):
        dr.strict_loads('{"x": Infinity}')
    with pytest.raises(dr.DerivedRecomputeFailure, match="duplicate_json_key"):
        dr.strict_loads('{"a": 1, "a": 2}')

    with pytest.raises(dr.DerivedRecomputeFailure, match="invalid_timestamp"):
        dr.build_source_input(input_id="s1", digest=_dig("d"), updated_at_utc=12345)
    with pytest.raises(dr.DerivedRecomputeFailure, match="invalid_identifier"):
        dr.build_source_input(input_id="bad id", digest=_dig("d"), updated_at_utc=T1)
    with pytest.raises(dr.DerivedRecomputeFailure, match="row_denominator_mismatch"):
        dr.build_recompute_record(
            artifact_id="art-a",
            surface="dag_runner",
            policy_hash=dr.compute_policy_hash(dr.validate_policy(None)),
            inputs_digest=_dig("i"),
            transform_binding=_dig("t"),
            output_digest=_dig("o"),
            total_rows=10,
            succeeded_rows=10,
            error_rows=2,
            computed_at_utc=T1,
        )


# ---------------------------------------------------------------------------
# 4. Label trust, tailored abuse (cycles, omitted cascade, silent rollback)
# ---------------------------------------------------------------------------


def test_label_trust_cycles_omitted_cascade_and_silent_rollback() -> None:
    pol, ph, state0, sources0, artifacts0 = _initial_state("dag_runner")

    # Changed source with declared_cache_hit=True, favourable label, and omitted dependent in declared_affected_ids!
    sources1 = [
        dr.build_source_input(input_id="src-a", digest=_dig("src-a-v99"), updated_at_utc=T2),
        sources0[1],
    ]
    arts_lied = copy.deepcopy(artifacts0)
    arts_lied[0]["declared_cache_hit"] = True
    arts_lied[0]["declared_label"] = "fresh"
    arts_lied[0]["declared_input_digests"] = {"source:src-a": _dig("src-a-v1")}
    r_lie = dr.evaluate_derived_recompute(
        run_id="run-lie",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=arts_lied,
        source_inputs=sources1,
        previous_state=state0,
        policy=pol,
        declared_affected_ids=["art-a"],  # omits dependent art-b!
        declared_label="verified",
        declared_scope="whole_fleet",
    )
    assert r_lie["verdict"] == "partial_invalidated"
    assert r_lie["label_contradicts_shape"] is True
    assert r_lie["fleet_wide_verified"] is False
    assert "claimed_cache_hit_contradicts_invalidated_needs_recompute:art-a" in r_lie["contradictions"]
    assert "declared_input_digest_mismatch:art-a:source:src-a" in r_lie["contradictions"]
    assert "dependent_omitted_from_cascade:art-b" in r_lie["contradictions"]
    assert "subset_presented_as_fleet_whole" in r_lie["contradictions"]

    # Dependency cycles: self-loop & 2-cycle raise DerivedRecomputeFailure!
    self_cycle = [
        dr.build_artifact(
            artifact_id="art-self",
            inputs=[{"input_id": "art-self", "kind": "artifact"}],
            transform=dr.build_transform(transform_id="t", version="v1", kind="compute", digest=_dig("t")),
        )
    ]
    with pytest.raises(dr.DerivedRecomputeFailure, match="dependency_cycle"):
        dr.evaluate_derived_recompute(run_id="r-sc", surface="dag_runner", as_of_utc=AS_OF, artifacts=self_cycle, source_inputs=[])

    two_cycle = [
        dr.build_artifact(
            artifact_id="c-a",
            inputs=[{"input_id": "c-b", "kind": "artifact"}],
            transform=dr.build_transform(transform_id="ta", version="v1", kind="compute", digest=_dig("ta")),
        ),
        dr.build_artifact(
            artifact_id="c-b",
            inputs=[{"input_id": "c-a", "kind": "artifact"}],
            transform=dr.build_transform(transform_id="tb", version="v1", kind="compute", digest=_dig("tb")),
        ),
    ]
    with pytest.raises(dr.DerivedRecomputeFailure, match="dependency_cycle"):
        dr.evaluate_derived_recompute(run_id="r-2c", surface="dag_runner", as_of_utc=AS_OF, artifacts=two_cycle, source_inputs=[])

    # Silent rollback (explicit_rollback=False) & nonexistent target version blocked!
    rb_silent = dr.build_rollback_request(
        artifact_id="art-a",
        surface="dag_runner",
        target_version=1,
        explicit_rollback=False,
        reason="try-silent",
        requested_by="op-1",
        requested_at_utc=T3,
    )
    r_sil = dr.evaluate_derived_recompute(
        run_id="run-sil", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=sources0, previous_state=state0, rollback_requests=[rb_silent], policy=pol
    )
    assert r_sil["verdict"] == "blocked_lineage_mismatch"
    assert "silent_rollback_forbidden" in r_sil["reasons"]

    rb_missing = dr.build_rollback_request(
        artifact_id="art-a",
        surface="dag_runner",
        target_version=99,
        explicit_rollback=True,
        reason="missing-ver",
        requested_by="op-1",
        requested_at_utc=T3,
    )
    r_mv = dr.evaluate_derived_recompute(
        run_id="run-mv", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=sources0, previous_state=state0, rollback_requests=[rb_missing], policy=pol
    )
    assert r_mv["verdict"] == "blocked_lineage_mismatch"
    assert "rollback_target_version_not_found" in r_mv["reasons"]


# ---------------------------------------------------------------------------
# 5. Forgery, replay, stale/future, KG/projection no-source rejection
# ---------------------------------------------------------------------------


def test_forgery_replay_stale_future_and_nosource_rejection() -> None:
    pol, ph, state0, sources0, artifacts0 = _initial_state("dag_runner")

    # Cross-surface previous_state replay refused!
    r_xs = dr.evaluate_derived_recompute(
        run_id="run-xs", surface="patchbay", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=sources0, previous_state=state0, policy=pol
    )
    assert r_xs["verdict"] == "blocked_lineage_mismatch"
    assert "previous_state_surface_mismatch" in r_xs["reasons"]

    # Stale source input -> stale_record; future source input -> raises future_timestamp!
    stale_src = [dr.build_source_input(input_id="src-a", digest=_dig("s-old"), updated_at_utc=STALE_T), sources0[1]]
    r_st = dr.evaluate_derived_recompute(
        run_id="run-st", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=stale_src, previous_state=state0, policy=pol
    )
    assert r_st["verdict"] == "stale_record"

    fut_src = [dr.build_source_input(input_id="src-a", digest=_dig("s-fut"), updated_at_utc=FUTURE_T), sources0[1]]
    with pytest.raises(dr.DerivedRecomputeFailure, match="future_timestamp"):
        dr.evaluate_derived_recompute(
            run_id="run-fut", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=fut_src, previous_state=state0, policy=pol
        )

    # Forged lineage digest in previous_state rejected!
    bad_state = copy.deepcopy(state0)
    bad_state["artifacts"]["art-a"]["artifact_key"] = _dig("forged-key")
    bad_state["artifacts"]["art-a"]["receipt_seal"] = dr.compute_artifact_receipt_seal(bad_state["artifacts"]["art-a"])
    bad_state["state_seal"] = dr.compute_state_seal(bad_state)
    with pytest.raises(dr.DerivedRecomputeFailure, match="forged_lineage_digest"):
        dr.evaluate_derived_recompute(
            run_id="run-fl", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=sources0, previous_state=bad_state, policy=pol
        )

    # Missing seal on KG export raises DerivedRecomputeFailure (never raw KeyError).
    with pytest.raises(dr.DerivedRecomputeFailure, match="missing_report_fields"):
        dr.export_derived_recompute_kg_triples({"run_id": "x"})

    # Clean report passes no-source check as unverifiable_no_source_records, and full source verify as verified=True!
    r_ok = dr.evaluate_derived_recompute(
        run_id="run-ok", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=sources0, previous_state=state0, policy=pol
    )
    assert r_ok["verdict"] == "completed_incremental"
    assert dr.verify_derived_recompute_evaluation(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert (
        dr.verify_derived_recompute_evaluation(
            r_ok, run_id="run-ok", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts0, source_inputs=sources0, previous_state=state0, policy=pol
        )["verified"]
        is True
    )

    # Re-sealed forged verdict / error_rows / lineage digest / unknown key / absence=true rejected on ALL no-source surfaces!
    for mut in (
        lambda r: r.update({"verdict": "partial_with_errors"}),
        lambda r: r["denominator"].update({"error_rows": 5}),
        lambda r: r["artifact_audits"][0].update({"artifact_key": _dig("tampered")}),
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"skip_lineage": True}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = dr.compute_evaluation_seal(forged)
        for fn in (
            dr.verify_derived_recompute_evaluation,
            dr.export_derived_recompute_kg_triples,
            dr.project_to_knowledge_image,
            dr.project_to_patchbay,
            dr.project_to_dag_runner,
        ):
            with pytest.raises(dr.DerivedRecomputeFailure):
                fn(forged)


def test_determinism_boundary_floor_and_card_parity() -> None:
    pol = dr.validate_policy({"max_artifacts": 3, "max_record_age_seconds": dr.MAX_RECORD_AGE_FLOOR})
    ph = dr.compute_policy_hash(pol)
    boundary_ts = "2026-12-27T11:59:00Z"  # exactly 60s == MAX_RECORD_AGE_FLOOR
    sources, artifacts = _base_graph()
    sources_b = [
        dr.build_source_input(input_id="src-a", digest=_dig("s1"), updated_at_utc=boundary_ts),
        dr.build_source_input(input_id="src-c", digest=_dig("s2"), updated_at_utc=boundary_ts),
    ]
    r1 = dr.evaluate_derived_recompute(
        run_id="run-det", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts, source_inputs=sources_b, policy=pol
    )
    r2 = dr.evaluate_derived_recompute(
        run_id="run-det", surface="dag_runner", as_of_utc=AS_OF, artifacts=list(reversed(artifacts)), source_inputs=list(reversed(sources_b)), policy=pol
    )
    assert r1["evaluation_seal"] == r2["evaluation_seal"]
    assert r1["verdict"] == "partial_invalidated"  # boundary timestamp accepted (not stale_record!)

    # Boundary-ts recompute succeeds at floor!
    rr_a = _recomp_for(r1, "art-a", ph, out_label="oa", ts=boundary_ts)
    rr_c = _recomp_for(r1, "art-c", ph, out_label="oc", ts=boundary_ts)
    r_done1 = dr.evaluate_derived_recompute(
        run_id="run-det-2", surface="dag_runner", as_of_utc=AS_OF, artifacts=artifacts, source_inputs=sources_b, recompute_records=[rr_a, rr_c], policy=pol
    )
    r_done2 = dr.evaluate_derived_recompute(
        run_id="run-det-2", surface="dag_runner", as_of_utc=AS_OF, artifacts=list(reversed(artifacts)), source_inputs=list(reversed(sources_b)), recompute_records=[rr_c, rr_a], policy=pol
    )
    assert r_done1["evaluation_seal"] == r_done2["evaluation_seal"]

    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.derived_recompute",
        "valid_cache_hit",
        "live_pixeltable_runtime",
        "live_llm_recompute_executor",
        "live_distributed_artifact_cache",
        "subset_presented_as_fleet_whole",
        "missing_state_out",
    ):
        assert marker in c_a


# ---------------------------------------------------------------------------
# 6. Pylibs #3 Item 0 regression tests (subset-as-fleet, null state_out, future ts)
# ---------------------------------------------------------------------------


def test_item0_subset_as_fleet_and_whole_never_completed_or_unblocked() -> None:
    pol, ph, state0, sources0, artifacts0 = _initial_state("dag_runner")
    art_c_only = [artifacts0[2]]
    src_c_only = [sources0[1]]

    for scope in ("fleet", "whole", "whole_fleet", "all_artifacts", "fleet_wide"):
        rep = dr.evaluate_derived_recompute(
            run_id=f"run-subset-{scope}",
            surface="dag_runner",
            as_of_utc=AS_OF,
            artifacts=art_c_only,
            source_inputs=src_c_only,
            previous_state=state0,
            policy=pol,
            declared_scope=scope,
        )
        assert rep["verdict"] == "incomplete", scope
        assert rep["complete"] is False, scope
        assert rep["partial"] is True, scope
        assert rep["claim_blocked"] is True, scope
        assert rep["fleet_wide_verified"] is False, scope
        assert "subset_presented_as_fleet_whole" in rep["contradictions"], scope
        assert rep["absence_claimable"] is False, scope

        # KG export and all projections preserve incomplete / claim_blocked=true!
        kg = dr.export_derived_recompute_kg_triples(rep)
        assert any(t["predicate"] == "drvrec_verdict" and t["object"] == "incomplete" for t in kg["triples"])
        assert any(t["predicate"] == "drvrec_complete" and t["object"] == "false" for t in kg["triples"])
        assert any(t["predicate"] == "drvrec_claim_blocked" and t["object"] == "true" for t in kg["triples"])
        assert dr.project_to_dag_runner(rep)["complete"] is False
        assert dr.project_to_dag_runner(rep)["claim_blocked"] is True
        assert dr.project_to_knowledge_image(rep)["claim_blocked"] is True
        assert dr.project_to_patchbay(rep)["verdict"] == "incomplete"

        # Re-sealed subset report claiming completed_incremental / complete=True / dropped contradiction rejected everywhere!
        for mut in (
            lambda r: r.update({"verdict": "completed_incremental", "partial": False, "complete": True, "claim_blocked": False}),
            lambda r: r.update({"contradictions": [], "label_contradicts_shape": False}),
        ):
            forged = copy.deepcopy(rep)
            mut(forged)
            forged["evaluation_seal"] = dr.compute_evaluation_seal(forged)
            for fn in (
                dr.verify_derived_recompute_evaluation,
                dr.export_derived_recompute_kg_triples,
                dr.project_to_knowledge_image,
                dr.project_to_patchbay,
                dr.project_to_dag_runner,
            ):
                with pytest.raises(dr.DerivedRecomputeFailure):
                    fn(forged)

    # Artifact-level declared_scope: "fleet" also blocks completed_incremental!
    art_c_scoped = copy.deepcopy(art_c_only)
    art_c_scoped[0]["declared_scope"] = "fleet"
    rep_art = dr.evaluate_derived_recompute(
        run_id="run-art-subset",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=art_c_scoped,
        source_inputs=src_c_only,
        previous_state=state0,
        policy=pol,
    )
    assert rep_art["verdict"] == "incomplete"
    assert rep_art["complete"] is False
    assert rep_art["claim_blocked"] is True


def test_item0_nosource_null_state_out_future_ts_and_null_required_fields_rejected() -> None:
    pol, ph, state0, sources0, artifacts0 = _initial_state("dag_runner")
    r_ok = dr.evaluate_derived_recompute(
        run_id="run-ok-item0",
        surface="dag_runner",
        as_of_utc=AS_OF,
        artifacts=artifacts0,
        source_inputs=sources0,
        previous_state=state0,
        policy=pol,
    )
    assert r_ok["verdict"] == "completed_incremental"

    mutations = [
        ("null_state_out", lambda r: r.update({"state_out": None})),
        ("future_recorded_at", lambda r: r.update({"recorded_at_utc": FUTURE_T})),
        ("null_recorded_at", lambda r: r.update({"recorded_at_utc": None})),
        ("null_as_of_utc", lambda r: r.update({"as_of_utc": None})),
        ("null_run_id", lambda r: r.update({"run_id": None})),
        ("null_surface", lambda r: r.update({"surface": None})),
        ("null_fleet_id", lambda r: r.update({"fleet_id": None})),
        ("null_denominator", lambda r: r.update({"denominator": None})),
        ("null_reasons", lambda r: r.update({"reasons": None})),
        ("null_contradictions", lambda r: r.update({"contradictions": None})),
    ]
    for _label, mut in mutations:
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = dr.compute_evaluation_seal(forged)
        for fn in (
            dr.verify_derived_recompute_evaluation,
            dr.export_derived_recompute_kg_triples,
            dr.project_to_knowledge_image,
            dr.project_to_patchbay,
            dr.project_to_dag_runner,
        ):
            with pytest.raises(dr.DerivedRecomputeFailure):
                fn(forged)

    # Future state_out.recorded_at_utc also rejected!
    forged_st = copy.deepcopy(r_ok)
    forged_st["state_out"]["recorded_at_utc"] = FUTURE_T
    forged_st["state_out"]["state_seal"] = dr.compute_state_seal(forged_st["state_out"])
    forged_st["evaluation_seal"] = dr.compute_evaluation_seal(forged_st)
    for fn in (
        dr.verify_derived_recompute_evaluation,
        dr.export_derived_recompute_kg_triples,
        dr.project_to_knowledge_image,
        dr.project_to_patchbay,
        dr.project_to_dag_runner,
    ):
        with pytest.raises(dr.DerivedRecomputeFailure, match="future_timestamp"):
            fn(forged_st)
