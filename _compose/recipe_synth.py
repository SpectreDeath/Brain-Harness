"""Pure-stdlib Rule-55 typed DAG recipe synthesizer for ``_compose``.

Wires ordered harness chains along verified typed interchange ports using declarative
port-bridge adapters and common-sink Knowledge Graph convergence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Callable, Sequence

from .contracts import parse_strict_bool

RECIPE_SCHEMA = "compose_core.recipe/1"


@dataclass(slots=True)
class _BridgeContext:
    """Mutable builder state passed across port-bridge adapters during recipe synthesis."""

    steps: list[dict[str, Any]]
    steps_by_id: dict[str, dict[str, Any]]
    h_map: dict[str, dict[str, Any]] = field(default_factory=dict)
    upstream_kg_refs: list[str] = field(default_factory=list)
    kg_inputs: dict[str, Any] = field(default_factory=dict)


def _get_port_adapter(h_map: dict[str, dict[str, Any]], harness: str, key: str) -> dict[str, Any]:
    """Return declared microkernel ``port_adapters[key]`` mapping for ``harness``, if any."""
    adapters = (h_map.get(harness) or {}).get("port_adapters") or {}
    raw = adapters.get(key)
    return dict(raw) if isinstance(raw, dict) else {}


def _find_harness_by_adapter(
    h_map: dict[str, dict[str, Any]],
    harnesses: Sequence[str],
    key: str,
) -> tuple[str, dict[str, Any]] | tuple[None, None]:
    """Find the first harness in ``harnesses`` declaring ``port_adapters[key]``."""
    for hname in harnesses:
        ad = _get_port_adapter(h_map, hname, key)
        if ad:
            return hname, ad
    return None, None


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


def _append_envelope_kg_export(
    ctx: _BridgeContext,
    src_h: str,
    src_sid: str,
    prod_cmd: str,
    suffix: str,
) -> tuple[str, str]:
    """Emit a producer step extracting deterministic ``kg_triples/1`` from an ``envelope/1`` step."""
    exp_id = f"{src_sid}_{suffix}"
    ctx.steps.append({
        "id": exp_id,
        "harness": src_h,
        "args": [prod_cmd, f"${{steps.{src_sid}.outputs.stdout}}"],
        "inputs": {"fused": {"from": f"{src_sid}.stdout", "port": "envelope/1"}},
        "stdout_port": "kg_triples/1",
    })
    return f"{exp_id}.stdout", f"${{steps.{exp_id}.outputs.stdout}}"


def _bridge_kg_triples_edge(
    ctx: _BridgeContext,
    src_h: str,
    src_sid: str,
    src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    edge: dict[str, Any],
) -> None:
    prod_ad = _get_port_adapter(ctx.h_map, src_h, "kg_triples/1:producer")
    cons_ad = _get_port_adapter(ctx.h_map, dst_h, "kg_triples/1:consumer")
    prod_cmd = str(edge.get("producer_cmd") or prod_ad.get("cmd") or "kg-export")
    if (src_step.get("extract") or {}).get("kg_triples"):
        src_kg_ref = f"{src_sid}.kg_triples"
        arg_kg_ref = f"${{steps.{src_sid}.outputs.kg_triples}}"
    elif prod_ad.get("cmd") and src_step.get("stdout_port") == "envelope/1":
        src_kg_ref, arg_kg_ref = _append_envelope_kg_export(ctx, src_h, src_sid, prod_cmd, "export")
    else:
        src_kg_ref, arg_kg_ref = _append_kg_export_step(ctx.steps, src_sid, src_step, prod_cmd=prod_cmd)

    cons_cmd = str(edge.get("consumer_cmd") or cons_ad.get("cmd") or "fuse")
    if parse_strict_bool(cons_ad.get("multi_feed"), default=False, field="multi_feed") or cons_cmd == "fuse":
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
    cons_ad = _get_port_adapter(ctx.h_map, dst_h, "records/1:consumer")
    cons_cmd = str(edge.get("consumer_cmd") or cons_ad.get("cmd") or "ingest-records")
    arg_ref = f"${{steps.{src_sid}.outputs.records}}"

    adapter_matches = bool(cons_ad) and (not cons_ad.get("cmd") or str(cons_ad["cmd"]) == cons_cmd)
    extra_args = [str(a) for a in (cons_ad.get("extra_args") or [])] if adapter_matches else []
    out_port = str(cons_ad.get("stdout_port") or "envelope/1") if adapter_matches else "envelope/1"
    step_obj: dict[str, Any] = {
        "id": dst_sid,
        "harness": dst_h,
        "args": [cons_cmd, arg_ref, *extra_args],
        "inputs": {"records": {"from": f"{src_sid}.records", "port": "records/1"}},
        "stdout_port": out_port,
    }
    if adapter_matches and isinstance(cons_ad.get("extract"), dict):
        step_obj["extract"] = dict(cons_ad["extract"])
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
    prod_ad = _get_port_adapter(ctx.h_map, src_h, "action_proposal/1:producer")
    cons_ad = _get_port_adapter(ctx.h_map, dst_h, "action_proposal/1:consumer")
    prod_cmd = str(edge.get("producer_cmd") or prod_ad.get("cmd") or "propose-action")
    cons_cmd = str(edge.get("consumer_cmd") or cons_ad.get("cmd") or "eval-action")

    raw_args = prod_ad.get("args")
    if isinstance(raw_args, list) and raw_args:
        prod_args = [prod_cmd, *(str(a) for a in raw_args[1:])]
    else:
        prod_args = [prod_cmd]
    prod_extract = (
        dict(prod_ad["extract"])
        if isinstance(prod_ad.get("extract"), dict)
        else {"proposal": {"path": "action_proposal", "port": "action_proposal/1"}}
    )

    prop_sid = f"{src_sid}_propose"
    ctx.steps.append({
        "id": prop_sid,
        "harness": src_h,
        "args": prod_args,
        "stdout_port": str(prod_ad.get("stdout_port") or "envelope/1"),
        "extract": prod_extract,
    })
    cons_extra = [str(a) for a in (cons_ad.get("extra_args") or [])]
    gate_sid = f"{dst_sid}_action_gate" if dst_sid in ctx.steps_by_id else dst_sid
    gate_step = {
        "id": gate_sid,
        "harness": dst_h,
        "args": [cons_cmd, f"${{steps.{prop_sid}.outputs.proposal}}", *cons_extra],
        "inputs": {"proposal": {"from": f"{prop_sid}.proposal", "port": "action_proposal/1"}},
        "stdout_port": str(cons_ad.get("stdout_port") or "envelope/1"),
    }
    if gate_sid == dst_sid:
        ctx.steps_by_id[dst_sid] = gate_step
    else:
        ctx.steps.append(gate_step)


def _bridge_eval_report_edge(
    ctx: _BridgeContext,
    _src_h: str,
    src_sid: str,
    src_step: dict[str, Any],
    dst_h: str,
    dst_sid: str,
    edge: dict[str, Any],
) -> None:
    extract = dict(src_step.get("extract") or {})
    if "eval_report" not in extract:
        extract["eval_report"] = {"path": "eval_report", "port": "eval_report/1"}
        src_step["extract"] = extract
    cons_ad = _get_port_adapter(ctx.h_map, dst_h, "eval_report/1:consumer")
    cons_cmd = str(edge.get("consumer_cmd") or cons_ad.get("cmd") or "eval-compass")
    arg_ref = f"${{steps.{src_sid}.outputs.eval_report}}"
    extra_args = [str(a) for a in (cons_ad.get("extra_args") or [])]
    out_port = str(cons_ad.get("stdout_port") or "envelope/1")
    step_obj: dict[str, Any] = {
        "id": dst_sid,
        "harness": dst_h,
        "args": [cons_cmd, arg_ref, *extra_args],
        "inputs": {"eval_report": {"from": f"{src_sid}.eval_report", "port": "eval_report/1"}},
        "stdout_port": out_port,
    }
    if isinstance(cons_ad.get("extract"), dict):
        step_obj["extract"] = dict(cons_ad["extract"])
    ctx.steps_by_id[dst_sid] = step_obj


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
    "eval_report/1": _bridge_eval_report_edge,
}


def _append_ont_bridge_step(
    steps: list[dict[str, Any]],
    seen_ids: set[str],
    kg_refs: Sequence[str],
    kg_inputs: dict[str, Any],
    *,
    bridge_harness: str,
    bridge_cmd: str = "bridge-aliases",
) -> tuple[str, str] | None:
    """Append an alias-bridge step over ``>= 2`` upstream ``kg_triples/1`` feeds."""
    if len(kg_refs) < 2 or len(kg_inputs) < 2:
        return None
    bridge_id = "step_bridge_aliases"
    if bridge_id in seen_ids:
        return f"{bridge_id}.stdout", f"${{steps.{bridge_id}.outputs.stdout}}"
    steps.append({
        "id": bridge_id,
        "harness": bridge_harness,
        "args": [bridge_cmd, *kg_refs],
        "inputs": dict(kg_inputs),
        "stdout_port": "kg_triples/1",
    })
    seen_ids.add(bridge_id)
    return f"{bridge_id}.stdout", f"${{steps.{bridge_id}.outputs.stdout}}"


def _maybe_splice_ont_bridge(
    final_steps: list[dict[str, Any]],
    seen_ids: set[str],
    h_map: dict[str, dict[str, Any]],
    kg_refs: list[str],
    kg_inputs: dict[str, Any],
) -> None:
    """Splice a declared ``kg_triples/1:bridge`` harness ahead of KG fusion when participating with ``>= 2`` feeds."""
    if len(kg_refs) < 2:
        return
    present = [s["harness"] for s in final_steps]
    bridge_harness, bridge_ad = _find_harness_by_adapter(h_map, present, "kg_triples/1:bridge")
    if not bridge_harness:
        return
    bridge_cmd = str((bridge_ad or {}).get("cmd") or "bridge-aliases")
    if any(
        s["harness"] == bridge_harness and (s.get("args") or [None])[0] == bridge_cmd
        for s in final_steps
    ):
        return
    bridged = _append_ont_bridge_step(
        final_steps,
        seen_ids,
        kg_refs,
        kg_inputs,
        bridge_harness=bridge_harness,
        bridge_cmd=bridge_cmd,
    )
    if bridged is not None:
        kg_refs.append(bridged[1])
        kg_inputs["bridge_in"] = {"from": bridged[0], "port": "kg_triples/1"}


def _converge_knowledge_graph_sink(
    final_steps: list[dict[str, Any]],
    seen_ids: set[str],
    h_map: dict[str, dict[str, Any]],
    sink_harness: str | None,
    sink_cmd: str,
    kg_sid: str | None,
) -> str | None:
    if any(s.get("inputs") for s in final_steps) or len(final_steps) < 2 or not sink_harness or sink_harness not in h_map:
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

    _maybe_splice_ont_bridge(final_steps, seen_ids, h_map, conv_refs, conv_inputs)

    fuse_id = kg_sid or "step_fuse_knowledge_graph"
    if fuse_id not in seen_ids:
        final_steps.append({
            "id": fuse_id,
            "harness": sink_harness,
            "args": [sink_cmd, *conv_refs],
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
    sink_harness, sink_ad = _find_harness_by_adapter(h_map, sorted(h_map), "kg_triples/1:sink")
    sink_cmd = str((sink_ad or {}).get("cmd") or "fuse")
    kg_sid = prod_step_by_harness.get(sink_harness) if sink_harness else None
    ctx = _BridgeContext(steps=steps, steps_by_id=steps_by_id, h_map=h_map)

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
        if fuse_step is not None and (fuse_step.get("args") or [None])[0] == sink_cmd:
            spliced_refs = list(ctx.upstream_kg_refs)
            spliced_inputs = dict(ctx.kg_inputs)
            _maybe_splice_ont_bridge(final_steps, seen_ids, h_map, spliced_refs, spliced_inputs)
            if len(spliced_refs) > len(ctx.upstream_kg_refs):
                fuse_step["args"] = [sink_cmd, *spliced_refs]
                fuse_step["inputs"] = spliced_inputs
    kg_sid = _converge_knowledge_graph_sink(final_steps, seen_ids, h_map, sink_harness, sink_cmd, kg_sid)

    # Prune default placeholder source steps superseded by action_proposal propose/gate steps
    consumed_ids: set[str] = set()
    for st in final_steps:
        for inp in (st.get("inputs") or {}).values():
            if isinstance(inp, dict) and isinstance(inp.get("from"), str) and "." in inp["from"]:
                consumed_ids.add(inp["from"].split(".", 1)[0])
    present_ids = {s["id"] for s in final_steps}
    final_steps = [
        s for s in final_steps
        if not (
            not s.get("inputs")
            and s["id"] not in consumed_ids
            and (f"{s['id']}_propose" in present_ids or f"{s['id']}_action_gate" in present_ids)
        )
    ]

    _reorder_consumers_after_producers(final_steps)

    # Mark genuine multi-sink outputs explicitly as terminal with a reason so
    # synthesized multi-branch plans satisfy the strict dead-end DAG gate
    # without weakening validate_recipe for hand-written recipes.
    referenced_ids: set[str] = set()
    for st in final_steps:
        for inp in (st.get("inputs") or {}).values():
            if isinstance(inp, dict) and isinstance(inp.get("from"), str) and "." in inp["from"]:
                referenced_ids.add(inp["from"].split(".", 1)[0])
        for arg in (st.get("args") or []):
            if isinstance(arg, str):
                for m in re.finditer(r"\$\{steps\.([A-Za-z0-9_-]+)\.outputs\.", arg):
                    referenced_ids.add(m.group(1))
    sinks = [st for st in final_steps if st["id"] not in referenced_ids]
    if len(sinks) > 1:
        for st in sinks:
            if st.get("terminal") is None:
                st["terminal"] = True
                st.setdefault(
                    "terminal_reason",
                    "Synthesized independent terminal output; no compatible downstream consumer in selected harness plan.",
                )

    if kg_sid and kg_sid not in seen_ids:
        return None
    return {
        "schema": RECIPE_SCHEMA,
        "recipe_id": recipe_id,
        "description": description,
        "steps": final_steps,
    }
