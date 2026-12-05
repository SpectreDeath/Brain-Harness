"""Declarative Garf / BigQuery SQL reporting DAG verifier (static SQL analysis, zero DB calls)."""

from __future__ import annotations

from collections import defaultdict, deque
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure

_TARGET_TABLE_RE = re.compile(r"(?:CREATE\s+(?:OR\s+REPLACE\s+)?TABLE|CREATE\s+(?:OR\s+REPLACE\s+)?VIEW|INSERT\s+INTO)\s+`?([A-Za-z0-9_.-]+)`?", re.IGNORECASE)
_SOURCE_TABLE_RE = re.compile(r"(?:FROM|JOIN)\s+`?([A-Za-z0-9_.-]+)`?", re.IGNORECASE)
_DESTRUCTIVE_RE = re.compile(r"\b(DROP\s+TABLE|TRUNCATE\s+TABLE)\b", re.IGNORECASE)


def verify_sql_dag(
    queries: list[dict[str, Any]],
    *,
    budgets: Budgets | None = None,
    source_label: str = "lake:sql_dag",
) -> dict[str, Any]:
    """Extract table lineage from declarative SQL steps, verify acyclicity, and detect destructive DDL."""
    b = budgets or Budgets()
    if not isinstance(queries, list) or not queries:
        raise TargetFailure("selection", "SQL DAG requires a non-empty list of query items", operation="verify_sql_dag")

    omitted = max(0, len(queries) - b.max_queries)
    scanned = queries[: b.max_queries]

    nodes: list[str] = []
    seen_nodes: set[str] = set()
    produces: dict[str, str] = {}
    raw_deps: dict[str, list[str]] = {}
    destructive_warnings: list[dict[str, str]] = []

    for item in scanned:
        if not isinstance(item, dict) or not item.get("name") or not isinstance(item.get("sql"), str):
            raise TargetFailure("malformed", "Each SQL step requires 'name' and string 'sql'", operation="verify_sql_dag")
        qname = str(item["name"])
        sql = item["sql"].strip()
        if not sql:
            raise TargetFailure("malformed", f"Empty SQL body in step {qname!r}", operation="verify_sql_dag")
        if _DESTRUCTIVE_RE.search(sql):
            destructive_warnings.append({"step": qname, "warning": "destructive_ddl"})
        seen_nodes.add(qname)
        nodes.append(qname)

        targets = _TARGET_TABLE_RE.findall(sql)
        if targets:
            produces[targets[0].lower()] = qname
        refs = [r.lower() for r in _SOURCE_TABLE_RE.findall(sql)]
        explicit = [str(d) for d in (item.get("depends_on") or [])]
        raw_deps[qname] = refs + explicit

    adj: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {n: 0 for n in seen_nodes}
    edges: list[dict[str, str]] = []
    for qname, refs in raw_deps.items():
        upstream_steps: set[str] = set()
        for ref in refs:
            if ref in seen_nodes and ref != qname:
                upstream_steps.add(ref)
            elif ref in produces and produces[ref] != qname:
                upstream_steps.add(produces[ref])
        for up in sorted(upstream_steps):
            adj[up].append(qname)
            indegree[qname] += 1
            edges.append({"source": up, "target": qname})

    q: deque[str] = deque(sorted(n for n, d in indegree.items() if d == 0))
    topo_order: list[str] = []
    indeg = dict(indegree)
    while q:
        u = q.popleft()
        topo_order.append(u)
        for v in sorted(adj[u]):
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    has_cycle = len(topo_order) != len(seen_nodes)
    compliant = not has_cycle and not destructive_warnings

    data = {
        "step_count": len(scanned),
        "edge_count": len(edges),
        "produced_tables": sorted(produces.keys()),
        "topological_order": topo_order if not has_cycle else [],
        "has_cycle": has_cycle,
        "destructive_warnings": destructive_warnings,
        "compliant": compliant,
    }
    cov = CoverageDeclaration(scope="sql_dag", status="partial" if omitted else "complete", truncated=bool(omitted), omitted_count=omitted)
    sigs = [make_signature("sql_dag", f"steps={len(scanned)}", {"has_cycle": has_cycle, "compliant": compliant})]
    return make_envelope(
        target_path=source_label,
        detected_kind="sql_dag_verification",
        facets={"sql_dag": make_facet("sql_dag", data, coverage=cov, item_count=len(scanned))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{len(scanned)}:{len(edges)}:{has_cycle}"),
    )
