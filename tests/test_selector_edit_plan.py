"""Comprehensive unit, 15-inventory, metamorphic, polarity, consent & negative-matrix tests for Dasel #3 selector-bound edit plan."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import selector_edit_plan as sep  # noqa: E402
from _compose import unified_selector as us  # noqa: E402

T_1 = "2026-12-30T00:00:00Z"
T_AS_OF = "2026-12-30T05:00:00Z"


def _make_complete_bundle(
    plan_id: str = "sep-complete",
    *,
    fmt_name: str = "json",
    src_text: str = '{"a": 1, "b": "keep"}',
    op: str = "set",
    selector_expr: str = "$.a",
    has_new_value: bool = True,
    new_value: object = 2,
    declared_type: str | None = "int",
    with_consent: bool = True,
    zero_changes_expected: bool = False,
) -> dict:
    fmt = sep.build_format_record(format_id="fmt-1", plan_id=plan_id, format_name=fmt_name, recorded_at_utc=T_1)
    ast_nodes, err = us.parse_selector_ast(selector_expr, query_id=plan_id, recorded_at_utc=T_1)
    assert err is None, f"unexpected AST error: {err}"
    src_dig = us.compute_text_digest(src_text)
    edit = sep.build_edit_op_record(
        edit_id="ed-1",
        plan_id=plan_id,
        document_id="doc-1",
        order=1,
        operation=op,
        selector_expr=selector_expr,
        target_path=selector_expr,
        declared_type=declared_type,
        has_new_value=has_new_value,
        new_value=new_value,
        rationale_text="Edit ed-1 verified and bound to declared selector path.",
        recorded_at_utc=T_1,
    )
    # Compute expected before/after values cleanly for stdlib JSON docs.
    parsed_before, _, p_err, _ = us._parse_document(fmt_name.strip().lower(), src_text)
    if p_err is None:
        pure_res = sep.apply_single_edit_pure(
            parsed_before,
            operation=op,
            ast_nodes=ast_nodes,
            has_new_value=has_new_value,
            new_value=new_value,
            declared_type=declared_type,
        )
        after_doc = pure_res["doc"]
        after_text = sep._canonical_json(after_doc)
        after_dig = us.compute_text_digest(after_text)
        b_leaves = sep.flatten_leaf_paths(parsed_before)
        a_leaves = sep.flatten_leaf_paths(after_doc)
        chg_paths = sorted(
            p for p in set(b_leaves) | set(a_leaves)
            if (p in b_leaves) != (p in a_leaves) or (p in b_leaves and (type(b_leaves[p]) is not type(a_leaves[p]) or b_leaves[p] != a_leaves[p]))
        )
        unchg_map = {p: b_leaves[p] for p in b_leaves if p not in chg_paths}
        rem_dig = sep.compute_remainder_digest(unchg_map)
        b_ex, b_val = bool(pure_res["before_exists"]), pure_res["before_value"]
        a_ex, a_val = bool(pure_res["after_exists"]), pure_res["after_value"]
        applied_ids = ["stp-1"] if pure_res["status"] == "applied" else []
        unapplied_ids = [] if pure_res["status"] == "applied" else ["stp-1"]
        applied_recs = [sep.build_apply_step_record(step_id="stp-1", plan_id=plan_id, edit_id="ed-1", status="applied", reason_text="Edit applied in preview.", recorded_at_utc=T_1)] if applied_ids else []
        unapplied_recs = [sep.build_apply_step_record(step_id="stp-1", plan_id=plan_id, edit_id="ed-1", status=pure_res["status"], reason_text=pure_res["reason"], recorded_at_utc=T_1)] if unapplied_ids else []
    else:
        after_dig = None
        chg_paths, unchg_map, rem_dig = [], {}, sep.compute_remainder_digest({})
        b_ex, b_val, a_ex, a_val = False, None, False, None
        applied_recs, unapplied_recs = [], []

    doc = sep.build_document_record(
        document_id="doc-1",
        plan_id=plan_id,
        label="Document doc-1",
        format_id="fmt-1",
        format_name=fmt_name,
        source_text=src_text,
        source_digest=src_dig,
        expected_digest=src_dig,
        declared_after_digest=after_dig,
        rationale_text="Document doc-1 edit plan preview verified and reconciled.",
        recorded_at_utc=T_1,
    )
    sdg = sep.build_source_digest_record(digest_id="sdg-1", plan_id=plan_id, document_id="doc-1", source_digest=src_dig, observed_digest=src_dig, recorded_at_utc=T_1)
    tpt = sep.build_target_path_record(path_id="tp-1", plan_id=plan_id, document_id="doc-1", edit_id="ed-1", target_path=selector_expr, recorded_at_utc=T_1)
    bef = sep.build_value_snapshot_record(snapshot_id="bef-1", plan_id=plan_id, document_id="doc-1", edit_id="ed-1", role="before", exists=b_ex, value_type=us._strict_type_name(b_val) if b_ex else "missing", value_digest=sep.compute_value_digest(b_val, exists=b_ex), recorded_at_utc=T_1)
    aft = sep.build_value_snapshot_record(snapshot_id="aft-1", plan_id=plan_id, document_id="doc-1", edit_id="ed-1", role="after", exists=a_ex, value_type=us._strict_type_name(a_val) if a_ex else "missing", value_digest=sep.compute_value_digest(a_val, exists=a_ex), recorded_at_utc=T_1)
    chgs = [sep.build_changed_path_record(change_id=f"chg-{i+1}", plan_id=plan_id, document_id="doc-1", path=p, operation=op, before_type=us._strict_type_name(b_val) if b_ex else "missing", after_type=us._strict_type_name(a_val) if a_ex else "missing", recorded_at_utc=T_1) for i, p in enumerate(chg_paths)]
    rems = [sep.build_unchanged_remainder_record(remainder_id="rem-1", plan_id=plan_id, document_id="doc-1", paths=sorted(unchg_map.keys()), remainder_digest=rem_dig, recorded_at_utc=T_1)] if p_err is None else []

    p_dig = sep.compute_plan_digest(plan_id=plan_id, documents=[doc], edit_ops=[edit])
    consents = [sep.build_consent_record(consent_id="cns-1", plan_id=plan_id, plan_digest=p_dig, approver_id="reviewer-1", approved=True, recorded_at_utc=T_1)] if with_consent else []

    bundle = {
        "plan_id": plan_id,
        "formats": [fmt],
        "source_digests": [sdg],
        "ast_nodes": ast_nodes,
        "documents": [doc],
        "edit_ops": [edit],
        "target_paths": [tpt],
        "before_values": [bef],
        "after_values": [aft],
        "changed_paths": chgs,
        "unchanged_remainders": rems,
        "conflicting_edits": [],
        "applied_records": applied_recs,
        "unapplied_records": unapplied_recs,
        "consent_records": consents,
        "stale_plan_records": [],
        "as_of_utc": T_AS_OF,
    }
    _rebind_inv(bundle, zero_changes_expected=zero_changes_expected)
    return bundle


def _rebind_inv(b: dict, *, zero_changes_expected: bool = False) -> None:
    b["inventory"] = sep.build_inventory_record(
        inventory_id="inv-1",
        plan_id=b["plan_id"],
        recorded_at_utc=T_1,
        expected_document_ids=[x["document_id"] for x in b["documents"]],
        expected_format_ids=[x["format_id"] for x in b["formats"]],
        expected_source_digest_ids=[x["digest_id"] for x in b["source_digests"]],
        expected_ast_node_ids=[x["node_id"] for x in b["ast_nodes"]],
        expected_edit_op_ids=[x["edit_id"] for x in b["edit_ops"]],
        expected_target_path_ids=[x["path_id"] for x in b["target_paths"]],
        expected_before_value_ids=[x["snapshot_id"] for x in b["before_values"]],
        expected_after_value_ids=[x["snapshot_id"] for x in b["after_values"]],
        expected_changed_path_ids=[x["change_id"] for x in b["changed_paths"]],
        expected_unchanged_remainder_ids=[x["remainder_id"] for x in b["unchanged_remainders"]],
        expected_conflicting_edit_ids=[x["conflict_id"] for x in b["conflicting_edits"]],
        expected_applied_ids=[x["step_id"] for x in b["applied_records"]],
        expected_unapplied_ids=[x["step_id"] for x in b["unapplied_records"]],
        expected_consent_bound_ids=[x["consent_id"] for x in b["consent_records"]],
        expected_stale_plan_ids=[x["stale_id"] for x in b["stale_plan_records"]],
        zero_changes_expected=zero_changes_expected,
    )


def test_benign_complete_no_write_atomic_consent_and_delete_noop(tmp_path: Path) -> None:
    b = _make_complete_bundle()
    orig_src = b["documents"][0]["source_text"]
    rep = sep.evaluate_selector_edit_plan(**b)
    assert rep["verdict"] == "edit_plan_complete_verified"
    assert rep["complete"] is True
    assert rep["consent_bound"] is True
    assert rep["source_mutated"] is False
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["declared_edits"] == 1
    assert rep["denominator"]["applied_count"] == 1
    assert rep["denominator"]["changed_path_count"] == 1
    assert rep["denominator"]["edits_reconciled"] is True
    assert b["documents"][0]["source_text"] == orig_src  # Pure no-write invariant!
    assert sep.verify_report_seal(rep, source_kwargs=b)["source_binding_verified"] is True

    # Atomic replace succeeds ONLY with bound consent + matching source digest + matching after_digest!
    target = tmp_path / "doc.json"
    target.write_text(orig_src, encoding="utf-8")
    new_text = sep._canonical_json({"a": 2, "b": "keep"})
    wr = sep.apply_plan_atomic_file(target, report=rep, source_kwargs=b, new_content=new_text)
    assert wr["written"] is True
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 2, "b": "keep"}

    # Stale on-disk file refuses atomic write!
    with pytest.raises(sep.SelectorEditPlanFailure, match="stale"):
        sep.apply_plan_atomic_file(target, report=rep, source_kwargs=b, new_content=new_text)

    # Missing consent refuses apply_requested=True and atomic write!
    b_nc = _make_complete_bundle("sep-no-consent", with_consent=False)
    rep_nc = sep.evaluate_selector_edit_plan(**b_nc, apply_requested=True)
    assert rep_nc["verdict"] == "blocked_edit_plan_violation"
    assert "write_without_plan_bound_consent_refused" in rep_nc["refusals"]

    # Delete of missing path = named no_op_edit_plan (never success-claimed edit!).
    b_del = _make_complete_bundle(
        "sep-del-noop", op="delete", selector_expr="$.missing", has_new_value=False, new_value=None, declared_type=None, zero_changes_expected=True
    )
    rep_del = sep.evaluate_selector_edit_plan(**b_del)
    assert rep_del["verdict"] == "no_op_edit_plan"
    assert rep_del["denominator"]["no_op_count"] == 1
    assert rep_del["denominator"]["applied_count"] == 0

    # Claiming delete-missing as applied blocks!
    b_del_lie = copy.deepcopy(b_del)
    b_del_lie["edit_ops"][0]["claimed_status"] = "applied"
    b_del_lie["edit_ops"][0]["edit_seal"] = sep.compute_edit_op_seal(b_del_lie["edit_ops"][0])
    assert "delete_missing_claimed_success_refused" in sep.evaluate_selector_edit_plan(**b_del_lie)["refusals"]


def test_type_preservation_conflicts_stale_plan_and_yaml_descoped() -> None:
    # String "false" for bool target blocked (never silent coercion!).
    b_sb = _make_complete_bundle("sep-str-bool", src_text='{"flag": true}', selector_expr="$.flag", new_value="false", declared_type="bool")
    assert "string_bool_coercion_blocked" in sep.evaluate_selector_edit_plan(**b_sb)["refusals"]

    # Number as string blocked.
    b_ns = _make_complete_bundle("sep-num-str", src_text='{"count": 5}', selector_expr="$.count", new_value="42", declared_type="int")
    assert "number_as_string_coercion_blocked" in sep.evaluate_selector_edit_plan(**b_ns)["refusals"]

    # Bool as int blocked.
    b_bi = _make_complete_bundle("sep-bool-int", src_text='{"count": 5}', selector_expr="$.count", new_value=True, declared_type="int")
    assert "bool_as_int_coercion_blocked" in sep.evaluate_selector_edit_plan(**b_bi)["refusals"]

    # Insert into wrong-type parent blocked.
    b_wp = _make_complete_bundle("sep-wrong-parent", src_text='{"arr": [1, 2]}', op="insert", selector_expr="$.arr.foo", new_value="x", declared_type="str")
    assert "wrong_type_parent_blocked" in sep.evaluate_selector_edit_plan(**b_wp)["refusals"]

    # Conflicting multi-edit to same path blocked!
    b_cf = _make_complete_bundle("sep-conflict")
    ed2 = sep.build_edit_op_record(
        edit_id="ed-2", plan_id="sep-conflict", document_id="doc-1", order=2,
        operation="delete", selector_expr="$.a", target_path="$.a",
        recorded_at_utc=T_1,
    )
    b_cf["edit_ops"].append(ed2)
    b_cf["conflicting_edits"] = [
        sep.build_conflict_record(conflict_id="cnf-1", plan_id="sep-conflict", document_id="doc-1", path="$.a", edit_ids=["ed-1", "ed-2"], reason_text="Overlapping edits on $.a.", recorded_at_utc=T_1)
    ]
    _rebind_inv(b_cf)
    rep_cf = sep.evaluate_selector_edit_plan(**b_cf)
    assert rep_cf["verdict"] == "blocked_edit_plan_violation"
    assert "conflicting_edits_refused" in rep_cf["refusals"]

    # Stale plan (source_digest != expected_digest) -> unknown_stale_plan (or blocked if tampered)!
    b_st = _make_complete_bundle("sep-stale")
    old_dig = "sha256:" + "0" * 64
    b_st["documents"][0]["expected_digest"] = old_dig
    b_st["documents"][0]["document_seal"] = sep.compute_document_seal(b_st["documents"][0])
    b_st["stale_plan_records"] = [
        sep.build_stale_plan_record(stale_id="stl-1", plan_id="sep-stale", document_id="doc-1", source_digest=b_st["documents"][0]["source_digest"], observed_digest=old_dig, reason_text="Source changed since plan.", recorded_at_utc=T_1)
    ]
    b_st["applied_records"] = []
    b_st["changed_paths"] = []
    b_st["unchanged_remainders"] = []
    b_st["before_values"] = []
    b_st["after_values"] = []
    _rebind_inv(b_st)
    assert sep.evaluate_selector_edit_plan(**b_st)["verdict"] == "unknown_stale_plan"

    # YAML / HCL / KDL de-scoped as unknown_unsupported_format (never regex-parsed).
    for bad_fmt in ("yaml", "YAML", "hcl", "kdl"):
        by = _make_complete_bundle(f"sep-{bad_fmt.lower()}", fmt_name=bad_fmt, src_text="a: 1\n")
        assert sep.evaluate_selector_edit_plan(**by)["verdict"] == "unknown_unsupported_format"


def test_negative_matrix_diff_honesty_policy_forgery_metamorphic_polarity_and_labels() -> None:
    # 1) Unchanged remainder digest mismatch refused!
    b_rem = _make_complete_bundle("sep-rem-bad")
    b_rem["unchanged_remainders"][0]["remainder_digest"] = "sha256:" + "f" * 64
    b_rem["unchanged_remainders"][0]["remainder_seal"] = sep.compute_unchanged_remainder_seal(b_rem["unchanged_remainders"][0])
    assert "unchanged_remainder_digest_mismatch_refused" in sep.evaluate_selector_edit_plan(**b_rem)["refusals"]

    # 2) After-digest mismatch refused!
    b_ad = _make_complete_bundle("sep-ad-bad")
    b_ad["documents"][0]["declared_after_digest"] = "sha256:" + "e" * 64
    b_ad["documents"][0]["document_seal"] = sep.compute_document_seal(b_ad["documents"][0])
    assert "after_digest_mismatch_refused" in sep.evaluate_selector_edit_plan(**b_ad)["refusals"]

    # 3) Missing / label-only inventory -> unknown_incomplete.
    b_ni = _make_complete_bundle("sep-no-inv")
    b_ni["inventory"] = None
    assert sep.evaluate_selector_edit_plan(**b_ni)["verdict"] == "unknown_incomplete"

    b_li = _make_complete_bundle("sep-lbl-inv")
    b_li["inventory"] = sep.build_inventory_record(inventory_id="inv-1", plan_id="sep-lbl-inv", recorded_at_utc=T_1, inventory_label="All edits covered")
    assert sep.evaluate_selector_edit_plan(**b_li)["verdict"] == "unknown_incomplete"

    # 4) Inventory weakening refused vs reference_inventory.
    b_wk = _make_complete_bundle("sep-wk")
    ref_inv = copy.deepcopy(b_wk["inventory"])
    ref_inv["expected_edit_op_ids"] = ["ed-1", "ed-2"]
    ref_inv["declared_edit_op_count"] = 2
    ref_inv["inventory_seal"] = sep.compute_inventory_seal(ref_inv)
    assert "inventory_weakening_refused" in sep.evaluate_selector_edit_plan(**b_wk, reference_inventory=ref_inv)["refusals"]

    # 5) Absence claim refused.
    assert "absence_claim_refused" in sep.evaluate_selector_edit_plan(**_make_complete_bundle("sep-abs"), absence_claimed=True)["refusals"]

    # 6) Policy flips & strict type traps raise SelectorEditPlanFailure.
    for bad_pol in (
        {"unknown_key": True},
        {"allow_silent_type_coercion": True},
        {"allow_write_without_consent": True},
        {"allow_unverified_diff": True},
        {"allow_conflicting_edits": True},
        {"allow_delete_missing_as_success": True},
        {"allow_absence_claim": True},
        {"allow_regex_non_stdlib_parse": True},
        {"allow_selector_eval": True},
        {"trust_supplied_counts": True},
        {"require_plan_bound_consent": False},
        {"require_type_preservation": False},
        {"require_seals": "false"},
        {"min_document_count": True},
        {"min_document_count": 0},
        {"max_edits": 10**400},
        {"max_edits": math.nan},
        {"max_edits": math.inf},
    ):
        with pytest.raises(sep.SelectorEditPlanFailure):
            sep.evaluate_selector_edit_plan(**_make_complete_bundle("sep-pol"), policy=bad_pol)

    # 7) Forgery, re-seal, missing seal, no-source KG downgrade, cross-plan replay.
    b_ok = _make_complete_bundle("sep-kg")
    rep_ok = sep.evaluate_selector_edit_plan(**b_ok)
    forged = copy.deepcopy(rep_ok)
    forged["denominator"]["applied_count"] = 99
    with pytest.raises(sep.SelectorEditPlanFailure):
        sep.export_sep_kg_triples(forged, source_kwargs=b_ok)
    forged["report_seal"] = sep.compute_report_seal(forged)
    with pytest.raises(sep.SelectorEditPlanFailure):
        sep.export_sep_kg_triples(forged, source_kwargs=b_ok)
    noseal = copy.deepcopy(rep_ok)
    del noseal["report_seal"]
    with pytest.raises(sep.SelectorEditPlanFailure):
        sep.export_sep_kg_triples(noseal)
    kg_ns = sep.export_sep_kg_triples(rep_ok)
    assert [t["object"] for t in kg_ns["triples"] if t["predicate"] == "sep_verdict"] == ["unknown_unverified_no_source"]

    b_rep = _make_complete_bundle("sep-replay")
    b_rep["edit_ops"][0]["plan_id"] = "other-plan"
    b_rep["edit_ops"][0]["edit_seal"] = sep.compute_edit_op_seal(b_rep["edit_ops"][0])
    assert "cross_plan_replay_refused" in sep.evaluate_selector_edit_plan(**b_rep)["refusals"]

    # 8) Metamorphic case/whitespace preserves verdict; held-out privatives/hedges never complete; negation blocks.
    b_mp = _make_complete_bundle("sep-mp")
    b_mp["formats"][0]["format_name"] = "  JSON  "
    b_mp["formats"][0]["format_seal"] = us.compute_format_seal(b_mp["formats"][0])
    b_mp["documents"][0]["format_name"] = " json "
    b_mp["documents"][0]["document_seal"] = sep.compute_document_seal(b_mp["documents"][0])
    assert sep.evaluate_selector_edit_plan(**b_mp)["verdict"] == "edit_plan_complete_verified"

    for word in ("orphaned", "stranded", "vetoed", "possibly", "tentatively"):
        bp = _make_complete_bundle("sep-polw")
        bp["edit_ops"][0]["rationale_text"] = f"Edit ed-1 is {word} for declared selector path."
        bp["edit_ops"][0]["edit_seal"] = sep.compute_edit_op_seal(bp["edit_ops"][0])
        assert sep.evaluate_selector_edit_plan(**bp)["verdict"] != "edit_plan_complete_verified", word

    bneg = _make_complete_bundle("sep-neg")
    bneg["edit_ops"][0]["rationale_text"] = "Edit ed-1 is not verified for declared selector path."
    bneg["edit_ops"][0]["edit_seal"] = sep.compute_edit_op_seal(bneg["edit_ops"][0])
    assert sep.evaluate_selector_edit_plan(**bneg)["verdict"] == "blocked_edit_plan_violation"

    # 9) Operation alias/concatenation fails closed (never silent no-op).
    b_op = _make_complete_bundle("sep-op-alias")
    b_op["edit_ops"][0]["operation"] = "set_and_delete"
    b_op["edit_ops"][0]["edit_seal"] = sep.compute_edit_op_seal(b_op["edit_ops"][0])
    assert "undeclared_operation_refused" in sep.evaluate_selector_edit_plan(**b_op)["refusals"]

    # 10) Home-path / IPv6 / localhost:port / hostname labels redacted, never echoed.
    for ident in ("/home/alice/cfg.json", r"C:\Users\bob\plan.json", "2001:db8::1", "localhost:8080", "prod-db.internal"):
        rid_rep = sep.evaluate_selector_edit_plan(**_make_complete_bundle("sep-ident"), declared_label=ident)
        assert rid_rep["verdict"] != "edit_plan_complete_verified", ident
        assert ident not in str(rid_rep), ident
        assert rid_rep["declared_label"] == "[REDACTED_IDENTIFIER_LABEL]"
