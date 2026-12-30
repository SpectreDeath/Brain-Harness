"""Permanent negative and benign-control tests for Dasel #6 Item 0 (dasel #5 residuals)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import record_binding_guard as rbg  # noqa: E402
from _compose import scalar_type_fidelity as stf  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def test_item0_1_generic_guard_nested_container_escapes_blocked() -> None:
    # Exact check-report probes plus held-out novel values & shapes (never relying on special-cased names!)
    novel_payloads = (
        {"witness_blob": {"inner_label": "Quantum Banana"}},
        {"witness_blob": ["Quantum Banana"]},
        {"witness_blob": ("Quantum Banana",)},
        # Novel container names & novel unbound non-placeholder values
        {"pocket_data": {"badge_label": "Cobalt Turnip"}},
        {"pocket_data": ["Cobalt Turnip"]},
        {"pocket_data": ("Cobalt Turnip",)},
        {"pocket_data": {"zork": "Purple Toaster"}},
        {"pocket_data": {"a": [{"b": ("Velvet Wrench",)}]}},
        {"pocket_data": [{"k": ["maybe verified"]}]},
        {"pocket_data": [{"k": ["not valid"]}]},
        {"pocket_data": {"declared_label": {}}},
        {"pocket_data": {"declared_label": []}},
        {"pocket_data": {"owner_label": {"nested": "bad"}}},
        # Container under a skip/data-payload key must not launder forbidden fields
        {"payload": {"inner_label": "Cobalt Turnip"}},
        {"detail": ["Cobalt Turnip"]},
        # Container under a declared field still walks and catches inner forbidden values
        {"items": [{"item_id": "alpha-1", "meta": {"deep": [{"tag": "Cobalt Turnip"}]}}]},
    )
    for idx, rec in enumerate(novel_payloads):
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"case {idx} leaked: {rec!r}"
        assert fs, f"case {idx} missing findings: {rec!r}"

    # Deeply nested container (depth 20 > old cap of 12) must still be walked & blocked!
    deep: object = "Cobalt Turnip"
    for d in range(20):
        deep = [deep] if d % 2 == 0 else {f"lvl_{d}": deep}
    v_deep, fs_deep, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"root_wrap": deep},
    )
    assert v_deep != "complete_fidelity_verified"
    assert fs_deep

    # Cyclic container must fail closed as unknown (never infinite loop, never complete!)
    cyc: dict = {"item_id": "alpha-1"}
    cyc["self"] = cyc
    v_cyc, fs_cyc, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=cyc,
    )
    assert v_cyc == "unknown_incomplete"
    assert any(f.reason == "cyclic_container_unverified" for f in fs_cyc)

    # Empty-container wrappers under undeclared fields fail closed under closed-set declared_fields
    for empty_val in ({}, [], (), [{}]):
        rec_emp = {"items": [{"item_id": "alpha-1", "witness_blob": empty_val}]}
        v_e, fs_e, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec_emp,
            declared_fields={"items": frozenset({"item_id"})},
        )
        assert v_e == "unknown_incomplete", empty_val
        assert any(f.reason == "undeclared_field" and f.field == "witness_blob" for f in fs_e)

    # Benign controls: legitimately nested declared structure & closed-shape exact record pass
    rec_benign = {
        "items": [
            {
                "item_id": "alpha-1",
                "meta": {"item_label": "Alpha record", "tags": ["alpha"]},
            }
        ]
    }
    v_ok, fs_ok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=rec_benign,
    )
    assert v_ok == "complete_fidelity_verified"
    assert fs_ok == []

    rec_closed_ok = {"items": [{"item_id": "alpha-1"}]}
    v_cok, fs_cok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=rec_closed_ok,
        declared_fields={"items": frozenset({"item_id"})},
    )
    assert v_cok == "complete_fidelity_verified"
    assert fs_cok == []


def test_item0_2_toml_special_floats_underscores_and_times() -> None:
    # Exact check-report probes MUST NOT classify as clean string / toml_spec_exact!
    for lex in (".inf", "+.inf", "-.inf", ".nan", "+.nan", "-.nan", "INF", "Inf", "NaN", "NAN", "infinity", "+infinity", "-infinity"):
        res = stf.classify_scalar(raw_lexeme=lex, declared_format="toml")
        assert res["derived_type"] == "float", (lex, res)
        assert res["classification"] == "ambiguous_preserved", (lex, res)
        assert res["derivation_rule"] == "special_float_explicit", (lex, res)

    for lex in ("inf", "+inf", "-inf", "nan", "+nan", "-nan"):
        res = stf.classify_scalar(raw_lexeme=lex, declared_format="toml")
        assert res["derived_type"] == "float", (lex, res)
        assert res["classification"] == "ambiguous_preserved", (lex, res)
        assert res["issues"] == ["non_finite_float_never_bound"], (lex, res)

    # Valid TOML underscore numerics in decimal, hex, octal, binary, and float bases
    for lex in ("1_000", "5_349_221", "+1_000", "-1_000", "0xdead_beef", "0o0123_4567", "0b1101_0110"):
        res = stf.classify_scalar(raw_lexeme=lex, declared_format="toml")
        assert res["derived_type"] == "int", (lex, res)
        assert res["classification"] == "unambiguously_typed", (lex, res)
        assert res["derivation_rule"] == "toml_spec_exact", (lex, res)

    # Big TOML hex/dec underscore int with float_roundtrip flags precision loss
    big_hex = stf.classify_scalar(raw_lexeme="0x2000_0000_0000_01", declared_format="toml", float_roundtrip=True)
    assert big_hex["derived_type"] == "int" and big_hex["classification"] == "precision_lossy"

    # Valid TOML underscore float (dyadic exact vs decimal lossy)
    f_ok = stf.classify_scalar(raw_lexeme="1_000.5", declared_format="toml")
    assert f_ok["derived_type"] == "float" and f_ok["classification"] == "unambiguously_typed"
    f_loss = stf.classify_scalar(raw_lexeme="1_234.5_67", declared_format="toml")
    assert f_loss["derived_type"] == "float" and f_loss["classification"] == "precision_lossy"

    # Invalid underscore placements & signed radix literals NEVER read exact or clean string!
    for bad in (
        "_100", "100_", "1__000", "1_.5", "1._5", "1_e2", "1e_2", "1e2_",
        "0x_ff", "0xff_", "0x1__2", "0o_7", "0o7_", "0b_1", "0b1_",
        "+0x10", "-0o7", "+0b1", "01_23",
    ):
        res = stf.classify_scalar(raw_lexeme=bad, declared_format="toml")
        assert res["classification"] in ("unknown", "ambiguous_preserved"), (bad, res)
        assert res["derived_type"] != "string" or res["classification"] != "unambiguously_typed", (bad, res)

    # TOML local times (incl. fractional seconds), local datetimes, offset datetimes
    for lt in ("07:32:00", "00:32:00.999999", "23:59:59.123456789"):
        res = stf.classify_scalar(raw_lexeme=lt, declared_format="toml")
        assert res["derived_type"] == "time", (lt, res)
        assert res["classification"] == "precision_lossy", (lt, res)
        assert res["loss_kind"] == "missing_date_and_timezone", (lt, res)

    for bad_lt in ("24:00:00", "25:00:00", "07:60:00", "07:32:60"):
        res = stf.classify_scalar(raw_lexeme=bad_lt, declared_format="toml")
        assert res["classification"] == "unknown", (bad_lt, res)

    for odt in ("1979-05-27T07:32:00Z", "1979-05-27t07:32:00z", "1979-05-27 07:32:00-07:00", "1979-05-27T07:32:00.999999+05:30"):
        res = stf.classify_scalar(raw_lexeme=odt, declared_format="toml")
        assert res["derived_type"] == "datetime" and res["classification"] == "unambiguously_typed", (odt, res)

    for bad_dt in ("2026-02-30T07:32:00", "2026-01-15T07:32:60", "2026-01-15T07:32:00+25:00"):
        res = stf.classify_scalar(raw_lexeme=bad_dt, declared_format="toml")
        assert res["classification"] == "unknown", (bad_dt, res)

    # Benign controls: plain TOML strings stay string, exact ints/dates stay exact
    assert stf.classify_scalar(raw_lexeme="alpha_value", declared_format="toml")["derived_type"] == "string"
    assert stf.classify_scalar(raw_lexeme="alpha_value", declared_format="toml")["classification"] == "unambiguously_typed"
    assert stf.classify_scalar(raw_lexeme="42", declared_format="toml")["derived_type"] == "int"
    assert stf.classify_scalar(raw_lexeme="2026-01-15", declared_format="toml")["derived_type"] == "date"


def test_item0_3_whitespace_padded_and_internal_ws_lexemes_never_exact() -> None:
    # Exact check-report probes plus held-out whitespace kinds & internal sign/exponent padding
    for lex in (
        " 42 ", "42\n", "\ttrue", "\r\n3.5", " null", "\v42", "\ftrue",
        "   ", "\u200342", "\u00a042", "\u3000true",
        "+ 42", "- 42", "1e +5", "1 e5", "1. 5", "1 .5",
    ):
        res = stf.classify_scalar(raw_lexeme=lex, declared_format="json")
        assert res["classification"] == "ambiguous_preserved", (lex, res)
        assert res["derivation_rule"] != "json_spec_exact", (lex, res)
        assert res["issues"], (lex, res)

    # Unpadded exact lexemes stay exact (benign control)
    assert stf.classify_scalar(raw_lexeme="42", declared_format="json")["classification"] == "unambiguously_typed"
    assert stf.classify_scalar(raw_lexeme="true", declared_format="json")["classification"] == "unambiguously_typed"

    # Declared trim rule passes as trimmed-labelled (inferred), NEVER upgraded to spec-exact!
    tr = stf.classify_scalar(raw_lexeme=" 42 ", declared_format="json", trim_rule="strip_ascii_ws")
    assert tr["derived_type"] == "int"
    assert tr["classification"] == "schema_inferred_labelled"
    assert tr["origin"] == "inferred"
    assert tr["derivation_rule"] == "whitespace_trimmed_declared"
    assert "whitespace_trimmed:strip_ascii_ws" in tr["issues"]

    # ASCII trim rule does NOT silently trim non-ASCII whitespace (\u2003)
    tr_uni = stf.classify_scalar(raw_lexeme="\u200342", declared_format="json", trim_rule="strip_ascii_ws")
    assert tr_uni["classification"] == "ambiguous_preserved"
    assert tr_uni["issues"] and "whitespace_trimmed:strip_ascii_ws" not in tr_uni["issues"]

    # Invalid trim_rule in build_scalar_record raises
    with pytest.raises(stf.ScalarTypeFidelityFailure, match="trim_rule"):
        stf.build_scalar_record(
            scalar_id="sc-bad", audit_run_id="r", path="$.x", label="Scalar sc-bad",
            raw_lexeme=" 42 ", declared_format="json", derived_type="int",
            derivation_rule="whitespace_trimmed_declared", classification="schema_inferred_labelled",
            origin="inferred", rationale_text="Scalar sc-bad verified.", recorded_at_utc=T_1,
            trim_rule="silent_trim",
        )
