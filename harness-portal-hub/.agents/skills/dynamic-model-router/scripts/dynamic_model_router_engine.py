"""Pure-stdlib wrapper delegating ACP/A2A agent handoff routing to portal_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.acp_bridge import route_acp_handoff  # noqa: E402
from portal_core.io_guard import bounded_read_json  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dynamic_model_router_engine", description="Route ACP/A2A agent handoffs safely.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_rt = sub.add_parser("route")
    p_rt.add_argument("handoff")
    args = parser.parse_args(argv)
    out = route_acp_handoff(bounded_read_json(args.handoff), target_path=str(args.handoff))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
