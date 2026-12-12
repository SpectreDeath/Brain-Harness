# phase6-pilot-arch

- adopted: `harness-arch-modernizer`  (run `spawn_harness-arch-modernizer_8ce8b20e`)
- components: 5 skills; 1,390 always-on chars

## Why this was chosen
Phase 6 empirical pilot verification on harness-arch-modernizer.

## Transferable lesson
- **cue**: when profiling monolith decomposition candidates across a large Python codebase
- **lesson**: Run deepen_cycle.py scan with --threshold 200 and record only relative src/ and plugins/ paths into system_map objects/ cards so decomposition priorities remain portable across machines.
- **evidence**: Read-only deepen_cycle.py scan detected 234 files >200 lines (top: src/harness/services/rea_toolkit.py at 1948 lines) and indexed into objects/_index.md cleanly.
