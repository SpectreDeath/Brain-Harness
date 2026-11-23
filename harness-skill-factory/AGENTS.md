# harness-skill-factory

Skill Authoring & Statistical Assurance Harness (`domain=meta_skills`, ICM form: `pipeline`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (4)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `crafting-skills`: [.agents/skills/crafting-skills/SKILL.md](.agents/skills/crafting-skills/SKILL.md)
- `agent-skills-architect`: [.agents/skills/agent-skills-architect/SKILL.md](.agents/skills/agent-skills-architect/SKILL.md)
- `skill-eval-assurance-runner`: [.agents/skills/skill-eval-assurance-runner/SKILL.md](.agents/skills/skill-eval-assurance-runner/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
