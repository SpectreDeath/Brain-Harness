"""Pure-stdlib wrapper delegating dataset shard & zero-leakage split planning to mlops_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from mlops_core.dataset_compute import plan_dataset_splits  # noqa: E402
from mlops_core.io_guard import bounded_read_json  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="datasets_engine", description="Plan dataset shards, deterministic splits & leakage checks.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_plan = sub.add_parser("plan")
    p_plan.add_argument("spec")
    args = parser.parse_args(argv)
    out = plan_dataset_splits(bounded_read_json(args.spec), target_path=str(args.spec))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
