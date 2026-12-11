"""Pure-stdlib wrapper eval runner delegating ACP card checks to portal_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.acp_bridge import validate_agent_card  # noqa: E402
from portal_core.io_guard import bounded_read_json  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run_eval_suite", description="Validate ACP/A2A agent card fixtures.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_val = sub.add_parser("validate-card")
    p_val.add_argument("card")
    args = parser.parse_args(argv)
    out = validate_agent_card(bounded_read_json(args.card), target_path=str(args.card))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
