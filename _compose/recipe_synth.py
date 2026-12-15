"""Pure-stdlib Rule-55 typed DAG recipe synthesizer for ``_compose``.

Wires ordered harness chains along verified typed interchange ports using declarative
port-bridge adapters and common-sink Knowledge Graph convergence.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

RECIPE_SCHEMA = "compose_core.recipe/1"


def _make_source_step(idx: int, harness: str, hmeta: dict[str, Any]) -> dict[str, Any]:
    ep = hmeta["default_entrypoint"]
    sid = f"step_{idx + 1}_{harness.removeprefix('harness-').replace('-', '_')}"
    step_obj: dict[str, Any] = {
        "id": sid,
        "harness": harness,
        "args": list(ep.get("args") or []),
        "stdout_port": str(ep.get("stdout_port") or "pipeline_report/1"),
    }
    if ep.get("extract"):
        step_obj["extract"] = dict(ep["extract"])
    return step_obj


def _bridge_sarif_edge(
    src_h: str,
    src_sid: str,
    src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    _steps: list[dict[str, Any]],
    steps_by_id: dict[str, dict[str, Any]],
    _kg_state: dict[str, Any],
    edge: dict[str, Any],
) -> None:
    sarif_id = f"{src_sid}_sarif"
    if src_step["stdout_port"] == "envelope/1":
        out_name, in_key, in_port = "stdout", "env", "envelope/1"
    else:
        out_name, in_key, in_port = "bundle", "bundle", "bundle/2"
    prod_cmd = str(edge.get("producer_cmd") or "sarif-export")
    cons_cmd = str(edge.get("consumer_cmd") or "ingest-sarif")
    _steps.append({
        "id": sarif_id,
        "harness": src_h,
        "args": [prod_cmd, f"${{steps.{src_sid}.outputs.{out_name}}}"],
        "inputs": {in_key: {"from": f"{src_sid}.{out_name}", "port": in_port}},
        "stdout_port": "sarif/2.1.0",
    })
    steps_by_id[dst_sid] = {
        "id": dst_sid,
        "harness": dst_h,
        "args": [cons_cmd, f"${{steps.{sarif_id}.outputs.stdout}}"],
        "inputs": {"sarif": {"from": f"{sarif_id}.stdout", "port": "sarif/2.1.0"}},
        "stdout_port": "envelope/1",
    }


def _bridge_geojson_edge(
    src_h: str,
    src_sid: str,
    _src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    _steps: list[dict[str, Any]],
    steps_by_id: dict[str, dict[str, Any]],
    _kg_state: dict[str, Any],
    edge: dict[str, Any],
) -> None:
    geo_id = f"{src_sid}_geojson"
    prod_cmd = str(edge.get("producer_cmd") or "geojson-export")
    cons_cmd = str(edge.get("consumer_cmd") or "audit-geojson")
    _steps.append({
        "id": geo_id,
        "harness": src_h,
        "args": [prod_cmd, f"${{steps.{src_sid}.outputs.bundle}}"],
        "inputs": {"bundle": {"from": f"{src_sid}.bundle", "port": "bundle/2"}},
        "stdout_port": "geojson/1",
    })
    steps_by_id[dst_sid] = {
        "id": dst_sid,
        "harness": dst_h,
        "args": [cons_cmd, f"${{steps.{geo_id}.outputs.stdout}}"],
        "inputs": {"geojson": {"from": f"{geo_id}.stdout", "port": "geojson/1"}},
        "stdout_port": "envelope/1",
    }


def _bridge_kg_triples_edge(
    src_h: str,
    src_sid: str,
    src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    steps: list[dict[str, Any]],
    steps_by_id: dict[str, dict[str, Any]],
    kg_state: dict[str, Any],
    edge: dict[str, Any],
) -> None:
    prod_cmd = str(edge.get("producer_cmd") or ("export-triples" if src_h == "harness-knowledge-graph" else "kg-export"))
    if (src_step.get("extract") or {}).get("kg_triples"):
        src_kg_ref = f"{src_sid}.kg_triples"
        arg_kg_ref = f"${{steps.{src_sid}.outputs.kg_triples}}"
    elif src_h == "harness-knowledge-graph":
        exp_id = f"{src_sid}_export"
        steps.append({
            "id": exp_id,
            "harness": src_h,
            "args": [prod_cmd, f"${{steps.{src_sid}.outputs.stdout}}"],
            "inputs": {"fused": {"from": f"{src_sid}.stdout", "port": "envelope/1"}},
            "stdout_port": "kg_triples/1",
        })
        src_kg_ref = f"{exp_id}.stdout"
        arg_kg_ref = f"${{steps.{exp_id}.outputs.stdout}}"
    else:
        kg_id = f"{src_sid}_kg"
        src_out_name = "bundle" if (src_step.get("extract") or {}).get("bundle") else "stdout"
        src_out_port = "bundle/2" if src_out_name == "bundle" else src_step["stdout_port"]
        steps.append({
            "id": kg_id,
            "harness": src_h,
            "args": [prod_cmd, f"${{steps.{src_sid}.outputs.{src_out_name}}}"],
            "inputs": {"source": {"from": f"{src_sid}.{src_out_name}", "port": src_out_port}},
            "stdout_port": "kg_triples/1",
        })
        src_kg_ref = f"{kg_id}.stdout"
        arg_kg_ref = f"${{steps.{kg_id}.outputs.stdout}}"

    cons_cmd = str(edge.get("consumer_cmd") or ("query-dialog" if dst_h == "harness-ontology-spider" else "fuse"))
    if dst_h == "harness-knowledge-graph" or cons_cmd == "fuse":
        upstream_refs: list[str] = kg_state["upstream_kg_refs"]
        kg_inputs: dict[str, Any] = kg_state["kg_inputs"]
        upstream_refs.append(arg_kg_ref)
        kg_inputs[f"in_{len(kg_inputs) + 1}"] = {"from": src_kg_ref, "port": "kg_triples/1"}
        steps_by_id[dst_sid] = {
            "id": dst_sid,
            "harness": dst_h,
            "args": [cons_cmd, *upstream_refs],
            "inputs": dict(kg_inputs),
            "stdout_port": "envelope/1",
        }
    else:
        if src_h == "harness-knowledge-graph" and steps_by_id[src_sid].get("stdout_port") == "envelope/1":
            exp_id = f"{src_sid}_triples"
            steps.append({
                "id": exp_id,
                "harness": "harness-knowledge-graph",
                "args": ["export-triples", f"${{steps.{src_sid}.outputs.stdout}}"],
                "inputs": {"fused": {"from": f"{src_sid}.stdout", "port": "envelope/1"}},
                "stdout_port": "kg_triples/1",
            })
            src_kg_ref = f"{exp_id}.stdout"
            arg_kg_ref = f"${{steps.{exp_id}.outputs.stdout}}"
        steps_by_id[dst_sid] = {
            "id": dst_sid,
            "harness": dst_h,
            "args": [cons_cmd, arg_kg_ref],
            "inputs": {"facts": {"from": src_kg_ref, "port": "kg_triples/1"}},
            "stdout_port": "envelope/1",
        }


_EdgeBridgeFn = Callable[
    [str, str, dict[str, Any], str, str, list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any], dict[str, Any]],
    None,
]

_PORT_BRIDGE_ADAPTERS: dict[str, _EdgeBridgeFn] = {
    "sarif/2.1.0": _bridge_sarif_edge,
    "geojson/1": _bridge_geojson_edge,
    "kg_triples/1": _bridge_kg_triples_edge,
}


def _converge_knowledge_graph_sink(
    final_steps: list[dict[str, Any]],
    seen_ids: set[str],
    h_map: dict[str, dict[str, Any]],
    kg_sid: str | None,
) -> str | None:
    if any(s.get("inputs") for s in final_steps) or len(final_steps) < 2 or "harness-knowledge-graph" not in h_map:
        return kg_sid
    kg_eligible = [
        s for s in final_steps
        if "kg_triples/1" in (h_map[s["harness"]].get("provides_ports") or [])
    ]
    if len(kg_eligible) < 2:
        return kg_sid

    conv_refs: list[str] = []
    conv_inputs: dict[str, Any] = {}
    for s in kg_eligible:
        sid = s["id"]
        if (s.get("extract") or {}).get("kg_triples"):
            conv_refs.append(f"${{steps.{sid}.outputs.kg_triples}}")
            conv_inputs[f"in_{len(conv_inputs) + 1}"] = {"from": f"{sid}.kg_triples", "port": "kg_triples/1"}
        else:
            exp_id = f"{sid}_kg"
            out_name = "bundle" if (s.get("extract") or {}).get("bundle") else "stdout"
            out_port = "bundle/2" if out_name == "bundle" else s["stdout_port"]
            final_steps.append({
                "id": exp_id,
                "harness": s["harness"],
                "args": ["kg-export", f"${{steps.{sid}.outputs.{out_name}}}"],
                "inputs": {"source": {"from": f"{sid}.{out_name}", "port": out_port}},
                "stdout_port": "kg_triples/1",
            })
            seen_ids.add(exp_id)
            conv_refs.append(f"${{steps.{exp_id}.outputs.stdout}}")
            conv_inputs[f"in_{len(conv_inputs) + 1}"] = {"from": f"{exp_id}.stdout", "port": "kg_triples/1"}

    fuse_id = kg_sid or "step_fuse_knowledge_graph"
    if fuse_id not in seen_ids:
        final_steps.append({
            "id": fuse_id,
            "harness": "harness-knowledge-graph",
            "args": ["fuse", *conv_refs],
            "inputs": conv_inputs,
            "stdout_port": "envelope/1",
        })
        seen_ids.add(fuse_id)
        kg_sid = fuse_id
    return kg_sid


def _reorder_consumers_after_producers(final_steps: list[dict[str, Any]]) -> None:
    id_pos = {s["id"]: idx for idx, s in enumerate(final_steps)}
    changed = True
    while changed:
        changed = False
        for idx, step in enumerate(final_steps):
            deps = [str(v["from"]).split(".", 1)[0] for v in (step.get("inputs") or {}).values()]
            max_dep = max((id_pos[d] for d in deps if d in id_pos), default=-1)
            if max_dep > idx:
                item = final_steps.pop(idx)
                final_steps.insert(max_dep, item)
                id_pos = {st["id"]: j for j, st in enumerate(final_steps)}
                changed = True
                break


def synthesize_recipe(
    harnesses_order: Sequence[str],
    graph: dict[str, Any],
    *,
    recipe_id: str = "synthesized_landscape_plan",
    description: str = "Synthesized by _compose/recipe_synth.py",
) -> dict[str, Any] | None:
    """Synthesize a valid ``compose_core.recipe/1`` connecting an ordered list of harnesses."""
    if not harnesses_order:
        return None
    h_map = graph.get("harnesses") or {}
    snap_edges = graph.get("snap_edges") or []
    ordered = list(dict.fromkeys(h for h in harnesses_order if h in h_map))
    if not ordered:
        return None

    steps: list[dict[str, Any]] = []
    prod_step_by_harness: dict[str, str] = {}
    for idx, hname in enumerate(ordered):
        step_obj = _make_source_step(idx, hname, h_map[hname])
        steps.append(step_obj)
        prod_step_by_harness[hname] = step_obj["id"]

    edge_lookup = {(e["from"], e["to"]): e for e in snap_edges}
    steps_by_id = {s["id"]: s for s in steps}
    kg_sid = prod_step_by_harness.get("harness-knowledge-graph")
    kg_state: dict[str, Any] = {"upstream_kg_refs": [], "kg_inputs": {}}

    for i in range(len(ordered) - 1):
        src_h = ordered[i]
        dst_h = ordered[i + 1]
        edge = edge_lookup.get((src_h, dst_h))
        if edge is None:
            for later_h in ordered[i + 1 :]:
                if (src_h, later_h) in edge_lookup:
                    edge = edge_lookup[(src_h, later_h)]
                    dst_h = later_h
                    break
        if edge is None:
            continue
        adapter = _PORT_BRIDGE_ADAPTERS.get(str(edge["port"]))
        if adapter is None:
            continue
        src_sid = prod_step_by_harness[src_h]
        adapter(src_h, src_sid, steps_by_id[src_sid], dst_h, prod_step_by_harness[dst_h], steps, steps_by_id, kg_state, edge)

    final_steps: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    base_map = {s["id"]: steps_by_id.get(s["id"], s) for s in steps}
    for s in steps:
        sid = s["id"]
        if sid not in seen_ids:
            seen_ids.add(sid)
            final_steps.append(base_map[sid])

    kg_sid = _converge_knowledge_graph_sink(final_steps, seen_ids, h_map, kg_sid)
    _reorder_consumers_after_producers(final_steps)

    if kg_sid and kg_sid not in seen_ids:
        return None
    return {
        "schema": RECIPE_SCHEMA,
        "recipe_id": recipe_id,
        "description": description,
        "steps": final_steps,
    }
