# harness-repo-plugin-forge

Foreign Repository Ingestion, 4-Axis Audit & Sandboxed Plugin Forge Harness (`domain=plugin_engineering`, ICM form: `pipeline`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `external-repo-bridge-forge`: [.agents/skills/external-repo-bridge-forge/SKILL.md](.agents/skills/external-repo-bridge-forge/SKILL.md)
- `repo-to-plugin-forge`: [.agents/skills/repo-to-plugin-forge/SKILL.md](.agents/skills/repo-to-plugin-forge/SKILL.md)
- `deep-repo-auditor`: [.agents/skills/deep-repo-auditor/SKILL.md](.agents/skills/deep-repo-auditor/SKILL.md)
- `repo-reader`: [.agents/skills/repo-reader/SKILL.md](.agents/skills/repo-reader/SKILL.md)
- `crafting-skills`: [.agents/skills/crafting-skills/SKILL.md](.agents/skills/crafting-skills/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
