"""Core unit tests & full negative-test matrix for Pylibs #6 tabular schema quarantine."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import tabular_quarantine as tq  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
STALE_T = "2026-12-20T00:00:00Z"
FUTURE_T = "2026-12-28T12:00:00Z"


def _sample_schema(*, version: int = 1, allow_extra: bool = False, min_score: int = 0) -> dict:
    return tq.build_table_schema(
        schema_id="tbl-subject-eval",
        schema_version=version,
        primary_key=["subject_id"],
        allow_extra_columns=allow_extra,
        columns={
            "subject_id": {"type": "id", "required": True, "nullable": False},
            "score": {"type": "int", "required": True, "nullable": False, "min_value": min_score, "max_value": 100},
            "passed": {"type": "bool", "required": True, "nullable": False},
            "ratio": {"type": "float", "required": False, "nullable": True, "min_value": 0.0, "max_value": 1.0},
            "note": {"type": "str", "required": False, "nullable": True, "allow_empty_string": False},
            "recorded_at": {"type": "iso_utc", "required": True, "nullable": False},
        },
    )


def test_benign_complete_valid_csv_and_jsonl_plus_boundary_floors() -> None:
    schema = _sample_schema()
    csv_text = (
        "subject_id,score,passed,ratio,note,recorded_at\n"
        f"Subject-1,80,true,0.8,ok,{T1}\n"
        f"Subject-2,0,false,0.0,min-edge,{T1}\n"
    )
    r_csv = tq.evaluate_tabular_quarantine(
        run_id="r-csv-ok",
        surface="corpus_ingest",
        format_kind="csv",
        raw_text=csv_text,
        table_schema=schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )
    assert r_csv["verdict"] == "complete_valid"
    assert r_csv["complete"] is True
    assert r_csv["partial"] is False
    assert r_csv["claim_blocked"] is False
    assert r_csv["absence_claimable"] is False
    assert r_csv["valid_subset_is_whole"] is False
    assert r_csv["quarantined_values_exported"] is False
    assert r_csv["denominator"]["total_row_count"] == 2
    assert r_csv["denominator"]["valid_row_count"] == 2
    assert r_csv["denominator"]["coercion_flagged_row_count"] == 2  # CSV text parse flagged!
    assert tq.verify_tabular_quarantine(
        r_csv,
        run_id="r-csv-ok",
        surface="corpus_ingest",
        format_kind="csv",
        raw_text=csv_text,
        table_schema=schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )["verified"] is True

    # JSONL native types: zero coercion flags!
    rows = [
        {"subject_id": "Subject-1", "score": 80, "passed": True, "ratio": 0.8, "note": "ok", "recorded_at": T1},
        {"subject_id": "Subject-2", "score": 100, "passed": False, "ratio": None, "recorded_at": T1},
    ]
    jsonl_text = "\n".join(json.dumps(x) for x in rows)
    r_jl = tq.evaluate_tabular_quarantine(
        run_id="r-jl-ok",
        surface="knowledge_image",
        format_kind="jsonl",
        raw_text=jsonl_text,
        table_schema=schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )
    assert r_jl["verdict"] == "complete_valid"
    assert r_jl["denominator"]["coercion_flagged_row_count"] == 0
    assert r_jl["denominator"]["null_cell_count"] == 1
    assert r_jl["denominator"]["missing_cell_count"] == 1

    # Boundary floor test: max_record_age_seconds=60 accepted at exact 60s age!
    pol_floor = tq.validate_policy({"max_record_age_seconds": tq.MAX_RECORD_AGE_FLOOR, "max_rows": 2})
    r_bnd = tq.evaluate_tabular_quarantine(
        run_id="r-bnd",
        surface="budget_ledger",
        format_kind="jsonl",
        raw_text=jsonl_text,
        table_schema=schema,
        captured_at_utc="2026-12-27T11:59:00Z",
        as_of_utc=AS_OF,
        policy=pol_floor,
    )
    assert r_bnd["verdict"] == "complete_valid"


def test_missing_empty_null_and_type_coercion_matrix() -> None:
    # Missing everything -> incomplete, never clean!
    r_none = tq.evaluate_tabular_quarantine()
    assert r_none["verdict"] == "incomplete"
    assert r_none["complete"] is False
    assert r_none["absence_claimable"] is False

    schema = _sample_schema()
    # Empty CSV and empty JSONL -> unknown_empty_dataset!
    for fmt, txt in (("csv", ""), ("jsonl", "   \n")):
        r_emp = tq.evaluate_tabular_quarantine(
            run_id=f"r-emp-{fmt}",
            surface="corpus_ingest",
            format_kind=fmt,
            raw_text=txt,
            table_schema=schema,
            captured_at_utc=T1,
            as_of_utc=AS_OF,
        )
        assert r_emp["verdict"] == "unknown_empty_dataset"
        assert r_emp["complete"] is False
        assert r_emp["claim_blocked"] is True

    # JSONL coercion traps: string-bool "false", bool-as-int, float-as-int, string-number, null vs missing vs empty string, NaN!
    secret_canary = "SECRET_QUARANTINE_CANARY_99182"
    bad_rows = [
        {"subject_id": "S-1", "score": 50, "passed": True, "recorded_at": T1},  # valid
        {"subject_id": "S-2", "score": 50, "passed": "false", "note": secret_canary, "recorded_at": T1},  # string-bool trap!
        {"subject_id": "S-3", "score": True, "passed": False, "recorded_at": T1},  # bool-as-int!
        {"subject_id": "S-4", "score": 50.0, "passed": False, "recorded_at": T1},  # float-as-int!
        {"subject_id": "S-5", "score": "50", "passed": False, "recorded_at": T1},  # string number!
        {"subject_id": "S-6", "score": None, "passed": False, "note": "", "recorded_at": T1},  # null + empty string!
        {"subject_id": "S-7", "score": 50, "passed": False, "recorded_at": "not-a-timestamp"},  # bad timestamp!
        {"subject_id": "S-1", "score": 50, "passed": True, "recorded_at": T1},  # duplicate PK!
        {"subject_id": "S-9", "score": 50, "passed": True, "recorded_at": T1, "extra_col": secret_canary},  # unexpected col!
    ]
    jsonl_text = "\n".join(json.dumps(x) for x in bad_rows) + f'\n{{"subject_id":"S-10","score":NaN,"passed":true,"secret":"{secret_canary}"}}\n{{badjson:{secret_canary}'
    r_bad = tq.evaluate_tabular_quarantine(
        run_id="r-bad",
        surface="corpus_ingest",
        format_kind="jsonl",
        raw_text=jsonl_text,
        table_schema=schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
        declared_label="clean!",
    )
    assert r_bad["verdict"] == "partial_unparseable"
    assert r_bad["partial"] is True
    assert r_bad["complete"] is False
    assert r_bad["claim_blocked"] is True
    assert r_bad["label_contradicts_shape"] is True
    assert "favourable_label_clean_contradicts_partial_unparseable" in r_bad["contradictions"]
    d = r_bad["denominator"]
    assert d["total_row_count"] == 11
    assert d["valid_row_count"] == 1
    assert d["quarantined_row_count"] == 8
    assert d["unparseable_row_count"] == 2
    assert d["valid_row_count"] + d["quarantined_row_count"] + d["unparseable_row_count"] == d["total_row_count"]
    assert d["duplicate_row_count"] == 1
    assert d["null_cell_count"] == 1
    assert d["empty_string_cell_count"] == 1
    assert d["dropped_row_count"] == 0

    rules_seen = {v["rule"] for r in r_bad["row_audits"] for v in r["violations"]}
    for expected_rule in (
        "type_mismatch_string_bool",
        "type_mismatch_bool_as_int",
        "type_mismatch_float_as_int",
        "type_mismatch_string_number",
        "null_not_allowed",
        "empty_string_not_allowed",
        "invalid_timestamp",
        "duplicate_primary_key",
        "unexpected_column",
        "jsonl_non_finite_constant",
        "jsonl_malformed_json",
    ):
        assert expected_rule in rules_seen

    # Quarantined raw value & canary MUST NEVER leak into report, projections, or KG!
    kg = tq.export_tabular_quarantine_kg_triples(r_bad)
    p1 = tq.project_to_corpus_ingest(r_bad)
    p2 = tq.project_to_knowledge_image(r_bad)
    p3 = tq.project_to_budget_ledger(r_bad)
    for blob in (r_bad, kg, p1, p2, p3):
        assert secret_canary not in json.dumps(blob)

    # CSV wrong-arity, NaN literal, "null" literal, non-canonical bool/int, huge int!
    huge = str(10**400)
    csv_bad = (
        "subject_id,score,passed,ratio,note,recorded_at\n"
        f"S-1,10,true,0.5,ok,{T1}\n"
        f"S-2,{huge},false,0.5,ok,{T1}\n"
        f"S-3,null,YES,NaN,,{T1}\n"
        "S-4,only-two-cols\n"
    )
    r_cb = tq.evaluate_tabular_quarantine(
        run_id="r-cb",
        surface="budget_ledger",
        format_kind="csv",
        raw_text=csv_bad,
        table_schema=schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )
    assert r_cb["verdict"] == "partial_unparseable"
    assert r_cb["denominator"]["valid_row_count"] == 1
    assert r_cb["denominator"]["quarantined_row_count"] == 2
    assert r_cb["denominator"]["unparseable_row_count"] == 1
    cb_rules = {v["rule"] for r in r_cb["row_audits"] for v in r["violations"]}
    assert {"out_of_bounds_number", "string_null_literal", "non_canonical_bool_text", "non_finite_literal", "empty_string_not_allowed", "csv_column_count_mismatch"}.issubset(cb_rules)


def test_schema_versioning_weakening_and_no_retroactive_relabel() -> None:
    s_v1 = _sample_schema(version=1, min_score=50)
    jl = json.dumps({"subject_id": "S-1", "score": 60, "passed": True, "recorded_at": T1})
    r_v1 = tq.evaluate_tabular_quarantine(
        run_id="r-v1", surface="knowledge_image", format_kind="jsonl", raw_text=jl, table_schema=s_v1, captured_at_utc=T1, as_of_utc=AS_OF
    )
    assert r_v1["verdict"] == "complete_valid"

    # Modifying schema under SAME version raises!
    s_tampered = _sample_schema(version=1, min_score=0)
    with pytest.raises(tq.TabularQuarantineFailure, match="schema_version_conflict"):
        tq.evaluate_tabular_quarantine(
            run_id="r-v1-bad", surface="knowledge_image", format_kind="jsonl", raw_text=jl, table_schema=s_tampered, prior_schema=s_v1, captured_at_utc=T1, as_of_utc=AS_OF
        )

    # Downgrading schema version raises!
    s_v2 = _sample_schema(version=2, min_score=50)
    with pytest.raises(tq.TabularQuarantineFailure, match="schema_version_downgrade"):
        tq.evaluate_tabular_quarantine(
            run_id="r-down", surface="knowledge_image", format_kind="jsonl", raw_text=jl, table_schema=s_v1, prior_schema=s_v2, captured_at_utc=T1, as_of_utc=AS_OF
        )

    # Weakening rules across version bump blocks completion & preserves prior verdict without relabelling!
    s_v2_weak = _sample_schema(version=2, min_score=0)
    r_weak = tq.evaluate_tabular_quarantine(
        run_id="r-v2-weak",
        surface="knowledge_image",
        format_kind="jsonl",
        raw_text=jl,
        table_schema=s_v2_weak,
        prior_schema=s_v1,
        prior_evaluation=r_v1,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )
    assert r_weak["verdict"] == "incomplete"
    assert r_weak["schema_weakened_from_prior"] is True
    assert r_weak["schema_changed_from_prior"] is True
    assert r_weak["prior_verdict_preserved"] is True
    assert r_weak["prior_verdict_relabelled"] is False
    assert r_weak["prior_evaluation_seal"] == r_v1["evaluation_seal"]


def test_policy_flips_stale_future_scope_forgery_and_no_source_rejections() -> None:
    for bad_k in (
        "allow_drop_invalid_rows",
        "allow_silent_coercion",
        "allow_duplicate_rows",
        "allow_schema_weakening",
        "allow_quarantined_value_export",
        "allow_subset_as_whole",
        "skip_stale_check",
        "trust_label",
    ):
        with pytest.raises(tq.TabularQuarantineFailure, match="policy_floor_violation"):
            tq.validate_policy({bad_k: True})
        with pytest.raises(tq.TabularQuarantineFailure, match="type_error"):
            tq.validate_policy({bad_k: "false"})
    with pytest.raises(tq.TabularQuarantineFailure, match="unknown_policy_key"):
        tq.validate_policy({"ignore_invalid": True})
    with pytest.raises(tq.TabularQuarantineFailure, match="null_policy_field"):
        tq.validate_policy({"max_rows": None})
    with pytest.raises(tq.TabularQuarantineFailure, match="type_error"):
        tq.validate_policy({"max_rows": True})
    for bad_b in (0, -5, 10**400, 1.5):
        with pytest.raises(tq.TabularQuarantineFailure):
            tq.validate_policy({"max_rows": bad_b})
    with pytest.raises(tq.TabularQuarantineFailure, match="out_of_bounds"):
        tq.validate_policy({"max_record_age_seconds": 31_536_000})

    schema = _sample_schema()
    jl = json.dumps({"subject_id": "S-1", "score": 80, "passed": True, "recorded_at": T1})

    # Stale & future!
    assert tq.evaluate_tabular_quarantine(
        run_id="r-st", surface="corpus_ingest", format_kind="jsonl", raw_text=jl, table_schema=schema, captured_at_utc=STALE_T, as_of_utc=AS_OF
    )["verdict"] == "stale_record"
    with pytest.raises(tq.TabularQuarantineFailure, match="future_timestamp"):
        tq.evaluate_tabular_quarantine(
            run_id="r-fut", surface="corpus_ingest", format_kind="jsonl", raw_text=jl, table_schema=schema, captured_at_utc=FUTURE_T, as_of_utc=AS_OF
        )

    # Subset scope synonyms blocked!
    for sc in ("fleet", "global", "site-wide", "complete", "full", "universe"):
        r_sc = tq.evaluate_tabular_quarantine(
            run_id="r-sc", surface="corpus_ingest", format_kind="jsonl", raw_text=jl, table_schema=schema, captured_at_utc=T1, as_of_utc=AS_OF, declared_scope=sc
        )
        assert r_sc["verdict"] == "incomplete"
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]

    # Missing seal raises TabularQuarantineFailure (never raw KeyError)!
    with pytest.raises(tq.TabularQuarantineFailure, match="missing_report_fields"):
        tq.export_tabular_quarantine_kg_triples({"run_id": "x"})

    # No-source verify returns unknown/unverifiable, projections label seal-only!
    r_ok = tq.evaluate_tabular_quarantine(
        run_id="r-ok", surface="corpus_ingest", format_kind="jsonl", raw_text=jl, table_schema=schema, captured_at_utc=T1, as_of_utc=AS_OF
    )
    assert tq.verify_tabular_quarantine(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert tq.project_to_corpus_ingest(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert tq.project_to_knowledge_image(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert tq.project_to_budget_ledger(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"

    # Cross-surface replay rejected!
    with pytest.raises(tq.TabularQuarantineFailure, match="replay_mismatch"):
        tq.verify_tabular_quarantine(r_ok, surface="knowledge_image")

    # Re-sealed forgeries rejected across ALL no-source surfaces!
    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"valid_subset_is_whole": True}),
        lambda r: r.update({"quarantined_values_exported": True}),
        lambda r: r.update({"prior_verdict_relabelled": True}),
        lambda r: r.update({"surface": "live_polars_runtime"}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"limitations": None}),
        lambda r: r.update({"captured_at_utc": FUTURE_T}),
        lambda r: r["denominator"].update({"valid_row_count": 99}),
        lambda r: r["denominator"].update({"dropped_row_count": 1}),
        lambda r: r["row_audits"][0].update({"raw_value": "smuggled"}),
        lambda r: r["row_audits"][0].update({"status": "quarantined"}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = tq.compute_evaluation_seal(forged)
        for fn in (
            tq.verify_tabular_quarantine,
            tq.export_tabular_quarantine_kg_triples,
            tq.project_to_corpus_ingest,
            tq.project_to_knowledge_image,
            tq.project_to_budget_ledger,
        ):
            with pytest.raises(tq.TabularQuarantineFailure):
                fn(forged)

    # Duplicate rows without primary key still quarantined (never inflate valid count)!
    no_pk_schema = tq.build_table_schema(
        schema_id="tbl-nopk",
        schema_version=1,
        primary_key=(),
        columns={"label": {"type": "str", "required": True, "nullable": False}},
    )
    r_dup = tq.evaluate_tabular_quarantine(
        run_id="r-dup",
        surface="corpus_ingest",
        format_kind="jsonl",
        raw_text='{"label":"a"}\n{"label":"a"}\n{"label":"b"}\n',
        table_schema=no_pk_schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )
    assert r_dup["verdict"] == "partial_quarantined"
    assert r_dup["denominator"]["total_row_count"] == 3
    assert r_dup["denominator"]["valid_row_count"] == 2
    assert r_dup["denominator"]["quarantined_row_count"] == 1
    assert r_dup["denominator"]["duplicate_row_count"] == 1

    # Shuffled row order preserves verdict, denominator, and per-row digest/status multiset!
    r_shuf = tq.evaluate_tabular_quarantine(
        run_id="r-dup",
        surface="corpus_ingest",
        format_kind="jsonl",
        raw_text='{"label":"b"}\n{"label":"a"}\n{"label":"a"}\n',
        table_schema=no_pk_schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )
    assert r_shuf["verdict"] == r_dup["verdict"]
    assert r_shuf["denominator"] == r_dup["denominator"]
    assert sorted((r["row_digest"], r["status"]) for r in r_shuf["row_audits"]) == sorted(
        (r["row_digest"], r["status"]) for r in r_dup["row_audits"]
    )

    # Wrong-type timestamps/ids raise!
    with pytest.raises(tq.TabularQuarantineFailure, match="invalid_identifier"):
        tq.evaluate_tabular_quarantine(run_id=123, surface="corpus_ingest", format_kind="jsonl", raw_text=jl, table_schema=schema, captured_at_utc=T1, as_of_utc=AS_OF)  # type: ignore[arg-type]
    with pytest.raises(tq.TabularQuarantineFailure, match="invalid_timestamp"):
        tq.evaluate_tabular_quarantine(run_id="r-ts", surface="corpus_ingest", format_kind="jsonl", raw_text=jl, table_schema=schema, captured_at_utc=12345, as_of_utc=AS_OF)  # type: ignore[arg-type]

    # Inflated null_cell_count / dropped label contradiction on re-sealed report rejected!
    r_forged_null = copy.deepcopy(r_ok)
    r_forged_null["denominator"]["null_cell_count"] = 999
    r_forged_null["evaluation_seal"] = tq.compute_evaluation_seal(r_forged_null)
    with pytest.raises(tq.TabularQuarantineFailure, match="null_cell_count"):
        tq.export_tabular_quarantine_kg_triples(r_forged_null)

    r_lbl = tq.evaluate_tabular_quarantine(
        run_id="r-lbl", surface="corpus_ingest", format_kind="jsonl", raw_text="", table_schema=schema, captured_at_utc=T1, as_of_utc=AS_OF, declared_label="verified"
    )
    assert r_lbl["verdict"] == "unknown_empty_dataset"
    assert r_lbl["label_contradicts_shape"] is True
    r_drop_c = copy.deepcopy(r_lbl)
    r_drop_c["contradictions"] = []
    r_drop_c["label_contradicts_shape"] = False
    r_drop_c["evaluation_seal"] = tq.compute_evaluation_seal(r_drop_c)
    with pytest.raises(tq.TabularQuarantineFailure, match="dropped label contradiction"):
        tq.project_to_corpus_ingest(r_drop_c)

    # CARD parity across both copies!
    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.tabular_quarantine",
        "partial_quarantined",
        "unknown_empty_dataset",
        "live_polars_runtime",
        "live_dataframely_library",
        "live_parquet_streaming_engine",
        "live_sql_database_connector",
    ):
        assert marker in c_a


def test_item0_scope_token_normalization_and_future_as_of() -> None:
    """Permanent negative test (Pylibs #6 residual 1 & minor): token-normalized scope blocking & future as_of_utc rejection."""
    schema = _sample_schema()
    jl = json.dumps({"subject_id": "S-1", "score": 80, "passed": True, "recorded_at": T1})

    for sc in (
        "entire_dataset",
        "total",
        "full_dataset",
        "entire-dataset",
        "Full Dataset",
        "whole_view",
        "all-rows",
        "universe_view",
        "global_scope",
        "complete_view",
        "fleet_view",
        "site-wide",
    ):
        r = tq.evaluate_tabular_quarantine(
            run_id="r-item0-sc",
            surface="corpus_ingest",
            format_kind="jsonl",
            raw_text=jl,
            table_schema=schema,
            captured_at_utc=T1,
            as_of_utc=AS_OF,
            declared_scope=sc,
        )
        assert r["verdict"] == "incomplete", f"scope={sc!r} got {r['verdict']!r}"
        assert r["partial"] is True
        assert r["complete"] is False
        assert r["claim_blocked"] is True
        assert r["valid_subset_is_whole"] is False
        assert r["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r["contradictions"]
        kg = tq.export_tabular_quarantine_kg_triples(r)
        assert any(t["predicate"] == "tq_complete" and t["object"] == "false" for t in kg["triples"])
        assert any(t["predicate"] == "tq_claim_blocked" and t["object"] == "true" for t in kg["triples"])
        for proj_fn in (tq.project_to_corpus_ingest, tq.project_to_knowledge_image, tq.project_to_budget_ledger):
            proj = proj_fn(r)
            assert proj["complete"] is False
            assert proj["claim_blocked"] is True

        # Forged re-seal claiming complete_valid or dropping contradiction fails closed.
        forged = copy.deepcopy(r)
        forged.update({"verdict": "complete_valid", "partial": False, "complete": True, "claim_blocked": False, "contradictions": [], "label_contradicts_shape": False})
        forged["evaluation_seal"] = tq.compute_evaluation_seal(forged)
        for fn in (
            tq.verify_tabular_quarantine,
            tq.export_tabular_quarantine_kg_triples,
            tq.project_to_corpus_ingest,
            tq.project_to_knowledge_image,
            tq.project_to_budget_ledger,
        ):
            with pytest.raises(tq.TabularQuarantineFailure):
                fn(forged)

    # Exact-component matching must not false-positive on unrelated derivatives or honest subset scopes.
    for benign_sc in ("totality", "fulfillment", "subset_sample", "single_row_subset"):
        r_ok = tq.evaluate_tabular_quarantine(
            run_id="r-item0-ok",
            surface="corpus_ingest",
            format_kind="jsonl",
            raw_text=jl,
            table_schema=schema,
            captured_at_utc=T1,
            as_of_utc=AS_OF,
            declared_scope=benign_sc,
        )
        assert r_ok["verdict"] == "complete_valid", f"benign scope={benign_sc!r} falsely blocked"
        assert r_ok["claim_blocked"] is False

    # Future as_of_utc rejected at evaluation AND on re-sealed no-source verify/KG/projections.
    future_as_of = "2099-01-01T00:00:00Z"
    with pytest.raises(tq.TabularQuarantineFailure, match="future_timestamp"):
        tq.evaluate_tabular_quarantine(
            run_id="r-item0-fut",
            surface="corpus_ingest",
            format_kind="jsonl",
            raw_text=jl,
            table_schema=schema,
            captured_at_utc=T1,
            as_of_utc=future_as_of,
        )
    r_base = tq.evaluate_tabular_quarantine(
        run_id="r-item0-base",
        surface="corpus_ingest",
        format_kind="jsonl",
        raw_text=jl,
        table_schema=schema,
        captured_at_utc=T1,
        as_of_utc=AS_OF,
    )
    forged_fut = copy.deepcopy(r_base)
    forged_fut["as_of_utc"] = future_as_of
    forged_fut["evaluation_seal"] = tq.compute_evaluation_seal(forged_fut)
    for fn in (
        tq.verify_tabular_quarantine,
        tq.export_tabular_quarantine_kg_triples,
        tq.project_to_corpus_ingest,
        tq.project_to_knowledge_image,
        tq.project_to_budget_ledger,
    ):
        with pytest.raises(tq.TabularQuarantineFailure, match="future_timestamp"):
            fn(forged_fut)
