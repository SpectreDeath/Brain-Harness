"""Comprehensive unit, inventory, metamorphic, polarity & negative-matrix tests for Dasel #2 unified selector core."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import unified_selector as us  # noqa: E402

T_1 = "2026-12-30T00:00:00Z"
T_AS_OF = "2026-12-30T05:00:00Z"


def _make_complete_bundle(
    query_id: str = "us-complete",
    *,
    selector_expr: str = "$.item.value",
    fmt_name: str = "json",
    src_text: str = '{"item": {"value": "alpha"}}',
    zero_buckets_expected: bool = True,
) -> dict:
    ast_nodes, err = us.parse_selector_ast(selector_expr, query_id=query_id, recorded_at_utc=T_1)
    assert err is None, f"unexpected AST error: {err}"
    fmt = us.build_format_record(
        format_id="fmt-1",
        query_id=query_id,
        format_name=fmt_name,
        parser_kind="stdlib",
        recorded_at_utc=T_1,
    )
    doc = us.build_document_record(
        document_id="doc-1",
        query_id=query_id,
        label="Document doc-1",
        format_id="fmt-1",
        format_name=fmt_name,
        source_text=src_text,
        rationale_text="Document doc-1 selector query verified and reconciled for declared format.",
        recorded_at_utc=T_1,
    )
    mat = us.build_matched_path_record(
        match_id="mat-1",
        query_id=query_id,
        document_id="doc-1",
        path="$.item.value",
        value_type="str",
        recorded_at_utc=T_1,
    )
    inv = us.build_inventory_record(
        inventory_id="inv-1",
        query_id=query_id,
        recorded_at_utc=T_1,
        expected_document_ids=["doc-1"],
        expected_format_ids=["fmt-1"],
        expected_ast_node_ids=[n["node_id"] for n in ast_nodes],
        expected_matched_path_ids=["mat-1"],
        expected_missing_ids=[],
        expected_null_ids=[],
        expected_empty_ids=[],
        expected_wrong_type_ids=[],
        expected_duplicate_key_ids=[],
        expected_ambiguous_match_ids=[],
        expected_parse_failure_ids=[],
        expected_stale_digest_ids=[],
        zero_buckets_expected=zero_buckets_expected,
    )
    return {
        "query_id": query_id,
        "selector_expr": selector_expr,
        "inventory": inv,
        "formats": [fmt],
        "ast_nodes": ast_nodes,
        "documents": [doc],
        "matched_paths": [mat],
        "missing_records": [],
        "null_records": [],
        "empty_records": [],
        "wrong_type_records": [],
        "duplicate_key_records": [],
        "ambiguous_match_records": [],
        "parse_failure_records": [],
        "stale_digest_records": [],
        "as_of_utc": T_AS_OF,
    }


def _rebind_inv(b: dict, *, zero_buckets_expected: bool = False, buckets_covered: tuple[str, ...] = us.RESULT_BUCKETS) -> None:
    b["inventory"] = us.build_inventory_record(
        inventory_id="inv-1",
        query_id=b["query_id"],
        recorded_at_utc=T_1,
        expected_document_ids=[x["document_id"] for x in b["documents"]],
        expected_format_ids=[x["format_id"] for x in b["formats"]],
        expected_ast_node_ids=[x["node_id"] for x in b["ast_nodes"]],
        expected_matched_path_ids=[x["match_id"] for x in b["matched_paths"]],
        expected_missing_ids=[x["item_id"] for x in b["missing_records"]],
        expected_null_ids=[x["item_id"] for x in b["null_records"]],
        expected_empty_ids=[x["item_id"] for x in b["empty_records"]],
        expected_wrong_type_ids=[x["item_id"] for x in b["wrong_type_records"]],
        expected_duplicate_key_ids=[x["dup_id"] for x in b["duplicate_key_records"]],
        expected_ambiguous_match_ids=[x["ambig_id"] for x in b["ambiguous_match_records"]],
        expected_parse_failure_ids=[x["failure_id"] for x in b["parse_failure_records"]],
        expected_stale_digest_ids=[x["stale_id"] for x in b["stale_digest_records"]],
        expected_buckets_covered=buckets_covered,
        zero_buckets_expected=zero_buckets_expected,
    )


def test_benign_complete_shuffle_floor_and_missing_vs_null_vs_empty_vs_wrong_type() -> None:
    b = _make_complete_bundle()
    rep = us.evaluate_unified_selector(**b)
    assert rep["verdict"] == "selector_complete_verified"
    assert rep["complete"] is True
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["documents_queried"] == 1
    assert rep["denominator"]["matched_count"] == 1
    assert rep["denominator"]["reconciled"] is True
    assert us.verify_report_seal(rep, source_kwargs=b)["source_binding_verified"] is True

    # Boundary-at-floor policy accepted.
    b_fl = copy.deepcopy(b)
    b_fl["policy"] = {"min_document_count": 1, "max_records": 10, "max_ast_depth": 4}
    assert us.evaluate_unified_selector(**b_fl)["verdict"] == "selector_complete_verified"

    # Mixed 6-document bundle: matched, missing, null, empty, wrong_type, failed (parse error) + stale digest!
    qid = "us-mixed"
    ast_nodes, err = us.parse_selector_ast("$.target", query_id=qid, recorded_at_utc=T_1)
    assert err is None
    fmt = us.build_format_record(format_id="fmt-json", query_id=qid, format_name="json", recorded_at_utc=T_1)
    docs = [
        us.build_document_record(document_id="d-match", query_id=qid, label="Document d-match", format_id="fmt-json", format_name="json", source_text='{"target": "ok"}', rationale_text="Document d-match selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-miss", query_id=qid, label="Document d-miss", format_id="fmt-json", format_name="json", source_text='{"other": 1}', rationale_text="Document d-miss selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-null", query_id=qid, label="Document d-null", format_id="fmt-json", format_name="json", source_text='{"target": null}', rationale_text="Document d-null selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-empty-s", query_id=qid, label="Document d-empty-s", format_id="fmt-json", format_name="json", source_text='{"target": ""}', rationale_text="Document d-empty-s selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-empty-l", query_id=qid, label="Document d-empty-l", format_id="fmt-json", format_name="json", source_text='{"target": []}', rationale_text="Document d-empty-l selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-empty-m", query_id=qid, label="Document d-empty-m", format_id="fmt-json", format_name="json", source_text='{"target": {}}', rationale_text="Document d-empty-m selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-wtype", query_id=qid, label="Document d-wtype", format_id="fmt-json", format_name="json", source_text='["not-an-object"]', rationale_text="Document d-wtype selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-parse", query_id=qid, label="Document d-parse", format_id="fmt-json", format_name="json", source_text='{bad json', rationale_text="Document d-parse selector query verified and reconciled.", recorded_at_utc=T_1),
        us.build_document_record(document_id="d-stale", query_id=qid, label="Document d-stale", format_id="fmt-json", format_name="json", source_text='{"target": "ok"}', expected_digest="sha256:" + "0" * 64, rationale_text="Document d-stale selector query verified and reconciled.", recorded_at_utc=T_1),
    ]
    bm = {
        "query_id": qid,
        "selector_expr": "$.target",
        "formats": [fmt],
        "ast_nodes": ast_nodes,
        "documents": docs,
        "matched_paths": [us.build_matched_path_record(match_id="m-1", query_id=qid, document_id="d-match", path="$.target", value_type="str", recorded_at_utc=T_1)],
        "missing_records": [us.build_bucket_item_record(item_id="mi-1", query_id=qid, document_id="d-miss", bucket="missing", path="$.target", reason_text="Key absent from document object.", recorded_at_utc=T_1)],
        "null_records": [us.build_bucket_item_record(item_id="nu-1", query_id=qid, document_id="d-null", bucket="null", path="$.target", reason_text="Explicit JSON null recorded.", recorded_at_utc=T_1)],
        "empty_records": [
            us.build_bucket_item_record(item_id="em-1", query_id=qid, document_id="d-empty-s", bucket="empty", path="$.target", reason_text="Empty string recorded.", recorded_at_utc=T_1),
            us.build_bucket_item_record(item_id="em-2", query_id=qid, document_id="d-empty-l", bucket="empty", path="$.target", reason_text="Empty list recorded.", recorded_at_utc=T_1),
            us.build_bucket_item_record(item_id="em-3", query_id=qid, document_id="d-empty-m", bucket="empty", path="$.target", reason_text="Empty map recorded.", recorded_at_utc=T_1),
        ],
        "wrong_type_records": [us.build_bucket_item_record(item_id="wt-1", query_id=qid, document_id="d-wtype", bucket="wrong_type", path="$.target", reason_text="Dot access on list.", recorded_at_utc=T_1)],
        "duplicate_key_records": [],
        "ambiguous_match_records": [],
        "parse_failure_records": [us.build_parse_failure_record(failure_id="pf-1", query_id=qid, document_id="d-parse", format_name="json", error_kind="json_parse_error", reason_text="Malformed JSON syntax.", recorded_at_utc=T_1)],
        "stale_digest_records": [us.build_stale_digest_record(stale_id="st-1", query_id=qid, document_id="d-stale", source_digest=docs[-1]["source_digest"], expected_digest=docs[-1]["expected_digest"], reason_text="Expected digest mismatch.", recorded_at_utc=T_1)],
        "as_of_utc": T_AS_OF,
    }
    _rebind_inv(bm, zero_buckets_expected=False)
    rm = us.evaluate_unified_selector(**bm)
    assert rm["verdict"] == "unknown_stale_digest"
    d = rm["denominator"]
    assert d["documents_queried"] == 9
    assert d["matched_count"] == 1
    assert d["missing_count"] == 1
    assert d["null_count"] == 1
    assert d["empty_count"] == 3
    assert d["wrong_type_count"] == 1
    assert d["failed_count"] == 2
    assert d["documents_queried"] == (d["matched_count"] + d["missing_count"] + d["null_count"] + d["empty_count"] + d["wrong_type_count"] + d["failed_count"])
    assert rm["absence_claimable"] is False

    # Shuffled documents preserve verdict & exact counts.
    bm_shuf = copy.deepcopy(bm)
    bm_shuf["documents"] = list(reversed(bm_shuf["documents"]))
    rm_shuf = us.evaluate_unified_selector(**bm_shuf)
    assert rm_shuf["verdict"] == rm["verdict"]
    assert rm_shuf["denominator"] == rm["denominator"]


def test_stdlib_formats_non_stdlib_descoped_and_selector_ast_safety() -> None:
    # CSV, XML, INI work via stdlib only.
    b_csv = _make_complete_bundle("us-csv", selector_expr="$[0].name", fmt_name="csv", src_text="name,val\nalpha,1\n")
    b_csv["matched_paths"][0]["path"] = "$[0].name"
    b_csv["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_csv["matched_paths"][0])
    assert us.evaluate_unified_selector(**b_csv)["verdict"] == "selector_complete_verified"

    b_xml = _make_complete_bundle("us-xml", selector_expr="$.root.item", fmt_name="xml", src_text="<root><item>alpha</item></root>")
    b_xml["matched_paths"][0]["path"] = "$.root.item"
    b_xml["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_xml["matched_paths"][0])
    assert us.evaluate_unified_selector(**b_xml)["verdict"] == "selector_complete_verified"

    b_ini = _make_complete_bundle("us-ini", selector_expr="$.sec.key", fmt_name="ini", src_text="[sec]\nkey = alpha\n")
    b_ini["matched_paths"][0]["path"] = "$.sec.key"
    b_ini["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_ini["matched_paths"][0])
    assert us.evaluate_unified_selector(**b_ini)["verdict"] == "selector_complete_verified"

    # YAML / HCL / KDL stay unknown_unsupported_format (never regex-parsed).
    for bad_fmt in ("yaml", "YAML", "yml", "hcl", "kdl"):
        bf = _make_complete_bundle(f"us-{bad_fmt.lower()}", fmt_name=bad_fmt, src_text="item:\n  value: alpha\n")
        bf["matched_paths"] = []
        _rebind_inv(bf, zero_buckets_expected=False)
        rep = us.evaluate_unified_selector(**bf)
        assert rep["verdict"] == "unknown_unsupported_format", bad_fmt
        assert rep["complete"] is False

    # Unsafe / unsupported selector constructs -> unknown_unsupported_selector (never empty!).
    for bad_sel in ("eval('1+1')", "__class__.mro", "$.items.foo()", "$.a..b", "$.items[", "$.items[?unknown_fn(x) == 1]", "$.items[0:999999]", ""):
        _, err = us.parse_selector_ast(bad_sel)
        assert err is not None, f"selector should fail: {bad_sel!r}"
    b_bad_sel = _make_complete_bundle("us-bad-sel")
    b_bad_sel["selector_expr"] = "eval('__import__(\"os\")')"
    b_bad_sel["matched_paths"] = []
    _rebind_inv(b_bad_sel, zero_buckets_expected=False)
    assert us.evaluate_unified_selector(**b_bad_sel)["verdict"] == "unknown_unsupported_selector"

    # Allowed filter with len() + ambiguous multiple matches (never first-picked!).
    ast_f, err_f = us.parse_selector_ast('$.items[?len(name) > 2]', query_id="us-ambig", recorded_at_utc=T_1)
    assert err_f is None
    b_amb = _make_complete_bundle(
        "us-ambig",
        selector_expr='$.items[?len(name) > 2]',
        src_text='{"items": [{"name": "alpha"}, {"name": "beta"}]}',
        zero_buckets_expected=False,
    )
    b_amb["ast_nodes"] = ast_f
    b_amb["matched_paths"] = [
        us.build_matched_path_record(match_id="mat-a0", query_id="us-ambig", document_id="doc-1", path="$.items[0]", value_type="object", recorded_at_utc=T_1),
        us.build_matched_path_record(match_id="mat-a1", query_id="us-ambig", document_id="doc-1", path="$.items[1]", value_type="object", recorded_at_utc=T_1),
    ]
    b_amb["ambiguous_match_records"] = [
        us.build_ambiguous_match_record(
            ambig_id="amb-1", query_id="us-ambig", document_id="doc-1",
            match_count=2, paths=["$.items[0]", "$.items[1]"],
            reason_text="Filter returned multiple matches.", recorded_at_utc=T_1,
        )
    ]
    _rebind_inv(b_amb, zero_buckets_expected=False)
    rep_amb = us.evaluate_unified_selector(**b_amb)
    assert rep_amb["verdict"] == "partial_selector_buckets"
    assert rep_amb["document_results"][0]["ambiguous"] is True
    assert rep_amb["document_results"][0]["match_count"] == 2
    assert rep_amb["denominator"]["ambiguous_match_doc_count"] == 1


def test_duplicate_keys_detected_and_never_last_wins_silently() -> None:
    b_dup = _make_complete_bundle(
        "us-dup",
        selector_expr="$.key",
        src_text='{"key": "first", "key": "second"}',
        zero_buckets_expected=False,
    )
    b_dup["matched_paths"][0]["path"] = "$.key"
    b_dup["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_dup["matched_paths"][0])
    b_dup["duplicate_key_records"] = [
        us.build_duplicate_key_record(
            dup_id="dup-1", query_id="us-dup", document_id="doc-1",
            path="$", key_name="key", occurrence_count=2, recorded_at_utc=T_1,
        )
    ]
    _rebind_inv(b_dup, zero_buckets_expected=False)
    rep = us.evaluate_unified_selector(**b_dup)
    assert rep["verdict"] == "partial_selector_buckets"
    assert rep["denominator"]["duplicate_key_doc_count"] == 1
    assert rep["document_results"][0]["duplicate_key_count"] == 1


def test_negative_matrix_inventory_weakening_absence_policy_forgery_polarity_and_labels() -> None:
    # 1) Empty missing/null/empty set on claimed complete without zero_buckets_expected -> unknown.
    b_unv = _make_complete_bundle("us-unv", zero_buckets_expected=False)
    assert us.evaluate_unified_selector(**b_unv)["verdict"] == "unknown_unverified_empty_buckets"

    # 2) Missing inventory / label-only inventory -> unknown_incomplete.
    b_noinv = _make_complete_bundle("us-noinv")
    b_noinv["inventory"] = None
    assert us.evaluate_unified_selector(**b_noinv)["verdict"] == "unknown_incomplete"

    b_lblinv = _make_complete_bundle("us-lblinv")
    b_lblinv["inventory"] = us.build_inventory_record(inventory_id="inv-1", query_id="us-lblinv", recorded_at_utc=T_1, inventory_label="All covered")
    assert us.evaluate_unified_selector(**b_lblinv)["verdict"] == "unknown_incomplete"

    # 3) Inventory weakening vs reference_inventory blocked.
    b_wk = _make_complete_bundle("us-wk")
    ref_inv = copy.deepcopy(b_wk["inventory"])
    ref_inv["expected_document_ids"] = ["doc-1", "doc-2"]
    ref_inv["declared_document_count"] = 2
    ref_inv["inventory_seal"] = us.compute_inventory_seal(ref_inv)
    assert "inventory_weakening_refused" in us.evaluate_unified_selector(**b_wk, reference_inventory=ref_inv)["refusals"]

    # 4) Reclassifying missing as null refused.
    b_rc = _make_complete_bundle("us-rc", src_text='{"other": 1}', zero_buckets_expected=False)
    b_rc["documents"][0]["claimed_bucket"] = "null"
    b_rc["documents"][0]["document_seal"] = us.compute_document_seal(b_rc["documents"][0])
    assert "bucket_reclassification_refused" in us.evaluate_unified_selector(**b_rc)["refusals"]

    # 5) Absence claim refused.
    b_abs = _make_complete_bundle("us-abs")
    assert "absence_claim_refused" in us.evaluate_unified_selector(**b_abs, absence_claimed=True)["refusals"]

    # 6) Policy flips & strict type errors raise UnifiedSelectorFailure.
    for bad_pol in (
        {"unknown_key": True},
        {"allow_collapse_missing_to_null": True},
        {"allow_last_wins_duplicate_key": True},
        {"allow_first_pick_ambiguous": True},
        {"allow_absence_claim": True},
        {"allow_regex_non_stdlib_parse": True},
        {"allow_selector_eval": True},
        {"skip_bucket_accounting": True},
        {"trust_supplied_counts": True},
        {"require_all_inventories": False},
        {"require_seals": False},
        {"require_digest_binding": False},
        {"require_seals": "false"},
        {"min_document_count": True},
        {"min_document_count": 0},
        {"min_document_count": -1},
        {"max_records": 10**400},
        {"max_records": math.nan},
        {"max_records": math.inf},
    ):
        with pytest.raises(us.UnifiedSelectorFailure):
            us.evaluate_unified_selector(**_make_complete_bundle("us-pol"), policy=bad_pol)

    # 7) Forgery, re-seal, missing seal, seal-only KG downgrade, cross-query replay.
    b_ok = _make_complete_bundle("us-kg")
    rep_ok = us.evaluate_unified_selector(**b_ok)
    forged = copy.deepcopy(rep_ok)
    forged["denominator"]["matched_count"] = 999
    with pytest.raises(us.UnifiedSelectorFailure):
        us.export_us_kg_triples(forged, source_kwargs=b_ok)
    forged["report_seal"] = us.compute_report_seal(forged)
    with pytest.raises(us.UnifiedSelectorFailure):
        us.export_us_kg_triples(forged, source_kwargs=b_ok)
    noseal = copy.deepcopy(rep_ok)
    del noseal["report_seal"]
    with pytest.raises(us.UnifiedSelectorFailure):
        us.export_us_kg_triples(noseal)
    kg_ns = us.export_us_kg_triples(rep_ok)
    assert [t["object"] for t in kg_ns["triples"] if t["predicate"] == "us_verdict"] == ["unknown_unverified_no_source"]

    b_rep = _make_complete_bundle("us-replay")
    b_rep["documents"][0]["query_id"] = "other-query"
    b_rep["documents"][0]["document_seal"] = us.compute_document_seal(b_rep["documents"][0])
    assert "cross_query_replay_refused" in us.evaluate_unified_selector(**b_rep)["refusals"]

    # 8) Metamorphic case/whitespace preserves verdict; held-out privatives/hedges never complete; negation blocks.
    b_mp = _make_complete_bundle("us-mp")
    b_mp["formats"][0]["format_name"] = "  JSON  "
    b_mp["formats"][0]["format_seal"] = us.compute_format_seal(b_mp["formats"][0])
    b_mp["documents"][0]["format_name"] = " json "
    b_mp["documents"][0]["document_seal"] = us.compute_document_seal(b_mp["documents"][0])
    assert us.evaluate_unified_selector(**b_mp)["verdict"] == "selector_complete_verified"

    for word in ("orphaned", "stranded", "vetoed", "possibly", "tentatively"):
        bp = _make_complete_bundle("us-polw")
        bp["documents"][0]["rationale_text"] = f"Document doc-1 selector query is {word} for declared format."
        bp["documents"][0]["document_seal"] = us.compute_document_seal(bp["documents"][0])
        assert us.evaluate_unified_selector(**bp)["verdict"] != "selector_complete_verified", word

    bneg = _make_complete_bundle("us-neg")
    bneg["documents"][0]["rationale_text"] = "Document doc-1 selector query is not verified for declared format."
    bneg["documents"][0]["document_seal"] = us.compute_document_seal(bneg["documents"][0])
    assert us.evaluate_unified_selector(**bneg)["verdict"] == "blocked_selector_violation"

    # 9) Substituted identity ("Quantum Banana") fails closed via shared record-binding guard.
    b_qb = _make_complete_bundle("us-qb")
    b_qb["documents"][0]["label"] = "Quantum Banana"
    b_qb["documents"][0]["document_seal"] = us.compute_document_seal(b_qb["documents"][0])
    assert us.evaluate_unified_selector(**b_qb)["verdict"] != "selector_complete_verified"

    # 10) Favourable label ("no_missing" / "seamless") cannot stand uncontradicted.
    assert us.evaluate_unified_selector(**_make_complete_bundle("us-fav"), declared_label="no_missing")["verdict"] == "blocked_selector_violation"

    # 11) IPv6 / bracketed IPv6 / localhost:port / hostname / home-path labels redacted, never echoed.
    for ident in (
        "2001:db8::1",
        "[2001:db8::1]:8443",
        "localhost:8080",
        "prod-db.internal",
        "/home/alice/secrets/doc.json",
        "/Users/bob/private/cfg.toml",
        r"C:\Users\alice\Documents\plan.json",
        "~/notes/internal.json",
    ):
        rid_rep = us.evaluate_unified_selector(**_make_complete_bundle("us-ident"), declared_label=ident)
        assert rid_rep["verdict"] != "selector_complete_verified", ident
        assert ident not in str(rid_rep), ident
        assert rid_rep["declared_label"] == "[REDACTED_IDENTIFIER_LABEL]"

    # 11b) Home-path declared_label is redacted even when verdict is unknown (never echoed).
    b_unk = _make_complete_bundle("us-ident-unk")
    b_unk["inventory"] = None
    rep_unk = us.evaluate_unified_selector(**b_unk, declared_label="/home/subject1/work/sample.json")
    assert rep_unk["verdict"] != "selector_complete_verified"
    assert "/home/subject1" not in str(rep_unk)
    assert rep_unk["declared_label"] == "[REDACTED_IDENTIFIER_LABEL]"


def test_item0_matched_path_binding_and_xml_attributes_mixed_text() -> None:
    # Residual #1: Resealed unrelated matched path $.zzz.qqq or wrong value_type must NEVER complete.
    b_bad_path = _make_complete_bundle("us-bad-path")
    b_bad_path["matched_paths"][0]["path"] = "$.zzz.qqq"
    b_bad_path["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_bad_path["matched_paths"][0])
    rep_bp = us.evaluate_unified_selector(**b_bad_path)
    assert rep_bp["verdict"] == "blocked_selector_violation"
    assert "matched_path_binding_refused" in rep_bp["refusals"]

    b_bad_type = _make_complete_bundle("us-bad-type")
    b_bad_type["matched_paths"][0]["value_type"] = "int"
    b_bad_type["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_bad_type["matched_paths"][0])
    rep_bt = us.evaluate_unified_selector(**b_bad_type)
    assert rep_bt["verdict"] == "blocked_selector_violation"
    assert "matched_path_binding_refused" in rep_bt["refusals"]

    # Ghost document_id in matched_paths refused.
    b_ghost = _make_complete_bundle("us-ghost-doc")
    b_ghost["matched_paths"][0]["document_id"] = "doc-ghost"
    b_ghost["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_ghost["matched_paths"][0])
    assert us.evaluate_unified_selector(**b_ghost)["verdict"] == "blocked_selector_violation"

    # Residual #3 (head-watch): XML attributes and mixed text never silently dropped;
    # secret-shaped attribute values held/redacted and never echoed!
    xml_obj, _, xml_err, xml_meta = us._parse_xml_strict('<root id="42"><item secret="topsecretval">alpha</item>tailtext</root>')
    assert xml_err is None
    assert xml_obj["root"]["@id"] == "42"
    assert xml_obj["root"]["item"]["#text"] == "alpha"
    assert xml_obj["root"]["item"]["@secret"] == "[REDACTED_SECRET]"
    assert xml_obj["root"]["#text"] == "tailtext"
    assert "topsecretval" not in str(xml_obj)
    assert xml_meta["attribute_count"] == 2
    assert xml_meta["mixed_text_count"] == 1
    assert xml_meta["dropped_count"] == 0
    assert xml_meta["redacted_attribute_count"] == 1

    b_xml_sec = _make_complete_bundle(
        "us-xml-sec",
        selector_expr="$.root.item",
        fmt_name="xml",
        src_text='<root id="42"><item secret="sval-9876">alpha</item></root>',
    )
    b_xml_sec["matched_paths"][0]["path"] = "$.root.item"
    b_xml_sec["matched_paths"][0]["value_type"] = "object"
    b_xml_sec["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_xml_sec["matched_paths"][0])
    rep_xs = us.evaluate_unified_selector(**b_xml_sec)
    assert rep_xs["verdict"] == "blocked_selector_violation"
    assert "secret_shape_detected_refused" in rep_xs["refusals"]
    assert "sval-9876" not in str(rep_xs)
    assert rep_xs["denominator"]["xml_attribute_count"] == 2
    assert rep_xs["denominator"]["xml_redacted_attribute_count"] == 1

    # Benign control 1: attribute-free XML completes unchanged.
    b_xml_ok = _make_complete_bundle(
        "us-xml-ok",
        selector_expr="$.root.item",
        fmt_name="xml",
        src_text="<root><item>alpha</item></root>",
    )
    b_xml_ok["matched_paths"][0]["path"] = "$.root.item"
    b_xml_ok["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_xml_ok["matched_paths"][0])
    rep_xo = us.evaluate_unified_selector(**b_xml_ok)
    assert rep_xo["verdict"] == "selector_complete_verified"
    assert rep_xo["denominator"]["xml_attribute_count"] == 0
    assert rep_xo["denominator"]["xml_dropped_count"] == 0

    # Benign control 2: XML with non-secret attributes & mixed text fully represented & reconciled completes.
    b_xml_attr = _make_complete_bundle(
        "us-xml-attr",
        selector_expr="$.root.item",
        fmt_name="xml",
        src_text='<root id="42"><item>alpha</item>note</root>',
    )
    b_xml_attr["matched_paths"][0]["path"] = "$.root.item"
    b_xml_attr["matched_paths"][0]["match_seal"] = us.compute_matched_path_seal(b_xml_attr["matched_paths"][0])
    rep_xa = us.evaluate_unified_selector(**b_xml_attr)
    assert rep_xa["verdict"] == "selector_complete_verified"
    assert rep_xa["denominator"]["xml_attribute_count"] == 1
    assert rep_xa["denominator"]["xml_mixed_text_count"] == 1
    assert rep_xa["denominator"]["xml_dropped_count"] == 0
