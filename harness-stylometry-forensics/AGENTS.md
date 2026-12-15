# harness-stylometry-forensics

Stylometric Authorship, Watermark & Rhetorical Veracity Forensics Harness (`domain=linguistic_and_stylometric_forensics`, ICM form: `record_library`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Architecture & CLI: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (4)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `stylometric-authorship-forensics`: [.agents/skills/stylometric-authorship-forensics/SKILL.md](.agents/skills/stylometric-authorship-forensics/SKILL.md)
- `synthetic-watermark-veracity`: [.agents/skills/synthetic-watermark-veracity/SKILL.md](.agents/skills/synthetic-watermark-veracity/SKILL.md)
- `rhetorical-contradiction-audit`: [.agents/skills/rhetorical-contradiction-audit/SKILL.md](.agents/skills/rhetorical-contradiction-audit/SKILL.md)

## Domain Rules
- Read [CONTEXT.md](CONTEXT.md) before running any stage; stay within `<8,000` tokens per step.
- Treat authorship, watermark Z-score, and rhetorical metrics as probabilistic signals, never definitive legal proof.
- Operate strictly offline with zero network downloads and zero writes outside bounded artifact outputs.
