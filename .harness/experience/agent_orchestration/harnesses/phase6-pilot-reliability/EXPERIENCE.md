# phase6-pilot-reliability

- adopted: `harness-agent-reliability`  (run `spawn_harness-agent-reliability_ce8fdeca`)
- components: 6 skills; 1,539 always-on chars

## Why this was chosen
Phase 6 empirical pilot verification on harness-agent-reliability.

## Transferable lesson
- **cue**: when evaluating autonomous tool-calling agents via ThreeStateReleaseGate
- **lesson**: Enforce zero tolerance for false_success_under_fault_count alongside 5-level verdicts because fluent normal runs fail release gating immediately when a single fault bypass occurs.
- **evidence**: FiveLevelEvaluatorEngine produced 5/5 pass on SCENARIO-SUBSCRIPTION-A1007; ThreeStateReleaseGate returned pass with 0 false successes vs fail when false_success_under_fault_count=1.
