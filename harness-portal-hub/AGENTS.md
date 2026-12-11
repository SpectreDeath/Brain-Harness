# harness-portal-hub

Portal-Hub Universal Data, MCP & ACP/A2A Connector Harness (`domain=portal_and_connectors`, ICM form: `system_map`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `agora-mcp-workbench-architect`: [.agents/skills/agora-mcp-workbench-architect/SKILL.md](.agents/skills/agora-mcp-workbench-architect/SKILL.md)
- `dynamic-model-router`: [.agents/skills/dynamic-model-router/SKILL.md](.agents/skills/dynamic-model-router/SKILL.md)
- `structured-data-scout`: [.agents/skills/structured-data-scout/SKILL.md](.agents/skills/structured-data-scout/SKILL.md)
- `ai-file-analysis-agent`: [.agents/skills/ai-file-analysis-agent/SKILL.md](.agents/skills/ai-file-analysis-agent/SKILL.md)
- `agentwikis-router`: [.agents/skills/agentwikis-router/SKILL.md](.agents/skills/agentwikis-router/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
