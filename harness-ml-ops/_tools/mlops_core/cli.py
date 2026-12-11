"""Pure-stdlib CLI entrypoint for harness-ml-ops."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from mlops_core.dataset_compute import assess_compute_budget, plan_dataset_splits  # noqa: E402
from mlops_core.deepselect import assess_deepselect_topk  # noqa: E402
from mlops_core.io_guard import TargetFailure, bounded_read_json  # noqa: E402
from mlops_core.neural_calc import evaluate_mlp_backprop  # noqa: E402
from mlops_core.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402
from mlops_core.survival import evaluate_survival_cohort  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness-ml-ops",
        description="ML Ops CLI: MLP backprop/grad checks, DeepSelect TopK bounds, survival curves, dataset shards & VRAM sizing.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run-pipeline")
    p_run.add_argument("manifest")
    p_run.add_argument("--detail", default="complete")

    p_mlp = sub.add_parser("eval-mlp")
    p_mlp.add_argument("spec")

    p_topk = sub.add_parser("topk-bounds")
    p_topk.add_argument("spec")

    p_surv = sub.add_parser("eval-survival")
    p_surv.add_argument("cohort")

    p_ds = sub.add_parser("plan-dataset")
    p_ds.add_argument("spec")

    p_cmp = sub.add_parser("assess-compute")
    p_cmp.add_argument("spec")

    p_ins = sub.add_parser("inspect-bundle")
    p_ins.add_argument("bundle")

    p_kg = sub.add_parser("kg-export")
    p_kg.add_argument("bundle")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "run-pipeline":
            out = run_pipeline(args.manifest, detail=args.detail)
        elif args.cmd == "eval-mlp":
            out = evaluate_mlp_backprop(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "topk-bounds":
            out = assess_deepselect_topk(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "eval-survival":
            out = evaluate_survival_cohort(bounded_read_json(args.cohort), target_path=str(args.cohort))
        elif args.cmd == "plan-dataset":
            out = plan_dataset_splits(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "assess-compute":
            out = assess_compute_budget(bounded_read_json(args.spec), target_path=str(args.spec))
        elif args.cmd == "inspect-bundle":
            raw = bounded_read_json(args.bundle)
            out = verify_bundle(raw.get("bundle", raw))
        else:
            raw = bounded_read_json(args.bundle)
            out = export_kg_triples(raw.get("bundle", raw))
    except (TargetFailure, FileNotFoundError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc), "failure_kind": getattr(exc, "failure_kind", "input")}, indent=2), file=sys.stderr)
        return 2

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
