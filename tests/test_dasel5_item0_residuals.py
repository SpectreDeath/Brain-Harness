"""Permanent negative and benign-control tests for Dasel #5 Item 0 (dasel #4 residuals)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import explicit_format_binding as efb  # noqa: E402
from _compose import record_binding_guard as rbg  # noqa: E402
from _compose import unified_selector as us  # noqa: E402
from _compose.landscape_kg import compile_landscape_graph  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _make_efb_bundle(
    run_id: str = "efb-i0",
    *,
    filename: str = "case-a.json",
    declared_format: str = "json",
    src_text: str = '{"count": 10, "label": "Subject-1"}',
    expected_xml_root: str | None = None,
) -> dict:
    src_dig = us.compute_text_digest(src_text)
    ext = efb.extract_filename_extension(filename)
    ext_fmt, _ = efb._imply_format_from_extension(ext)
    sniff_fmt, sniff_note = efb._sniff_content_shape(src_text)
    docs = [
        efb.build_document_record(
            document_id="doc-1",
            binding_run_id=run_id,
            label="Document doc-1",
            filename=filename,
            declared_format=declared_format,
            determination="explicit",
            source_text=src_text,
            source_digest=src_dig,
            expected_digest=src_dig,
            expected_xml_root=expected_xml_root,
            rationale_text="Document doc-1 format binding verified and explicitly declared.",
            recorded_at_utc=T_1,
        )
    ]
    sdgs = [
        efb.build_source_digest_record(
            digest_id="sdg-1", binding_run_id=run_id, document_id="doc-1",
            source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1,
        )
    ]
    fmts = [
        efb.build_declared_format_record(
            format_record_id="fmt-1", binding_run_id=run_id, document_id="doc-1",
            format_name=declared_format, is_stdlib=(declared_format in efb.STDLIB_FORMATS),
            recorded_at_utc=T_1,
        )
    ]
    dets = [
        efb.build_determination_record(
            determination_id="det-1", binding_run_id=run_id, document_id="doc-1",
            determination="explicit", declared_format=declared_format,
            source_flag="-i", recorded_at_utc=T_1,
        )
    ]
    exts = [
        efb.build_extension_record(
            extension_id="ext-1", binding_run_id=run_id, document_id="doc-1",
            extension=ext, implied_format=ext_fmt,
            matches_declared=(ext_fmt == declared_format if ext_fmt else False),
            recorded_at_utc=T_1,
        )
    ]
    snfs = [
        efb.build_sniff_evidence_record(
            sniff_id="snf-1", binding_run_id=run_id, document_id="doc-1",
            sniffed_format=sniff_fmt, evidence_summary=sniff_note, recorded_at_utc=T_1,
        )
    ]
    shps = [
        efb.build_shape_check_record(
            shape_check_id="shp-1", binding_run_id=run_id, document_id="doc-1",
            declared_format=declared_format, status="clean",
            detail="Shape checked under declared format.", recorded_at_utc=T_1,
        )
    ]
    nods = [
        efb.build_parsed_node_record(
            node_id="nd-1", binding_run_id=run_id, document_id="doc-1",
            path="$", value_type="object", recorded_at_utc=T_1,
        )
    ]
    b_seal = efb.compute_format_binding_seal(
        document_id="doc-1", source_digest=src_dig, declared_format=declared_format, determination="explicit",
    )
    dpvs = [
        efb.build_downstream_provenance_record(
            provenance_id="dpv-1", binding_run_id=run_id, document_id="doc-1",
            downstream_surface="portal_hub", source_digest=src_dig,
            declared_format=declared_format, determination="explicit",
            format_binding_seal=b_seal, has_provenance=True, recorded_at_utc=T_1,
        )
    ]
    inv = efb.build_inventory_record(
        inventory_id="inv-1",
        binding_run_id=run_id,
        recorded_at_utc=T_1,
        expected_document_ids=["doc-1"],
        expected_source_digest_ids=["sdg-1"],
        expected_declared_format_ids=["fmt-1"],
        expected_determination_ids=["det-1"],
        expected_extension_ids=["ext-1"],
        expected_sniff_evidence_ids=["snf-1"],
        expected_shape_check_ids=["shp-1"],
        expected_parsed_node_ids=["nd-1"],
        expected_contradiction_ids=[],
        expected_unknown_format_ids=[],
        expected_config_default_ids=[],
        expected_downstream_provenance_ids=["dpv-1"],
        expected_stale_binding_ids=[],
        zero_contradictions_expected=True,
        zero_unknowns_expected=True,
    )
    return {
        "binding_run_id": run_id,
        "as_of_utc": AS_OF,
        "inventory": inv,
        "documents": docs,
        "source_digests": sdgs,
        "declared_formats": fmts,
        "determinations": dets,
        "extensions": exts,
        "sniff_evidence": snfs,
        "shape_checks": shps,
        "parsed_nodes": nods,
        "contradictions_records": [],
        "unknown_formats": [],
        "config_defaults": [],
        "downstream_provenance": dpvs,
        "stale_bindings": [],
    }


def _make_us_xml_bundle(src_text: str, selector_expr: str = "$.root.item", qid: str = "us-xml-i0") -> dict:
    ast_nodes, err = us.parse_selector_ast(selector_expr, query_id=qid, recorded_at_utc=T_1)
    assert err is None
    doc = us.build_document_record(
        document_id="doc-1", query_id=qid, label="Document doc-1",
        format_id="fmt-1", format_name="xml", source_text=src_text,
        rationale_text="Document doc-1 selector query verified and reconciled for declared format.",
        recorded_at_utc=T_1,
    )
    fmt = us.build_format_record(
        format_id="fmt-1", query_id=qid, format_name="xml",
        parser_kind="stdlib", recorded_at_utc=T_1,
    )
    mat = us.build_matched_path_record(
        match_id="mat-1", query_id=qid, document_id="doc-1",
        path="$.root.item", value_type="str", recorded_at_utc=T_1,
    )
    inv = us.build_inventory_record(
        inventory_id="inv-1", query_id=qid, recorded_at_utc=T_1,
        expected_document_ids=["doc-1"], expected_format_ids=["fmt-1"],
        expected_ast_node_ids=[n["node_id"] for n in ast_nodes],
        expected_matched_path_ids=["mat-1"],
        expected_missing_ids=[], expected_null_ids=[], expected_empty_ids=[],
        expected_wrong_type_ids=[], expected_duplicate_key_ids=[],
        expected_ambiguous_match_ids=[], expected_parse_failure_ids=[],
        expected_stale_digest_ids=[], zero_buckets_expected=True,
    )
    return {
        "query_id": qid,
        "selector_expr": selector_expr,
        "as_of_utc": AS_OF,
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
    }


def test_item0_1_landscape_fresh_and_efb_nested_labels_blocked() -> None:
    checked_graph = json.loads((_REPO_ROOT / "cards" / "landscape_graph.json").read_text(encoding="utf-8"))
    live_graph = compile_landscape_graph(_REPO_ROOT)
    assert live_graph["landscape_sha256"] == checked_graph["landscape_sha256"]

    # Resealed Quantum Banana in nested EFB identity fields stays blocked/unknown.
    base = _make_efb_bundle()
    assert efb.evaluate_explicit_format_binding(**base)["verdict"] == "format_binding_complete_verified"

    b1 = copy.deepcopy(base)
    b1["documents"][0]["label"] = "Quantum Banana"
    b1["documents"][0]["document_seal"] = efb.compute_document_seal(b1["documents"][0])
    assert efb.evaluate_explicit_format_binding(**b1)["verdict"] != "format_binding_complete_verified"

    b2 = copy.deepcopy(base)
    b2["downstream_provenance"][0]["downstream_surface"] = "Quantum Banana"
    b2["downstream_provenance"][0]["provenance_seal"] = efb.compute_downstream_provenance_seal(b2["downstream_provenance"][0])
    assert efb.evaluate_explicit_format_binding(**b2)["verdict"] != "format_binding_complete_verified"


def test_item0_2_generic_guard_novel_fields_and_closed_set_enforcement() -> None:
    novel_fields = (
        # Named in dasel4-check / brief
        "owner_name", "custodian_id", "signoff_by", "attested_by",
        "responsible_party", "board_title", "heading", "caption",
        # Unlisted / rotated novel names
        "steward_entry", "endorser_tag", "masthead_copy", "rubric_note",
        "signatory_ref", "arbiter_code", "kicker_text", "xyzzy_metadata",
    )
    for fname in novel_fields:
        for bad_val in ("Quantum Banana", "maybe verified", "not valid", "TODO", "allegedly clean"):
            rec = {
                "items": [
                    {
                        "item_id": "alpha-1",
                        "description": "Primary alpha verification record",
                        fname: bad_val,
                    }
                ]
            }
            v, fs, _, _ = rbg.guard_favourable_verdict(
                surface="doc_roundtrip_fidelity",
                candidate_verdict="complete_fidelity_verified",
                records=rec,
            )
            assert v != "complete_fidelity_verified", f"novel field leaked: {fname}={bad_val!r}"
            assert fs

    # Closed-set declared_fields rejects ANY undeclared key regardless of benign-looking value.
    rec_extra = {"items": [{"item_id": "alpha-1", "extra_field": "clean"}]}
    v_closed, fs_closed, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=rec_extra,
        declared_fields={"items": frozenset({"item_id"})},
    )
    assert v_closed == "unknown_incomplete"
    assert any(f.reason == "undeclared_field" and f.field == "extra_field" for f in fs_closed)

    # Benign control: exact closed set passes cleanly.
    rec_ok = {"items": [{"item_id": "alpha-1"}]}
    v_ok, fs_ok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=rec_ok,
        declared_fields={"items": frozenset({"item_id"})},
    )
    assert v_ok == "complete_fidelity_verified"
    assert fs_ok == []


def test_item0_3_efb_shape_checks_detail_and_sniff_summary_bound() -> None:
    base = _make_efb_bundle()
    assert efb.evaluate_explicit_format_binding(**base)["verdict"] == "format_binding_complete_verified"

    for bad_val in ("Quantum Banana", "maybe clean", "not checked", "TODO"):
        mut_sh = copy.deepcopy(base)
        mut_sh["shape_checks"][0]["detail"] = bad_val
        mut_sh["shape_checks"][0]["shape_check_seal"] = efb.compute_shape_check_seal(mut_sh["shape_checks"][0])
        assert efb.evaluate_explicit_format_binding(**mut_sh)["verdict"] != "format_binding_complete_verified", bad_val

        mut_sn = copy.deepcopy(base)
        mut_sn["sniff_evidence"][0]["evidence_summary"] = bad_val
        mut_sn["sniff_evidence"][0]["sniff_seal"] = efb.compute_sniff_evidence_seal(mut_sn["sniff_evidence"][0])
        assert efb.evaluate_explicit_format_binding(**mut_sn)["verdict"] != "format_binding_complete_verified", bad_val


def test_item0_4_xml_constructs_never_silently_dropped_and_secrets_redacted() -> None:
    # Benign controls: comment/PI-free XML (with or without utf-8 decl) completes with dropped_count == 0.
    for clean_xml in (
        "<root><item>alpha</item></root>",
        '<?xml version="1.0" encoding="utf-8"?><root><item>alpha</item></root>',
    ):
        b_us = _make_us_xml_bundle(clean_xml)
        r_us = us.evaluate_unified_selector(**b_us)
        assert r_us["verdict"] == "selector_complete_verified"
        assert r_us["denominator"]["xml_dropped_count"] == 0

        b_efb = _make_efb_bundle(filename="case-a.xml", declared_format="xml", src_text=clean_xml, expected_xml_root="root")
        r_efb = efb.evaluate_explicit_format_binding(**b_efb)
        assert r_efb["verdict"] == "format_binding_complete_verified"
        assert r_efb["denominator"]["xml_dropped_count"] == 0
        assert r_efb["denominator"]["xml_constructs_reconciled"] is True

    # Comments, processing instructions, CDATA, and namespace declarations MUST count as named dropped constructs
    # and demote both unified_selector and explicit_format_binding to partial (never complete!).
    lossy_xmls = (
        ("comment", "<root><!-- hidden note --><item>alpha</item></root>"),
        ("processing_instruction", '<root><?target option="1"?><item>alpha</item></root>'),
        ("cdata", "<root><item><![CDATA[alpha]]></item></root>"),
        ("namespace_decl", '<root xmlns:x="http://example.com/x"><item>alpha</item></root>'),
    )
    for expected_kind, xml_src in lossy_xmls:
        b_us = _make_us_xml_bundle(xml_src, qid=f"us-{expected_kind}")
        r_us = us.evaluate_unified_selector(**b_us)
        assert r_us["verdict"] == "partial_selector_buckets", expected_kind
        assert r_us["denominator"]["xml_dropped_count"] >= 1, expected_kind
        d0 = r_us["document_results"][0]
        assert d0["xml_constructs_reconciled"] is True
        assert d0["xml_constructs_present"] == d0["xml_constructs_represented"] + d0["xml_dropped_count"]
        assert any(c["kind"] == expected_kind for c in d0["xml_dropped_constructs"]), expected_kind

        b_efb = _make_efb_bundle(
            run_id=f"efb-{expected_kind}", filename="case-a.xml", declared_format="xml",
            src_text=xml_src, expected_xml_root="root",
        )
        r_efb = efb.evaluate_explicit_format_binding(**b_efb)
        assert r_efb["verdict"] == "partial_format_binding", expected_kind
        assert r_efb["denominator"]["xml_dropped_count"] >= 1, expected_kind
        assert r_efb["denominator"]["xml_constructs_reconciled"] is True
        assert r_efb["denominator"]["xml_constructs_present"] == (
            r_efb["denominator"]["xml_constructs_represented"] + r_efb["denominator"]["xml_dropped_count"]
        )
        assert any(c["kind"] == expected_kind for c in r_efb["documents"][0]["xml_dropped_constructs"]), expected_kind

    # Secret-shaped comment and PI content MUST be redacted and refused (never echoed unredacted!).
    fake_secret = "sk-" + "A1B2C3D4" * 4
    sec_xmls = (
        f"<root><!-- api_key={fake_secret} --><item>alpha</item></root>",
        f'<root><?auth token="{fake_secret}"?><item>alpha</item></root>',
    )
    for idx, sxml in enumerate(sec_xmls):
        b_us = _make_us_xml_bundle(sxml, qid=f"us-sec-{idx}")
        r_us = us.evaluate_unified_selector(**b_us)
        assert r_us["verdict"] == "blocked_selector_violation"
        assert fake_secret not in json.dumps(r_us)
        assert r_us["document_results"][0]["xml_redacted_construct_count"] >= 1

        b_efb = _make_efb_bundle(
            run_id=f"efb-sec-{idx}", filename="case-a.xml", declared_format="xml",
            src_text=sxml, expected_xml_root="root",
        )
        r_efb = efb.evaluate_explicit_format_binding(**b_efb)
        assert r_efb["verdict"] == "blocked_format_binding_violation"
        assert fake_secret not in json.dumps(r_efb)
        assert r_efb["denominator"]["xml_redacted_construct_count"] >= 1
