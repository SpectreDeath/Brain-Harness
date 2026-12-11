"""Pure-stdlib wrapper CLI delegating portal connector checks to portal_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from portal_core.connectors import audit_connector_spec  # noqa: E402
from portal_core.io_guard import bounded_read_json  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentwikis_cli", description="Audit connector scope & provenance.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_au = sub.add_parser("audit-connector")
    p_au.add_argument("spec")
    args = parser.parse_args(argv)
    out = audit_connector_spec(bounded_read_json(args.spec), target_path=str(args.spec))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
