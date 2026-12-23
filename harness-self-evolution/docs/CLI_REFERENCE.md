# CLI Reference: `harness-self-evolution`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/harness-compass/scripts/evo_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `diagnose-harness <DIR>` | Audit a harness workspace against the 5-part architecture and 4 behavioral gates. |
| `eval-compass <CANDIDATES_JSON>` | Rank evolutionary mutations under Compass generalization and R3 regression vetoes. |
| `reflect <TRAJECTORIES_JSON>` | Mine recurring error motifs and stage non-auto-adopted proposal drafts. |
| `check-traps <GATE_JSON>` | Block retries of killed mechanisms unless why `reason_died` no longer holds is named. |
| `fork-round <ROUND_JSON>` | Plan a Fork-and-Flush diversity round from lane scores, misses, and dead-end traps. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `evo_core.bundle/2` checksums and emit `evo_core.kg_triples/1`. |
| `meta-promote <SPEC_JSON>` | Compare candidate vs incumbent trials under the blended dense score, `min_delta`, and held-out leakage guard. |
| `repair-toolcall <PAYLOAD_FILE>` | Deterministically salvage fenced, trailing-comma, or truncated tool-call JSON payloads. |
| `index-history <ARCHIVE_DIR>` | Index prior candidate code, scores, and failure trace clues for Meta-Harness filesystem search. |
| `audit-rollback-safety <SPEC_JSON>` | Verify external git `alternates` snapshot isolation, `core.fsmonitor=false`, and conflict guards for autonomous trials. |
| `grove-lesson <CORRECTION_JSON>` | Parse correction record(s) into inert, non-executable Grove lesson records (data only). |
| `grove-propose <SPEC_JSON>` | Propose a tool-instruction revision from a prior revision snapshot and Grove lesson records. |
| `grove-ab-test <SPEC_JSON>` | Evaluate a Grove revision proposal on unseen held-out examples gated on Student-t CI lower bound. |
| `grove-rollback <STATE_JSON>` | Roll back an active Grove tool-instruction revision to its prior snapshot with provenance reason. |
| `grove-cycle <MANIFEST>` | Run an end-to-end Grove cycle emitting `evo_core.pipeline_report/1`, `bundle/2`, and `kg_triples/1`. |
| `run-pipeline <MANIFEST>` | Run end-to-end diagnostics, Compass+R3, reflection, and bundle pipeline. |
