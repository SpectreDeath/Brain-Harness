---
name: electronics-bench-architect
description: Orchestrate electronics resource routing, schematic ERC, MNA simulation, Circflow hardware checks, and PCB DFM bundles via elec_core. Do not use for binary disassembly or Kubernetes audits.
---

# Electronics Bench Architect

Use `.agents/skills/electronics-bench-architect/scripts/elec_cli.py` to execute deterministic electronics workflows and route engineers to the best tool from `https://youtu.be/f_xyAkqJ1gE` or run local pure-stdlib equivalents.

## Workflow
1. Check matching web resources (`elec_cli.py resources`) alongside local solvers.
2. Run hardware safety gates (`mosfet-check`, `logic-check`, `erc-check`) before simulating or ordering PCBs.
3. Solve DC/AC/Transient behavior (`sim-dc`, `sim-ac`, `sim-transient`) or EM physics (`em-physics`).
4. Validate multi-view net parity (`multiview-sync`), JLCPCB DFM + enclosure clearances (`bom-dfm`), or execute `run-pipeline`.

## Anti-Patterns
- **Unverified Fabrication** — Never invent cutoff frequencies or gate-drive safety margins before running the solver.
