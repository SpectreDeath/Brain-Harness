# Operations Runbook: `harness-portal-hub`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Provenance](PROVENANCE.md)

## Lifecycle & Inspection

```powershell
harness dock inspect .
harness dock list
```

## Verification

All commands below run either from `Brain Harness` or directly inside this harness directory (invoke Prime `.venv\Scripts\harness.exe` if `harness` is not on global `PATH`):

```powershell
harness dock run harness-portal-hub validate
harness dock run harness-portal-hub audit-docs
harness dock run harness-portal-hub icm-audit
harness dock run harness-portal-hub icm-links
harness icm audit .
harness icm links .
harness icm quotes .
harness spawn check-drift .
```

## Re-Materializing From Prime

When upstream skills or docs change on `Brain Harness`, run `harness spawn review` first to verify the canonical SHA-256 digest before running `harness spawn run --materialize ... --approve-dock`.

## Merge-Back & Adoption

1. Stage candidate insights only with empirical evidence:
   `harness spawn propose <SPAWN_ID> --task-id <TASK> --cue "..." --lesson "..." --evidence "..."`
2. Review and explicitly approve or reject from Prime:
   `harness spawn adopt <PROPOSAL_ID>` or `harness spawn reject <PROPOSAL_ID>`

## CLI Quick Reference

Entrypoint: `.agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py`

- **Data & SQL Portals:** `fetch-source <PATH>`, `query-sqlite <DB> --sql "..."`, `audit-connector <SPEC>`, `fetch-http <URL> [--allow-host HOST] [--graphql QUERY]`
- **MCP & ACP/A2A Bridges:** `audit-mcp <SPEC>` (with `semantic_layer_mode` anti-tool-bloat, raw OpenAPI & bypass guards), `mcp-frame <METHOD>`, `mcp-call --transport stdio|streamable_http --method ...`, `validate-agent-card <CARD>`, `route-acp <HANDOFF>`, `acp-dispatch <HANDOFF>`
- **Typed Kinetic Action Gate & Bundles:** `audit-actions <CATALOG>`, `eval-action <CALL> --catalog <CATALOG>`, `register-portal <NAME> --kind ... --uri ...`, `list-portals`, `run-pipeline <MANIFEST>`, `inspect-bundle <BUNDLE>`, `kg-export <BUNDLE>`
- **Profile-Scoped Secret Isolation (`portal_core`):** `ProfileSecretStore` (`allow_global_fallback = False`, `no_per_turn_memoization = True`, fail-closed profile resolution, scrubbed error messages) and `audit_profile_secret_scope` (detecting cross-profile fallback, per-turn memoization, missing required keys, and unscrubbed secrets in error logs).

> **Guardrail:** Never silently auto-adopt child learnings and never raw `git merge` a trimmed domain harness branch into `Brain Harness` `main`.
