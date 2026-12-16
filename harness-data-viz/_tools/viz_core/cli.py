"""Pure-stdlib CLI helpers & argparse entrypoint for ``harness-data-viz``."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from viz_core.eda import correlate_dataset_file, profile_dataset_file, render_charts_file  # noqa: E402
from viz_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from viz_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402


def configure_utf8_streams() -> None:
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def emit_json(payload: dict[str, Any], output: str | Path | None = None) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if output is not None:
        out_p = Path(output)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def main(argv: list[str] | None = None) -> int:
    configure_utf8_streams()
    parser = argparse.ArgumentParser(
        prog="harness-data-viz",
        description="Data Analysis & Visualization CLI: statistical EDA, correlations, regression, SVG/Vega-Lite & HTML reports.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run-pipeline")
    p_run.add_argument("target")
    p_run.add_argument("--detail", default="complete")
    p_run.add_argument("--html-out", default=None)
    p_run.add_argument("--svg-dir", default=None)

    p_prof = sub.add_parser("eda-profile")
    p_prof.add_argument("dataset")

    p_corr = sub.add_parser("correlate")
    p_corr.add_argument("dataset")

    p_ch = sub.add_parser("render-charts")
    p_ch.add_argument("dataset")
    p_ch.add_argument("--html-out", default=None)
    p_ch.add_argument("--svg-dir", default=None)

    p_ins = sub.add_parser("inspect-bundle")
    p_ins.add_argument("bundle")

    p_kg = sub.add_parser("kg-export")
    p_kg.add_argument("bundle")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "run-pipeline":
            out = run_pipeline(args.target, detail=args.detail, html_out=args.html_out, svg_dir=args.svg_dir)
        elif args.cmd == "eda-profile":
            out = profile_dataset_file(args.dataset)
        elif args.cmd == "correlate":
            out = correlate_dataset_file(args.dataset)
        elif args.cmd == "render-charts":
            out = render_charts_file(args.dataset, html_out=args.html_out, svg_dir=args.svg_dir)
        elif args.cmd == "inspect-bundle":
            raw = bounded_read_json(args.bundle)
            out = verify_bundle(raw.get("bundle", raw))
        else:
            raw = bounded_read_json(args.bundle)
            out = export_kg_triples(raw.get("bundle", raw))
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2), file=sys.stderr)
        return 2

    emit_json(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
