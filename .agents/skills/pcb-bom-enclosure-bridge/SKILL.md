---
name: pcb-bom-enclosure-bridge
description: Verify DesignElectronics multi-view net parity, audit JLCPCB PCB DFM/BOM risks, size Tinkered-style 3D enclosures, and route to curated video web tools. Do not use for cloud IaC or malware analysis.
---

# PCB, BOM & Enclosure Bridge

Executes multi-stage hardware handoff checks:
- `multiview-sync <views.json>` — verify breadboard, schematic & PCB pins/nets match identically
- `bom-dfm <spec.json>` — audit 5mil trace/space, 0.3mm drill, BOM unit cost/stock risk & parametric M3 enclosure outer envelope
- `resources [--free-only] [--no-signup-only]` — query curated tools from `https://youtu.be/f_xyAkqJ1gE`

## Anti-Patterns
- **Cross-View Pin Drift** — Never release Gerbers when breadboard, schematic, and PCB pin-net maps diverge.
