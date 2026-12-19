# CLI Reference: `harness-swarm-orchestrator`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/orca-orchestrator/scripts/swarm_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `schedule-turns <TASKS_JSON>` | Audit multi-bot worktree leases, hop-depth bounds, and Orca FIFO settlements. |
| `vote-consensus <BALLOTS_JSON>` | Compute Borda, Condorcet pairwise winner, and Plurality consensus outcomes. |
| `backprop-dag <DAG_JSON>` | Run momentum-smoothed reverse-topological textual gradient propagation. |
| `vote-independent <BALLOTS_JSON>` | Collapse correlated same-provider model voters into one effective voice before Borda/Condorcet voting. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `swarm_core.bundle/2` checksums and emit `swarm_core.kg_triples/1`. |
| `run-pipeline <MANIFEST>` | Run end-to-end scheduling, consensus voting, backprop, and bundling pipeline. |
