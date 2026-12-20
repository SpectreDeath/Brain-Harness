"""Bi-temporal episodic snap memory with Ebbinghaus retention decay and RRF priors (pure stdlib).

Records verified ``compb:<sha256>`` recipe executions (or explicit outcomes) in ``cards/snap_memory.json``
so repeated or ambiguous workflows prefer historically verified snap paths without ever overriding
port contracts or ``OUT_OF_SCOPE_FOR`` boundaries.
"""

from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any, Sequence

from .io_guard import (
    Budgets,
    ComposeFailure,
    atomic_write_json,
    bounded_read_json,
    canonical_json,
    parse_iso_utc as _parse_iso_utc,
    sha256_hex,
    tokenize_term_set,
    utc_now_iso,
)
from .opinions import from_evidence, gate_opinion

SNAP_MEMORY_SCHEMA = "compose_core.snap_memory/1"
_REAL_RECEIPT_RE = re.compile(r"^compb:[0-9a-f]{64}$")


def _tokens(text: str) -> set[str]:
    return tokenize_term_set(text)


def ebbinghaus_retention(age_days: float, *, stability_days: float = 14.0) -> float:
    """Compute exponential Ebbinghaus retention weight in ``(0, 1]``."""
    safe_age = max(0.0, age_days)
    safe_stab = max(0.5, stability_days)
    return round(math.exp(-safe_age / safe_stab), 6)


def load_snap_memory(memory_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load and schema-validate ``cards/snap_memory.json`` (returning empty memory if missing)."""
    b = budgets or Budgets()
    p = Path(memory_path)
    if not p.is_file():
        return {"schema": SNAP_MEMORY_SCHEMA, "episode_count": 0, "episodes": []}
    data = bounded_read_json(p, b.max_bytes, operation="load_snap_memory")
    if not isinstance(data, dict) or data.get("schema") != SNAP_MEMORY_SCHEMA:
        raise ComposeFailure("malformed", f"Invalid snap memory schema in {p}", operation="load_snap_memory", path=p)
    episodes = data.get("episodes")
    if not isinstance(episodes, list):
        raise ComposeFailure("malformed", f"snap_memory 'episodes' must be a list in {p}", operation="load_snap_memory", path=p)
    return data


def save_snap_memory(memory_path: str | Path, memory_doc: dict[str, Any]) -> None:
    atomic_write_json(memory_path, memory_doc)


def record_episode(
    memory_path: str | Path,
    *,
    query: str,
    harness_chain: Sequence[str],
    ports_used: Sequence[str] = (),
    tags: Sequence[str] = (),
    outcome: str = "ok",
    receipt_id: str | None = None,
    recipe_id: str | None = None,
    recipe_sha256: str | None = None,
    latency_ms: float = 0.0,
    timestamp_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Append an episodic snap-execution record and update stability metrics."""
    if not harness_chain:
        raise ComposeFailure("selection", "Episode requires non-empty harness_chain", operation="record_episode")
    if outcome not in {"ok", "fail"}:
        raise ComposeFailure("selection", f"Episode outcome must be 'ok' or 'fail', got {outcome!r}", operation="record_episode")

    mem = load_snap_memory(memory_path, budgets=budgets)
    now_iso = timestamp_utc or utc_now_iso()
    chain = [str(h) for h in harness_chain]
    body = {
        "query": query.strip(),
        "harness_chain": chain,
        "ports_used": [str(p) for p in ports_used],
        "tags": sorted({str(t).lower() for t in tags if str(t).strip()}),
        "outcome": outcome,
        "receipt_id": str(receipt_id) if receipt_id is not None else None,
        "recipe_id": str(recipe_id) if recipe_id is not None else None,
        "recipe_sha256": str(recipe_sha256) if recipe_sha256 is not None else None,
        "verified": bool(receipt_id is not None and _REAL_RECEIPT_RE.fullmatch(str(receipt_id))),
        "latency_ms": round(float(latency_ms), 2),
        "observed_at_utc": now_iso,
        "valid_at_utc": now_iso,
    }
    ep_id = "ep:" + sha256_hex(canonical_json(body))[:16]
    episodes = list(mem.get("episodes") or [])
    episodes.append({"episode_id": ep_id, **body})
    updated = {
        "schema": SNAP_MEMORY_SCHEMA,
        "episode_count": len(episodes),
        "updated_at_utc": now_iso,
        "episodes": episodes,
    }
    save_snap_memory(memory_path, updated)
    return updated


def score_chain_memory(
    memory_doc: dict[str, Any],
    query: str,
    candidate_harnesses: Sequence[str],
    *,
    half_life_days: float = 14.0,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Compute bi-temporal Ebbinghaus retention + RRF bonus for a candidate harness chain."""
    q_toks = _tokens(query)
    if not q_toks:
        return {"memory_score": 0.0, "matched_episodes": [], "chain_prior": {}}

    now_dt = _parse_iso_utc(now_utc)
    cand_set = set(candidate_harnesses)
    cand_tuple = tuple(candidate_harnesses)

    scored_eps: list[tuple[float, dict[str, Any]]] = []
    chain_priors: dict[str, float] = {}
    chain_counts: dict[str, list[float]] = {}

    for ep in memory_doc.get("episodes") or []:
        if not ep.get("verified") or str(ep.get("episode_id") or "").startswith("seed_"):
            continue
        ep_toks = _tokens(str(ep.get("query") or "")) | set(str(t).lower() for t in (ep.get("tags") or []))
        overlap = len(q_toks & ep_toks)
        if overlap == 0:
            continue
        jaccard = overlap / max(1, len(q_toks | ep_toks))
        ep_chain = tuple(str(h) for h in (ep.get("harness_chain") or []))
        try:
            obs_dt = _parse_iso_utc(str(ep.get("observed_at_utc") or ""))
            age_days = max(0.0, (now_dt - obs_dt).total_seconds() / 86400.0)
        except ValueError:
            continue
        ret = ebbinghaus_retention(age_days, stability_days=half_life_days)
        is_ok = ep.get("outcome") == "ok"
        polarity = 1.0 if is_ok else -0.85
        raw_w = round(jaccard * ret * polarity, 4)

        if overlap >= 3 and jaccard >= 0.08:
            for h in ep_chain:
                chain_priors[h] = round(chain_priors.get(h, 0.0) + raw_w, 4)
                counts = chain_counts.setdefault(h, [0.0, 0.0])
                weighted_ret = ret * jaccard
                if is_ok:
                    counts[0] += weighted_ret
                else:
                    counts[1] += weighted_ret

        if cand_set & set(ep_chain):
            exact_bonus = 1.5 if cand_tuple == ep_chain else (1.0 if set(ep_chain).issubset(cand_set) else 0.4)
            scored_eps.append((raw_w * exact_bonus, {"episode_id": ep.get("episode_id"), "outcome": ep.get("outcome"), "chain": list(ep_chain), "retention": ret, "weight": round(raw_w * exact_bonus, 4)}))

    scored_eps.sort(key=lambda item: -item[0])
    # RRF combination over top matched episodes
    rrf = 0.0
    for rank, (w, _) in enumerate(scored_eps[:5], start=1):
        rrf += (1.0 / (60.0 + rank)) * (10.0 * w)

    harness_opinions: dict[str, Any] = {}
    cand_r = 0.0
    cand_s = 0.0
    for h, (r_val, s_val) in sorted(chain_counts.items()):
        op = from_evidence(r_val, s_val, a=0.5, W=2.0, claim_type="harness_memory")
        harness_opinions[h] = op.to_dict()
        if h in cand_set:
            cand_r += r_val
            cand_s += s_val

    cand_op = from_evidence(cand_r / max(1, len(cand_set)) if cand_set else 0.0, cand_s / max(1, len(cand_set)) if cand_set else 0.0, a=0.5, W=2.0, claim_type="chain_memory")
    cand_op_dict = cand_op.to_dict()

    return {
        "memory_score": round(rrf, 4),
        "matched_episodes": [meta for _, meta in scored_eps[:5]],
        "chain_prior": chain_priors,
        "chain_opinion": cand_op_dict,
        "chain_gate": gate_opinion(cand_op, b_min=0.45, u_max=0.55, p_max=0.35),
        "harness_opinions": harness_opinions,
    }


def seed_default_snap_memory(memory_path: str | Path, *, now_utc: str = "2026-12-06T00:00:00Z") -> dict[str, Any]:
    """Create a reproducible team-shared snap memory seeded from verified recipes and canonical chains."""
    p = Path(memory_path)
    if p.is_file():
        p.unlink()
    seeds = [
        ("audit kubernetes rbac manifests sarif security forensics knowledge graph", ["harness-cloud-k8s", "harness-security-forensics", "harness-knowledge-graph"], ["sarif/2.1.0", "kg_triples/1"], ["k8s", "rbac", "sarif", "forensics"], "ok", "compb:seed_cloud_sec_kg"),
        ("osint recon exif gps geospatial geojson knowledge graph ontology dialog", ["harness-osint", "harness-geospatial-gis", "harness-knowledge-graph", "harness-ontology-spider"], ["geojson/1", "kg_triples/1"], ["osint", "gis", "geojson", "ontology", "dialog"], "ok", "compb:seed_osint_gis_kg_ont"),
        ("reverse engineering elf binary sarif security forensics knowledge graph", ["harness-reverse-engineering", "harness-security-forensics", "harness-knowledge-graph"], ["sarif/2.1.0", "kg_triples/1"], ["elf", "binary", "sarif", "forensics"], "ok", "compb:seed_re_sec_kg"),
        ("distill documentation lakehouse skill factory repo plugin forge knowledge graph", ["harness-docs-architect", "harness-data-lakehouse", "harness-skill-factory", "harness-repo-distiller", "harness-repo-plugin-forge", "harness-knowledge-graph"], ["kg_triples/1"], ["cluster3", "knowledge", "fabric", "fusion"], "ok", "compb:seed_cluster3_fabric"),
        ("govern temporal memory knowledge vault shacl audit", ["harness-memory-graph", "harness-knowledge-graph", "harness-ontology-spider"], ["kg_triples/1"], ["temporal", "memory", "graph", "ontology", "shacl"], "ok", "compb:seed_mem_kg_ont"),
        # Ambiguity disambiguation priors (e.g., repository audit vs session salvage; formal closure vs fuzzy search)
        ("verify security posture across external github repository before plugin bridge", ["harness-repo-plugin-forge", "harness-kernel-plugin-dev", "harness-security-forensics"], ["kg_triples/1"], ["github", "repository", "security", "plugin", "bridge"], "ok", "compb:seed_repo_sec_bridge"),
        ("audit software architecture and verify docs symbol parity before refactor", ["harness-arch-modernizer", "harness-docs-architect", "harness-knowledge-graph"], ["kg_triples/1"], ["architecture", "docs", "symbols", "refactor", "parity"], "ok", "compb:seed_arch_docs"),
        ("audit osint case indicators and fuse into ontology spider reasoner", ["harness-osint", "harness-knowledge-graph", "harness-ontology-spider"], ["kg_triples/1"], ["osint", "indicators", "fuse", "ontology", "reasoner"], "ok", "compb:seed_osint_kg_ont"),
    ]
    doc: dict[str, Any] = {}
    for q, chain, ports, tags, outcome, rid in seeds:
        doc = record_episode(
            p,
            query=q,
            harness_chain=chain,
            ports_used=ports,
            tags=tags,
            outcome=outcome,
            receipt_id=rid,
            latency_ms=420.0,
            timestamp_utc=now_utc,
        )
    return doc
