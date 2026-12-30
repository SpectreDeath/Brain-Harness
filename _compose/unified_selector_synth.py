"""Deterministic offline fixture synthesizer for Dasel #2 unified selector."""

from __future__ import annotations

from typing import Any

from . import unified_selector as us

MANIFEST_SCHEMA = "portal_core.us_manifest/1"
CASE_ID = "Case-UnifiedSelector-1"
AS_OF_UTC = "2026-12-30T00:00:00Z"
NODE_ID = "node-portal-hub-1"
T_1 = "2026-12-29T18:30:00Z"


def _base_case(
    query_id: str,
    *,
    selector_expr: str = "$.item.value",
    fmt_name: str = "json",
    src_text: str = '{"item": {"value": "alpha"}}',
    expected_digest: str | None = None,
    declared_label: str | None = None,
    claimed_label: str | None = None,
    claimed_bucket: str | None = None,
    zero_buckets_expected: bool = False,
    matched_paths: list[dict[str, Any]] | None = None,
    missing_records: list[dict[str, Any]] | None = None,
    null_records: list[dict[str, Any]] | None = None,
    empty_records: list[dict[str, Any]] | None = None,
    wrong_type_records: list[dict[str, Any]] | None = None,
    duplicate_key_records: list[dict[str, Any]] | None = None,
    ambiguous_match_records: list[dict[str, Any]] | None = None,
    parse_failure_records: list[dict[str, Any]] | None = None,
    stale_digest_records: list[dict[str, Any]] | None = None,
    ast_expr_for_nodes: str | None = None,
) -> dict[str, Any]:
    ast_nodes, err = us.parse_selector_ast(
        ast_expr_for_nodes or selector_expr,
        query_id=query_id,
        recorded_at_utc=T_1,
    )
    if err is not None:
        ast_nodes = []
    fmt = us.build_format_record(
        format_id="fmt-1",
        query_id=query_id,
        format_name=fmt_name,
        parser_kind="non_stdlib_descoped" if fmt_name in us.NON_STDLIB_DESCOPED_FORMATS else "stdlib",
        recorded_at_utc=T_1,
    )
    doc = us.build_document_record(
        document_id="doc-1",
        query_id=query_id,
        label="Document doc-1",
        format_id="fmt-1",
        format_name=fmt_name,
        source_text=src_text,
        expected_digest=expected_digest,
        claimed_bucket=claimed_bucket,
        claimed_label=claimed_label,
        rationale_text="Document doc-1 selector query verified and reconciled for declared format.",
        recorded_at_utc=T_1,
    )
    mats = matched_paths or []
    miss = missing_records or []
    nulls = null_records or []
    emps = empty_records or []
    wtps = wrong_type_records or []
    dups = duplicate_key_records or []
    ambs = ambiguous_match_records or []
    psfs = parse_failure_records or []
    stls = stale_digest_records or []

    inv = us.build_inventory_record(
        inventory_id="inv-1",
        query_id=query_id,
        recorded_at_utc=T_1,
        expected_document_ids=[doc["document_id"]],
        expected_format_ids=[fmt["format_id"]],
        expected_ast_node_ids=[n["node_id"] for n in ast_nodes],
        expected_matched_path_ids=[x["match_id"] for x in mats],
        expected_missing_ids=[x["item_id"] for x in miss],
        expected_null_ids=[x["item_id"] for x in nulls],
        expected_empty_ids=[x["item_id"] for x in emps],
        expected_wrong_type_ids=[x["item_id"] for x in wtps],
        expected_duplicate_key_ids=[x["dup_id"] for x in dups],
        expected_ambiguous_match_ids=[x["ambig_id"] for x in ambs],
        expected_parse_failure_ids=[x["failure_id"] for x in psfs],
        expected_stale_digest_ids=[x["stale_id"] for x in stls],
        zero_buckets_expected=zero_buckets_expected,
    )
    return {
        "query_id": query_id,
        "surface": "portal_hub",
        "selector_expr": selector_expr,
        "inventory": inv,
        "formats": [fmt],
        "ast_nodes": ast_nodes,
        "documents": [doc],
        "matched_paths": mats,
        "missing_records": miss,
        "null_records": nulls,
        "empty_records": emps,
        "wrong_type_records": wtps,
        "duplicate_key_records": dups,
        "ambiguous_match_records": ambs,
        "parse_failure_records": psfs,
        "stale_digest_records": stls,
        "declared_label": declared_label,
        "declared_scope": "bounded_case",
        "absence_claimed": False,
    }


def make_unified_selector_manifest() -> dict[str, Any]:
    """Build deterministic 7-case offline fixture covering complete, partial, unknown, and blocked verdicts."""
    case_a = _base_case(
        "us-a-complete",
        zero_buckets_expected=True,
        matched_paths=[
            us.build_matched_path_record(
                match_id="mat-1",
                query_id="us-a-complete",
                document_id="doc-1",
                path="$.item.value",
                value_type="str",
                recorded_at_utc=T_1,
            )
        ],
    )

    # Mixed partial query distinguishing matched / missing / null / empty / wrong_type in one reconciled denominator.
    qid_b = "us-b-partial-buckets"
    ast_b, _ = us.parse_selector_ast("$.target", query_id=qid_b, recorded_at_utc=T_1)
    fmt_b = us.build_format_record(format_id="fmt-1", query_id=qid_b, format_name="json", recorded_at_utc=T_1)
    docs_b = [
        us.build_document_record(document_id="doc-match", query_id=qid_b, label="Document doc-match", format_id="fmt-1", format_name="json", source_text='{"target": "ok"}', rationale_text="Document doc-match selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="doc-miss", query_id=qid_b, label="Document doc-miss", format_id="fmt-1", format_name="json", source_text='{"other": 1}', rationale_text="Document doc-miss selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="doc-null", query_id=qid_b, label="Document doc-null", format_id="fmt-1", format_name="json", source_text='{"target": null}', rationale_text="Document doc-null selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="doc-empty", query_id=qid_b, label="Document doc-empty", format_id="fmt-1", format_name="json", source_text='{"target": ""}', rationale_text="Document doc-empty selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="doc-wtype", query_id=qid_b, label="Document doc-wtype", format_id="fmt-1", format_name="json", source_text='["list-root"]', rationale_text="Document doc-wtype selector query verified and reconciled.", recorded_at_utc=T_1),
    ]
    mats_b = [us.build_matched_path_record(match_id="mat-b-1", query_id=qid_b, document_id="doc-match", path="$.target", value_type="str", recorded_at_utc=T_1)]
    miss_b = [us.build_bucket_item_record(item_id="mis-b-1", query_id=qid_b, document_id="doc-miss", bucket="missing", path="$.target", reason_text="Key absent from object.", recorded_at_utc=T_1)]
    null_b = [us.build_bucket_item_record(item_id="nul-b-1", query_id=qid_b, document_id="doc-null", bucket="null", path="$.target", reason_text="Explicit JSON null value.", recorded_at_utc=T_1)]
    emp_b = [us.build_bucket_item_record(item_id="emp-b-1", query_id=qid_b, document_id="doc-empty", bucket="empty", path="$.target", reason_text="Empty string value.", recorded_at_utc=T_1)]
    wtp_b = [us.build_bucket_item_record(item_id="wtp-b-1", query_id=qid_b, document_id="doc-wtype", bucket="wrong_type", path="$.target", reason_text="Dot access on list.", recorded_at_utc=T_1)]
    inv_b = us.build_inventory_record(
        inventory_id="inv-1",
        query_id=qid_b,
        recorded_at_utc=T_1,
        expected_document_ids=[d["document_id"] for d in docs_b],
        expected_format_ids=[fmt_b["format_id"]],
        expected_ast_node_ids=[n["node_id"] for n in ast_b],
        expected_matched_path_ids=["mat-b-1"],
        expected_missing_ids=["mis-b-1"],
        expected_null_ids=["nul-b-1"],
        expected_empty_ids=["emp-b-1"],
        expected_wrong_type_ids=["wtp-b-1"],
        expected_duplicate_key_ids=[],
        expected_ambiguous_match_ids=[],
        expected_parse_failure_ids=[],
        expected_stale_digest_ids=[],
        zero_buckets_expected=False,
    )
    case_b = {
        "query_id": qid_b,
        "surface": "portal_hub",
        "selector_expr": "$.target",
        "inventory": inv_b,
        "formats": [fmt_b],
        "ast_nodes": ast_b,
        "documents": docs_b,
        "matched_paths": mats_b,
        "missing_records": miss_b,
        "null_records": null_b,
        "empty_records": emp_b,
        "wrong_type_records": wtp_b,
        "duplicate_key_records": [],
        "ambiguous_match_records": [],
        "parse_failure_records": [],
        "stale_digest_records": [],
        "declared_label": None,
        "declared_scope": "bounded_case",
        "absence_claimed": False,
    }

    case_c = _base_case(
        "us-c-unknown-yaml",
        fmt_name="yaml",
        src_text="item:\n  value: alpha\n",
        parse_failure_records=[
            us.build_parse_failure_record(
                failure_id="psf-c-1",
                query_id="us-c-unknown-yaml",
                document_id="doc-1",
                format_name="yaml",
                error_kind="non_stdlib_format_descoped",
                reason_text="YAML parser de-scoped without stdlib support.",
                recorded_at_utc=T_1,
            )
        ],
    )

    case_d = _base_case(
        "us-d-unknown-unsafe-selector",
        selector_expr="eval('__import__(\"os\")')",
        ast_expr_for_nodes="$.item.value",
        parse_failure_records=[
            us.build_parse_failure_record(
                failure_id="psf-d-1",
                query_id="us-d-unknown-unsafe-selector",
                document_id="doc-1",
                format_name="json",
                error_kind="unsafe_selector_construct",
                reason_text="Selector construct outside bounded AST allowlist.",
                recorded_at_utc=T_1,
            )
        ],
    )

    case_e = _base_case(
        "us-e-unknown-unverified-empty",
        zero_buckets_expected=False,
        matched_paths=[
            us.build_matched_path_record(
                match_id="mat-e-1",
                query_id="us-e-unknown-unverified-empty",
                document_id="doc-1",
                path="$.item.value",
                value_type="str",
                recorded_at_utc=T_1,
            )
        ],
    )

    stale_exp = "sha256:" + "0" * 64
    case_f = _base_case(
        "us-f-unknown-stale-digest",
        expected_digest=stale_exp,
        stale_digest_records=[
            us.build_stale_digest_record(
                stale_id="stl-f-1",
                query_id="us-f-unknown-stale-digest",
                document_id="doc-1",
                source_digest=us.compute_text_digest('{"item": {"value": "alpha"}}'),
                expected_digest=stale_exp,
                reason_text="Document digest differs from expected digest.",
                recorded_at_utc=T_1,
            )
        ],
    )

    case_g = _base_case(
        "us-g-blocked-reclassify",
        src_text='{"other": 1}',
        claimed_bucket="null",
        declared_label="no_missing",
        missing_records=[
            us.build_bucket_item_record(
                item_id="mis-g-1",
                query_id="us-g-blocked-reclassify",
                document_id="doc-1",
                bucket="missing",
                path="$.item.value",
                reason_text="Key absent from document object.",
                recorded_at_utc=T_1,
            )
        ],
    )

    return {
        "schema": MANIFEST_SCHEMA,
        "case_id": CASE_ID,
        "as_of_utc": AS_OF_UTC,
        "node_id": NODE_ID,
        "notes": "Offline Dasel #2 unified selector fixture (stdlib only; YAML/HCL/KDL de-scoped; absence_claimable=false).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f, case_g],
    }
