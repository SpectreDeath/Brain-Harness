"""Pure-stdlib wrapper delegating connector and ACP card audits to portal_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.acp_bridge import validate_agent_card  # noqa: E402
from portal_core.connectors import audit_connector_spec  # noqa: E402
from portal_core.io_guard import bounded_read_json  # noqa: E402


def evaluate_router_spec(spec: dict[str, Any], *, target_path: str = "<router>") -> dict[str, Any]:
    if "agent_id" in spec:
        return validate_agent_card(spec, target_path=target_path)
    return audit_connector_spec(spec, target_path=target_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentwikis_engine", description="Audit connector or ACP agent card specs.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_ev = sub.add_parser("evaluate")
    p_ev.add_argument("spec")
    args = parser.parse_args(argv)
    out = evaluate_router_spec(bounded_read_json(args.spec), target_path=str(args.spec))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
