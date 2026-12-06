```ascii
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL: electronics-bench-architect                                   │
│ Category: electronics_engineering / workbench                        │
│ Version: 1.0.0                                                       │
│ Invocation: /electronics-bench-architect                             │
│ Triggers: "electronics", "circuit", "mna", "pcb", "mosfet", "smd"    │
│ Requires: none (self-contained)                                      │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"            │
│ Target: Orchestrate circuit simulation, ERC, Circflow tools & DFM    │
└──────────────────────────────────────────────────────────────────────┘
```

# Electronics Bench Architect — Companion Summary Card

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Resource & Intake** | Match goal to local tool or curated site | Validated spec JSON | Schema bounded under budgets |
| **Stage 2: Safety Gates** | Verify ERC, Vgs gate drive & logic levels | ERC & safety verdicts | No unflagged thermal/voltage errors |
| **Stage 3: Simulation & DFM** | Solve MNA DC/AC/Transient & JLCPCB DFM | `elec_core.envelope/1` | Finite numeric outputs sealed with `ev:` |
| **Stage 4: Bundle & KG** | Pack `elecb:<sha256>` & project triples | `kg_triples/1` | Bundle integrity passes verification |

## Mandatory Invariants Checklist

- [ ] **Pure-Stdlib Core**: `_tools/elec_core/` runs offline with zero third-party packages.
- [ ] **Grounded Circuit Matrices**: Refuse circuits missing `GND` (`0`/`GND`).
