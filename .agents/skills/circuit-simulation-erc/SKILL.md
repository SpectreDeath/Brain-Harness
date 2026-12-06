---
name: circuit-simulation-erc
description: Run OpenBench/Repath-Lake/CRUMB-style schematic ERC, DC/AC Bode/Transient MNA simulations, Curvo/LabXchange EM physics, and SPICE .cir exports. Do not use for OSINT or software refactoring tasks.
---

# Circuit Simulation & ERC

Run pure-stdlib Modified Nodal Analysis and Electrical Rules Checks via `elec_cli.py`:
- `erc-check <circuit.json>`
- `sim-dc <circuit.json>`
- `sim-ac <circuit.json> --probe vout`
- `sim-transient <circuit.json> --probe vout --t-stop 0.002 --steps 400`
- `em-physics faraday_induction|transformer|induction_motor --params '{...}'`
- `export-spice <circuit.json>`

## Anti-Patterns
- **Floating Net Solve** — Never skip missing-GND or LED current-limiting ERC checks before MNA solving.
