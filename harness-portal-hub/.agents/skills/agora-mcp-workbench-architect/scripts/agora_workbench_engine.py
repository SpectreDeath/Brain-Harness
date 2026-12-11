"""Pure-stdlib wrapper delegating Agora MCP sidecar/gateway audits to portal_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.io_guard import bounded_read_json  # noqa: E402
from portal_core.mcp_bridge import audit_mcp_server  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agora_workbench_engine", description="Audit MCP server/sidecar/gateway specs.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_mcp = sub.add_parser("audit-mcp")
    p_mcp.add_argument("spec")
    args = parser.parse_args(argv)
    out = audit_mcp_server(bounded_read_json(args.spec), target_path=str(args.spec))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
