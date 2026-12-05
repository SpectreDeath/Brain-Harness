# CLI Reference: `harness-runtime-governor`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/shim-harness-governor/scripts/gov_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `audit-session <SESSION_JSONL>` | Validate branchable session DAG and repair orphaned tool calls. |
| `check-permissions <REQUESTS_JSON>` | Audit tool/path requests against 4-tier permissions and path-jail rules. |
| `audit-review <REVIEW_JSON>` | Verify 5-stage Elephant-Goldfish review and 6-layer context stack budgets. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `gov_core.bundle/2` checksums and emit `gov_core.kg_triples/1`. |
| `run-pipeline <MANIFEST>` | Run end-to-end session, sandbox, skill precedence, and review pipeline. |
