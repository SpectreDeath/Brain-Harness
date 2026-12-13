# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for session DAG repair, 4-tier permissions & Elephant-Goldfish review gates."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from gov_core import (
    Budgets,
    audit_session_jsonl_file,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    evaluate_4tier_permissions,
    evaluate_elephant_goldfish_review,
    evaluate_loop_and_network_guards,
    evaluate_separation_of_duties,
    export_knowledge_graph_triples,
    guarded,
    inspect_gov_bundle,
    run_gov_pipeline,
)
from gov_core.io_guard import bounded_read_json


@click.group(help="Runtime governor: session DAG repair, 4-tier sandbox & Elephant-Goldfish review gates.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("audit-session")
@click.argument("session_jsonl", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_session(session_jsonl: Path, output: Path | None) -> None:
    """Validate branchable JSONL session DAG and detect/repair orphaned tool calls."""
    emit_json(audit_session_jsonl_file(session_jsonl, budgets=Budgets()), output)


@cli.command("check-permissions")
@click.argument("requests_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--max-tier", default="WORKSPACE_WRITE", show_default=True)
@click.option("--workspace-root", default="/workspace", show_default=True)
@guarded
def cmd_check_permissions(requests_json: Path, max_tier: str, workspace_root: str) -> None:
    """Evaluate tool/path requests against 4-tier permissions and path-jail boundaries."""
    reqs = bounded_read_json(requests_json, Budgets().max_bytes, operation="check_permissions")
    emit_json(evaluate_4tier_permissions(reqs, max_allowed_tier=max_tier, workspace_root=workspace_root, source_label=str(requests_json)))


@cli.command("audit-review")
@click.argument("review_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_audit_review(review_json: Path) -> None:
    """Verify 5-stage Elephant-Goldfish review and 6-layer context stack."""
    spec = bounded_read_json(review_json, Budgets().max_bytes, operation="audit_review")
    emit_json(evaluate_elephant_goldfish_review(spec, source_label=str(review_json)))


@cli.command("guard-loop")
@click.argument("events_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--max-tokens", type=int, default=2_000_000, show_default=True)
@click.option("--max-steps", type=int, default=100, show_default=True)
@click.option("--max-consecutive-failures", type=int, default=4, show_default=True)
@click.option("--max-branches", type=int, default=8, show_default=True)
@click.option("--workspace-root", default="/workspace", show_default=True)
@guarded
def cmd_guard_loop(
    events_json: Path,
    max_tokens: int,
    max_steps: int,
    max_consecutive_failures: int,
    max_branches: int,
    workspace_root: str,
) -> None:
    """Check session events for token runaway, retry loops, branch divergence, and loopback/SSH pivots."""
    events = bounded_read_json(events_json, Budgets().max_bytes, operation="guard_loop")
    emit_json(
        evaluate_loop_and_network_guards(
            events,
            max_tokens=max_tokens,
            max_steps=max_steps,
            max_consecutive_failures=max_consecutive_failures,
            max_branches=max_branches,
            workspace_root=workspace_root,
            source_label=str(events_json),
        )
    )


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_inspect_bundle(bundle_file: Path) -> None:
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_gov_bundle(bundle, verify=True))


@cli.command("audit-separation")
@click.argument("spec_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@guarded
def cmd_audit_separation(spec_json: Path) -> None:
    """Audit three-party consequential authorization, objection conflict-of-interest/dissent, and append-only logs."""
    spec = bounded_read_json(spec_json, Budgets().max_bytes, operation="audit_separation")
    env = evaluate_separation_of_duties(
        spec.get("action_spec") or spec,
        objections=spec.get("objections") or (),
        append_only_diff=spec.get("append_only_diff") or (),
        participants=spec.get("participants"),
        authority_grants=spec.get("authority_grants") or (),
        source_label=str(spec_json),
    )
    emit_json(env)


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
    """Run the end-to-end runtime governor pipeline."""
    report = run_gov_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
