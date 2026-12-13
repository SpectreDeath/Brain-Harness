# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for passive package, container, directory-digest, and exposure audits.

Delegates to the harness-local `_tools/re_core/package_audit.py` and `release_diff.py` seams.
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from re_core.artifact_clustering import cluster_artifacts
from re_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded
from re_core.package_audit import inspect_package
from re_core.release_diff import audit_release_exposure, diff_directories, dir_digest

configure_utf8_streams()


def _budgets(max_members: int, max_bytes: int) -> Budgets:
    return Budgets(max_bytes=max_bytes, max_members=max_members, max_member_bytes=min(max_bytes, 16 * 1024 * 1024))


def _apply_path_policy(payload: dict[str, Any], target: str, sanitize_paths: bool) -> dict[str, Any]:
    if not sanitize_paths:
        if isinstance(payload.get("artifact"), dict):
            payload["artifact"]["path"] = str(Path(target).resolve())
        elif "path" in payload:
            payload["path"] = str(Path(target).resolve())
    return payload


def _common_options(fn: Any) -> Any:
    fn = click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write JSON output to file")(fn)
    fn = click.option("--sanitize-paths/--no-sanitize-paths", default=True, help="Sanitize machine-local artifact paths")(fn)
    fn = click.option("--strict-budgets", is_flag=True, help="Raise BudgetExceededError instead of returning partial coverage")(fn)
    fn = click.option("--max-bytes", type=int, default=64 * 1024 * 1024, help="Maximum artifact bytes to read")(fn)
    fn = click.option("--max-members", type=int, default=10_000, help="Maximum archive/directory members to walk")(fn)
    return fn


@click.group()
def cli() -> None:
    """Passive package, container, directory identity, and release exposure auditor."""


@cli.command("inspect")
@click.argument("target")
@_common_options
@guarded
def inspect_cmd(
    target: str,
    max_members: int,
    max_bytes: int,
    strict_budgets: bool,
    sanitize_paths: bool,
    output: Path | None,
) -> None:
    """Passively inspect OCI layouts, .vsix, .nupkg, .deb, ar, PyInstaller, .lnk, or APK packages."""
    env = inspect_package(target, budgets=_budgets(max_members, max_bytes), strict_budgets=strict_budgets)
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("dir-digest")
@click.argument("target")
@click.option("--include-records", is_flag=True, help="Include per-member directory tree records")
@_common_options
@guarded
def dir_digest_cmd(
    target: str,
    include_records: bool,
    max_members: int,
    max_bytes: int,
    strict_budgets: bool,
    sanitize_paths: bool,
    output: Path | None,
) -> None:
    """Compute a REA v7.0 `rea-directory-tree` v1 canonical identity for a directory."""
    del strict_budgets  # directory identity reports partial walks natively
    res = dir_digest(target, budgets=_budgets(max_members, max_bytes), include_records=include_records)
    emit_json(_apply_path_policy(res, target, sanitize_paths), output)


@cli.command("diff-dirs")
@click.argument("left")
@click.argument("right")
@_common_options
@guarded
def diff_dirs_cmd(
    left: str,
    right: str,
    max_members: int,
    max_bytes: int,
    strict_budgets: bool,
    sanitize_paths: bool,
    output: Path | None,
) -> None:
    """Compare two directories via `rea-directory-tree` v1 into a DifferentialReport."""
    del strict_budgets, sanitize_paths
    rep = diff_directories(left, right, budgets=_budgets(max_members, max_bytes))
    emit_json(rep, output)


@cli.command("audit-exposure")
@click.argument("target")
@_common_options
@guarded
def audit_exposure_cmd(
    target: str,
    max_members: int,
    max_bytes: int,
    strict_budgets: bool,
    sanitize_paths: bool,
    output: Path | None,
) -> None:
    """Scan a directory or archive for .map, .env, .git, keys, and tokens with mandatory secret redaction."""
    env = audit_release_exposure(target, budgets=_budgets(max_members, max_bytes), strict_budgets=strict_budgets)
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("cluster-artifacts")
@click.argument("targets", nargs=-1, required=True)
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--limit", type=int, default=64, show_default=True)
@click.option("--shared-minimum", type=int, default=None, help="Minimum member count to classify content as shared")
@_common_options
@guarded
def cluster_artifacts_cmd(
    targets: tuple[str, ...],
    offset: int,
    limit: int,
    shared_minimum: int | None,
    max_members: int,
    max_bytes: int,
    strict_budgets: bool,
    sanitize_paths: bool,
    output: Path | None,
) -> None:
    """Cluster multiple directories or retained Evidence JSONs by root-sha256 (#4589)."""
    del strict_budgets, sanitize_paths
    members_in: list[Any] = []
    for idx, t in enumerate(targets):
        p = Path(t)
        if p.is_file() and p.suffix.lower() == ".json":
            members_in.append({"label": p.stem or f"member-{idx}", "evidence": p})
        else:
            members_in.append(p)
    env = cluster_artifacts(
        members_in,
        shared_member_minimum=shared_minimum,
        offset=offset,
        limit=limit,
        budgets=_budgets(max_members, max_bytes),
    )
    emit_json(env, output)


if __name__ == "__main__":
    cli()
