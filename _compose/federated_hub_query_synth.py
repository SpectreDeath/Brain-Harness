"""Synthetic generic-label fixture generator for Medallion #1 federated hub query honesty."""

from __future__ import annotations

from typing import Any

from _compose import federated_hub_query as fhq

AS_OF_UTC = "2026-12-28T12:00:00Z"
T_OBS = "2026-12-28T11:50:00Z"
T_PLAN = "2026-12-28T11:55:00Z"
T_STALE = "2026-12-27T00:00:00Z"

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
    declared_label: str | None = None,
) -> dict[str, Any]:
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
        declared_label=declared_label,
    )


def _pl(
    plan_id: str,
    source_ids: list[str],
    *,
    joins: list[dict[str, Any]] | None = None,
    fp: list[dict[str, Any]] | None = None,
    fl: list[dict[str, Any]] | None = None,
    caps: dict[str, int] | None = None,
    catalog_total_count: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    return fhq.build_query_plan(
        plan_id=plan_id,
        source_ids=source_ids,
        join_specs=joins or [],
        filters_pushed=fp or [],
        filters_local=fl or [],
        row_caps=caps if caps is not None else {s: 200 for s in source_ids},
        planned_at_utc=T_PLAN,
        catalog_total_count=catalog_total_count,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )


def _res(
    rid: str,
    plan_seal: str,
    source_id: str,
    *,
    status: str = "ok",
    digest: str | None = DIG_TBL,
    ts: str | None = T_OBS,
    rows: int = 10,
    truncated: bool = False,
    mode: str = "in_place",
    mat_copy: bool = False,
    obs_cols: tuple[str, ...] | None = None,
    failure_reason: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    return fhq.build_source_result(
        result_id=rid,
        plan_seal=plan_seal,
        source_id=source_id,
        observed_status=status,
        observed_schema_digest=digest,
        observed_at_utc=ts,
        row_count=rows,
        truncated=truncated,
        execution_mode=mode,
        materialized_copy=mat_copy,
        observed_columns=obs_cols,
        latency_ms=10,
        failure_reason=failure_reason,
        declared_label=declared_label,
    )


def make_federated_hub_query_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked cases."""
    pol = fhq.validate_policy(None)

    # Case A: honest complete across table + stream + operational
    a_cat = [
        _src("src-table-1", "table", schema_digest=DIG_TBL, columns=COLS_TBL, join_keys=("case_id",), pushdown_capable=True),
        _src("src-stream-1", "stream", schema_digest=DIG_STR, columns=COLS_STR, join_keys=("case_id",), pushdown_capable=False),
        _src("src-ops-1", "operational", schema_digest=DIG_OPS, columns=COLS_OPS, join_keys=("case_id",), pushdown_capable=True),
    ]
    a_plan = _pl(
        "plan-case-a",
        ["src-table-1", "src-stream-1", "src-ops-1"],
        joins=[
            {"left_source_id": "src-table-1", "left_key": "case_id", "right_source_id": "src-stream-1", "right_key": "case_id", "join_type": "left"},
            {"left_source_id": "src-table-1", "left_key": "case_id", "right_source_id": "src-ops-1", "right_key": "case_id", "join_type": "inner"},
        ],
        fp=[{"source_id": "src-table-1", "column": "status", "op": "eq", "value_shape": "enum:active"}],
        fl=[{"source_id": "src-stream-1", "column": "event_kind", "op": "eq", "value_shape": "str:case_open"}],
    )
    a_res = [
        _res("res-a-1", a_plan["plan_seal"], "src-table-1", digest=DIG_TBL, rows=12),
        _res("res-a-2", a_plan["plan_seal"], "src-stream-1", digest=DIG_STR, rows=28),
        _res("res-a-3", a_plan["plan_seal"], "src-ops-1", digest=DIG_OPS, rows=6),
    ]

    # Case B: partial — dead/unreachable source returning 0 rows never reads as absence
    b_cat = [_src("src-table-b", "table"), _src("src-stream-b", "stream", schema_digest=DIG_STR, columns=COLS_STR)]
    b_plan = _pl("plan-case-b", ["src-table-b", "src-stream-b"])
    b_res = [
        _res("res-b-1", b_plan["plan_seal"], "src-table-b", rows=9),
        _res("res-b-2", b_plan["plan_seal"], "src-stream-b", status="unreachable", digest=DIG_STR, rows=0, failure_reason="connect_timeout"),
    ]

    # Case C: partial — stale source labelled "live"
    c_cat = [_src("src-table-c", "table"), _src("src-ops-c", "operational", schema_digest=DIG_OPS, columns=COLS_OPS, observed_at_utc=T_STALE, declared_label="live")]
    c_plan = _pl("plan-case-c", ["src-table-c", "src-ops-c"], declared_label="live")
    c_res = [
        _res("res-c-1", c_plan["plan_seal"], "src-table-c", rows=7),
        _res("res-c-2", c_plan["plan_seal"], "src-ops-c", status="ok", digest=DIG_OPS, ts=T_STALE, rows=4, declared_label="live"),
    ]

    # Case D: unknown — missing source results
    d_cat = [_src("src-table-d", "table"), _src("src-ops-d", "operational", schema_digest=DIG_OPS, columns=COLS_OPS)]
    d_plan = _pl("plan-case-d", ["src-table-d", "src-ops-d"])
    d_res = [_res("res-d-1", d_plan["plan_seal"], "src-table-d", rows=5)]

    # Case E: blocked — schema drift (never coerced by column-name similarity)
    drift_cols = ("caseId", "status", "updated_at")
    drift_dig = fhq.digest_schema_columns(drift_cols)
    e_cat = [_src("src-table-e", "table")]
    e_plan = _pl("plan-case-e", ["src-table-e"])
    e_res = [_res("res-e-1", e_plan["plan_seal"], "src-table-e", digest=drift_dig, obs_cols=drift_cols, rows=3)]

    # Case F: blocked — near-name undeclared join key
    f_cat = [_src("src-table-f1", "table"), _src("src-table-f2", "table")]
    f_plan = _pl(
        "plan-case-f",
        ["src-table-f1", "src-table-f2"],
        joins=[{"left_source_id": "src-table-f1", "left_key": "caseId", "right_source_id": "src-table-f2", "right_key": "case_id", "join_type": "inner"}],
    )
    f_res = [_res("res-f-1", f_plan["plan_seal"], "src-table-f1", rows=4), _res("res-f-2", f_plan["plan_seal"], "src-table-f2", rows=4)]

    # Case G: blocked — copied snapshot presented as in_place
    g_cat = [_src("src-copy-g", "table", execution_mode="copied_snapshot", declared_label="in_place")]
    g_plan = _pl("plan-case-g", ["src-copy-g"])
    g_res = [_res("res-g-1", g_plan["plan_seal"], "src-copy-g", mat_copy=True, rows=10, declared_label="in_place")]

    # Case H: blocked — subset of catalogs claimed as all_sources + unregistered source
    h_cat = [_src("src-table-h", "table"), _src("src-ops-h", "operational", schema_digest=DIG_OPS, columns=COLS_OPS)]
    h_plan = _pl("plan-case-h", ["src-table-h", "src-unreg-h"], catalog_total_count=3, declared_scope="all_sources")
    h_res = [_res("res-h-1", h_plan["plan_seal"], "src-table-h", rows=6), _res("res-h-2", h_plan["plan_seal"], "src-unreg-h", rows=0)]

    return {
        "schema": "portal_core.federated_hub_query_manifest/1",
        "case_id": "Case-FederatedHubQuery-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #1 federated hub query honesty across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {"run_id": "run-a-complete-federated", "surface": "portal_hub", "catalog": a_cat, "plan": a_plan, "results": a_res, "policy": pol},
            {"run_id": "run-b-partial-dead-empty", "surface": "portal_hub", "catalog": b_cat, "plan": b_plan, "results": b_res, "policy": pol},
            {"run_id": "run-c-partial-stale-live-label", "surface": "model_gateway", "catalog": c_cat, "plan": c_plan, "results": c_res, "policy": pol, "declared_label": "live"},
            {"run_id": "run-d-unknown-missing-result", "surface": "model_gateway", "catalog": d_cat, "plan": d_plan, "results": d_res, "policy": pol},
            {"run_id": "run-e-blocked-schema-drift", "surface": "policy_compile", "catalog": e_cat, "plan": e_plan, "results": e_res, "policy": pol},
            {"run_id": "run-f-blocked-near-name-join", "surface": "policy_compile", "catalog": f_cat, "plan": f_plan, "results": f_res, "policy": pol},
            {"run_id": "run-g-blocked-copied-snapshot", "surface": "portal_hub", "catalog": g_cat, "plan": g_plan, "results": g_res, "policy": pol},
            {"run_id": "run-h-blocked-subset-unregistered", "surface": "policy_compile", "catalog": h_cat, "plan": h_plan, "results": h_res, "policy": pol, "declared_scope": "all_sources"},
        ],
    }
