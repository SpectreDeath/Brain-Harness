"""Pipeline ordering, connectedness scoring, and guarded item extraction helpers."""

from __future__ import annotations

from typing import Any


def _skill_refs(skill_obj: Any) -> set[str]:
    """Return declared dependency/reference names for a skill definition."""
    if not skill_obj:
        return set()
    return set(getattr(skill_obj, "dependencies", None) or getattr(skill_obj, "references", None) or [])


def extract_guarded_items(
    skills: dict[str, Any], skill_names: list[str]
) -> tuple[list[str], list[str]]:
    """Extract unique guarded anti-patterns and guaranteed invariants for a list of skills."""
    guarded_aps: list[str] = []
    guaranteed_invs: list[str] = []
    for s_name in skill_names:
        s_obj = skills.get(s_name)
        if not s_obj:
            continue
        for ap in getattr(s_obj, "anti_patterns", []) or []:
            ap_name = getattr(ap, "name", "")
            if ap_name and ap_name not in guarded_aps:
                guarded_aps.append(ap_name)
        for inv in getattr(s_obj, "invariants", []) or []:
            inv_rule = getattr(inv, "rule", "")
            if inv_rule and inv_rule not in guaranteed_invs:
                guaranteed_invs.append(inv_rule)
    return guarded_aps[:6], guaranteed_invs[:6]


def _shares_router_affinity(
    a: str, b: str, skills: dict[str, Any], router_members: list[str]
) -> bool:
    """Return True if two skills share a 2-hop co-routing affinity through a router skill."""
    a_refs = _skill_refs(skills.get(a))
    b_refs = _skill_refs(skills.get(b))
    for router in router_members:
        r_refs = _skill_refs(skills.get(router))
        a_linked = a in r_refs or router in a_refs
        b_linked = b in r_refs or router in b_refs
        if a_linked and b_linked:
            return True
    return False


def compute_pipeline_connectedness(
    pipeline: list[str],
    skills: dict[str, Any],
    router_members: list[str] | None = None,
) -> float:
    """Compute ratio of adjacent pipeline pairs connected by direct or 2-hop router edges."""
    if len(pipeline) <= 1:
        return 1.0
    routers = router_members or []
    connected_pairs = 0
    for idx in range(len(pipeline) - 1):
        a, b = pipeline[idx], pipeline[idx + 1]
        a_refs = _skill_refs(skills.get(a))
        b_refs = _skill_refs(skills.get(b))
        if b in a_refs or a in b_refs or (routers and _shares_router_affinity(a, b, skills, routers)):
            connected_pairs += 1
    return round(connected_pairs / (len(pipeline) - 1), 4)


def _longest_chain_length(start: str, adj: dict[str, list[str]], visited: set[str]) -> int:
    """Compute bounded longest simple path length from start within unvisited nodes."""
    best = 1
    stack: list[tuple[str, frozenset[str]]] = [(start, frozenset({start}))]
    while stack:
        node, path = stack.pop()
        if len(path) > best:
            best = len(path)
        for nxt in adj.get(node, ()):
            if nxt not in visited and nxt not in path and len(path) < 8:
                stack.append((nxt, path | {nxt}))
    return best


def order_cluster_pipeline(
    cand_members: list[str],
    skills: dict[str, Any],
    hub_skill: str,
    router_members: list[str] | None = None,
) -> list[str]:
    """Order cluster member candidates by longest connected execution chain, preserving 2-hop router affinity."""
    cand_set = set(cand_members)
    in_degree = {m: 0 for m in cand_members}
    out_degree = {m: 0 for m in cand_members}
    adj: dict[str, list[str]] = {m: [] for m in cand_members}

    for m in cand_members:
        for d in sorted(_skill_refs(skills.get(m))):
            if d in cand_set and d != m:
                adj[d].append(m)
                in_degree[m] += 1
                out_degree[d] += 1

    # Preserve 2-hop co-routing affinity edges when direct internal edges are absent
    routers = router_members or []
    if routers and not any(out_degree.values()):
        for i, a in enumerate(cand_members):
            for b in cand_members[i + 1 :]:
                if _shares_router_affinity(a, b, skills, routers):
                    adj[a].append(b)
                    adj[b].append(a)
                    out_degree[a] += 1
                    in_degree[b] += 1
                    out_degree[b] += 1
                    in_degree[a] += 1

    connected_roots = [m for m in cand_members if in_degree[m] == 0 and out_degree[m] > 0]
    cyclic_connected = [m for m in cand_members if m not in connected_roots and (out_degree[m] > 0 or in_degree[m] > 0)]

    ordered: list[str] = []
    visited: set[str] = set()

    def _visit_chain(start: str) -> None:
        curr: str | None = start
        while curr is not None and curr not in visited:
            visited.add(curr)
            ordered.append(curr)
            next_candidates = [n for n in adj[curr] if n not in visited]
            if not next_candidates:
                curr = None
            else:
                curr = max(
                    next_candidates,
                    key=lambda n: (_longest_chain_length(n, adj, visited), out_degree[n], n == hub_skill),
                )

    while True:
        remaining_roots = [m for m in connected_roots if m not in visited]
        if not remaining_roots:
            break
        best_root = max(
            remaining_roots,
            key=lambda m: (
                _longest_chain_length(m, adj, visited),
                out_degree[m],
                len(_skill_refs(skills.get(m))),
                m == hub_skill,
            ),
        )
        _visit_chain(best_root)

    while True:
        remaining_cyc = [m for m in cyclic_connected if m not in visited]
        if not remaining_cyc:
            break
        best_cyc = max(
            remaining_cyc,
            key=lambda m: (
                _longest_chain_length(m, adj, visited),
                out_degree[m] + in_degree[m],
                m == hub_skill,
            ),
        )
        _visit_chain(best_cyc)

    isolated = [m for m in cand_members if m not in visited]
    isolated.sort(
        key=lambda m: (m == hub_skill, len(_skill_refs(skills.get(m)))),
        reverse=True,
    )
    ordered.extend(isolated)
    return ordered[: min(5, len(ordered))]
