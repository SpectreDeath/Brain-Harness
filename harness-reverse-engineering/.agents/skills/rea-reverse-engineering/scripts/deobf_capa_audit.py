# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for CAPA-lite capability rules, passive deobfuscation & recursive structural diff."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from re_core.capability_deobf import analyze_capabilities, diff_structures, run_passive_deobfuscation
from re_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded


@click.group(help="CAPA-lite static capability rules, passive XOR/transform deobfuscation & recursive structural diff.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("capabilities")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--rules", "rules_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Optional extra JSON rules file.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_capabilities(target: Path, rules_path: Path | None, output: Path | None) -> None:
    """Match CAPA-lite static rules & cryptographic S-box constants cleanly."""
    emit_json(analyze_capabilities(target, extra_rules_path=rules_path, budgets=Budgets()), output)


@cli.command("deobf")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--chain", default="", help="Comma-separated transform chain: base64,hex,xor,rc4,zlib,gzip,rot13,reverse.")
@click.option("--key-hex", default="", help="Hex key for xor/rc4 transforms.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_deobf(target: Path, chain: str, key_hex: str, output: Path | None) -> None:
    """Run passive XOR crib scan, stackstring heuristic, and optional bounded decode chain."""
    steps = [s.strip() for s in chain.split(",") if s.strip()] if chain else None
    emit_json(run_passive_deobfuscation(target, chain=steps, key_hex=key_hex, budgets=Budgets()), output)


@cli.command("struct-diff")
@click.argument("left_target", type=click.Path(exists=True, path_type=Path))
@click.argument("right_target", type=click.Path(exists=True, path_type=Path))
@click.option("--html", "html_out", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Optional side-by-side HTML diff brief.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_struct_diff(left_target: Path, right_target: Path, html_out: Path | None, output: Path | None) -> None:
    """Recursive Diffoscope-style structural diff across two binaries, packages, or directories."""
    emit_json(diff_structures(left_target, right_target, render_html=html_out, budgets=Budgets()), output)


if __name__ == "__main__":
    cli()
