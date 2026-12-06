```ascii
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL: circuit-simulation-erc                                        │
│ Category: electronics_engineering / simulation                       │
│ Version: 1.0.0                                                       │
│ Invocation: /circuit-simulation-erc                                  │
│ Triggers: "erc", "bode", "transient", "oscilloscope", "spice", "emf" │
│ Requires: none (self-contained)                                      │
│ Provides: "elec_dc_op", "elec_ac_bode", "elec_transient_scope"       │
│ Target: Passive ERC checks, MNA solvers, EM physics & SPICE export   │
└──────────────────────────────────────────────────────────────────────┘
```

# Circuit Simulation & ERC — Companion Summary Card

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Netlist ERC** | Verify GND, floating pins, LED Rs & sources | `elec_erc_audit` | Zero fatal wiring errors |
| **Stage 2: Steady-State DC** | Solve DC node voltages & resistor power | `elec_dc_op` | Non-singular MNA matrix solved |
| **Stage 3: AC & Transient** | Compute Bode `-3dB` & Backward-Euler scope | `ac_bode` / `transient_scope` | Waveforms bounded within budgets |
| **Stage 4: Physics & SPICE** | Model Faraday/motor slip & emit `.cir` | `elec_em_physics` / `.cir` | Equation terms verified |

## Mandatory Invariants Checklist

- [ ] **GND Reference Mandatory**: Reject floating circuits lacking `GND`/`0`.
- [ ] **No Fabricated Waveforms**: Report exact numerical outputs only.
