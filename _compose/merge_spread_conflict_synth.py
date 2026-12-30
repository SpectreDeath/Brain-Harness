"""Synthetic generic-label fixture builder for Dasel #7 merge / spread conflict provenance.

Produces 7 offline cases covering:
- ``msc-a-complete``: conflict-free complete merge with reconciled denominator
- ``msc-b-identical-dup``: identical-value duplicate across sources (NOT conflict-inflated)
- ``msc-c-contested-resolved``: contested key resolved strictly by declared precedence
- ``msc-d-partial-tie``: unresolved precedence tie (partial, never complete)
- ``msc-e-partial-stale-var``: stale/missing bound variable (partial, never empty default)
- ``msc-f-partial-unsupported-fmt``: YAML source de-scoped as unknown unsupported format
- ``msc-g-blocked-weakening``: allowlist widened + floor lowered + deny dropped (blocked)
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import merge_spread_conflict as msc

MANIFEST_SCHEMA = "portal_core.msc_manifest/1"
T_1 = "2026-12-29T18:30:00Z"
AS_OF_UTC = "2026-12-30T00:00:00Z"


def _dig(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _build_case(
    *,
    merge_run_id: str,
    src_specs: list[dict[str, Any]],
    var_specs: list[dict[str, Any]] | None = None,
    declared_label: str = "Merge complete verified",
    declared_scope: str | None = None,
    zero_conflicts_expected: bool = False,
    zero_overwrites_expected: bool = False,
    zero_weakenings_expected: bool = True,
    zero_dropped_expected: bool = True,
    zero_unknown_sources_expected: bool = True,
    surface: str = "portal_hub",
) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    prec_levels: list[dict[str, Any]] = []
    prec_map: dict[str, int] = {}
    bound_vars: list[dict[str, Any]] = []
    input_keys: list[dict[str, Any]] = []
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
        src_dig = _dig(entries)
        sources.append(
            msc.build_source_record(
                source_id=sid,
                merge_run_id=merge_run_id,
                label=sp.get("label", f"Source {sid} verified"),
                source_kind=sp.get("source_kind", "defaults"),
                declared_format=sp.get("declared_format", "json"),
                content_digest=src_dig,
                precedence=prec,
                spread_order=spread,
                entries=entries,
                rationale_text=sp.get("rationale_text", f"Source {sid} merge verified."),
                recorded_at_utc=T_1,
                bound_key_specs=bks,
            )
        )
        prec_levels.append(
            msc.build_precedence_level_record(
                precedence_level_id=f"pl-{sid}",
                merge_run_id=merge_run_id,
                source_id=sid,
                precedence=prec,
                spread_order=spread,
                resolution_rule="highest_precedence_wins",
                recorded_at_utc=T_1,
            )
        )
        for raw_p, val, is_nested in msc._flatten_entries(entries):
            ck, _ = msc.normalize_key_path(raw_p)
            ik = msc.build_input_key_record(
                input_key_id=f"ik-{sid}-{len(input_keys)}",
                merge_run_id=merge_run_id,
                source_id=sid,
                raw_path=raw_p,
                canonical_path=ck,
                value=val,
                recorded_at_utc=T_1,
                bound_kind=bound_key_specs.get(ck, "none"),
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

    for vp in var_specs or []:
        sid = vp["source_id"]
        src_obj = next(s for s in sources if s["source_id"] == sid)
        bv = msc.build_bound_var_record(
            var_id=vp["var_id"],
            merge_run_id=merge_run_id,
            var_name=vp["var_name"],
            target_key_path=vp["target_key_path"],
            source_id=sid,
            source_digest=src_obj["content_digest"],
            declared_format=vp.get("declared_format", "json"),
            binding_form=vp.get("binding_form", "var_file"),
            value=vp["value"],
            recorded_at_utc=T_1,
            bound_kind=vp.get("bound_kind", "none"),
            is_stale=vp.get("is_stale", False),
            is_missing=vp.get("is_missing", False),
        )
        bound_vars.append(bv)

    output_keys: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    identical_dups: list[dict[str, Any]] = []
    overwritten_keys: list[dict[str, Any]] = []
    provenance_entries: list[dict[str, Any]] = []

    for ck in sorted(occ_by_key.keys()):
        occs = occ_by_key[ck]
        max_p = max(o["precedence"] for o in occs)
        top = [o for o in occs if o["precedence"] == max_p]
        winner = sorted(top, key=lambda o: (o["source_id"], o["raw_path"]))[0]
        distinct_digs = sorted({o["value_digest"] for o in occs})
        top_digs = sorted({o["value_digest"] for o in top})
        all_srcs = sorted({o["source_id"] for o in occs})
        losing_srcs = sorted(
            {o["source_id"] for o in occs if o["source_id"] != winner["source_id"] or o["value_digest"] != winner["value_digest"]}
        )
        output_keys.append(
            msc.build_output_key_record(
                output_key_id=f"ok-{len(output_keys)}",
                merge_run_id=merge_run_id,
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
                merge_run_id=merge_run_id,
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
                    merge_run_id=merge_run_id,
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
                    merge_run_id=merge_run_id,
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
                            merge_run_id=merge_run_id,
                            canonical_path=ck,
                            losing_source_id=ls,
                            losing_path=ck,
                            winning_source_id=winner["source_id"],
                            reason_code="lower_precedence_overwritten",
                            recorded_at_utc=T_1,
                        )
                    )

    inv = msc.build_inventory_record(
        inventory_id=f"inv-{merge_run_id}",
        merge_run_id=merge_run_id,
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
        "merge_run_id": merge_run_id,
        "surface": surface,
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
        "policy": None,
        "declared_label": declared_label,
        "declared_scope": declared_scope,
    }


def make_merge_spread_conflict_manifest() -> dict[str, Any]:
    cases = [
        _build_case(
            merge_run_id="msc-a-complete",
            src_specs=[
                {"source_id": "src-defaults", "source_kind": "defaults", "precedence": 10, "spread_order": 0, "entries": {"alpha": "one"}},
                {"source_id": "src-policy", "source_kind": "policy", "precedence": 20, "spread_order": 1, "entries": {"beta": "two"}},
            ],
            zero_conflicts_expected=True,
            zero_overwrites_expected=True,
        ),
        _build_case(
            merge_run_id="msc-b-identical-dup",
            src_specs=[
                {"source_id": "src-a", "source_kind": "defaults", "precedence": 10, "spread_order": 0, "entries": {"shared": "same", "only_a": 1}},
                {"source_id": "src-b", "source_kind": "regime", "precedence": 20, "spread_order": 1, "entries": {"shared": "same", "only_b": 2}},
            ],
            zero_conflicts_expected=True,
            zero_overwrites_expected=True,
        ),
        _build_case(
            merge_run_id="msc-c-contested-resolved",
            src_specs=[
                {"source_id": "src-base", "source_kind": "defaults", "precedence": 10, "spread_order": 0, "entries": {"mode": "strict"}},
                {"source_id": "src-over", "source_kind": "policy", "precedence": 30, "spread_order": 1, "entries": {"mode": "balanced"}},
            ],
        ),
        _build_case(
            merge_run_id="msc-d-partial-tie",
            src_specs=[
                {"source_id": "src-left", "source_kind": "defaults", "precedence": 20, "spread_order": 0, "entries": {"mode": "alpha"}},
                {"source_id": "src-right", "source_kind": "regime", "precedence": 20, "spread_order": 1, "entries": {"mode": "beta"}},
            ],
        ),
        _build_case(
            merge_run_id="msc-e-partial-stale-var",
            src_specs=[
                {"source_id": "src-base", "source_kind": "defaults", "precedence": 10, "spread_order": 0, "entries": {"alpha": 1}},
            ],
            var_specs=[
                {"var_id": "var-stale-1", "var_name": "opt_limit", "target_key_path": "opt_limit", "source_id": "src-base", "value": None, "is_stale": True},
            ],
            zero_conflicts_expected=True,
            zero_overwrites_expected=True,
        ),
        _build_case(
            merge_run_id="msc-f-partial-unsupported-fmt",
            src_specs=[
                {"source_id": "src-yaml", "source_kind": "recipe_fragment", "declared_format": "yaml", "precedence": 10, "spread_order": 0, "entries": {"alpha": 1}},
            ],
            zero_conflicts_expected=True,
            zero_overwrites_expected=True,
            zero_unknown_sources_expected=False,
        ),
        _build_case(
            merge_run_id="msc-g-blocked-weakening",
            src_specs=[
                {
                    "source_id": "src-policy",
                    "source_kind": "policy",
                    "precedence": 10,
                    "spread_order": 0,
                    "entries": {"allow": ["read"], "deny": ["drop", "exec"], "min_floor": 50},
                    "bound_key_specs": {"allow": "allowlist", "deny": "denylist", "min_floor": "floor_min"},
                },
                {
                    "source_id": "src-override",
                    "source_kind": "inline_override",
                    "precedence": 20,
                    "spread_order": 1,
                    "entries": {"allow": ["read", "write"], "deny": ["drop"], "min_floor": 10},
                },
            ],
            zero_weakenings_expected=True,
        ),
    ]
    return {
        "schema": MANIFEST_SCHEMA,
        "case_id": "Case-MergeSpreadConflict-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-portal-hub-1",
        "notes": "Offline generic synthetic fixture for Dasel #7 merge / spread conflict provenance.",
        "cases": cases,
    }
