# Operations Runbook: `harness-electronics-lab`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [CLI Reference](CLI_REFERENCE.md)

## Routine Verification Commands
Run from `D:\GitHub\harnesses\harness-electronics-lab`:
```powershell
python _tools/audit_docs.py
python -m pytest -vv tests
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py run-pipeline fixtures/elec_manifest.json --html workbench.html --detail summary
```

## Budget & Safety Limits (`elec_core.io_guard.Budgets`)
- `max_nodes = 64`, `max_components = 256`, `max_time_steps = 5000`, `max_freq_points = 500`
- Every failure returns structured `TargetFailure` JSON on `stderr` and exits with code `2`.
