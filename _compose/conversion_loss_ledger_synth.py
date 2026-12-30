"""Deterministic fixture generator for Dasel #1 cross-format conversion loss ledger."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import conversion_loss_ledger as cll

MANIFEST_SCHEMA = "portal_core.cll_manifest/1"
CASE_ID = "Case-ConversionLossLedger-1"
AS_OF_UTC = "2026-12-30T00:00:00Z"
T_1 = "2026-12-29T18:45:00Z"
NODE_ID = "node-portal-hub-1"

DIG_A = "sha256:" + hashlib.sha256(b'{"id":"Case-A","name":"alpha"}').hexdigest()
DIG_B = "sha256:" + hashlib.sha256(b'{"id":"Case-A","name":"beta"}').hexdigest()


def _base_case(
    audit_id: str,
    *,
    src_fmt: str = "json",
    tgt_fmt: str = "xml",
    src_payload: dict[str, Any] | None = None,
    rt_payload: dict[str, Any] | None = None,
    rt_claimed: bool = True,
    rt_status: str = "equal",
    rt_digest: str | None = DIG_A,
    nodes_in: int = 2,
    nodes_out: int = 2,
    dropped_count: int = 0,
    transformed_count: int = 0,
    doc_status: str = "converted",
    claimed_label: str | None = None,
    declared_label: str | None = None,
    rationale_text: str = "Document doc-1 conversion verified and reconciled for declared format.",
    loss_records: list[dict[str, Any]] | None = None,
    dropped_nodes: list[dict[str, Any]] | None = None,
    transformed_nodes: list[dict[str, Any]] | None = None,
    unrepresentable_records: list[dict[str, Any]] | None = None,
    round_trip_diffs: list[dict[str, Any]] | None = None,
    failed_documents: list[dict[str, Any]] | None = None,
    zero_loss_expected: bool = False,
) -> dict[str, Any]:
    sf = cll.build_format_record(
        format_id="fmt-src-1",
        audit_id=audit_id,
        format_name=src_fmt,
        side="source",
        parser_kind="non_stdlib_descoped" if src_fmt in cll.NON_STDLIB_DESCOPED_FORMATS else "stdlib",
        recorded_at_utc=T_1,
    )
    tf = cll.build_format_record(
        format_id="fmt-tgt-1",
        audit_id=audit_id,
        format_name=tgt_fmt,
        side="target",
        parser_kind="non_stdlib_descoped" if tgt_fmt in cll.NON_STDLIB_DESCOPED_FORMATS else "stdlib",
        recorded_at_utc=T_1,
    )
    cv = cll.build_converter_version_record(
        version_id="ver-1",
        audit_id=audit_id,
        converter_name="stdlib-bridge",
        version="1.0.0",
        recorded_at_utc=T_1,
    )
    sp = {"id": "Case-A", "name": "alpha"} if src_payload is None else src_payload
    sp_dig = cll._payload_digest(sp)
    rp = sp if rt_payload is None else rt_payload
    rt_dig_eff = sp_dig if (rt_digest == DIG_A and sp_dig != DIG_A) else rt_digest
    doc = cll.build_document_record(
        document_id="doc-1",
        audit_id=audit_id,
        label="Document doc-1",
        source_format_id="fmt-src-1",
        target_format_id="fmt-tgt-1",
        converter_version_id="ver-1",
        source_format=src_fmt,
        target_format=tgt_fmt,
        converter_version="1.0.0",
        source_digest=sp_dig,
        target_digest=sp_dig,
        round_trip_claimed=rt_claimed,
        round_trip_status=rt_status,
        round_trip_digest=rt_dig_eff,
        source_payload=sp,
        target_payload=sp,
        round_trip_payload=rp,
        nodes_in=nodes_in,
        nodes_out=nodes_out,
        dropped_count=dropped_count,
        transformed_count=transformed_count,
        doc_status=doc_status,
        claimed_label=claimed_label,
        rationale_text=rationale_text,
        recorded_at_utc=T_1,
    )
    if src_payload is None:
        n1_path, n1_type = "$.id", "str"
        n2_path, n2_type = "$.name", "str"
    else:
        n1_path, n1_type = "$.nested", "object"
        n2_path, n2_type = "$.nested.key", "str"
    n1 = cll.build_node_record(
        node_id="node-1",
        audit_id=audit_id,
        document_id="doc-1",
        path=n1_path,
        source_digest=sp_dig,
        node_type=n1_type,
        disposition="preserved",
        recorded_at_utc=T_1,
    )
    n2 = cll.build_node_record(
        node_id="node-2",
        audit_id=audit_id,
        document_id="doc-1",
        path=n2_path,
        source_digest=sp_dig,
        node_type=n2_type,
        disposition="dropped" if dropped_count else ("unrepresentable" if unrepresentable_records else "preserved"),
        recorded_at_utc=T_1,
    )
    losses = loss_records or []
    drops = dropped_nodes or []
    trns = transformed_nodes or []
    unreps = unrepresentable_records or []
    rtds = round_trip_diffs or []
    fails = failed_documents or []
    inv = cll.build_inventory_record(
        inventory_id="inv-1",
        audit_id=audit_id,
        recorded_at_utc=T_1,
        expected_document_ids=[doc["document_id"]],
        expected_source_format_ids=[sf["format_id"]],
        expected_target_format_ids=[tf["format_id"]],
        expected_converter_version_ids=[cv["version_id"]],
        expected_node_ids=[n1["node_id"], n2["node_id"]],
        expected_loss_class_ids=[x["loss_id"] for x in losses],
        expected_dropped_ids=[x["dropped_id"] for x in drops],
        expected_transformed_ids=[x["transformed_id"] for x in trns],
        expected_unrepresentable_ids=[x["unrepresentable_id"] for x in unreps],
        expected_round_trip_diff_ids=[x["diff_id"] for x in rtds],
        expected_failed_document_ids=[x["failed_id"] for x in fails],
        expected_loss_classes_covered=cll.LOSS_CLASSES,
        zero_loss_expected=zero_loss_expected,
    )
    return {
        "audit_id": audit_id,
        "surface": "portal_hub",
        "inventory": inv,
        "source_formats": [sf],
        "target_formats": [tf],
        "converter_versions": [cv],
        "documents": [doc],
        "nodes": [n1, n2],
        "loss_records": losses,
        "dropped_nodes": drops,
        "transformed_nodes": trns,
        "unrepresentable_records": unreps,
        "round_trip_diffs": rtds,
        "failed_documents": fails,
        "declared_label": declared_label,
        "declared_scope": "bounded_case",
        "no_loss_claimed": False,
    }


def make_conversion_loss_ledger_manifest() -> dict[str, Any]:
    """Build deterministic 6-case offline fixture covering faithful, lossy, unknown, and blocked verdicts."""
    case_a = _base_case("cll-a-faithful", zero_loss_expected=True)

    loss_b = cll.build_loss_record(
        loss_id="loss-1",
        audit_id="cll-b-lossy-declared",
        document_id="doc-1",
        node_id="node-2",
        loss_class="comment",
        path="$.name",
        recorded_at_utc=T_1,
    )
    drop_b = cll.build_dropped_record(
        dropped_id="drp-1",
        audit_id="cll-b-lossy-declared",
        document_id="doc-1",
        node_id="node-2",
        path="$.name",
        loss_class="comment",
        reason_text="Comment dropped in XML target export.",
        recorded_at_utc=T_1,
    )
    rtd_b = cll.build_round_trip_diff_record(
        diff_id="rtd-1",
        audit_id="cll-b-lossy-declared",
        document_id="doc-1",
        path="$.name",
        loss_class="comment",
        before_kind="str",
        after_kind="str",
        reason_text="Comment metadata absent after round-trip.",
        recorded_at_utc=T_1,
    )
    case_b = _base_case(
        "cll-b-lossy-declared",
        rt_status="diff_detected",
        rt_digest=DIG_B,
        rt_payload={"id": "Case-A", "name": "beta"},
        nodes_in=2,
        nodes_out=1,
        dropped_count=1,
        loss_records=[loss_b],
        dropped_nodes=[drop_b],
        round_trip_diffs=[rtd_b],
        zero_loss_expected=False,
    )

    case_c = _base_case("cll-c-unknown-yaml", src_fmt="yaml", tgt_fmt="json", zero_loss_expected=False)

    case_d = _base_case(
        "cll-d-unknown-no-loss",
        declared_label="seamless",
        zero_loss_expected=False,
    )

    unr_e = cll.build_unrepresentable_record(
        unrepresentable_id="unr-1",
        audit_id="cll-e-blocked-unrepresentable",
        document_id="doc-1",
        node_id="node-2",
        path="$.nested",
        kind="nested_map_to_ini",
        target_format="ini",
        disposition="blocked",
        silent_coercion=False,
        reason_text="Nested map cannot be represented in INI without loss.",
        recorded_at_utc=T_1,
    )
    case_e = _base_case(
        "cll-e-blocked-unrepresentable",
        src_fmt="json",
        tgt_fmt="ini",
        src_payload={"nested": {"key": "value"}},
        rt_payload={"nested": {"key": "value"}},
        unrepresentable_records=[unr_e],
        zero_loss_expected=False,
    )

    loss_f = cll.build_loss_record(
        loss_id="loss-f-1",
        audit_id="cll-f-blocked-seamless-label",
        document_id="doc-1",
        node_id="node-2",
        loss_class="order",
        path="$.name",
        recorded_at_utc=T_1,
    )
    case_f = _base_case(
        "cll-f-blocked-seamless-label",
        declared_label="seamless",
        claimed_label="lossless",
        loss_records=[loss_f],
        zero_loss_expected=False,
    )

    return {
        "schema": MANIFEST_SCHEMA,
        "case_id": CASE_ID,
        "as_of_utc": AS_OF_UTC,
        "node_id": NODE_ID,
        "notes": "Offline Dasel #1 cross-format conversion loss ledger fixture (stdlib only; YAML/HCL/KDL de-scoped; absence_claimable=false).",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f],
    }
