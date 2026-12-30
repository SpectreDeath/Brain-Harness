"""Comprehensive core, inventory, metamorphic, polarity, and negative tests for Dasel #5 scalar type fidelity."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import scalar_type_fidelity as stf  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _make_bundle(
    run_id: str = "stf-ok",
    *,
    specs: list[dict] | None = None,
    schemas: list[dict] | None = None,
    zero_ambiguous_expected: bool = True,
    zero_lossy_expected: bool = True,
    zero_unknown_expected: bool = True,
    zero_contradictions_expected: bool = True,
    declared_label: str | None = None,
    declared_scope: str | None = "bounded_case",
    policy: dict | None = None,
) -> dict:
    if specs is None:
        specs = [
            {
                "scalar_id": "sc-1",
                "path": "$.count",
                "raw_lexeme": "42",
                "declared_format": "json",
                "is_bound_field": True,
            }
        ]
    sch_list = list(schemas or [])
    sch_by_id = {s["schema_id"]: s for s in sch_list}

    scalars: list[dict] = []
    raw_lexemes: list[dict] = []
    decl_fmts: list[dict] = []
    drv_types: list[dict] = []
    drv_rules: list[dict] = []
    ambigs: list[dict] = []
    inferreds: list[dict] = []
    losses: list[dict] = []
    dts: list[dict] = []
    unks: list[dict] = []
    contras: list[dict] = []

    for idx, sp in enumerate(specs, start=1):
        sid = sp["scalar_id"]
        fmt = sp["declared_format"]
        lex = sp.get("raw_lexeme")
        is_miss = bool(sp.get("is_missing", False))
        flt_rt = bool(sp.get("float_roundtrip", False))
        sch_id = sp.get("schema_id")
        sch_tgt = sch_by_id[sch_id]["target_type"] if sch_id and sch_id in sch_by_id else None
        cls_res = stf.classify_scalar(
            raw_lexeme=lex, declared_format=fmt, is_missing=is_miss,
            schema_target_type=sch_tgt, float_roundtrip=flt_rt,
        )
        d_type = sp.get("derived_type", cls_res["derived_type"])
        d_cls = sp.get("classification", cls_res["classification"])
        d_orig = sp.get("origin", cls_res["origin"])
        d_rule = sp.get("derivation_rule", cls_res["derivation_rule"])
        rat = sp.get("rationale_text", f"Scalar {sid} type fidelity verified and reconciled.")

        scalars.append(
            stf.build_scalar_record(
                scalar_id=sid, audit_run_id=run_id, path=sp["path"],
                label=sp.get("label", f"Scalar {sid}"), raw_lexeme=lex,
                declared_format=fmt, derived_type=d_type, derivation_rule=d_rule,
                classification=d_cls, origin=d_orig, rationale_text=rat,
                recorded_at_utc=T_1, is_bound_field=bool(sp.get("is_bound_field", False)),
                schema_id=sch_id, is_missing=is_miss, float_roundtrip=flt_rt,
                claimed_label=sp.get("claimed_label"),
            )
        )
        raw_lexemes.append(
            stf.build_raw_lexeme_record(
                lexeme_id=f"lx-{idx}", audit_run_id=run_id, scalar_id=sid,
                raw_lexeme=lex, null_spelling_kind=cls_res["null_spelling_kind"],
                recorded_at_utc=T_1,
            )
        )
        decl_fmts.append(
            stf.build_declared_format_record(
                format_record_id=f"fm-{idx}", audit_run_id=run_id, scalar_id=sid,
                format_name=fmt, is_stdlib=(fmt in stf.STDLIB_FORMATS), recorded_at_utc=T_1,
            )
        )
        drv_types.append(
            stf.build_derived_type_record(
                type_record_id=f"dt-{idx}", audit_run_id=run_id, scalar_id=sid,
                derived_type=d_type, classification=d_cls, recorded_at_utc=T_1,
            )
        )
        drv_rules.append(
            stf.build_derivation_rule_record(
                rule_record_id=f"rl-{idx}", audit_run_id=run_id, scalar_id=sid,
                derivation_rule=d_rule, recorded_at_utc=T_1,
            )
        )
        if cls_res["classification"] == "ambiguous_preserved":
            ambigs.append(
                stf.build_ambiguous_lexeme_record(
                    ambiguous_id=f"am-{idx}", audit_run_id=run_id, scalar_id=sid,
                    reason_code=(cls_res["issues"][0] if cls_res["issues"] else "ambiguous_lexeme"),
                    preserved_as=cls_res["derived_type"], recorded_at_utc=T_1,
                )
            )
        if cls_res["classification"] == "schema_inferred_labelled" and sch_id:
            inferreds.append(
                stf.build_inferred_value_record(
                    inferred_id=f"in-{idx}", audit_run_id=run_id, scalar_id=sid,
                    schema_id=sch_id, origin="inferred", derivation_rule="schema_declared_inference",
                    recorded_at_utc=T_1,
                )
            )
        if cls_res["classification"] == "precision_lossy":
            losses.append(
                stf.build_precision_loss_record(
                    loss_id=f"pl-{idx}", audit_run_id=run_id, scalar_id=sid,
                    loss_kind=cls_res["loss_kind"] or "precision_loss", path=sp["path"],
                    recorded_at_utc=T_1,
                )
            )
        if cls_res["datetime_info"] is not None:
            di = cls_res["datetime_info"]
            dts.append(
                stf.build_datetime_record(
                    datetime_id=f"dm-{idx}", audit_run_id=run_id, scalar_id=sid,
                    has_timezone=di["has_timezone"], valid_calendar=di["valid_calendar"],
                    precision_kind=di["precision_kind"], recorded_at_utc=T_1,
                )
            )
        if cls_res["classification"] == "unknown":
            unks.append(
                stf.build_unknown_type_record(
                    unknown_type_id=f"uk-{idx}", audit_run_id=run_id, scalar_id=sid,
                    reason_code=(cls_res["issues"][0] if cls_res["issues"] else "unknown_type"),
                    recorded_at_utc=T_1,
                )
            )

    bundle = {
        "audit_run_id": run_id,
        "as_of_utc": AS_OF,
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
        "declared_label": declared_label,
        "declared_scope": declared_scope,
        "policy": policy,
    }
    bundle["inventory"] = _build_inv(
        bundle,
        zero_ambiguous_expected=zero_ambiguous_expected,
        zero_lossy_expected=zero_lossy_expected,
        zero_unknown_expected=zero_unknown_expected,
        zero_contradictions_expected=zero_contradictions_expected,
    )
    return bundle


def _build_inv(
    bundle: dict,
    *,
    zero_ambiguous_expected: bool = True,
    zero_lossy_expected: bool = True,
    zero_unknown_expected: bool = True,
    zero_contradictions_expected: bool = True,
) -> dict:
    return stf.build_inventory_record(
        inventory_id="inv-1",
        audit_run_id=bundle["audit_run_id"],
        recorded_at_utc=T_1,
        expected_scalar_ids=[x["scalar_id"] for x in bundle["scalars"]],
        expected_raw_lexeme_ids=[x["lexeme_id"] for x in bundle["raw_lexemes"]],
        expected_declared_format_ids=[x["format_record_id"] for x in bundle["declared_formats"]],
        expected_derived_type_ids=[x["type_record_id"] for x in bundle["derived_types"]],
        expected_derivation_rule_ids=[x["rule_record_id"] for x in bundle["derivation_rules"]],
        expected_ambiguous_lexeme_ids=[x["ambiguous_id"] for x in bundle["ambiguous_lexemes"]],
        expected_inferred_value_ids=[x["inferred_id"] for x in bundle["inferred_values"]],
        expected_schema_ids=[x["schema_id"] for x in bundle["schemas"]],
        expected_precision_loss_ids=[x["loss_id"] for x in bundle["precision_losses"]],
        expected_datetime_ids=[x["datetime_id"] for x in bundle["datetimes"]],
        expected_contradiction_ids=[x["contradiction_id"] for x in bundle["contradiction_records"]],
        expected_unknown_type_ids=[x["unknown_type_id"] for x in bundle["unknown_types"]],
        zero_ambiguous_expected=zero_ambiguous_expected,
        zero_lossy_expected=zero_lossy_expected,
        zero_unknown_expected=zero_unknown_expected,
        zero_contradictions_expected=zero_contradictions_expected,
    )


def test_benign_complete_bigint_exact_and_schema_inferred_never_upgraded() -> None:
    # 1) Plain unambiguous complete control
    b = _make_bundle()
    rep = stf.evaluate_scalar_type_fidelity(**b)
    assert rep["verdict"] == "scalar_fidelity_complete_verified"
    assert rep["complete"] is True
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["partition_reconciled"] is True
    assert rep["denominator"]["type_checks_reconciled"] is True

    # 2) Shuffled scalars preserve verdict & exact counts
    b2 = _make_bundle(
        "stf-shuf",
        specs=[
            {"scalar_id": "sc-1", "path": "$.alpha", "raw_lexeme": "10", "declared_format": "json"},
            {"scalar_id": "sc-2", "path": "$.beta", "raw_lexeme": "true", "declared_format": "json"},
        ],
    )
    r1 = stf.evaluate_scalar_type_fidelity(**b2)
    b2_shuf = copy.deepcopy(b2)
    b2_shuf["scalars"] = list(reversed(b2_shuf["scalars"]))
    r2 = stf.evaluate_scalar_type_fidelity(**b2_shuf)
    assert r1["verdict"] == r2["verdict"] == "scalar_fidelity_complete_verified"
    assert r1["report_seal"] == r2["report_seal"]

    # 3) Exact big-int round-trip (no float roundtrip) completes cleanly
    b_big = _make_bundle(
        "stf-big",
        specs=[{"scalar_id": "sc-1", "path": "$.id", "raw_lexeme": "9007199254740993", "declared_format": "json", "float_roundtrip": False}],
    )
    assert stf.evaluate_scalar_type_fidelity(**b_big)["verdict"] == "scalar_fidelity_complete_verified"

    # 4) Exact big-int WITH float round-trip => precision_lossy (never silent round!)
    b_loss = _make_bundle(
        "stf-bigloss",
        specs=[{"scalar_id": "sc-1", "path": "$.id", "raw_lexeme": "9007199254740993", "declared_format": "json", "float_roundtrip": True}],
        zero_lossy_expected=False,
    )
    r_loss = stf.evaluate_scalar_type_fidelity(**b_loss)
    assert r_loss["verdict"] == "partial_scalar_fidelity"
    assert r_loss["denominator"]["precision_lossy_count"] == 1

    # 5) Declared-schema inference in CSV labelled inferred passes as inferred (NEVER upgraded to declared complete!)
    sch = stf.build_schema_record(
        schema_id="sch-1", audit_run_id="stf-inf", declared_format="csv",
        field_path="$.count", target_type="int", derivation_rule="schema_declared_inference",
        recorded_at_utc=T_1,
    )
    b_inf = _make_bundle(
        "stf-inf",
        specs=[{"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "csv", "schema_id": "sch-1"}],
        schemas=[sch],
    )
    r_inf = stf.evaluate_scalar_type_fidelity(**b_inf)
    assert r_inf["verdict"] == "scalar_fidelity_inferred_verified"
    assert r_inf["complete"] is False
    assert r_inf["has_inferred"] is True
    assert r_inf["scalars"][0]["origin"] == "inferred"


def test_ambiguous_lexemes_bool_int_numeric_date_unicode_never_coerced() -> None:
    # Null vs empty string vs missing vs tilde vs spellings distinguished!
    assert stf.classify_null_spelling(None, is_missing=True, declared_format="json") == "missing"
    assert stf.classify_null_spelling(None, is_missing=False, declared_format="json") == "format_null"
    assert stf.classify_null_spelling("", is_missing=False, declared_format="json") == "empty_string"
    assert stf.classify_null_spelling("~", is_missing=False, declared_format="csv") == "tilde_null_spelling"
    assert stf.classify_null_spelling("null", is_missing=False, declared_format="json") == "json_null_literal"
    assert stf.classify_null_spelling("NULL", is_missing=False, declared_format="csv") == "null_spelling:NULL"
    assert stf.classify_null_spelling("nil", is_missing=False, declared_format="ini") == "null_spelling:nil"

    # Quoted string "false" / "0" / "1" stays string (never coerced to bool/int!)
    for qv in ("false", "true", "0", "1"):
        q = stf.classify_scalar(raw_lexeme=qv, declared_format="json", is_quoted_string=True)
        assert q["derived_type"] == "string" and q["classification"] == "unambiguously_typed"

    # Ambiguous lexemes stay ambiguous_preserved string
    for lex, fmt in (
        ("yes", "csv"), ("no", "ini"), ("on", "xml"), ("off", "csv"),
        ("TRUE", "json"), ("0123", "json"), ("1e2", "csv"),
        ("+1", "json"), ("1.", "json"), (".5", "json"),
        ("0x10", "json"), ("0o10", "json"), ("0b10", "json"),
        ("1,000", "csv"), ("$100", "csv"), ("50%", "csv"),
        ("NaN", "json"), ("Infinity", "json"), ("-Infinity", "json"),
        ("-0.0", "json"), ("2026-01-15", "csv"),
        ("\uff11\uff12\uff13", "csv"),  # full-width digits
        ("\u22121", "json"),  # unicode minus
        ("1\u00a0000", "csv"),  # nbsp
        ("1\u200d2", "json"),  # zero-width joiner
        ("\\u0031", "csv"),  # escaped char
        ("&#49;", "xml"),  # html entity escape
    ):
        res = stf.classify_scalar(raw_lexeme=lex, declared_format=fmt)
        assert res["classification"] == "ambiguous_preserved", f"{fmt}:{lex!r} -> {res}"

    # Decimal float precision loss, overflow 1e400, big-int > 2^53 with float_roundtrip
    for lex, rt in (("0.1", True), ("1e400", False), ("9007199254740993", True), (str(10**400), True)):
        res = stf.classify_scalar(raw_lexeme=lex, declared_format="json", float_roundtrip=rt)
        assert res["classification"] == "precision_lossy", f"{lex} -> {res}"
    # Benign exact binary64 dyadic fraction 0.5 stays unambiguously typed!
    assert stf.classify_scalar(raw_lexeme="0.5", declared_format="json", float_roundtrip=True)["classification"] == "unambiguously_typed"

    # Invalid calendar date never valid date
    inv_dt = stf.classify_scalar(raw_lexeme="2026-02-30", declared_format="toml")
    assert inv_dt["classification"] == "unknown" and inv_dt["loss_kind"] == "invalid_calendar_date"

    # Naive TOML datetime flagged precision_lossy (missing timezone)
    naive = stf.classify_scalar(raw_lexeme="2026-01-15T10:00:00", declared_format="toml")
    assert naive["classification"] == "precision_lossy" and naive["loss_kind"] == "missing_timezone"

    # Identifier-shaped strings stay string without schema
    for id_s in ("1.2.3", "550e8400-e29b-41d4-a716-446655440000", "192.168.1.10", "+1-555-0100"):
        r = stf.classify_scalar(raw_lexeme=id_s, declared_format="csv")
        assert r["derived_type"] == "string", f"{id_s} -> {r}"

    # YAML/HCL/KDL and format aliases stay unknown
    for bad_fmt in ("yaml", "hcl", "kdl", "JSON", "json5", "ndjson", "yml", "text-json"):
        r = stf.classify_scalar(raw_lexeme="42", declared_format=bad_fmt)
        assert r["classification"] == "unknown" and r["derived_type"] == "unknown", bad_fmt


def test_schema_free_inference_bound_ambiguity_and_coercion_contradictions_block() -> None:
    # 1) Schema-free inference in CSV blocks
    b_sfi = _make_bundle(
        "stf-sfi",
        specs=[{"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "csv", "derived_type": "int", "classification": "schema_inferred_labelled", "origin": "inferred"}],
    )
    assert stf.evaluate_scalar_type_fidelity(**b_sfi)["verdict"] == "blocked_scalar_type_violation"

    # 2) Ambiguous scalar feeding a bound/policy field blocks clean!
    b_amb = _make_bundle(
        "stf-ab",
        specs=[{"scalar_id": "sc-1", "path": "$.max_limit", "raw_lexeme": "0123", "declared_format": "json", "is_bound_field": True}],
        zero_ambiguous_expected=False,
    )
    r_amb = stf.evaluate_scalar_type_fidelity(**b_amb)
    assert r_amb["verdict"] == "blocked_scalar_type_violation"
    assert "ambiguous_scalar_feeds_bound_refused" in r_amb["refusals"]

    # 3) Inferred upgraded to declared blocks!
    sch = stf.build_schema_record(
        schema_id="sch-1", audit_run_id="stf-up", declared_format="csv",
        field_path="$.count", target_type="int", derivation_rule="schema_declared_inference",
        recorded_at_utc=T_1,
    )
    b_up = _make_bundle(
        "stf-up",
        specs=[{"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "csv", "schema_id": "sch-1", "origin": "declared"}],
        schemas=[sch],
    )
    assert stf.evaluate_scalar_type_fidelity(**b_up)["verdict"] == "blocked_scalar_type_violation"

    # 4) Bool-as-int / int-as-bool / float-as-int contradictions block!
    for lex, claimed in (("true", "int"), ("1", "bool"), ("1.0", "int")):
        bc = _make_bundle(
            f"stf-c-{claimed}",
            specs=[{"scalar_id": "sc-1", "path": "$.x", "raw_lexeme": lex, "declared_format": "json", "derived_type": claimed}],
        )
        assert stf.evaluate_scalar_type_fidelity(**bc)["verdict"] == "blocked_scalar_type_violation"


def test_inventory_policy_forgery_kg_polarity_and_closed_set_guard() -> None:
    base = _make_bundle()

    # Empty ambiguous/lossy/unknown/contradiction set without zero_*_expected => unknown_incomplete!
    for zkey in ("zero_ambiguous_expected", "zero_lossy_expected", "zero_unknown_expected", "zero_contradictions_expected"):
        bz = copy.deepcopy(base)
        bz["inventory"] = _build_inv(
            bz,
            zero_ambiguous_expected=(zkey != "zero_ambiguous_expected"),
            zero_lossy_expected=(zkey != "zero_lossy_expected"),
            zero_unknown_expected=(zkey != "zero_unknown_expected"),
            zero_contradictions_expected=(zkey != "zero_contradictions_expected"),
        )
        assert stf.evaluate_scalar_type_fidelity(**bz)["verdict"] == "unknown_incomplete", zkey

    # Missing / null inventory => unknown_incomplete
    bm = copy.deepcopy(base)
    bm["inventory"] = None
    assert stf.evaluate_scalar_type_fidelity(**bm)["verdict"] == "unknown_incomplete"

    # Policy weakening / unknown keys / bool/NaN/negative/huge bounds raise!
    for bad_pol in (
        {"skip_checks": True},
        {"trust_claims": True},
        {"allow_silent_coercion": True},
        {"allow_lossy_rounding": True},
        {"allow_ambiguous_bound": True},
        {"require_schema_for_inference": False},
        {"min_scalar_count": 0},
        {"min_scalar_count": True},
        {"min_scalar_count": -1},
        {"min_scalar_count": 10**9},
        {"max_record_age_seconds": 0},
        {"max_record_age_seconds": math.nan},
        {"max_record_age_seconds": 1.5},
        {"unknown_key": 1},
    ):
        bp = copy.deepcopy(base)
        bp["policy"] = bad_pol
        with pytest.raises(stf.ScalarTypeFidelityFailure):
            stf.evaluate_scalar_type_fidelity(**bp)

    # Forgery / missing seal / re-sealed KG export
    rep = stf.evaluate_scalar_type_fidelity(**base)
    no_seal = {k: v for k, v in rep.items() if k != "report_seal"}
    with pytest.raises(stf.ScalarTypeFidelityFailure):
        stf.export_stf_kg_triples(no_seal)

    forged = copy.deepcopy(rep)
    forged["denominator"]["declared_scalar_count"] = 99
    forged["report_seal"] = stf.compute_report_seal(forged)
    with pytest.raises(stf.ScalarTypeFidelityFailure):
        stf.export_stf_kg_triples(forged, source_kwargs=base)

    # No-source valid export downgrades verdict honestly
    nosrc = stf.export_stf_kg_triples(rep)
    assert nosrc["verdict"] == "unknown_unverified_no_source"
    assert nosrc["absence_claimable"] is False

    # Held-out polarity & Quantum Banana in rationale/label never complete
    for bad_rat in (
        "Scalar sc-1 type fidelity verified-ish.",
        "Scalar sc-1 type fidelity allegedly exact.",
        "Scalar sc-1 type fidelity not verified.",
        "Scalar sc-1 type fidelity Quantum Banana.",
    ):
        br = _make_bundle("stf-pol", specs=[{"scalar_id": "sc-1", "path": "$.count", "raw_lexeme": "42", "declared_format": "json", "rationale_text": bad_rat}])
        assert stf.evaluate_scalar_type_fidelity(**br)["verdict"] != "scalar_fidelity_complete_verified", bad_rat

    # Closed-set guard rejects undeclared extra field on scalar record!
    b_extra = copy.deepcopy(base)
    b_extra["scalars"][0]["surprise_field"] = "clean"
    with pytest.raises(stf.ScalarTypeFidelityFailure, match="unknown/disallowed key"):
        stf.evaluate_scalar_type_fidelity(**b_extra)

    # Subset presented as fleet/whole scope with gap blocks!
    b_wh = _make_bundle(
        "stf-wh",
        specs=[{"scalar_id": "sc-1", "path": "$.x", "raw_lexeme": "yes", "declared_format": "csv"}],
        zero_ambiguous_expected=False,
        declared_scope="fleet_wide",
    )
    assert stf.evaluate_scalar_type_fidelity(**b_wh)["verdict"] == "blocked_scalar_type_violation"

    # Normalized duplicate detection (full-width vs ascii)
    assert stf._normalize_dedup_key("\uff11\uff12\uff13") == stf._normalize_dedup_key("123")
