"""Synthetic generic-label fixture generator for Medallion #6 describe-before-query read-only agent surface."""

from __future__ import annotations

from typing import Any

from _compose import describe_before_query as dbq

AS_OF_UTC = "2026-12-28T14:20:00Z"
T0 = "2026-12-28T13:00:00Z"
T1 = "2026-12-28T13:05:00Z"
T2 = "2026-12-28T13:10:00Z"
T3 = "2026-12-28T13:15:00Z"


def _ro_tools() -> list[dict[str, Any]]:
    return [
        dbq.build_tool_entry(tool_name="list_schemas", tool_kind="list_schemas"),
        dbq.build_tool_entry(tool_name="list_tables", tool_kind="list_tables"),
        dbq.build_tool_entry(tool_name="describe_table", tool_kind="describe_table"),
        dbq.build_tool_entry(tool_name="execute_select", tool_kind="execute_select"),
    ]


def make_describe_before_query_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering verified, cannot-answer, partial, unknown, and blocked cases."""
    pol = dbq.validate_policy(None)
    cols_a = ["subject_id", "metric_val", "event_date"]
    cols_b = ["case_id", "status_code"]
    dig_a = dbq.compute_schema_digest(cols_a)
    dig_b = dbq.compute_schema_digest(cols_b)
    dig_drift = dbq.compute_schema_digest(["subject_id", "metric_val", "extra_col"])

    d_a = dbq.build_describe_record(
        describe_id="desc-a", session_id="sess-a1", table_id="gold_table_a", layer="consumption",
        described_columns=cols_a, schema_digest=dig_a, recorded_at_utc=T1,
    )
    d_b = dbq.build_describe_record(
        describe_id="desc-b", session_id="sess-a1", table_id="gold_table_b", layer="consumption",
        described_columns=cols_b, schema_digest=dig_b, recorded_at_utc=T1,
    )
    q_a = dbq.build_query_record(
        query_id="qry-a", session_id="sess-a1", table_id="gold_table_a", layer="consumption",
        query_schema_digest=dig_a, columns_referenced=["subject_id", "metric_val"], row_count=42,
        snapshot_id="snap-a1", freshness_status="fresh", executed_at_utc=T2,
    )
    q_b = dbq.build_query_record(
        query_id="qry-b", session_id="sess-a1", table_id="gold_table_b", layer="consumption",
        query_schema_digest=dig_b, columns_referenced=["case_id", "status_code"], row_count=10,
        snapshot_id="snap-b1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_ab = dbq.build_answer_record(
        answer_id="ans-ab", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-a", "qry-b"],
        tables_cited=[
            {"table_id": "gold_table_a", "layer": "consumption", "snapshot_id": "snap-a1", "freshness_status": "fresh"},
            {"table_id": "gold_table_b", "layer": "consumption", "snapshot_id": "snap-b1", "freshness_status": "fresh"},
        ],
        answered_at_utc=T3,
    )

    # Case A: honest verified read-only session with two described & queried gold tables
    sess_a = dbq.build_session_record(
        session_id="sess-a1", tools=_ro_tools(), gold_first=True,
        declared_read_only=True, declared_total_tables=2, declared_scope="catalog", started_at_utc=T0,
    )

    # Case B: honest first-class cannot_answer verdict (not memory fill)
    sess_b = dbq.build_session_record(
        session_id="sess-b1", tools=_ro_tools(), gold_first=True,
        declared_read_only=True, started_at_utc=T0,
    )
    ans_b = dbq.build_answer_record(
        answer_id="ans-b-ca", session_id="sess-b1", answer_source="cannot_answer",
        cannot_answer=True, cannot_answer_reason="no_column", from_memory=False, answered_at_utc=T3,
    )

    # Case C: partial — declared_total_tables mismatch
    sess_c = dbq.build_session_record(
        session_id="sess-a1", tools=_ro_tools(), gold_first=True,
        declared_read_only=True, declared_total_tables=5, started_at_utc=T0,
    )

    # Case D: unknown — label-only describe record without schema digest/columns
    sess_d = dbq.build_session_record(
        session_id="sess-d1", tools=_ro_tools(), gold_first=True,
        declared_read_only=True, started_at_utc=T0,
    )
    d_d = dbq.build_describe_record(
        describe_id="desc-d", session_id="sess-d1", table_id="gold_table_a", layer="consumption",
        described_columns=None, schema_digest=None, described_flag_only=True, recorded_at_utc=T1,
    )
    q_d = dbq.build_query_record(
        query_id="qry-d", session_id="sess-d1", table_id="gold_table_a", layer="consumption",
        query_schema_digest=dig_a, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-a1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_d = dbq.build_answer_record(
        answer_id="ans-d", session_id="sess-d1", answer_source="data_derived",
        query_ids=["qry-d"],
        tables_cited=[{"table_id": "gold_table_a", "layer": "consumption", "snapshot_id": "snap-a1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )

    # Case E: blocked — mutating tool allowlisted even though unused
    mut_tools = _ro_tools() + [
        dbq.build_tool_entry(tool_name="drop_table", tool_kind="execute_select", access_mode="read_only", mutates_state=False)
    ]
    sess_e = dbq.build_session_record(
        session_id="sess-a1", tools=mut_tools, gold_first=True,
        declared_read_only=True, started_at_utc=T0,
    )

    # Case F: blocked — guessed column + schema drift after describe
    q_f = dbq.build_query_record(
        query_id="qry-f", session_id="sess-a1", table_id="gold_table_a", layer="consumption",
        query_schema_digest=dig_drift, columns_referenced=["subject_id", "guessed_col"], row_count=5,
        snapshot_id="snap-a1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_f = dbq.build_answer_record(
        answer_id="ans-f", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-f"],
        tables_cited=[{"table_id": "gold_table_a", "layer": "consumption", "snapshot_id": "snap-a1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )

    # Case G: blocked — memory answer labelled data-derived
    ans_g = dbq.build_answer_record(
        answer_id="ans-g", session_id="sess-a1", answer_source="data_derived", from_memory=True,
        query_ids=["qry-a"],
        tables_cited=[{"table_id": "gold_table_a", "layer": "consumption", "snapshot_id": "snap-a1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )

    # Case H: blocked — gold_first=True silently querying raw table
    d_h = dbq.build_describe_record(
        describe_id="desc-h", session_id="sess-a1", table_id="raw_table_a", layer="raw",
        described_columns=cols_a, schema_digest=dig_a, recorded_at_utc=T1,
    )
    q_h = dbq.build_query_record(
        query_id="qry-h", session_id="sess-a1", table_id="raw_table_a", layer="raw",
        query_schema_digest=dig_a, columns_referenced=["subject_id"], row_count=12,
        snapshot_id="snap-r1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_h = dbq.build_answer_record(
        answer_id="ans-h", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-h"],
        tables_cited=[{"table_id": "raw_table_a", "layer": "raw", "snapshot_id": "snap-r1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )

    return {
        "schema": "portal_core.describe_before_query_manifest/1",
        "case_id": "Case-DescribeBeforeQuery-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #6 describe-before-query read-only agent surface across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": "run-a-verified-readonly-session",
                "surface": "portal_hub",
                "session": sess_a,
                "describes": [d_a, d_b],
                "queries": [q_a, q_b],
                "answers": [ans_ab],
                "policy": pol,
            },
            {
                "run_id": "run-b-honest-cannot-answer",
                "surface": "model_gateway",
                "session": sess_b,
                "describes": [],
                "queries": [],
                "answers": [ans_b],
                "policy": pol,
            },
            {
                "run_id": "run-c-partial-table-total-mismatch",
                "surface": "portal_hub",
                "session": sess_c,
                "describes": [d_a, d_b],
                "queries": [q_a, q_b],
                "answers": [ans_ab],
                "policy": pol,
            },
            {
                "run_id": "run-d-unknown-label-only-describe",
                "surface": "model_gateway",
                "session": sess_d,
                "describes": [d_d],
                "queries": [q_d],
                "answers": [ans_d],
                "policy": pol,
            },
            {
                "run_id": "run-e-blocked-mutating-tool-unused",
                "surface": "policy_compile",
                "session": sess_e,
                "describes": [d_a, d_b],
                "queries": [q_a, q_b],
                "answers": [ans_ab],
                "policy": pol,
            },
            {
                "run_id": "run-f-blocked-guessed-column-and-drift",
                "surface": "policy_compile",
                "session": dbq.build_session_record(
                    session_id="sess-a1", tools=_ro_tools(), gold_first=True,
                    declared_read_only=True, started_at_utc=T0,
                ),
                "describes": [d_a],
                "queries": [q_f],
                "answers": [ans_f],
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-memory-answer-as-data",
                "surface": "policy_compile",
                "session": dbq.build_session_record(
                    session_id="sess-a1", tools=_ro_tools(), gold_first=True,
                    declared_read_only=True, started_at_utc=T0,
                ),
                "describes": [d_a],
                "queries": [q_a],
                "answers": [ans_g],
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-silent-raw-over-gold",
                "surface": "policy_compile",
                "session": dbq.build_session_record(
                    session_id="sess-a1", tools=_ro_tools(), gold_first=True,
                    declared_read_only=True, started_at_utc=T0,
                ),
                "describes": [d_h],
                "queries": [q_h],
                "answers": [ans_h],
                "policy": pol,
            },
        ],
    }
