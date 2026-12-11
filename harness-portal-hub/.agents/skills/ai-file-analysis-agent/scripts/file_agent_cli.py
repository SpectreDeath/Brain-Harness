"""Pure-stdlib wrapper delegating bounded local/synced file ingestion to portal_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.connectors import fetch_local_source  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="file_agent_cli", description="Fetch local or synced cloud storage sources safely.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_f = sub.add_parser("fetch")
    p_f.add_argument("path")
    p_f.add_argument("--max-rows", type=int, default=200)
    args = parser.parse_args(argv)
    out = fetch_local_source(args.path, max_rows=args.max_rows)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
