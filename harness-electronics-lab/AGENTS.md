# harness-electronics-lab

Electronics Engineering Bench, Circuit MNA Simulation, Circflow Toolbox & PCB/BOM Design Harness (`domain=electronics_engineering`, ICM form: `system_map`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & Video Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (4)
- `electronics-bench-architect`: [.agents/skills/electronics-bench-architect/SKILL.md](.agents/skills/electronics-bench-architect/SKILL.md)
- `circuit-simulation-erc`: [.agents/skills/circuit-simulation-erc/SKILL.md](.agents/skills/circuit-simulation-erc/SKILL.md)
- `circflow-hardware-toolbox`: [.agents/skills/circflow-hardware-toolbox/SKILL.md](.agents/skills/circflow-hardware-toolbox/SKILL.md)
- `pcb-bom-enclosure-bridge`: [.agents/skills/pcb-bom-enclosure-bridge/SKILL.md](.agents/skills/pcb-bom-enclosure-bridge/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Verify ERC (`erc-check`) and MOSFET/logic thresholds before recommending hardware hookups; never fabricate simulator metrics.
