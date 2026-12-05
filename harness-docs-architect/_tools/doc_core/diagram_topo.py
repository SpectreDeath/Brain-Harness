"""Declarative Diagrams-as-Code architecture topology validator and Mermaid emitter."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure


def validate_architecture_diagram(
    spec: dict[str, Any],
    *,
    budgets: Budgets | None = None,
    source_label: str = "doc:diagram",
) -> dict[str, Any]:
    """Validate cluster containment, edge endpoints, acyclicity, and emit layered Mermaid topology."""
    b = budgets or Budgets()
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Diagram spec must be a JSON object", operation="validate_architecture_diagram")

    raw_clusters = spec.get("clusters") or []
    raw_nodes = spec.get("nodes") or []
    raw_edges = spec.get("edges") or []
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list) or not isinstance(raw_clusters, list):
        raise TargetFailure("malformed", "clusters, nodes, and edges must be lists", operation="validate_architecture_diagram")
    if len(raw_nodes) > b.max_nodes:
        raise TargetFailure("truncated", f"Node count {len(raw_nodes)} exceeds max_nodes={b.max_nodes}", operation="validate_architecture_diagram")

    cluster_ids = {str(c["id"]) for c in raw_clusters if isinstance(c, dict) and c.get("id")}
    node_ids: list[str] = []
    seen_nodes: set[str] = set()
    duplicate_nodes: list[str] = []
    missing_clusters: list[dict[str, str]] = []
    node_labels: dict[str, str] = {}

    for node in raw_nodes:
        if not isinstance(node, dict) or not node.get("id"):
            raise TargetFailure("malformed", "Every node requires a non-empty 'id'", operation="validate_architecture_diagram")
        nid = str(node["id"])
        if nid in seen_nodes:
            duplicate_nodes.append(nid)
        seen_nodes.add(nid)
        node_ids.append(nid)
        node_labels[nid] = str(node.get("label") or nid)
        cid = node.get("cluster")
        if cid is not None and str(cid) not in cluster_ids:
            missing_clusters.append({"node": nid, "cluster": str(cid)})

    adj: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {nid: 0 for nid in seen_nodes}
    degree: dict[str, int] = {nid: 0 for nid in seen_nodes}
    dangling_edges: list[dict[str, str]] = []
    valid_edges: list[tuple[str, str, str]] = []

    for edge in raw_edges:
        if not isinstance(edge, dict) or "source" not in edge or "target" not in edge:
            raise TargetFailure("malformed", "Every edge requires 'source' and 'target'", operation="validate_architecture_diagram")
        src = str(edge["source"])
        dst = str(edge["target"])
        lbl = str(edge.get("label") or "")
        if src not in seen_nodes or dst not in seen_nodes:
            dangling_edges.append({"source": src, "target": dst})
            continue
        valid_edges.append((src, dst, lbl))
        adj[src].append(dst)
        indegree[dst] += 1
        degree[src] += 1
        degree[dst] += 1

    # Kahn topological layering
    q: deque[str] = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
    layers: list[list[str]] = []
    visited = 0
    indeg = dict(indegree)
    while q:
        layer = list(q)
        layers.append(layer)
        next_layer: list[str] = []
        for u in layer:
            visited += 1
            for v in sorted(adj[u]):
                indeg[v] -= 1
                if indeg[v] == 0:
                    next_layer.append(v)
        q = deque(sorted(next_layer))

    has_cycle = visited != len(seen_nodes)
    isolated_nodes = sorted(nid for nid, deg in degree.items() if deg == 0) if len(seen_nodes) > 1 else []

    mermaid_lines = ["flowchart LR"]
    for src, dst, lbl in valid_edges:
        arrow = f"-->|{lbl}|" if lbl else "-->"
        mermaid_lines.append(f"  {src}[\"{node_labels[src]}\"] {arrow} {dst}[\"{node_labels[dst]}\"]")

    compliant = not duplicate_nodes and not missing_clusters and not dangling_edges and not has_cycle
    data = {
        "title": str(spec.get("title") or source_label),
        "cluster_count": len(cluster_ids),
        "node_count": len(seen_nodes),
        "edge_count": len(valid_edges),
        "duplicate_nodes": sorted(set(duplicate_nodes)),
        "missing_clusters": missing_clusters,
        "dangling_edges": dangling_edges,
        "isolated_nodes": isolated_nodes,
        "has_cycle": has_cycle,
        "layers": layers,
        "mermaid": "\n".join(mermaid_lines),
        "compliant": compliant,
    }
    sigs = [make_signature("diagram_topo", f"nodes={len(seen_nodes)},edges={len(valid_edges)}", {"has_cycle": has_cycle, "compliant": compliant})]
    return make_envelope(
        target_path=source_label,
        detected_kind="diagram_topology_report",
        facets={"diagram_topo": make_facet("diagram_topo", data, coverage=CoverageDeclaration.complete("diagram_topo"), item_count=len(seen_nodes))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{len(seen_nodes)}:{len(valid_edges)}:{has_cycle}"),
    )
