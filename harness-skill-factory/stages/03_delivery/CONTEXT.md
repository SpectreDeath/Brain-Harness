# 03_delivery Contract — `harness-skill-factory`

One job: Delivery & Gate Verification for `meta_skills`.

## Scope
Verify stage outputs, run dock gates, and deliver final meta_skills verdict.
Allowed skills: `icm-workspace-architect`, `crafting-skills`, `agent-skills-architect`, `skill-eval-assurance-runner`.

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
