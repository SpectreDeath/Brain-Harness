"""Ontological Graph + Strict Reachability (Rule 55) Decision Engine & Strategy Comparator.

Supports:
- ``md_grep``: regex/keyword scan across ``harness-*/README.md, AGENTS.md, CONTEXT.md``
- ``md_bm25``: Okapi BM25 lexical retrieval across ``cards/harness-*.md``
- ``onto_graph_decision``: compiled KG + taxonomy + inhibitory boundaries + Rule-55 bridge DAG + recipe synthesizer
- ``onto_graph_memory``: ``onto_graph_decision`` + bi-temporal Ebbinghaus/RRF snap-memory priors

Every decision emits a PROV-O style trace (grounded concepts, pruned harnesses, discovered bridges,
memory priors, context chars read, latency, and optional executable ``compose_core.recipe/1``).
"""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Sequence

from .catalog import build_catalog
from .dag_runner import RECIPE_SCHEMA, validate_recipe
from .io_guard import ComposeFailure, bounded_read_text
from .landscape_kg import compile_landscape_graph
from .microkernel import evaluate_action_gate, load_all_microkernels
from .opinions import conjoin, from_evidence, gate_opinion
from .snap_memory import load_snap_memory, score_chain_memory

DECISION_SCHEMA = "compose_core.decision/1"
_TOKEN_RX = re.compile(r"[a-z0-9]+")
_NEGATION_RX = re.compile(r"\b(?:without|not|avoid|exclude|excluding|never|no)\s+([a-z0-9 _-]{3,40})")
_STOPWORDS = frozenset({
    "and", "the", "for", "with", "into", "from", "then", "that", "this", "using", "across",
    "use", "run", "audit", "check", "make", "only", "do", "can", "you", "via", "to", "of", "in", "on", "a", "an",
})


@dataclass(slots=True, frozen=True)
class DecisionConfig:
    """Configuration & ablation switches for testing graph vs lexical hypotheses."""

    strategy: str = "onto_graph_memory"
    top_k: int = 4
    use_taxonomy: bool = True
    use_inhibitory: bool = True
    use_memory: bool = True
    strict_reachability: bool = True
    half_life_days: float = 14.0
    emit_recipe: bool = False


def _tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RX.findall(text.lower()) if len(t) > 1 and t not in _STOPWORDS]


def _load_or_compile_graph(workspace_root: Path, graph: dict[str, Any] | None = None) -> dict[str, Any]:
    if graph is not None:
        return graph
    gfile = workspace_root / "cards" / "landscape_graph.json"
    if gfile.is_file():
        return json.loads(gfile.read_text(encoding="utf-8"))
    return compile_landscape_graph(workspace_root)


def _snap_edge_cost(edge: dict[str, Any]) -> float:
    port = str(edge.get("port") or "")
    rel = str(edge.get("relation") or "FEEDS")
    src = str(edge.get("from") or "")
    dst = str(edge.get("to") or "")
    if port in {"sarif/2.1.0", "geojson/1"}:
        return 0.35
    if src == "harness-security-forensics" and dst == "harness-knowledge-graph":
        return 0.45
    if src in {"harness-cloud-k8s", "harness-reverse-engineering"} and dst == "harness-knowledge-graph":
        return 1.25
    if rel == "FEEDS" and (src == "harness-knowledge-graph" or dst == "harness-knowledge-graph"):
        return 0.55
    if rel == "FEEDS":
        return 1.60
    return 2.20


def _bfs_snap_path(
    snap_edges: list[dict[str, Any]],
    start: str,
    target: str,
    *,
    max_hops: int = 4,
) -> list[dict[str, Any]] | None:
    """Rule 55 minimum-cost verified directed path over typed snap_edges (never invents edges)."""
    if start == target:
        return []
    by_src: dict[str, list[dict[str, Any]]] = {}
    for e in snap_edges:
        by_src.setdefault(str(e["from"]), []).append(e)

    # Dijkstra queue: (total_cost, tie_idx, curr_node, edge_path)
    heap: list[tuple[float, int, str, list[dict[str, Any]]]] = []
    counter = 0
    for e in sorted(by_src.get(start, []), key=lambda x: (x["to"], x["port"])):
        counter += 1
        heapq.heappush(heap, (_snap_edge_cost(e), counter, str(e["to"]), [e]))
    best_cost: dict[str, float] = {start: 0.0}

    while heap:
        cost, _, curr, path = heapq.heappop(heap)
        if curr == target:
            return path
        if cost > best_cost.get(curr, float("inf")) or len(path) >= max_hops:
            continue
        best_cost[curr] = cost
        in_path = {start, *(str(p["to"]) for p in path)}
        for nxt in sorted(by_src.get(curr, []), key=lambda x: (x["to"], x["port"])):
            nxt_node = str(nxt["to"])
            if nxt_node in in_path:
                continue
            new_cost = cost + _snap_edge_cost(nxt)
            if new_cost < best_cost.get(nxt_node, float("inf")):
                counter += 1
                heapq.heappush(heap, (new_cost, counter, nxt_node, [*path, nxt]))
    return None


def _run_md_grep(workspace_root: Path, query: str, *, top_k: int) -> dict[str, Any]:
    t0 = time.perf_counter()
    q_toks = set(_tokenize(query))
    chars_read = 0
    scored: list[tuple[float, str, list[str]]] = []

    for hdir in sorted(p for p in workspace_root.iterdir() if p.is_dir() and p.name.startswith("harness-")):
        doc_chunks: list[str] = []
        for fn in ("README.md", "AGENTS.md", "CONTEXT.md"):
            fp = hdir / fn
            if fp.is_file():
                txt = bounded_read_text(fp, 256 * 1024, operation="md_grep_read")
                chars_read += len(txt)
                doc_chunks.append(txt.lower())
        blob = "\n".join(doc_chunks)
        hits = [tok for tok in sorted(q_toks) if re.search(rf"\b{re.escape(tok)}\b", blob)]
        if hits:
            freq = sum(len(re.findall(rf"\b{re.escape(tok)}\b", blob)) for tok in hits)
            score = round(len(hits) * 3.0 + min(freq, 20) * 0.15, 3)
            scored.append((score, hdir.name, hits))

    scored.sort(key=lambda r: (-r[0], r[1]))
    top = scored[:top_k]
    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    selected = [h for _, h, _ in top]
    return {
        "schema": DECISION_SCHEMA,
        "strategy": "md_grep",
        "query": query,
        "selected_harnesses": selected,
        "bridge_harnesses": [],
        "pruned_harnesses": [],
        "matches": [{"harness": h, "score": s, "matched_terms": hits} for s, h, hits in top],
        "snap_chain": [],
        "recipe": None,
        "metrics": {
            "context_chars_read": chars_read,
            "estimated_tokens": chars_read // 4,
            "latency_ms": elapsed,
            "trace_complete": False,
        },
        "trace": {"mode": "lexical_grep", "note": "Scans full README/AGENTS/CONTEXT prose; blind to Out-of-Scope negation and port DAGs."},
    }


def _run_md_bm25(workspace_root: Path, query: str, *, top_k: int) -> dict[str, Any]:
    t0 = time.perf_counter()
    q_toks = _tokenize(query)
    cards_dir = workspace_root / "cards"
    docs: dict[str, list[str]] = {}
    chars_read = 0

    for hdir in sorted(p for p in workspace_root.iterdir() if p.is_dir() and p.name.startswith("harness-")):
        card_file = cards_dir / f"{hdir.name}.md"
        if not card_file.is_file():
            card_file = hdir / "README.md"
        txt = bounded_read_text(card_file, 512 * 1024, operation="md_bm25_read")
        chars_read += len(txt)
        docs[hdir.name] = _tokenize(txt)

    n_docs = max(1, len(docs))
    avg_dl = sum(len(v) for v in docs.values()) / n_docs
    df: dict[str, int] = {}
    for toks in docs.values():
        for t in set(toks):
            df[t] = df.get(t, 0) + 1

    k1, b = 1.5, 0.75
    scored: list[tuple[float, str, list[str]]] = []
    for hname, d_toks in docs.items():
        dl = len(d_toks)
        tf: dict[str, int] = {}
        for t in d_toks:
            tf[t] = tf.get(t, 0) + 1
        score = 0.0
        matched: list[str] = []
        for qt in set(q_toks):
            f = tf.get(qt, 0)
            if f == 0:
                continue
            matched.append(qt)
            idf = math.log((n_docs - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5) + 1.0)
            denom = f + k1 * (1.0 - b + b * (dl / max(1.0, avg_dl)))
            score += idf * ((f * (k1 + 1.0)) / max(1e-9, denom))
        if score > 0:
            scored.append((round(score, 4), hname, sorted(matched)))

    scored.sort(key=lambda r: (-r[0], r[1]))
    top = scored[:top_k]
    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "schema": DECISION_SCHEMA,
        "strategy": "md_bm25",
        "query": query,
        "selected_harnesses": [h for _, h, _ in top],
        "bridge_harnesses": [],
        "pruned_harnesses": [],
        "matches": [{"harness": h, "score": s, "matched_terms": hits} for s, h, hits in top],
        "snap_chain": [],
        "recipe": None,
        "metrics": {
            "context_chars_read": chars_read,
            "estimated_tokens": chars_read // 4,
            "latency_ms": elapsed,
            "trace_complete": False,
        },
        "trace": {"mode": "okapi_bm25_markdown", "note": "Strong lexical IR baseline over cards/*.md; ignores graph boundaries & port hops."},
    }


def synthesize_recipe(
    harnesses_order: Sequence[str],
    graph: dict[str, Any],
    *,
    recipe_id: str = "synthesized_landscape_plan",
    description: str = "Synthesized by _compose/decision_engine.py",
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
        hmeta = h_map[hname]
        ep = hmeta["default_entrypoint"]
        sid = f"step_{idx + 1}_{hname.removeprefix('harness-').replace('-', '_')}"
        step_obj: dict[str, Any] = {
            "id": sid,
            "harness": hname,
            "args": list(ep.get("args") or []),
            "stdout_port": str(ep.get("stdout_port") or "pipeline_report/1"),
        }
        if ep.get("extract"):
            step_obj["extract"] = dict(ep["extract"])
        steps.append(step_obj)
        prod_step_by_harness[hname] = sid

    # Wire pairwise consecutive or converging edges along verified snap_edges
    edge_lookup = {(e["from"], e["to"]): e for e in snap_edges}
    steps_by_id = {s["id"]: s for s in steps}

    # Special convergence when harness-knowledge-graph fuses earlier harnesses
    kg_sid = prod_step_by_harness.get("harness-knowledge-graph")
    upstream_kg_refs: list[str] = []
    kg_inputs: dict[str, Any] = {}

    for i in range(len(ordered) - 1):
        src_h = ordered[i]
        dst_h = ordered[i + 1]
        src_sid = prod_step_by_harness[src_h]
        src_step = steps_by_id[src_sid]
        dst_sid = prod_step_by_harness[dst_h]
        edge = edge_lookup.get((src_h, dst_h))
        if edge is None and len(ordered) >= 2:
            # Check if src_h feeds any later step
            for later_h in ordered[i + 1 :]:
                if (src_h, later_h) in edge_lookup:
                    edge = edge_lookup[(src_h, later_h)]
                    dst_h = later_h
                    dst_sid = prod_step_by_harness[later_h]
                    break
        if edge is None:
            continue

        port = str(edge["port"])
        if port == "sarif/2.1.0" and dst_h == "harness-security-forensics":
            if src_step["stdout_port"] == "envelope/1":
                sarif_id = f"{src_sid}_sarif"
                steps.append({
                    "id": sarif_id,
                    "harness": src_h,
                    "args": ["sarif-export", f"${{steps.{src_sid}.outputs.stdout}}"],
                    "inputs": {"env": {"from": f"{src_sid}.stdout", "port": "envelope/1"}},
                    "stdout_port": "sarif/2.1.0",
                })
                src_ref = f"{sarif_id}.stdout"
                arg_ref = f"${{steps.{sarif_id}.outputs.stdout}}"
            else:
                sarif_id = f"{src_sid}_sarif"
                steps.append({
                    "id": sarif_id,
                    "harness": src_h,
                    "args": ["sarif-export", f"${{steps.{src_sid}.outputs.bundle}}"],
                    "inputs": {"bundle": {"from": f"{src_sid}.bundle", "port": "bundle/2"}},
                    "stdout_port": "sarif/2.1.0",
                })
                src_ref = f"{sarif_id}.stdout"
                arg_ref = f"${{steps.{sarif_id}.outputs.stdout}}"
            steps_by_id[dst_sid] = {
                "id": dst_sid,
                "harness": dst_h,
                "args": ["ingest-sarif", arg_ref],
                "inputs": {"sarif": {"from": src_ref, "port": "sarif/2.1.0"}},
                "stdout_port": "envelope/1",
            }
        elif port == "geojson/1" and src_h == "harness-osint" and dst_h == "harness-geospatial-gis":
            geo_id = f"{src_sid}_geojson"
            steps.append({
                "id": geo_id,
                "harness": src_h,
                "args": ["geojson-export", f"${{steps.{src_sid}.outputs.bundle}}"],
                "inputs": {"bundle": {"from": f"{src_sid}.bundle", "port": "bundle/2"}},
                "stdout_port": "geojson/1",
            })
            steps_by_id[dst_sid] = {
                "id": dst_sid,
                "harness": dst_h,
                "args": ["audit-geojson", f"${{steps.{geo_id}.outputs.stdout}}"],
                "inputs": {"geojson": {"from": f"{geo_id}.stdout", "port": "geojson/1"}},
                "stdout_port": "envelope/1",
            }
        elif port == "kg_triples/1":
            # Obtain kg_triples output from src_step
            if (src_step.get("extract") or {}).get("kg_triples"):
                src_kg_ref = f"{src_sid}.kg_triples"
                arg_kg_ref = f"${{steps.{src_sid}.outputs.kg_triples}}"
            elif src_h == "harness-knowledge-graph":
                exp_id = f"{src_sid}_export"
                steps.append({
                    "id": exp_id,
                    "harness": src_h,
                    "args": ["export-triples", f"${{steps.{src_sid}.outputs.stdout}}"],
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
                    "args": ["kg-export", f"${{steps.{src_sid}.outputs.{src_out_name}}}"],
                    "inputs": {"source": {"from": f"{src_sid}.{src_out_name}", "port": src_out_port}},
                    "stdout_port": "kg_triples/1",
                })
                src_kg_ref = f"{kg_id}.stdout"
                arg_kg_ref = f"${{steps.{kg_id}.outputs.stdout}}"

            if dst_h == "harness-knowledge-graph":
                upstream_kg_refs.append(arg_kg_ref)
                kg_inputs[f"in_{len(kg_inputs) + 1}"] = {"from": src_kg_ref, "port": "kg_triples/1"}
                steps_by_id[dst_sid] = {
                    "id": dst_sid,
                    "harness": dst_h,
                    "args": ["fuse", *upstream_kg_refs],
                    "inputs": dict(kg_inputs),
                    "stdout_port": "envelope/1",
                }
            elif dst_h == "harness-ontology-spider":
                # If preceded by harness-knowledge-graph fuse step, export triples from fused envelope
                if src_h == "harness-knowledge-graph":
                    src_kg_step_out = steps_by_id[src_sid]
                    if src_kg_step_out.get("stdout_port") == "envelope/1":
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
                    "args": ["query-dialog", arg_kg_ref],
                    "inputs": {"facts": {"from": src_kg_ref, "port": "kg_triples/1"}},
                    "stdout_port": "envelope/1",
                }

    # Reassemble steps cleanly preserving DAG topological declaration order
    final_steps: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    base_map = {s["id"]: steps_by_id.get(s["id"], s) for s in steps}
    for s in steps:
        sid = s["id"]
        if sid not in seen_ids:
            seen_ids.add(sid)
            final_steps.append(base_map[sid])

    # Auto-wire isolated multi-harness kg_triples/1 producers into a converging knowledge-graph fusion sink
    has_any_inputs = any(s.get("inputs") for s in final_steps)
    if not has_any_inputs and len(final_steps) >= 2 and "harness-knowledge-graph" in h_map:
        kg_eligible = [
            s for s in final_steps
            if "kg_triples/1" in (h_map[s["harness"]].get("provides_ports") or [])
        ]
        if len(kg_eligible) >= 2:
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

    # Move consumers after any newly appended adapter steps
    id_pos = {s["id"]: idx for idx, s in enumerate(final_steps)}
    changed = True
    while changed:
        changed = False
        for idx, s in enumerate(final_steps):
            deps = [str(v["from"]).split(".", 1)[0] for v in (s.get("inputs") or {}).values()]
            max_dep = max((id_pos[d] for d in deps if d in id_pos), default=-1)
            if max_dep > idx:
                item = final_steps.pop(idx)
                final_steps.insert(max_dep, item)
                id_pos = {st["id"]: j for j, st in enumerate(final_steps)}
                changed = True
                break

    if kg_sid and kg_sid not in seen_ids:
        return None
    return {
        "schema": RECIPE_SCHEMA,
        "recipe_id": recipe_id,
        "description": description,
        "steps": final_steps,
    }


def _run_onto_graph(
    workspace_root: Path,
    query: str,
    *,
    config: DecisionConfig,
    graph: dict[str, Any] | None = None,
    memory: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    g = _load_or_compile_graph(workspace_root, graph)
    cat = catalog or build_catalog(workspace_root)
    microkernels = load_all_microkernels(workspace_root)
    mem_doc = memory if memory is not None else load_snap_memory(workspace_root / "cards" / "snap_memory.json")

    q_lower = query.lower()
    q_toks = set(_tokenize(query))

    # Extract negated phrases so excluded concepts aren't positively rewarded
    negated_toks: set[str] = set()
    for m in _NEGATION_RX.finditer(q_lower):
        negated_toks.update(_tokenize(m.group(1)))
    pos_toks = q_toks - negated_toks

    # 1. Concept grounding against Capabilities & Taxonomy
    caps_map: dict[str, dict[str, Any]] = g.get("capabilities") or {}
    h_map: dict[str, dict[str, Any]] = g.get("harnesses") or {}

    direct_cap_weights: dict[str, float] = {}
    matched_aliases: dict[str, list[str]] = {}
    chars_read = 0

    for cid, cmeta in caps_map.items():
        chars_read += len(cid) + sum(len(a) for a in (cmeta.get("aliases") or []))
        hit_terms: list[str] = []
        weight = 0.0
        cid_toks = set(cid.split("_"))
        if cid_toks and cid_toks.issubset(pos_toks):
            weight += 3.0
            hit_terms.append(cid)
        for alias in cmeta.get("aliases") or []:
            al = str(alias).lower()
            a_toks = set(_tokenize(al))
            if " " in al and al in q_lower and not (a_toks & negated_toks):
                weight += 3.5
                hit_terms.append(al)
            elif len(a_toks) == 1 and (a_toks & pos_toks):
                weight += 2.2
                hit_terms.append(al)
            elif len(a_toks) >= 2 and a_toks.issubset(pos_toks):
                weight += 3.0
                hit_terms.append(al)
        if weight > 0:
            direct_cap_weights[cid] = round(weight, 3)
            matched_aliases[cid] = sorted(set(hit_terms))

    # Propagate along SUB_CAPABILITY_OF (both parent->child and child->parent) when taxonomy enabled
    expanded_caps: dict[str, float] = dict(direct_cap_weights)
    taxonomy_hops: list[dict[str, str]] = []
    if config.use_taxonomy:
        children_of: dict[str, list[str]] = {}
        parent_of: dict[str, str] = {}
        for edge in g.get("taxonomy") or []:
            children_of.setdefault(str(edge["parent"]), []).append(str(edge["child"]))
            parent_of[str(edge["child"])] = str(edge["parent"])

        # Child -> Parent generalization, then Parent -> sibling children at gentle weight
        for cid, w in list(direct_cap_weights.items()):
            p = parent_of.get(cid)
            if p:
                expanded_caps[p] = max(expanded_caps.get(p, 0.0), round(w * 0.65, 3))
                taxonomy_hops.append({"from": cid, "to": p, "direction": "up"})
                gp = parent_of.get(p)
                if gp:
                    expanded_caps[gp] = max(expanded_caps.get(gp, 0.0), round(w * 0.4, 3))
                    taxonomy_hops.append({"from": p, "to": gp, "direction": "up"})
        # Propagate strictly down ONLY from directly matched abstract concepts (never bounce child -> parent -> cousin)
        for pid, pw in direct_cap_weights.items():
            for child in children_of.get(pid, []):
                if child not in direct_cap_weights:
                    expanded_caps[child] = max(expanded_caps.get(child, 0.0), round(pw * 0.78, 3))
                    taxonomy_hops.append({"from": pid, "to": child, "direction": "down"})
                for gchild in children_of.get(child, []):
                    if gchild not in direct_cap_weights:
                        expanded_caps[gchild] = max(expanded_caps.get(gchild, 0.0), round(pw * 0.55, 3))
                        taxonomy_hops.append({"from": child, "to": gchild, "direction": "down"})

    # 2. Compute positive support & inhibitory boundary pressure per harness
    pos_scores: dict[str, float] = {}
    matched_caps_by_h: dict[str, list[str]] = {}
    matched_terms_by_h: dict[str, set[str]] = {}
    boundary_hits: dict[str, list[dict[str, Any]]] = {}

    for hname, hmeta in h_map.items():
        chars_read += len(hname) + len(hmeta.get("purpose", "")) + sum(len(t) for t in (hmeta.get("domain_tags") or []))
        h_caps = [str(c) for c in (hmeta.get("capabilities") or [])]
        cap_score = 0.0
        h_cap_hits: list[str] = []
        h_terms: set[str] = set()
        for c in h_caps:
            if c in expanded_caps:
                cap_score += expanded_caps[c]
                h_cap_hits.append(c)
                h_terms.update(matched_aliases.get(c, [c]))

        tag_toks = {t.lower() for t in (hmeta.get("domain_tags") or [])} | set(hname.removeprefix("harness-").split("-"))
        cmd_toks = {part for cmd in (hmeta.get("cli_commands") or []) for part in str(cmd).split("-")}
        purpose_toks = set(_tokenize(str(hmeta.get("purpose") or "")))

        tag_hits = pos_toks & tag_toks
        cmd_hits = pos_toks & cmd_toks
        purp_hits = pos_toks & purpose_toks

        h_terms.update(tag_hits | cmd_hits)
        total = cap_score + (1.6 * len(tag_hits)) + (1.2 * len(cmd_hits)) + (0.4 * len(purp_hits))
        pos_scores[hname] = round(total, 4)
        matched_caps_by_h[hname] = sorted(h_cap_hits)
        matched_terms_by_h[hname] = h_terms

    # Record OUT_OF_SCOPE_FOR hits
    for oos in g.get("out_of_scope") or []:
        hname = str(oos["harness"])
        chars_read += len(oos.get("reason", ""))
        oos_cap = str(oos["capability"])
        oos_kws = set(oos.get("keywords") or [])
        cap_triggered = oos_cap in direct_cap_weights
        kw_hits = pos_toks & oos_kws
        if cap_triggered or kw_hits:
            boundary_hits.setdefault(hname, []).append({
                "capability": oos_cap,
                "matched_keywords": sorted(kw_hits),
                "target_harness": oos.get("target_harness"),
                "reason": oos.get("reason"),
            })

    # 3. Inhibitory pruning & DELEGATES_TO boost
    pruned: list[dict[str, Any]] = []
    delegated_boosts: dict[str, float] = {}
    final_scores: dict[str, float] = dict(pos_scores)

    if config.use_inhibitory:
        for hname, bhits in boundary_hits.items():
            # Prune harness if negated explicitly, or boundary hits carry a delegation target and no stronger core capabilities
            h_short_toks = set(hname.removeprefix("harness-").split("-"))
            negated_harness = bool(negated_toks & h_short_toks)
            has_cap_conflict = any(
                not any(c == b["capability"] for c in (h_map[hname]["capabilities"] or []))
                for b in bhits
            )
            weak_core = pos_scores.get(hname, 0.0) <= (3.5 * len(bhits) + 2.0 * sum(len(b["matched_keywords"]) for b in bhits))
            if negated_harness or (has_cap_conflict and weak_core):
                final_scores[hname] = -10.0
                for b in bhits:
                    tgt = b.get("target_harness")
                    pruned.append({
                        "harness": hname,
                        "capability": b["capability"],
                        "delegate_to": tgt,
                        "reason": b["reason"],
                    })
                    if tgt and tgt in final_scores:
                        delegated_boosts[tgt] = delegated_boosts.get(tgt, 0.0) + 2.5

        for tgt, boost in delegated_boosts.items():
            final_scores[tgt] = round(final_scores.get(tgt, 0.0) + boost, 4)

    # 4. Optional episodic snap-memory priors (Ebbinghaus + RRF)
    ranked_candidates = [h for h, s in sorted(final_scores.items(), key=lambda kv: (-kv[1], kv[0])) if s > 0]
    mem_result: dict[str, Any] = {
        "memory_score": 0.0,
        "matched_episodes": [],
        "chain_prior": {},
        "harness_opinions": {},
    }
    if config.use_memory:
        mem_result = score_chain_memory(
            mem_doc,
            query,
            ranked_candidates[: config.top_k],
            half_life_days=config.half_life_days,
            now_utc=now_utc,
        )
        chars_read += sum(len(json.dumps(ep)) for ep in mem_result["matched_episodes"])
        h_ops = mem_result.get("harness_opinions") or {}
        for hname, prior in mem_result["chain_prior"].items():
            if final_scores.get(hname, 0.0) > 0:
                # Prefer narrow high-belief history (projected_p - 0.15*u) while keeping RRF ordering intact
                op_info = h_ops.get(hname)
                narrow_bonus = (float(op_info["projected_p"]) - 0.15 * float(op_info["u"])) if op_info else 0.0
                final_scores[hname] = round(final_scores[hname] + (2.0 * prior) + (0.25 * narrow_bonus), 4)

    # Re-sort after memory prior
    positive_ranked = [
        (round(score, 4), hname)
        for hname, score in sorted(final_scores.items(), key=lambda kv: (-kv[1], kv[0]))
        if score > 0
    ]

    # Pick coherent high-signal anchors (prune tail coincidences below relative signal floor)
    top_signal = positive_ranked[0][0] if positive_ranked else 0.0
    signal_floor = max(2.2, round(top_signal * 0.28, 4))
    anchors = [h for s, h in positive_ranked[: config.top_k] if s >= signal_floor]
    if not anchors and positive_ranked:
        anchors = [positive_ranked[0][1]]

    # 5. Rule 55 Strict Reachability & Intermediate Bridge Discovery
    snap_edges = g.get("snap_edges") or []
    snap_chain: list[dict[str, Any]] = []
    bridges: list[str] = []

    if len(anchors) >= 2:
        # Check typed shortest paths between anchor pairs to find unmentioned bridges
        discovered_set: set[str] = set()
        for i in range(len(anchors) - 1):
            src, dst = anchors[i], anchors[i + 1]
            # Try forward then reverse to align dataflow direction naturally
            path = _bfs_snap_path(snap_edges, src, dst, max_hops=3)
            if path is None:
                path = _bfs_snap_path(snap_edges, dst, src, max_hops=3)
            if path:
                snap_chain.extend(path)
                for edge in path:
                    for node in (edge["from"], edge["to"]):
                        if node not in anchors and node not in discovered_set:
                            discovered_set.add(node)
                            bridges.append(node)
        if not snap_chain:
            # Common-sink convergence bridging when peer anchors share a typed downstream hub
            seen_conv_edges: set[tuple[str, str, str]] = set()
            for i in range(len(anchors)):
                for j in range(i + 1, len(anchors)):
                    src, dst = anchors[i], anchors[j]
                    src_outs = {e["to"]: e for e in snap_edges if e["from"] == src}
                    dst_outs = {e["to"]: e for e in snap_edges if e["from"] == dst}
                    common_hubs = sorted(
                        set(src_outs) & set(dst_outs),
                        key=lambda h: (0 if h == "harness-knowledge-graph" else 1, h),
                    )
                    if common_hubs:
                        hub = common_hubs[0]
                        for edge in (src_outs[hub], dst_outs[hub]):
                            ekey = (str(edge["from"]), str(edge["to"]), str(edge["port"]))
                            if ekey not in seen_conv_edges:
                                seen_conv_edges.add(ekey)
                                snap_chain.append(edge)
                        if hub not in anchors and hub not in discovered_set:
                            discovered_set.add(hub)
                            bridges.append(hub)
        # Ensure bridges appear immediately before sinks in selected list
        selected_final = list(dict.fromkeys([*anchors, *bridges]))[: max(config.top_k, len(anchors) + len(bridges))]
        # Order chain topologically by snap edges if harness-ontology-spider or harness-knowledge-graph present
        sink_priority = {"harness-knowledge-graph": 80, "harness-ontology-spider": 90, "harness-security-forensics": 70, "harness-geospatial-gis": 60}
        ordered_for_recipe = sorted(selected_final, key=lambda h: (sink_priority.get(h, 10), selected_final.index(h)))
    else:
        selected_final = list(anchors)
        ordered_for_recipe = list(anchors)

    # 6. Action gate evaluation & optional validated recipe synthesis
    gates: dict[str, Any] = {}
    for h in selected_final:
        gate = evaluate_action_gate(microkernels[h], requested_capabilities=list(direct_cap_weights), prompt_text=query)
        gates[h] = gate.to_dict()

    recipe: dict[str, Any] | None = None
    recipe_valid = False
    if config.emit_recipe and ordered_for_recipe:
        recipe = synthesize_recipe(ordered_for_recipe, g, description=f"Synthesized plan for: {query[:120]}")
        if recipe is not None:
            try:
                validate_recipe(recipe, cat)
                recipe_valid = True
            except ComposeFailure:
                recipe_valid = False

    # Noisy-input interpretation opinion: grounded capability/harness tokens vs unrecognized tokens
    grounded_toks: set[str] = set()
    for cid, aliases in matched_aliases.items():
        grounded_toks.update(cid.split("_"))
        for al in aliases:
            grounded_toks.update(_tokenize(al))
    for h in selected_final:
        grounded_toks.update(matched_terms_by_h.get(h, set()))
    r_interp = float(len(pos_toks & grounded_toks)) + float(len(direct_cap_weights))
    s_interp = float(len(boundary_hits)) + float(len(pos_toks - grounded_toks)) * 0.5
    interp_op = from_evidence(r_interp, s_interp, a=0.5, W=2.0, claim_type="query_interpretation")
    interp_gate = gate_opinion(interp_op, b_min=0.50, u_max=0.45, p_max=0.30)

    # Conjoin per-harness opinions along selected DAG path for end-to-end reliability interval
    h_ops_map = mem_result.get("harness_opinions") or {}
    step_opinions = []
    matches = []
    for h in selected_final:
        if h in h_ops_map:
            raw_ho = h_ops_map[h]
            step_op = from_evidence(float(raw_ho.get("r") or 0.0), float(raw_ho.get("s") or 0.0), a=0.5, W=2.0, claim_type="harness_step")
        else:
            # Grounded capability match without historical snap episode starts with weak prior support
            r_step = min(3.0, 0.5 * len(matched_caps_by_h.get(h, [])) + 0.5)
            s_step = 2.0 if gates[h]["is_blocked"] else 0.0
            step_op = from_evidence(r_step, s_step, a=0.5, W=2.0, claim_type="harness_step")
        step_opinions.append(step_op)
        step_op_d = step_op.to_dict()
        matches.append({
            "harness": h,
            "score": round(final_scores[h], 4),
            "matched_capabilities": matched_caps_by_h.get(h, []),
            "matched_terms": sorted(matched_terms_by_h.get(h, set())),
            "is_bridge": h in bridges,
            "gate_blocked": gates[h]["is_blocked"],
            "cli": h_map[h]["cli"],
            "opinion": step_op_d,
            "confidence_interval": step_op_d["interval"],
        })

    path_op = conjoin(step_opinions, claim_type="dag_path")
    path_op_d = path_op.to_dict()
    path_gate = gate_opinion(path_op, b_min=0.35, u_max=0.65, p_max=0.25)

    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "schema": DECISION_SCHEMA,
        "strategy": config.strategy,
        "query": query,
        "selected_harnesses": selected_final,
        "bridge_harnesses": bridges,
        "pruned_harnesses": pruned,
        "matches": matches,
        "snap_chain": snap_chain,
        "recipe": recipe,
        "recipe_valid": recipe_valid,
        "interpretation_opinion": interp_op.to_dict(),
        "interpretation_gate": interp_gate,
        "confirm_interpretation": interp_gate["decision"] != "ALLOW",
        "path_opinion": path_op_d,
        "confidence_interval": path_op_d["interval"],
        "path_gate": path_gate,
        "metrics": {
            "context_chars_read": chars_read,
            "estimated_tokens": chars_read // 4,
            "latency_ms": elapsed,
            "trace_complete": True,
        },
        "trace": {
            "grounded_capabilities": direct_cap_weights,
            "taxonomy_hops": taxonomy_hops[:20],
            "delegated_boosts": delegated_boosts,
            "memory_matches": mem_result["matched_episodes"],
            "gates": gates,
            "strict_reachability": config.strict_reachability,
        },
    }


def decide_landscape(
    workspace_root: str | Path,
    query: str,
    *,
    config: DecisionConfig | None = None,
    graph: dict[str, Any] | None = None,
    memory: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Run one of ``md_grep``, ``md_bm25``, ``onto_graph_decision``, or ``onto_graph_memory``."""
    cfg = config or DecisionConfig()
    if not str(query or "").strip() or not _tokenize(query):
        raise ComposeFailure("selection", "Decision query must contain at least one meaningful search token", operation="decide_landscape")

    root = Path(workspace_root).resolve()
    if cfg.strategy == "md_grep":
        return _run_md_grep(root, query, top_k=cfg.top_k)
    if cfg.strategy == "md_bm25":
        return _run_md_bm25(root, query, top_k=cfg.top_k)
    if cfg.strategy == "onto_graph_decision":
        eff_cfg = DecisionConfig(
            strategy="onto_graph_decision",
            top_k=cfg.top_k,
            use_taxonomy=cfg.use_taxonomy,
            use_inhibitory=cfg.use_inhibitory,
            use_memory=False,
            strict_reachability=cfg.strict_reachability,
            half_life_days=cfg.half_life_days,
            emit_recipe=cfg.emit_recipe,
        )
        return _run_onto_graph(root, query, config=eff_cfg, graph=graph, memory=memory, catalog=catalog, now_utc=now_utc)
    if cfg.strategy == "onto_graph_memory":
        return _run_onto_graph(root, query, config=cfg, graph=graph, memory=memory, catalog=catalog, now_utc=now_utc)
    raise ComposeFailure("selection", f"Unknown strategy {cfg.strategy!r}", operation="decide_landscape")


def compare_strategies_on_query(
    workspace_root: str | Path,
    query: str,
    *,
    top_k: int = 4,
    emit_recipe: bool = True,
) -> dict[str, Any]:
    """Run all 4 strategies side-by-side on any ad-hoc query for live hypothesis testing."""
    root = Path(workspace_root).resolve()
    g = _load_or_compile_graph(root)
    mem = load_snap_memory(root / "cards" / "snap_memory.json")
    cat = build_catalog(root)
    results = {
        strat: decide_landscape(
            root,
            query,
            config=DecisionConfig(strategy=strat, top_k=top_k, emit_recipe=emit_recipe),
            graph=g,
            memory=mem,
            catalog=cat,
        )
        for strat in ("md_grep", "md_bm25", "onto_graph_decision", "onto_graph_memory")
    }
    return {
        "schema": "compose_core.experiment/1",
        "query": query,
        "comparison": {
            s: {
                "selected_harnesses": r["selected_harnesses"],
                "bridge_harnesses": r["bridge_harnesses"],
                "pruned_harnesses": r["pruned_harnesses"],
                "estimated_tokens": r["metrics"]["estimated_tokens"],
                "latency_ms": r["metrics"]["latency_ms"],
                "recipe_valid": r.get("recipe_valid", False),
            }
            for s, r in results.items()
        },
        "full_results": results,
    }
