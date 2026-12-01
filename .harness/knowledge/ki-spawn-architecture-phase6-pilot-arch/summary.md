# Spawn Learning: architecture (phase6-pilot-arch)

- **KI ID**: `ki-spawn-architecture-phase6-pilot-arch`
- **Domain**: `architecture`
- **Status**: `adopted`
- **Source Spawn**: `spawn_harness-arch-modernizer_8ce8b20e` (`phase6-pilot-arch`)
- **Proposal ID**: `prop_phase6-pilot-arch_68d76921`

## Transferable Claim
- **Cue**: when profiling monolith decomposition candidates across a large Python codebase
- **Lesson**: Run deepen_cycle.py scan with --threshold 200 and record only relative src/ and plugins/ paths into system_map objects/ cards so decomposition priorities remain portable across machines.
- **Evidence**: Read-only deepen_cycle.py scan detected 234 files >200 lines (top: src/harness/services/rea_toolkit.py at 1948 lines) and indexed into objects/_index.md cleanly.

## Rationale
Phase 6 empirical pilot verification on harness-arch-modernizer.
