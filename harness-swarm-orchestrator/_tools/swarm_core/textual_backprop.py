"""Agentic Neural Network (ANN) textual DAG backpropagation & momentum smoothing."""

from __future__ import annotations

from collections import defaultdict, deque
import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def run_textual_backprop(
    nodes: list[str],
    edges: list[tuple[str, str]],
    terminal_losses: dict[str, dict[str, Any]],
    *,
    momentum: float = 0.7,
    prior_velocities: dict[str, float] | None = None,
    source_label: str = "<ann_backprop>",
) -> dict[str, Any]:
    """Propagate textual failure gradients backwards across an agent DAG with momentum smoothing."""
    if not nodes:
        raise TargetFailure("selection", "nodes list cannot be empty", operation="run_textual_backprop", path=source_label)

    node_set = set(nodes)
    fwd: dict[str, list[str]] = defaultdict(list)
    rev: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {n: 0 for n in nodes}

    for src, dst in edges:
        if src in node_set and dst in node_set and src != dst:
            fwd[src].append(dst)
            rev[dst].append(src)
            indeg[dst] += 1

    q = deque(sorted(n for n, d in indeg.items() if d == 0))
    topo: list[str] = []
    while q:
        cur = q.popleft()
        topo.append(cur)
        for nxt in sorted(fwd[cur]):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)

    if len(topo) != len(node_set):
        raise TargetFailure("conflict", "Agent ANN graph contains a cycle; topological backprop blocked", operation="run_textual_backprop", path=source_label)

    mom = max(0.0, min(0.99, float(momentum)))
    prev_v = prior_velocities or {}
    node_grads: dict[str, dict[str, Any]] = {}

    # Reverse topological traversal
    for n in reversed(topo):
        loss_info = terminal_losses.get(n)
        local_err = float(loss_info.get("loss", 0.0)) if loss_info else 0.0
        local_critique = str(loss_info.get("critique") or "") if loss_info else ""

        child_grads = [node_grads[c]["smoothed_gradient"] for c in fwd[n] if c in node_grads]
        child_critiques = [c_txt for c in fwd[n] for c_txt in node_grads.get(c, {}).get("propagated_critiques", [])]

        raw_grad = local_err + (0.8 * max(child_grads, default=0.0))
        v_new = mom * float(prev_v.get(n, 0.0)) + (1.0 - mom) * raw_grad
        critiques = ([local_critique] if local_critique else []) + child_critiques
        node_grads[n] = {
            "node": n,
            "raw_gradient": round(raw_grad, 6),
            "smoothed_gradient": round(v_new, 6),
            "propagated_critiques": critiques[:10],
        }

    ranked_updates = sorted(node_grads.values(), key=lambda x: (-x["smoothed_gradient"], x["node"]))
    facets = {
        "textual_backprop": make_facet(
            "textual_backprop",
            {
                "topo_order": topo,
                "momentum": mom,
                "node_count": len(topo),
                "top_attribution_node": ranked_updates[0]["node"] if ranked_updates else None,
                "updates": ranked_updates,
            },
            coverage=CoverageDeclaration.complete("backprop"),
            item_count=len(ranked_updates),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="textual_backprop",
        facets=facets,
        signatures=[make_signature("ann_backprop", ranked_updates[0]["node"] if ranked_updates else "none", {"momentum": mom})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(ranked_updates, sort_keys=True)),
    )
