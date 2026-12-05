# CLI Reference: `harness-context-economizer`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/token-economizer/scripts/ctx_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `audit-budgets <HARNESS_DIR>` | Audit `AGENTS.md` line caps, Rule 44 skill description budgets & markdown links. |
| `compress <LOG_FILE>` | Compress repeated/oversized tool observations deterministically via SmartCrusher. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `ctx_core.bundle/2` checksums and emit `ctx_core.kg_triples/1`. |
| `run-pipeline <MANIFEST>` | Run end-to-end budget audit, SmartCrusher compression & repomap packing. |
