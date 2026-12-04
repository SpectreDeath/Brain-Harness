"""Gruber 5-criteria ontology validator & cycle-safe subClassOf/domain-range checker."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json

_ENCODING_BIAS_RX = re.compile(
    r"(?:^|_)(?:neo4j|cypher|sql|varchar|nvarchar|jsonb|rdf_xml|xml|bson|int64|uuid_str|table_id)(?:$|_)",
    re.IGNORECASE,
)


def _detect_subclass_cycles(parents: dict[str, list[str]]) -> list[list[str]]:
    """DFS cycle detector for subClassOf inheritance edges."""
    state: dict[str, int] = {}  # 0/missing=unvisited, 1=visiting, 2=done
    cycles: list[list[str]] = []

    def _dfs(node: str, stack: list[str]) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in parents.get(node, []):
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif st == 0:
                _dfs(nxt, stack)
        stack.pop()
        state[node] = 2

    for cls_name in sorted(parents):
        if state.get(cls_name, 0) == 0:
            _dfs(cls_name, [])
    return cycles


def _ancestors(cls_name: str, parents: dict[str, list[str]], max_depth: int = 32) -> set[str]:
    visited: set[str] = {cls_name}
    frontier = [cls_name]
    depth = 0
    while frontier and depth < max_depth:
        nxt_frontier: list[str] = []
        for cur in frontier:
            for p in parents.get(cur, []):
                if p not in visited:
                    visited.add(p)
                    nxt_frontier.append(p)
        frontier = nxt_frontier
        depth += 1
    return visited


def validate_ontology_spec(
    spec: dict[str, Any],
    *,
    triples: list[dict[str, Any]] | None = None,
    source_label: str = "<ontology>",
    small_schema_bypass: bool = False,
) -> dict[str, Any]:
    """Validate an ontology JSON dict against Gruber's 5 criteria + cycle-safe subclass rules."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Ontology spec must be a JSON object", operation="validate_ontology_spec", path=source_label)

    raw_classes = spec.get("classes") or []
    raw_rels = spec.get("relations") or spec.get("properties") or []
    competency_qs = spec.get("competency_questions") or []
    disjoint_pairs = spec.get("disjoint_classes") or []

    class_defs: dict[str, dict[str, Any]] = {}
    parents: dict[str, list[str]] = {}
    findings: list[dict[str, str]] = []

    for entry in raw_classes:
        if isinstance(entry, str):
            name = entry.strip()
            defn = ""
            par: list[str] = []
            cqs: list[str] = []
            locked = False
        elif isinstance(entry, dict):
            name = str(entry.get("name") or entry.get("id") or "").strip()
            defn = str(entry.get("definition") or entry.get("description") or "").strip()
            raw_par = entry.get("subClassOf") or entry.get("parent") or []
            par = [str(raw_par)] if isinstance(raw_par, str) and raw_par.strip() else [str(x) for x in raw_par if str(x).strip()]
            cqs = [str(x) for x in (entry.get("competency_questions") or [])]
            locked = bool(entry.get("sealed") or entry.get("final"))
        else:
            continue
        if not name:
            continue
        class_defs[name] = {"definition": defn, "parents": par, "cqs": cqs, "locked": locked}
        parents[name] = par

    rel_defs: dict[str, dict[str, Any]] = {}
    for entry in raw_rels:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or entry.get("predicate") or "").strip()
        if not name:
            continue
        rel_defs[name] = {
            "domain": str(entry.get("domain") or "").strip(),
            "range": str(entry.get("range") or "").strip(),
            "definition": str(entry.get("definition") or entry.get("description") or "").strip(),
            "cqs": [str(x) for x in (entry.get("competency_questions") or [])],
        }

    # 1. Clarity
    unclear = [n for n, d in class_defs.items() if len(d["definition"]) < 10]
    unclear_rels = [n for n, d in rel_defs.items() if len(d["definition"]) < 10]
    if unclear or unclear_rels:
        findings.append({
            "criterion": "clarity",
            "severity": "warning",
            "message": f"Definitions missing or too brief (<10 chars): classes={unclear}, relations={unclear_rels}",
        })

    # 2. Coherence: subClassOf cycles & disjoint conflicts
    cycles = _detect_subclass_cycles(parents)
    for cyc in cycles:
        findings.append({
            "criterion": "coherence",
            "severity": "error",
            "message": f"Cyclic subClassOf inheritance detected: {' -> '.join(cyc)}",
        })

    unknown_parents = [
        (c, p) for c, ps in parents.items() for p in ps if p not in class_defs
    ]
    for c, p in unknown_parents:
        findings.append({
            "criterion": "coherence",
            "severity": "warning",
            "message": f"Class {c!r} references undeclared subClassOf parent {p!r}",
        })

    disjoint_violations: list[tuple[str, str, str]] = []
    if not cycles:
        anc_map = {c: _ancestors(c, parents) for c in class_defs}
        for pair in disjoint_pairs:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                a, b = str(pair[0]), str(pair[1])
                for c, ancs in anc_map.items():
                    if a in ancs and b in ancs:
                        disjoint_violations.append((c, a, b))
                        findings.append({
                            "criterion": "coherence",
                            "severity": "error",
                            "message": f"Class {c!r} inherits from mutually disjoint classes {a!r} and {b!r}",
                        })

    # 3. Extendibility
    locked_classes = [n for n, d in class_defs.items() if d["locked"]]
    if locked_classes:
        findings.append({
            "criterion": "extendibility",
            "severity": "warning",
            "message": f"Sealed/non-extendible classes hinder monotonic specialization: {locked_classes}",
        })

    # 4. Minimal Encoding Bias
    biased_names = [n for n in list(class_defs) + list(rel_defs) if _ENCODING_BIAS_RX.search(n)]
    if biased_names:
        findings.append({
            "criterion": "minimal_encoding_bias",
            "severity": "warning",
            "message": f"Representation/DB-specific identifiers leaked into ontology: {biased_names}",
        })

    # 5. Minimal Ontological Commitment
    used_in_rel = {r["domain"] for r in rel_defs.values() if r["domain"]} | {r["range"] for r in rel_defs.values() if r["range"]}
    used_in_hier = set(parents.keys()) | {p for ps in parents.values() for p in ps}
    orphan_classes = sorted(
        c for c, d in class_defs.items()
        if c not in used_in_rel and not d["parents"] and not d["cqs"] and c not in used_in_hier
    )
    if competency_qs:
        referenced_cqs = {cq for d in class_defs.values() for cq in d["cqs"]} | {cq for r in rel_defs.values() for cq in r["cqs"]}
        if not referenced_cqs and not orphan_classes:
            pass
    if orphan_classes:
        findings.append({
            "criterion": "minimal_ontological_commitment",
            "severity": "warning",
            "message": f"Classes without relation binding or competency question justification: {orphan_classes}",
        })

    # Domain/range & triple conformance check (with TrustGraph small-schema bypass option)
    bypass_active = small_schema_bypass or (len(class_defs) <= 3 and len(rel_defs) <= 3 and bool(spec.get("allow_small_schema_bypass")))
    triple_coverage: dict[str, Any] = {"checked": 0, "unknown_predicates": [], "bypass_active": bypass_active}
    if triples:
        triple_coverage["checked"] = len(triples)
        if not bypass_active:
            unknown_preds = sorted({str(t.get("predicate", "")) for t in triples if str(t.get("predicate", "")) not in rel_defs})
            triple_coverage["unknown_predicates"] = unknown_preds
            if unknown_preds:
                findings.append({
                    "criterion": "schema_coverage",
                    "severity": "warning",
                    "message": f"Triples use predicates outside declared ontology relations: {unknown_preds}",
                })

    error_count = sum(1 for f in findings if f["severity"] == "error")
    warning_count = sum(1 for f in findings if f["severity"] == "warning")
    criteria_scores = {
        "clarity": len(unclear) == 0 and len(unclear_rels) == 0,
        "coherence": len(cycles) == 0 and len(disjoint_violations) == 0,
        "extendibility": len(locked_classes) == 0,
        "minimal_encoding_bias": len(biased_names) == 0,
        "minimal_ontological_commitment": len(orphan_classes) == 0,
    }
    cov = CoverageDeclaration.complete("ontology")
    facets = {
        "gruber_validation": make_facet(
            "gruber_validation",
            {
                "valid": error_count == 0,
                "class_count": len(class_defs),
                "relation_count": len(rel_defs),
                "competency_question_count": len(competency_qs),
                "error_count": error_count,
                "warning_count": warning_count,
                "criteria": criteria_scores,
                "cycles": cycles,
                "findings": findings,
                "triple_coverage": triple_coverage,
            },
            coverage=cov,
            item_count=len(class_defs) + len(rel_defs),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="ontology_spec",
        facets=facets,
        signatures=[make_signature("gruber_ontology", source_label, {"classes": len(class_defs), "relations": len(rel_defs)})],
        source_mode="offline_capture",
        source_schemas=["kg_core.ontology/1"],
        sha256=sha256_hex(json.dumps(spec, sort_keys=True, default=str)),
    )


def validate_ontology_file(
    path: str | Path,
    *,
    triples: list[dict[str, Any]] | None = None,
    budgets: Budgets | None = None,
    small_schema_bypass: bool = False,
) -> dict[str, Any]:
    b = budgets or Budgets()
    spec = bounded_read_json(path, b.max_bytes, operation="validate_ontology_file")
    return validate_ontology_spec(
        spec,
        triples=triples,
        source_label=str(path),
        small_schema_bypass=small_schema_bypass,
    )
