# 03_delivery Contract — `harness-reverse-engineering`

One job: Delivery & Gate Verification for `reverse_engineering`.

## Scope
Verify stage outputs, run dock gates, and deliver final reverse_engineering verdict.
Allowed skills: `icm-workspace-architect`, `rea-reverse-engineering`, `reconstruction-obligation-ledger`, `differential-facet-verifier`, `epistemic-isnad-audit`, `crafting-skills`.

## Inputs
- Domain voice & boundaries: `../../_shared/voice.md`
- Upstream stage output: `../02_draft/output/output.md`

## Process
1. Read `../../_shared/voice.md` and verify all stage inputs exist.
2. Run the bundled `.agents/skills/*/scripts/` tools appropriate to stage 3.
3. Record reproducible artifact details (no machine-local user paths) in `output/output.md`.

## Outputs
- `output/output.md` — structured findings and deterministic metrics.

## Check
Verify `output/output.md` is non-empty and passes domain checks; write `check.md` starting with `pass: <reason>` or `fail: <reason>`.
