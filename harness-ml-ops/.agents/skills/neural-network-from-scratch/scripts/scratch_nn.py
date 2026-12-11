"""Pure-stdlib wrapper delegating neural calculus & finite-difference gradient verification to mlops_core."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[4] / "_tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from mlops_core.io_guard import bounded_read_json  # noqa: E402
from mlops_core.neural_calc import evaluate_mlp_backprop  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scratch_nn", description="Verify MLP forward/backprop & central finite-difference gradients.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_check = sub.add_parser("check")
    p_check.add_argument("spec")
    args = parser.parse_args(argv)
    out = evaluate_mlp_backprop(bounded_read_json(args.spec), target_path=str(args.spec))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
