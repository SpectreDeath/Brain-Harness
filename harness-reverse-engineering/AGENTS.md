# harness-reverse-engineering

Software Reverse Engineering & Obligation Verification Harness (`domain=reverse_engineering`, ICM form: `pipeline`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `rea-reverse-engineering`: [.agents/skills/rea-reverse-engineering/SKILL.md](.agents/skills/rea-reverse-engineering/SKILL.md)
- `reconstruction-obligation-ledger`: [.agents/skills/reconstruction-obligation-ledger/SKILL.md](.agents/skills/reconstruction-obligation-ledger/SKILL.md)
- `differential-facet-verifier`: [.agents/skills/differential-facet-verifier/SKILL.md](.agents/skills/differential-facet-verifier/SKILL.md)
- `epistemic-isnad-audit`: [.agents/skills/epistemic-isnad-audit/SKILL.md](.agents/skills/epistemic-isnad-audit/SKILL.md)
- `crafting-skills`: [.agents/skills/crafting-skills/SKILL.md](.agents/skills/crafting-skills/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
