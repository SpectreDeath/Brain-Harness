# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for Knowledge Graph ingestion, Gruber validation, Cypher/SQL CTE auditing & fusion."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from kg_core import (
    Budgets,
    analyze_sql_file,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_kg_triples,
    export_mermaid_graph,
    fuse_triple_envelopes,
    generate_idempotent_cypher_plan,
    guarded,
    ingest_triples_file,
    inspect_kg_bundle,
    lint_cypher_file,
    pack_kg_bundle,
    render_concept_markdown,
    run_bitemporal_manifest,
    run_kg_pipeline,
    validate_ontology_file,
    verify_hierarchy_in_sqlite,
)
from kg_core.io_guard import bounded_read_json


@click.group(help="Knowledge Graph pipeline, Gruber ontology validation, Cypher/SQL CTE verification & cross-harness fusion.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("ingest-triples")
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_ingest_triples(source: Path, output: Path | None) -> None:
    """Ingest OSINT, RE, GIS, JSONL, or CSV triples into a normalized kg_core.envelope/1."""
    emit_json(ingest_triples_file(source, budgets=Budgets()), output)


@cli.command("validate-ontology")
@click.argument("ontology_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--triples", "triples_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--small-schema-bypass", is_flag=True, default=False)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_validate_ontology(ontology_file: Path, triples_file: Path | None, small_schema_bypass: bool, output: Path | None) -> None:
    """Validate an ontology JSON spec against Gruber's 5 criteria and cycle-safe subClassOf rules."""
    triples = None
    if triples_file is not None:
        t_env = ingest_triples_file(triples_file, budgets=Budgets())
        triples = t_env["facets"]["normalized_triples"]["data"]["triples"]
    env = validate_ontology_file(ontology_file, triples=triples, budgets=Budgets(), small_schema_bypass=small_schema_bypass)
    emit_json(env, output)


@cli.command("lint-cypher")
@click.argument("cypher_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_lint_cypher(cypher_file: Path, output: Path | None) -> None:
    """Lint a Cypher query file for unbounded traversals, MERGE mutations, and injection risks."""
    emit_json(lint_cypher_file(cypher_file, budgets=Budgets()), output)


@cli.command("verify-sql-cte")
@click.argument("sql_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--triples", "triples_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--max-depth", type=int, default=6, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_sql_cte(sql_file: Path, triples_file: Path | None, max_depth: int, output: Path | None) -> None:
    """Audit recursive SQL CTE termination bounds and optionally verify traversal in SQLite :memory:."""
    static_env = analyze_sql_file(sql_file, budgets=Budgets())
    if triples_file is None:
        emit_json(static_env, output)
        return
    t_env = ingest_triples_file(triples_file, budgets=Budgets())
    triples = t_env["facets"]["normalized_triples"]["data"]["triples"]
    exec_env = verify_hierarchy_in_sqlite(triples, max_depth=max_depth)
    emit_json({"static_audit": static_env, "sqlite_execution": exec_env}, output)


@cli.command("fuse")
@click.argument("triple_files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="ISO timestamp for bi-temporal active filtering.")
@click.option("--mermaid-out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--cypher-out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_fuse(triple_files: tuple[Path, ...], as_of: str | None, mermaid_out: Path | None, cypher_out: Path | None, output: Path | None) -> None:
    """Fuse multiple cross-harness triple feeds while preserving observed vs. inferred provenance."""
    b = Budgets()
    envs = [ingest_triples_file(p, budgets=b) for p in triple_files]
    fused = fuse_triple_envelopes(envs, as_of=as_of, budgets=b)
    if mermaid_out is not None:
        mermaid_out.parent.mkdir(parents=True, exist_ok=True)
        mermaid_out.write_text(export_mermaid_graph(fused), encoding="utf-8")
    if cypher_out is not None:
        plan = generate_idempotent_cypher_plan(fused["facets"]["fused_graph"]["data"]["triples"])
        emit_json(plan, cypher_out)
    emit_json(fused, output)


@cli.command("pack-bundle")
@click.argument("envelope_files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--case-id", default="kg-case", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), required=True)
@guarded
def cmd_pack_bundle(envelope_files: tuple[Path, ...], case_id: str, output: Path) -> None:
    """Pack verified kg_core.envelope/1 files into a tamper-evident kg_core.bundle/2."""
    b = Budgets()
    envs = [bounded_read_json(p, b.max_bytes, operation="pack_bundle") for p in envelope_files]
    emit_json(pack_kg_bundle(envs, case_id=case_id), output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--no-verify", is_flag=True, default=False)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, no_verify: bool, output: Path | None) -> None:
    """Inspect and verify SHA-256 integrity of a kg_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_kg_bundle(bundle, verify=not no_verify), output)


@cli.command("export-triples")
@click.argument("fused_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_export_triples(fused_file: Path, output: Path | None) -> None:
    """Export standardized kg_core.kg_triples/1 JSON from a fused or normalized envelope."""
    env = bounded_read_json(fused_file, Budgets().max_bytes, operation="export_triples")
    emit_json(export_kg_triples(env), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("--concept-out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, concept_out: Path | None, output: Path | None) -> None:
    """Run the end-to-end Knowledge Graph pipeline on a manifest."""
    report = run_kg_pipeline(manifest, budgets=Budgets())
    if concept_out is not None:
        concept_out.parent.mkdir(parents=True, exist_ok=True)
        concept_out.write_text(render_concept_markdown(report), encoding="utf-8")
    if detail == "summary":
        summary = {k: v for k, v in report.items() if k != "bundle"}
        emit_json(summary, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("bitemporal")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of-utc", default=None, help="Explicit UTC export timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bitemporal(manifest: Path, as_of_utc: str | None, detail: str, output: Path | None) -> None:
    """Replay bi-temporal edges, evaluate dual-axis as-of queries, verify seals & export KG triples."""
    report = run_bitemporal_manifest(manifest, as_of_export_utc=as_of_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
