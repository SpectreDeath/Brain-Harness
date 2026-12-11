# harness-ml-ops

ML Ops, Neural Calculus, Sparse TopK, Survival & Model Sizing Harness (`domain=machine_learning`, ICM form: `pipeline`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `neural-network-from-scratch`: [.agents/skills/neural-network-from-scratch/SKILL.md](.agents/skills/neural-network-from-scratch/SKILL.md)
- `deepselect-topk-optimizer`: [.agents/skills/deepselect-topk-optimizer/SKILL.md](.agents/skills/deepselect-topk-optimizer/SKILL.md)
- `survival-analysis`: [.agents/skills/survival-analysis/SKILL.md](.agents/skills/survival-analysis/SKILL.md)
- `hf-datasets-engineer`: [.agents/skills/hf-datasets-engineer/SKILL.md](.agents/skills/hf-datasets-engineer/SKILL.md)
- `compute-model-assessor`: [.agents/skills/compute-model-assessor/SKILL.md](.agents/skills/compute-model-assessor/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
