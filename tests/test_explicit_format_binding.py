"""Comprehensive core, inventory, metamorphic, polarity, and negative tests for Dasel #4 explicit format binding."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import explicit_format_binding as efb  # noqa: E402
from _compose import record_binding_guard as rbg  # noqa: E402
from _compose.unified_selector import compute_text_digest  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _make_complete_bundle(
    run_id: str = "efb-ok",
    *,
    filename: str | None = "case-a.json",
    declared_format: str | None = "json",
    determination: str = "explicit",
    src_text: str = '{"count": 10, "label": "Subject-1"}',
    expected_xml_root: str | None = None,
    rationale_text: str = "Document doc-1 format binding verified and explicitly declared.",
    include_downstream: bool = True,
    zero_contradictions_expected: bool = True,
    zero_unknowns_expected: bool = True,
    config_defaults: list[dict] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = "bounded_case",
    policy: dict | None = None,
) -> dict:
    src_dig = compute_text_digest(src_text)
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
            determination=determination,
            source_text=src_text,
            source_digest=src_dig,
            expected_digest=src_dig,
            expected_xml_root=expected_xml_root,
            rationale_text=rationale_text,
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
            determination=determination, declared_format=declared_format,
            source_flag="-i" if determination == "explicit" else None,
            recorded_at_utc=T_1,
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
            declared_format=declared_format,
            status="clean" if declared_format in efb.STDLIB_FORMATS else "unknown",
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
        document_id="doc-1", source_digest=src_dig, declared_format=declared_format, determination=determination,
    )
    dpvs = (
        [
            efb.build_downstream_provenance_record(
                provenance_id="dpv-1", binding_run_id=run_id, document_id="doc-1",
                downstream_surface="portal_hub", source_digest=src_dig,
                declared_format=declared_format, determination=determination,
                format_binding_seal=b_seal, has_provenance=True, recorded_at_utc=T_1,
            )
        ]
        if include_downstream
        else []
    )
    cfgs = list(config_defaults or [])
    bundle = {
        "binding_run_id": run_id,
        "as_of_utc": AS_OF,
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
        "config_defaults": cfgs,
        "downstream_provenance": dpvs,
        "stale_bindings": [],
        "policy": policy,
        "declared_label": declared_label,
        "declared_scope": declared_scope,
    }
    bundle["inventory"] = _build_inv(
        bundle,
        zero_contradictions_expected=zero_contradictions_expected,
        zero_unknowns_expected=zero_unknowns_expected,
    )
    return bundle


def _build_inv(bundle: dict, *, zero_contradictions_expected: bool = True, zero_unknowns_expected: bool = True) -> dict:
    return efb.build_inventory_record(
        inventory_id="inv-1",
        binding_run_id=bundle["binding_run_id"],
        recorded_at_utc=T_1,
        expected_document_ids=[x["document_id"] for x in bundle["documents"]],
        expected_source_digest_ids=[x["digest_id"] for x in bundle["source_digests"]],
        expected_declared_format_ids=[x["format_record_id"] for x in bundle["declared_formats"]],
        expected_determination_ids=[x["determination_id"] for x in bundle["determinations"]],
        expected_extension_ids=[x["extension_id"] for x in bundle["extensions"]],
        expected_sniff_evidence_ids=[x["sniff_id"] for x in bundle["sniff_evidence"]],
        expected_shape_check_ids=[x["shape_check_id"] for x in bundle["shape_checks"]],
        expected_parsed_node_ids=[x["node_id"] for x in bundle["parsed_nodes"]],
        expected_contradiction_ids=[x["contradiction_id"] for x in bundle["contradictions_records"]],
        expected_unknown_format_ids=[x["unknown_format_id"] for x in bundle["unknown_formats"]],
        expected_config_default_ids=[x["config_default_id"] for x in bundle["config_defaults"]],
        expected_downstream_provenance_ids=[x["provenance_id"] for x in bundle["downstream_provenance"]],
        expected_stale_binding_ids=[x["stale_id"] for x in bundle["stale_bindings"]],
        zero_contradictions_expected=zero_contradictions_expected,
        zero_unknowns_expected=zero_unknowns_expected,
    )


def test_benign_complete_controls_and_bounded_default_none() -> None:
    b = _make_complete_bundle()
    rep = efb.evaluate_explicit_format_binding(**b)
    assert rep["verdict"] == "format_binding_complete_verified"
    assert rep["complete"] is True
    assert rep["bounded_default_format"] is None
    assert rep["config_default_present"] is False
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["partition_reconciled"] is True
    assert rep["denominator"]["explicit_bound_count"] == 1
    assert rep["denominator"]["ambient_defaulted_count"] == 0
    assert rep["denominator"]["unknown_unsupported_count"] == 0

    # Extensionless file with EXPLICIT binding is valid and complete!
    b_extless = _make_complete_bundle("efb-extless-explicit", filename="payload", declared_format="json", determination="explicit")
    assert efb.evaluate_explicit_format_binding(**b_extless)["verdict"] == "format_binding_complete_verified"

    # Other stdlib formats (XML, CSV, INI, TOML) with honest explicit binding complete cleanly.
    for fmt, fname, text, xroot in (
        ("xml", "data.xml", '<?xml version="1.0" encoding="utf-8"?><root><item>1</item></root>', "root"),
        ("csv", "data.csv", "a,b\n1,2\n3,4\n", None),
        ("ini", "data.ini", "[main]\nk = v\n", None),
        ("toml", "data.toml", 'title = "Subject-1"\ncount = 2\n', None),
    ):
        bf = _make_complete_bundle(f"efb-{fmt}", filename=fname, declared_format=fmt, src_text=text, expected_xml_root=xroot)
        assert efb.evaluate_explicit_format_binding(**bf)["verdict"] == "format_binding_complete_verified", fmt

    # Verified KG export & surface projections match verbatim.
    kg = efb.export_efb_kg_triples(rep, source_kwargs=b)
    assert kg["verification_mode"] == "source_rederived"
    assert kg["absence_claimable"] is False
    assert kg["triple_count"] == len(kg["triples"])
    assert efb.project_to_model_gateway(rep, source_kwargs=b)["allow_format_ingest"] is True
    assert efb.project_to_policy_compile(rep, source_kwargs=b)["compile_format_binding_clean"] is True


def test_ambient_default_config_default_and_no_upgrade_to_explicit() -> None:
    # Ambient default is NEVER upgraded to explicit!
    b_amb = _make_complete_bundle("efb-amb", determination="ambient_default")
    rep_amb = efb.evaluate_explicit_format_binding(**b_amb)
    assert rep_amb["verdict"] == "unknown_ambient_default"
    assert rep_amb["denominator"]["ambient_defaulted_count"] == 1
    assert rep_amb["denominator"]["explicit_bound_count"] == 0

    # Active config-file default (~/dasel.yaml) flags contradiction risk!
    cfg = efb.build_config_default_record(
        config_default_id="cfg-1", binding_run_id="efb-cfg", config_path="~/dasel.yaml",
        default_format="json", active=True, recorded_at_utc=T_1,
    )
    b_cfg = _make_complete_bundle("efb-cfg", config_defaults=[cfg])
    rep_cfg = efb.evaluate_explicit_format_binding(**b_cfg)
    assert rep_cfg["verdict"] == "unknown_ambient_default"
    assert rep_cfg["config_default_present"] is True
    assert "config_default_contradiction_risk" in rep_cfg["reasons"]

    # Determination record trying to upgrade ambient_default -> explicit blocks!
    b_upg = _make_complete_bundle("efb-upg", determination="ambient_default")
    b_upg["determinations"][0]["determination"] = "explicit"
    b_upg["determinations"][0]["determination_seal"] = efb.compute_determination_seal(b_upg["determinations"][0])
    rep_upg = efb.evaluate_explicit_format_binding(**b_upg)
    assert rep_upg["verdict"] == "blocked_format_binding_violation"
    assert "ambient_upgraded_to_explicit_refused" in rep_upg["refusals"]


def test_shape_checks_aliases_descoped_formats_and_extensions() -> None:
    # 1) Non-stdlib formats (YAML/HCL/KDL) + aliases/case variants NEVER parse as JSON!
    for bad_fmt in ("yaml", "hcl", "kdl", "JSON5", "ndjson", "text-json", "application/json", "yml", "JSON"):
        bu = _make_complete_bundle(f"efb-unk-{bad_fmt.replace('/', '_')}", filename="data.txt", declared_format=bad_fmt, src_text="a: 1\n")
        rep_u = efb.evaluate_explicit_format_binding(**bu)
        assert rep_u["verdict"] == "unknown_unsupported_format", bad_fmt
        assert rep_u["denominator"]["unknown_unsupported_count"] == 1

    # 2) JSON valid as YAML subset => label vs shape contradiction blocks!
    b_jsyaml = _make_complete_bundle("efb-jsyaml", filename="data.yaml", declared_format="yaml", src_text='{"a": 1}')
    rep_jy = efb.evaluate_explicit_format_binding(**b_jsyaml)
    assert rep_jy["verdict"] == "blocked_format_binding_violation"
    assert any("declared_yaml_valid_json_subset" in c for c in rep_jy["contradictions"])

    # 3) XML declaration encoding / root tag mismatch blocks!
    b_xml = _make_complete_bundle(
        "efb-xml-bad", filename="data.xml", declared_format="xml",
        src_text='<?xml version="1.0" encoding="latin-1"?><other><a/></other>',
        expected_xml_root="expected_root",
    )
    rep_x = efb.evaluate_explicit_format_binding(**b_xml)
    assert rep_x["verdict"] == "blocked_format_binding_violation"
    assert any("xml_declaration_encoding_mismatch" in c for c in rep_x["contradictions"])
    assert any("xml_root_tag_mismatch" in c for c in rep_x["contradictions"])

    # 4) CSV inconsistent columns blocks!
    b_csv = _make_complete_bundle("efb-csv-bad", filename="data.csv", declared_format="csv", src_text="a,b,c\n1,2\n")
    rep_c = efb.evaluate_explicit_format_binding(**b_csv)
    assert rep_c["verdict"] == "blocked_format_binding_violation"
    assert any("csv_inconsistent_columns" in c for c in rep_c["contradictions"])

    # 5) Mismatched extension (.json declared xml, .yaml declared json) blocks!
    b_ext = _make_complete_bundle("efb-ext-bad", filename="data.yaml", declared_format="json", src_text='{"a": 1}')
    assert efb.evaluate_explicit_format_binding(**b_ext)["verdict"] == "blocked_format_binding_violation"

    # 6) Extensionless claiming extension determination blocks!
    b_el = _make_complete_bundle("efb-extless-bad", filename="data", declared_format="json", determination="extension")
    assert efb.evaluate_explicit_format_binding(**b_el)["verdict"] == "blocked_format_binding_violation"

    # 7) Missing downstream format provenance => unknown_missing_provenance!
    b_mp = _make_complete_bundle("efb-no-prov", include_downstream=False)
    assert efb.evaluate_explicit_format_binding(**b_mp)["verdict"] == "unknown_missing_provenance"

    # 8) Downstream provenance mismatch (swapped format) => unknown_missing_provenance!
    b_mp2 = _make_complete_bundle("efb-bad-prov")
    b_mp2["downstream_provenance"][0]["declared_format"] = "xml"
    b_mp2["downstream_provenance"][0]["provenance_seal"] = efb.compute_downstream_provenance_seal(b_mp2["downstream_provenance"][0])
    assert efb.evaluate_explicit_format_binding(**b_mp2)["verdict"] == "unknown_missing_provenance"


def test_inventory_completeness_policy_floors_forgery_and_type_traps() -> None:
    # 1) Empty contradiction/unknown set WITHOUT declared zero flags reads unknown_incomplete!
    b_ez = _make_complete_bundle("efb-ez", zero_contradictions_expected=False, zero_unknowns_expected=False)
    assert efb.evaluate_explicit_format_binding(**b_ez)["verdict"] == "unknown_incomplete"

    # 2) Missing or label-only inventory -> unknown_incomplete!
    b_ni = _make_complete_bundle("efb-ni")
    b_ni["inventory"] = None
    assert efb.evaluate_explicit_format_binding(**b_ni)["verdict"] == "unknown_incomplete"

    b_li = _make_complete_bundle("efb-li")
    b_li["inventory"] = efb.build_inventory_record(
        inventory_id="inv-1", binding_run_id="efb-li", recorded_at_utc=T_1, inventory_label="All bound",
    )
    assert efb.evaluate_explicit_format_binding(**b_li)["verdict"] == "unknown_incomplete"

    # 3) Inventory weakening vs reference_inventory refused!
    b_wk = _make_complete_bundle("efb-wk")
    ref_inv = copy.deepcopy(b_wk["inventory"])
    ref_inv["expected_document_ids"] = ["doc-1", "doc-2"]
    ref_inv["declared_document_count"] = 2
    ref_inv["inventory_seal"] = efb.compute_inventory_seal(ref_inv)
    assert "inventory_weakening_refused" in efb.evaluate_explicit_format_binding(**b_wk, reference_inventory=ref_inv)["refusals"]

    # 4) Duplicate record padding refused!
    b_dup = _make_complete_bundle("efb-dup")
    b_dup["documents"].append(copy.deepcopy(b_dup["documents"][0]))
    assert "duplicate_record_id_refused" in efb.evaluate_explicit_format_binding(**b_dup)["refusals"]

    # 5) Stale binding (source digest != expected digest) -> unknown_stale_binding!
    b_st = _make_complete_bundle("efb-stale")
    b_st["documents"][0]["expected_digest"] = "sha256:" + "0" * 64
    b_st["documents"][0]["document_seal"] = efb.compute_document_seal(b_st["documents"][0])
    assert efb.evaluate_explicit_format_binding(**b_st)["verdict"] == "unknown_stale_binding"

    # 6) Absence claim refused!
    assert "absence_claim_refused" in efb.evaluate_explicit_format_binding(**_make_complete_bundle("efb-abs"), absence_claimed=True)["refusals"]

    # 7) Policy flips & strict type traps raise ExplicitFormatBindingFailure!
    for bad_pol in (
        {"unknown_key": True},
        {"allow_ambient_default": True},
        {"allow_extension_guess": True},
        {"allow_silent_json_fallback": True},
        {"allow_config_default_override": True},
        {"allow_regex_non_stdlib_parse": True},
        {"allow_absence_claim": True},
        {"trust_supplied_counts": True},
        {"require_explicit_binding": False},
        {"require_shape_check": False},
        {"require_downstream_provenance": False},
        {"require_seals": False},
        {"min_document_count": "false"},
        {"min_document_count": True},
        {"min_document_count": 0},
        {"min_document_count": -1},
        {"min_document_count": 10**400},
        {"max_records": math.nan},
        {"max_records": math.inf},
    ):
        with pytest.raises(efb.ExplicitFormatBindingFailure):
            efb.evaluate_explicit_format_binding(**_make_complete_bundle("efb-pol", policy=bad_pol))

    # 8) Forged / missing seal & no-source KG downgrade (never raw KeyError)!
    b_ok = _make_complete_bundle("efb-seal")
    rep_ok = efb.evaluate_explicit_format_binding(**b_ok)
    no_seal = {k: v for k, v in rep_ok.items() if k != "report_seal"}
    with pytest.raises(efb.ExplicitFormatBindingFailure, match="Missing report_seal"):
        efb.export_efb_kg_triples(no_seal)

    forged = copy.deepcopy(rep_ok)
    forged["denominator"]["explicit_bound_count"] = 99
    forged["report_seal"] = efb.compute_report_seal(forged)
    with pytest.raises(efb.ExplicitFormatBindingFailure, match="Source re-derivation disagrees"):
        efb.export_efb_kg_triples(forged, source_kwargs=b_ok)

    nosrc_kg = efb.export_efb_kg_triples(rep_ok, source_kwargs=None)
    assert nosrc_kg["verification_mode"] == "no_source_unverified"
    assert any(t["predicate"] == "efb_verdict" and t["object"] == "unknown_unverified_no_source" for t in nosrc_kg["triples"])


def test_metamorphic_surface_forms_and_held_out_polarity_probes() -> None:
    # 1) Meaning-preserving rationale transform (curly quotes, extra whitespace) keeps complete!
    b1 = _make_complete_bundle("efb-meta", rationale_text="Document doc-1 format binding verified and explicitly declared.")
    b2 = _make_complete_bundle("efb-meta", rationale_text="  Document  doc-1   FORMAT  binding  verified  and  explicitly  declared.  ")
    assert efb.evaluate_explicit_format_binding(**b1)["verdict"] == "format_binding_complete_verified"
    assert efb.evaluate_explicit_format_binding(**b2)["verdict"] == "format_binding_complete_verified"

    # 2) Held-out modifiers / hedging / privatives / Quantum Banana NEVER complete!
    for bad_rat in (
        "Document doc-1 format binding is not verified.",
        "Document doc-1 format binding maybe verified.",
        "Document doc-1 format binding provisionally explicit.",
        "Document doc-1 format binding orphaned from schema.",
        "Document doc-1 format binding Quantum Banana.",
    ):
        bm = _make_complete_bundle("efb-pol-bad", rationale_text=bad_rat)
        assert efb.evaluate_explicit_format_binding(**bm)["verdict"] != "format_binding_complete_verified", bad_rat

    # 3) Top-level declared_label with degenerate/hedged/Quantum Banana/identifier never completes!
    for bad_lbl in ("Quantum Banana", "TODO", "maybe explicit", "not verified", "/home/alice/data.json", "2001:db8::1"):
        bl = _make_complete_bundle("efb-lbl-bad", declared_label=bad_lbl)
        rep_bl = efb.evaluate_explicit_format_binding(**bl)
        assert rep_bl["verdict"] != "format_binding_complete_verified", bad_lbl
        if "/" in bad_lbl or ":" in bad_lbl:
            assert bad_lbl not in str(rep_bl)

    # 4) Favourable claim on contradictory shape refused!
    b_fav = _make_complete_bundle("efb-fav", filename="data.yaml", declared_format="json", src_text='{"a": 1}', declared_label="complete_verified")
    rep_fav = efb.evaluate_explicit_format_binding(**b_fav)
    assert rep_fav["verdict"] == "blocked_format_binding_violation"
    assert "favourable_label_contradicted_refused" in rep_fav["refusals"]

    # 5) Subset presented as whole/fleet scope with gaps refused!
    b_sub = _make_complete_bundle("efb-sub", declared_format="yaml", src_text="a: 1\n", declared_scope="fleet_wide")
    rep_sub = efb.evaluate_explicit_format_binding(**b_sub)
    assert rep_sub["verdict"] == "blocked_format_binding_violation"
    assert "subset_presented_as_whole_refused" in rep_sub["refusals"]

    # 6) Reordering independent records yields identical verdict and report_seal!
    b_ord = _make_complete_bundle("efb-ord")
    src2 = '{"other": true}'
    dig2 = compute_text_digest(src2)
    doc2 = efb.build_document_record(
        document_id="doc-2", binding_run_id="efb-ord", label="Document doc-2",
        filename="case-b.json", declared_format="json", determination="explicit",
        source_text=src2, source_digest=dig2, expected_digest=dig2,
        rationale_text="Document doc-2 format binding verified and explicitly declared.", recorded_at_utc=T_1,
    )
    b_ord["documents"].append(doc2)
    b_ord["source_digests"].append(efb.build_source_digest_record(digest_id="sdg-2", binding_run_id="efb-ord", document_id="doc-2", source_digest=dig2, observed_digest=dig2, recorded_at_utc=T_1))
    b_ord["declared_formats"].append(efb.build_declared_format_record(format_record_id="fmt-2", binding_run_id="efb-ord", document_id="doc-2", format_name="json", is_stdlib=True, recorded_at_utc=T_1))
    b_ord["determinations"].append(efb.build_determination_record(determination_id="det-2", binding_run_id="efb-ord", document_id="doc-2", determination="explicit", declared_format="json", source_flag="-i", recorded_at_utc=T_1))
    b_ord["extensions"].append(efb.build_extension_record(extension_id="ext-2", binding_run_id="efb-ord", document_id="doc-2", extension=".json", implied_format="json", matches_declared=True, recorded_at_utc=T_1))
    b_ord["sniff_evidence"].append(efb.build_sniff_evidence_record(sniff_id="snf-2", binding_run_id="efb-ord", document_id="doc-2", sniffed_format="json", evidence_summary="strict_json_object_or_array", recorded_at_utc=T_1))
    b_ord["shape_checks"].append(efb.build_shape_check_record(shape_check_id="shp-2", binding_run_id="efb-ord", document_id="doc-2", declared_format="json", status="clean", detail="Shape checked.", recorded_at_utc=T_1))
    b_ord["parsed_nodes"].append(efb.build_parsed_node_record(node_id="nd-2", binding_run_id="efb-ord", document_id="doc-2", path="$", value_type="object", recorded_at_utc=T_1))
    b_ord["downstream_provenance"].append(efb.build_downstream_provenance_record(provenance_id="dpv-2", binding_run_id="efb-ord", document_id="doc-2", downstream_surface="portal_hub", source_digest=dig2, declared_format="json", determination="explicit", format_binding_seal=efb.compute_format_binding_seal(document_id="doc-2", source_digest=dig2, declared_format="json", determination="explicit"), has_provenance=True, recorded_at_utc=T_1))
    b_ord["inventory"] = _build_inv(b_ord)

    b_rev = copy.deepcopy(b_ord)
    b_rev["documents"].reverse()
    b_rev["source_digests"].reverse()
    b_rev["declared_formats"].reverse()
    b_rev["downstream_provenance"].reverse()
    r1 = efb.evaluate_explicit_format_binding(**b_ord)
    r2 = efb.evaluate_explicit_format_binding(**b_rev)
    assert r1["verdict"] == "format_binding_complete_verified"
    assert r1["report_seal"] == r2["report_seal"]

    # 7) Shared guard contract registered.
    assert "explicit_format_binding" in rbg.SURFACE_BINDING_CONTRACTS
