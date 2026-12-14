# Architecture & Invariants: `harness-agent-reliability`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-agent-reliability` separates **ICM pipeline governance & reliability skills** from **pure-stdlib ECE/Brier calibration, 3-layer uncertainty interception, paired t-test regression gating, and 5-level T0–T4 release gates** through `_tools/rel_core/`:

1. **Skill CLI Adapter (`.agents/skills/agentic-reliability-harness/scripts/rel_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Reliability Seam (`_tools/rel_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`rel_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Calibration & Uncertainty):** `calibration.py` (ECE, Brier score + uncertainty/resolution/reliability decomposition, selectivity curve, ASPEST 3-zone routing), `uncertainty_guard.py` (logit margin/entropy, rollout agreement, certainty-claim mismatch interception).
   - **Layer 2 (Regression & Release Gates):** `reliability_eval.py` (paired t-test golden suite comparison via `paired_t_test_regression`, `evaluate_aa_keep_gate`, cross-run `comparable`/`incomparable`/`unverified` verification & per-task / `golden_ids` regression gating via `evaluate_gate_comparability` with configurable `on_task_regression`/`on_incomparable` policies, and 5-level T0–T4 staging tiers & `PASS`/`CONDITIONAL`/`BLOCK` release gates via `evaluate_5level_reliability`).
   - **Layer 3–4 (Bundles & Pipeline):** `rel_bundle.py` (`rel_core.bundle/2`, `rel_core.kg_triples/1`), `pipeline.py` (`run_rel_pipeline`).
