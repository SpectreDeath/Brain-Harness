"""Synthetic generic-label fixture generator for Pylibs #6 tabular schema quarantine."""

from __future__ import annotations

import json
from typing import Any

from _compose import tabular_quarantine as tq

AS_OF_UTC = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"


def make_tabular_quarantine_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete_valid, partial_quarantined, partial_unparseable, schema-version bump, empty, and subset-as-fleet cases."""
    pol = tq.validate_policy(None)
    s_v1 = tq.build_table_schema(
        schema_id="tbl-case-records",
        schema_version=1,
        primary_key=["subject_id"],
        columns={
            "subject_id": {"type": "id", "required": True, "nullable": False},
            "score": {"type": "int", "required": True, "nullable": False, "min_value": 0, "max_value": 100},
            "active": {"type": "bool", "required": True, "nullable": False},
            "note": {"type": "str", "required": False, "nullable": True, "allow_empty_string": False},
            "recorded_at": {"type": "iso_utc", "required": True, "nullable": False},
        },
    )
    s_v2_tight = tq.build_table_schema(
        schema_id="tbl-case-records",
        schema_version=2,
        primary_key=["subject_id"],
        columns={
            "subject_id": {"type": "id", "required": True, "nullable": False},
            "score": {"type": "int", "required": True, "nullable": False, "min_value": 50, "max_value": 100},
            "active": {"type": "bool", "required": True, "nullable": False},
            "note": {"type": "str", "required": False, "nullable": True, "allow_empty_string": False},
            "recorded_at": {"type": "iso_utc", "required": True, "nullable": False},
        },
    )

    csv_valid = (
        "subject_id,score,active,note,recorded_at\n"
        f"Subject-1,85,true,ok,{T1}\n"
        f"Subject-2,60,false,edge,{T1}\n"
    )
    jsonl_quar = "\n".join(
        [
            json.dumps({"subject_id": "Subject-1", "score": 70, "active": True, "recorded_at": T1}),
            json.dumps({"subject_id": "Subject-2", "score": 50, "active": "false", "note": "Case-A-redacted", "recorded_at": T1}),
            json.dumps({"subject_id": "Subject-3", "score": None, "active": False, "note": "", "recorded_at": T1}),
        ]
    )
    csv_unp = (
        "subject_id,score,active,note,recorded_at\n"
        f"Subject-1,75,true,ok,{T1}\n"
        f"Subject-1,80,true,dup,{T1}\n"
        "Subject-2,bad-arity-row\n"
    )
    jsonl_v1 = json.dumps({"subject_id": "Subject-1", "score": 80, "active": True, "recorded_at": T1})
    prior_eval_v1 = tq.evaluate_tabular_quarantine(
        run_id="run-prior-v1",
        surface="knowledge_image",
        format_kind="jsonl",
        raw_text=jsonl_v1,
        table_schema=s_v1,
        captured_at_utc=T1,
        as_of_utc=AS_OF_UTC,
        policy=pol,
    )

    return {
        "schema": "gov_core.tabular_quarantine_manifest/1",
        "case_id": "Case-TabularQuarantine-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for tabular schema quarantine with row-level evidence digests (Pylibs #6).",
        "cases": [
            {
                "run_id": "run-a-complete-valid-csv",
                "surface": "corpus_ingest",
                "format_kind": "csv",
                "raw_text": csv_valid,
                "table_schema": s_v1,
                "captured_at_utc": T1,
                "policy": pol,
            },
            {
                "run_id": "run-b-partial-quarantined-jsonl",
                "surface": "budget_ledger",
                "format_kind": "jsonl",
                "raw_text": jsonl_quar,
                "table_schema": s_v1,
                "captured_at_utc": T1,
                "policy": pol,
                "declared_label": "clean",
            },
            {
                "run_id": "run-c-partial-unparseable-csv",
                "surface": "corpus_ingest",
                "format_kind": "csv",
                "raw_text": csv_unp,
                "table_schema": s_v1,
                "captured_at_utc": T1,
                "policy": pol,
            },
            {
                "run_id": "run-d-schema-version-bump-preserved",
                "surface": "knowledge_image",
                "format_kind": "jsonl",
                "raw_text": jsonl_v1,
                "table_schema": s_v2_tight,
                "prior_schema": s_v1,
                "prior_evaluation": prior_eval_v1,
                "captured_at_utc": T1,
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-empty-dataset",
                "surface": "knowledge_image",
                "format_kind": "csv",
                "raw_text": "",
                "table_schema": s_v1,
                "captured_at_utc": T1,
                "policy": pol,
            },
            {
                "run_id": "run-f-blocked-subset-as-fleet",
                "surface": "budget_ledger",
                "format_kind": "jsonl",
                "raw_text": jsonl_v1,
                "table_schema": s_v1,
                "captured_at_utc": T1,
                "policy": pol,
                "declared_label": "clean",
                "declared_scope": "fleet",
            },
        ],
    }
