# Electronics Lab, Circuit MNA Simulation & PCB/BOM Design Harness (`harness-electronics-lab`)

## Mission

Provide a pure-stdlib local workbench and curated resource router inspired by *"These Websites are Goldmines for Electronics Engineers"* ([ToP Projects Compilation](https://youtu.be/f_xyAkqJ1gE)), combining passive schematic ERC, DC/AC Bode/Backward-Euler Transient MNA simulation, Circflow hardware utilities (SMD/EIA-96 decoder, logic-level shifter check, MOSFET gate-drive check, IC cross-references), EM/motor physics, synchronized multi-view checking, and PCB/BOM/enclosure DFM auditing into tamper-evident `elecb:<sha256>` bundles.

## Use Cases

- **Use Case 1 (Circflow Toolbox & Gate/Logic Safety):** Decode `472` / `01C` EIA-96 SMD markings and color bands, verify `3.3V` vs `5V` logic margins (`I2C`/`SPI`), catch linear-region MOSFET thermal hazards (`IRF540N` driven at `3.3V` -> recommend `AO3400A`/`SI2302`), size LED E24 resistors, and compute IPC-2221 trace widths.
- **Use Case 2 (Circuit Simulation, Physics & PCB-to-Enclosure Handoff):** Run passive schematic ERC (`missing GND`, `floating pin`, `LED without resistor`), solve DC operating points, AC Bode `-3dB` rolloffs, and Transient oscilloscope curves, simulate Faraday induction / transformers / induction motors, audit breadboard/schematic/PCB net parity, and verify JLCPCB DFM + parametric 3D enclosure dimensions.

## Out of Scope

- Do NOT use for Native ELF/PE binary disassembly or YARA reverse engineering (use `harness-reverse-engineering`)
- Do NOT use for Kubernetes manifest auditing or network port intrusion scanning (use `harness-cloud-k8s` or `harness-security-forensics`)
- Do NOT use for Unauthorized high-voltage mains actuation without hardware isolation and qualified bench supervision

## Quick Start

```powershell
python _tools/audit_docs.py
python -m pytest -vv tests
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py run-pipeline fixtures/elec_manifest.json --detail summary
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py resources --free-only --no-signup-only
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py usb-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py wifi-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dashboard --open
```

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `electronics-bench-architect` | [SKILL.md](.agents/skills/electronics-bench-architect/SKILL.md) | [CARD.md](.agents/skills/electronics-bench-architect/CARD.md) |
| `circuit-simulation-erc` | [SKILL.md](.agents/skills/circuit-simulation-erc/SKILL.md) | [CARD.md](.agents/skills/circuit-simulation-erc/CARD.md) |
| `circflow-hardware-toolbox` | [SKILL.md](.agents/skills/circflow-hardware-toolbox/SKILL.md) | [CARD.md](.agents/skills/circflow-hardware-toolbox/CARD.md) |
| `pcb-bom-enclosure-bridge` | [SKILL.md](.agents/skills/pcb-bom-enclosure-bridge/SKILL.md) | [CARD.md](.agents/skills/pcb-bom-enclosure-bridge/CARD.md) |
| `usb-wifi-device-bridge` | [SKILL.md](.agents/skills/usb-wifi-device-bridge/SKILL.md) | [CARD.md](.agents/skills/usb-wifi-device-bridge/CARD.md) |
