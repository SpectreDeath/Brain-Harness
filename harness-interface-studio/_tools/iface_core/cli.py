"""Pure-stdlib CLI entrypoint for harness-interface-studio."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from iface_core.gradio_audit import audit_gradio_blocks  # noqa: E402
from iface_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from iface_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402
from iface_core.primitives import audit_ui_primitive  # noqa: E402
from iface_core.stream_guard import audit_streaming_endpoint  # noqa: E402
from iface_core.timeline_ax import compile_hyperframes_timeline, route_desktop_ax_tree  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness-interface-studio",
        description="Interface Studio CLI: headless UI primitive audits, Gradio DAGs, SSE/CORS guards, HyperFrames timelines & desktop accessibility.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run-pipeline")
    p_run.add_argument("manifest")
    p_run.add_argument("--detail", default="complete")

    p_prim = sub.add_parser("audit-primitive")
    p_prim.add_argument("spec")

    p_gr = sub.add_parser("audit-gradio")
    p_gr.add_argument("spec")

    p_st = sub.add_parser("audit-stream")
    p_st.add_argument("spec")

    p_tl = sub.add_parser("compile-timeline")
    p_tl.add_argument("spec")

    p_ax = sub.add_parser("route-desktop")
    p_ax.add_argument("snapshot")

    p_ins = sub.add_parser("inspect-bundle")
    p_ins.add_argument("bundle")

    p_kg = sub.add_parser("kg-export")
    p_kg.add_argument("bundle")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "run-pipeline":
            out = run_pipeline(args.manifest, detail=args.detail)
        elif args.cmd == "audit-primitive":
            out = audit_ui_primitive(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "audit-gradio":
            out = audit_gradio_blocks(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "audit-stream":
            out = audit_streaming_endpoint(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "compile-timeline":
            out = compile_hyperframes_timeline(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "route-desktop":
            out = route_desktop_ax_tree(bounded_read_json(args.snapshot), target_path=str(args.snapshot))
        elif args.cmd == "inspect-bundle":
            raw = bounded_read_json(args.bundle)
            out = verify_bundle(raw.get("bundle", raw))
        else:
            raw = bounded_read_json(args.bundle)
            out = export_kg_triples(raw.get("bundle", raw))
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2), file=sys.stderr)
        return 2

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
