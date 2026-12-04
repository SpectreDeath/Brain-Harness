"""Recursive SQL CTE static termination verifier & bounded stdlib SQLite runner."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text

_WITH_RECURSIVE_RX = re.compile(r"\bWITH\s+RECURSIVE\b", re.IGNORECASE)
_UNION_RX = re.compile(r"\bUNION(?:\s+ALL)?\b", re.IGNORECASE)
_DEPTH_GUARD_RX = re.compile(r"\bdepth\s*(?:<|<=)\s*\d+|\blevel\s*(?:<|<=)\s*\d+|\bLIMIT\s+\d+", re.IGNORECASE)
_CYCLE_GUARD_RX = re.compile(
    r"(?:NOT\s+(?:\w+\.)?\w+\s*=\s*ANY\s*\(|position\s*\(|instr\s*\(|NOT\s+INSTR\s*\(|LOCATE\s*\(|ARRAY\[|path\s+NOT\s+LIKE)",
    re.IGNORECASE,
)


def analyze_recursive_sql_cte(sql_text: str, *, source_label: str = "<sql_cte>") -> dict[str, Any]:
    """Static verification of recursive SQL CTE anchor/recursive split, cycle guard, and depth bound."""
    clean = sql_text.strip()
    diagnostics: list[dict[str, str]] = []

    if not clean:
        diagnostics.append({"rule_id": "SQL000", "severity": "ERROR", "message": "SQL CTE text is empty."})
    else:
        has_with_rec = bool(_WITH_RECURSIVE_RX.search(clean))
        has_union = bool(_UNION_RX.search(clean))
        has_depth = bool(_DEPTH_GUARD_RX.search(clean))
        has_cycle = bool(_CYCLE_GUARD_RX.search(clean))

        if not has_with_rec:
            diagnostics.append({"rule_id": "SQL001", "severity": "WARNING", "message": "Query does not declare WITH RECURSIVE."})
        if has_with_rec and not has_union:
            diagnostics.append({"rule_id": "SQL002", "severity": "ERROR", "message": "WITH RECURSIVE CTE missing UNION / UNION ALL between base and recursive terms."})
        if has_with_rec and not has_depth:
            diagnostics.append({"rule_id": "SQL003", "severity": "ERROR", "message": "Recursive CTE lacks explicit depth/level ceiling (e.g., depth < 8)."})
        if has_with_rec and not has_cycle:
            diagnostics.append({"rule_id": "SQL004", "severity": "ERROR", "message": "Recursive CTE lacks explicit cycle-prevention path guard (e.g., instr(path, ...) = 0 or NOT id = ANY(path))."})

    errors = sum(1 for d in diagnostics if d["severity"] == "ERROR")
    warnings = sum(1 for d in diagnostics if d["severity"] == "WARNING")
    facets = {
        "sql_cte_static_audit": make_facet(
            "sql_cte_static_audit",
            {
                "termination_safe": errors == 0,
                "error_count": errors,
                "warning_count": warnings,
                "diagnostics": diagnostics,
            },
            coverage=CoverageDeclaration.complete("sql_cte"),
            item_count=len(diagnostics),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="sql_cte_audit",
        facets=facets,
        signatures=[make_signature("sql_cte", "safe" if errors == 0 else "unsafe", {"errors": errors})],
        source_mode="offline_capture",
        source_schemas=["kg_core.sql_cte/1"],
        sha256=sha256_hex(clean),
    )


def verify_hierarchy_in_sqlite(
    triples: list[dict[str, Any]],
    *,
    root_node: str | None = None,
    max_depth: int = 6,
    max_rows: int = 500,
    source_label: str = "<sqlite_memory>",
) -> dict[str, Any]:
    """Execute a bounded, cycle-guarded recursive CTE over graph edges in stdlib sqlite3 :memory:."""
    if max_depth < 1 or max_depth > 32:
        raise TargetFailure("selection", f"max_depth must be in [1, 32], got {max_depth}", operation="verify_hierarchy_in_sqlite")

    edges = [(str(t["subject"]), str(t["predicate"]), str(t["object"])) for t in triples if t.get("subject") and t.get("object")]
    if not edges:
        facets = {
            "sql_cte_execution": make_facet(
                "sql_cte_execution",
                {"row_count": 0, "max_depth_observed": 0, "cycles_blocked": 0, "paths": []},
                coverage=CoverageDeclaration.complete("sql_cte"),
                item_count=0,
            )
        }
        return make_envelope(
            target_path=source_label,
            detected_kind="sql_cte_execution",
            facets=facets,
            source_mode="in_memory_db",
            source_schemas=["kg_core.sql_cte_run/1"],
        )

    roots = [root_node] if root_node else sorted({s for s, _, _ in edges} - {o for _, _, o in edges})
    if not roots:
        roots = [edges[0][0]]

    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE kg_edges (src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL)")
        conn.executemany("INSERT INTO kg_edges (src, rel, dst) VALUES (?, ?, ?)", edges)
        conn.execute("CREATE INDEX idx_kg_edges_src ON kg_edges(src)")

        cte_sql = """
        WITH RECURSIVE walk(root, node, rel, depth, path, is_cycle) AS (
            SELECT
                e.src AS root,
                e.dst AS node,
                e.rel AS rel,
                1 AS depth,
                '|' || e.src || '|' || e.dst || '|' AS path,
                CASE WHEN e.src = e.dst THEN 1 ELSE 0 END AS is_cycle
            FROM kg_edges e
            WHERE e.src = ?
            UNION ALL
            SELECT
                w.root,
                e.dst,
                e.rel,
                w.depth + 1,
                w.path || e.dst || '|',
                CASE WHEN instr(w.path, '|' || e.dst || '|') > 0 THEN 1 ELSE 0 END
            FROM walk w
            JOIN kg_edges e ON e.src = w.node
            WHERE w.is_cycle = 0 AND w.depth < ?
        )
        SELECT root, node, rel, depth, path, is_cycle
        FROM walk
        LIMIT ?
        """
        paths: list[dict[str, Any]] = []
        cycles_blocked = 0
        max_depth_seen = 0
        truncated = False

        for r in roots[:20]:
            cur = conn.execute(cte_sql, (r, max_depth, max_rows + 1))
            rows = cur.fetchall()
            if len(rows) > max_rows:
                truncated = True
                rows = rows[:max_rows]
            for root_v, node_v, rel_v, depth_v, path_v, is_cyc in rows:
                max_depth_seen = max(max_depth_seen, int(depth_v))
                if is_cyc:
                    cycles_blocked += 1
                else:
                    paths.append({
                        "root": root_v,
                        "node": node_v,
                        "rel": rel_v,
                        "depth": int(depth_v),
                        "path": path_v,
                    })
                if len(paths) >= max_rows:
                    truncated = True
                    break
            if len(paths) >= max_rows:
                break
    finally:
        conn.close()

    cov = CoverageDeclaration.partial(scope="sql_cte") if truncated else CoverageDeclaration.complete("sql_cte")
    facets = {
        "sql_cte_execution": make_facet(
            "sql_cte_execution",
            {
                "roots_evaluated": roots[:20],
                "max_depth_limit": max_depth,
                "max_depth_observed": max_depth_seen,
                "row_count": len(paths),
                "cycles_blocked": cycles_blocked,
                "paths": paths,
            },
            coverage=cov,
            item_count=len(paths),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="sql_cte_execution",
        facets=facets,
        signatures=[make_signature("sqlite_recursive_cte", "bounded_terminated", {"cycles_blocked": cycles_blocked})],
        source_mode="in_memory_db",
        source_schemas=["kg_core.sql_cte_run/1"],
        sha256=sha256_hex(json.dumps(edges, sort_keys=True)),
    )


def analyze_sql_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation="analyze_sql_file")
    return analyze_recursive_sql_cte(text, source_label=str(path))
