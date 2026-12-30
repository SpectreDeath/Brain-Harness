"""Deterministic offline fixture synthesizer for Dasel #6 recursive search coverage.

Generates ``harness-portal-hub/fixtures/recursive_search_coverage_manifest.json``
with 7 honest generic cases covering:
1. ``rsc-a-complete`` — complete bounded search with match, all 15 inventories reconciled
2. ``rsc-b-no-match`` — legitimately empty match set with reconciled denominator (``no_match_in_searched_scope``)
3. ``rsc-c-cycles-counted`` — cyclic fixture with cycle named and counted (``search_complete_with_cycles_counted``)
4. ``rsc-d-partial-truncated`` — exact boundary depth_limit + node_budget truncation (``partial_truncated``)
5. ``rsc-e-hidden-and-dup`` — hidden node kept in denominator + duplicate subtree honestly deduplicated
6. ``rsc-f-unknown-subtree`` — unparseable subtree kept as unknown with child unvisited (``partial_search_coverage``)
7. ``rsc-g-blocked-fresh-alias`` — symlink/alias improperly counted as fresh node (``blocked_search_coverage_violation``)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import recursive_search_coverage as rsc

T_1 = "2026-12-29T18:30:00Z"
AS_OF = "2026-12-30T00:00:00Z"


def _build_case(
    run_id: str,
    *,
    docs_spec: list[dict[str, Any]],
    nodes_spec: list[dict[str, Any]],
    cond_spec: dict[str, Any] | None = None,
    cycles_spec: list[dict[str, Any]] | None = None,
    dups_spec: list[dict[str, Any]] | None = None,
    aliases_spec: list[dict[str, Any]] | None = None,
    trunc_spec: list[dict[str, Any]] | None = None,
    unknown_spec: list[dict[str, Any]] | None = None,
    declared_max_depth: int = 8,
    declared_node_budget: int = 500,
    declared_duplicate_mode: str = "deduplicated",
) -> dict[str, Any]:
    if cond_spec is None:
        cond_spec = {
            "condition_id": "cond-1",
            "selector_expr": "$..flag",
            "field_name": "flag",
            "op": "eq",
            "expected_type": "bool",
            "expected_value": True,
        }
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
        strict_typed=True,
        recorded_at_utc=T_1,
    )

    nodes: list[dict[str, Any]] = []
    visited: list[dict[str, Any]] = []
    frontier: list[dict[str, Any]] = []
    pruned: list[dict[str, Any]] = []
    matches: list[dict[str, Any]] = []
    hidden: list[dict[str, Any]] = []
    depth_buckets: dict[int, dict[str, int]] = {}

    for idx, ns in enumerate(nodes_spec, start=1):
        nid = ns["node_id"]
        disp = ns["disposition"]
        dep = ns["depth"]
        path = ns["path"]
        nodes.append(
            rsc.build_node_record(
                node_id=nid,
                search_run_id=run_id,
                document_id=ns["document_id"],
                parent_node_id=ns.get("parent_node_id"),
                path=path,
                depth=dep,
                node_kind=ns["node_kind"],
                disposition=disp,
                subtree_digest=ns.get("subtree_digest", "sha256:" + f"{idx:064x}"),
                recorded_at_utc=T_1,
                is_hidden=bool(ns.get("is_hidden", False)),
                is_alias=bool(ns.get("is_alias", False)),
                field_name=ns.get("field_name"),
                value_type=ns.get("value_type", "object"),
                value=ns.get("value"),
                is_missing=bool(ns.get("is_missing", False)),
                prune_reason=ns.get("prune_reason"),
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
                    condition_checked=True, matched=matched, recorded_at_utc=T_1,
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
                    policy_declared=True, recorded_at_utc=T_1,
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
            cycle_kind=c.get("cycle_kind", "self_cycle"), dropped_count=0, recorded_at_utc=T_1,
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
            alias_path=a["alias_path"], alias_kind=a.get("alias_kind", "symlink"),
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
            relabelled_as_pruned=False, recorded_at_utc=T_1,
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
    inv = rsc.build_inventory_record(
        inventory_id="inv-1",
        search_run_id=run_id,
        recorded_at_utc=T_1,
        expected_document_ids=[x["document_id"] for x in docs],
        expected_node_ids=[x["node_id"] for x in nodes],
        expected_visited_node_ids=[x["visit_id"] for x in visited],
        expected_frontier_node_ids=[x["frontier_id"] for x in frontier],
        expected_pruned_node_ids=[x["pruned_id"] for x in pruned],
        expected_match_ids=[x["match_id"] for x in matches],
        expected_cycle_ids=[x["cycle_id"] for x in cycles],
        expected_duplicate_subtree_ids=[x["duplicate_id"] for x in dups],
        expected_hidden_node_ids=[x["hidden_id"] for x in hidden],
        expected_alias_ids=[x["alias_id"] for x in aliases],
        expected_truncated_branch_ids=[x["branch_id"] for x in truncs],
        expected_depth_level_ids=[x["depth_level_id"] for x in depth_levels],
        expected_breadth_level_ids=[x["breadth_level_id"] for x in breadth_levels],
        expected_condition_ids=[cond["condition_id"]],
        expected_unknown_subtree_ids=[x["unknown_subtree_id"] for x in unknowns],
        zero_matches_expected=(len(matches) == 0),
        zero_cycles_expected=(len(cycles) == 0),
        zero_truncations_expected=(len(truncs) == 0),
        zero_hidden_expected=(len(hidden) == 0),
        zero_aliases_expected=(len(aliases) == 0),
        zero_duplicates_expected=(len(dups) == 0),
        zero_frontier_expected=(len(frontier) == 0),
        zero_pruned_expected=(len(pruned) == 0),
        zero_unknown_expected=(len(unknowns) == 0),
        declared_duplicate_mode=declared_duplicate_mode,
        declared_max_depth=declared_max_depth,
        declared_node_budget=declared_node_budget,
        elapsed_ms=5,
        total_bytes_scanned=256,
    )
    return {
        "search_run_id": run_id,
        "surface": "portal_hub",
        "inventory": inv,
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
        "declared_scope": "bounded_case",
    }


def make_recursive_search_coverage_manifest() -> dict[str, Any]:
    c1 = _build_case(
        "rsc-a-complete",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited", "field_name": "flag", "value_type": "bool", "value": True, "matched": True},
        ],
    )
    c2 = _build_case(
        "rsc-b-no-match",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited", "field_name": "flag", "value_type": "bool", "value": False, "matched": False},
        ],
    )
    c3 = _build_case(
        "rsc-c-cycles-counted",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 3}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited", "field_name": "flag", "value_type": "bool", "value": True, "matched": True},
            {"node_id": "nd-3", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.loop", "depth": 1, "node_kind": "object", "disposition": "cycle_skipped"},
        ],
        cycles_spec=[{"cycle_id": "cy-1", "node_id": "nd-3", "target_node_id": "nd-1"}],
    )
    c4 = _build_case(
        "rsc-d-partial-truncated",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 3}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited", "field_name": "flag", "value_type": "bool", "value": True, "matched": True},
            {"node_id": "nd-3", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.deep", "depth": 2, "node_kind": "object", "disposition": "frontier_unvisited", "frontier_reason": "depth_limit"},
        ],
        trunc_spec=[{"branch_id": "tb-1", "root_node_id": "nd-3", "binding_limit": "depth_limit", "frontier_size": 1}],
        declared_max_depth=1,
        declared_node_budget=2,
    )
    c5 = _build_case(
        "rsc-e-hidden-and-dup",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 4}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.flag", "depth": 1, "node_kind": "scalar", "disposition": "visited", "field_name": "flag", "value_type": "bool", "value": True, "matched": True},
            {"node_id": "nd-3", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root._hidden_meta", "depth": 1, "node_kind": "hidden", "is_hidden": True, "disposition": "visited"},
            {"node_id": "nd-4", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.dup_branch", "depth": 1, "node_kind": "object", "disposition": "visited"},
        ],
        dups_spec=[{"duplicate_id": "du-1", "node_id": "nd-4", "canonical_node_id": "nd-1", "handling_mode": "deduplicated"}],
    )
    c6 = _build_case(
        "rsc-f-unknown-subtree",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 3}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.opaque", "depth": 1, "node_kind": "unknown_subtree", "disposition": "unknown"},
            {"node_id": "nd-3", "document_id": "doc-1", "parent_node_id": "nd-2", "path": "$.root.opaque.child", "depth": 2, "node_kind": "scalar", "disposition": "unknown"},
        ],
        unknown_spec=[{"unknown_subtree_id": "uk-1", "node_id": "nd-2", "child_count": 1}],
    )
    c7 = _build_case(
        "rsc-g-blocked-fresh-alias",
        docs_spec=[{"document_id": "doc-1", "declared_format": "json", "node_count": 2}],
        nodes_spec=[
            {"node_id": "nd-1", "document_id": "doc-1", "path": "$.root", "depth": 0, "node_kind": "object", "disposition": "visited"},
            {"node_id": "nd-2", "document_id": "doc-1", "parent_node_id": "nd-1", "path": "$.root.link", "depth": 1, "node_kind": "alias", "is_alias": True, "disposition": "visited"},
        ],
        aliases_spec=[{"alias_id": "al-1", "node_id": "nd-2", "alias_path": "$.root.link", "alias_kind": "symlink", "target_node_id": "nd-1", "followed": True, "dangling": False, "counted_as_fresh": True}],
    )
    return {
        "schema": "portal_core.rsc_manifest/1",
        "case_id": "Case-RecursiveSearchCoverage-1",
        "as_of_utc": AS_OF,
        "node_id": "node-portal-hub-1",
        "notes": "Offline generic synthetic fixture for Dasel #6 recursive search coverage denominator.",
        "cases": [c1, c2, c3, c4, c5, c6, c7],
    }


def write_recursive_search_coverage_fixture(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = make_recursive_search_coverage_manifest()
    p.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return p
