# harness-repo-distiller

Repository & Trajectory Distiller Harness (`domain=knowledge_distillation`, ICM form: `knowledge_bundle`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `repo-triad-forge`: [.agents/skills/repo-triad-forge/SKILL.md](.agents/skills/repo-triad-forge/SKILL.md)
- `epistemic-isnad-audit`: [.agents/skills/epistemic-isnad-audit/SKILL.md](.agents/skills/epistemic-isnad-audit/SKILL.md)
- `brain-artifact-miner`: [.agents/skills/brain-artifact-miner/SKILL.md](.agents/skills/brain-artifact-miner/SKILL.md)
- `conversation-trajectory-miner`: [.agents/skills/conversation-trajectory-miner/SKILL.md](.agents/skills/conversation-trajectory-miner/SKILL.md)
- `epistemic-memory-lifecycle`: [.agents/skills/epistemic-memory-lifecycle/SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
