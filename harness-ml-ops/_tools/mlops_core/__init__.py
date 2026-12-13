"""Pure-stdlib ML Ops core package for ``harness-ml-ops``."""

from .dataset_compute import assess_compute_budget, plan_dataset_splits
from .deepselect import assess_deepselect_topk, denormal_add_proxy, harmonic_number
from .envelope import make_envelope
from .inference_serving import assess_kv_pool_and_moe_offload, evaluate_speculative_governor
from .io_guard import Budgets, TargetFailure, bounded_read_json, canonical_json, sha256_hex
from .neural_calc import evaluate_mlp_backprop
from .pipeline import export_kg_triples, run_pipeline, verify_bundle
from .survival import evaluate_survival_cohort

__all__ = [
    "Budgets",
    "TargetFailure",
    "assess_compute_budget",
    "assess_deepselect_topk",
    "assess_kv_pool_and_moe_offload",
    "bounded_read_json",
    "canonical_json",
    "denormal_add_proxy",
    "evaluate_mlp_backprop",
    "evaluate_speculative_governor",
    "evaluate_survival_cohort",
    "export_kg_triples",
    "harmonic_number",
    "make_envelope",
    "plan_dataset_splits",
    "run_pipeline",
    "sha256_hex",
    "verify_bundle",
]
