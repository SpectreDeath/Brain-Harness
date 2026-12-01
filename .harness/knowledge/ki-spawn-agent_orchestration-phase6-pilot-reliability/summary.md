# Spawn Learning: agent_orchestration (phase6-pilot-reliability)

- **KI ID**: `ki-spawn-agent_orchestration-phase6-pilot-reliability`
- **Domain**: `agent_orchestration`
- **Status**: `adopted`
- **Source Spawn**: `spawn_harness-agent-reliability_ce8fdeca` (`phase6-pilot-reliability`)
- **Proposal ID**: `prop_phase6-pilot-reliability_f356447d`

## Transferable Claim
- **Cue**: when evaluating autonomous tool-calling agents via ThreeStateReleaseGate
- **Lesson**: Enforce zero tolerance for false_success_under_fault_count alongside 5-level verdicts because fluent normal runs fail release gating immediately when a single fault bypass occurs.
- **Evidence**: FiveLevelEvaluatorEngine produced 5/5 pass on SCENARIO-SUBSCRIPTION-A1007; ThreeStateReleaseGate returned pass with 0 false successes vs fail when false_success_under_fault_count=1.

## Rationale
Phase 6 empirical pilot verification on harness-agent-reliability.
