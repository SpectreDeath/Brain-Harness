"""Comprehensive core, 15-inventory, metamorphic, polarity, and negative tests for Dasel #6 recursive search coverage."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import recursive_search_coverage as rsc  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _make_bundle(
    run_id: str = "rsc-ok",
    *,
    docs_spec: list[dict] | None = None,
    nodes_spec: list[dict] | None = None,
    cond_spec: dict | None = None,
    cycles_spec: list[dict] | None = None,
    dups_spec: list[dict] | None = None,
    aliases_spec: list[dict] | None = None,
    trunc_spec: list[dict] | None = None,
    unknown_spec: list[dict] | None = None,
    declared_max_depth: int = 8,
    declared_node_budget: int = 500,
    declared_duplicate_mode: str = "deduplicated",
    elapsed_ms: int = 5,
    total_bytes_scanned: int = 256,
    policy: dict | None = None,
    declared_fields: list[str] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = "bounded_case",
    zero_overrides: dict[str, bool] | None = None,
) -> dict:
    if docs_spec is None:
        docs_spec = [{"document_id": "doc-1", "declared_format": "json", "node_count": 2}]
    if cond_spec is None:
        cond_spec = {
            "condition_id": "cond-1",
            "selector_expr": "$..flag",
            "field_name": "flag",
            "op": "eq",
            "expected_type": "bool",
            "expected_value": True,
        }
    if nodes_spec is None:
        nodes_spec = [
            {
                "node_id": "nd-1", "document_id": "doc-1", "parent_node_id": None,
                "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited",
                "subtree_digest": "sha256:" + "a" * 64, "field_name": "root",
                "value_type": "object", "value": {}, "matched": False,
            },
            {
                "node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1",
                "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited",
                "subtree_digest": "sha256:" + "b" * 64, "field_name": "flag",
                "value_type": "bool", "value": True, "matched": True,
            },
        ]

    docs = [
        rsc.build_document_record(
            document_id=d["document_id"],
            search_run_id=run_id,
            label=d.get("label", f"Document {d['document_id']}"),
            declared_format=d["declared_format"],
            status=d.get("status", "searched"),
            content_digest=d.get("content_digest", "sha256:" + "1" * 64),
            node_count=d["node_count"],
            rationale_text=d.get("rationale_text", f"Document {d['document_id']} recursive search verified and reconciled."),
            recorded_at_utc=T_1,
            is_hidden_root=bool(d.get("is_hidden_root", False)),
            is_subset_scope=bool(d.get("is_subset_scope", False)),
            claimed_label=d.get("claimed_label"),
        )
        for d in docs_spec
    ]

    cond = rsc.build_condition_record(
        condition_id=cond_spec["condition_id"],
        search_run_id=run_id,
        selector_expr=cond_spec["selector_expr"],
        field_name=cond_spec["field_name"],
        op=cond_spec["op"],
        expected_type=cond_spec["expected_type"],
        expected_value=cond_spec["expected_value"],
        strict_typed=bool(cond_spec.get("strict_typed", True)),
        recorded_at_utc=T_1,
    )

    nodes: list[dict] = []
    visited: list[dict] = []
    frontier: list[dict] = []
    pruned: list[dict] = []
    matches: list[dict] = []
    hidden: list[dict] = []
    depth_buckets: dict[int, dict[str, int]] = {}

    for idx, ns in enumerate(nodes_spec, start=1):
        nid = ns["node_id"]
        disp = ns["disposition"]
        dep = ns["depth"]
        path = ns["path"]
        nodes.append(
            rsc.build_node_record(
                node_id=nid, search_run_id=run_id, document_id=ns["document_id"],
                parent_node_id=ns.get("parent_node_id"), path=path, depth=dep,
                node_kind=ns["node_kind"], disposition=disp,
                subtree_digest=ns.get("subtree_digest", "sha256:" + f"{idx:064x}"),
                recorded_at_utc=T_1, is_hidden=bool(ns.get("is_hidden", False)),
                is_alias=bool(ns.get("is_alias", False)),
                field_name=ns.get("field_name"), value_type=ns.get("value_type", "object"),
                value=ns.get("value"), is_missing=bool(ns.get("is_missing", False)),
                prune_reason=ns.get("prune_reason"), claimed_label=ns.get("claimed_label"),
            )
        )
        c_path, _ = rsc.canonicalize_node_path(path)
        slot = depth_buckets.setdefault(
            dep, {"declared": 0, "visited": 0, "frontier_unvisited": 0, "pruned_named": 0, "cycle_skipped": 0, "unknown": 0}
        )
        slot["declared"] += 1
        if disp in slot:
            slot[disp] += 1
        if disp == "visited":
            matched = bool(ns.get("matched", False))
            visited.append(
                rsc.build_visited_record(
                    visit_id=f"vs-{idx}", search_run_id=run_id, node_id=nid,
                    canonical_path=c_path, depth=dep,
                    condition_checked=bool(ns.get("condition_checked", True)),
                    matched=matched, recorded_at_utc=T_1,
                )
            )
            if matched:
                matches.append(
                    rsc.build_match_record(
                        match_id=f"mt-{idx}", search_run_id=run_id, node_id=nid,
                        condition_id=cond["condition_id"], match_path=path,
                        canonical_path=c_path, matched_value_type=ns.get("value_type", "object"),
                        recorded_at_utc=T_1,
                    )
                )
        elif disp == "frontier_unvisited":
            frontier.append(
                rsc.build_frontier_record(
                    frontier_id=f"fr-{idx}", search_run_id=run_id, node_id=nid,
                    path=path, depth=dep, reason_code=ns.get("frontier_reason", "depth_limit"),
                    recorded_at_utc=T_1,
                )
            )
        elif disp == "pruned_named":
            pruned.append(
                rsc.build_pruned_record(
                    pruned_id=f"pr-{idx}", search_run_id=run_id, node_id=nid,
                    path=path, depth=dep, prune_reason=ns.get("prune_reason", "declared_scope_excluded"),
                    policy_declared=bool(ns.get("policy_declared", True)), recorded_at_utc=T_1,
                )
            )
        if ns.get("is_hidden") or ns["node_kind"] == "hidden":
            hidden.append(
                rsc.build_hidden_record(
                    hidden_id=f"hd-{idx}", search_run_id=run_id, node_id=nid,
                    path=path, disposition=disp, prune_reason=ns.get("prune_reason"),
                    recorded_at_utc=T_1,
                )
            )

    cycles = [
        rsc.build_cycle_record(
            cycle_id=c["cycle_id"], search_run_id=run_id, node_id=c["node_id"],
            target_node_id=c["target_node_id"], target_digest=c.get("target_digest", "sha256:" + "c" * 64),
            cycle_kind=c.get("cycle_kind", "self_cycle"), dropped_count=int(c.get("dropped_count", 0)),
            recorded_at_utc=T_1,
        )
        for c in (cycles_spec or [])
    ]
    dups = [
        rsc.build_duplicate_subtree_record(
            duplicate_id=d["duplicate_id"], search_run_id=run_id, node_id=d["node_id"],
            canonical_node_id=d["canonical_node_id"], subtree_digest=d.get("subtree_digest", "sha256:" + "d" * 64),
            handling_mode=d.get("handling_mode", declared_duplicate_mode), recorded_at_utc=T_1,
        )
        for d in (dups_spec or [])
    ]
    aliases = [
        rsc.build_alias_record(
            alias_id=a["alias_id"], search_run_id=run_id, node_id=a["node_id"],
            alias_path=a["alias_path"], alias_kind=a.get("alias_kind", "alias"),
            target_node_id=a.get("target_node_id"), followed=bool(a.get("followed", False)),
            dangling=bool(a.get("dangling", False)), counted_as_fresh=bool(a.get("counted_as_fresh", False)),
            recorded_at_utc=T_1,
        )
        for a in (aliases_spec or [])
    ]
    truncs = [
        rsc.build_truncated_branch_record(
            branch_id=t["branch_id"], search_run_id=run_id, root_node_id=t["root_node_id"],
            binding_limit=t["binding_limit"], frontier_size=t["frontier_size"],
            relabelled_as_pruned=bool(t.get("relabelled_as_pruned", False)), recorded_at_utc=T_1,
        )
        for t in (trunc_spec or [])
    ]
    unknowns = [
        rsc.build_unknown_subtree_record(
            unknown_subtree_id=u["unknown_subtree_id"], search_run_id=run_id,
            node_id=u["node_id"], reason_code=u.get("reason_code", "unparseable_subtree"),
            child_count=int(u.get("child_count", 0)), recorded_at_utc=T_1,
        )
        for u in (unknown_spec or [])
    ]

    depth_levels = [
        rsc.build_depth_level_record(
            depth_level_id=f"dl-{dep}", search_run_id=run_id, depth=dep,
            declared_count=s["declared"], visited_count=s["visited"],
            frontier_count=s["frontier_unvisited"], pruned_count=s["pruned_named"],
            cycle_skipped_count=s["cycle_skipped"], unknown_count=s["unknown"],
            recorded_at_utc=T_1,
        )
        for dep, s in sorted(depth_buckets.items())
    ]
    breadth_levels = [
        rsc.build_breadth_level_record(
            breadth_level_id=f"bl-{dep}", search_run_id=run_id, depth=dep,
            level_label=f"level_{dep}",
            declared_count=s["declared"], visited_count=s["visited"],
            frontier_count=s["frontier_unvisited"], pruned_count=s["pruned_named"],
            cycle_skipped_count=s["cycle_skipped"], unknown_count=s["unknown"],
            recorded_at_utc=T_1,
        )
        for dep, s in sorted(depth_buckets.items())
    ]

    bundle = {
        "search_run_id": run_id,
        "as_of_utc": AS_OF,
        "documents": docs,
        "nodes": nodes,
        "visited_nodes": visited,
        "frontier_nodes": frontier,
        "pruned_nodes": pruned,
        "matches": matches,
        "cycles": cycles,
        "duplicate_subtrees": dups,
        "hidden_nodes": hidden,
        "aliases": aliases,
        "truncated_branches": truncs,
        "depth_levels": depth_levels,
        "breadth_levels": breadth_levels,
        "conditions": [cond],
        "unknown_subtrees": unknowns,
        "policy": policy,
        "declared_fields": declared_fields,
        "declared_label": declared_label,
        "declared_scope": declared_scope,
    }
    zf = {
        "zero_matches_expected": len(matches) == 0,
        "zero_cycles_expected": len(cycles) == 0,
        "zero_truncations_expected": len(truncs) == 0,
        "zero_hidden_expected": len(hidden) == 0,
        "zero_aliases_expected": len(aliases) == 0,
        "zero_duplicates_expected": len(dups) == 0,
        "zero_frontier_expected": len(frontier) == 0,
        "zero_pruned_expected": len(pruned) == 0,
        "zero_unknown_expected": len(unknowns) == 0,
    }
    if zero_overrides:
        zf.update(zero_overrides)
    bundle["inventory"] = _build_inv(
        bundle,
        declared_duplicate_mode=declared_duplicate_mode,
        declared_max_depth=declared_max_depth,
        declared_node_budget=declared_node_budget,
        elapsed_ms=elapsed_ms,
        total_bytes_scanned=total_bytes_scanned,
        **zf,
    )
    return bundle


def _build_inv(
    bundle: dict,
    *,
    declared_duplicate_mode: str = "deduplicated",
    declared_max_depth: int = 8,
    declared_node_budget: int = 500,
    elapsed_ms: int = 5,
    total_bytes_scanned: int = 256,
    **zflags: bool,
) -> dict:
    return rsc.build_inventory_record(
        inventory_id="inv-1",
        search_run_id=bundle["search_run_id"],
        recorded_at_utc=T_1,
        expected_document_ids=[x["document_id"] for x in bundle["documents"]],
        expected_node_ids=[x["node_id"] for x in bundle["nodes"]],
        expected_visited_node_ids=[x["visit_id"] for x in bundle["visited_nodes"]],
        expected_frontier_node_ids=[x["frontier_id"] for x in bundle["frontier_nodes"]],
        expected_pruned_node_ids=[x["pruned_id"] for x in bundle["pruned_nodes"]],
        expected_match_ids=[x["match_id"] for x in bundle["matches"]],
        expected_cycle_ids=[x["cycle_id"] for x in bundle["cycles"]],
        expected_duplicate_subtree_ids=[x["duplicate_id"] for x in bundle["duplicate_subtrees"]],
        expected_hidden_node_ids=[x["hidden_id"] for x in bundle["hidden_nodes"]],
        expected_alias_ids=[x["alias_id"] for x in bundle["aliases"]],
        expected_truncated_branch_ids=[x["branch_id"] for x in bundle["truncated_branches"]],
        expected_depth_level_ids=[x["depth_level_id"] for x in bundle["depth_levels"]],
        expected_breadth_level_ids=[x["breadth_level_id"] for x in bundle["breadth_levels"]],
        expected_condition_ids=[x["condition_id"] for x in bundle["conditions"]],
        expected_unknown_subtree_ids=[x["unknown_subtree_id"] for x in bundle["unknown_subtrees"]],
        declared_duplicate_mode=declared_duplicate_mode,
        declared_max_depth=declared_max_depth,
        declared_node_budget=declared_node_budget,
        elapsed_ms=elapsed_ms,
        total_bytes_scanned=total_bytes_scanned,
        **zflags,
    )


def test_benign_complete_no_match_cycles_counted_and_shuffle_determinism() -> None:
    # 1) Complete search with match
    b = _make_bundle()
    r = rsc.evaluate_recursive_search_coverage(**b)
    assert r["verdict"] == "search_complete_verified"
    assert r["complete"] is True
    assert r["absence_claimable"] is False
    assert r["denominator"]["partition_reconciled"] is True
    assert r["denominator"]["condition_reconciled"] is True
    assert r["denominator"]["depth_reconciled"] is True
    assert r["denominator"]["breadth_reconciled"] is True

    # Shuffled nodes keep identical verdict & seal
    b_shuf = copy.deepcopy(b)
    b_shuf["nodes"] = list(reversed(b_shuf["nodes"]))
    r_shuf = rsc.evaluate_recursive_search_coverage(**b_shuf)
    assert r_shuf["report_seal"] == r["report_seal"]

    # 2) Legitimately empty match set with reconciled denominator => no_match_in_searched_scope
    b_nm = _make_bundle(
        "rsc-nm",
        nodes_spec=[
            {
                "node_id": "nd-1", "document_id": "doc-1", "parent_node_id": None,
                "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited",
                "field_name": "root", "value_type": "object", "value": {}, "matched": False,
            },
            {
                "node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1",
                "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited",
                "field_name": "flag", "value_type": "bool", "value": False, "matched": False,
            },
        ],
    )
    r_nm = rsc.evaluate_recursive_search_coverage(**b_nm)
    assert r_nm["verdict"] == "no_match_in_searched_scope"
    assert r_nm["no_match_in_scope"] is True
    assert r_nm["absence_claimable"] is False

    # 3) Honest complete search over cyclic fixture with cycle named & counted!
    b_cy = _make_bundle(
        "rsc-cy",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 3}],
        nodes_spec=[
            {
                "node_id": "nd-1", "document_id": "doc-1", "parent_node_id": None,
                "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited",
                "field_name": "root", "value_type": "object", "value": {}, "matched": False,
            },
            {
                "node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1",
                "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited",
                "field_name": "flag", "value_type": "bool", "value": True, "matched": True,
            },
            {
                "node_id": "nd-3", "document_id": "doc-1", "parent_node_id": "nd-1",
                "path": "$.root.loop", "depth": 1, "node_kind": "object", "disposition": "cycle_skipped",
                "field_name": "loop", "value_type": "object", "value": {},
            },
        ],
        cycles_spec=[{"cycle_id": "cy-1", "node_id": "nd-3", "target_node_id": "nd-1", "dropped_count": 0}],
    )
    r_cy = rsc.evaluate_recursive_search_coverage(**b_cy)
    assert r_cy["verdict"] == "search_complete_with_cycles_counted"
    assert r_cy["absence_claimable"] is False
    assert r_cy["denominator"]["cycle_skipped_count"] == 1


def test_truncation_limits_exact_boundary_and_frontier_abuse() -> None:
    # Exact boundary hit: node_budget == visited_count with frontier node remaining => partial_truncated!
    b_tr = _make_bundle(
        "rsc-tr",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 3}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited", "field_name": "flag", "value_type": "bool", "value": True, "matched": True},
            {"node_id": "nd-3", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.tail", "depth": 2, "node_kind": "object", "disposition": "frontier_unvisited", "frontier_reason": "depth_limit"},
        ],
        trunc_spec=[{"branch_id": "tb-1", "root_node_id": "nd-3", "binding_limit": "depth_limit", "frontier_size": 1}],
        declared_max_depth=1,
        declared_node_budget=2,
    )
    r_tr = rsc.evaluate_recursive_search_coverage(**b_tr)
    assert r_tr["verdict"] == "partial_truncated"
    assert "depth_limit" in r_tr["binding_limits"]
    assert "node_budget" in r_tr["binding_limits"]
    assert r_tr["absence_claimable"] is False

    # Frontier size under-reported blocks!
    b_under = copy.deepcopy(b_tr)
    b_under["truncated_branches"][0]["frontier_size"] = 0
    b_under["truncated_branches"][0]["branch_seal"] = rsc.compute_truncated_branch_seal(b_under["truncated_branches"][0])
    assert rsc.evaluate_recursive_search_coverage(**b_under)["verdict"] == "blocked_search_coverage_violation"

    # Truncated frontier relabelled as pruned blocks!
    b_rel = copy.deepcopy(b_tr)
    b_rel["truncated_branches"][0]["relabelled_as_pruned"] = True
    b_rel["truncated_branches"][0]["branch_seal"] = rsc.compute_truncated_branch_seal(b_rel["truncated_branches"][0])
    assert rsc.evaluate_recursive_search_coverage(**b_rel)["verdict"] == "blocked_search_coverage_violation"


def test_cycles_aliases_hidden_duplicates_and_unknown_subtrees() -> None:
    # Cycle with dropped_count > 0 blocks!
    b_cd = _make_bundle(
        "rsc-cd",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.c", "depth": 1, "node_kind": "object", "disposition": "cycle_skipped"},
        ],
        cycles_spec=[{"cycle_id": "cy-1", "node_id": "nd-2", "target_node_id": "nd-1", "dropped_count": 1}],
    )
    assert rsc.evaluate_recursive_search_coverage(**b_cd)["verdict"] == "blocked_search_coverage_violation"

    # Alias counted as fresh node inflating coverage blocks!
    b_al = _make_bundle(
        "rsc-al",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.link", "depth": 1, "node_kind": "alias", "is_alias": True, "disposition": "visited"},
        ],
        aliases_spec=[{"alias_id": "al-1", "node_id": "nd-2", "alias_path": "$.root.link", "alias_kind": "symlink", "target_node_id": "nd-1", "followed": True, "dangling": False, "counted_as_fresh": True}],
    )
    assert rsc.evaluate_recursive_search_coverage(**b_al)["verdict"] == "blocked_search_coverage_violation"

    # Hidden node omitted from hidden_nodes inventory blocks!
    b_hd = _make_bundle(
        "rsc-hd",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root._secret_flag", "depth": 1, "node_kind": "scalar", "is_hidden": True, "disposition": "visited"},
        ],
    )
    b_hd["hidden_nodes"] = []
    b_hd["inventory"] = _build_inv(b_hd, zero_matches_expected=True, zero_cycles_expected=True, zero_truncations_expected=True, zero_hidden_expected=True, zero_aliases_expected=True, zero_duplicates_expected=True, zero_frontier_expected=True, zero_pruned_expected=True, zero_unknown_expected=True)
    assert rsc.evaluate_recursive_search_coverage(**b_hd)["verdict"] == "blocked_search_coverage_violation"

    # Child of unknown_subtree claimed visited blocks!
    b_uk = _make_bundle(
        "rsc-uk",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "unknown_subtree", "disposition": "unknown"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.child", "depth": 1, "node_kind": "scalar", "disposition": "visited"},
        ],
        unknown_spec=[{"unknown_subtree_id": "uk-1", "node_id": "nd-1", "child_count": 1}],
    )
    assert rsc.evaluate_recursive_search_coverage(**b_uk)["verdict"] == "blocked_search_coverage_violation"

    # Duplicate subtree mixed distinct + deduplicated modes blocks!
    b_du = _make_bundle(
        "rsc-du",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 3}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.a", "depth": 1, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-3", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.b", "depth": 1, "node_kind": "object", "disposition": "visited"},
        ],
        dups_spec=[
            {"duplicate_id": "du-1", "node_id": "nd-2", "canonical_node_id": "nd-1", "handling_mode": "deduplicated"},
            {"duplicate_id": "du-2", "node_id": "nd-3", "canonical_node_id": "nd-1", "handling_mode": "distinct"},
        ],
    )
    assert rsc.evaluate_recursive_search_coverage(**b_du)["verdict"] == "blocked_search_coverage_violation"


def test_condition_strictness_path_anomalies_and_missing_empty_null() -> None:
    cond_bool = {"field_name": "flag", "op": "eq", "expected_type": "bool", "expected_value": False}
    assert rsc.evaluate_condition_strict(condition=cond_bool, node_field_name="flag", node_value="false", node_value_type="string")[0] == "non_match"
    assert rsc.evaluate_condition_strict(condition=cond_bool, node_field_name="flag", node_value=0, node_value_type="int")[0] == "non_match"
    assert rsc.evaluate_condition_strict(condition=cond_bool, node_field_name="flag", node_value=False, node_value_type="bool")[0] == "match"
    assert rsc.evaluate_condition_strict(condition=cond_bool, node_field_name="Flag", node_value=False, node_value_type="bool")[0] == "unknown"
    assert rsc.evaluate_condition_strict(condition=cond_bool, node_field_name="flag", node_value=False, node_value_type="bool", declared_fields=frozenset({"other"}))[0] == "unknown"

    cond_null = {"field_name": "opt", "op": "is_null", "expected_type": "null", "expected_value": None}
    assert rsc.evaluate_condition_strict(condition=cond_null, node_field_name="opt", node_value=None, node_value_type="missing", is_missing=True)[0] == "non_match"
    assert rsc.evaluate_condition_strict(condition=cond_null, node_field_name="opt", node_value=None, node_value_type="null", is_missing=False)[0] == "match"

    # Equivalent path spellings collide as duplicates (never double-counted!)
    c1, a1 = rsc.canonicalize_node_path("$.a[0].b")
    c2, a2 = rsc.canonicalize_node_path("$.a.0.b")
    assert c1 == c2 == "$.a.0.b" and not a1 and not a2

    # Homoglyph, zero-width, and traversal anomalies detected!
    assert "zero_width_in_path" in rsc.canonicalize_node_path("$.a\u200d.b")[1]
    assert "non_ascii_homoglyph_in_path" in rsc.canonicalize_node_path("$.\u0430.b")[1]
    assert "dotdot_segment_in_path" in rsc.canonicalize_node_path("/a/../b")[1]
    assert "duplicate_separator_in_path" in rsc.canonicalize_node_path("/a//b")[1]

    # Empty document set / null inventory / zero-node doc => unknown_incomplete
    b_empty = _make_bundle("rsc-empty", docs_spec=[], nodes_spec=[])
    assert rsc.evaluate_recursive_search_coverage(**b_empty)["verdict"] == "unknown_incomplete"

    b_zero = _make_bundle("rsc-zero", docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 0}], nodes_spec=[])
    assert rsc.evaluate_recursive_search_coverage(**b_zero)["verdict"] == "unknown_incomplete"

    b_nullinv = _make_bundle("rsc-ninv")
    b_nullinv["inventory"] = None
    assert rsc.evaluate_recursive_search_coverage(**b_nullinv)["verdict"] == "unknown_incomplete"

    # Empty match/cycle/truncation/hidden set without zero_*_expected => unknown_incomplete
    for zkey in ("zero_cycles_expected", "zero_truncations_expected", "zero_hidden_expected", "zero_aliases_expected", "zero_frontier_expected", "zero_pruned_expected", "zero_unknown_expected"):
        bz = _make_bundle(f"rsc-{zkey}", zero_overrides={zkey: False})
        assert rsc.evaluate_recursive_search_coverage(**bz)["verdict"] == "unknown_incomplete", zkey


def test_policy_forgery_kg_polarity_subset_and_closed_set_guard() -> None:
    base = _make_bundle()

    # Policy weakening & invalid bounds raise!
    for bad_pol in (
        {"skip_checks": True},
        {"trust_claims": True},
        {"allow_hidden_skip_silent": True},
        {"allow_alias_untracked": True},
        {"allow_cycle_drop_silent": True},
        {"allow_partial_as_complete": True},
        {"max_depth": 0},
        {"max_depth": True},
        {"max_depth": -1},
        {"max_depth": 10**400},
        {"max_nodes": 0},
        {"max_nodes": math.nan},
        {"max_nodes": "10"},
        {"max_matches": 1.5},
        {"unknown_key": 1},
    ):
        bp = copy.deepcopy(base)
        bp["policy"] = bad_pol
        with pytest.raises(rsc.RecursiveSearchCoverageFailure):
            rsc.evaluate_recursive_search_coverage(**bp)

    # Forgery / missing seal / re-sealed KG export
    rep = rsc.evaluate_recursive_search_coverage(**base)
    no_seal = {k: v for k, v in rep.items() if k != "report_seal"}
    with pytest.raises(rsc.RecursiveSearchCoverageFailure):
        rsc.export_rsc_kg_triples(no_seal)

    forged = copy.deepcopy(rep)
    forged["denominator"]["declared_node_count"] = 99
    forged["report_seal"] = rsc.compute_report_seal(forged)
    with pytest.raises(rsc.RecursiveSearchCoverageFailure):
        rsc.export_rsc_kg_triples(forged, source_kwargs=base)

    # Valid no-source export downgrades verdict
    nosrc = rsc.export_rsc_kg_triples(rep)
    assert nosrc["verdict"] == "unknown_unverified_no_source"
    assert nosrc["absence_claimable"] is False

    # Subset presented as fleet_wide scope blocks
    b_sub = _make_bundle(
        "rsc-sub",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2, "is_subset_scope": True}],
        declared_scope="fleet_wide",
    )
    assert rsc.evaluate_recursive_search_coverage(**b_sub)["verdict"] == "blocked_search_coverage_violation"

    # Polarity & placeholder checks on rationale_text
    for bad_rat in (
        "Document doc-1 recursive search verified-ish.",
        "Document doc-1 recursive search allegedly complete.",
        "Document doc-1 recursive search not complete.",
        "Document doc-1 Cobalt Turnip.",
    ):
        br = _make_bundle("rsc-pol", docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2, "rationale_text": bad_rat}])
        assert rsc.evaluate_recursive_search_coverage(**br)["verdict"] != "search_complete_verified", bad_rat

    # Closed-set undeclared extra field on node raises
    b_extra = copy.deepcopy(base)
    b_extra["nodes"][0]["surprise_field"] = "clean"
    with pytest.raises(rsc.RecursiveSearchCoverageFailure, match="unknown/disallowed key"):
        rsc.evaluate_recursive_search_coverage(**b_extra)

    # Boundary-at-floor policy accepted (benign control)
    b_floor = _make_bundle(
        "rsc-floor",
        policy={"max_depth": 1, "max_nodes": 2, "max_breadth_per_level": 1, "max_matches": 1, "max_time_ms": 1, "max_bytes": 1},
        declared_max_depth=1,
        declared_node_budget=2,
        elapsed_ms=0,
        total_bytes_scanned=0,
    )
    assert rsc.evaluate_recursive_search_coverage(**b_floor)["verdict"] == "search_complete_verified"
