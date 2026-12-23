# Portal-Hub Universal Data, MCP & ACP/A2A Connector Harness (`harness-portal-hub`)

## Mission

Serve as the single universal connector hub for all spawned harnesses: live read-only ingestion for local files (incl. synced local cloud-drive paths) and SQLite; audit/spec-only evaluators for external DB (PostgreSQL/MySQL), object-store (S3/GCS), REST/GraphQL, MCP JSON-RPC 2.0, and ACP/A2A handoffs sealed into ev:<sha256> and portalb:<sha256>.

## Use Cases

- **Use Case 1:** Connect local files (incl. synced local cloud-drive paths) and SQLite databases live read-only into normalized, credential-redacted JSON envelopes consumable by any spawned harness. External DB (PostgreSQL/MySQL), object-store (S3/GCS), REST, GraphQL, and MCP connector families are **audit/spec-only** (not live connectors).
- **Use Case 2:** Audit and route MCP JSON-RPC 2.0 servers/sidecars/gateways and ACP/A2A v1.0 agent-to-agent handoffs with hop-cycle guards, pre-pagination policy auth, and kg_triples/1 provenance.
- **External MCP Gateway (Connect in Place):** `connections.json` declares `conn:kuku-remote` (`kind: "mcp_gateway"`, `in_place: true`, `vendored: false`, upstream `https://github.com/kukuvm/kuku-remote`) with fail-closed loopback/bounds/quarantine checks and typed `mcp_gateway/1` port emission (`bind-mcp` / `adapt --output-port mcp_gateway/1`). Health checks are non-mutating and honestly report `unreachable` when no local gateway is listening on `127.0.0.1:17581`.

## Out of Scope

- Do NOT use for Native ELF/PE binary disassembly or YARA malware analysis (use harness-reverse-engineering)
- Do NOT use for Electrical circuit MNA simulation or PCB DFM checks (use harness-electronics-lab)
- Do NOT use for Direct destructive SQL writes, unredacted credential export, or bypassing RBAC/auth policies

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `26aaa8f` |
| Spawn ID | `spawn-harness-portal-hub-1` |
| Graph Source | `brain-harness-portal-hub (skills=5)` |
| ICM Form | `system_map` |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py run-pipeline fixtures/default_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `agora-mcp-workbench-architect` | [SKILL.md](.agents/skills/agora-mcp-workbench-architect/SKILL.md) | [CARD.md](.agents/skills/agora-mcp-workbench-architect/CARD.md) |
| `dynamic-model-router` | [SKILL.md](.agents/skills/dynamic-model-router/SKILL.md) | [CARD.md](.agents/skills/dynamic-model-router/CARD.md) |
| `structured-data-scout` | [SKILL.md](.agents/skills/structured-data-scout/SKILL.md) | [CARD.md](.agents/skills/structured-data-scout/CARD.md) |
| `ai-file-analysis-agent` | [SKILL.md](.agents/skills/ai-file-analysis-agent/SKILL.md) | [CARD.md](.agents/skills/ai-file-analysis-agent/CARD.md) |
| `agentwikis-router` | [SKILL.md](.agents/skills/agentwikis-router/SKILL.md) | [CARD.md](.agents/skills/agentwikis-router/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-agora-workbench-connector-gateway-dispatcher` | Agora Workbench: Stateless MCP Gateway Policy Cascades & Dispatcher Pool Routing Strategies | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
| `ki_20260830_django_04` | Transactional Atomic Savepoint Stacks & Multi-Database Router Isolation | `data_engineering` | `IMPORTED_UNVERIFIED` |
| `ki_audit_20260908_05` | OpenRouter KiloCode Header Coupling in Gateway Service | `security_and_forensics` | `IMPORTED_UNVERIFIED` |
| `ki-agora-workbench-unified-state-graph-router` | Agora Workbench: Unified Workflow State Graph, Cross-Server Synthetic Bridge Edges & Router Skill Disambiguation | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
| `ki-shim-deterministic-first-allowlisted-command-router` | Shim: Deterministic-First Command Router, Closed Slash Allowlist & Mutating Classification | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260901_03` | Stateless MCP Scientific Bridge Isolation | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
