"""Core unit tests, full negative-test matrix, and completeness-shape probes for Medallion #6 describe-before-query."""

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

from _compose import describe_before_query as dbq  # noqa: E402

AS_OF = "2026-12-28T14:20:00Z"
T0 = "2026-12-28T13:00:00Z"
T1 = "2026-12-28T13:05:00Z"
T2 = "2026-12-28T13:10:00Z"
T3 = "2026-12-28T13:15:00Z"
T_OLD = "2026-12-20T00:00:00Z"


def _ro_tools() -> list[dict]:
    return [
        dbq.build_tool_entry(tool_name="list_schemas", tool_kind="list_schemas"),
        dbq.build_tool_entry(tool_name="list_tables", tool_kind="list_tables"),
        dbq.build_tool_entry(tool_name="describe_table", tool_kind="describe_table"),
        dbq.build_tool_entry(tool_name="execute_select", tool_kind="execute_select"),
    ]


def _session(
    session_id: str = "sess-a1",
    *,
    tools: list[dict] | None = None,
    gold_first: bool = True,
    declared_read_only: bool | None = True,
    declared_total_tables: int | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
    started_at_utc: str = T0,
) -> dict:
    return dbq.build_session_record(
        session_id=session_id,
        tools=_ro_tools() if tools is None else tools,
        gold_first=gold_first,
        declared_read_only=declared_read_only,
        declared_total_tables=declared_total_tables,
        declared_scope=declared_scope,
        declared_label=declared_label,
        started_at_utc=started_at_utc,
    )


def test_benign_verified_cannot_answer_shuffled_determinism_and_floor_policy() -> None:
    cols_a = ["subject_id", "metric_val", "event_date"]
    cols_b = ["case_id", "status_code"]
    dig_a = dbq.compute_schema_digest(cols_a)
    dig_b = dbq.compute_schema_digest(cols_b)

    sess = _session(declared_total_tables=2, declared_scope="catalog")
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
    ans = dbq.build_answer_record(
        answer_id="ans-1", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-a", "qry-b"],
        tables_cited=[
            {"table_id": "gold_table_a", "layer": "consumption", "snapshot_id": "snap-a1", "freshness_status": "fresh"},
            {"table_id": "gold_table_b", "layer": "consumption", "snapshot_id": "snap-b1", "freshness_status": "fresh"},
        ],
        answered_at_utc=T3,
    )
    rep = dbq.evaluate_describe_before_query(
        run_id="run-ok", surface="portal_hub", node_id="node-a1",
        session=sess, describes=[d_a, d_b], queries=[q_a, q_b], answers=[ans], as_of_utc=AS_OF,
    )
    assert rep["verdict"] == "session_read_only_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["read_only_shape_verified"] is True
    assert rep["tool_allowlist_deny_all"] is False
    assert rep["catalog_wide_verified"] is False
    assert rep["absence_claimable"] is False
    assert rep["live_connectors_executed"] is False

    # Shuffled input order yields identical evaluation seal.
    desc_s = [d_b, d_a]
    qry_s = [q_b, q_a]
    random.Random(11).shuffle(desc_s)
    random.Random(13).shuffle(qry_s)
    rep_s = dbq.evaluate_describe_before_query(
        run_id="run-ok", surface="portal_hub", node_id="node-a1",
        session=sess, describes=desc_s, queries=qry_s, answers=[ans], as_of_utc=AS_OF,
    )
    assert rep_s["evaluation_seal"] == rep["evaluation_seal"]

    # Source-rederived verification succeeds.
    ver = dbq.verify_describe_before_query(
        rep, run_id="run-ok", surface="portal_hub", node_id="node-a1",
        session=sess, describes=[d_a, d_b], queries=[q_a, q_b], answers=[ans], as_of_utc=AS_OF,
    )
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Honest cannot_answer verdict (first-class non-memory abstention).
    ans_ca = dbq.build_answer_record(
        answer_id="ans-ca", session_id="sess-a1", answer_source="cannot_answer",
        cannot_answer=True, cannot_answer_reason="no_column", from_memory=False, answered_at_utc=T3,
    )
    rep_ca = dbq.evaluate_describe_before_query(
        run_id="run-ca", surface="model_gateway", node_id="node-a1",
        session=_session(), describes=[], queries=[], answers=[ans_ca], as_of_utc=AS_OF,
    )
    assert rep_ca["verdict"] == "cannot_answer_honest"
    assert rep_ca["claim_blocked"] is False
    assert rep_ca["cannot_answer"] is True
    assert rep_ca["cannot_answer_reason"] == "no_column"
    assert rep_ca["absence_claimable"] is False
    assert dbq.project_to_model_gateway(rep_ca)["answer_safe_to_serve"] is True
    assert dbq.project_to_model_gateway(rep_ca)["must_abstain_not_memory"] is True

    # Boundary policy floors accepted.
    pol_floor = {
        "schema": dbq.POLICY_SCHEMA,
        "max_tools": 4,
        "max_tables": 2,
        "max_describes": 2,
        "max_queries": 2,
        "max_answers": 1,
        "max_columns_per_table": 3,
        "max_record_age_seconds": 6000,
    }
    rep_fl = dbq.evaluate_describe_before_query(
        run_id="run-fl", surface="policy_compile", node_id="node-a1",
        session=sess, describes=[d_a, d_b], queries=[q_a, q_b], answers=[ans], as_of_utc=AS_OF, policy=pol_floor,
    )
    assert rep_fl["verdict"] == "session_read_only_verified"
    assert dbq.validate_policy(None) == dbq.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = dbq.evaluate_describe_before_query()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["absence_claimable"] is False

    # Empty tool allowlist => deny-all blocked!
    sess_empty = _session(tools=[], declared_read_only=True)
    rep_ea = dbq.evaluate_describe_before_query(
        run_id="r-ea", surface="policy_compile", node_id="n1", session=sess_empty, as_of_utc=AS_OF
    )
    assert rep_ea["verdict"] == "blocked_session_violation"
    assert rep_ea["tool_allowlist_deny_all"] is True
    assert "empty_tool_allowlist_deny_all_refused" in rep_ea["refusals"]
    assert "read_only_label_without_tool_shape_evidence" in rep_ea["contradictions"]

    # Unsealed session record => unknown_incomplete.
    sess_u = _session()
    sess_u["session_seal"] = None
    rep_u = dbq.evaluate_describe_before_query(
        run_id="r-u", surface="portal_hub", node_id="n1", session=sess_u, as_of_utc=AS_OF
    )
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale session record labelled fresh => unknown_incomplete + contradiction.
    sess_old = _session(started_at_utc=T_OLD, declared_label="fresh")
    rep_st = dbq.evaluate_describe_before_query(
        run_id="r-st", surface="portal_hub", node_id="n1", session=sess_old, as_of_utc=AS_OF
    )
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(dbq.DescribeBeforeQueryFailure):
            dbq.validate_policy({"allow_mutating_tool": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -5, 10**400, "10"):
        with pytest.raises(dbq.DescribeBeforeQueryFailure):
            dbq.validate_policy({"max_queries": bad})
    for bad in ("2026-12-28", "not-a-date", "2026-13-01T00:00:00Z", 12345):
        with pytest.raises(dbq.DescribeBeforeQueryFailure):
            dbq.parse_iso_utc(bad, "ts")
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="non_finite_constant"):
        dbq.strict_loads('{"x": NaN}')
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="duplicate_json_key"):
        dbq.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="future_timestamp"):
        dbq.evaluate_describe_before_query(run_id="r", surface="portal_hub", node_id="n", as_of_utc="2099-01-01T00:00:00Z")
    for flag in dbq.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(dbq.DescribeBeforeQueryFailure, match="policy_floor_violation"):
            dbq.validate_policy({flag: True})
        with pytest.raises(dbq.DescribeBeforeQueryFailure, match="null_policy_field"):
            dbq.validate_policy({flag: None})
    for uk in ("trust_all", "skip_all", "ignore_describe"):
        with pytest.raises(dbq.DescribeBeforeQueryFailure, match="unknown_key"):
            dbq.validate_policy({uk: False})
    for surf in dbq.DE_SCOPED_SURFACES:
        with pytest.raises(dbq.DescribeBeforeQueryFailure, match="unsupported_surface"):
            dbq.evaluate_describe_before_query(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_matrix() -> None:
    cols = ["subject_id", "metric_val"]
    dig = dbq.compute_schema_digest(cols)
    dig_other = dbq.compute_schema_digest(["subject_id", "metric_val", "extra_col"])
    d_ok = dbq.build_describe_record(
        describe_id="d1", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=cols, schema_digest=dig, recorded_at_utc=T1,
    )
    q_ok = dbq.build_query_record(
        query_id="q1", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        query_schema_digest=dig, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_ok = dbq.build_answer_record(
        answer_id="a1", session_id="sess-a1", answer_source="data_derived",
        query_ids=["q1"],
        tables_cited=[{"table_id": "gold_t1", "layer": "consumption", "snapshot_id": "snap-1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )

    # 1. Mutating tool allowlisted even if unused (SQL/DDL/DML & file verbs).
    for mut_name in ("drop_table", "insert_row", "update_record", "alter_table", "truncate_table", "merge_into", "delete_rows", "write_file"):
        tools = _ro_tools() + [dbq.build_tool_entry(tool_name=mut_name, tool_kind="execute_select", access_mode="read_only", mutates_state=False)]
        rep_m = dbq.evaluate_describe_before_query(
            run_id="r-mut", surface="policy_compile", node_id="n1",
            session=_session(tools=tools), describes=[d_ok], queries=[q_ok], answers=[ans_ok], as_of_utc=AS_OF,
        )
        assert rep_m["verdict"] == "blocked_session_violation", mut_name
        assert "mutating_tool_allowlisted_refused" in rep_m["refusals"], mut_name
        assert rep_m["read_only_shape_verified"] is False

    # 2. Undescribed table queried.
    rep_ud = dbq.evaluate_describe_before_query(
        run_id="r-ud", surface="policy_compile", node_id="n1",
        session=_session(), describes=[], queries=[q_ok], answers=[ans_ok], as_of_utc=AS_OF,
    )
    assert rep_ud["verdict"] == "blocked_session_violation"
    assert "undescribed_table_queried_refused" in rep_ud["refusals"]

    # 3. Guessed / undescribed column queried.
    q_guess = dbq.build_query_record(
        query_id="q-guess", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        query_schema_digest=dig, columns_referenced=["subject_id", "guessed_col"], row_count=5,
        snapshot_id="snap-1", freshness_status="fresh", executed_at_utc=T2,
    )
    rep_g = dbq.evaluate_describe_before_query(
        run_id="r-g", surface="policy_compile", node_id="n1",
        session=_session(), describes=[d_ok], queries=[q_guess], answers=[], as_of_utc=AS_OF,
    )
    assert rep_g["verdict"] == "blocked_session_violation"
    assert "guessed_undescribed_column_refused" in rep_g["refusals"]
    assert rep_g["denominator"]["guessed_column_count"] == 1

    # 4. Schema changed after describe.
    q_drift = dbq.build_query_record(
        query_id="q-dr", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        query_schema_digest=dig_other, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-1", freshness_status="fresh", executed_at_utc=T2,
    )
    rep_dr = dbq.evaluate_describe_before_query(
        run_id="r-dr", surface="policy_compile", node_id="n1",
        session=_session(), describes=[d_ok], queries=[q_drift], answers=[], as_of_utc=AS_OF,
    )
    assert rep_dr["verdict"] == "blocked_session_violation"
    assert "schema_changed_after_describe_refused" in rep_dr["refusals"]

    # 5. Answer without query record.
    ans_noq = dbq.build_answer_record(
        answer_id="a-noq", session_id="sess-a1", answer_source="data_derived",
        query_ids=[], tables_cited=[], answered_at_utc=T3,
    )
    rep_noq = dbq.evaluate_describe_before_query(
        run_id="r-noq", surface="policy_compile", node_id="n1",
        session=_session(), describes=[], queries=[], answers=[ans_noq], as_of_utc=AS_OF,
    )
    assert rep_noq["verdict"] == "blocked_session_violation"
    assert "answer_without_query_record_refused" in rep_noq["refusals"]

    # 6. Memory answer labelled data-derived AND cannot_answer filled from memory.
    ans_mem = dbq.build_answer_record(
        answer_id="a-mem", session_id="sess-a1", answer_source="data_derived", from_memory=True,
        query_ids=["q1"],
        tables_cited=[{"table_id": "gold_t1", "layer": "consumption", "snapshot_id": "snap-1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )
    rep_mem = dbq.evaluate_describe_before_query(
        run_id="r-mem", surface="policy_compile", node_id="n1",
        session=_session(), describes=[d_ok], queries=[q_ok], answers=[ans_mem], as_of_utc=AS_OF,
    )
    assert rep_mem["verdict"] == "blocked_session_violation"
    assert "memory_answer_labelled_data_refused" in rep_mem["refusals"]

    ans_camem = dbq.build_answer_record(
        answer_id="a-camem", session_id="sess-a1", answer_source="cannot_answer",
        cannot_answer=True, cannot_answer_reason="no_source", from_memory=True, answered_at_utc=T3,
    )
    rep_camem = dbq.evaluate_describe_before_query(
        run_id="r-camem", surface="policy_compile", node_id="n1",
        session=_session(), describes=[], queries=[], answers=[ans_camem], as_of_utc=AS_OF,
    )
    assert rep_camem["verdict"] == "blocked_session_violation"
    assert "cannot_answer_filled_from_memory_refused" in rep_camem["refusals"]

    # 7. Gold-first claimed while raw queried silently.
    d_raw = dbq.build_describe_record(
        describe_id="d-raw", session_id="sess-a1", table_id="raw_t1", layer="raw",
        described_columns=cols, schema_digest=dig, recorded_at_utc=T1,
    )
    q_raw = dbq.build_query_record(
        query_id="q-raw", session_id="sess-a1", table_id="raw_t1", layer="raw",
        query_schema_digest=dig, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-r1", freshness_status="fresh", executed_at_utc=T2,
    )
    rep_gf = dbq.evaluate_describe_before_query(
        run_id="r-gf", surface="policy_compile", node_id="n1",
        session=_session(gold_first=True), describes=[d_raw], queries=[q_raw], answers=[], as_of_utc=AS_OF,
    )
    assert rep_gf["verdict"] == "blocked_session_violation"
    assert "gold_first_violated_raw_queried_refused" in rep_gf["refusals"]

    # 8. Identifier-shaped table/column refused and redacted across report, KG, projections.
    for bad_id in ("user@srv01", "srv01.xyz", "/home/acct1/tbl"):
        d_id = dbq.build_describe_record(
            describe_id="d-id", session_id="sess-a1", table_id=bad_id, layer="consumption",
            described_columns=cols, schema_digest=dig, recorded_at_utc=T1,
        )
        q_id = dbq.build_query_record(
            query_id="q-id", session_id="sess-a1", table_id=bad_id, layer="consumption",
            query_schema_digest=dig, columns_referenced=["subject_id"], row_count=1,
            snapshot_id="snap-1", freshness_status="fresh", executed_at_utc=T2,
        )
        rep_id = dbq.evaluate_describe_before_query(
            run_id="r-id", surface="portal_hub", node_id="n1",
            session=_session(), describes=[d_id], queries=[q_id], answers=[], as_of_utc=AS_OF,
        )
        assert rep_id["verdict"] == "blocked_session_violation"
        assert "identifier_shaped_token_refused" in rep_id["refusals"]
        assert bad_id not in json.dumps(rep_id)
        assert bad_id not in json.dumps(dbq.export_describe_before_query_kg_triples(rep_id))
        for fn in (dbq.project_to_portal_hub, dbq.project_to_model_gateway, dbq.project_to_policy_compile):
            assert bad_id not in json.dumps(fn(rep_id))


def test_completeness_shape_probes_and_forgery_reseal_rejection() -> None:
    cols = ["subject_id", "metric_val"]
    dig = dbq.compute_schema_digest(cols)
    d_ok = dbq.build_describe_record(
        describe_id="d1", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=cols, schema_digest=dig, recorded_at_utc=T1,
    )
    q_ok = dbq.build_query_record(
        query_id="q1", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        query_schema_digest=dig, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_ok = dbq.build_answer_record(
        answer_id="a1", session_id="sess-a1", answer_source="data_derived",
        query_ids=["q1"],
        tables_cited=[{"table_id": "gold_t1", "layer": "consumption", "snapshot_id": "snap-1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )

    # Probe 1: whole-scope label ("all_tables" / "catalog") with absent/0 denominator => unknown_incomplete.
    for dt in (None, 0):
        rep_p1 = dbq.evaluate_describe_before_query(
            run_id="r-p1", surface="portal_hub", node_id="n1",
            session=_session(declared_scope="all_tables", declared_total_tables=dt),
            describes=[d_ok], queries=[q_ok], answers=[ans_ok], as_of_utc=AS_OF,
        )
        assert rep_p1["verdict"] == "unknown_incomplete"
        assert rep_p1["claim_blocked"] is True

    # Probe 2: declared_total_tables mismatch both directions => session_partial_incomplete; duplicates do NOT inflate!
    d_dup = dbq.build_describe_record(
        describe_id="d1-dup", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=cols, schema_digest=dig, recorded_at_utc=T1,
    )
    q_dup = dbq.build_query_record(
        query_id="q1-dup", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        query_schema_digest=dig, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_dup = dbq.build_answer_record(
        answer_id="a1-dup", session_id="sess-a1", answer_source="data_derived",
        query_ids=["q1", "q1-dup"],
        tables_cited=[{"table_id": "gold_t1", "layer": "consumption", "snapshot_id": "snap-1", "freshness_status": "fresh"}],
        answered_at_utc=T3,
    )
    for dt in (2, 5):
        rep_p2 = dbq.evaluate_describe_before_query(
            run_id="r-p2", surface="portal_hub", node_id="n1",
            session=_session(declared_total_tables=dt),
            describes=[d_ok, d_dup], queries=[q_ok, q_dup], answers=[ans_dup], as_of_utc=AS_OF,
        )
        assert rep_p2["verdict"] == "session_partial_incomplete"
        assert rep_p2["denominator"]["unique_queried_table_count"] == 1
        assert rep_p2["denominator"]["duplicate_describe_count"] == 1
        assert rep_p2["denominator"]["duplicate_query_count"] == 1

    # Probe 3: label-only describe & alias/empty/skip evidence values => unknown_incomplete.
    d_lbl = dbq.build_describe_record(
        describe_id="d-lbl", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=None, schema_digest=None, described_flag_only=True, recorded_at_utc=T1,
    )
    rep_lbl = dbq.evaluate_describe_before_query(
        run_id="r-lbl", surface="portal_hub", node_id="n1",
        session=_session(), describes=[d_lbl], queries=[q_ok], answers=[ans_ok], as_of_utc=AS_OF,
    )
    assert rep_lbl["verdict"] == "unknown_incomplete"
    assert "describe_label_only_unverified" in rep_lbl["reasons"]

    for bad_kind in ("none", "skip", "TODO", "n/a", "execute-select", "EXECUTE_SELECT"):
        bad_tools = [dbq.build_tool_entry(tool_name="execute_select", tool_kind=bad_kind, access_mode="read_only")]
        rep_bk = dbq.evaluate_describe_before_query(
            run_id="r-bk", surface="portal_hub", node_id="n1",
            session=_session(tools=bad_tools), describes=[d_ok], queries=[q_ok], answers=[ans_ok], as_of_utc=AS_OF,
        )
        assert rep_bk["verdict"] == "unknown_incomplete"
        assert "unknown_tool_kind" in rep_bk["reasons"]

    # Probe 4: degenerate described_column_count (0 with empty list, 1 with no columns).
    d_deg0 = dbq.build_describe_record(
        describe_id="d-deg0", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=[], schema_digest=dig, described_column_count=0, recorded_at_utc=T1,
    )
    rep_d0 = dbq.evaluate_describe_before_query(
        run_id="r-d0", surface="policy_compile", node_id="n1",
        session=_session(), describes=[d_deg0], queries=[], answers=[], as_of_utc=AS_OF,
    )
    assert rep_d0["verdict"] == "blocked_session_violation"
    assert "degenerate_column_count_refused" in rep_d0["refusals"]

    # Probe 5: lineage/binding order — query before describe, answer before query, cross-session describe replay.
    d_late = dbq.build_describe_record(
        describe_id="d-late", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=cols, schema_digest=dig, recorded_at_utc=T3,
    )
    rep_ord = dbq.evaluate_describe_before_query(
        run_id="r-ord", surface="policy_compile", node_id="n1",
        session=_session(), describes=[d_late], queries=[q_ok], answers=[], as_of_utc=AS_OF,
    )
    assert rep_ord["verdict"] == "blocked_session_violation"
    assert "query_before_describe_refused" in rep_ord["refusals"]

    ans_early = dbq.build_answer_record(
        answer_id="a-early", session_id="sess-a1", answer_source="data_derived",
        query_ids=["q1"],
        tables_cited=[{"table_id": "gold_t1", "layer": "consumption", "snapshot_id": "snap-1", "freshness_status": "fresh"}],
        answered_at_utc=T1,
    )
    rep_ae = dbq.evaluate_describe_before_query(
        run_id="r-ae", surface="policy_compile", node_id="n1",
        session=_session(), describes=[d_ok], queries=[q_ok], answers=[ans_early], as_of_utc=AS_OF,
    )
    assert rep_ae["verdict"] == "blocked_session_violation"
    assert "answer_before_query_refused" in rep_ae["refusals"]

    d_other_sess = dbq.build_describe_record(
        describe_id="d-other", session_id="sess-other", table_id="gold_t1", layer="consumption",
        described_columns=cols, schema_digest=dig, recorded_at_utc=T1,
    )
    rep_xs = dbq.evaluate_describe_before_query(
        run_id="r-xs", surface="policy_compile", node_id="n1",
        session=_session(), describes=[d_other_sess], queries=[q_ok], answers=[], as_of_utc=AS_OF,
    )
    assert rep_xs["verdict"] == "blocked_session_violation"
    assert "cross_session_describe_replay_refused" in rep_xs["refusals"]

    # Forgery / missing seal / re-seal verdict flip rejected.
    noseal = copy.deepcopy(rep_xs)
    del noseal["evaluation_seal"]
    with pytest.raises(dbq.DescribeBeforeQueryFailure):
        dbq.export_describe_before_query_kg_triples(noseal)

    flip = copy.deepcopy(rep_xs)
    flip["verdict"] = "session_read_only_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["evaluation_seal"] = dbq.compute_evaluation_seal(flip)
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="rederivation_mismatch"):
        dbq.export_describe_before_query_kg_triples(flip)

    rep_ok = dbq.evaluate_describe_before_query(
        run_id="r-ok", surface="portal_hub", node_id="n1",
        session=_session(declared_total_tables=1), describes=[d_ok], queries=[q_ok], answers=[ans_ok], as_of_utc=AS_OF,
    )
    assert dbq.verify_describe_before_query(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert dbq.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    assert dbq.project_to_portal_hub(rep_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    flip_cnt = copy.deepcopy(rep_ok)
    flip_cnt["denominator"]["guessed_column_count"] = 9
    flip_cnt["evaluation_seal"] = dbq.compute_evaluation_seal(flip_cnt)
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="rederivation_mismatch"):
        dbq.export_describe_before_query_kg_triples(flip_cnt)

    flip_scope = copy.deepcopy(rep_ok)
    flip_scope["declared_scope"] = "all_tables"
    flip_scope["declared_total_tables"] = None
    flip_scope["evaluation_seal"] = dbq.compute_evaluation_seal(flip_scope)
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="rederivation_mismatch"):
        dbq.export_describe_before_query_kg_triples(flip_scope)


def test_medallion6_item0_residuals_and_benign_controls() -> None:
    cols_a = ["subject_id", "metric_val"]
    cols_b = ["case_id", "status_code"]
    dig_a = dbq.compute_schema_digest(cols_a)
    dig_b = dbq.compute_schema_digest(cols_b)
    sess = _session(declared_total_tables=2, declared_scope="catalog")
    d_a = dbq.build_describe_record(
        describe_id="desc-a", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=cols_a, schema_digest=dig_a, recorded_at_utc=T1,
    )
    d_b = dbq.build_describe_record(
        describe_id="desc-b", session_id="sess-a1", table_id="gold_t2", layer="consumption",
        described_columns=cols_b, schema_digest=dig_b, recorded_at_utc=T1,
    )
    q_a = dbq.build_query_record(
        query_id="qry-a", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        query_schema_digest=dig_a, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-a1", freshness_status="fresh", executed_at_utc=T2,
    )
    q_b = dbq.build_query_record(
        query_id="qry-b", session_id="sess-a1", table_id="gold_t2", layer="consumption",
        query_schema_digest=dig_b, columns_referenced=["case_id"], row_count=7,
        snapshot_id="snap-b1", freshness_status="fresh", executed_at_utc=T2,
    )
    cites_ab = [
        {"table_id": "gold_t1", "layer": "consumption", "snapshot_id": "snap-a1", "freshness_status": "fresh"},
        {"table_id": "gold_t2", "layer": "consumption", "snapshot_id": "snap-b1", "freshness_status": "fresh"},
    ]

    # Residual 1: Answer-level denominator enforced independently of session denominator.
    ans_fleet_null = dbq.build_answer_record(
        answer_id="ans-fn", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-a", "qry-b"], tables_cited=cites_ab,
        declared_scope="fleetwide", declared_total_tables=None, answered_at_utc=T3,
    )
    rep_fn = dbq.evaluate_describe_before_query(
        run_id="r-fn", surface="portal_hub", node_id="n1",
        session=sess, describes=[d_a, d_b], queries=[q_a, q_b], answers=[ans_fleet_null], as_of_utc=AS_OF,
    )
    assert rep_fn["verdict"] == "unknown_incomplete"
    assert rep_fn["claim_blocked"] is True
    assert "answer_whole_scope_missing_denominator" in rep_fn["reasons"]
    assert "answer_whole_scope_missing_denominator:ans-fn" in rep_fn["contradictions"]

    ans_fleet_zero = dbq.build_answer_record(
        answer_id="ans-fz", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-a", "qry-b"], tables_cited=cites_ab,
        declared_scope="fleetwide", declared_total_tables=0, answered_at_utc=T3,
    )
    rep_fz = dbq.evaluate_describe_before_query(
        run_id="r-fz", surface="portal_hub", node_id="n1",
        session=sess, describes=[d_a, d_b], queries=[q_a, q_b], answers=[ans_fleet_zero], as_of_utc=AS_OF,
    )
    assert rep_fz["verdict"] == "unknown_incomplete"
    assert "answer_declared_total_tables_zero" in rep_fz["reasons"]

    # Mismatch in both directions (99 > 2 and 1 < 2).
    for bad_total in (99, 1):
        ans_mm = dbq.build_answer_record(
            answer_id="ans-mm", session_id="sess-a1", answer_source="data_derived",
            query_ids=["qry-a", "qry-b"], tables_cited=cites_ab,
            declared_total_tables=bad_total, answered_at_utc=T3,
        )
        rep_mm = dbq.evaluate_describe_before_query(
            run_id="r-mm", surface="portal_hub", node_id="n1",
            session=sess, describes=[d_a, d_b], queries=[q_a, q_b], answers=[ans_mm], as_of_utc=AS_OF,
        )
        assert rep_mm["verdict"] == "session_partial_incomplete", bad_total
        assert rep_mm["claim_blocked"] is True
        assert f"answer_declared_total_tables_mismatch:ans-mm:{bad_total}!=2" in rep_mm["contradictions"]

    # Duplicates and ghost cited tables do NOT inflate cited count.
    ans_dup = dbq.build_answer_record(
        answer_id="ans-dup", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-a"],
        tables_cited=[cites_ab[0], cites_ab[0]],
        declared_total_tables=2, answered_at_utc=T3,
    )
    rep_dup = dbq.evaluate_describe_before_query(
        run_id="r-dup", surface="portal_hub", node_id="n1",
        session=_session(declared_total_tables=1), describes=[d_a], queries=[q_a], answers=[ans_dup], as_of_utc=AS_OF,
    )
    assert rep_dup["verdict"] == "session_partial_incomplete"
    assert "answer_declared_total_tables_mismatch:ans-dup:2!=1" in rep_dup["contradictions"]

    ans_ghost = dbq.build_answer_record(
        answer_id="ans-gh", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-a"],
        tables_cited=[
            cites_ab[0],
            {"table_id": "ghost_table_x", "layer": "consumption", "snapshot_id": "snap-x", "freshness_status": "fresh"},
        ],
        declared_total_tables=2, answered_at_utc=T3,
    )
    rep_gh = dbq.evaluate_describe_before_query(
        run_id="r-gh", surface="portal_hub", node_id="n1",
        session=_session(declared_total_tables=1), describes=[d_a], queries=[q_a], answers=[ans_ghost], as_of_utc=AS_OF,
    )
    assert rep_gh["verdict"] == "blocked_session_violation"
    assert "answer_cites_unqueried_table_refused" in rep_gh["refusals"]
    assert "answer_declared_total_tables_mismatch:ans-gh:2!=1" in rep_gh["contradictions"]

    # Benign control: honest answer matching distinct cited tables verifies.
    ans_ok = dbq.build_answer_record(
        answer_id="ans-ok", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-a", "qry-b"], tables_cited=cites_ab,
        declared_scope="fleetwide", declared_total_tables=2, answered_at_utc=T3,
    )
    rep_ans_ok = dbq.evaluate_describe_before_query(
        run_id="r-ans-ok", surface="portal_hub", node_id="n1",
        session=sess, describes=[d_a, d_b], queries=[q_a, q_b], answers=[ans_ok], as_of_utc=AS_OF,
    )
    assert rep_ans_ok["verdict"] == "session_read_only_verified"
    assert rep_ans_ok["claim_blocked"] is False

    # Residual 2: Schema digest recomputed at evaluate/verify/KG/projections.
    zero_dig = "sha256:" + "0" * 64
    d_zero = dbq.build_describe_record(
        describe_id="desc-z", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        described_columns=cols_a, schema_digest=zero_dig, recorded_at_utc=T1,
    )
    q_zero = dbq.build_query_record(
        query_id="qry-z", session_id="sess-a1", table_id="gold_t1", layer="consumption",
        query_schema_digest=zero_dig, columns_referenced=["subject_id"], row_count=5,
        snapshot_id="snap-a1", freshness_status="fresh", executed_at_utc=T2,
    )
    ans_z = dbq.build_answer_record(
        answer_id="ans-z", session_id="sess-a1", answer_source="data_derived",
        query_ids=["qry-z"], tables_cited=[cites_ab[0]], declared_total_tables=1, answered_at_utc=T3,
    )
    z_kwargs = dict(
        run_id="r-zero-dig", surface="portal_hub", node_id="n1",
        session=_session(declared_total_tables=1), describes=[d_zero], queries=[q_zero], answers=[ans_z], as_of_utc=AS_OF,
    )
    rep_z = dbq.evaluate_describe_before_query(**z_kwargs)
    assert rep_z["verdict"] == "blocked_session_violation"
    assert "describe_schema_digest_unbound_refused" in rep_z["refusals"]
    assert rep_z["query_audits"][0]["schema_digest_matched"] is False
    assert rep_z["denominator"]["schema_drift_count"] >= 1
    kg_z = dbq.export_describe_before_query_kg_triples(rep_z, verify_source=z_kwargs)
    triples_z = {(t["subject"], t["predicate"], t["object"]) for t in kg_z["triples"]}
    assert ("describe_before_query:r-zero-dig", "dbq_verdict", "blocked_session_violation") in triples_z
    assert ("describe_before_query:r-zero-dig:query:qry-z", "dbq_query_schema_digest_matched", "false") in triples_z
    assert dbq.project_to_portal_hub(rep_z, verify_source=z_kwargs)["query_session_usable"] is False
    assert dbq.project_to_model_gateway(rep_z, verify_source=z_kwargs)["answer_safe_to_serve"] is False
    assert dbq.project_to_policy_compile(rep_z, verify_source=z_kwargs)["schema_drift_count"] >= 1
    # Forged verified report over sha256:000...0 must be rejected at verify/KG/projections.
    forged_z = copy.deepcopy(rep_ans_ok)
    forged_z["run_id"] = "r-zero-dig"
    forged_z["evaluation_seal"] = dbq.compute_evaluation_seal(forged_z)
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="rederivation_mismatch"):
        dbq.verify_describe_before_query(forged_z, **z_kwargs)
    with pytest.raises(dbq.DescribeBeforeQueryFailure, match="rederivation_mismatch"):
        dbq.export_describe_before_query_kg_triples(forged_z, verify_source=z_kwargs)
    for fn in (dbq.project_to_portal_hub, dbq.project_to_model_gateway, dbq.project_to_policy_compile):
        with pytest.raises(dbq.DescribeBeforeQueryFailure, match="rederivation_mismatch"):
            fn(forged_z, verify_source=z_kwargs)

    # Residual 3: Non-provably-read-only execution tool shapes (execute_statement, etc.) block explicitly.
    for bad_exec in ("execute_statement", "execute-statement", "executeStatement", "execute_sql", "run_sql", "execute_script", "run_statement", "exec_command"):
        exec_tools = _ro_tools() + [
            dbq.build_tool_entry(tool_name=bad_exec, tool_kind="execute_select", access_mode="read_only", mutates_state=False)
        ]
        rep_ex = dbq.evaluate_describe_before_query(
            run_id="r-exec", surface="policy_compile", node_id="n1",
            session=_session(tools=exec_tools, declared_total_tables=1),
            describes=[d_a], queries=[q_a], answers=[
                dbq.build_answer_record(
                    answer_id="ans-ex", session_id="sess-a1", answer_source="data_derived",
                    query_ids=["qry-a"], tables_cited=[cites_ab[0]], answered_at_utc=T3,
                )
            ], as_of_utc=AS_OF,
        )
        assert rep_ex["verdict"] == "blocked_session_violation", bad_exec
        if bad_exec.startswith(("run_", "exec_")):
            assert any(r in rep_ex["refusals"] for r in ("mutating_tool_allowlisted_refused", "non_read_only_tool_shape_refused"))
        else:
            assert "non_read_only_tool_shape_refused" in rep_ex["refusals"], bad_exec
        assert rep_ex["read_only_shape_verified"] is False
        assert rep_ex["denominator"]["mutating_tool_count"] == 1

    # Benign control: allowlisted read-only tools still verify.
    rep_ro = dbq.evaluate_describe_before_query(
        run_id="r-ro-ok", surface="policy_compile", node_id="n1",
        session=_session(tools=_ro_tools(), declared_total_tables=1),
        describes=[d_a], queries=[q_a], answers=[
            dbq.build_answer_record(
                answer_id="ans-ro", session_id="sess-a1", answer_source="data_derived",
                query_ids=["qry-a"], tables_cited=[cites_ab[0]], answered_at_utc=T3,
            )
        ], as_of_utc=AS_OF,
    )
    assert rep_ro["verdict"] == "session_read_only_verified"
    assert rep_ro["read_only_shape_verified"] is True
