# harness-osint

OSINT Investigations, Public Record Discovery & Multi-Channel Attribution Harness (`domain=open_source_intelligence`, ICM form: `record_library`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `agent-reach-browser-bridge`: [.agents/skills/agent-reach-browser-bridge/SKILL.md](.agents/skills/agent-reach-browser-bridge/SKILL.md)
- `discovery-index-scout`: [.agents/skills/discovery-index-scout/SKILL.md](.agents/skills/discovery-index-scout/SKILL.md)
- `youtube-transcript-fetcher`: [.agents/skills/youtube-transcript-fetcher/SKILL.md](.agents/skills/youtube-transcript-fetcher/SKILL.md)
- `structured-data-scout`: [.agents/skills/structured-data-scout/SKILL.md](.agents/skills/structured-data-scout/SKILL.md)
- `epistemic-isnad-audit`: [.agents/skills/epistemic-isnad-audit/SKILL.md](.agents/skills/epistemic-isnad-audit/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
