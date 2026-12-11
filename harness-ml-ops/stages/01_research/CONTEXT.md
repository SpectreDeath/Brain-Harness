# 01_research Contract — `harness-ml-ops`

One job: Research & Baseline Audit for `machine_learning`.

## Scope
Compute analytical and numerical gradients for MLP blocks, validate Xavier/He initializations, and seal loss/grad norms into ev:<sha256>.
Allowed skills: `icm-workspace-architect`, `neural-network-from-scratch`, `deepselect-topk-optimizer`, `survival-analysis`, `hf-datasets-engineer`, `compute-model-assessor`.

## Inputs
- Domain voice & boundaries: `../../_shared/voice.md`

## Process
1. Read `../../_shared/voice.md` and verify all stage inputs exist.
2. Run the bundled `.agents/skills/*/scripts/` tools appropriate to stage 1.
3. Record reproducible artifact details (no machine-local user paths) in `output/output.md`.

## Outputs
- `output/output.md` — structured findings and deterministic metrics.

## Check
Verify `output/output.md` is non-empty and passes domain checks; write `check.md` starting with `pass: <reason>` or `fail: <reason>`.
