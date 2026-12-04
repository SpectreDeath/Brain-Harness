# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for developer/package attribution, corporate registries, skill bridges & temporal diff."""

from __future__ import annotations

import json
from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from osint_core.dev_attrib import inspect_github_profile, inspect_package_registry
from osint_core.io_guard import Budgets, bounded_read_bytes, configure_utf8_streams, emit_json, guarded
from osint_core.osint_bridges import adapt_discovery_catalog, adapt_reach_envelope, diff_osint_snapshots
from osint_core.public_records import inspect_corporate_filing


@click.group(help="Developer attribution, public corporate registries, Reach/Discovery bridges & temporal OSINT diff.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("github")
@click.argument("target")
@click.option("--live", is_flag=True, help="Query public GitHub API instead of reading a local capture.")
@click.option("--no-events", is_flag=True, help="Skip public PushEvent commit email extraction in --live mode.")
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_github(target: str, live: bool, no_events: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect a GitHub user profile + public PushEvent commit attributions."""
    b = Budgets(timeout_seconds=timeout, cache_dir=str(cache_dir) if cache_dir else None, cache_ttl_seconds=cache_ttl)
    emit_json(inspect_github_profile(target, live=live, include_events=not no_events, budgets=b), output)


@cli.command("pkg-registry")
@click.argument("target")
@click.option("--ecosystem", type=click.Choice(["pypi", "npm"]), default="pypi", show_default=True)
@click.option("--live", is_flag=True, help="Query PyPI or npm JSON registry.")
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_pkg_registry(target: str, ecosystem: str, live: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect PyPI or npm package JSON for author/maintainer attribution & URLs."""
    b = Budgets(timeout_seconds=timeout, cache_dir=str(cache_dir) if cache_dir else None, cache_ttl_seconds=cache_ttl)
    emit_json(inspect_package_registry(target, ecosystem=ecosystem, live=live, budgets=b), output)


@cli.command("corp-filing")
@click.argument("target")
@click.option("--kind", type=click.Choice(["auto", "sec", "gleif"]), default="auto", show_default=True)
@click.option("--live", is_flag=True, help="Query SEC EDGAR CIK or GLEIF LEI HTTPS endpoints.")
@click.option("--cache-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--cache-ttl", type=int, default=3600, show_default=True)
@click.option("--timeout", type=float, default=15.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_corp_filing(target: str, kind: str, live: bool, cache_dir: Path | None, cache_ttl: int, timeout: float, output: Path | None) -> None:
    """Inspect SEC EDGAR submissions, GLEIF LEI records, or OpenSanctions/FollowTheMoney entities."""
    b = Budgets(timeout_seconds=timeout, cache_dir=str(cache_dir) if cache_dir else None, cache_ttl_seconds=cache_ttl)
    emit_json(inspect_corporate_filing(target, kind=kind, live=live, budgets=b), output)


@cli.command("bridge-reach")
@click.argument("reach_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bridge_reach(reach_json: Path, output: Path | None) -> None:
    """Adapt an Agent-Reach Schema v1 envelope into canonical osint_core.envelope/1."""
    emit_json(adapt_reach_envelope(reach_json, budgets=Budgets()), output)


@cli.command("bridge-discovery")
@click.argument("discovery_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bridge_discovery(discovery_json: Path, output: Path | None) -> None:
    """Adapt discovery-index-scout JSON results into canonical osint_core.envelope/1."""
    emit_json(adapt_discovery_catalog(discovery_json, budgets=Budgets()), output)


@cli.command("osint-diff")
@click.argument("left_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("right_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_osint_diff(left_json: Path, right_json: Path, output: Path | None) -> None:
    """Compare two OSINT envelopes or case bundles across time for infra/entity drift."""
    b = Budgets()
    left = json.loads(bounded_read_bytes(left_json, b.max_bytes, operation="osint_diff_left").decode("utf-8"))
    right = json.loads(bounded_read_bytes(right_json, b.max_bytes, operation="osint_diff_right").decode("utf-8"))
    emit_json(diff_osint_snapshots(left, right, budgets=b), output)


if __name__ == "__main__":
    cli()
