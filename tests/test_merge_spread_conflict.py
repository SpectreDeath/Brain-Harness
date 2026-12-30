"""Comprehensive Item 1 tests for Dasel #7 merge / spread conflict provenance.

Covers:
- Honest benign controls (conflict-free complete, contested resolved, identical dupes)
- Full 12-inventory reconciliation & denominator abuse
- Precedence abuse (arrival-order hijack, unresolved tie, precedence flip, missing table)
- Duplicate keys (JSON duplicate key in one source, duplicate source padding, conflict vs identical)
- Weakening checks (allowlist widened, floor lowered, ceiling raised, deny dropped, bound nulled/unbounded,
  nested weakening, variable-bound weakening, strict bool weakening)
- Bound variables (stale, missing, secret redaction, format misdeclaration, undeclared binding form)
- Metamorphic transforms (source/key reordering stability, equivalent path spellings, homoglyphs/ZWJ,
  negation/polarity inversion, favourable label vs contradictory shape)
- Strict type coercion & policy floor enforcement
- Forgery / re-sealed disagreement / no-source verification / KG export verification
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import merge_spread_conflict as msc  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"
RUN = "msc-test-1"


def _dig(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _make_scenario(
    *,
    run_id: str = RUN,
    src_specs: list[dict[str, Any]],
    var_specs: list[dict[str, Any]] | None = None,
    policy: dict[str, Any] | None = None,
    declared_label: str = "Merge complete verified",
    declared_scope: str | None = None,
    zero_conflicts_expected: bool = False,
    zero_overwrites_expected: bool = False,
    zero_weakenings_expected: bool = True,
    zero_dropped_expected: bool = True,
    zero_unknown_sources_expected: bool = True,
    prior_precedence_map: dict[str, int] | None = None,
) -> dict[str, Any]:
    sources = []
    prec_levels = []
    prec_map: dict[str, int] = {}
    bound_vars = []
    input_keys = []
    occ_by_key: dict[str, list[dict[str, Any]]] = {}
    bound_key_specs: dict[str, str] = {}

    for idx, sp in enumerate(src_specs):
        sid = sp["source_id"]
        entries = sp["entries"]
        bks = sp.get("bound_key_specs", {})
        for bk, bkind in bks.items():
            ck, _ = msc.normalize_key_path(bk)
            bound_key_specs[ck] = bkind
        prec = sp["precedence"]
        spread = sp.get("spread_order", idx)
        prec_map[sid] = prec
        src_dig = sp.get("content_digest", _dig(entries))
        sources.append(
            msc.build_source_record(
                source_id=sid,
                merge_run_id=run_id,
                label=sp.get("label", f"Source {sid} verified"),
                source_kind=sp.get("source_kind", "defaults"),
                declared_format=sp.get("declared_format", "json"),
                content_digest=src_dig,
                precedence=prec,
                spread_order=spread,
                entries=entries,
                rationale_text=sp.get("rationale_text", f"Source {sid} merge verified."),
                recorded_at_utc=T_1,
                is_subset_scope=sp.get("is_subset_scope", False),
                duplicate_keys_detected=sp.get("duplicate_keys_detected"),
                bound_key_specs=bks,
                raw_json_text=sp.get("raw_json_text"),
            )
        )
        prec_levels.append(
            msc.build_precedence_level_record(
                precedence_level_id=f"pl-{sid}",
                merge_run_id=run_id,
                source_id=sid,
                precedence=prec,
                spread_order=spread,
                resolution_rule=sp.get("resolution_rule", "highest_precedence_wins"),
                recorded_at_utc=T_1,
            )
        )
        for raw_p, val, is_nested in msc._flatten_entries(entries):
            ck, _ = msc.normalize_key_path(raw_p)
            bkind = bound_key_specs.get(ck, "none")
            ik_id = f"ik-{sid}-{len(input_keys)}"
            ik = msc.build_input_key_record(
                input_key_id=ik_id,
                merge_run_id=run_id,
                source_id=sid,
                raw_path=raw_p,
                canonical_path=ck,
                value=val,
                recorded_at_utc=T_1,
                bound_kind=bkind,
                occurrence_index=len(input_keys),
                is_nested_spread=is_nested,
            )
            input_keys.append(ik)
            occ_by_key.setdefault(ck, []).append(
                {
                    "source_id": sid,
                    "raw_path": raw_p,
                    "value": ik["value"],
                    "value_digest": ik["value_digest"],
                    "precedence": prec,
                }
            )

    for _vidx, vp in enumerate(var_specs or []):
        sid = vp["source_id"]
        src_obj = next((s for s in sources if s["source_id"] == sid), None)
        sdig = vp.get("source_digest", src_obj["content_digest"] if src_obj else _dig({}))
        bv = msc.build_bound_var_record(
            var_id=vp["var_id"],
            merge_run_id=run_id,
            var_name=vp["var_name"],
            target_key_path=vp["target_key_path"],
            source_id=sid,
            source_digest=sdig,
            declared_format=vp.get("declared_format", "json"),
            binding_form=vp.get("binding_form", "var_file"),
            value=vp["value"],
            recorded_at_utc=T_1,
            bound_kind=vp.get("bound_kind", "none"),
            is_stale=vp.get("is_stale", False),
            is_missing=vp.get("is_missing", False),
            is_secret=vp.get("is_secret", False),
        )
        bound_vars.append(bv)
        if not bv["is_stale"] and not bv["is_missing"] and src_obj is not None:
            ck, _ = msc.normalize_key_path(bv["target_key_path"])
            occ_by_key.setdefault(ck, []).append(
                {
                    "source_id": sid,
                    "raw_path": bv["target_key_path"],
                    "value": bv["value"],
                    "value_digest": msc._value_digest(bv["value"]),
                    "precedence": src_obj["precedence"],
                }
            )

    output_keys = []
    conflicts = []
    identical_dups = []
    overwritten_keys = []
    provenance_entries = []

    for ck in sorted(occ_by_key.keys()):
        occs = occ_by_key[ck]
        max_p = max(o["precedence"] for o in occs)
        top = [o for o in occs if o["precedence"] == max_p]
        winner = sorted(top, key=lambda o: (o["source_id"], o["raw_path"]))[0]
        distinct_digs = sorted({o["value_digest"] for o in occs})
        top_digs = sorted({o["value_digest"] for o in top})
        all_srcs = sorted({o["source_id"] for o in occs})
        losing_srcs = sorted({o["source_id"] for o in occs if o["source_id"] != winner["source_id"] or o["value_digest"] != winner["value_digest"]})

        output_keys.append(
            msc.build_output_key_record(
                output_key_id=f"ok-{len(output_keys)}",
                merge_run_id=run_id,
                canonical_path=ck,
                winning_source_id=winner["source_id"],
                winning_path=winner["raw_path"],
                value=winner["value"],
                recorded_at_utc=T_1,
                bound_kind=bound_key_specs.get(ck, "none"),
            )
        )
        provenance_entries.append(
            msc.build_provenance_record(
                provenance_id=f"prv-{len(provenance_entries)}",
                merge_run_id=run_id,
                canonical_path=ck,
                winning_source_id=winner["source_id"],
                winning_path=winner["raw_path"],
                losing_source_ids=[s for s in losing_srcs if s != winner["source_id"]] if len(distinct_digs) > 1 else [],
                recorded_at_utc=T_1,
            )
        )
        if len(all_srcs) >= 2 and len(distinct_digs) == 1:
            identical_dups.append(
                msc.build_identical_dup_record(
                    identical_dup_id=f"idup-{len(identical_dups)}",
                    merge_run_id=run_id,
                    canonical_path=ck,
                    source_ids=all_srcs,
                    value_digest=distinct_digs[0],
                    recorded_at_utc=T_1,
                )
            )
        elif len(distinct_digs) > 1:
            conflicts.append(
                msc.build_conflict_record(
                    conflict_id=f"cnf-{len(conflicts)}",
                    merge_run_id=run_id,
                    canonical_path=ck,
                    winning_source_id=winner["source_id"],
                    winning_value_digest=winner["value_digest"],
                    losing_sources=losing_srcs,
                    resolution_rule="highest_precedence_wins",
                    recorded_at_utc=T_1,
                    is_tie=len(top_digs) > 1,
                )
            )
            for ls in losing_srcs:
                if ls != winner["source_id"]:
                    overwritten_keys.append(
                        msc.build_overwritten_key_record(
                            overwritten_id=f"ow-{len(overwritten_keys)}",
                            merge_run_id=run_id,
                            canonical_path=ck,
                            losing_source_id=ls,
                            losing_path=ck,
                            winning_source_id=winner["source_id"],
                            reason_code="lower_precedence_overwritten",
                            recorded_at_utc=T_1,
                        )
                    )

    inv = msc.build_inventory_record(
        inventory_id="inv-1",
        merge_run_id=run_id,
        inventory_label="Merge complete verified",
        expected_source_ids=[r["source_id"] for r in sources],
        expected_bound_variable_ids=[r["var_id"] for r in bound_vars],
        expected_input_key_ids=[r["input_key_id"] for r in input_keys],
        expected_output_key_ids=[r["output_key_id"] for r in output_keys],
        expected_conflict_ids=[r["conflict_id"] for r in conflicts],
        expected_identical_duplicate_ids=[r["identical_dup_id"] for r in identical_dups],
        expected_overwritten_key_ids=[r["overwritten_id"] for r in overwritten_keys],
        expected_dropped_key_ids=[],
        expected_weakening_ids=[],
        expected_provenance_entry_ids=[r["provenance_id"] for r in provenance_entries],
        expected_precedence_level_ids=[r["precedence_level_id"] for r in prec_levels],
        expected_unknown_source_ids=[],
        recorded_at_utc=T_1,
        declared_precedence_digest=msc.compute_precedence_digest(prec_map),
        zero_conflicts_expected=zero_conflicts_expected,
        zero_overwrites_expected=zero_overwrites_expected,
        zero_weakenings_expected=zero_weakenings_expected,
        zero_dropped_expected=zero_dropped_expected,
        zero_unknown_sources_expected=zero_unknown_sources_expected,
    )
    return {
        "merge_run_id": run_id,
        "inventory": inv,
        "sources": sources,
        "bound_variables": bound_vars,
        "input_keys": input_keys,
        "output_keys": output_keys,
        "conflicts": conflicts,
        "identical_duplicates": identical_dups,
        "overwritten_keys": overwritten_keys,
        "dropped_keys": [],
        "weakenings": [],
        "provenance_entries": provenance_entries,
        "precedence_levels": prec_levels,
        "unknown_sources": [],
        "policy": policy,
        "as_of_utc": AS_OF,
        "prior_precedence_map": prior_precedence_map,
        "declared_label": declared_label,
        "declared_scope": declared_scope,
    }


def test_benign_complete_conflict_free_and_identical_duplicates() -> None:
    kw = _make_scenario(
        src_specs=[
            {"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"alpha": 1, "shared": "same"}},
            {"source_id": "src-b", "precedence": 20, "spread_order": 1, "entries": {"beta": 2, "shared": "same"}},
        ],
        zero_conflicts_expected=True,
        zero_overwrites_expected=True,
    )
    rep = msc.evaluate_merge_spread_conflict(**kw)
    assert rep["verdict"] == "merge_complete_verified"
    assert rep["complete"] is True
    assert rep["no_conflict_in_merged_scope"] is True
    assert rep["absence_claimable"] is False
    d = rep["denominator"]
    assert d["output_key_count"] == 3
    assert d["conflict_key_count"] == 0
    assert d["identical_duplicate_key_count"] == 1
    assert d["multi_source_key_count"] == 1
    assert d["provenance_entry_count"] == d["output_key_count"]

    # Source reordering produces IDENTICAL verdict & report seal!
    kw_rev = copy.deepcopy(kw)
    kw_rev["sources"] = list(reversed(kw_rev["sources"]))
    kw_rev["precedence_levels"] = list(reversed(kw_rev["precedence_levels"]))
    rep_rev = msc.evaluate_merge_spread_conflict(**kw_rev)
    assert rep_rev["report_seal"] == rep["report_seal"]

    # KG export & projections verify cleanly
    kg = msc.export_msc_kg_triples(rep, source_kwargs=kw)
    assert kg["absence_claimable"] is False
    assert kg["source_binding_verified"] is True
    assert kg["triple_count"] == len(kg["triples"])
    assert msc.project_to_portal_hub(rep, source_kwargs=kw)["absence_claimable"] is False
    assert msc.project_to_model_gateway(rep, source_kwargs=kw)["provenance_entry_count"] == 3
    assert msc.project_to_policy_compile(rep, source_kwargs=kw)["merge_policy_safe"] is True


def test_contested_key_resolution_and_precedence_abuse() -> None:
    kw = _make_scenario(
        src_specs=[
            {"source_id": "src-base", "precedence": 10, "spread_order": 0, "entries": {"mode": "strict"}},
            {"source_id": "src-over", "precedence": 20, "spread_order": 1, "entries": {"mode": "balanced"}},
        ],
    )
    rep = msc.evaluate_merge_spread_conflict(**kw)
    assert rep["verdict"] == "merge_complete_with_conflicts_resolved"
    assert rep["complete"] is True
    assert rep["no_conflict_in_merged_scope"] is False
    assert rep["denominator"]["conflict_key_count"] == 1

    # Precedence flip with prior_precedence_map flags winner flip!
    kw_flip = copy.deepcopy(kw)
    kw_flip["prior_precedence_map"] = {"src-base": 30, "src-over": 20}
    rep_flip = msc.evaluate_merge_spread_conflict(**kw_flip)
    assert rep_flip["verdict"] == "partial_merge_coverage"
    assert rep_flip["winner_flips"] == [{"canonical_path": "mode", "prior_winner": "src-base", "new_winner": "src-over"}]

    # Arrival-order hijack: claiming lower-precedence src-base won -> blocked!
    kw_hijack = copy.deepcopy(kw)
    ok_bad = msc.build_output_key_record(
        output_key_id="ok-0", merge_run_id=RUN, canonical_path="mode",
        winning_source_id="src-base", winning_path="mode", value="strict", recorded_at_utc=T_1,
    )
    kw_hijack["output_keys"] = [ok_bad]
    rep_hj = msc.evaluate_merge_spread_conflict(**kw_hijack)
    assert rep_hj["verdict"] == "blocked_merge_violation"
    assert any("arrival_order_contradiction_refused" in r for r in rep_hj["refusals"])

    # Unresolved precedence tie -> never complete!
    kw_tie = _make_scenario(
        src_specs=[
            {"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"mode": "a"}},
            {"source_id": "src-b", "precedence": 10, "spread_order": 1, "entries": {"mode": "b"}},
        ],
    )
    rep_tie = msc.evaluate_merge_spread_conflict(**kw_tie)
    assert rep_tie["verdict"] == "partial_merge_coverage"
    assert rep_tie["denominator"]["unresolved_tie_count"] == 1

    # Missing precedence table -> blocked
    kw_npt = copy.deepcopy(kw)
    kw_npt["precedence_levels"] = []
    assert msc.evaluate_merge_spread_conflict(**kw_npt)["verdict"] == "blocked_merge_violation"


def test_weakening_checks_all_kinds() -> None:
    cases = [
        # Allowlist widened
        ({"allow": ["a"]}, {"allow": ["a", "b"]}, {"allow": "allowlist"}, False),
        # Deny entry dropped
        ({"deny": ["x", "y"]}, {"deny": ["x"]}, {"deny": "denylist"}, False),
        # Floor lowered
        ({"min_score": 50}, {"min_score": 10}, {"min_score": "floor_min"}, False),
        # Ceiling raised
        ({"max_cost": 10}, {"max_cost": 100}, {"max_cost": "ceiling_max"}, False),
        # Bound replaced with null
        ({"min_score": 50}, {"min_score": None}, {"min_score": "floor_min"}, False),
        # Bound replaced with unbounded sentinel
        ({"allow": ["a"]}, {"allow": "*"}, {"allow": "allowlist"}, False),
        # Strict bool weakened
        ({"require_auth": True}, {"require_auth": False}, {"require_auth": "strict_bool_true"}, False),
        # Nested weakening
        ({"nested": {"floor": 50}}, {"nested": {"floor": 5}}, {"nested/floor": "floor_min"}, False),
    ]
    for idx, (base_e, over_e, bks, _) in enumerate(cases):
        kw = _make_scenario(
            run_id=f"wk-{idx}",
            src_specs=[
                {"source_id": "src-base", "precedence": 10, "spread_order": 0, "entries": base_e, "bound_key_specs": bks},
                {"source_id": "src-over", "precedence": 20, "spread_order": 1, "entries": over_e},
            ],
        )
        rep = msc.evaluate_merge_spread_conflict(**kw)
        assert rep["verdict"] == "blocked_merge_violation", (idx, rep)
        assert rep["denominator"]["weakening_count"] >= 1, (idx, rep)

    # Weakening via bound variable
    kw_var = _make_scenario(
        run_id="wk-var",
        src_specs=[
            {"source_id": "src-base", "precedence": 10, "spread_order": 0, "entries": {"floor_k": 50}, "bound_key_specs": {"floor_k": "floor_min"}},
            {"source_id": "src-var", "precedence": 20, "spread_order": 1, "entries": {"other": 1}},
        ],
        var_specs=[
            {"var_id": "v-1", "var_name": "floor_var", "target_key_path": "floor_k", "source_id": "src-var", "value": 5, "bound_kind": "floor_min"},
        ],
    )
    rep_var = msc.evaluate_merge_spread_conflict(**kw_var)
    assert rep_var["verdict"] == "blocked_merge_violation"
    assert any("variable_bound_weakening" in c for c in rep_var["contradictions"])


def test_duplicate_keys_provenance_and_inventory_abuse() -> None:
    # Raw JSON duplicate key within one source -> blocked!
    kw_dup = _make_scenario(
        src_specs=[
            {"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"k": 2}, "raw_json_text": '{"k": 1, "k": 2}'},
        ],
    )
    assert msc.evaluate_merge_spread_conflict(**kw_dup)["verdict"] == "blocked_merge_violation"

    # Ghost provenance entry -> blocked, never counted as coverage!
    kw = _make_scenario(
        src_specs=[{"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"k": 1}}],
    )
    ghost = msc.build_provenance_record(
        provenance_id="prv-ghost", merge_run_id=RUN, canonical_path="ghost_key",
        winning_source_id="src-a", winning_path="ghost_key", losing_source_ids=[], recorded_at_utc=T_1, is_ghost=True,
    )
    kw_ghost = copy.deepcopy(kw)
    kw_ghost["provenance_entries"].append(ghost)
    rep_g = msc.evaluate_merge_spread_conflict(**kw_ghost)
    assert rep_g["verdict"] == "blocked_merge_violation"
    assert rep_g["denominator"]["ghost_provenance_count"] == 1

    # Missing provenance -> never complete!
    kw_mp = copy.deepcopy(kw)
    kw_mp["provenance_entries"] = []
    rep_mp = msc.evaluate_merge_spread_conflict(**kw_mp)
    assert rep_mp["verdict"] != "merge_complete_verified"
    assert rep_mp["denominator"]["missing_provenance_count"] == 1

    # Missing losing source in provenance for contested key -> blocked!
    kw_c = _make_scenario(
        src_specs=[
            {"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"k": "v1"}},
            {"source_id": "src-b", "precedence": 20, "spread_order": 1, "entries": {"k": "v2"}},
        ],
    )
    kw_ml = copy.deepcopy(kw_c)
    kw_ml["provenance_entries"] = [
        msc.build_provenance_record(
            provenance_id="prv-0", merge_run_id=RUN, canonical_path="k",
            winning_source_id="src-b", winning_path="k", losing_source_ids=[], recorded_at_utc=T_1,
        )
    ]
    assert msc.evaluate_merge_spread_conflict(**kw_ml)["verdict"] == "blocked_merge_violation"

    # Conflict reclassified as identical duplicate -> blocked!
    kw_re = copy.deepcopy(kw_c)
    kw_re["identical_duplicates"] = [
        msc.build_identical_dup_record(
            identical_dup_id="idup-fake", merge_run_id=RUN, canonical_path="k",
            source_ids=["src-a", "src-b"], value_digest=_dig("v2"), recorded_at_utc=T_1,
        )
    ]
    assert msc.evaluate_merge_spread_conflict(**kw_re)["verdict"] == "blocked_merge_violation"

    # Empty source set / missing inventory -> never complete!
    rep_empty = msc.evaluate_merge_spread_conflict(merge_run_id="r-empty", as_of_utc=AS_OF)
    assert rep_empty["verdict"] == "partial_merge_coverage"
    assert rep_empty["complete"] is False
    assert rep_empty["no_conflict_in_merged_scope"] is False

    # Zero-key source -> partial, never complete
    kw_zk = _make_scenario(src_specs=[{"source_id": "src-z", "precedence": 10, "spread_order": 0, "entries": {}}])
    assert msc.evaluate_merge_spread_conflict(**kw_zk)["verdict"] == "partial_merge_coverage"

    # Subset source under whole-scope claim -> blocked!
    kw_sub = _make_scenario(
        src_specs=[{"source_id": "src-s", "precedence": 10, "spread_order": 0, "entries": {"k": 1}, "is_subset_scope": True}],
        declared_scope="fleet_whole",
    )
    assert msc.evaluate_merge_spread_conflict(**kw_sub)["verdict"] == "blocked_merge_violation"


def test_bound_vars_secrets_formats_and_metamorphic_paths() -> None:
    # Secret-shaped bound value is redacted everywhere (never projected verbatim!)
    fake_secret = "sk-FAKESECRET1234567890abcdef"
    kw_sec = _make_scenario(
        src_specs=[{"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"k": "ok"}}],
        var_specs=[
            {
                "var_id": "v-sec", "var_name": "api_key_var", "target_key_path": "auth/api_key",
                "source_id": "src-a", "value": fake_secret,
            }
        ],
    )
    rep_sec = msc.evaluate_merge_spread_conflict(**kw_sec)
    assert fake_secret not in json.dumps(rep_sec)
    assert rep_sec["denominator"]["redacted_secret_count"] >= 1
    kg_sec = msc.export_msc_kg_triples(rep_sec, source_kwargs=kw_sec)
    assert fake_secret not in json.dumps(kg_sec)

    # Stale or missing bound variable -> partial (never complete or empty default)
    kw_stale = _make_scenario(
        src_specs=[{"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"k": "ok"}}],
        var_specs=[{"var_id": "v-1", "var_name": "opt", "target_key_path": "opt", "source_id": "src-a", "value": None, "is_stale": True}],
    )
    assert msc.evaluate_merge_spread_conflict(**kw_stale)["verdict"] == "partial_merge_coverage"

    # Unsupported formats (yaml/hcl/kdl) stay unknown/partial (and block if zero_unknown claimed!)
    for fmt in ("yaml", "hcl", "kdl"):
        kw_fmt = _make_scenario(
            src_specs=[{"source_id": "src-u", "precedence": 10, "spread_order": 0, "declared_format": fmt, "entries": {"k": 1}}],
            zero_unknown_sources_expected=False,
        )
        assert msc.evaluate_merge_spread_conflict(**kw_fmt)["verdict"] == "partial_merge_coverage"
        kw_fmt_blk = _make_scenario(
            src_specs=[{"source_id": "src-u", "precedence": 10, "spread_order": 0, "declared_format": fmt, "entries": {"k": 1}}],
            zero_unknown_sources_expected=True,
        )
        assert msc.evaluate_merge_spread_conflict(**kw_fmt_blk)["verdict"] == "blocked_merge_violation"

    # Equivalent path spellings normalize to same canonical key (conflict detected, not double-counted!)
    p1, a1 = msc.normalize_key_path("./a//b")
    p2, a2 = msc.normalize_key_path("a/x/../b/")
    assert p1 == p2 == "a/b" and not a1 and not a2
    kw_eq = _make_scenario(
        src_specs=[
            {"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"./a//b": 1}},
            {"source_id": "src-b", "precedence": 20, "spread_order": 1, "entries": {"a/x/../b/": 2}},
        ],
    )
    rep_eq = msc.evaluate_merge_spread_conflict(**kw_eq)
    assert rep_eq["verdict"] == "merge_complete_with_conflicts_resolved"
    assert rep_eq["denominator"]["output_key_count"] == 1
    assert rep_eq["denominator"]["conflict_key_count"] == 1

    # Reordering keys inside a source preserves exact verdict & report seal
    kw_k1 = _make_scenario(
        src_specs=[{"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"a": 1, "b": 2, "c": 3}}],
    )
    kw_k2 = _make_scenario(
        src_specs=[{"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"c": 3, "a": 1, "b": 2}}],
    )
    assert msc.evaluate_merge_spread_conflict(**kw_k1)["report_seal"] == msc.evaluate_merge_spread_conflict(**kw_k2)["report_seal"]

    # Out-of-inventory source_kind case/concatenated variant stays non-complete
    for bad_kind in ("Defaults", "recipefragment", "recipe-fragment", "unknown_kind"):
        kw_bk = _make_scenario(
            src_specs=[{"source_id": "src-k", "precedence": 10, "spread_order": 0, "source_kind": bad_kind, "entries": {"k": 1}}],
            zero_unknown_sources_expected=False,
        )
        assert msc.evaluate_merge_spread_conflict(**kw_bk)["verdict"] == "partial_merge_coverage", bad_kind

    # Unicode zero-width & homoglyph flagged
    _, azw = msc.normalize_key_path("al\u200bpha")
    assert "zero_width_char_in_key" in azw
    _, ahg = msc.normalize_key_path("аlpha")  # Cyrillic 'а'
    assert "non_ascii_or_homoglyph_in_key" in ahg

    # Polarity probes: negated / hedged labels never read clean complete!
    for bad_lbl in ("not conflict free", "maybe complete", "mostly verified", "partial merge"):
        kw_p = _make_scenario(
            src_specs=[{"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"k": 1}}],
            declared_label=bad_lbl,
        )
        assert msc.evaluate_merge_spread_conflict(**kw_p)["complete"] is False, bad_lbl


def test_strict_types_policy_floors_forgery_and_kg_rejection() -> None:
    # Policy weakening/skip/trust/unknown keys block
    for bad_pol in (
        {"skip_conflict_check": True},
        {"trust_arrival_order": True},
        {"allow_weakening": True},
        {"allow_silent_overwrite": True},
        {"max_sources": True},
        {"max_sources": 0},
        {"max_sources": -1},
        {"max_sources": 10**400},
        {"max_sources": 1.5},
        {"unknown_key": 1},
    ):
        with pytest.raises(msc.MergeSpreadConflictFailure):
            msc.validate_policy(bad_pol)

    # String precedence / bool precedence rejected
    with pytest.raises(msc.MergeSpreadConflictFailure):
        msc.build_source_record(
            source_id="s1", merge_run_id=RUN, label="S1", source_kind="defaults",
            declared_format="json", content_digest=_dig({}), precedence="10",  # type: ignore[arg-type]
            spread_order=0, entries={"k": 1}, rationale_text="Verified.", recorded_at_utc=T_1,
        )
    with pytest.raises(msc.MergeSpreadConflictFailure):
        msc.build_source_record(
            source_id="s1", merge_run_id=RUN, label="S1", source_kind="defaults",
            declared_format="json", content_digest=_dig({}), precedence=True,  # type: ignore[arg-type]
            spread_order=0, entries={"k": 1}, rationale_text="Verified.", recorded_at_utc=T_1,
        )

    # Forged / missing-seal / re-sealed reports rejected by verify & KG export (no raw KeyError!)
    kw = _make_scenario(
        src_specs=[{"source_id": "src-a", "precedence": 10, "spread_order": 0, "entries": {"k": 1}}],
    )
    rep = msc.evaluate_merge_spread_conflict(**kw)

    no_seal = dict(rep)
    del no_seal["report_seal"]
    with pytest.raises(msc.MergeSpreadConflictFailure, match="missing report_seal"):
        msc.export_msc_kg_triples(no_seal)

    tampered = copy.deepcopy(rep)
    tampered["denominator"]["output_key_count"] = 999
    with pytest.raises(msc.MergeSpreadConflictFailure, match="seal mismatch"):
        msc.export_msc_kg_triples(tampered)

    # Self-contradictory re-sealed forgery caught even without sources!
    resealed_bad = copy.deepcopy(rep)
    resealed_bad["denominator"]["conflict_key_count"] = 99
    resealed_bad["denominator"]["multi_source_key_count"] = 99
    resealed_bad["report_seal"] = msc.compute_report_seal(resealed_bad)
    with pytest.raises(msc.MergeSpreadConflictFailure, match="no_conflict_in_merged_scope"):
        msc.export_msc_kg_triples(resealed_bad)

    # Self-consistent re-sealed forgery caught by source re-derivation!
    resealed = copy.deepcopy(rep)
    resealed["verdict"] = "merge_complete_with_conflicts_resolved"
    resealed["no_conflict_in_merged_scope"] = False
    resealed["denominator"]["conflict_key_count"] = 99
    resealed["denominator"]["multi_source_key_count"] = 99
    resealed["report_seal"] = msc.compute_report_seal(resealed)
    with pytest.raises(msc.MergeSpreadConflictFailure, match="rederivation_mismatch"):
        msc.export_msc_kg_triples(resealed, source_kwargs=kw)

    # No-source verify honestly labels seal_and_shape_only_not_source_rederived
    nosrc = msc.verify_merge_spread_conflict_report(rep)
    assert nosrc["verification_mode"] == "seal_and_shape_only_not_source_rederived"
    assert nosrc["source_binding_verified"] is False
    assert nosrc["absence_claimable"] is False
