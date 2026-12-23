# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Pure-stdlib argparse CLI for harness-ui-ux delegating to uiux_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from uiux_core.a11y_gates import run_a11y_gates  # noqa: E402
from uiux_core.inventory import inventory_declared_roots  # noqa: E402
from uiux_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from uiux_core.patterns import lookup_pattern, search_patterns  # noqa: E402
from uiux_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def _emit_error(exc: Exception) -> int:
    err = {
        "error": str(exc),
        "failure_kind": getattr(exc, "failure_kind", "input"),
    }
    sys.stderr.write(json.dumps(err, indent=2, ensure_ascii=False) + "\n")
    return 2


def _load_roots_spec(path: str) -> tuple[list[dict[str, Any]], Path]:
    p = Path(path).resolve()
    doc = bounded_read_json(p)
    if isinstance(doc, dict) and isinstance(doc.get("declared_roots"), list):
        return doc["declared_roots"], p.parent
    if isinstance(doc, dict) and isinstance(doc.get("roots"), list):
        return doc["roots"], p.parent
    if isinstance(doc, list):
        return doc, p.parent
    raise TargetFailure("malformed", "Roots config must contain a 'roots' or 'declared_roots' list", operation="inventory_roots")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ui_ux_cli.py",
        description="UI/UX harness CLI (pure stdlib): interaction pattern lookup, failing a11y gates, and declared-root inventory.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run-pipeline", help="Execute end-to-end UI/UX pipeline and emit sealed uiuxb:<sha256> bundle.")
    p_run.add_argument("manifest", help="Path to UI/UX manifest JSON.")
    p_run.add_argument("--detail", choices=("complete", "summary"), default="complete")

    p_list = sub.add_parser("list-patterns", help="Search the inert JSON interaction pattern index.")
    p_list.add_argument("--query", default="", help="Optional keyword filter.")
    p_list.add_argument("--category", default=None, help="Optional category filter.")
    p_list.add_argument("--patterns-dir", default=None, help="Optional alternate patterns directory.")

    p_look = sub.add_parser("lookup-pattern", help="Fetch pattern metadata and markdown guidance by pattern ID.")
    p_look.add_argument("pattern_id", help="Pattern identifier (e.g., dialog, tabs, button).")
    p_look.add_argument("--patterns-dir", default=None, help="Optional alternate patterns directory.")

    p_a11y = sub.add_parser("check-a11y", help="Run touch-target, keyboard, and reduced-motion accessibility gates.")
    p_a11y.add_argument("spec", help="Path to accessibility spec JSON.")
    p_a11y.add_argument("--strict", action="store_true", help="Enforce 44x44px touch-target floor instead of 24x24px.")
    p_a11y.add_argument("--gate", action="store_true", help="Exit with status 1 if any accessibility gate fails.")

    p_inv = sub.add_parser("inventory-roots", help="Scan declared roots read-only in place for design tokens and components.")
    p_inv.add_argument("roots_file", help="Path to declared-roots JSON config.")

    p_ins = sub.add_parser("inspect-bundle", help="Verify uiuxb:<sha256> bundle integrity across sealed envelopes.")
    p_ins.add_argument("bundle", help="Path to bundle or pipeline report JSON.")

    p_kg = sub.add_parser("kg-export", help="Project verified UI/UX bundle into uiux_core.kg_triples/1.")
    p_kg.add_argument("bundle", help="Path to bundle or pipeline report JSON.")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "run-pipeline":
            _emit(run_pipeline(args.manifest, detail=args.detail))
            return 0
        if args.command == "list-patterns":
            _emit(search_patterns(args.query, category=args.category, patterns_dir=args.patterns_dir))
            return 0
        if args.command == "lookup-pattern":
            _emit(lookup_pattern(args.pattern_id, patterns_dir=args.patterns_dir))
            return 0
        if args.command == "check-a11y":
            spec = bounded_read_json(args.spec)
            env = run_a11y_gates(spec, strict=args.strict, target_path=args.spec)
            _emit(env)
            passed = bool(env["facets"]["a11y_gates"]["data"]["gate_passed"])
            if args.gate and not passed:
                return 1
            return 0
        if args.command == "inventory-roots":
            roots, base_dir = _load_roots_spec(args.roots_file)
            _emit(inventory_declared_roots(roots, base_dir=base_dir, target_path=args.roots_file))
            return 0
        if args.command == "inspect-bundle":
            raw = bounded_read_json(args.bundle)
            bundle = raw.get("bundle", raw) if isinstance(raw, dict) else raw
            _emit(verify_bundle(bundle))
            return 0
        if args.command == "kg-export":
            raw = bounded_read_json(args.bundle)
            bundle = raw.get("bundle", raw) if isinstance(raw, dict) else raw
            verify_bundle(bundle)
            _emit(export_kg_triples(bundle))
            return 0
        raise TargetFailure("selection", f"Unknown command: {args.command}", operation="cli")
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        return _emit_error(exc)


if __name__ == "__main__":
    raise SystemExit(main())
