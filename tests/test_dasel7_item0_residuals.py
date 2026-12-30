"""Permanent negative and benign-control tests for Dasel #7 Item 0 (dasel #6 residuals)."""

from __future__ import annotations

from collections import UserDict, UserList, deque
from collections.abc import Collection
import json
from pathlib import Path
import sys
from types import MappingProxyType

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import counts_parity as cp  # noqa: E402
from _compose import record_binding_guard as rbg  # noqa: E402
from _compose import scalar_type_fidelity as stf  # noqa: E402


class _CustomBag(Collection):
    def __init__(self, items: list[object]) -> None:
        self._items = list(items)

    def __contains__(self, x: object) -> bool:
        return x in self._items

    def __iter__(self):
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)


def test_item0_1_counts_parity_single_source_of_truth() -> None:
    derived = cp.derive_fleet_counts(_REPO_ROOT)
    assert derived["connections_header"] == derived["connections"]
    assert derived["connections_roots_header"] == derived["connections_roots"]
    assert derived["landscape_recipes"] == derived["recipes"]
    assert derived["landscape_snap_edges"] == derived["catalog_edges"]
    issues = cp.check_all_count_surfaces(_REPO_ROOT)
    assert not issues, issues

    # Verify JSON connections file on disk matches derived count with strict int
    conns_doc = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert type(conns_doc["connection_count"]) is int
    assert conns_doc["connection_count"] == len(conns_doc["connections"])


def test_item0_2_schema_inference_parseability_and_precision() -> None:
    # Exact check-report probes (CSV) MUST fail parseability (unknown, non-empty issues)
    bad_cases = [
        ("abc", "csv", "int"),
        ("12x", "csv", "int"),
        ("007", "csv", "int"),
        ("+42", "csv", "int"),
        ("3.14", "csv", "int"),
        ("1_000", "csv", "int"),
        ("yes", "csv", "bool"),
        ("no", "csv", "bool"),
        ("maybe", "csv", "bool"),
        ("1", "csv", "bool"),
        ("0", "csv", "bool"),
        ("True", "csv", "bool"),
        ("not-a-date", "csv", "date"),
        ("2026-02-30", "csv", "date"),
        ("2025-02-29", "csv", "date"),
        ("2026-13-01", "csv", "date"),
        ("2026-00-10", "csv", "date"),
        ("2026-01-32", "csv", "date"),
        ("not-a-date", "csv", "datetime"),
        ("2026-02-30T10:00:00Z", "csv", "datetime"),
        ("2026-01-15T25:00:00Z", "csv", "timestamp"),
        ("24:00:00", "csv", "time"),
        ("bad-time", "csv", "time"),
        ("not-a-float", "csv", "float"),
        ("12.3x", "csv", "float"),
        (".5", "csv", "float"),
        ("5.", "csv", "float"),
        ("not-dec", "csv", "decimal"),
        ("not-null", "csv", "null"),
        ("anything", "csv", "missing"),
        ("anything", "csv", "unknown"),
        ("anything", "csv", "nonexistent_type"),
        # Held-out across other string-only formats (xml, ini) and quoted JSON string
        ("xyz", "xml", "int"),
        ("sure", "ini", "bool"),
        ("2026-02-29", "xml", "date"),
    ]
    for lex, fmt, tgt in bad_cases:
        res = stf.classify_scalar(raw_lexeme=lex, declared_format=fmt, schema_target_type=tgt)
        assert res["classification"] == "unknown", (lex, fmt, tgt, res)
        assert res["derived_type"] == "unknown", (lex, fmt, tgt, res)
        assert res["issues"], (lex, fmt, tgt, res)

    # Special float spellings inferred to float stay ambiguous_preserved with issues (never verified!)
    for lex in ("NaN", "inf", "-inf", "Infinity", ".nan", ".inf"):
        res = stf.classify_scalar(raw_lexeme=lex, declared_format="csv", schema_target_type="float")
        assert res["classification"] in ("unknown", "ambiguous_preserved"), (lex, res)
        assert res["issues"], (lex, res)

    # Quoted JSON string with unparseable schema target must also fail closed
    q_bad = stf.classify_scalar(
        raw_lexeme="maybe", declared_format="json", schema_target_type="bool", is_quoted_string=True
    )
    assert q_bad["classification"] == "unknown" and q_bad["issues"]

    # Precision-loss magnitudes (both directions + float53 + overflow + underflow + decimal binary64 loss)
    lossy_cases = [
        ("9007199254740993", "csv", "float", "int_to_float_precision_loss"),
        ("-9007199254740993", "csv", "float", "int_to_float_precision_loss"),
        ("9007199254740992", "csv", "float", "int_to_float_precision_loss"),
        ("99999999999999999999", "csv", "float", "int_to_float_precision_loss"),
        ("1" + "0" * 400, "csv", "float", "float_overflow"),
        ("-1" + "0" * 400, "csv", "float", "float_overflow"),
        ("1e400", "csv", "float", "float_overflow_to_inf_or_nan"),
        ("1e-400", "csv", "float", "float_underflow_to_zero"),
        ("0.1", "csv", "float", "binary_float_precision_loss"),
        ("1.234567890123456789", "csv", "float", "binary_float_precision_loss"),
        ("2026-01-15T10:20:30", "csv", "datetime", "missing_timezone"),
        ("10:20:30", "csv", "time", "missing_date_and_timezone"),
    ]
    for lex, fmt, tgt, expected_loss in lossy_cases:
        res = stf.classify_scalar(raw_lexeme=lex, declared_format=fmt, schema_target_type=tgt)
        assert res["classification"] == "precision_lossy", (lex, fmt, tgt, res)
        assert res["origin"] == "inferred", (lex, fmt, tgt, res)
        assert res["loss_kind"] == expected_loss, (lex, fmt, tgt, res)
        assert expected_loss in res["issues"], (lex, fmt, tgt, res)

    # Benign controls: genuinely parseable inferred lexemes stay schema_inferred_labelled with issues=[]
    good_cases = [
        ("42", "csv", "int", "int"),
        ("-7", "csv", "int", "int"),
        ("0", "csv", "int", "int"),
        ("true", "csv", "bool", "bool"),
        ("false", "csv", "bool", "bool"),
        ("1.5", "csv", "float", "float"),
        ("42", "csv", "float", "float"),
        ("9007199254740991", "csv", "float", "float"),
        ("0.1", "csv", "decimal", "decimal"),
        ("2024-02-29", "csv", "date", "date"),
        ("2026-01-15T10:20:30Z", "csv", "datetime", "datetime"),
        ("2026-01-15T10:20:30+02:00", "csv", "timestamp", "timestamp"),
        ("null", "csv", "null", "null"),
    ]
    for lex, fmt, tgt, expected_dt in good_cases:
        res = stf.classify_scalar(raw_lexeme=lex, declared_format=fmt, schema_target_type=tgt)
        assert res["classification"] == "schema_inferred_labelled", (lex, fmt, tgt, res)
        assert res["derived_type"] == expected_dt, (lex, fmt, tgt, res)
        assert res["origin"] == "inferred", (lex, fmt, tgt, res)
        assert res["issues"] == [], (lex, fmt, tgt, res)

    # Full evaluate_scalar_type_fidelity rejects unparseable inferred claim
    rep_bad = stf.evaluate_scalar_type_fidelity(
        audit_run_id="r-inf-bad",
        inventory=stf.build_inventory_record(
            inventory_id="inv-1", audit_run_id="r-inf-bad", inventory_label="Run r-inf-bad complete",
            expected_scalar_ids=["sc-1"], expected_raw_lexeme_ids=["lx-1"],
            expected_declared_format_ids=["fm-1"], expected_derived_type_ids=["dt-1"],
            expected_derivation_rule_ids=["rl-1"], expected_ambiguous_lexeme_ids=[],
            expected_inferred_value_ids=["in-1"], expected_schema_ids=["sch-1"],
            expected_precision_loss_ids=[], expected_datetime_ids=[],
            expected_contradiction_ids=[], expected_unknown_type_ids=[],
            recorded_at_utc="2026-12-29T18:30:00Z",
        ),
        schemas=[
            stf.build_schema_record(
                schema_id="sch-1", audit_run_id="r-inf-bad", declared_format="csv",
                field_path="$.count", target_type="int",
                derivation_rule="schema_declared_inference",
                recorded_at_utc="2026-12-29T18:30:00Z",
            )
        ],
        scalars=[
            stf.build_scalar_record(
                scalar_id="sc-1", audit_run_id="r-inf-bad", path="$.count", label="Scalar sc-1",
                raw_lexeme="abc", declared_format="csv", derived_type="int",
                derivation_rule="schema_declared_inference", classification="schema_inferred_labelled",
                origin="inferred", schema_id="sch-1", rationale_text="Scalar sc-1 verified.",
                recorded_at_utc="2026-12-29T18:30:00Z",
            )
        ],
        raw_lexemes=[
            stf.build_raw_lexeme_record(
                lexeme_id="lx-1", audit_run_id="r-inf-bad", scalar_id="sc-1",
                raw_lexeme="abc", null_spelling_kind="non_null", recorded_at_utc="2026-12-29T18:30:00Z",
            )
        ],
        declared_formats=[
            stf.build_declared_format_record(
                format_record_id="fm-1", audit_run_id="r-inf-bad", scalar_id="sc-1",
                format_name="csv", is_stdlib=True, recorded_at_utc="2026-12-29T18:30:00Z",
            )
        ],
        derived_types=[
            stf.build_derived_type_record(
                type_record_id="dt-1", audit_run_id="r-inf-bad", scalar_id="sc-1",
                derived_type="int", classification="schema_inferred_labelled",
                recorded_at_utc="2026-12-29T18:30:00Z",
            )
        ],
        derivation_rules=[
            stf.build_derivation_rule_record(
                rule_record_id="rl-1", audit_run_id="r-inf-bad", scalar_id="sc-1",
                derivation_rule="schema_declared_inference", recorded_at_utc="2026-12-29T18:30:00Z",
            )
        ],
        inferred_values=[
            stf.build_inferred_value_record(
                inferred_id="in-1", audit_run_id="r-inf-bad", scalar_id="sc-1",
                schema_id="sch-1", origin="inferred", derivation_rule="schema_declared_inference",
                recorded_at_utc="2026-12-29T18:30:00Z",
            )
        ],
        as_of_utc="2026-12-30T00:00:00Z",
    )
    assert rep_bad["verdict"] == "blocked_scalar_type_violation"


def test_item0_3_guard_shape_driven_all_container_kinds() -> None:
    # Exact check-report probes plus held-out container kinds (set, frozenset, deque, dict views,
    # MappingProxyType, UserDict, UserList, custom Collection, mixed nesting, non-str key)
    inner_bad = {"inner": "Quantum Banana"}
    payloads = [
        {"x_blob": {"Quantum Banana"}},
        {"x_blob": frozenset({"Quantum Banana"})},
        {"x_blob": deque(["Quantum Banana"])},
        {"x_blob": {"a": "Quantum Banana"}.values()},
        {"x_blob": {"Quantum Banana": 1}.keys()},
        {"x_blob": {"k": "Quantum Banana"}.items()},
        {"x_blob": MappingProxyType({"novel_slot": "Cobalt Turnip"})},
        {"x_blob": UserDict({"novel_slot": "Cobalt Turnip"})},
        {"x_blob": UserList(["Cobalt Turnip"])},
        {"x_blob": _CustomBag([{"novel_slot": "Purple Toaster"}])},
        # Container-in-set, set-in-list-in-dict, mixed nesting
        {"x_blob": {("nested_key", "Cobalt Turnip")}},
        {"x_blob": [{"layer": frozenset({("deep", "Velvet Wrench")})}]},
        {"x_blob": iter(["Cobalt Turnip"])},  # unmaterialized generator/iterator -> fail closed
        {(frozenset({"Quantum Banana"}),): "ok"},  # container mapping key
        {1: "Quantum Banana"},  # non-string mapping key with bad value
        inner_bad,
    ]
    for idx, rec in enumerate(payloads):
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"case {idx} leaked: {rec!r}"
        assert fs, f"case {idx} missing findings: {rec!r}"

    # Empty container wrappers under undeclared fields fail closed under closed-set declared_fields
    for empty_wrap in (set(), frozenset(), deque(), {}, [], (), _CustomBag([]), {"a": 1}.keys()):
        rec_emp = {"items": [{"item_id": "alpha-1", "extra_box": empty_wrap}]}
        v_e, fs_e, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec_emp,
            declared_fields={"items": frozenset({"item_id"})},
        )
        assert v_e == "unknown_incomplete", empty_wrap
        assert any(f.reason == "undeclared_field" and f.field == "extra_box" for f in fs_e)

    # Canonical digest is deterministic across set element orders
    d1 = rbg.canonical_input_digest({"s": {"alpha", "beta", "gamma"}})
    d2 = rbg.canonical_input_digest({"s": {"gamma", "alpha", "beta"}})
    assert d1 == d2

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

    rec_closed = {"items": [{"item_id": "alpha-1"}]}
    v_cok, fs_cok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=rec_closed,
        declared_fields={"items": frozenset({"item_id"})},
    )
    assert v_cok == "complete_fidelity_verified"
    assert fs_cok == []
