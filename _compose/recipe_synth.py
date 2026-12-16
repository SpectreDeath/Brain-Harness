"""Pure-stdlib Rule-55 typed DAG recipe synthesizer for ``_compose``.

Wires ordered harness chains along verified typed interchange ports using declarative
port-bridge adapters and common-sink Knowledge Graph convergence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

RECIPE_SCHEMA = "compose_core.recipe/1"


@dataclass(slots=True)
class _BridgeContext:
    """Mutable builder state passed across port-bridge adapters during recipe synthesis."""

    steps: list[dict[str, Any]]
    steps_by_id: dict[str, dict[str, Any]]
    upstream_kg_refs: list[str] = field(default_factory=list)
    kg_inputs: dict[str, Any] = field(default_factory=dict)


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


def _bridge_two_step_port(
    ctx: _BridgeContext,
    *,
    src_h: str,
    src_sid: str,
    dst_h: str,
    dst_sid: str,
    port: str,
    suffix: str,
    in_key: str,
    out_name: str,
    in_port: str,
    default_prod: str,
    default_cons: str,
    cons_in_key: str,
    edge: dict[str, Any],
) -> None:
    bridge_id = f"{src_sid}_{suffix}"
    prod_cmd = str(edge.get("producer_cmd") or default_prod)
    cons_cmd = str(edge.get("consumer_cmd") or default_cons)
    ctx.steps.append({
        "id": bridge_id,
        "harness": src_h,
        "args": [prod_cmd, f"${{steps.{src_sid}.outputs.{out_name}}}"],
        "inputs": {in_key: {"from": f"{src_sid}.{out_name}", "port": in_port}},
        "stdout_port": port,
    })
    ctx.steps_by_id[dst_sid] = {
        "id": dst_sid,
        "harness": dst_h,
        "args": [cons_cmd, f"${{steps.{bridge_id}.outputs.stdout}}"],
        "inputs": {cons_in_key: {"from": f"{bridge_id}.stdout", "port": port}},
        "stdout_port": "envelope/1",
    }


def _bridge_sarif_edge(
    ctx: _BridgeContext,
    src_h: str,
    src_sid: str,
    src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    edge: dict[str, Any],
) -> None:
    if src_step["stdout_port"] == "envelope/1":
        out_name, in_key, in_port = "stdout", "env", "envelope/1"
    else:
        out_name, in_key, in_port = "bundle", "bundle", "bundle/2"
    _bridge_two_step_port(
        ctx,
        src_h=src_h,
        src_sid=src_sid,
        dst_h=dst_h,
        dst_sid=dst_sid,
        port="sarif/2.1.0",
        suffix="sarif",
        in_key=in_key,
        out_name=out_name,
        in_port=in_port,
        default_prod="sarif-export",
        default_cons="ingest-sarif",
        cons_in_key="sarif",
        edge=edge,
    )


def _bridge_geojson_edge(
    ctx: _BridgeContext,
    src_h: str,
    src_sid: str,
    _src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    edge: dict[str, Any],
) -> None:
    _bridge_two_step_port(
        ctx,
        src_h=src_h,
        src_sid=src_sid,
        dst_h=dst_h,
        dst_sid=dst_sid,
        port="geojson/1",
        suffix="geojson",
        in_key="bundle",
        out_name="bundle",
        in_port="bundle/2",
        default_prod="geojson-export",
        default_cons="audit-geojson",
        cons_in_key="geojson",
        edge=edge,
    )


def _append_kg_export_step(
    steps: list[dict[str, Any]],
    src_sid: str,
    src_step: dict[str, Any],
    *,
    prod_cmd: str = "kg-export",
    seen_ids: set[str] | None = None,
) -> tuple[str, str]:
    """Emit or reuse a ``kg_triples/1`` export reference from an upstream step."""
    if (src_step.get("extract") or {}).get("kg_triples"):
        return f"{src_sid}.kg_triples", f"${{steps.{src_sid}.outputs.kg_triples}}"
    kg_id = f"{src_sid}_kg"
    src_out_name = "bundle" if (src_step.get("extract") or {}).get("bundle") else "stdout"
    src_out_port = "bundle/2" if src_out_name == "bundle" else src_step["stdout_port"]
    steps.append({
        "id": kg_id,
        "harness": src_step["harness"],
        "args": [prod_cmd, f"${{steps.{src_sid}.outputs.{src_out_name}}}"],
        "inputs": {"source": {"from": f"{src_sid}.{src_out_name}", "port": src_out_port}},
        "stdout_port": "kg_triples/1",
    })
    if seen_ids is not None:
        seen_ids.add(kg_id)
    return f"{kg_id}.stdout", f"${{steps.{kg_id}.outputs.stdout}}"


def _bridge_kg_triples_edge(
    ctx: _BridgeContext,
    src_h: str,
    src_sid: str,
    src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    edge: dict[str, Any],
) -> None:
    prod_cmd = str(edge.get("producer_cmd") or ("export-triples" if src_h == "harness-knowledge-graph" else "kg-export"))
    if (src_step.get("extract") or {}).get("kg_triples"):
        src_kg_ref = f"{src_sid}.kg_triples"
        arg_kg_ref = f"${{steps.{src_sid}.outputs.kg_triples}}"
    elif src_h == "harness-knowledge-graph":
        exp_id = f"{src_sid}_export"
        ctx.steps.append({
            "id": exp_id,
            "harness": src_h,
            "args": [prod_cmd, f"${{steps.{src_sid}.outputs.stdout}}"],
            "inputs": {"fused": {"from": f"{src_sid}.stdout", "port": "envelope/1"}},
            "stdout_port": "kg_triples/1",
        })
        src_kg_ref = f"{exp_id}.stdout"
        arg_kg_ref = f"${{steps.{exp_id}.outputs.stdout}}"
    else:
        src_kg_ref, arg_kg_ref = _append_kg_export_step(ctx.steps, src_sid, src_step, prod_cmd=prod_cmd)

    cons_cmd = str(edge.get("consumer_cmd") or ("query-dialog" if dst_h == "harness-ontology-spider" else "fuse"))
    if dst_h == "harness-knowledge-graph" or cons_cmd == "fuse":
        ctx.upstream_kg_refs.append(arg_kg_ref)
        ctx.kg_inputs[f"in_{len(ctx.kg_inputs) + 1}"] = {"from": src_kg_ref, "port": "kg_triples/1"}
        ctx.steps_by_id[dst_sid] = {
            "id": dst_sid,
            "harness": dst_h,
            "args": [cons_cmd, *ctx.upstream_kg_refs],
            "inputs": dict(ctx.kg_inputs),
            "stdout_port": "envelope/1",
        }
    else:
        if src_h == "harness-knowledge-graph" and ctx.steps_by_id[src_sid].get("stdout_port") == "envelope/1":
            exp_id = f"{src_sid}_triples"
            ctx.steps.append({
                "id": exp_id,
                "harness": "harness-knowledge-graph",
                "args": ["export-triples", f"${{steps.{src_sid}.outputs.stdout}}"],
                "inputs": {"fused": {"from": f"{src_sid}.stdout", "port": "envelope/1"}},
                "stdout_port": "kg_triples/1",
            })
            src_kg_ref = f"{exp_id}.stdout"
            arg_kg_ref = f"${{steps.{exp_id}.outputs.stdout}}"
        ctx.steps_by_id[dst_sid] = {
            "id": dst_sid,
            "harness": dst_h,
            "args": [cons_cmd, arg_kg_ref],
            "inputs": {"facts": {"from": src_kg_ref, "port": "kg_triples/1"}},
            "stdout_port": "envelope/1",
        }


def _bridge_records_edge(
    ctx: _BridgeContext,
    _src_h: str,
    src_sid: str,
    src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    edge: dict[str, Any],
) -> None:
    extract = dict(src_step.get("extract") or {})
    if "records" not in extract:
        extract["records"] = {"path": "records_bundle", "port": "records/1"}
        src_step["extract"] = extract
    cons_cmd = str(edge.get("consumer_cmd") or "ingest-records")
    arg_ref = f"${{steps.{src_sid}.outputs.records}}"
    step_obj: dict[str, Any] = {
        "id": dst_sid,
        "harness": dst_h,
        "args": [cons_cmd, arg_ref, "--full-report"] if dst_h == "harness-stylometry-forensics" and cons_cmd == "ingest-records" else [cons_cmd, arg_ref],
        "inputs": {"records": {"from": f"{src_sid}.records", "port": "records/1"}},
        "stdout_port": "pipeline_report/1" if dst_h == "harness-stylometry-forensics" and cons_cmd == "ingest-records" else "envelope/1",
    }
    if dst_h == "harness-stylometry-forensics" and cons_cmd == "ingest-records":
        step_obj["extract"] = {"kg_triples": {"path": "kg_triples", "port": "kg_triples/1"}}
    ctx.steps_by_id[dst_sid] = step_obj


def _bridge_action_proposal_edge(
    ctx: _BridgeContext,
    src_h: str,
    src_sid: str,
    _src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    edge: dict[str, Any],
) -> None:
    prod_cmd = str(edge.get("producer_cmd") or "check-answerable")
    cons_cmd = str(edge.get("consumer_cmd") or "eval-action")
    prop_sid = f"{src_sid}_propose"
    ctx.steps.append({
        "id": prop_sid,
        "harness": src_h,
        "args": [
            prod_cmd,
            "fixtures/acme_mvo_ontology.json",
            "--question",
            "which enterprise accounts have failed_payment_count and renewal_notice_days",
            "--propose-action",
            "flag_failed_payment",
            "--caller",
            "ontology-agent",
            "--caller-perm",
            "billing:flag",
            "--action-params-json",
            '{"account_id":"acct_42","failed_payments":2}',
        ],
        "stdout_port": "envelope/1",
        "extract": {"proposal": {"path": "facets.answerable_gate.data.action_proposal", "port": "action_proposal/1"}},
    })
    gate_sid = f"{dst_sid}_action_gate" if dst_sid in ctx.steps_by_id else dst_sid
    gate_step = {
        "id": gate_sid,
        "harness": dst_h,
        "args": [cons_cmd, f"${{steps.{prop_sid}.outputs.proposal}}", "--catalog", "fixtures/acme_silos/acme_kinetic_catalog.json"],
        "inputs": {"proposal": {"from": f"{prop_sid}.proposal", "port": "action_proposal/1"}},
        "stdout_port": "envelope/1",
    }
    if gate_sid == dst_sid:
        ctx.steps_by_id[dst_sid] = gate_step
    else:
        ctx.steps.append(gate_step)


_EdgeBridgeFn = Callable[
    [_BridgeContext, str, str, dict[str, Any], str, str, dict[str, Any]],
    None,
]

_PORT_BRIDGE_ADAPTERS: dict[str, _EdgeBridgeFn] = {
    "sarif/2.1.0": _bridge_sarif_edge,
    "geojson/1": _bridge_geojson_edge,
    "kg_triples/1": _bridge_kg_triples_edge,
    "records/1": _bridge_records_edge,
    "action_proposal/1": _bridge_action_proposal_edge,
}


def _append_ont_bridge_step(
    steps: list[dict[str, Any]],
    seen_ids: set[str],
    kg_refs: Sequence[str],
    kg_inputs: dict[str, Any],
) -> tuple[str, str] | None:
    """Append an ``ont_core`` ``bridge-aliases`` step over ``>= 2`` upstream ``kg_triples/1`` feeds."""
    if len(kg_refs) < 2 or len(kg_inputs) < 2:
        return None
    bridge_id = "step_bridge_aliases"
    if bridge_id in seen_ids:
        return f"{bridge_id}.stdout", f"${{steps.{bridge_id}.outputs.stdout}}"
    steps.append({
        "id": bridge_id,
        "harness": "harness-ontology-spider",
        "args": ["bridge-aliases", *kg_refs],
        "inputs": dict(kg_inputs),
        "stdout_port": "kg_triples/1",
    })
    seen_ids.add(bridge_id)
    return f"{bridge_id}.stdout", f"${{steps.{bridge_id}.outputs.stdout}}"


def _maybe_splice_ont_bridge(
    final_steps: list[dict[str, Any]],
    seen_ids: set[str],
    kg_refs: list[str],
    kg_inputs: dict[str, Any],
) -> None:
    """Splice ``bridge-aliases`` ahead of KG fusion when ontology-spider participates with ``>= 2`` KG feeds."""
    if len(kg_refs) < 2 or "harness-ontology-spider" not in {s["harness"] for s in final_steps}:
        return
    if any(
        s["harness"] == "harness-ontology-spider" and (s.get("args") or [None])[0] == "bridge-aliases"
        for s in final_steps
    ):
        return
    bridged = _append_ont_bridge_step(final_steps, seen_ids, kg_refs, kg_inputs)
    if bridged is not None:
        kg_refs.append(bridged[1])
        kg_inputs["bridge_in"] = {"from": bridged[0], "port": "kg_triples/1"}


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
        src_kg_ref, arg_kg_ref = _append_kg_export_step(final_steps, s["id"], s, seen_ids=seen_ids)
        conv_refs.append(arg_kg_ref)
        conv_inputs[f"in_{len(conv_inputs) + 1}"] = {"from": src_kg_ref, "port": "kg_triples/1"}

    _maybe_splice_ont_bridge(final_steps, seen_ids, conv_refs, conv_inputs)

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
    ctx = _BridgeContext(steps=steps, steps_by_id=steps_by_id)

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
        adapter(ctx, src_h, src_sid, steps_by_id[src_sid], dst_h, prod_step_by_harness[dst_h], edge)

    final_steps: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    base_map = {s["id"]: steps_by_id.get(s["id"], s) for s in steps}
    for s in steps:
        sid = s["id"]
        if sid not in seen_ids:
            seen_ids.add(sid)
            final_steps.append(base_map[sid])

    if kg_sid and kg_sid in seen_ids and len(ctx.upstream_kg_refs) >= 2:
        fuse_step = steps_by_id.get(kg_sid)
        if fuse_step is not None and (fuse_step.get("args") or [None])[0] == "fuse":
            spliced_refs = list(ctx.upstream_kg_refs)
            spliced_inputs = dict(ctx.kg_inputs)
            _maybe_splice_ont_bridge(final_steps, seen_ids, spliced_refs, spliced_inputs)
            if len(spliced_refs) > len(ctx.upstream_kg_refs):
                fuse_step["args"] = ["fuse", *spliced_refs]
                fuse_step["inputs"] = spliced_inputs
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
