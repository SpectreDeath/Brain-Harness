```ascii
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL: circflow-hardware-toolbox                                     │
│ Category: electronics_engineering / toolbox                          │
│ Version: 1.0.0                                                       │
│ Invocation: /circflow-hardware-toolbox                               │
│ Triggers: "smd", "eia-96", "mosfet", "vgs", "logic level", "i2c"     │
│ Requires: none (self-contained)                                      │
│ Provides: "elec_smd_decode", "elec_logic_levels", "elec_mosfet"      │
│ Target: Hardware calculators, FET gate checks & IC cross-references    │
└──────────────────────────────────────────────────────────────────────┘
```

# Circflow Hardware Toolbox — Companion Summary Card

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Decode Marking** | Resolve SMD 3/4-digit, EIA-96 & color bands | `elec_smd_decode` | Exact resistance/capacitance decoded |
| **Stage 2: Verify Interfaces** | Check VOH/VIH/VOL/VIL & I2C/SPI shifters | `elec_logic_levels` | Overvoltage or threshold risks flagged |
| **Stage 3: Gate-Drive Check** | Compare Vgs against Vth & Vgs_full ratings | `elec_mosfet_gate_drive` | Linear/ohmic thermal hazards blocked |
| **Stage 4: Calculate & Alternate** | Run E24/IPC-2221 sizing & cross-refs | `elec_calculator` | Standard values & drop-ins verified |

## Mandatory Invariants Checklist

- [ ] **No Ohmic Guessing**: Flag `v_drive < vgs_full_v` whenever MOSFET is only partially enhanced.
- [ ] **Overvoltage Disclosure**: Flag `driver_vcc > receiver_vmax_in` explicitly.
