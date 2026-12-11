# Portal-Hub Universal Data, MCP & ACP/A2A Connector Harness (`harness-portal-hub`)

## Mission

Serve as the single universal connector hub for all spawned harnesses: read-only ingestion across local storage, synced cloud drives, SQLite and external database/cloud-silo connectors, MCP JSON-RPC 2.0 server/sidecar/gateway bridges, and ACP/A2A agent-to-agent task handoffs sealed into ev:<sha256> and portalb:<sha256>.

## Use Cases

- **Use Case 1:** Connect local files, synced cloud drives (Google Drive/OneDrive/Dropbox), SQLite databases, and external DB/S3/GCS/REST silos into normalized, credential-redacted JSON envelopes consumable by any spawned harness.
- **Use Case 2:** Audit and route MCP JSON-RPC 2.0 servers/sidecars/gateways and ACP/A2A v1.0 agent-to-agent handoffs with hop-cycle guards, pre-pagination policy auth, and kg_triples/1 provenance.

## Out of Scope

- Do NOT use for Native ELF/PE binary disassembly or YARA malware analysis (use harness-reverse-engineering)
- Do NOT use for Electrical circuit MNA simulation or PCB DFM checks (use harness-electronics-lab)
- Do NOT use for Direct destructive SQL writes, unredacted credential export, or bypassing RBAC/auth policies

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `26aaa8f` |
| Spawn ID | `spawn-harness-portal-hub-1` |
| Graph Source | `brain-harness-portal-hub (skills=6)` |
| ICM Form | `system_map` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-portal-hub validate
harness dock run harness-portal-hub audit-docs
harness dock run harness-portal-hub icm-audit
harness dock run harness-portal-hub icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `agora-mcp-workbench-architect` | [SKILL.md](.agents/skills/agora-mcp-workbench-architect/SKILL.md) | [CARD.md](.agents/skills/agora-mcp-workbench-architect/CARD.md) |
| `dynamic-model-router` | [SKILL.md](.agents/skills/dynamic-model-router/SKILL.md) | [CARD.md](.agents/skills/dynamic-model-router/CARD.md) |
| `structured-data-scout` | [SKILL.md](.agents/skills/structured-data-scout/SKILL.md) | [CARD.md](.agents/skills/structured-data-scout/CARD.md) |
| `ai-file-analysis-agent` | [SKILL.md](.agents/skills/ai-file-analysis-agent/SKILL.md) | [CARD.md](.agents/skills/ai-file-analysis-agent/CARD.md) |
| `agentwikis-router` | [SKILL.md](.agents/skills/agentwikis-router/SKILL.md) | [CARD.md](.agents/skills/agentwikis-router/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-agora-workbench-connector-gateway-dispatcher` | Agora Workbench: Stateless MCP Gateway Policy Cascades & Dispatcher Pool Routing Strategies | `agent_orchestration` | `VERIFIED` |
| `ki_20260830_django_04` | Transactional Atomic Savepoint Stacks & Multi-Database Router Isolation | `data_engineering` | `VERIFIED` |
| `ki_audit_20260908_05` | OpenRouter KiloCode Header Coupling in Gateway Service | `security_and_forensics` | `VERIFIED` |
| `ki-agora-workbench-unified-state-graph-router` | Agora Workbench: Unified Workflow State Graph, Cross-Server Synthetic Bridge Edges & Router Skill Disambiguation | `agent_orchestration` | `VERIFIED` |
| `ki-shim-deterministic-first-allowlisted-command-router` | Shim: Deterministic-First Command Router, Closed Slash Allowlist & Mutating Classification | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260901_03` | Stateless MCP Scientific Bridge Isolation | `agent_orchestration` | `VERIFIED` |
