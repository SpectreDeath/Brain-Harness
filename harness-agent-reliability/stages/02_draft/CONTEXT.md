# 02_draft Contract — `harness-agent-reliability`

One job: Synthesis, Drafting & Validation for `agent_orchestration`.

## Scope
Execute 3-layer LLM eval pipelines and semantic/logit-entropy interception checks before production deployment.
Allowed skills: `icm-workspace-architect`, `agentic-reliability-harness`, `self-evaluating-ai-pipeline`, `coding-harness-calibrator`, `uncertainty-aware-ai-architect`, `epistemic-memory-lifecycle`.

## Inputs
- Domain voice & boundaries: `../../_shared/voice.md`
- Upstream stage output: `../01_research/output/output.md`

## Process
1. Read `../../_shared/voice.md` and verify all stage inputs exist.
2. Run the bundled `.agents/skills/*/scripts/` tools appropriate to stage 2.
3. Record reproducible artifact details (no machine-local user paths) in `output/output.md`.

## Outputs
- `output/output.md` — structured findings and deterministic metrics.

## Check
Verify `output/output.md` is non-empty and passes domain checks; write `check.md` starting with `pass: <reason>` or `fail: <reason>`.
