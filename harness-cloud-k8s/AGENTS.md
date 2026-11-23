# harness-cloud-k8s

Cloud Infrastructure & Kubernetes Drift Guardian Harness (`domain=infra_and_cloud`, ICM form: `record_library`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (3)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `cloud-infrastructure-architect`: [.agents/skills/cloud-infrastructure-architect/SKILL.md](.agents/skills/cloud-infrastructure-architect/SKILL.md)
- `kubernetes-drift-guardian`: [.agents/skills/kubernetes-drift-guardian/SKILL.md](.agents/skills/kubernetes-drift-guardian/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
