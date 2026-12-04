"""SHACL-AF subject-IRI policy filter & dual named-graph PROV-O explainability tracer."""

from __future__ import annotations

import json
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import utc_now_iso


def filter_triples_shacl_af(
    triples: list[dict[str, Any]],
    policies: list[dict[str, Any]],
    *,
    subject_attributes: dict[str, dict[str, Any]] | None = None,
    open_mode: bool = True,
    max_cache_entries: int = 1024,
    source_label: str = "<shacl_af>",
) -> dict[str, Any]:
    """Filter triples via SHACL-AF subject/predicate rules with bounded cache and open/strict fallback."""
    attrs = subject_attributes or {}
    node_cache: dict[str, bool] = {}
    cache_hits = 0

    deny_prefixes = tuple(str(p["prefix"]) for p in policies if p.get("effect") == "deny" and p.get("prefix"))
    allow_prefixes = tuple(str(p["prefix"]) for p in policies if p.get("effect") == "allow" and p.get("prefix"))
    deny_predicates = {str(p["predicate"]) for p in policies if p.get("effect") == "deny" and p.get("predicate")}
    block_inferred = any(bool(p.get("block_inferred")) for p in policies)
    required_attr = next((p.get("require_attr") for p in policies if p.get("require_attr")), None)

    allowed_triples: list[dict[str, Any]] = []
    blocked_triples: list[dict[str, Any]] = []

    def _subject_allowed(subj: str) -> tuple[bool, str | None]:
        nonlocal cache_hits
        if subj in node_cache:
            cache_hits += 1
            return node_cache[subj], (None if node_cache[subj] else "cached_subject_deny")
        decision = True
        reason: str | None = None
        if any(subj.startswith(pref) for pref in deny_prefixes):
            decision, reason = False, "subject_prefix_denied"
        elif allow_prefixes and not any(subj.startswith(pref) for pref in allow_prefixes):
            if not open_mode:
                decision, reason = False, "subject_not_in_allowlist_strict"
        elif required_attr:
            s_attrs = attrs.get(subj) or {}
            if not s_attrs.get(required_attr):
                if not open_mode or subj in attrs:
                    decision, reason = False, f"missing_required_attr:{required_attr}"
        if len(node_cache) < max_cache_entries:
            node_cache[subj] = decision
        return decision, reason

    for t in triples:
        subj = str(t["subject"])
        pred = str(t["predicate"])
        if block_inferred and t.get("inferred"):
            blocked_triples.append({**t, "block_reason": "inferred_blocked_by_policy"})
            continue
        if pred in deny_predicates:
            blocked_triples.append({**t, "block_reason": f"predicate_denied:{pred}"})
            continue
        ok, reason = _subject_allowed(subj)
        if not ok:
            blocked_triples.append({**t, "block_reason": reason or "policy_denied"})
            continue
        allowed_triples.append(t)

    facets = {
        "shacl_af_filter": make_facet(
            "shacl_af_filter",
            {
                "open_mode": open_mode,
                "input_count": len(triples),
                "allowed_count": len(allowed_triples),
                "blocked_count": len(blocked_triples),
                "cache_entries": len(node_cache),
                "cache_hits": cache_hits,
                "allowed_triples": allowed_triples,
                "blocked_triples": blocked_triples,
            },
            coverage=CoverageDeclaration.complete("shacl"),
            item_count=len(triples),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="shacl_af_policy",
        facets=facets,
        signatures=[make_signature("shacl_af", "filtered", {"allowed": len(allowed_triples), "blocked": len(blocked_triples)})],
        source_mode="formal_reasoning",
        sha256=sha256_hex(json.dumps({"triples": triples, "policies": policies}, sort_keys=True)),
    )


def build_provo_named_graphs(
    triples: list[dict[str, Any]],
    *,
    question_id: str = "Q-001",
    query_text: str = "ontology_query",
    agent_id: str = "urn:agent:ontology-spider",
    source_label: str = "<provo_trace>",
) -> dict[str, Any]:
    """Emit dual named-graph PROV-O trace separating observed facts from derived inferences."""
    observed_graph = "urn:graph:observed"
    inferred_graph = "urn:graph:inferred"
    activity_id = f"urn:activity:{question_id}"
    ts = utc_now_iso()

    observed_records: list[dict[str, Any]] = []
    inferred_records: list[dict[str, Any]] = []
    prov_edges: list[dict[str, str]] = [
        {"subject": activity_id, "predicate": "prov:wasAssociatedWith", "object": agent_id, "graph": observed_graph},
        {"subject": activity_id, "predicate": "prov:startedAtTime", "object": ts, "graph": observed_graph},
    ]

    for idx, t in enumerate(triples, 1):
        ent_id = f"urn:claim:{question_id}:{idx:04d}"
        prov_src = str(t.get("provenance") or "ev:unknown")
        if t.get("inferred"):
            inferred_records.append({**t, "claim_uri": ent_id, "named_graph": inferred_graph})
            prov_edges.append({"subject": ent_id, "predicate": "prov:wasGeneratedBy", "object": activity_id, "graph": inferred_graph})
            prov_edges.append({"subject": ent_id, "predicate": "prov:wasDerivedFrom", "object": prov_src, "graph": inferred_graph})
        else:
            observed_records.append({**t, "claim_uri": ent_id, "named_graph": observed_graph})
            prov_edges.append({"subject": ent_id, "predicate": "prov:wasDerivedFrom", "object": prov_src, "graph": observed_graph})

    facets = {
        "provo_named_graphs": make_facet(
            "provo_named_graphs",
            {
                "question_id": question_id,
                "query_text": query_text,
                "activity_uri": activity_id,
                "observed_graph": observed_graph,
                "inferred_graph": inferred_graph,
                "observed_count": len(observed_records),
                "inferred_count": len(inferred_records),
                "prov_edge_count": len(prov_edges),
                "prov_edges": prov_edges,
            },
            coverage=CoverageDeclaration.complete("provo"),
            item_count=len(triples),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="provo_trace",
        facets=facets,
        signatures=[make_signature("prov_o", question_id, {"observed": len(observed_records), "inferred": len(inferred_records)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(prov_edges, sort_keys=True)),
    )
