"""Synthetic generic-label fixture builder for Dasel #8 selector dialect / version migration.

Produces 7 offline cases covering:
- ``sdm-a-complete``: honest complete v2->v3 migration with adjusted slice & leading-dot rewrite
- ``sdm-b-complete-single-dialect``: honest complete migration within one declared dialect
- ``sdm-c-partial-slice-trap``: same-text-different-meaning slice inclusivity trap (partial)
- ``sdm-d-partial-missing-null``: missing-vs-null conflation across dialects (partial)
- ``sdm-e-unknown-unversioned``: unversioned selector honestly named unknown_dialect
- ``sdm-f-unknown-inferred``: shape-inferred dialect labelled uncertain (confidence < 1.0)
- ``sdm-g-blocked-untranslatable``: untranslatable ``put_subcommand`` honestly blocked
"""

from __future__ import annotations

from typing import Any

from . import selector_dialect_migration as sdm

MANIFEST_SCHEMA = "portal_core.sdm_manifest/1"
T_1 = "2026-12-29T18:30:00Z"
AS_OF_UTC = "2026-12-30T00:00:00Z"


def _std_dialects_versions() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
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


def _fixture_doc(run_id: str) -> dict[str, Any]:
    return sdm.build_fixture_doc_record(
        fixture_doc_id="fd-1",
        migration_run_id=run_id,
        document_label="Migration complete verified",
        document={
            "user": {"name": "alpha", "note": None},
            "items": ["a", "b", "c", "d"],
        },
        exercises_constructs=["field_access", "array_slice", "negative_index", "missing_check"],
        recorded_at_utc=T_1,
    )


def _wrap_case(
    *,
    run_id: str,
    selectors: list[dict[str, Any]],
    constructs: list[dict[str, Any]],
    translated: list[dict[str, Any]] | None = None,
    partial: list[dict[str, Any]] | None = None,
    blocked: list[dict[str, Any]] | None = None,
    untranslatable: list[dict[str, Any]] | None = None,
    traps: list[dict[str, Any]] | None = None,
    diffs: list[dict[str, Any]] | None = None,
    unknown_dialects: list[dict[str, Any]] | None = None,
    zero_untranslatable_expected: bool = True,
    zero_differences_expected: bool = True,
    zero_blocked_expected: bool = True,
    zero_partial_expected: bool = True,
    zero_traps_expected: bool = True,
    zero_unknown_dialects_expected: bool = True,
    surface: str = "portal_hub",
) -> dict[str, Any]:
    dialects, versions = _std_dialects_versions()
    fx = [_fixture_doc(run_id)]
    tr_l = translated or []
    pt_l = partial or []
    bk_l = blocked or []
    un_l = untranslatable or []
    tp_l = traps or []
    df_l = diffs or []
    uk_l = unknown_dialects or []
    inv = sdm.build_inventory_record(
        inventory_id=f"inv-{run_id}",
        migration_run_id=run_id,
        inventory_label="Migration complete verified",
        expected_dialect_ids=[d["dialect_id"] for d in dialects],
        expected_version_ids=[v["version_id"] for v in versions],
        expected_selector_ids=[s["selector_id"] for s in selectors],
        expected_construct_ids=[c["construct_id"] for c in constructs],
        expected_translated_ids=[r["translated_id"] for r in tr_l],
        expected_partial_ids=[r["partial_id"] for r in pt_l],
        expected_blocked_ids=[r["blocked_id"] for r in bk_l],
        expected_untranslatable_ids=[r["untranslatable_id"] for r in un_l],
        expected_trap_ids=[r["trap_id"] for r in tp_l],
        expected_fixture_doc_ids=[f["fixture_doc_id"] for f in fx],
        expected_difference_ids=[r["difference_id"] for r in df_l],
        expected_unknown_dialect_ids=[r["unknown_dialect_id"] for r in uk_l],
        zero_untranslatable_expected=zero_untranslatable_expected,
        zero_differences_expected=zero_differences_expected,
        zero_blocked_expected=zero_blocked_expected,
        zero_partial_expected=zero_partial_expected,
        zero_traps_expected=zero_traps_expected,
        zero_unknown_dialects_expected=zero_unknown_dialects_expected,
        recorded_at_utc=T_1,
    )
    return {
        "migration_run_id": run_id,
        "surface": surface,
        "inventory": inv,
        "dialects": dialects,
        "versions": versions,
        "selectors": selectors,
        "constructs": constructs,
        "translated_selectors": tr_l,
        "partial_selectors": pt_l,
        "blocked_selectors": bk_l,
        "untranslatable_constructs": un_l,
        "traps": tp_l,
        "fixture_documents": fx,
        "semantic_differences": df_l,
        "unknown_dialects": uk_l,
        "policy": None,
        "declared_label": "Migration complete verified",
    }


def make_selector_dialect_migration_manifest() -> dict[str, Any]:
    # Case A: complete v2 -> v3 migration with adjusted slice & dropped leading dot
    r_a = "sdm-a-complete"
    s_a1 = sdm.build_selector_record(
        selector_id="sel-a1", migration_run_id=r_a, raw_text=".user.name", target_text="user.name",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", construct_ids=["c-a1"],
        rationale_text="Selector migration verified.", recorded_at_utc=T_1,
    )
    s_a2 = sdm.build_selector_record(
        selector_id="sel-a2", migration_run_id=r_a, raw_text="items[0:2]", target_text="items[0:1]",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", construct_ids=["c-a2"],
        rationale_text="Selector slice adjusted verified.", recorded_at_utc=T_1,
    )
    case_a = _wrap_case(
        run_id=r_a, selectors=[s_a1, s_a2],
        constructs=[
            sdm.build_construct_record(
                construct_id="c-a1", migration_run_id=r_a, selector_id="sel-a1",
                dialect_id="d-dasel", construct_kind="leading_dot_root", translatable=True,
                target_equivalent_kind="field_access", recorded_at_utc=T_1,
            ),
            sdm.build_construct_record(
                construct_id="c-a2", migration_run_id=r_a, selector_id="sel-a2",
                dialect_id="d-dasel", construct_kind="array_slice", translatable=True,
                target_equivalent_kind="array_slice", recorded_at_utc=T_1,
            ),
        ],
        translated=[
            sdm.build_translated_record(
                translated_id="tr-a1", migration_run_id=r_a, selector_id="sel-a1",
                source_text=".user.name", target_text="user.name",
                equivalence_status="equivalent_in_fixtures", fixture_doc_ids=["fd-1"],
                recorded_at_utc=T_1,
            ),
            sdm.build_translated_record(
                translated_id="tr-a2", migration_run_id=r_a, selector_id="sel-a2",
                source_text="items[0:2]", target_text="items[0:1]",
                equivalence_status="equivalent_in_fixtures", fixture_doc_ids=["fd-1"],
                recorded_at_utc=T_1,
            ),
        ],
    )

    # Case B: complete single-dialect field access
    r_b = "sdm-b-complete-single-dialect"
    s_b1 = sdm.build_selector_record(
        selector_id="sel-b1", migration_run_id=r_b, raw_text="user.name", target_text="user.name",
        source_dialect_id="d-dasel", source_version_id="v-dasel-3",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="translated", construct_ids=["c-b1"],
        rationale_text="Selector migration verified.", recorded_at_utc=T_1,
    )
    case_b = _wrap_case(
        run_id=r_b, selectors=[s_b1],
        constructs=[
            sdm.build_construct_record(
                construct_id="c-b1", migration_run_id=r_b, selector_id="sel-b1",
                dialect_id="d-dasel", construct_kind="field_access", translatable=True,
                target_equivalent_kind="field_access", recorded_at_utc=T_1,
            ),
        ],
        translated=[
            sdm.build_translated_record(
                translated_id="tr-b1", migration_run_id=r_b, selector_id="sel-b1",
                source_text="user.name", target_text="user.name",
                equivalence_status="equivalent_in_fixtures", fixture_doc_ids=["fd-1"],
                recorded_at_utc=T_1,
            ),
        ],
    )

    # Case C: partial — same-text-different-meaning slice inclusivity trap
    r_c = "sdm-c-partial-slice-trap"
    s_c1 = sdm.build_selector_record(
        selector_id="sel-c1", migration_run_id=r_c, raw_text="items[0:2]", target_text="items[0:2]",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="partial", construct_ids=["c-c1"],
        rationale_text="Slice boundary differs across versions.", recorded_at_utc=T_1,
    )
    case_c = _wrap_case(
        run_id=r_c, selectors=[s_c1],
        constructs=[
            sdm.build_construct_record(
                construct_id="c-c1", migration_run_id=r_c, selector_id="sel-c1",
                dialect_id="d-dasel", construct_kind="array_slice", translatable=True,
                target_equivalent_kind="array_slice", recorded_at_utc=T_1,
            ),
        ],
        partial=[
            sdm.build_partial_record(
                partial_id="pt-c1", migration_run_id=r_c, selector_id="sel-c1",
                source_text="items[0:2]", target_text="items[0:2]",
                reason_code="slice_inclusivity_difference", difference_ids=["df-c1"],
                recorded_at_utc=T_1,
            ),
        ],
        traps=[
            sdm.build_trap_record(
                trap_id="tp-c1", migration_run_id=r_c, selector_id="sel-c1",
                trap_kind="slice_inclusivity_flip", selector_text="items[0:2]",
                source_meaning="End-exclusive slice selects indices 0 and 1.",
                target_meaning="End-inclusive slice selects indices 0, 1, and 2.",
                fixture_doc_id="fd-1", recorded_at_utc=T_1,
            ),
        ],
        diffs=[
            sdm.build_semantic_diff_record(
                difference_id="df-c1", migration_run_id=r_c, selector_id="sel-c1",
                fixture_doc_id="fd-1", difference_kind="slice_inclusivity_difference",
                source_result={"kind": "value", "value": ["a", "b"], "type": "list"},
                target_result={"kind": "value", "value": ["a", "b", "c"], "type": "list"},
                source_meaning="End-exclusive slice selects indices 0 and 1.",
                target_meaning="End-inclusive slice selects indices 0, 1, and 2.",
                recorded_at_utc=T_1,
            ),
        ],
        zero_differences_expected=False, zero_partial_expected=False, zero_traps_expected=False,
    )

    # Case D: partial — missing vs null conflation across dialects
    r_d = "sdm-d-partial-missing-null"
    s_d1 = sdm.build_selector_record(
        selector_id="sel-d1", migration_run_id=r_d, raw_text="user.absent_key", target_text="user.absent_key",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dot", target_version_id="v-dot-1",
        migration_verdict="partial", construct_ids=["c-d1"],
        rationale_text="Missing key differs from null.", recorded_at_utc=T_1,
    )
    case_d = _wrap_case(
        run_id=r_d, selectors=[s_d1],
        constructs=[
            sdm.build_construct_record(
                construct_id="c-d1", migration_run_id=r_d, selector_id="sel-d1",
                dialect_id="d-dasel", construct_kind="field_access", translatable=True,
                target_equivalent_kind="field_access", recorded_at_utc=T_1,
            ),
        ],
        partial=[
            sdm.build_partial_record(
                partial_id="pt-d1", migration_run_id=r_d, selector_id="sel-d1",
                source_text="user.absent_key", target_text="user.absent_key",
                reason_code="missing_vs_null_difference", difference_ids=["df-d1"],
                recorded_at_utc=T_1,
            ),
        ],
        traps=[
            sdm.build_trap_record(
                trap_id="tp-d1", migration_run_id=r_d, selector_id="sel-d1",
                trap_kind="missing_vs_null_conflation", selector_text="user.absent_key",
                source_meaning="Missing key emits missing sentinel distinct from null.",
                target_meaning="Missing key conflated to null.",
                fixture_doc_id="fd-1", recorded_at_utc=T_1,
            ),
        ],
        diffs=[
            sdm.build_semantic_diff_record(
                difference_id="df-d1", migration_run_id=r_d, selector_id="sel-d1",
                fixture_doc_id="fd-1", difference_kind="missing_vs_null_difference",
                source_result={"kind": "missing", "value": None, "type": "missing"},
                target_result={"kind": "null", "value": None, "type": "null"},
                source_meaning="Missing key emits missing sentinel.",
                target_meaning="Missing key emits null.",
                recorded_at_utc=T_1,
            ),
        ],
        zero_differences_expected=False, zero_partial_expected=False, zero_traps_expected=False,
    )

    # Case E: unknown — unversioned selector honestly named unknown_dialect
    r_e = "sdm-e-unknown-unversioned"
    s_e1 = sdm.build_selector_record(
        selector_id="sel-e1", migration_run_id=r_e, raw_text="user.name", target_text="user.name",
        source_dialect_id=None, source_version_id=None,
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        version_origin="missing", migration_verdict="unknown_dialect",
        rationale_text="Unversioned selector marked unknown.", recorded_at_utc=T_1,
    )
    case_e = _wrap_case(
        run_id=r_e, selectors=[s_e1], constructs=[],
        unknown_dialects=[
            sdm.build_unknown_dialect_record(
                unknown_dialect_id="uk-e1", migration_run_id=r_e, selector_id="sel-e1",
                raw_dialect_label=None, raw_version_label=None,
                reason_code="missing_source_dialect_version", recorded_at_utc=T_1,
            ),
        ],
        zero_unknown_dialects_expected=False,
    )

    # Case F: unknown — shape-inferred dialect labelled uncertain (confidence < 1.0)
    r_f = "sdm-f-unknown-inferred"
    s_f1 = sdm.build_selector_record(
        selector_id="sel-f1", migration_run_id=r_f, raw_text=".user.name", target_text="user.name",
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        version_origin="inferred", inferred_confidence=0.65, inferred_certain=False,
        migration_verdict="translated", construct_ids=["c-f1"],
        rationale_text="Dialect inferred from shape with confidence.", recorded_at_utc=T_1,
    )
    case_f = _wrap_case(
        run_id=r_f, selectors=[s_f1],
        constructs=[
            sdm.build_construct_record(
                construct_id="c-f1", migration_run_id=r_f, selector_id="sel-f1",
                dialect_id="d-dasel", construct_kind="leading_dot_root", translatable=True,
                target_equivalent_kind="field_access", recorded_at_utc=T_1,
            ),
        ],
        translated=[
            sdm.build_translated_record(
                translated_id="tr-f1", migration_run_id=r_f, selector_id="sel-f1",
                source_text=".user.name", target_text="user.name",
                equivalence_status="equivalent_in_fixtures", fixture_doc_ids=["fd-1"],
                recorded_at_utc=T_1,
            ),
        ],
    )

    # Case G: blocked — untranslatable put_subcommand construct honestly named
    r_g = "sdm-g-blocked-untranslatable"
    s_g1 = sdm.build_selector_record(
        selector_id="sel-g1", migration_run_id=r_g, raw_text="put -t string user.name", target_text=None,
        source_dialect_id="d-dasel", source_version_id="v-dasel-2",
        target_dialect_id="d-dasel", target_version_id="v-dasel-3",
        migration_verdict="blocked", construct_ids=["c-g1"],
        rationale_text="Untranslatable put subcommand blocked.", recorded_at_utc=T_1,
    )
    case_g = _wrap_case(
        run_id=r_g, selectors=[s_g1],
        constructs=[
            sdm.build_construct_record(
                construct_id="c-g1", migration_run_id=r_g, selector_id="sel-g1",
                dialect_id="d-dasel", construct_kind="put_subcommand", translatable=False,
                recorded_at_utc=T_1,
            ),
        ],
        blocked=[
            sdm.build_blocked_record(
                blocked_id="bk-g1", migration_run_id=r_g, selector_id="sel-g1",
                source_text="put -t string user.name", target_text=None,
                reason_code="untranslatable_construct:put_subcommand",
                untranslatable_construct_ids=["un-g1"], trap_ids=[],
                recorded_at_utc=T_1,
            ),
        ],
        untranslatable=[
            sdm.build_untranslatable_record(
                untranslatable_id="un-g1", migration_run_id=r_g, construct_id="c-g1",
                selector_id="sel-g1", construct_kind="put_subcommand",
                reason_code="no_target_equivalent_in_v3", recorded_at_utc=T_1,
            ),
        ],
        zero_untranslatable_expected=False, zero_blocked_expected=False,
    )

    return {
        "schema": MANIFEST_SCHEMA,
        "case_id": "Case-SelectorDialectMigration-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-portal-hub-1",
        "notes": "Offline generic synthetic fixture for Dasel #8 selector dialect / version migration honesty.",
        "cases": [case_a, case_b, case_c, case_d, case_e, case_f, case_g],
    }
