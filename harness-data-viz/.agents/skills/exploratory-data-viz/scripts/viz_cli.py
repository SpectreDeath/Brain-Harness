# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for harness-data-viz delegating to pure-stdlib viz_core."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import click

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from viz_core.cli import configure_utf8_streams  # noqa: E402
from viz_core.eda import correlate_dataset_file, profile_dataset_file, render_charts_file  # noqa: E402
from viz_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from viz_core.pipeline import deliver_budgeted_result, export_kg_triples, run_pipeline, verify_bundle  # noqa: E402


def _emit(payload: dict[str, Any], output: str | None = None) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if output:
        out_p = Path(output)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text + "\n", encoding="utf-8")
    else:
        click.echo(text)


def _guarded_run(fn: Any, *args: Any, output: str | None = None, **kwargs: Any) -> None:
    try:
        _emit(fn(*args, **kwargs), output=output)
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        click.echo(
            json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2),
            err=True,
        )
        raise SystemExit(2) from exc


@click.group(help="Data-Viz CLI: statistical EDA, Pearson/Spearman correlations, OLS trendlines, SVG/Vega-Lite & HTML reports.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("run-pipeline")
@click.argument("target")
@click.option("--detail", default="complete", type=click.Choice(["auto", "summary", "complete"]), show_default=True)
@click.option("--html-out", default=None, help="Optional path to write standalone offline HTML report.")
@click.option("--svg-dir", default=None, help="Optional directory for generated SVG and Vega-Lite files.")
@click.option("-o", "--output", default=None)
def cmd_run_pipeline(target: str, detail: str, html_out: str | None, svg_dir: str | None, output: str | None) -> None:
    """Execute end-to-end EDA, correlation analysis & charting and emit vizb:<sha256> bundle and kg_triples/1."""
    def _run() -> dict[str, Any]:
        report = run_pipeline(target, detail=detail, html_out=html_out, svg_dir=svg_dir)
        if detail == "summary":
            return {k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}
        return deliver_budgeted_result(report, detail=detail)

    _guarded_run(_run, output=output)


@cli.command("eda-profile")
@click.argument("dataset")
@click.option("-o", "--output", default=None)
def cmd_eda_profile(dataset: str, output: str | None) -> None:
    """Compute column schemas, descriptive moments, quantiles, and 1.5*IQR outlier fences."""
    _guarded_run(profile_dataset_file, dataset, output=output)


@cli.command("correlate")
@click.argument("dataset")
@click.option("-o", "--output", default=None)
def cmd_correlate(dataset: str, output: str | None) -> None:
    """Compute Pearson/Spearman matrices, Fisher 95% CIs, OLS linear fits, and chi-square tests."""
    _guarded_run(correlate_dataset_file, dataset, output=output)


@cli.command("render-charts")
@click.argument("dataset")
@click.option("--html-out", default=None)
@click.option("--svg-dir", default=None)
@click.option("-o", "--output", default=None)
def cmd_render_charts(dataset: str, html_out: str | None, svg_dir: str | None, output: str | None) -> None:
    """Generate SVG charts, Vega-Lite v5 JSON specs & strict-CSP HTML visual report."""
    _guarded_run(render_charts_file, dataset, html_out=html_out, svg_dir=svg_dir, output=output)


@cli.command("inspect-bundle")
@click.argument("bundle")
@click.option("-o", "--output", default=None)
def cmd_inspect_bundle(bundle: str, output: str | None) -> None:
    """Verify vizb:<sha256> bundle integrity across sealed analytical envelopes."""
    _guarded_run(lambda p: verify_bundle((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle, output=output)


@cli.command("kg-export")
@click.argument("bundle")
@click.option("-o", "--output", default=None)
def cmd_kg_export(bundle: str, output: str | None) -> None:
    """Project verified EDA distributions, correlations, outliers, and charts into viz_core.kg_triples/1."""
    _guarded_run(lambda p: export_kg_triples((lambda r: r.get("bundle", r))(bounded_read_json(p))), bundle, output=output)


if __name__ == "__main__":
    cli()
