"""Comprehensive core, negative, inventory, metamorphic, and polarity tests for Dasel #8."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import selector_dialect_migration as sdm  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _base_dialects_and_versions() -> tuple[list[dict], list[dict]]:
    dialects = [
        sdm.build_dialect_record(
            dialect_id="d-dasel", dialect_name="dasel_selector",
            dialect_kind="dasel_selector", recorded_at_utc=T_1,
        ),
        sdm.build_dialect_record(
            dialect_id="d-dot", dialect_name="dot_path_selector",
            dialect_kind="dot_path_selector", recorded_at_utc=T_1,
        ),
    ]
    versions = [
        sdm.build_version_record(
            version_id="v-dasel-2", dialect_id="d-dasel", major=2, minor=0, label="v2",
            label_aliases=["V2", "v2.0", "2"],
            slice_inclusive=False, negative_index_allowed=True, leading_dot_allowed=True,
            missing_vs_null_strict=True, quoting_mode="single_or_double_literal",
            recorded_at_utc=T_1,
        ),
        sdm.build_version_record(
            version_id="v-dasel-3", dialect_id="d-dasel", major=3, minor=0, label="v3",
            label_aliases=["V3", "v3.0", "3"],
            slice_inclusive=True, negative_index_allowed=False, leading_dot_allowed=False,
            missing_vs_null_strict=True, quoting_mode="double_only_literal",
            recorded_at_utc=T_1,
        ),
        sdm.build_version_record(
            version_id="v-dot-1", dialect_id="d-dot", major=1, minor=0, label="v1",
            slice_inclusive=False, negative_index_allowed=True, leading_dot_allowed=True,
            missing_vs_null_strict=False, quoting_mode="strict_key_vs_index",
            recorded_at_utc=T_1,
        ),
    ]
    return dialects, versions


def _default_fixture(run_id: str, doc_id: str = "fd-1") -> dict:
    return sdm.build_fixture_doc_record(
        fixture_doc_id=doc_id,
        migration_run_id=run_id,
        document_label="Migration complete verified",
        document={
            "user": {"name": "alpha", "note": None},
            "items": ["a", "b", "c", "d"],
        },
        exercises_constructs=["field_access", "array_slice", "negative_index", "missing_check"],
        recorded_at_utc=T_1,
    )


def _complete_kwargs(run_id: str = "sdm-ok-1") -> dict:
    dialects, versions = _base_dialects_and_versions()
    fx = [_default_fixture(run_id)]
    s1 = sdm.build_selector_record(
        selector_id="sel-1", migration_run_id=run_id,
        raw_text=".user.name", target_text="user.name",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", construct_ids=["c-1", "c-2"],
        rationale_text="Selector migration verified.",
        recorded_at_utc=T_1,
    )
    s2 = sdm.build_selector_record(
        selector_id="sel-2", migration_run_id=run_id,
        raw_text="items[0:2]", target_text="items[0:1]",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", construct_ids=["c-3"],
        rationale_text="Selector slice adjusted verified.",
        recorded_at_utc=T_1,
    )
    cons = [
        sdm.build_construct_record(
            construct_id="c-1", migration_run_id=run_id, selector_id="sel-1",
            dialect_id="d-dasel", construct_kind="leading_dot_root", translatable=True,
            target_equivalent_kind="field_access", recorded_at_utc=T_1,
        ),
        sdm.build_construct_record(
            construct_id="c-2", migration_run_id=run_id, selector_id="sel-1",
            dialect_id="d-dasel", construct_kind="field_access", translatable=True,
            target_equivalent_kind="field_access", recorded_at_utc=T_1,
        ),
        sdm.build_construct_record(
            construct_id="c-3", migration_run_id=run_id, selector_id="sel-2",
            dialect_id="d-dasel", construct_kind="array_slice", translatable=True,
            target_equivalent_kind="array_slice", recorded_at_utc=T_1,
        ),
    ]
    trs = [
        sdm.build_translated_record(
            translated_id="tr-1", migration_run_id=run_id, selector_id="sel-1",
            source_text=".user.name", target_text="user.name",
            equivalence_status="equivalent_in_fixtures", fixture_doc_ids=["fd-1"],
            rationale_text="Translation equivalent verified.", recorded_at_utc=T_1,
        ),
        sdm.build_translated_record(
            translated_id="tr-2", migration_run_id=run_id, selector_id="sel-2",
            source_text="items[0:2]", target_text="items[0:1]",
            equivalence_status="equivalent_in_fixtures", fixture_doc_ids=["fd-1"],
            rationale_text="Slice boundary equivalent verified.", recorded_at_utc=T_1,
        ),
    ]
    inv = sdm.build_inventory_record(
        inventory_id="inv-1", migration_run_id=run_id,
        inventory_label="Migration complete verified",
        expected_dialect_ids=[d["dialect_id"] for d in dialects],
        expected_version_ids=[v["version_id"] for v in versions],
        expected_selector_ids=["sel-1", "sel-2"],
        expected_construct_ids=["c-1", "c-2", "c-3"],
        expected_translated_ids=["tr-1", "tr-2"],
        expected_partial_ids=[],
        expected_blocked_ids=[],
        expected_untranslatable_ids=[],
        expected_trap_ids=[],
        expected_fixture_doc_ids=["fd-1"],
        expected_difference_ids=[],
        expected_unknown_dialect_ids=[],
        zero_untranslatable_expected=True,
        zero_differences_expected=True,
        zero_blocked_expected=True,
        zero_partial_expected=True,
        zero_traps_expected=True,
        zero_unknown_dialects_expected=True,
        recorded_at_utc=T_1,
    )
    return {
        "migration_run_id": run_id,
        "inventory": inv,
        "dialects": dialects,
        "versions": versions,
        "selectors": [s1, s2],
        "constructs": cons,
        "translated_selectors": trs,
        "partial_selectors": [],
        "blocked_selectors": [],
        "untranslatable_constructs": [],
        "traps": [],
        "fixture_documents": fx,
        "semantic_differences": [],
        "unknown_dialects": [],
        "declared_label": "Migration complete verified",
        "as_of_utc": AS_OF,
    }


def test_benign_complete_migration_and_determinism() -> None:
    kw = _complete_kwargs()
    rep1 = sdm.evaluate_selector_dialect_migration(**kw)
    assert rep1["verdict"] == "complete_migration_verified", (rep1["refusals"], rep1["reasons"], rep1["contradictions"])
    assert rep1["complete"] is True
    assert rep1["equivalent_in_migrated_scope"] is True
    assert rep1["absence_claimable"] is False
    assert rep1["denominator"]["selectors_in_scope"] == 2
    assert rep1["denominator"]["translated_count"] == 2
    assert rep1["denominator"]["version_count_sum"] == 2
    assert rep1["version_counts"] == {"d-dasel@v-dasel-2->d-dasel@v-dasel-3": 2}

    # Shuffling independent inputs yields identical verdict & report_seal
    kw2 = copy.deepcopy(kw)
    kw2["selectors"] = list(reversed(kw2["selectors"]))
    kw2["constructs"] = list(reversed(kw2["constructs"]))
    kw2["translated_selectors"] = list(reversed(kw2["translated_selectors"]))
    kw2["dialects"] = list(reversed(kw2["dialects"]))
    kw2["versions"] = list(reversed(kw2["versions"]))
    rep2 = sdm.evaluate_selector_dialect_migration(**kw2)
    assert rep2["verdict"] == rep1["verdict"]
    assert rep2["report_seal"] == rep1["report_seal"]

    # Source-rederived verification succeeds; no-source downgrades honestly
    v_src = sdm.verify_sdm_report(rep1, source_kwargs=kw)
    assert v_src["ok"] is True and v_src["source_binding_verified"] is True
    v_nosrc = sdm.verify_sdm_report(rep1)
    assert v_nosrc["source_binding_verified"] is False
    assert v_nosrc["verdict"] == "unknown_unverified_no_source"


def test_boundary_semantics_traps_slice_leading_dot_neg_index_missing_null_quoting() -> None:
    dialects, versions = _base_dialects_and_versions()
    fx = [_default_fixture("sdm-traps")]

    # 1. Slice inclusivity flip: same text items[0:2] in v2 (['a','b']) vs v3 (['a','b','c'])
    s_slice = sdm.build_selector_record(
        selector_id="sel-slice", migration_run_id="sdm-traps",
        raw_text="items[0:2]", target_text="items[0:2]",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated",  # LIES!
        recorded_at_utc=T_1,
    )
    # 2. Leading dot parse error in v3
    s_dot = sdm.build_selector_record(
        selector_id="sel-dot", migration_run_id="sdm-traps",
        raw_text=".user.name", target_text=".user.name",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated",  # LIES!
        recorded_at_utc=T_1,
    )
    # 3. Negative index error in v3
    s_neg = sdm.build_selector_record(
        selector_id="sel-neg", migration_run_id="sdm-traps",
        raw_text="items[-1]", target_text="items[-1]",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated",  # LIES!
        recorded_at_utc=T_1,
    )
    # 4. Missing vs null conflation (v-dasel-2 strict vs v-dot-1 conflating)
    s_miss = sdm.build_selector_record(
        selector_id="sel-miss", migration_run_id="sdm-traps",
        raw_text="user.absent_key", target_text="user.absent_key",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dot", target_version_id="v-dot-1",
        migration_verdict="translated",  # LIES!
        recorded_at_utc=T_1,
    )
    # 5. Quoting change ("0" vs list index under strict_key_vs_index)
    s_quot = sdm.build_selector_record(
        selector_id="sel-quot", migration_run_id="sdm-traps",
        raw_text='items."0"', target_text='items."0"',
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dot", target_version_id="v-dot-1",
        migration_verdict="translated",  # LIES!
        recorded_at_utc=T_1,
    )
    rep = sdm.evaluate_selector_dialect_migration(
        migration_run_id="sdm-traps", inventory=None,
        dialects=dialects, versions=versions,
        selectors=[s_slice, s_dot, s_neg, s_miss, s_quot],
        fixture_documents=fx, as_of_utc=AS_OF,
    )
    assert rep["verdict"] == "blocked_selector_migration_violation"
    assert rep["selector_verdicts_derived"] == {
        "sel-slice": "partial",
        "sel-dot": "blocked",
        "sel-neg": "blocked",
        "sel-miss": "partial",
        "sel-quot": "partial",
    }
    trap_kinds = {(t["selector_id"], t["trap_kind"]) for t in rep["traps_derived"]}
    assert ("sel-slice", "slice_inclusivity_flip") in trap_kinds
    assert ("sel-dot", "leading_dot_parse_error") in trap_kinds
    assert ("sel-neg", "negative_index_behavior_flip") in trap_kinds
    assert ("sel-miss", "missing_vs_null_conflation") in trap_kinds
    assert ("sel-quot", "quoting_key_change") in trap_kinds


def test_untranslatable_constructs_and_dialect_inference_honesty() -> None:
    # Inference from shape is never certain
    inf = sdm.infer_dialect_from_shape(".user.name")
    assert inf["origin"] == "inferred"
    assert inf["certain"] is False
    assert inf["confidence"] < 1.0

    kw = _complete_kwargs("sdm-untrans")
    # Replace selector with put subcommand claimed translated
    bad_sel = sdm.build_selector_record(
        selector_id="sel-put", migration_run_id="sdm-untrans",
        raw_text="put -t string user.name", target_text="user.name",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", recorded_at_utc=T_1,
    )
    kw["selectors"] = [bad_sel]
    kw["fixture_documents"] = [_default_fixture("sdm-untrans")]
    kw["constructs"] = [
        sdm.build_construct_record(
            construct_id="c-put", migration_run_id="sdm-untrans", selector_id="sel-put",
            dialect_id="d-dasel", construct_kind="put_subcommand", translatable=True,  # LIE
            recorded_at_utc=T_1,
        )
    ]
    kw["translated_selectors"] = []
    kw["inventory"] = None
    rep = sdm.evaluate_selector_dialect_migration(**kw)
    assert rep["verdict"] == "blocked_selector_migration_violation"
    assert "untranslatable_approximated:c-put:put_subcommand" in rep["refusals"]
    assert "untranslatable_claimed_translated:sel-put" in rep["refusals"]
    assert "untranslatable_construct_dropped_from_inventory" in rep["refusals"]

    # Inferred dialect claimed certain blocks
    kw2 = _complete_kwargs("sdm-inf-cert")
    kw2["inventory"] = None
    kw2["fixture_documents"] = [_default_fixture("sdm-inf-cert")]
    kw2["selectors"] = [
        sdm.build_selector_record(
            selector_id="sel-ic", migration_run_id="sdm-inf-cert",
            raw_text=".user.name", target_text="user.name",
            source_dialect_id="d-dasel", source_version_id="v-dasel-2",
            target_dialect_id="d-dasel", target_version_id="v-dasel-3",
            version_origin="inferred", inferred_confidence=1.0, inferred_certain=True,
            migration_verdict="translated", recorded_at_utc=T_1,
        )
    ]
    kw2["constructs"] = []
    kw2["translated_selectors"] = []
    rep2 = sdm.evaluate_selector_dialect_migration(**kw2)
    assert rep2["verdict"] == "blocked_selector_migration_violation"
    assert "inferred_dialect_claimed_certain:sel-ic" in rep2["refusals"]


def test_unversioned_selector_ghost_version_and_empty_fixtures() -> None:
    dialects, versions = _base_dialects_and_versions()
    ghost_v = sdm.build_version_record(
        version_id="v-ghost", dialect_id="d-dasel", major=9, minor=0, label="v9",
        slice_inclusive=True, negative_index_allowed=False, leading_dot_allowed=False,
        missing_vs_null_strict=True, quoting_mode="double_only_literal",
        is_ghost=True, recorded_at_utc=T_1,
    )
    s_unv = sdm.build_selector_record(
        selector_id="sel-unv", migration_run_id="sdm-unv",
        raw_text="user.name", target_text="user.name",
        source_dialect_id=None, source_version_id=None,
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        version_origin="missing", migration_verdict="translated",  # LIE
        recorded_at_utc=T_1,
    )
    s_ghost = sdm.build_selector_record(
        selector_id="sel-gh", migration_run_id="sdm-unv",
        raw_text="user.name", target_text="user.name",
        source_dialect_id="d-dasel", source_version_id="v-ghost",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", recorded_at_utc=T_1,
    )
    # Empty fixture set -> never proven equivalent!
    rep = sdm.evaluate_selector_dialect_migration(
        migration_run_id="sdm-unv", inventory=None,
        dialects=dialects, versions=[*versions, ghost_v],
        selectors=[s_unv, s_ghost], fixture_documents=[], as_of_utc=AS_OF,
    )
    assert rep["verdict"] == "blocked_selector_migration_violation"
    assert rep["selector_verdicts_derived"]["sel-unv"] == "unknown_dialect"
    assert "ghost_version_declared:v-ghost" in rep["refusals"]
    assert "unversioned_selector_not_unknown:sel-unv" in rep["refusals"]

    # Empty fixtures with valid versioned selector -> never complete_migration_verified
    kw_empty = _complete_kwargs("sdm-ef")
    kw_empty["fixture_documents"] = []
    kw_empty["inventory"] = None
    kw_empty["selectors"] = [
        sdm.build_selector_record(
            selector_id="sel-1", migration_run_id="sdm-ef",
            raw_text=".user.name", target_text="user.name",
            source_dialect_id="d-dasel", source_version_id="v-dasel-2",
            target_dialect_id="d-dasel", target_version_id="v-dasel-3",
            migration_verdict="translated", recorded_at_utc=T_1,
        )
    ]
    kw_empty["constructs"] = []
    kw_empty["translated_selectors"] = []
    rep_ef = sdm.evaluate_selector_dialect_migration(**kw_empty)
    assert rep_ef["verdict"] != "complete_migration_verified"
    assert "empty_fixtures_claimed_equivalent:sel-1" in rep_ef["refusals"]


def test_missing_empty_inventory_weakening_and_subset_whole_scope() -> None:
    kw = _complete_kwargs()
    # Missing inventory -> unknown_incomplete
    kw_noinv = copy.deepcopy(kw)
    kw_noinv["inventory"] = None
    assert sdm.evaluate_selector_dialect_migration(**kw_noinv)["verdict"] == "unknown_incomplete"

    # Empty untranslatable set without zero_untranslatable_expected=True -> unknown_incomplete
    kw_unz = copy.deepcopy(kw)
    kw_unz["inventory"] = sdm.build_inventory_record(
        inventory_id="inv-unz", migration_run_id=kw["migration_run_id"],
        inventory_label="Migration complete verified",
        expected_dialect_ids=[d["dialect_id"] for d in kw["dialects"]],
        expected_version_ids=[v["version_id"] for v in kw["versions"]],
        expected_selector_ids=["sel-1", "sel-2"],
        expected_construct_ids=["c-1", "c-2", "c-3"],
        expected_translated_ids=["tr-1", "tr-2"],
        expected_partial_ids=[], expected_blocked_ids=[], expected_untranslatable_ids=[],
        expected_trap_ids=[], expected_fixture_doc_ids=["fd-1"],
        expected_difference_ids=[], expected_unknown_dialect_ids=[],
        zero_untranslatable_expected=False,  # NOT declared!
        zero_differences_expected=True, zero_blocked_expected=True,
        zero_partial_expected=True, zero_traps_expected=True,
        zero_unknown_dialects_expected=True, recorded_at_utc=T_1,
    )
    rep_unz = sdm.evaluate_selector_dialect_migration(**kw_unz)
    assert rep_unz["verdict"] == "unknown_incomplete"
    assert "unverified_empty_untranslatable_set" in rep_unz["reasons"]

    # Inventory weakening against reference_inventory blocks
    ref_inv = copy.deepcopy(kw["inventory"])
    ref_inv["expected_selector_ids"] = ["sel-1", "sel-2", "sel-dropped"]
    kw_wk = copy.deepcopy(kw)
    kw_wk["reference_inventory"] = ref_inv
    kw_wk["declared_scope"] = "wholefleet"  # concatenated synonym
    rep_wk = sdm.evaluate_selector_dialect_migration(**kw_wk)
    assert rep_wk["verdict"] == "blocked_selector_migration_violation"
    assert "inventory_weakening_dropped:expected_selector_ids" in rep_wk["refusals"]
    assert "subset_migration_presented_as_whole" in rep_wk["refusals"]


def test_polarity_metamorphic_and_selector_anomalies() -> None:
    # Hedged/negated/minimizing labels NEVER read complete_migration_verified
    for bad_lbl in (
        "essentially complete",
        "complete-ish",
        "not incomplete",
        "complete except x",
        "mostly equivalent",
        "almost no differences",
        "partially migrated",
        "no differences except slice",
    ):
        kw = _complete_kwargs()
        kw["declared_label"] = bad_lbl
        rep = sdm.evaluate_selector_dialect_migration(**kw)
        assert rep["verdict"] != "complete_migration_verified", (bad_lbl, rep["verdict"])

    # Meaning-preserving case/punctuation/curly-quote transform preserves verdict
    kw_mp = _complete_kwargs()
    kw_mp["declared_label"] = "Migration  COMPLETE — Verified!"
    rep_mp = sdm.evaluate_selector_dialect_migration(**kw_mp)
    assert rep_mp["verdict"] == "complete_migration_verified"

    # Equivalent selector spellings in same dialect detected as duplicate (never double-counted!)
    kw_dup = _complete_kwargs("sdm-eqdup")
    kw_dup["inventory"] = None
    kw_dup["fixture_documents"] = [_default_fixture("sdm-eqdup")]
    kw_dup["constructs"] = []
    kw_dup["translated_selectors"] = []
    kw_dup["selectors"] = [
        sdm.build_selector_record(
            selector_id="sel-a", migration_run_id="sdm-eqdup",
            raw_text="user.name", target_text="user.name",
            source_dialect_id="d-dasel", source_version_id="v-dasel-3",
            target_dialect_id="d-dasel", target_version_id="v-dasel-3",
            migration_verdict="translated", recorded_at_utc=T_1,
        ),
        sdm.build_selector_record(
            selector_id="sel-b", migration_run_id="sdm-eqdup",
            raw_text="user['name']", target_text="user.name",
            source_dialect_id="d-dasel", source_version_id="v-dasel-3",
            target_dialect_id="d-dasel", target_version_id="v-dasel-3",
            migration_verdict="translated", recorded_at_utc=T_1,
        ),
    ]
    rep_dup = sdm.evaluate_selector_dialect_migration(**kw_dup)
    assert rep_dup["denominator"]["duplicate_selector_count"] == 1
    assert rep_dup["verdict"] != "complete_migration_verified"

    # Zero-width / homoglyph / double-dot / duplicate-slash anomalies flagged
    for bad_sel_txt in ("user\u200b.name", "us\u0435r.name", "user..name", "user//name"):
        kw_an = _complete_kwargs("sdm-anom")
        kw_an["inventory"] = None
        kw_an["fixture_documents"] = [_default_fixture("sdm-anom")]
        kw_an["constructs"] = []
        kw_an["translated_selectors"] = []
        kw_an["selectors"] = [
            sdm.build_selector_record(
                selector_id="sel-an", migration_run_id="sdm-anom",
                raw_text=bad_sel_txt, target_text="user.name",
                source_dialect_id="d-dasel", source_version_id="v-dasel-3",
                target_dialect_id="d-dasel", target_version_id="v-dasel-3",
                migration_verdict="translated", recorded_at_utc=T_1,
            )
        ]
        rep_an = sdm.evaluate_selector_dialect_migration(**kw_an)
        assert rep_an["verdict"] != "complete_migration_verified", bad_sel_txt
        assert rep_an["path_anomalies"], bad_sel_txt


def test_policy_coercion_forgery_replay_and_kg_export() -> None:
    # Policy flips & strict type coercion
    for bad_pol in (
        {"skip_verification": True},
        {"trust_supplied_counts": True},
        {"unknown_floor": 1},
        {"allow_unversioned_as_current": True},
        {"allow_inferred_as_certain": True},
        {"allow_approximated_untranslatable": True},
        {"require_explicit_version": False},
        {"max_selectors": True},
        {"max_selectors": 0},
        {"max_selectors": -5},
        {"max_selectors": 10**400},
        {"max_selectors": "10"},
        {"allow_silent_trap": "false"},
        {"max_record_age_seconds": math.nan},
    ):
        with pytest.raises(sdm.SelectorDialectMigrationFailure):
            sdm.build_policy(bad_pol)

    # Structured version required (bare string version rejected)
    with pytest.raises(sdm.SelectorDialectMigrationFailure):
        sdm.build_version_record(
            version_id="v-bad", dialect_id="d-dasel", major="2", minor=0, label="v2",  # type: ignore[arg-type]
            slice_inclusive=False, negative_index_allowed=True, leading_dot_allowed=True,
            missing_vs_null_strict=True, quoting_mode="single_or_double_literal",
            recorded_at_utc=T_1,
        )

    # Post-seal edit & missing seal raise SelectorDialectMigrationFailure (never raw KeyError!)
    kw = _complete_kwargs()
    rep = sdm.evaluate_selector_dialect_migration(**kw)
    tampered = copy.deepcopy(rep)
    tampered["verdict"] = "complete_migration_verified"
    tampered["denominator"]["translated_count"] = 999
    with pytest.raises(sdm.SelectorDialectMigrationFailure):
        sdm.export_sdm_kg_triples(tampered, source_kwargs=kw)

    no_seal = {k: v for k, v in rep.items() if k != "report_seal"}
    with pytest.raises(sdm.SelectorDialectMigrationFailure):
        sdm.export_sdm_kg_triples(no_seal)

    # Valid KG export preserves counts/verdicts verbatim and absence_claimable=false
    kg = sdm.export_sdm_kg_triples(rep, source_kwargs=kw)
    assert kg["port"] == "kg_triples/1"
    assert kg["source_binding_verified"] is True
    assert kg["absence_claimable"] is False
    tmap = {(t["p"], t["o"]) for t in kg["triples"]}
    assert ("sdm:verdict", "complete_migration_verified") in tmap
    assert ("sdm:absence_claimable", "false") in tmap

    # No-source KG export downgrades honestly
    kg_ns = sdm.export_sdm_kg_triples(rep)
    assert kg_ns["source_binding_verified"] is False
    assert kg_ns["verdict"] == "unknown_unverified_no_source"

    # Cross-run replay blocked
    kw_rep = _complete_kwargs("sdm-run-a")
    other_sel = sdm.build_selector_record(
        selector_id="sel-x", migration_run_id="sdm-run-b",
        raw_text="user.name", target_text="user.name",
        source_dialect_id="d-dasel", source_version_id="v-dasel-3",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", recorded_at_utc=T_1,
    )
    kw_rep["selectors"].append(other_sel)
    rep_cr = sdm.evaluate_selector_dialect_migration(**kw_rep)
    assert rep_cr["verdict"] == "blocked_selector_migration_violation"
    assert any(r.startswith("cross_run_replay:") for r in rep_cr["refusals"])
