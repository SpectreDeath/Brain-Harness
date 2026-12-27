"""Synthetic generic-label fixture generator for Pylibs #2 incremental derived-artifact recomputation."""

from __future__ import annotations

from typing import Any

from _compose import derived_recompute as dr

AS_OF_UTC = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
T2 = "2026-12-27T11:40:00Z"
T3 = "2026-12-27T11:50:00Z"


def _dig(label: str) -> str:
    return f"sha256:{dr.sha256_hex(label)}"


def _base_graph() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """src-a -> art-a -> art-b; independent src-c -> art-c."""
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
    report: dict[str, Any],
    aid: str,
    ph: str,
    *,
    surface: str,
    out_label: str,
    total_rows: int = 10,
    error_rows: int = 0,
    error_details: list[str] | None = None,
    ts: str = T1,
) -> dict[str, Any]:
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


def _seed_state(pol: dict[str, Any], ph: str, surface: str) -> dict[str, Any]:
    sources, artifacts = _base_graph()
    plan = dr.evaluate_derived_recompute(
        run_id="seed-plan", surface=surface, as_of_utc=AS_OF_UTC, artifacts=artifacts, source_inputs=sources, policy=pol
    )
    rr_a = _recomp_for(plan, "art-a", ph, surface=surface, out_label="out-a-v1", ts=T1)
    rr_c = _recomp_for(plan, "art-c", ph, surface=surface, out_label="out-c-v1", ts=T1)
    s1 = dr.evaluate_derived_recompute(
        run_id="seed-1",
        surface=surface,
        as_of_utc=AS_OF_UTC,
        artifacts=artifacts,
        source_inputs=sources,
        recompute_records=[rr_a, rr_c],
        policy=pol,
    )
    rr_b = _recomp_for(s1, "art-b", ph, surface=surface, out_label="out-b-v1", ts=T1)
    s2 = dr.evaluate_derived_recompute(
        run_id="seed-2",
        surface=surface,
        as_of_utc=AS_OF_UTC,
        artifacts=artifacts,
        source_inputs=sources,
        previous_state=s1["state_out"],
        recompute_records=[rr_b],
        policy=pol,
    )
    assert s2["verdict"] == "completed_incremental"
    return s2["state_out"]


def make_derived_recompute_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, error, rollback, blocked, and unknown cases."""
    pol = dr.validate_policy(None)
    ph = dr.compute_policy_hash(pol)
    sources0, artifacts0 = _base_graph()
    sources_changed = [
        dr.build_source_input(input_id="src-a", digest=_dig("src-a-v2"), updated_at_utc=T2),
        sources0[1],
    ]

    state_dag = _seed_state(pol, ph, "dag_runner")
    state_ki = _seed_state(pol, ph, "knowledge_image")

    # Build error-state v2 for art-a so Case D can explicitly roll back to v1 preserving v1, v2, v3.
    plan_changed = dr.evaluate_derived_recompute(
        run_id="plan-chg",
        surface="patchbay",
        as_of_utc=AS_OF_UTC,
        artifacts=artifacts0,
        source_inputs=sources_changed,
        previous_state=_seed_state(pol, ph, "patchbay"),
        policy=pol,
    )
    rr_a_err_pb = _recomp_for(
        plan_changed,
        "art-a",
        ph,
        surface="patchbay",
        out_label="out-a-v2-err",
        total_rows=10,
        error_rows=2,
        error_details=["row-3-parse-error", "row-7-parse-error"],
        ts=T2,
    )
    state_pb_base = _seed_state(pol, ph, "patchbay")
    pb_err_run = dr.evaluate_derived_recompute(
        run_id="seed-pb-err",
        surface="patchbay",
        as_of_utc=AS_OF_UTC,
        artifacts=artifacts0,
        source_inputs=sources_changed,
        previous_state=state_pb_base,
        recompute_records=[rr_a_err_pb],
        policy=pol,
    )
    state_pb_err = pb_err_run["state_out"]

    # Case C uses dag_runner recompute record with 2 error rows.
    plan_dag_chg = dr.evaluate_derived_recompute(
        run_id="plan-dag-chg",
        surface="dag_runner",
        as_of_utc=AS_OF_UTC,
        artifacts=artifacts0,
        source_inputs=sources_changed,
        previous_state=state_dag,
        policy=pol,
    )
    rr_a_err_dag = _recomp_for(
        plan_dag_chg,
        "art-a",
        ph,
        surface="dag_runner",
        out_label="out-a-v2-err",
        total_rows=10,
        error_rows=2,
        error_details=["row-3-parse-error", "row-7-parse-error"],
        ts=T2,
    )

    # Case D explicit rollback request on patchbay from v2 error back to v1.
    rb_req = dr.build_rollback_request(
        artifact_id="art-a",
        surface="patchbay",
        target_version=1,
        explicit_rollback=True,
        reason="restore-clean-v1",
        requested_by="op-1",
        requested_at_utc=T3,
    )

    return {
        "schema": "gov_core.derived_recompute_manifest/1",
        "case_id": "Case-DerivedRecompute-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for incremental derived-artifact recomputation with lineage (Pylibs #2).",
        "cases": [
            {
                "run_id": "run-a-completed-incremental",
                "surface": "knowledge_image",
                "artifacts": artifacts0,
                "source_inputs": sources0,
                "previous_state": state_ki,
                "policy": pol,
            },
            {
                "run_id": "run-b-partial-invalidated",
                "surface": "dag_runner",
                "artifacts": artifacts0,
                "source_inputs": sources_changed,
                "previous_state": state_dag,
                "policy": pol,
                "declared_affected_ids": ["art-a"],
                "declared_label": "fresh",
            },
            {
                "run_id": "run-c-partial-with-errors",
                "surface": "dag_runner",
                "artifacts": artifacts0,
                "source_inputs": sources_changed,
                "previous_state": state_dag,
                "recompute_records": [rr_a_err_dag],
                "policy": pol,
            },
            {
                "run_id": "run-d-explicit-rollback",
                "surface": "patchbay",
                "artifacts": artifacts0,
                "source_inputs": sources0,
                "previous_state": state_pb_err,
                "rollback_requests": [rb_req],
                "policy": pol,
            },
            {
                "run_id": "run-e-blocked-cross-surface",
                "surface": "patchbay",
                "artifacts": artifacts0,
                "source_inputs": sources0,
                "previous_state": state_dag,
                "policy": pol,
            },
            {
                "run_id": "run-f-unknown-empty-graph",
                "surface": "dag_runner",
                "artifacts": [],
                "source_inputs": [],
                "policy": pol,
            },
        ],
    }
