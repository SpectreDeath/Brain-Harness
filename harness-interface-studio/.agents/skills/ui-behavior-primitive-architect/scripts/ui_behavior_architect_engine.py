"""Pure-stdlib wrapper delegating UI primitive contracts to iface_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from iface_core.io_guard import bounded_read_json  # noqa: E402
from iface_core.primitives import audit_ui_primitive  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ui_behavior_architect_engine", description="Audit UI primitive ARIA/SSR/RTL & WebMCP contracts.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_audit = sub.add_parser("audit-primitive")
    p_audit.add_argument("spec")
    args = parser.parse_args(argv)
    out = audit_ui_primitive(bounded_read_json(args.spec), target_path=str(args.spec))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
