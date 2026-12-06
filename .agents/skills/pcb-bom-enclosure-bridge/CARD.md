```ascii
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL: pcb-bom-enclosure-bridge                                      │
│ Category: electronics_engineering / pcb_and_bom                      │
│ Version: 1.0.0                                                       │
│ Invocation: /pcb-bom-enclosure-bridge                                │
│ Triggers: "pcb", "dfm", "jlcpcb", "bom", "enclosure", "multiview"    │
│ Requires: none (self-contained)                                      │
│ Provides: "elec_multiview_sync", "elec_bom_dfm", "video_resources"   │
│ Target: Multi-view net parity, fab DFM rules & enclosure dimensions  │
└──────────────────────────────────────────────────────────────────────┘
```

# PCB, BOM & Enclosure Bridge — Companion Summary Card

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: View Parity** | Diff breadboard vs schematic vs PCB nets | `elec_multiview_sync` | Zero missing refdes or net mismatches |
| **Stage 2: Fab DFM Check** | Validate trace >= 0.127mm & drill >= 0.30mm | `dfm_violations` | Zero unsupported fab stack violations |
| **Stage 3: BOM & Stock Risk** | Sum unit board cost & flag low stock | `bom_summary` | Alternate sourcing notes attached |
| **Stage 4: Enclosure Fit** | Compute wall/clearance/M3 boss envelope | `enclosure_spec` | Component height clearance verified |

## Mandatory Invariants Checklist

- [ ] **Minimum Fab Clearances**: Enforce 0.127mm trace/space & 0.30mm drill minimums.
- [ ] **Synchronized Views**: Flag any pin divergence between breadboard, schematic & PCB.
