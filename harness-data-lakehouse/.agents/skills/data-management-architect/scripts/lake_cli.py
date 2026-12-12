# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for data contracts, Medallion profiling & declarative SQL DAG checks."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from lake_core import (
    Budgets,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_lake_bundle,
    parse_tabular_text,
    profile_medallion_dataset,
    run_lake_pipeline,
    validate_data_contract,
    detect_contract_drift_file,
    discover_semantic_fks_from_inputs,
    infer_dataset_schema_file,
    merge_curated_contract_files,
    verify_sql_dag,
)
from lake_core.io_guard import bounded_read_json, bounded_read_text


@click.group(help="Data lakehouse architect: contracts, Medallion profiling & SQL DAG verification.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("validate-contract")
@click.argument("contract_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--rows", "rows_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_validate_contract(contract_file: Path, rows_file: Path | None) -> None:
    """Validate Open Data Contract schema, SLA, and optional CSV rows."""
    b = Budgets()
    contract = bounded_read_json(contract_file, b.max_bytes, operation="validate_contract")
    rows = None
    if rows_file is not None:
        fmt = "jsonl" if rows_file.suffix.lower() == ".jsonl" else "csv"
        rows, _ = parse_tabular_text(bounded_read_text(rows_file, b.max_bytes, operation="rows_read"), fmt=fmt, max_rows=b.max_rows)
    emit_json(validate_data_contract(contract, sample_rows=rows, source_label=str(contract_file)))


@cli.command("infer-schema")
@click.argument("dataset_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--dataset", default=None, help="Logical dataset name (defaults to file stem).")
@click.option("--owner", default="unassigned", show_default=True, help="Contract owner name.")
@click.option("--layer", default="bronze", show_default=True, help="Medallion layer (bronze/silver/gold).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_infer_schema(dataset_file: Path, dataset: str | None, owner: str, layer: str, output: Path | None) -> None:
    """Infer an Open Data Contract schema and logical types from CSV or JSONL rows."""
    emit_json(infer_dataset_schema_file(dataset_file, dataset=dataset, owner=owner, layer=layer, budgets=Budgets()), output)


@cli.command("diff-contracts")
@click.argument("old_contract", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("new_contract", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_diff_contracts(old_contract: Path, new_contract: Path, output: Path | None) -> None:
    """Compare two Open Data Contracts and classify breaking vs non-breaking schema drift."""
    emit_json(detect_contract_drift_file(old_contract, new_contract, budgets=Budgets()), output)


@cli.command("discover-fks")
@click.argument("tables_json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=False, default=None)
@click.option("--table", "table_specs", multiple=True, help="Optional name=path.{csv|jsonl|json} specs.")
@click.option("--min-containment", type=float, default=0.85, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_discover_fks(tables_json: Path | None, table_specs: tuple[str, ...], min_containment: float, output: Path | None) -> None:
    """Discover value-confirmed semantic foreign keys with dense-integer coincidence guards."""
    emit_json(
        discover_semantic_fks_from_inputs(
            tables_json=tables_json,
            table_specs=list(table_specs),
            min_containment=min_containment,
            budgets=Budgets(),
        ),
        output,
    )


@cli.command("merge-contract")
@click.argument("existing_contract", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("refreshed_contract", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_merge_contract(existing_contract: Path, refreshed_contract: Path, output: Path | None) -> None:
    """Refresh physical schema fields while preserving human-curated metadata fields."""
    emit_json(merge_curated_contract_files(existing_contract, refreshed_contract, budgets=Budgets()), output)


@cli.command("profile-dataset")
@click.argument("dataset_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--key-field", default="entity_id", show_default=True)
@guarded
def cmd_profile_dataset(dataset_file: Path, key_field: str) -> None:
    """Profile CSV/JSONL Medallion completeness and golden-record deduplication."""
    b = Budgets()
    fmt = "jsonl" if dataset_file.suffix.lower() == ".jsonl" else "csv"
    rows, omitted = parse_tabular_text(bounded_read_text(dataset_file, b.max_bytes, operation="profile_dataset"), fmt=fmt, max_rows=b.max_rows)
    emit_json(profile_medallion_dataset(rows, key_field=key_field, omitted_rows=omitted, source_label=str(dataset_file)))


@cli.command("verify-dag")
@click.argument("dag_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_verify_dag(dag_file: Path) -> None:
    """Verify declarative SQL reporting DAG lineage, acyclicity, and DDL safety."""
    b = Budgets()
    queries = bounded_read_json(dag_file, b.max_bytes, operation="verify_dag")
    emit_json(verify_sql_dag(queries, budgets=b, source_label=str(dag_file)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_lake_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle))


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end data lakehouse verification pipeline."""
    report = run_lake_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
