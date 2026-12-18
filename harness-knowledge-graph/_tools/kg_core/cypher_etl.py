"""Offline Cypher safety linter & idempotent UNWIND/MERGE batch ETL generator."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text

_UNBOUNDED_VARLEN_RX = re.compile(
    r"-\s*\[\s*(?:\w+)?\s*(?::\s*[\w|]+)?\s*\*(?:0|1)?(?:\.\.)?\s*\]\s*->?",
    re.IGNORECASE,
)
_MERGE_MUTATION_RX = re.compile(
    r"MERGE\s*\([^)]*?(?:timestamp\s*\(\)|datetime\s*\(\)|created_at|updated_at)[^)]*?\)",
    re.IGNORECASE,
)
_MULTI_HOP_DIAMOND_RX = re.compile(
    r"MATCH\s+((?:\([^)]+\)\s*<?-[^()\r\n]+-?>?\s*){3,}\([^)]+\))",
    re.IGNORECASE,
)
_INTERPOLATION_RX = re.compile(r"(?:\{[a-zA-Z_]\w*\}|%s|%d|['\"]\s*\+\s*\w+)")
_RAW_CREATE_ENTITY_RX = re.compile(r"\bCREATE\s+\(\w+\s*:", re.IGNORECASE)
_CARTESIAN_MATCH_RX = re.compile(r"\bMATCH\s+\([^)]+\)\s*,\s*\([^)]+\)", re.IGNORECASE)


def lint_cypher_query(query: str, *, source_label: str = "<cypher>") -> dict[str, Any]:
    """Run static safety & trail-semantics checks on a Cypher query."""
    clean = query.strip()
    diagnostics: list[dict[str, Any]] = []

    if not clean:
        diagnostics.append({
            "rule_id": "CYP000",
            "severity": "ERROR",
            "message": "Cypher query is empty.",
            "remedy": "Provide a parameterized Cypher query.",
        })
    else:
        for idx, line in enumerate(clean.splitlines(), 1):
            if _UNBOUNDED_VARLEN_RX.search(line):
                diagnostics.append({
                    "rule_id": "CYP001",
                    "severity": "ERROR",
                    "line": idx,
                    "message": "Unbounded variable-length traversal risks OOM/combinatorial blowup.",
                    "snippet": line.strip(),
                    "remedy": "Bound path depth explicitly, e.g., -[*1..4]->.",
                })
            if _MERGE_MUTATION_RX.search(line):
                diagnostics.append({
                    "rule_id": "CYP002",
                    "severity": "ERROR",
                    "line": idx,
                    "message": "MERGE pattern includes volatile timestamp/mutation property, defeating idempotency.",
                    "snippet": line.strip(),
                    "remedy": "Move timestamps to ON CREATE SET / ON MATCH SET.",
                })
            if _INTERPOLATION_RX.search(line) and "$" not in line:
                diagnostics.append({
                    "rule_id": "CYP003",
                    "severity": "ERROR",
                    "line": idx,
                    "message": "String interpolation detected in Cypher query instead of $parameters.",
                    "snippet": line.strip(),
                    "remedy": "Use $param placeholders or UNWIND $batch.",
                })
            if _CARTESIAN_MATCH_RX.search(line):
                diagnostics.append({
                    "rule_id": "CYP004",
                    "severity": "WARNING",
                    "line": idx,
                    "message": "Disconnected comma-separated MATCH patterns create a Cartesian product.",
                    "snippet": line.strip(),
                    "remedy": "Connect patterns or split with WITH.",
                })
            if _RAW_CREATE_ENTITY_RX.search(line) and "CONSTRAINT" not in line.upper():
                diagnostics.append({
                    "rule_id": "CYP005",
                    "severity": "WARNING",
                    "line": idx,
                    "message": "Raw CREATE node inside ingestion risks duplicates on replay.",
                    "snippet": line.strip(),
                    "remedy": "Use MERGE on unique key with ON CREATE SET / ON MATCH SET.",
                })
        if _MULTI_HOP_DIAMOND_RX.search(clean):
            diagnostics.append({
                "rule_id": "CYP006",
                "severity": "WARNING",
                "line": 1,
                "message": "Single MATCH clause with 3+ hops may drop diamond paths under Cypher trail semantics.",
                "remedy": "Split independent hops across MATCH ... WITH clauses.",
            })

    errors = sum(1 for d in diagnostics if d["severity"] == "ERROR")
    warnings = sum(1 for d in diagnostics if d["severity"] == "WARNING")
    facets = {
        "cypher_lint": make_facet(
            "cypher_lint",
            {
                "valid": errors == 0,
                "error_count": errors,
                "warning_count": warnings,
                "diagnostics": diagnostics,
            },
            coverage=CoverageDeclaration.complete("cypher"),
            item_count=len(diagnostics) if diagnostics else 0,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="cypher_lint",
        facets=facets,
        signatures=[make_signature("cypher_lint", "valid" if errors == 0 else "invalid", {"errors": errors, "warnings": warnings})],
        source_mode="offline_capture",
        source_schemas=["kg_core.cypher_lint/1"],
        sha256=sha256_hex(clean),
    )


def generate_idempotent_cypher_plan(
    triples: list[dict[str, Any]],
    *,
    chunk_size: int = 1000,
    source_label: str = "<cypher_etl>",
) -> dict[str, Any]:
    """Generate constraints + parameterized UNWIND/MERGE Cypher statements preserving epistemic flags."""
    if not 10 <= chunk_size <= 10_000:
        raise TargetFailure("selection", f"chunk_size must be in [10, 10000], got {chunk_size}", operation="generate_idempotent_cypher_plan")

    constraints = [
        "CREATE CONSTRAINT cst_kg_entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE;",
    ]
    ingest_cypher = (
        "UNWIND $batch AS row\n"
        "MERGE (s:Entity {id: row.subject})\n"
        "ON CREATE SET s.created_at = datetime()\n"
        "MERGE (o:Entity {id: row.object})\n"
        "ON CREATE SET o.created_at = datetime()\n"
        "MERGE (s)-[r:EVIDENCE_REL {predicate: row.predicate, provenance: row.provenance}]->(o)\n"
        "ON CREATE SET\n"
        "  r.inferred = row.inferred,\n"
        "  r.boundary_layer = row.boundary_layer,\n"
        "  r.confidence = row.confidence,\n"
        "  r.source_schema = row.source_schema,\n"
        "  r.provenances = row.provenances,\n"
        "  r.valid_from = row.valid_from,\n"
        "  r.valid_to = row.valid_to,\n"
        "  r.created_at = datetime()\n"
        "ON MATCH SET\n"
        "  r.inferred = row.inferred,\n"
        "  r.boundary_layer = row.boundary_layer,\n"
        "  r.confidence = row.confidence,\n"
        "  r.provenances = row.provenances,\n"
        "  r.valid_from = row.valid_from,\n"
        "  r.valid_to = row.valid_to,\n"
        "  r.updated_at = datetime();"
    )

    rows = [
        {
            "subject": str(t["subject"]),
            "predicate": str(t["predicate"]),
            "object": str(t["object"]),
            "provenance": ", ".join(
                str(p) for p in (t.get("provenances") or ([t["provenance"]] if t.get("provenance") else ["ev:unknown"]))
            ),
            "provenances": list(t.get("provenances") or ([str(t["provenance"])] if t.get("provenance") else ["ev:unknown"])),
            "inferred": bool(t.get("inferred", False)),
            "boundary_layer": str(t.get("boundary_layer") or ("DERIVED_HYPOTHESIS" if t.get("inferred") else "PRIMARY_FACT")),
            "confidence": float(t.get("confidence", 0.5)),
            "source_schema": ", ".join(t.get("source_schemas") or [str(t.get("source_schema") or "kg_core.kg_triples/1")]),
            "valid_from": t.get("valid_from"),
            "valid_to": t.get("valid_to"),
        }
        for t in triples
    ]
    chunks = [rows[i : i + chunk_size] for i in range(0, len(rows), chunk_size)]
    lint_env = lint_cypher_query(ingest_cypher, source_label=source_label)
    lint_data = lint_env["facets"]["cypher_lint"]["data"]

    facets = {
        "cypher_etl_plan": make_facet(
            "cypher_etl_plan",
            {
                "constraints": constraints,
                "ingest_cypher": ingest_cypher,
                "chunk_size": chunk_size,
                "chunk_count": len(chunks),
                "total_rows": len(rows),
                "lint_valid": lint_data["valid"],
                "sample_batch": rows[:5],
            },
            coverage=CoverageDeclaration.complete("cypher"),
            item_count=len(rows),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="cypher_etl",
        facets=facets,
        signatures=[make_signature("cypher_etl", "idempotent_unwind_merge", {"chunks": len(chunks)})],
        source_mode="derived",
        source_schemas=["kg_core.cypher_etl/1"],
        sha256=sha256_hex(json.dumps(rows, sort_keys=True)),
    )


def lint_cypher_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation="lint_cypher_file")
    return lint_cypher_query(text, source_label=str(path))
