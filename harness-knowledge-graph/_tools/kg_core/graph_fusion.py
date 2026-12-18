"""Cross-harness triple fusion, bi-temporal edge clamping, and community clustering."""

from __future__ import annotations

from collections import defaultdict
import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets
from .opinions import Opinion, averaging_fuse, cumulative_fuse, from_point_unknown_depth, gate_opinion


def _clamp_bitemporal_edge(edge: dict[str, Any], as_of: str | None) -> tuple[dict[str, Any], list[str]]:
    notes: list[str] = []
    vf = edge.get("valid_from")
    vt = edge.get("valid_to")
    clamped = dict(edge)
    was_clamped = False
    if vf and vt and str(vt) < str(vf):
        notes.append(f"Inverted bi-temporal interval clamped: valid_to ({vt}) < valid_from ({vf})")
        vt = vf
        clamped["valid_to"] = vf
        was_clamped = True

    if as_of:
        after_start = not vf or str(vf) <= as_of
        before_end = not vt or as_of <= str(vt)
        clamped["temporal_status"] = "active_at_as_of" if (after_start and before_end) else "inactive_at_as_of"
    else:
        clamped["temporal_status"] = "clamped_invalid_interval" if was_clamped else "open_or_unbounded"
    clamped["interval_clamped"] = was_clamped
    return clamped, notes


def _connected_communities(triples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic undirected connected-component + degree summary clustering."""
    adj: dict[str, set[str]] = defaultdict(set)
    for t in triples:
        s, o = str(t["subject"]), str(t["object"])
        adj[s].add(o)
        adj[o].add(s)

    visited: set[str] = set()
    communities: list[dict[str, Any]] = []
    for node in sorted(adj):
        if node in visited:
            continue
        comp: list[str] = []
        queue = [node]
        visited.add(node)
        while queue:
            cur = queue.pop(0)
            comp.append(cur)
            for nb in sorted(adj[cur]):
                if nb not in visited:
                    visited.add(nb)
                    queue.append(nb)
        comp_set = set(comp)
        edge_cnt = sum(1 for t in triples if t["subject"] in comp_set and t["object"] in comp_set)
        communities.append({
            "community_id": f"comm-{len(communities) + 1:03d}",
            "node_count": len(comp),
            "edge_count": edge_cnt,
            "members": sorted(comp)[:100],
        })
    communities.sort(key=lambda c: (-c["node_count"], c["community_id"]))
    return communities


def _triple_opinion(t: dict[str, Any]) -> Opinion:
    raw_op = t.get("opinion")
    if isinstance(raw_op, dict) and {"b", "d", "u"}.issubset(raw_op.keys()):
        return Opinion.from_dict(raw_op).with_meta(claim_type="kg_triple")
    conf = float(t.get("confidence", 0.5 if t.get("inferred") else 0.5))
    u_def = 0.50 if bool(t.get("inferred", False)) else 0.40
    return from_point_unknown_depth(conf, a=0.5, u_default=u_def, W=2.0, claim_type="kg_triple")


def fuse_triple_envelopes(
    triple_envelopes: list[dict[str, Any]],
    *,
    as_of: str | None = None,
    source_label: str = "<fused_kg>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Fuse multiple normalized triple envelopes while preserving observed vs. inferred provenance."""
    b = budgets or Budgets()
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    opinions_by_edge: dict[tuple[str, str, str], dict[str, list[Opinion]]] = {}
    temporal_notes: list[str] = []
    epistemic_conflicts: list[dict[str, Any]] = []
    source_schemas: set[str] = set()

    for env in triple_envelopes:
        data = ((env.get("facets") or {}).get("normalized_triples") or {}).get("data") or {}
        if data.get("source_schema"):
            source_schemas.add(str(data["source_schema"]))
        for raw_t in data.get("triples") or []:
            t, t_notes = _clamp_bitemporal_edge(raw_t, as_of)
            temporal_notes.extend(t_notes)
            key = (str(t["subject"]), str(t["predicate"]), str(t["object"]))
            schema_grp = str(t.get("source_schema") or data.get("source_schema") or "unknown")
            t_op = _triple_opinion(t)
            existing = merged.get(key)
            if existing is None:
                if len(merged) >= b.max_triples:
                    continue
                opinions_by_edge.setdefault(key, {}).setdefault(schema_grp, []).append(t_op)
                merged[key] = {
                    "subject": key[0],
                    "predicate": key[1],
                    "object": key[2],
                    "inferred": bool(t.get("inferred", False)),
                    "boundary_layer": str(t.get("boundary_layer") or "PRIMARY_FACT"),
                    "confidence": float(t.get("confidence", 0.5)),
                    "provenances": sorted({str(t.get("provenance") or "ev:unknown")}),
                    "source_schemas": sorted({schema_grp}),
                    "valid_from": t.get("valid_from"),
                    "valid_to": t.get("valid_to"),
                    "temporal_status": t.get("temporal_status", "open_or_unbounded"),
                }
            else:
                if bool(t.get("inferred", False)) != bool(existing["inferred"]):
                    epistemic_conflicts.append({
                        "triple": key,
                        "note": "Mixed observed and inferred assertions kept observed-dominant without discarding inferred provenance.",
                    })
                    existing["inferred"] = False
                    existing["boundary_layer"] = "PRIMARY_FACT"
                opinions_by_edge[key].setdefault(schema_grp, []).append(t_op)
                existing["provenances"] = sorted(set(existing["provenances"]) | {str(t.get("provenance") or "ev:unknown")})
                existing["source_schemas"] = sorted(set(existing["source_schemas"]) | {schema_grp})

    for key, edge in merged.items():
        by_schema = opinions_by_edge[key]
        indep_ops = [averaging_fuse(ops, base_rate=0.5) for _, ops in sorted(by_schema.items())]
        fused_op = cumulative_fuse(
            indep_ops,
            base_rate=0.5,
            claim_type="kg_triple",
            independence_mode="grouped_average_then_cumulative",
        )
        op_dict = fused_op.to_dict()
        edge["opinion"] = op_dict
        edge["confidence_interval"] = op_dict["interval"]
        edge["independent_source_count"] = len(indep_ops)
        edge["confidence"] = round(op_dict["projected_p"], 4)
        edge["gate"] = gate_opinion(fused_op, b_min=0.55, u_max=0.45, p_max=0.35)

    fused_triples = sorted(merged.values(), key=lambda x: (x["subject"], x["predicate"], x["object"]))
    active_triples = [t for t in fused_triples if t["temporal_status"] != "inactive_at_as_of"]
    communities = _connected_communities(active_triples)
    cross_source = [t for t in fused_triples if len(t["source_schemas"]) > 1]

    cov = CoverageDeclaration.complete("fusion")
    facets = {
        "fused_graph": make_facet(
            "fused_graph",
            {
                "total_triples": len(fused_triples),
                "active_triples": len(active_triples),
                "observed_count": sum(1 for t in fused_triples if not t["inferred"]),
                "inferred_count": sum(1 for t in fused_triples if t["inferred"]),
                "cross_harness_corroborated_count": len(cross_source),
                "as_of": as_of,
                "source_schemas": sorted(source_schemas),
                "triples": fused_triples,
            },
            coverage=cov,
            item_count=len(fused_triples),
        ),
        "communities": make_facet(
            "communities",
            {
                "community_count": len(communities),
                "communities": communities,
            },
            coverage=cov,
            item_count=len(communities),
        ),
        "temporal_audit": make_facet(
            "temporal_audit",
            {
                "clamped_or_flagged": len(temporal_notes),
                "notes": temporal_notes,
                "epistemic_conflicts": epistemic_conflicts,
            },
            coverage=CoverageDeclaration.complete("temporal"),
            item_count=len(temporal_notes) + len(epistemic_conflicts),
        ),
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="kg_fusion",
        facets=facets,
        signatures=[make_signature("kg_fusion", "multi_harness", {"sources": sorted(source_schemas), "communities": len(communities)})],
        source_mode="derived",
        source_schemas=sorted(source_schemas) or ["kg_core.fusion/1"],
        sha256=sha256_hex(json.dumps(fused_triples, sort_keys=True)),
    )
