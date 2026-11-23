# harness-literature-media-forge

Books, Technical Literature & Multimedia-to-Skill / Knowledge Vault Forge Harness (`domain=knowledge_distillation`, ICM form: `knowledge_bundle`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `book-to-skill-forge`: [.agents/skills/book-to-skill-forge/SKILL.md](.agents/skills/book-to-skill-forge/SKILL.md)
- `deep-skill-forge`: [.agents/skills/deep-skill-forge/SKILL.md](.agents/skills/deep-skill-forge/SKILL.md)
- `multimedia-intelligence-forge`: [.agents/skills/multimedia-intelligence-forge/SKILL.md](.agents/skills/multimedia-intelligence-forge/SKILL.md)
- `media-to-vault-pipeline`: [.agents/skills/media-to-vault-pipeline/SKILL.md](.agents/skills/media-to-vault-pipeline/SKILL.md)
- `epistemic-memory-lifecycle`: [.agents/skills/epistemic-memory-lifecycle/SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
