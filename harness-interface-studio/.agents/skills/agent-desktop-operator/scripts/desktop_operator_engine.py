"""Pure-stdlib wrapper delegating desktop accessibility tree routing to iface_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from iface_core.io_guard import bounded_read_json  # noqa: E402
from iface_core.timeline_ax import route_desktop_ax_tree  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="desktop_operator_engine", description="Route qualified @snap:eN accessibility refs safely.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_rt = sub.add_parser("route-snapshot")
    p_rt.add_argument("snapshot")
    args = parser.parse_args(argv)
    out = route_desktop_ax_tree(bounded_read_json(args.snapshot), target_path=str(args.snapshot))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
