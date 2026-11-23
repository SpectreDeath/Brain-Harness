# harness-memory-graph

Bi-Temporal Memory Graph, OKF & Epistemic Lifecycle Harness (`domain=memory_and_epistemics`, ICM form: `context_map`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (5)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `graphiti-zep-memory-governor`: [.agents/skills/graphiti-zep-memory-governor/SKILL.md](.agents/skills/graphiti-zep-memory-governor/SKILL.md)
- `ebbinghaus-memory-governor`: [.agents/skills/ebbinghaus-memory-governor/SKILL.md](.agents/skills/ebbinghaus-memory-governor/SKILL.md)
- `okf-memory-governor`: [.agents/skills/okf-memory-governor/SKILL.md](.agents/skills/okf-memory-governor/SKILL.md)
- `epistemic-memory-lifecycle`: [.agents/skills/epistemic-memory-lifecycle/SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
