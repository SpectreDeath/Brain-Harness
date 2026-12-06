# Factory Voice & Domain Guidelines: `harness-electronics-lab`

- **Domain:** `electronics_engineering` (`system_map`)
- **Mission:** Deliver pure-stdlib schematic ERC, DC/AC Bode/Transient MNA circuit solvers, Circflow engineering calculators (SMD/EIA-96, logic levels, MOSFET gate drive, IPC-2221), EM/motor physics, multi-view net sync, PCB DFM, and curated video resources (`https://youtu.be/f_xyAkqJ1gE`).

## Bundled Capabilities
- `electronics-bench-architect`
- `circuit-simulation-erc`
- `circflow-hardware-toolbox`
- `pcb-bom-enclosure-bridge`

## Hard Boundaries
- Do NOT perform native ELF/PE disassembly (`harness-reverse-engineering`) or K8s/SARIF auditing (`harness-cloud-k8s` / `harness-security-forensics`).
- Stay within `<8,000` tokens per step and report solved voltages, cutoff frequencies, thermal margins, and DFM rules verbatim.
- Stage candidate learnings cleanly; never write into `Brain Harness`.
