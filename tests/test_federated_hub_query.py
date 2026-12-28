"""Core unit tests & full negative-test matrix for Medallion #1 federated hub query honesty."""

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

from _compose import federated_hub_query as fhq  # noqa: E402

AS_OF = "2026-12-28T12:00:00Z"
T_OBS = "2026-12-28T11:50:00Z"
T_STALE = "2026-12-27T00:00:00Z"
T_PLAN = "2026-12-28T11:55:00Z"

COLS_TBL = ("case_id", "status", "updated_at")
COLS_STR = ("case_id", "event_kind", "ts")
COLS_OPS = ("case_id", "owner_tier", "region")
DIG_TBL = fhq.digest_schema_columns(COLS_TBL)
DIG_STR = fhq.digest_schema_columns(COLS_STR)
DIG_OPS = fhq.digest_schema_columns(COLS_OPS)


def _src(
    source_id: str,
    kind: str = "table",
    *,
    connector_ref: str = "conn:sample-inventory-db",
    schema_digest: str | None = DIG_TBL,
    columns: tuple[str, ...] = COLS_TBL,
    observed_at_utc: str | None = T_OBS,
    read_only: bool = True,
    execution_mode: str = "in_place",
    join_keys: tuple[str, ...] = ("case_id",),
    pushdown_capable: bool = True,
    max_row_cap: int = 500,
    max_freshness_age_seconds: int | None = None,
    declared_label: str | None = None,
) -> dict:
    return fhq.build_source_record(
        source_id=source_id,
        kind=kind,
        connector_ref=connector_ref,
        schema_digest=schema_digest,
        columns=columns,
        observed_at_utc=observed_at_utc,
        read_only=read_only,
        execution_mode=execution_mode,
        join_keys=join_keys,
        pushdown_capable=pushdown_capable,
        max_row_cap=max_row_cap,
        max_freshness_age_seconds=max_freshness_age_seconds,
        declared_label=declared_label,
    )


def _plan(
    source_ids: list[str],
    *,
    plan_id: str = "plan-a",
    join_specs: list[dict] | None = None,
    filters_pushed: list[dict] | None = None,
    filters_local: list[dict] | None = None,
    row_caps: dict[str, int] | None = None,
    planned_at_utc: str = T_PLAN,
    execution_mode: str = "in_place",
    catalog_total_count: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict:
    caps = row_caps if row_caps is not None else {s: 200 for s in source_ids}
    return fhq.build_query_plan(
        plan_id=plan_id,
        source_ids=source_ids,
        join_specs=join_specs or [],
        filters_pushed=filters_pushed or [],
        filters_local=filters_local or [],
        row_caps=caps,
        planned_at_utc=planned_at_utc,
        execution_mode=execution_mode,
        catalog_total_count=catalog_total_count,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )


def _res(
    result_id: str,
    plan_seal: str,
    source_id: str,
    *,
    observed_status: str = "ok",
    observed_schema_digest: str | None = DIG_TBL,
    observed_at_utc: str | None = T_OBS,
    row_count: int = 10,
    truncated: bool = False,
    execution_mode: str = "in_place",
    materialized_copy: bool = False,
    observed_columns: tuple[str, ...] | None = None,
    latency_ms: int | None = 12,
    failure_reason: str | None = None,
    declared_label: str | None = None,
) -> dict:
    return fhq.build_source_result(
        result_id=result_id,
        plan_seal=plan_seal,
        source_id=source_id,
        observed_status=observed_status,
        observed_schema_digest=observed_schema_digest,
        observed_at_utc=observed_at_utc,
        row_count=row_count,
        truncated=truncated,
        execution_mode=execution_mode,
        materialized_copy=materialized_copy,
        observed_columns=observed_columns,
        latency_ms=latency_ms,
        failure_reason=failure_reason,
        declared_label=declared_label,
    )


def _healthy_inputs():
    s_tbl = _src("src-table-1", "table", schema_digest=DIG_TBL, columns=COLS_TBL, join_keys=("case_id",))
    s_str = _src("src-stream-1", "stream", schema_digest=DIG_STR, columns=COLS_STR, join_keys=("case_id",), pushdown_capable=False)
    s_ops = _src("src-ops-1", "operational", schema_digest=DIG_OPS, columns=COLS_OPS, join_keys=("case_id",))
    cat = [s_tbl, s_str, s_ops]
    pl = _plan(
        ["src-table-1", "src-stream-1", "src-ops-1"],
        join_specs=[
            {
                "left_source_id": "src-table-1",
                "left_key": "case_id",
                "right_source_id": "src-stream-1",
                "right_key": "case_id",
                "join_type": "left",
            },
            {
                "left_source_id": "src-table-1",
                "left_key": "case_id",
                "right_source_id": "src-ops-1",
                "right_key": "case_id",
                "join_type": "inner",
            },
        ],
        filters_pushed=[{"source_id": "src-table-1", "column": "status", "op": "eq", "value_shape": "enum:active"}],
        filters_local=[{"source_id": "src-stream-1", "column": "event_kind", "op": "eq", "value_shape": "str:case_open"}],
    )
    res = [
        _res("res-1", pl["plan_seal"], "src-table-1", observed_schema_digest=DIG_TBL, row_count=15),
        _res("res-2", pl["plan_seal"], "src-stream-1", observed_schema_digest=DIG_STR, row_count=42),
        _res("res-3", pl["plan_seal"], "src-ops-1", observed_schema_digest=DIG_OPS, row_count=8),
    ]
    return cat, pl, res


def test_benign_complete_shuffled_determinism_and_floor_boundaries() -> None:
    cat, pl, res = _healthy_inputs()
    r1 = fhq.evaluate_federated_hub_query(
        run_id="run-ok-1", surface="portal_hub", node_id="node-a1", catalog=cat, plan=pl, results=res, as_of_utc=AS_OF
    )
    assert r1["verdict"] == "federated_complete_verified"
    assert r1["claim_blocked"] is False
    assert r1["partial"] is False
    assert r1["absence_claimable"] is False
    assert r1["all_catalog_sources_included"] is True
    assert r1["fleet_wide_verified"] is False
    assert r1["live_connectors_executed"] is False
    assert r1["denominator"]["ok_source_count"] == 3
    assert r1["denominator"]["total_row_count"] == 65
    assert r1["denominator"]["valid_join_count"] == 2
    assert r1["denominator"]["filter_pushed_count"] == 1
    assert r1["denominator"]["filter_local_count"] == 1

    # Shuffling catalog and results produces identical report & seal.
    rng = random.Random(42)
    cat_shuf = list(cat)
    res_shuf = list(res)
    rng.shuffle(cat_shuf)
    rng.shuffle(res_shuf)
    r2 = fhq.evaluate_federated_hub_query(
        run_id="run-ok-1", surface="portal_hub", node_id="node-a1", catalog=cat_shuf, plan=pl, results=res_shuf, as_of_utc=AS_OF
    )
    assert r2["evaluation_seal"] == r1["evaluation_seal"]

    # Source-backed verification succeeds.
    v = fhq.verify_federated_hub_query(
        r1,
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        catalog=cat,
        plan=pl,
        results=res,
        as_of_utc=AS_OF,
    )
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    assert v["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    pol_floor = {
        "schema": fhq.POLICY_SCHEMA,
        "max_sources": 3,
        "max_rows_per_source": 200,
        "max_total_rows": 200,
        "max_filters": 2,
        "max_joins": 2,
        "max_freshness_age_seconds": 600,
        "max_plan_age_seconds": 300,
    }
    r_floor = fhq.evaluate_federated_hub_query(
        run_id="run-floor", surface="policy_compile", node_id="node-a1", catalog=cat, plan=pl, results=res, as_of_utc=AS_OF, policy=pol_floor
    )
    assert r_floor["verdict"] == "federated_complete_verified"
    assert fhq.validate_policy(None) == fhq.DEFAULT_POLICY


def test_missing_empty_null_at_every_level_stays_unknown_incomplete() -> None:
    r_empty = fhq.evaluate_federated_hub_query()
    assert r_empty["verdict"] == "unknown_incomplete"
    assert r_empty["claim_blocked"] is True
    assert r_empty["partial"] is True
    assert r_empty["absence_claimable"] is False

    cat, pl, res = _healthy_inputs()
    r_no_cat = fhq.evaluate_federated_hub_query(
        run_id="r-nocat", surface="portal_hub", node_id="node-a1", catalog=[], plan=pl, results=res, as_of_utc=AS_OF
    )
    assert r_no_cat["verdict"] == "blocked_federation_violation"
    assert "unregistered_source_refused" in r_no_cat["refusals"]

    r_no_res = fhq.evaluate_federated_hub_query(
        run_id="r-nores", surface="portal_hub", node_id="node-a1", catalog=cat, plan=pl, results=[], as_of_utc=AS_OF
    )
    assert r_no_res["verdict"] == "unknown_incomplete"
    assert r_no_res["denominator"]["missing_result_count"] == 3
    assert r_no_res["claim_blocked"] is True

    # Null schema digest -> unknown-schema, never ok.
    s_null_dig = _src("src-n", schema_digest=None)
    p_n = _plan(["src-n"])
    res_n = _res("res-n", p_n["plan_seal"], "src-n", observed_schema_digest=None, row_count=0)
    r_nd = fhq.evaluate_federated_hub_query(
        run_id="r-nd", surface="portal_hub", node_id="node-a1", catalog=[s_null_dig], plan=p_n, results=[res_n], as_of_utc=AS_OF
    )
    assert r_nd["verdict"] == "blocked_federation_violation"
    assert r_nd["source_audits"][0]["derived_status"] == "unknown-schema"
    assert r_nd["denominator"]["empty_failed_source_count"] == 1
    assert r_nd["source_audits"][0]["empty_reads_as_absence"] is False

    # Null observed_at_utc -> stale, never ok.
    s_null_ts = _src("src-t", observed_at_utc=None)
    p_t = _plan(["src-t"])
    res_t = _res("res-t", p_t["plan_seal"], "src-t", observed_at_utc=None)
    r_nt = fhq.evaluate_federated_hub_query(
        run_id="r-nt", surface="portal_hub", node_id="node-a1", catalog=[s_null_ts], plan=p_t, results=[res_t], as_of_utc=AS_OF
    )
    assert r_nt["verdict"] == "federated_partial_incomplete"
    assert r_nt["source_audits"][0]["derived_status"] == "stale"
    assert r_nt["claim_blocked"] is True


@pytest.mark.parametrize("bad_bool", ["false", "true", 0, 1, None, []])
def test_type_coercion_strict_bools_rejected(bad_bool) -> None:
    with pytest.raises(fhq.FederatedHubQueryFailure):
        fhq.validate_policy({"trust_label": bad_bool})
    with pytest.raises(fhq.FederatedHubQueryFailure):
        _src("src-b", read_only=bad_bool)


@pytest.mark.parametrize("bad_int", [True, False, 1.5, float("nan"), float("inf"), float("-inf"), 0, -5, 10**400, "10"])
def test_type_coercion_strict_bounds_rejected(bad_int) -> None:
    with pytest.raises(fhq.FederatedHubQueryFailure):
        fhq.validate_policy({"max_sources": bad_int})
    with pytest.raises(fhq.FederatedHubQueryFailure):
        fhq.validate_policy({"max_rows_per_source": bad_int})
    with pytest.raises(fhq.FederatedHubQueryFailure):
        _src("src-i", max_row_cap=bad_int)


def test_strict_loads_rejects_duplicate_keys_and_non_finite() -> None:
    with pytest.raises(fhq.FederatedHubQueryFailure, match="duplicate_json_key"):
        fhq.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(fhq.FederatedHubQueryFailure, match="non_finite_json"):
        fhq.strict_loads('{"x": NaN}')
    with pytest.raises(fhq.FederatedHubQueryFailure, match="non_finite_json"):
        fhq.strict_loads('{"x": Infinity}')
    assert math.isfinite(1.0)


@pytest.mark.parametrize("bad_ts", [12345, "2026-12-28", "not-a-date", "2026-12-28T12:00:00+00:00", "2026-02-30T12:00:00Z"])
def test_wrong_type_timestamps_and_ids_rejected(bad_ts) -> None:
    with pytest.raises(fhq.FederatedHubQueryFailure):
        _src("src-ts", observed_at_utc=bad_ts)
    with pytest.raises(fhq.FederatedHubQueryFailure):
        _src("bad id with spaces")
    with pytest.raises(fhq.FederatedHubQueryFailure):
        _src(123)  # type: ignore[arg-type]


@pytest.mark.parametrize("label", ["live", "gold", "exactly_once", "complete", "fresh"])
def test_label_trust_contradictions_named_shape_governs(label: str) -> None:
    s_ok = _src("src-a")
    s_st = _src("src-b", observed_at_utc=T_STALE, declared_label=label)
    pl = _plan(["src-a", "src-b"], declared_label=label)
    r_a = _res("res-a", pl["plan_seal"], "src-a")
    r_b = _res("res-b", pl["plan_seal"], "src-b", observed_status="ok", observed_at_utc=T_STALE, declared_label=label)
    rep = fhq.evaluate_federated_hub_query(
        run_id="r-lbl", surface="portal_hub", node_id="node-a1", catalog=[s_ok, s_st], plan=pl, results=[r_a, r_b], as_of_utc=AS_OF, declared_label=label
    )
    assert rep["verdict"] == "federated_partial_incomplete"
    assert rep["label_contradicts_shape"] is True
    assert rep["contradictions"]
    assert rep["claim_blocked"] is True


def test_tailored_abuse_dead_empty_stale_near_join_drift_subset_copy() -> None:
    # 1. Dead source returning 0 rows => partial/claim_blocked, NEVER empty-and-complete/absent.
    s_ok = _src("src-ok")
    s_dead = _src("src-dead")
    pl = _plan(["src-ok", "src-dead"])
    r_ok = _res("res-ok", pl["plan_seal"], "src-ok", row_count=5)
    r_dead = _res("res-dead", pl["plan_seal"], "src-dead", observed_status="unreachable", row_count=0, failure_reason="timeout")
    rep_dead = fhq.evaluate_federated_hub_query(
        run_id="r-dead", surface="portal_hub", node_id="node-a1", catalog=[s_ok, s_dead], plan=pl, results=[r_ok, r_dead], as_of_utc=AS_OF
    )
    assert rep_dead["verdict"] == "federated_partial_incomplete"
    assert rep_dead["claim_blocked"] is True
    assert rep_dead["denominator"]["unreachable_source_count"] == 1
    assert rep_dead["denominator"]["empty_failed_source_count"] == 1
    assert rep_dead["absence_claimable"] is False

    # 2. Schema drift coerced by column-name similarity => refused, unknown-schema.
    drifted_cols = ("caseId", "status", "updated_at")
    drifted_dig = fhq.digest_schema_columns(drifted_cols)
    pl_d = _plan(["src-ok"])
    r_drift = _res("res-d", pl_d["plan_seal"], "src-ok", observed_schema_digest=drifted_dig, observed_columns=drifted_cols)
    rep_drift = fhq.evaluate_federated_hub_query(
        run_id="r-drift", surface="portal_hub", node_id="node-a1", catalog=[s_ok], plan=pl_d, results=[r_drift], as_of_utc=AS_OF
    )
    assert rep_drift["verdict"] == "blocked_federation_violation"
    assert rep_drift["source_audits"][0]["derived_status"] == "unknown-schema"
    assert "schema_drift_uncoerced" in rep_drift["refusals"]

    # 3. Join on undeclared / near-name key (`caseId` vs `case_id`) refused.
    s_j1 = _src("src-j1", join_keys=("case_id",))
    s_j2 = _src("src-j2", join_keys=("case_id",))
    pl_j = _plan(
        ["src-j1", "src-j2"],
        join_specs=[
            {
                "left_source_id": "src-j1",
                "left_key": "caseId",
                "right_source_id": "src-j2",
                "right_key": "case_id",
                "join_type": "inner",
            }
        ],
    )
    res_j = [_res("rj1", pl_j["plan_seal"], "src-j1"), _res("rj2", pl_j["plan_seal"], "src-j2")]
    rep_j = fhq.evaluate_federated_hub_query(
        run_id="r-near-join", surface="portal_hub", node_id="node-a1", catalog=[s_j1, s_j2], plan=pl_j, results=res_j, as_of_utc=AS_OF
    )
    assert rep_j["verdict"] == "blocked_federation_violation"
    assert "near_name_join_key_refused" in rep_j["refusals"]
    assert rep_j["denominator"]["near_name_join_key_count"] == 1

    # 4. Subset of catalogs presented as all sources => contradicted & blocked.
    pl_sub = _plan(["src-j1"], catalog_total_count=3, declared_scope="all_sources")
    res_sub = [_res("rsub", pl_sub["plan_seal"], "src-j1")]
    rep_sub = fhq.evaluate_federated_hub_query(
        run_id="r-sub", surface="portal_hub", node_id="node-a1", catalog=[s_j1, s_j2], plan=pl_sub, results=res_sub, as_of_utc=AS_OF
    )
    assert rep_sub["verdict"] == "blocked_federation_violation"
    assert "subset_catalog_presented_as_all_sources" in rep_sub["contradictions"]
    assert rep_sub["all_catalog_sources_included"] is False

    # 5. Copied snapshot presented as in-place => refused & contradicted.
    s_copy = _src("src-copy", execution_mode="copied_snapshot", declared_label="in_place")
    pl_c = _plan(["src-copy"])
    res_c = [_res("rc1", pl_c["plan_seal"], "src-copy", materialized_copy=True, declared_label="in_place")]
    rep_c = fhq.evaluate_federated_hub_query(
        run_id="r-copy", surface="portal_hub", node_id="node-a1", catalog=[s_copy], plan=pl_c, results=res_c, as_of_utc=AS_OF
    )
    assert rep_c["verdict"] == "blocked_federation_violation"
    assert "copied_snapshot_refused" in rep_c["refusals"]
    assert rep_c["denominator"]["copied_snapshot_count"] >= 1

    # 6. Pushdown claimed on non-pushdown source refused.
    s_nop = _src("src-nop", pushdown_capable=False)
    pl_p = _plan(["src-nop"], filters_pushed=[{"source_id": "src-nop", "column": "status", "op": "eq", "value_shape": "str:ok"}])
    res_p = [_res("rp1", pl_p["plan_seal"], "src-nop")]
    rep_p = fhq.evaluate_federated_hub_query(
        run_id="r-push", surface="portal_hub", node_id="node-a1", catalog=[s_nop], plan=pl_p, results=res_p, as_of_utc=AS_OF
    )
    assert rep_p["verdict"] == "blocked_federation_violation"
    assert "pushdown_capability_violation" in rep_p["refusals"]


def test_denominator_abuse_duplicates_dropped_and_unregistered_extra() -> None:
    cat, pl, res = _healthy_inputs()
    # Exact duplicate catalog, plan source, and result stay visible in denominator & block complete.
    pl_dup = _plan(["src-table-1", "src-table-1", "src-stream-1", "src-ops-1"])
    res_dup = [
        _res("res-1", pl_dup["plan_seal"], "src-table-1", observed_schema_digest=DIG_TBL),
        _res("res-1", pl_dup["plan_seal"], "src-table-1", observed_schema_digest=DIG_TBL),
        _res("res-2", pl_dup["plan_seal"], "src-stream-1", observed_schema_digest=DIG_STR),
        _res("res-3", pl_dup["plan_seal"], "src-ops-1", observed_schema_digest=DIG_OPS),
    ]
    rep_dup = fhq.evaluate_federated_hub_query(
        run_id="r-dup", surface="portal_hub", node_id="node-a1", catalog=[cat[0], cat[0], cat[1], cat[2]], plan=pl_dup, results=res_dup, as_of_utc=AS_OF
    )
    assert rep_dup["verdict"] == "unknown_incomplete"
    assert rep_dup["denominator"]["duplicate_source_count"] == 1
    assert rep_dup["denominator"]["duplicate_plan_source_count"] == 1
    assert rep_dup["denominator"]["duplicate_result_count"] == 1

    # Unplanned unregistered extra result is NOT dropped from denominator.
    res_extra = list(res) + [_res("res-x", pl["plan_seal"], "src-rogue", row_count=0)]
    rep_x = fhq.evaluate_federated_hub_query(
        run_id="r-extra", surface="portal_hub", node_id="node-a1", catalog=cat, plan=pl, results=res_extra, as_of_utc=AS_OF
    )
    assert rep_x["verdict"] == "blocked_federation_violation"
    assert rep_x["denominator"]["unregistered_source_count"] == 1
    assert "unregistered_source_refused" in rep_x["refusals"]


def test_forgery_replay_and_cross_plan_rejected_on_every_export() -> None:
    cat, pl, res = _healthy_inputs()
    r_ok = fhq.evaluate_federated_hub_query(
        run_id="r-ok", surface="portal_hub", node_id="node-a1", catalog=cat, plan=pl, results=res, as_of_utc=AS_OF
    )

    # Missing seal -> FederatedHubQueryFailure (never raw KeyError!).
    r_noseal = copy.deepcopy(r_ok)
    del r_noseal["evaluation_seal"]
    with pytest.raises(fhq.FederatedHubQueryFailure):
        fhq.export_federated_hub_query_kg_triples(r_noseal)

    # Post-seal edits rejected on verify, KG export, and every wired projection.
    mutations = [
        lambda r: r.update({"verdict": "federated_partial_incomplete"}),
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r["denominator"].update({"ok_source_count": 99}),
        lambda r: r["denominator"].update({"total_row_count": 0}),
    ]
    for mut in mutations:
        forged = copy.deepcopy(r_ok)
        mut(forged)
        for fn in (
            fhq.verify_federated_hub_query,
            fhq.export_federated_hub_query_kg_triples,
            fhq.project_to_portal_hub,
            fhq.project_to_model_gateway,
            fhq.project_to_policy_compile,
        ):
            with pytest.raises(fhq.FederatedHubQueryFailure):
                fn(forged)

    # Cross-plan replay of result with wrong plan_seal refused.
    other_pl = _plan(["src-table-1"], plan_id="plan-other")
    res_cross = [_res("rc", other_pl["plan_seal"], "src-table-1", observed_schema_digest=DIG_TBL)]
    rep_cross = fhq.evaluate_federated_hub_query(
        run_id="r-cross", surface="portal_hub", node_id="node-a1", catalog=[cat[0]], plan=_plan(["src-table-1"], plan_id="plan-real"), results=res_cross, as_of_utc=AS_OF
    )
    assert rep_cross["verdict"] == "blocked_federation_violation"
    assert "plan_seal_mismatch" in rep_cross["refusals"]

    # Cross-surface replay rejected.
    with pytest.raises(fhq.FederatedHubQueryFailure, match="replay_mismatch"):
        fhq.verify_federated_hub_query(r_ok, surface="model_gateway")

    # Consistent re-seal flipping partial -> complete rejected by source re-derivation.
    s_ok = _src("src-a")
    s_dead = _src("src-dead")
    pl_b = _plan(["src-a", "src-dead"])
    res_b = [
        _res("ra", pl_b["plan_seal"], "src-a"),
        _res("rd", pl_b["plan_seal"], "src-dead", observed_status="unreachable", row_count=0),
    ]
    r_part = fhq.evaluate_federated_hub_query(
        run_id="r-flip", surface="portal_hub", node_id="node-a1", catalog=[s_ok, s_dead], plan=pl_b, results=res_b, as_of_utc=AS_OF
    )
    flip = copy.deepcopy(r_part)
    flip["verdict"] = "federated_complete_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["reasons"] = []
    flip["source_audits"][1]["derived_status"] = "ok"
    flip["denominator"]["ok_source_count"] = 2
    flip["denominator"]["unreachable_source_count"] = 0
    flip["denominator"]["empty_failed_source_count"] = 0
    flip["evaluation_seal"] = fhq.compute_evaluation_seal(flip)
    with pytest.raises(fhq.FederatedHubQueryFailure, match="rederivation_mismatch"):
        fhq.verify_federated_hub_query(
            flip, run_id="r-flip", surface="portal_hub", node_id="node-a1", catalog=[s_ok, s_dead], plan=pl_b, results=res_b, as_of_utc=AS_OF
        )
    with pytest.raises(fhq.FederatedHubQueryFailure, match="rederivation_mismatch"):
        fhq.export_federated_hub_query_kg_triples(
            flip,
            verify_source={"run_id": "r-flip", "surface": "portal_hub", "node_id": "node-a1", "catalog": [s_ok, s_dead], "plan": pl_b, "results": res_b, "as_of_utc": AS_OF},
        )

    # No-source verify and projections honestly labeled seal-only.
    v_ns = fhq.verify_federated_hub_query(r_ok)
    assert v_ns["verified"] is False
    assert v_ns["verification_mode"] == "unverifiable_no_source_records"
    for fn in (fhq.project_to_portal_hub, fhq.project_to_model_gateway, fhq.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False
        assert p["absence_claimable"] is False


def test_policy_flip_and_unknown_keys_at_every_level_block() -> None:
    for flag in fhq.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(fhq.FederatedHubQueryFailure, match="policy_floor_violation"):
            fhq.validate_policy({flag: True})
    for bad_key in ("skip_all", "trust_sources", "allow_everything"):
        with pytest.raises(fhq.FederatedHubQueryFailure, match="unknown_key"):
            fhq.validate_policy({bad_key: False})

    s = _src("src-u")
    s_unk = dict(s, extra_key=1)
    p = _plan(["src-u"])
    p_unk = dict(p, extra_key=1)
    r = _res("res-u", p["plan_seal"], "src-u")
    r_unk = dict(r, extra_key=1)
    with pytest.raises(fhq.FederatedHubQueryFailure, match="unknown_key"):
        fhq.evaluate_federated_hub_query(run_id="r", surface="portal_hub", node_id="n", catalog=[s_unk], plan=p, results=[r], as_of_utc=AS_OF)
    with pytest.raises(fhq.FederatedHubQueryFailure, match="unknown_key"):
        fhq.evaluate_federated_hub_query(run_id="r", surface="portal_hub", node_id="n", catalog=[s], plan=p_unk, results=[r], as_of_utc=AS_OF)
    with pytest.raises(fhq.FederatedHubQueryFailure, match="unknown_key"):
        fhq.evaluate_federated_hub_query(run_id="r", surface="portal_hub", node_id="n", catalog=[s], plan=p, results=[r_unk], as_of_utc=AS_OF)

    # Secret in connector_ref rejected.
    with pytest.raises(fhq.FederatedHubQueryFailure, match="secret_in_connector_ref"):
        _src("src-sec", connector_ref="postgres://user:supersecret@db.internal:5432/app")

    # De-scoped live surface rejected.
    for surf in fhq.DE_SCOPED_SURFACES:
        with pytest.raises(fhq.FederatedHubQueryFailure, match="unsupported_surface"):
            fhq.evaluate_federated_hub_query(run_id="r", surface=surf, node_id="n", catalog=[s], plan=p, results=[r], as_of_utc=AS_OF)

    assert json.dumps(fhq.DE_SCOPED_SURFACES)


@pytest.mark.parametrize("bad_mode", ["garbage", "unknown", "remote", "direct", "external", "virtual", "federated"])
def test_item0_unknown_execution_mode_never_reads_in_place_or_complete(bad_mode: str) -> None:
    s_bad = _src("src-m", execution_mode=bad_mode)
    p_ok = _plan(["src-m"])
    r_ok = _res("res-m", p_ok["plan_seal"], "src-m")
    rep_src = fhq.evaluate_federated_hub_query(
        run_id="r-ms", surface="portal_hub", node_id="node-a1", catalog=[s_bad], plan=p_ok, results=[r_ok], as_of_utc=AS_OF
    )
    assert rep_src["verdict"] == "unknown_incomplete"
    assert rep_src["claim_blocked"] is True
    assert rep_src["source_audits"][0]["derived_status"] == "unknown"
    assert rep_src["source_audits"][0]["execution_mode"] == "unknown"
    assert "unknown_execution_mode" in rep_src["source_audits"][0]["flags"]
    assert fhq.verify_federated_hub_query(
        rep_src, run_id="r-ms", surface="portal_hub", node_id="node-a1", catalog=[s_bad], plan=p_ok, results=[r_ok], as_of_utc=AS_OF
    )["verified"] is True

    s_ok = _src("src-m")
    r_bad = _res("res-m2", p_ok["plan_seal"], "src-m", execution_mode=bad_mode)
    rep_res = fhq.evaluate_federated_hub_query(
        run_id="r-mr", surface="portal_hub", node_id="node-a1", catalog=[s_ok], plan=p_ok, results=[r_bad], as_of_utc=AS_OF
    )
    assert rep_res["verdict"] == "unknown_incomplete"
    assert rep_res["claim_blocked"] is True
    assert rep_res["source_audits"][0]["derived_status"] == "unknown"
    assert rep_res["source_audits"][0]["execution_mode"] == "unknown"

    p_bad = _plan(["src-m"], execution_mode=bad_mode)
    r_pb = _res("res-mp", p_bad["plan_seal"], "src-m")
    rep_pl = fhq.evaluate_federated_hub_query(
        run_id="r-mp", surface="portal_hub", node_id="node-a1", catalog=[s_ok], plan=p_bad, results=[r_pb], as_of_utc=AS_OF
    )
    assert rep_pl["verdict"] == "unknown_incomplete"
    assert rep_pl["claim_blocked"] is True
    assert "unknown_execution_mode" in rep_pl["reasons"]


@pytest.mark.parametrize("copy_mode", ["copied", "materialized", "cache", "replica", "snapshot", "in_place_copy"])
def test_item0_known_copy_modes_still_block(copy_mode: str) -> None:
    s_cp = _src("src-cp", execution_mode=copy_mode)
    p = _plan(["src-cp"])
    r = _res("res-cp", p["plan_seal"], "src-cp")
    rep = fhq.evaluate_federated_hub_query(
        run_id="r-cp", surface="portal_hub", node_id="node-a1", catalog=[s_cp], plan=p, results=[r], as_of_utc=AS_OF
    )
    assert rep["verdict"] == "blocked_federation_violation"
    assert "copied_snapshot_refused" in rep["refusals"]


@pytest.mark.parametrize("ok_mode", ["in_place", "in-place", "inplace"])
def test_item0_honest_in_place_modes_still_complete(ok_mode: str) -> None:
    s_ok = _src("src-ip", execution_mode=ok_mode)
    p = _plan(["src-ip"], execution_mode=ok_mode)
    r = _res("res-ip", p["plan_seal"], "src-ip", execution_mode=ok_mode)
    rep = fhq.evaluate_federated_hub_query(
        run_id="r-ip", surface="portal_hub", node_id="node-a1", catalog=[s_ok], plan=p, results=[r], as_of_utc=AS_OF
    )
    assert rep["verdict"] == "federated_complete_verified"
    assert rep["claim_blocked"] is False


@pytest.mark.parametrize(
    "wide_scope",
    [
        "catalogwide",
        "sourcewide",
        "hubwide",
        "registrywide",
        "catalog-wide",
        "source_wide",
        "hub wide",
        "registry-wide",
        "federationwide",
        "lakewide",
        "pipeline-wide",
    ],
)
def test_item0_scope_wide_synonyms_block_subset_claims(wide_scope: str) -> None:
    s1 = _src("src-w1")
    s2 = _src("src-w2")
    p = _plan(["src-w1"], catalog_total_count=2, declared_scope=wide_scope)
    r = _res("res-w1", p["plan_seal"], "src-w1")
    rep = fhq.evaluate_federated_hub_query(
        run_id="r-wide", surface="portal_hub", node_id="node-a1", catalog=[s1, s2], plan=p, results=[r], as_of_utc=AS_OF
    )
    assert rep["verdict"] == "blocked_federation_violation"
    assert "subset_catalog_presented_as_all_sources" in rep["contradictions"]
    assert "subset_catalog_as_all_sources_refused" in rep["refusals"]


@pytest.mark.parametrize("benign_scope", ["catalog", "source", "hub", "registry", "totality", "fulfillment", "wide_table", "wide_format", "subset_sample"])
def test_item0_benign_scope_nouns_do_not_false_positive(benign_scope: str) -> None:
    s1 = _src("src-bn1")
    s2 = _src("src-bn2")
    p = _plan(["src-bn1"], catalog_total_count=2, declared_scope=benign_scope)
    r = _res("res-bn1", p["plan_seal"], "src-bn1")
    rep = fhq.evaluate_federated_hub_query(
        run_id="r-benign", surface="portal_hub", node_id="node-a1", catalog=[s1, s2], plan=p, results=[r], as_of_utc=AS_OF
    )
    assert "subset_catalog_presented_as_all_sources" not in rep["contradictions"]
    assert rep["verdict"] == "federated_complete_verified"


def test_item0_garbage_join_type_filter_op_and_connector_ref_read_unknown() -> None:
    s1 = _src("src-j1", join_keys=("case_id",))
    s2 = _src("src-j2", join_keys=("case_id",))
    p_jt = _plan(
        ["src-j1", "src-j2"],
        join_specs=[{"left_source_id": "src-j1", "left_key": "case_id", "right_source_id": "src-j2", "right_key": "case_id", "join_type": "garbage_join"}],
    )
    r_jt = [_res("rj1", p_jt["plan_seal"], "src-j1"), _res("rj2", p_jt["plan_seal"], "src-j2")]
    rep_jt = fhq.evaluate_federated_hub_query(
        run_id="r-jt", surface="portal_hub", node_id="node-a1", catalog=[s1, s2], plan=p_jt, results=r_jt, as_of_utc=AS_OF
    )
    assert rep_jt["verdict"] == "unknown_incomplete"
    assert rep_jt["claim_blocked"] is True
    assert rep_jt["join_audits"][0]["join_type"] == "unknown"
    assert rep_jt["join_audits"][0]["valid"] is False
    assert "unknown_join_type" in rep_jt["reasons"]
    assert fhq.verify_federated_hub_query(
        rep_jt, run_id="r-jt", surface="portal_hub", node_id="node-a1", catalog=[s1, s2], plan=p_jt, results=r_jt, as_of_utc=AS_OF
    )["verified"] is True

    # Garbage connector_ref reads unknown, never verified by default.
    for bad_conn in ("garbage", "unknown", "http://example.com/db", "conn:", "foo:bar"):
        s_bc = _src("src-bc", connector_ref=bad_conn)
        p_bc = _plan(["src-bc"])
        r_bc = _res("rbc", p_bc["plan_seal"], "src-bc")
        rep_bc = fhq.evaluate_federated_hub_query(
            run_id="r-bc", surface="portal_hub", node_id="node-a1", catalog=[s_bc], plan=p_bc, results=[r_bc], as_of_utc=AS_OF
        )
        assert rep_bc["verdict"] == "unknown_incomplete"
        assert rep_bc["claim_blocked"] is True
        assert rep_bc["source_audits"][0]["derived_status"] == "unknown"
        assert "unknown_connector_ref" in rep_bc["source_audits"][0]["flags"]

    # Garbage filter op reads unknown.
    p_fo = _plan(["src-j1"], filters_pushed=[{"source_id": "src-j1", "column": "status", "op": "garbage_op", "value_shape": "str:ok"}])
    r_fo = [_res("rfo", p_fo["plan_seal"], "src-j1")]
    rep_fo = fhq.evaluate_federated_hub_query(
        run_id="r-fo", surface="portal_hub", node_id="node-a1", catalog=[s1], plan=p_fo, results=r_fo, as_of_utc=AS_OF
    )
    assert rep_fo["verdict"] == "unknown_incomplete"
    assert "unknown_filter_op" in rep_fo["reasons"]

    # Forged re-sealed report hiding unknown execution_mode rejected.
    cat, pl, res = _healthy_inputs()
    ok_rep = fhq.evaluate_federated_hub_query(
        run_id="r-ok-m", surface="portal_hub", node_id="node-a1", catalog=cat, plan=pl, results=res, as_of_utc=AS_OF
    )
    forged = copy.deepcopy(ok_rep)
    forged["source_audits"][0]["execution_mode"] = "garbage"
    forged["evaluation_seal"] = fhq.compute_evaluation_seal(forged)
    with pytest.raises(fhq.FederatedHubQueryFailure, match="rederivation_mismatch"):
        fhq.verify_federated_hub_query(forged)
