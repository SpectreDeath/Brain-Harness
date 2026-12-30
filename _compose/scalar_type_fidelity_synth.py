"""Deterministic offline fixture synthesizer for Dasel #5 scalar type fidelity.

Generates ``harness-portal-hub/fixtures/scalar_type_fidelity_manifest.json``
with 6 honest generic cases covering:
1. ``stf-a-complete`` — unambiguous JSON int/bool/string scalars, full 12 inventories
2. ``stf-b-inferred`` — CSV scalar under declared schema, labelled ``inferred`` (never upgraded to ``declared``)
3. ``stf-c-partial-ambig`` — CSV ``yes``/``no`` preserved as ambiguous string (not bound field)
4. ``stf-d-partial-lossy`` — JSON big-int beyond float53 with float round-trip flagged ``precision_lossy``
5. ``stf-e-unknown-yaml`` — de-scoped YAML scalar (``unknown_unsupported_format``)
6. ``stf-f-blocked-schema-free`` — schema-free CSV inference claimed as int (``blocked_scalar_type_violation``)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import scalar_type_fidelity as stf

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _build_case(
    run_id: str,
    specs: list[dict[str, Any]],
    *,
    schemas: list[dict[str, Any]] | None = None,
    zero_ambiguous_expected: bool = True,
    zero_lossy_expected: bool = True,
    zero_unknown_expected: bool = True,
    zero_contradictions_expected: bool = True,
) -> dict[str, Any]:
    sch_list = list(schemas or [])
    sch_by_id = {s["schema_id"]: s for s in sch_list}

    scalars: list[dict[str, Any]] = []
    raw_lexemes: list[dict[str, Any]] = []
    decl_fmts: list[dict[str, Any]] = []
    drv_types: list[dict[str, Any]] = []
    drv_rules: list[dict[str, Any]] = []
    ambigs: list[dict[str, Any]] = []
    inferreds: list[dict[str, Any]] = []
    losses: list[dict[str, Any]] = []
    dts: list[dict[str, Any]] = []
    unks: list[dict[str, Any]] = []
    contras: list[dict[str, Any]] = []

    for idx, sp in enumerate(specs, start=1):
        sid = sp["scalar_id"]
        fmt = sp["declared_format"]
        lex = sp.get("raw_lexeme")
        is_miss = bool(sp.get("is_missing", False))
        flt_rt = bool(sp.get("float_roundtrip", False))
        sch_id = sp.get("schema_id")
        sch_tgt = sch_by_id[sch_id]["target_type"] if sch_id and sch_id in sch_by_id else None
        cls_res = stf.classify_scalar(
            raw_lexeme=lex,
            declared_format=fmt,
            is_missing=is_miss,
            schema_target_type=sch_tgt,
            float_roundtrip=flt_rt,
        )
        d_type = sp.get("derived_type", cls_res["derived_type"])
        d_cls = sp.get("classification", cls_res["classification"])
        d_orig = sp.get("origin", cls_res["origin"])
        d_rule = sp.get("derivation_rule", cls_res["derivation_rule"])
        rat = sp.get("rationale_text", f"Scalar {sid} type fidelity verified and reconciled.")

        scalars.append(
            stf.build_scalar_record(
                scalar_id=sid,
                audit_run_id=run_id,
                path=sp["path"],
                label=sp.get("label", f"Scalar {sid}"),
                raw_lexeme=lex,
                declared_format=fmt,
                derived_type=d_type,
                derivation_rule=d_rule,
                classification=d_cls,
                origin=d_orig,
                rationale_text=rat,
                recorded_at_utc=T_1,
                is_bound_field=bool(sp.get("is_bound_field", False)),
                schema_id=sch_id,
                is_missing=is_miss,
                float_roundtrip=flt_rt,
            )
        )
        raw_lexemes.append(
            stf.build_raw_lexeme_record(
                lexeme_id=f"lx-{idx}",
                audit_run_id=run_id,
                scalar_id=sid,
                raw_lexeme=lex,
                null_spelling_kind=cls_res["null_spelling_kind"],
                recorded_at_utc=T_1,
            )
        )
        decl_fmts.append(
            stf.build_declared_format_record(
                format_record_id=f"fm-{idx}",
                audit_run_id=run_id,
                scalar_id=sid,
                format_name=fmt,
                is_stdlib=(fmt in stf.STDLIB_FORMATS),
                recorded_at_utc=T_1,
            )
        )
        drv_types.append(
            stf.build_derived_type_record(
                type_record_id=f"dt-{idx}",
                audit_run_id=run_id,
                scalar_id=sid,
                derived_type=d_type,
                classification=d_cls,
                recorded_at_utc=T_1,
            )
        )
        drv_rules.append(
            stf.build_derivation_rule_record(
                rule_record_id=f"rl-{idx}",
                audit_run_id=run_id,
                scalar_id=sid,
                derivation_rule=d_rule,
                recorded_at_utc=T_1,
            )
        )
        if cls_res["classification"] == "ambiguous_preserved":
            ambigs.append(
                stf.build_ambiguous_lexeme_record(
                    ambiguous_id=f"am-{idx}",
                    audit_run_id=run_id,
                    scalar_id=sid,
                    reason_code=(cls_res["issues"][0] if cls_res["issues"] else "ambiguous_lexeme"),
                    preserved_as=cls_res["derived_type"],
                    recorded_at_utc=T_1,
                )
            )
        if cls_res["classification"] == "schema_inferred_labelled" and sch_id:
            inferreds.append(
                stf.build_inferred_value_record(
                    inferred_id=f"in-{idx}",
                    audit_run_id=run_id,
                    scalar_id=sid,
                    schema_id=sch_id,
                    origin="inferred",
                    derivation_rule="schema_declared_inference",
                    recorded_at_utc=T_1,
                )
            )
        if cls_res["classification"] == "precision_lossy":
            losses.append(
                stf.build_precision_loss_record(
                    loss_id=f"pl-{idx}",
                    audit_run_id=run_id,
                    scalar_id=sid,
                    loss_kind=cls_res["loss_kind"] or "precision_loss",
                    path=sp["path"],
                    recorded_at_utc=T_1,
                )
            )
        if cls_res["datetime_info"] is not None:
            di = cls_res["datetime_info"]
            dts.append(
                stf.build_datetime_record(
                    datetime_id=f"dm-{idx}",
                    audit_run_id=run_id,
                    scalar_id=sid,
                    has_timezone=di["has_timezone"],
                    valid_calendar=di["valid_calendar"],
                    precision_kind=di["precision_kind"],
                    recorded_at_utc=T_1,
                )
            )
        if cls_res["classification"] == "unknown":
            unks.append(
                stf.build_unknown_type_record(
                    unknown_type_id=f"uk-{idx}",
                    audit_run_id=run_id,
                    scalar_id=sid,
                    reason_code=(cls_res["issues"][0] if cls_res["issues"] else "unknown_type"),
                    recorded_at_utc=T_1,
                )
            )

    inv = stf.build_inventory_record(
        inventory_id="inv-1",
        audit_run_id=run_id,
        recorded_at_utc=T_1,
        expected_scalar_ids=[x["scalar_id"] for x in scalars],
        expected_raw_lexeme_ids=[x["lexeme_id"] for x in raw_lexemes],
        expected_declared_format_ids=[x["format_record_id"] for x in decl_fmts],
        expected_derived_type_ids=[x["type_record_id"] for x in drv_types],
        expected_derivation_rule_ids=[x["rule_record_id"] for x in drv_rules],
        expected_ambiguous_lexeme_ids=[x["ambiguous_id"] for x in ambigs],
        expected_inferred_value_ids=[x["inferred_id"] for x in inferreds],
        expected_schema_ids=[x["schema_id"] for x in sch_list],
        expected_precision_loss_ids=[x["loss_id"] for x in losses],
        expected_datetime_ids=[x["datetime_id"] for x in dts],
        expected_contradiction_ids=[x["contradiction_id"] for x in contras],
        expected_unknown_type_ids=[x["unknown_type_id"] for x in unks],
        zero_ambiguous_expected=zero_ambiguous_expected,
        zero_lossy_expected=zero_lossy_expected,
        zero_unknown_expected=zero_unknown_expected,
        zero_contradictions_expected=zero_contradictions_expected,
    )
    return {
        "audit_run_id": run_id,
        "surface": "portal_hub",
        "inventory": inv,
        "scalars": scalars,
        "raw_lexemes": raw_lexemes,
        "declared_formats": decl_fmts,
        "derived_types": drv_types,
        "derivation_rules": drv_rules,
        "ambiguous_lexemes": ambigs,
        "inferred_values": inferreds,
        "schemas": sch_list,
        "precision_losses": losses,
        "datetimes": dts,
        "contradiction_records": contras,
        "unknown_types": unks,
        "declared_scope": "bounded_case",
    }


def make_scalar_type_fidelity_manifest() -> dict[str, Any]:
    c1 = _build_case(
        "stf-a-complete",
        [
            {"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "json", "is_bound_field": True},
            {"scalar_id": "sc-2", "path": "$.enabled", "raw_lexeme": "true", "declared_format": "json"},
        ],
    )
    sch_csv = stf.build_schema_record(
        schema_id="sch-1",
        audit_run_id="stf-b-inferred",
        declared_format="csv",
        field_path="$.count",
        target_type="int",
        derivation_rule="schema_declared_inference",
        recorded_at_utc=T_1,
    )
    c2 = _build_case(
        "stf-b-inferred",
        [{"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "csv", "schema_id": "sch-1"}],
        schemas=[sch_csv],
    )
    c3 = _build_case(
        "stf-c-partial-ambig",
        [
            {"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "json"},
            {"scalar_id": "sc-2", "path": "$.flag_note", "raw_lexeme": "yes", "declared_format": "csv"},
        ],
        zero_ambiguous_expected=False,
    )
    c4 = _build_case(
        "stf-d-partial-lossy",
        [
            {"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "json"},
            {"scalar_id": "sc-2", "path": "$.big_id", "raw_lexeme": "9007199254740993", "declared_format": "json", "float_roundtrip": True},
        ],
        zero_lossy_expected=False,
    )
    c5 = _build_case(
        "stf-e-unknown-yaml",
        [{"scalar_id": "sc-1", "path": "$.value", "raw_lexeme": "42", "declared_format": "yaml"}],
        zero_unknown_expected=False,
    )
    c6 = _build_case(
        "stf-f-blocked-schema-free",
        [
            {
                "scalar_id": "sc-1",
                "path": "$.limit",
                "raw_lexeme": "42",
                "declared_format": "csv",
                "derived_type": "int",
                "classification": "schema_inferred_labelled",
                "origin": "inferred",
            }
        ],
        zero_ambiguous_expected=False,
    )
    return {
        "schema": "portal_core.stf_manifest/1",
        "case_id": "Case-ScalarTypeFidelity-1",
        "as_of_utc": AS_OF,
        "node_id": "node-portal-hub-1",
        "notes": "Offline generic synthetic fixture for Dasel #5 scalar type fidelity audit.",
        "cases": [c1, c2, c3, c4, c5, c6],
    }


def write_scalar_type_fidelity_fixture(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = make_scalar_type_fidelity_manifest()
    p.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return p
