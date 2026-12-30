"""Deterministic offline fixture synthesizer for Dasel #4 explicit format binding.

Generates ``harness-portal-hub/fixtures/explicit_format_binding_manifest.json``
with 6 honest generic cases covering:
1. ``efb-a-complete`` — explicit JSON, full 13 inventories, clean shape, valid downstream provenance
2. ``efb-b-partial-mixed`` — 1 explicit JSON + 1 extension-bound JSON (partial)
3. ``efb-c-unknown-yaml`` — de-scoped YAML format (unknown_unsupported_format)
4. ``efb-d-unknown-ambient-default`` — ambient_default + active config default (unknown_ambient_default)
5. ``efb-e-unknown-missing-prov`` — explicit JSON missing downstream provenance (unknown_missing_provenance)
6. ``efb-f-blocked-shape-contra`` — declared ``yaml`` containing JSON subset (blocked_format_binding_violation)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import explicit_format_binding as efb
from .unified_selector import compute_text_digest

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _build_inv(
    run_id: str,
    *,
    docs: list[dict[str, Any]],
    sdgs: list[dict[str, Any]],
    fmts: list[dict[str, Any]],
    dets: list[dict[str, Any]],
    exts: list[dict[str, Any]],
    snfs: list[dict[str, Any]],
    shps: list[dict[str, Any]],
    nods: list[dict[str, Any]],
    cnts: list[dict[str, Any]],
    unks: list[dict[str, Any]],
    cfgs: list[dict[str, Any]],
    dpvs: list[dict[str, Any]],
    stls: list[dict[str, Any]],
    zero_contradictions_expected: bool = True,
    zero_unknowns_expected: bool = True,
) -> dict[str, Any]:
    return efb.build_inventory_record(
        inventory_id="inv-1",
        binding_run_id=run_id,
        recorded_at_utc=T_1,
        expected_document_ids=[x["document_id"] for x in docs],
        expected_source_digest_ids=[x["digest_id"] for x in sdgs],
        expected_declared_format_ids=[x["format_record_id"] for x in fmts],
        expected_determination_ids=[x["determination_id"] for x in dets],
        expected_extension_ids=[x["extension_id"] for x in exts],
        expected_sniff_evidence_ids=[x["sniff_id"] for x in snfs],
        expected_shape_check_ids=[x["shape_check_id"] for x in shps],
        expected_parsed_node_ids=[x["node_id"] for x in nods],
        expected_contradiction_ids=[x["contradiction_id"] for x in cnts],
        expected_unknown_format_ids=[x["unknown_format_id"] for x in unks],
        expected_config_default_ids=[x["config_default_id"] for x in cfgs],
        expected_downstream_provenance_ids=[x["provenance_id"] for x in dpvs],
        expected_stale_binding_ids=[x["stale_id"] for x in stls],
        zero_contradictions_expected=zero_contradictions_expected,
        zero_unknowns_expected=zero_unknowns_expected,
    )


def _std_doc_records(
    run_id: str,
    did: str,
    idx: int,
    *,
    filename: str | None,
    declared_format: str | None,
    determination: str,
    src_text: str,
    include_downstream: bool = True,
    shape_status: str | None = None,
) -> dict[str, Any]:
    src_dig = compute_text_digest(src_text)
    ext = efb.extract_filename_extension(filename)
    ext_fmt, _ = efb._imply_format_from_extension(ext)
    sniff_fmt, sniff_note = efb._sniff_content_shape(src_text)
    eff_shape = shape_status or ("clean" if declared_format in efb.STDLIB_FORMATS else "unknown")
    doc = efb.build_document_record(
        document_id=did,
        binding_run_id=run_id,
        label=f"Document {did}",
        filename=filename,
        declared_format=declared_format,
        determination=determination,
        source_text=src_text,
        source_digest=src_dig,
        expected_digest=src_dig,
        rationale_text=f"Document {did} format binding verified and explicitly declared.",
        recorded_at_utc=T_1,
    )
    sdg = efb.build_source_digest_record(
        digest_id=f"sdg-{idx}", binding_run_id=run_id, document_id=did,
        source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1,
    )
    fmt = efb.build_declared_format_record(
        format_record_id=f"fmt-{idx}", binding_run_id=run_id, document_id=did,
        format_name=declared_format, is_stdlib=(declared_format in efb.STDLIB_FORMATS),
        recorded_at_utc=T_1,
    )
    det = efb.build_determination_record(
        determination_id=f"det-{idx}", binding_run_id=run_id, document_id=did,
        determination=determination, declared_format=declared_format,
        source_flag="-i" if determination == "explicit" else None,
        recorded_at_utc=T_1,
    )
    exr = efb.build_extension_record(
        extension_id=f"ext-{idx}", binding_run_id=run_id, document_id=did,
        extension=ext, implied_format=ext_fmt,
        matches_declared=(ext_fmt == declared_format if ext_fmt else False),
        recorded_at_utc=T_1,
    )
    snf = efb.build_sniff_evidence_record(
        sniff_id=f"snf-{idx}", binding_run_id=run_id, document_id=did,
        sniffed_format=sniff_fmt, evidence_summary=sniff_note, recorded_at_utc=T_1,
    )
    shp = efb.build_shape_check_record(
        shape_check_id=f"shp-{idx}", binding_run_id=run_id, document_id=did,
        declared_format=declared_format, status=eff_shape,
        detail="Shape checked under declared format.", recorded_at_utc=T_1,
    )
    nod = efb.build_parsed_node_record(
        node_id=f"nd-{idx}", binding_run_id=run_id, document_id=did,
        path="$", value_type="object" if declared_format in efb.STDLIB_FORMATS else "unknown",
        recorded_at_utc=T_1,
    )
    b_seal = efb.compute_format_binding_seal(
        document_id=did, source_digest=src_dig, declared_format=declared_format, determination=determination,
    )
    dpv = (
        efb.build_downstream_provenance_record(
            provenance_id=f"dpv-{idx}", binding_run_id=run_id, document_id=did,
            downstream_surface="portal_hub", source_digest=src_dig,
            declared_format=declared_format, determination=determination,
            format_binding_seal=b_seal, has_provenance=True, recorded_at_utc=T_1,
        )
        if include_downstream
        else None
    )
    return {"doc": doc, "sdg": sdg, "fmt": fmt, "det": det, "ext": exr, "snf": snf, "shp": shp, "nod": nod, "dpv": dpv}


def _pack_case(
    run_id: str,
    surface: str,
    bundles: list[dict[str, Any]],
    *,
    cnts: list[dict[str, Any]] | None = None,
    unks: list[dict[str, Any]] | None = None,
    cfgs: list[dict[str, Any]] | None = None,
    stls: list[dict[str, Any]] | None = None,
    zero_contradictions_expected: bool = True,
    zero_unknowns_expected: bool = True,
) -> dict[str, Any]:
    docs = [b["doc"] for b in bundles]
    sdgs = [b["sdg"] for b in bundles]
    fmts = [b["fmt"] for b in bundles]
    dets = [b["det"] for b in bundles]
    exts = [b["ext"] for b in bundles]
    snfs = [b["snf"] for b in bundles]
    shps = [b["shp"] for b in bundles]
    nods = [b["nod"] for b in bundles]
    dpvs = [b["dpv"] for b in bundles if b["dpv"] is not None]
    cnt_l = list(cnts or [])
    unk_l = list(unks or [])
    cfg_l = list(cfgs or [])
    stl_l = list(stls or [])
    inv = _build_inv(
        run_id,
        docs=docs, sdgs=sdgs, fmts=fmts, dets=dets, exts=exts, snfs=snfs,
        shps=shps, nods=nods, cnts=cnt_l, unks=unk_l, cfgs=cfg_l, dpvs=dpvs, stls=stl_l,
        zero_contradictions_expected=zero_contradictions_expected,
        zero_unknowns_expected=zero_unknowns_expected,
    )
    return {
        "binding_run_id": run_id,
        "surface": surface,
        "inventory": inv,
        "documents": docs,
        "source_digests": sdgs,
        "declared_formats": fmts,
        "determinations": dets,
        "extensions": exts,
        "sniff_evidence": snfs,
        "shape_checks": shps,
        "parsed_nodes": nods,
        "contradictions_records": cnt_l,
        "unknown_formats": unk_l,
        "config_defaults": cfg_l,
        "downstream_provenance": dpvs,
        "stale_bindings": stl_l,
        "declared_label": None,
        "declared_scope": "bounded_case",
        "absence_claimed": False,
    }


def make_explicit_format_binding_manifest() -> dict[str, Any]:
    c_a = _pack_case(
        "efb-a-complete",
        "portal_hub",
        [_std_doc_records("efb-a-complete", "doc-1", 1, filename="case-a.json", declared_format="json", determination="explicit", src_text='{"count": 10, "label": "Subject-1"}')],
    )
    c_b = _pack_case(
        "efb-b-partial-mixed",
        "portal_hub",
        [
            _std_doc_records("efb-b-partial-mixed", "doc-1", 1, filename="case-b1.json", declared_format="json", determination="explicit", src_text='{"a": 1}'),
            _std_doc_records("efb-b-partial-mixed", "doc-2", 2, filename="case-b2.json", declared_format="json", determination="extension", src_text='{"b": 2}'),
        ],
    )
    c_c = _pack_case(
        "efb-c-unknown-yaml",
        "policy_compile",
        [_std_doc_records("efb-c-unknown-yaml", "doc-1", 1, filename="case-c.yaml", declared_format="yaml", determination="explicit", src_text="name: Subject-1\ncount: 3\n")],
        unks=[efb.build_unknown_format_record(unknown_format_id="unk-1", binding_run_id="efb-c-unknown-yaml", document_id="doc-1", raw_format="yaml", reason="non_stdlib_format_descoped", recorded_at_utc=T_1)],
        zero_unknowns_expected=False,
    )
    c_d = _pack_case(
        "efb-d-unknown-ambient-default",
        "model_gateway",
        [_std_doc_records("efb-d-unknown-ambient-default", "doc-1", 1, filename="case-d.json", declared_format="json", determination="ambient_default", src_text='{"a": 1}')],
        cfgs=[efb.build_config_default_record(config_default_id="cfg-1", binding_run_id="efb-d-unknown-ambient-default", config_path="~/dasel.yaml", default_format="json", active=True, recorded_at_utc=T_1)],
    )
    c_e = _pack_case(
        "efb-e-unknown-missing-prov",
        "portal_hub",
        [_std_doc_records("efb-e-unknown-missing-prov", "doc-1", 1, filename="case-e.json", declared_format="json", determination="explicit", src_text='{"a": 1}', include_downstream=False)],
    )
    c_f = _pack_case(
        "efb-f-blocked-shape-contra",
        "policy_compile",
        [_std_doc_records("efb-f-blocked-shape-contra", "doc-1", 1, filename="case-f.yaml", declared_format="yaml", determination="explicit", src_text='{"a": 1}', shape_status="contradictory")],
        cnts=[efb.build_contradiction_record(contradiction_id="cnt-1", binding_run_id="efb-f-blocked-shape-contra", document_id="doc-1", kind="declared_yaml_contains_json_subset", detail="Declared yaml contains strict JSON subset.", recorded_at_utc=T_1)],
        unks=[efb.build_unknown_format_record(unknown_format_id="unk-1", binding_run_id="efb-f-blocked-shape-contra", document_id="doc-1", raw_format="yaml", reason="non_stdlib_format_descoped", recorded_at_utc=T_1)],
        zero_contradictions_expected=False,
        zero_unknowns_expected=False,
    )
    return {
        "schema": "portal_core.efb_manifest/1",
        "case_id": "Case-ExplicitFormatBinding-1",
        "as_of_utc": AS_OF,
        "node_id": "node-portal-hub-1",
        "notes": "Synthetic generic-label fixture for Dasel #4 explicit format binding across portal_hub, model_gateway, and policy_compile.",
        "cases": [c_a, c_b, c_c, c_d, c_e, c_f],
    }


def write_fixture(path: str | Path | None = None) -> Path:
    dest = (
        Path(path)
        if path is not None
        else Path(__file__).resolve().parents[1] / "harness-portal-hub" / "fixtures" / "explicit_format_binding_manifest.json"
    )
    data = make_explicit_format_binding_manifest()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    return dest


if __name__ == "__main__":
    print(write_fixture())
