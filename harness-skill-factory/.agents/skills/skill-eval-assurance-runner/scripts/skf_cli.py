# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for skill linting, Wilson 95% uplift assurance & skill scaffolding."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from skf_core import (
    Budgets,
    build_skill_scaffold,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    evaluate_wilson_uplift,
    export_knowledge_graph_triples,
    guarded,
    inspect_skf_bundle,
    lint_skill_dir,
    run_corpus_compile_manifest,
    run_skf_pipeline,
)
from skf_core.io_guard import bounded_read_json


@click.group(help="Skill factory: SKILL/CARD lint, Wilson 95% assurance & dry-run scaffolding.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("lint-skill")
@click.argument("skill_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@guarded
def cmd_lint_skill(skill_dir: Path) -> None:
    """Lint SKILL.md frontmatter, negative boundaries, line/char budgets, and CARD.md pipes."""
    emit_json(lint_skill_dir(skill_dir, budgets=Budgets()))


@cli.command("wilson-eval")
@click.option("--skill", required=True)
@click.option("--baseline-passed", type=int, required=True)
@click.option("--baseline-total", type=int, required=True)
@click.option("--candidate-passed", type=int, required=True)
@click.option("--candidate-total", type=int, required=True)
@click.option("--min-uplift", type=float, default=0.1, show_default=True)
@guarded
def cmd_wilson_eval(
    skill: str,
    baseline_passed: int,
    baseline_total: int,
    candidate_passed: int,
    candidate_total: int,
    min_uplift: float,
) -> None:
    """Compute exact 95% Wilson CIs and uplift assurance gate between baseline & candidate trials."""
    emit_json(
        evaluate_wilson_uplift(
            skill_name=skill,
            baseline_passed=baseline_passed,
            baseline_total=baseline_total,
            candidate_passed=candidate_passed,
            candidate_total=candidate_total,
            min_uplift=min_uplift,
        )
    )


@cli.command("scaffold-dryrun")
@click.argument("spec_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_scaffold_dryrun(spec_file: Path) -> None:
    """Render deterministic SKILL.md and CARD.md drafts from a JSON spec without writing files."""
    spec = bounded_read_json(spec_file, Budgets().max_bytes, operation="scaffold_dryrun")
    emit_json(build_skill_scaffold(spec, source_label=str(spec_file)))


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_skf_bundle(bundle, verify=True))


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_kg_export(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(bundle))


@cli.command("compile-corpus")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_compile_corpus(manifest: Path, detail: str, output: Path | None) -> None:
    """Compile a declared text corpus into a sealed candidate skill proposal envelope."""
    report = run_corpus_compile_manifest(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end skill-factory assurance pipeline."""
    report = run_skf_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
