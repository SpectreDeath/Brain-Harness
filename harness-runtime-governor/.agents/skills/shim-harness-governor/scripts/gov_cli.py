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

_SCRIPT_DIR = Path(__file__).resolve().parent
_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
for _p in (_SCRIPT_DIR, _TOOLS):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import click

from gov_core import (
    Budgets,
    WorkspaceBudgets,
    audit_hook_config,
    audit_session_jsonl_file,
    configure_utf8_streams,
    create_task_workspace,
    deliver_budgeted_result,
    diff_task_workspace,
    discard_task_workspace,
    emit_json,
    evaluate_4tier_permissions,
    evaluate_elephant_goldfish_review,
    evaluate_loop_and_network_guards,
    evaluate_repo_trust_gate,
    evaluate_separation_of_duties,
    export_knowledge_graph_triples,
    export_patchbay_replay_file,
    guarded,
    inspect_gov_bundle,
    promote_task_workspace,
    restore_task_workspace,
    run_blood_effects_manifest,
    run_budget_ledger_manifest,
    run_capability_contracts_manifest,
    run_change_packet_manifest,
    run_destructive_guard_manifest,
    run_fleet_scope_manifest,
    run_gov_pipeline,
    run_injection_shield_manifest,
    run_negative_control_manifest,
    run_patchbay_manifest,
    run_policy_compile_manifest,
    run_probe_certify_manifest,
    run_steering_inbox_manifest,
    run_step_budget_manifest,
    run_task_workspace_manifest,
    run_time_window_manifest,
    strict_read_json,
    verify_capability_contract_file,
    verify_claim_bundle_file,
    verify_fleet_scope_file,
    verify_policy_artifact_or_report_file,
    verify_replay_token_file,
    verify_time_window_file,
    verify_shield_envelope_file,
    verify_steering_inbox_ledger_file,
    verify_step_budget_ledger_file,
    run_confinement_manifest,
    run_oracle_task_manifest,
    run_speculative_draft_manifest,
    run_regime_defaults_manifest,
    run_prefetch_staging_manifest,
    run_sync_sequence_manifest,
    run_preflight_plan_manifest,
    run_degradation_mode_manifest,
    run_capability_meter_manifest,
    run_derived_recompute_manifest,
    run_spatial_provenance_manifest,
    run_adaptive_selector_manifest,
    run_queue_scheduler_manifest,
    run_tabular_quarantine_manifest,
    run_lod_aggregation_manifest,
    run_plan_bound_consent_manifest,
    run_credential_blast_radius_manifest,
    run_three_way_update_manifest,
    run_session_surface_isolation_manifest,
    run_unattended_recovery_manifest,
    run_port_exposure_audit_manifest,
    run_known_catch_doctor_manifest,
    run_background_job_lifecycle_manifest,
)
from gov_core.io_guard import bounded_read_json
from gov_runtime import PrivateGitSnapshots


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


@cli.command("audit-hooks")
@click.argument("hooks_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--origin", default="user_config", show_default=True)
@guarded
def cmd_audit_hooks(hooks_json: Path, origin: str) -> None:
    """Audit user-only lifecycle hooks and tempfile stdio configuration."""
    spec = bounded_read_json(hooks_json, Budgets().max_bytes, operation="audit_hooks")
    emit_json(audit_hook_config(spec, source_origin=origin, target_path=str(hooks_json)))


@cli.command("check-repo-trust")
@click.argument("workspace", type=click.Path(file_okay=False, path_type=Path))
@click.option("--trusted", multiple=True, help="Explicitly trusted workspace paths.")
@guarded
def cmd_check_repo_trust(workspace: Path, trusted: tuple[str, ...]) -> None:
    """Enforce per-folder trust gating for repo instructions/skills and block repo hooks/MCP."""
    emit_json(evaluate_repo_trust_gate(workspace, trusted_workspaces=trusted, source_label=str(workspace)))


@cli.command("snapshot-checkpoint")
@click.argument("workdir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--store-root", type=click.Path(file_okay=False, path_type=Path), required=True)
@click.option("--label", default="turn", show_default=True)
@guarded
def cmd_snapshot_checkpoint(workdir: Path, store_root: Path, label: str) -> None:
    """Create a zero-pollution git snapshot checkpoint in an external alternates store."""
    emit_json(PrivateGitSnapshots(workdir, store_root=store_root).checkpoint(label=label))


@cli.command("snapshot-diff")
@click.argument("workdir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--store-root", type=click.Path(file_okay=False, path_type=Path), required=True)
@click.option("--from-sha", required=True)
@click.option("--to-sha", default=None)
@guarded
def cmd_snapshot_diff(workdir: Path, store_root: Path, from_sha: str, to_sha: str | None) -> None:
    """List files modified between snapshot commits or against the working tree."""
    files = PrivateGitSnapshots(workdir, store_root=store_root).changed_files_between(from_sha, to_sha)
    emit_json({"from_sha": from_sha, "to_sha": to_sha, "changed_files": files})


@cli.command("snapshot-restore")
@click.argument("workdir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--store-root", type=click.Path(file_okay=False, path_type=Path), required=True)
@click.option("--before-sha", required=True)
@click.option("--after-sha", default=None)
@click.option("--force", is_flag=True, default=False)
@guarded
def cmd_snapshot_restore(
    workdir: Path,
    store_root: Path,
    before_sha: str,
    after_sha: str | None,
    force: bool,
) -> None:
    """Restore working tree to BEFORE_SHA unless concurrent human edits conflict."""
    emit_json(PrivateGitSnapshots(workdir, store_root=store_root).restore(before_sha, after_sha=after_sha, force=force))


@cli.command("patchbay-graph")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_patchbay_graph(manifest: Path, detail: str, output: Path | None) -> None:
    """Build a fail-closed Patchbay session graph from receipts, detect repeated work & emit KG triples."""
    report = run_patchbay_manifest(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples", "replay_export")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("patchbay-replay")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_patchbay_replay(manifest: Path, output: Path | None) -> None:
    """Export deterministic, data-only Patchbay replay/scrub frames for dashboard rendering."""
    emit_json(export_patchbay_replay_file(manifest, budgets=Budgets()), output)


@cli.command("budget-ledger")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_budget_ledger(manifest: Path, detail: str, output: Path | None) -> None:
    """Evaluate fleet budgets against receipt-bound debits with honest balance & coverage reporting."""
    report = run_budget_ledger_manifest(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("change-packet")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_change_packet(manifest: Path, now_utc: str | None, detail: str, output: Path | None) -> None:
    """Verify a sha-sealed evidence-carrying change packet with honest claim & coverage reporting."""
    report = run_change_packet_manifest(manifest, budgets=Budgets(), now_utc=now_utc)
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("guard-destructive")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_guard_destructive(manifest: Path, detail: str, output: Path | None) -> None:
    """Classify commands fail-closed and require approval tokens bound to exact command+target (never executes)."""
    report = run_destructive_guard_manifest(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("task-workspace")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_task_workspace(manifest: Path, detail: str, output: Path | None) -> None:
    """Run isolated task workspace snapshot/promote/restore lifecycle bound to receipts (not a sandbox)."""
    report = run_task_workspace_manifest(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("workspace-create")
@click.argument("root_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--workspace-dir", type=click.Path(file_okay=False, path_type=Path), required=True)
@click.option("--root-id", required=True)
@click.option("--task-id", required=True)
@click.option("--workspace-id", default=None)
@click.option("--actor", default="executor", show_default=True)
@click.option("--max-files", type=int, default=2000, show_default=True)
@click.option("--max-bytes", type=int, default=32 * 1024 * 1024, show_default=True)
@click.option("--max-age-seconds", type=int, default=86400, show_default=True)
@click.option("--ignore-dir", multiple=True, help="Override ignored directory names.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_workspace_create(
    root_dir: Path,
    workspace_dir: Path,
    root_id: str,
    task_id: str,
    workspace_id: str | None,
    actor: str,
    max_files: int,
    max_bytes: int,
    max_age_seconds: int,
    ignore_dir: tuple[str, ...],
    output: Path | None,
) -> None:
    """Snapshot a declared root into an isolated workspace outside the root and emit a create receipt."""
    res = create_task_workspace(
        root_dir,
        workspace_dir,
        root_id=root_id,
        task_id=task_id,
        workspace_id=workspace_id,
        actor=actor,
        budgets=WorkspaceBudgets(max_files=max_files, max_bytes=max_bytes, max_age_seconds=max_age_seconds),
        ignored_dirs=list(ignore_dir) if ignore_dir else None,
    )
    emit_json(res, output)


@cli.command("workspace-diff")
@click.argument("workspace_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_workspace_diff(workspace_dir: Path, output: Path | None) -> None:
    """Emit an evidence-packet-compatible git unified diff between baseline and work/."""
    emit_json(diff_task_workspace(workspace_dir), output)


@cli.command("workspace-promote")
@click.argument("workspace_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--root-dir", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--file", "owned_files", multiple=True, required=True, help="Explicitly owned relative file path to promote.")
@click.option("--delete-file", "delete_files", multiple=True, help="Explicitly declared deleted relative file path.")
@click.option("--actor", default="executor", show_default=True)
@click.option("--strict-owned-only", is_flag=True, default=False)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_workspace_promote(
    workspace_dir: Path,
    root_dir: Path,
    owned_files: tuple[str, ...],
    delete_files: tuple[str, ...],
    actor: str,
    strict_owned_only: bool,
    output: Path | None,
) -> None:
    """Sync only explicitly owned workspace changes back to the declared root with a promote receipt."""
    res = promote_task_workspace(
        workspace_dir,
        root_dir,
        owned_files=list(owned_files),
        delete_files=list(delete_files),
        actor=actor,
        strict_owned_only=strict_owned_only,
    )
    emit_json(res, output)


@cli.command("workspace-restore")
@click.argument("workspace_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--root-dir", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--receipt", "receipt_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("--actor", default="executor", show_default=True)
@click.option("--force", is_flag=True, default=False)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_workspace_restore(
    workspace_dir: Path,
    root_dir: Path,
    receipt_path: Path,
    actor: str,
    force: bool,
    output: Path | None,
) -> None:
    """Restore a declared root to its snapshot state using a single-use verified receipt."""
    rec = strict_read_json(receipt_path, Budgets().max_bytes, operation="workspace_restore")
    res = restore_task_workspace(workspace_dir, root_dir, receipt=rec, actor=actor, force=force)
    emit_json(res, output)


@cli.command("workspace-discard")
@click.argument("workspace_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--actor", default="executor", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_workspace_discard(workspace_dir: Path, actor: str, output: Path | None) -> None:
    """Discard isolated work/ and baseline/ copies without touching the root and emit a discard receipt."""
    emit_json(discard_task_workspace(workspace_dir, actor=actor), output)


@cli.command("shield-output")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_shield_output(manifest: Path, now_utc: str | None, detail: str, output: Path | None) -> None:
    """Wrap untrusted outputs in sealed injection-shield envelopes (classifier, not sandbox)."""
    report = run_injection_shield_manifest(manifest, now_utc=now_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples", "envelopes")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-shield-envelope")
@click.argument("envelope_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--content-file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--now-utc", default=None, help="Override verification UTC timestamp (ISO-8601).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_shield_envelope(
    envelope_json: Path,
    content_file: Path | None,
    now_utc: str | None,
    output: Path | None,
) -> None:
    """Verify a sealed untrusted-output envelope against optional received content and expiry."""
    emit_json(
        verify_shield_envelope_file(envelope_json, content_file=content_file, now_utc=now_utc, budgets=Budgets()),
        output,
    )


@cli.command("blood-effects")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--surface", type=click.Choice(["prod", "test"]), default=None, help="Override manifest surface.")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_blood_effects(manifest: Path, surface: str | None, detail: str, output: Path | None) -> None:
    """Run blood-effects needs/fails checker, boundary fake swap, and property-test gate."""
    report = run_blood_effects_manifest(manifest, surface_override=surface, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples", "replay_tokens")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-replay-token")
@click.argument("token_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--receipt", "receipt_json", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_replay_token(token_json: Path, receipt_json: Path, output: Path | None) -> None:
    """Verify a property-test replay token bound to a sealed blef:/compb: receipt."""
    emit_json(verify_replay_token_file(token_json, receipt_path=receipt_json, budgets=Budgets()), output)


@cli.command("negative-control")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_negative_control(manifest: Path, now_utc: str | None, detail: str, output: Path | None) -> None:
    """Evaluate negative-control evidence bundles and re-derive verdicts fail-closed."""
    report = run_negative_control_manifest(manifest, now_utc=now_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-claim-bundle")
@click.argument("bundle_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override verification UTC timestamp (ISO-8601).")
@click.option("--expected-claim-id", default=None, help="Reject replay if bundle claim_id differs.")
@click.option("--expected-target-sha256", default=None, help="Reject replay if target_sha256 differs.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_claim_bundle(
    bundle_json: Path,
    now_utc: str | None,
    expected_claim_id: str | None,
    expected_target_sha256: str | None,
    output: Path | None,
) -> None:
    """Verify a sealed ncb: negative-control claim bundle and re-derive its verdict."""
    emit_json(
        verify_claim_bundle_file(
            bundle_json,
            now_utc=now_utc,
            expected_claim_id=expected_claim_id,
            expected_target_sha256=expected_target_sha256,
            budgets=Budgets(),
        ),
        output,
    )


@cli.command("step-budget")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_step_budget(manifest: Path, now_utc: str | None, detail: str, output: Path | None) -> None:
    """Evaluate step-budget visibility, wrap-up signaling & graceful termination across runs."""
    report = run_step_budget_manifest(manifest, now_utc=now_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-step-budget")
@click.argument("ledger_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override verification UTC timestamp (ISO-8601).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_step_budget(ledger_json: Path, now_utc: str | None, output: Path | None) -> None:
    """Verify a sealed stpb: step-budget ledger (or envelope) and re-derive every verdict."""
    emit_json(verify_step_budget_ledger_file(ledger_json, now_utc=now_utc, budgets=Budgets()), output)


@cli.command("steering-inbox")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_steering_inbox(manifest: Path, now_utc: str | None, detail: str, output: Path | None) -> None:
    """Evaluate operator steering inbox delivery, provenance, expiry & policy-conflict refusal."""
    report = run_steering_inbox_manifest(manifest, now_utc=now_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-steering-inbox")
@click.argument("ledger_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override verification UTC timestamp (ISO-8601).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_steering_inbox(ledger_json: Path, now_utc: str | None, output: Path | None) -> None:
    """Verify a sealed stib: steering-inbox ledger (or envelope) and re-derive every verdict."""
    emit_json(verify_steering_inbox_ledger_file(ledger_json, now_utc=now_utc, budgets=Budgets()), output)


@cli.command("policy-compile")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_policy_compile(manifest: Path, now_utc: str | None, detail: str, output: Path | None) -> None:
    """Compile policy sources per surface, detect drift fail-closed & export KG triples verbatim."""
    report = run_policy_compile_manifest(manifest, now_utc=now_utc, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-policy")
@click.argument("artifact_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--surface-id", default=None, help="Expected enforcement surface ID.")
@click.option("--source", "source_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--expected-hash", default=None, help="Expected 64-lowercase-hex canonical hash or polc: seal.")
@click.option("--now-utc", default=None, help="Override verification UTC timestamp (ISO-8601).")
@click.option("--max-age-seconds", type=int, default=None, help="Max allowed compile age in seconds.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_policy(
    artifact_json: Path,
    surface_id: str | None,
    source_path: Path | None,
    expected_hash: str | None,
    now_utc: str | None,
    max_age_seconds: int | None,
    output: Path | None,
) -> None:
    """Verify a compiled policy artifact against surface ID, canonical hash, timestamps, and optional source."""
    emit_json(
        verify_policy_artifact_or_report_file(
            artifact_json,
            surface_id=surface_id,
            source_path=source_path,
            expected_hash=expected_hash,
            as_of_utc=now_utc,
            max_compile_age_seconds=max_age_seconds,
            budgets=Budgets(),
        ),
        output,
    )


@cli.command("capability-contracts")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Override evaluation UTC timestamp (ISO-8601).")
@click.option("--repo-root", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None, help="Optional repo root for live fleet capability/recipe audit.")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_capability_contracts(
    manifest: Path,
    now_utc: str | None,
    repo_root: Path | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate capability contracts, held-out scorecards, fleet unknown counts & export KG triples verbatim."""
    report = run_capability_contracts_manifest(
        manifest,
        now_utc=now_utc,
        budgets=Budgets(),
        repo_root=repo_root,
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-capability-contract")
@click.argument("contract_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--capability-id", default=None, help="Expected capability ID (rejects cross-capability swap).")
@click.option("--run-file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--scorecard-file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--now-utc", default=None, help="Override verification UTC timestamp (ISO-8601).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_capability_contract(
    contract_json: Path,
    capability_id: str | None,
    run_file: Path | None,
    scorecard_file: Path | None,
    now_utc: str | None,
    output: Path | None,
) -> None:
    """Verify a capability contract and optional run record / scorecard from disk fail-closed."""
    emit_json(
        verify_capability_contract_file(
            contract_json,
            capability_id=capability_id,
            run_file=run_file,
            scorecard_file=scorecard_file,
            now_utc=now_utc,
            budgets=Budgets(),
        ),
        output,
    )


@cli.command("time-window")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Explicit evaluation UTC timestamp (ISO-8601 aware).")
@click.option("--repo-root", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None, help="Optional repo root for live fleet surface/recipe audit.")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_time_window(
    manifest: Path,
    now_utc: str | None,
    repo_root: Path | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate time-window bounds, pause/resume transitions, fleet unknown counts & export KG triples verbatim."""
    report = run_time_window_manifest(
        manifest,
        now_utc=now_utc,
        budgets=Budgets(),
        repo_root=repo_root,
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-time-window")
@click.argument("bound_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--surface-id", default=None, help="Surface ID to bind evaluation/decision verification.")
@click.option("--as-of", default=None, help="Explicit timezone-aware ISO-8601 evaluation instant.")
@click.option("--decision-file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--expected-bound-hash", default=None, help="Expected 64-hex canonical bound_hash.")
@click.option("--capability-id", default=None, help="Optional capability ID binding.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_time_window(
    bound_json: Path,
    surface_id: str | None,
    as_of: str | None,
    decision_file: Path | None,
    expected_bound_hash: str | None,
    capability_id: str | None,
    output: Path | None,
) -> None:
    """Verify a time-window bound and optional decision file at --as-of fail-closed."""
    emit_json(
        verify_time_window_file(
            bound_json,
            surface_id=surface_id,
            as_of=as_of,
            decision_file=decision_file,
            expected_bound_hash=expected_bound_hash,
            capability_id=capability_id,
            budgets=Budgets(),
        ),
        output,
    )


@cli.command("fleet-scope")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--now-utc", default=None, help="Explicit evaluation UTC timestamp (ISO-8601 aware).")
@click.option("--repo-root", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None, help="Optional repo root for live fleet recipe/capability enumeration.")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_fleet_scope(
    manifest: Path,
    now_utc: str | None,
    repo_root: Path | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate fleet scope benchmark cases, interval, unmeasured counts & export KG triples verbatim."""
    report = run_fleet_scope_manifest(
        manifest,
        now_utc=now_utc,
        budgets=Budgets(),
        repo_root=repo_root,
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("verify-fleet-scope")
@click.argument("score_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Raw manifest JSON for full re-derivation.")
@click.option("--as-of", default=None, help="Expected explicit evaluation UTC timestamp.")
@click.option("--expected-case-set-hash", default=None, help="Expected 64-hex case_set_hash.")
@click.option("--expected-fleet-hash", default=None, help="Expected 64-hex fleet_enumeration_hash.")
@click.option("--require-fleet-wide", is_flag=True, default=False, help="Block subset/declared-fixture scores.")
@click.option("--repo-root", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None, help="Repo root for live fleet enumeration.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_fleet_scope(
    score_json: Path,
    manifest: Path | None,
    as_of: str | None,
    expected_case_set_hash: str | None,
    expected_fleet_hash: str | None,
    require_fleet_wide: bool,
    repo_root: Path | None,
    output: Path | None,
) -> None:
    """Verify a sealed fleet scope score record fail-closed."""
    emit_json(
        verify_fleet_scope_file(
            score_json,
            manifest_path=manifest,
            as_of_utc=as_of,
            expected_case_set_hash=expected_case_set_hash,
            expected_fleet_enumeration_hash=expected_fleet_hash,
            require_fleet_wide=require_fleet_wide,
            repo_root=repo_root,
            budgets=Budgets(),
        ),
        output,
    )


@cli.command("probe-certify")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_probe_certify(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Run offline probe/detector/buff certification against declared surfaces and export KG triples verbatim."""
    report = run_probe_certify_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("confinement")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--platform-key", default=None, help="Override platform key for matrix evaluation (windows/linux/darwin/other).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_confinement(
    manifest: Path,
    platform_key: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate confinement profiles, run probe-from-inside checks, and export per-platform verdicts verbatim to KG."""
    report = run_confinement_manifest(
        manifest,
        platform_key=platform_key,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("oracle-task")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_oracle_task(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate oracle-verified task packets, custody scan, ungraded-first trials, and export KG triples verbatim."""
    report = run_oracle_task_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("speculative-draft")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_speculative_draft(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate speculative draft-verify batches across step-budget, budget-ledger, and scorecards with source-rederived KG export."""
    report = run_speculative_draft_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("regime-defaults")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_regime_defaults(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate regime-conditional defaults registry across residency_adaptation and injection_shield_ttl with source-rederived KG export."""
    report = run_regime_defaults_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("prefetch-staging")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_prefetch_staging(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate DAG lookahead / prefetch staging across dag_runner_lookahead and knowledge_mount_prefetch with source-rederived KG export."""
    report = run_prefetch_staging_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("sync-sequence")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_sync_sequence(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate monotonic anti-replay sequence guard across knowledge_image_mount and residency_profile with source-rederived KG export."""
    report = run_sync_sequence_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("preflight-plan")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_preflight_plan(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate preflight plan & per-surface connect check across budget_ledger, capability_contracts, and probe_certify with source-rederived KG export."""
    report = run_preflight_plan_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("degradation-mode")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_degradation_mode(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate declared degradation modes & variance disclosures across gateway_decision, capability_scorecard, and evidence_packet with source-rederived KG export."""
    report = run_degradation_mode_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("capability-meter")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_capability_meter(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate capability-metered suspend/resume execution across steering_inbox, step_budget, and confinement with source-rederived KG export."""
    report = run_capability_meter_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("derived-recompute")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_derived_recompute(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate incremental derived-artifact recomputation across knowledge_image, patchbay, and dag_runner with source-rederived KG export."""
    report = run_derived_recompute_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("spatial-provenance")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", default=None, help="Explicit UTC evaluation timestamp (YYYY-MM-DDTHH:MM:SSZ).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_spatial_provenance(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate spatial-provenance document extraction across knowledge_image, webxtract, and corpus_ingest with source-rederived KG export."""
    report = run_spatial_provenance_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("adaptive-selector")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_adaptive_selector(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate adaptive selector relocation with abstention across webxtract, injection_shield, and corpus_ingest with source-rederived KG export."""
    report = run_adaptive_selector_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("queue-schedule")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_queue_schedule(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate constraint queue scheduling with infeasibility certificates across step_budget, budget_ledger, and time_window with source-rederived KG export."""
    report = run_queue_scheduler_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("tabular-quarantine")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_tabular_quarantine(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate tabular schema quarantine across corpus_ingest, knowledge_image, and budget_ledger with source-rederived KG export."""
    report = run_tabular_quarantine_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("lod-aggregation")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_lod_aggregation(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate LOD aggregation honesty across knowledge_image, budget_ledger, and corpus_ingest with source-rederived KG export."""
    report = run_lod_aggregation_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("plan-bound-consent")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_plan_bound_consent(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate plan-bound consent across approval_store, preflight_plan, and policy_compile with source-rederived KG export."""
    report = run_plan_bound_consent_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("credential-blast-radius")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_credential_blast_radius(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate credential blast-radius and revocation ledger across confinement, injection_shield, and policy_compile with source-rederived KG export."""
    report = run_credential_blast_radius_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("three-way-update")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_three_way_update(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate three-way update reconciliation preserving local change across task_workspace, sync_sequence, and policy_compile with source-rederived KG export."""
    report = run_three_way_update_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("session-surface-isolation")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_session_surface_isolation(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate private session surface isolation with reclaim window across confinement, steering_inbox, and policy_compile with source-rederived KG export."""
    report = run_session_surface_isolation_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("unattended-recovery")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_unattended_recovery(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate unattended readiness and crash-loop recovery state machine across step_budget, steering_inbox, and policy_compile with source-rederived KG export."""
    report = run_unattended_recovery_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("port-exposure-audit")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_port_exposure_audit(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Audit listening-port exposure with LAN-trust honesty across confinement, steering_inbox, and policy_compile with source-rederived KG export."""
    report = run_port_exposure_audit_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("known-catch-doctor")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_known_catch_doctor(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate known-catch registry, read-only doctor checks, redacted diagnostic bundle, and share consent across steering_inbox, policy_compile, and confinement with source-rederived KG export."""
    report = run_known_catch_doctor_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


@cli.command("background-job-lifecycle")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--as-of", type=str, default=None, help="Override manifest as_of_utc (strict ISO-8601 UTC).")
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_background_job_lifecycle(
    manifest: Path,
    as_of: str | None,
    detail: str,
    output: Path | None,
) -> None:
    """Evaluate declared background job and server lifecycle ledger across step_budget, steering_inbox, and policy_compile with source-rederived KG export."""
    report = run_background_job_lifecycle_manifest(
        manifest,
        as_of_utc=as_of,
        budgets=Budgets(),
    )
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
