# Electronics Lab, Circuit MNA Simulation & PCB/BOM Design Harness (`harness-electronics-lab`)

## Mission

Provide a pure-stdlib local workbench and curated resource router inspired by *"These Websites are Goldmines for Electronics Engineers"* ([ToP Projects Compilation](https://youtu.be/f_xyAkqJ1gE)), combining passive schematic ERC, DC/AC Bode/Backward-Euler Transient MNA simulation, Circflow hardware utilities (SMD/EIA-96 decoder, logic-level shifter check, MOSFET gate-drive check, IC cross-references), EM/motor physics, synchronized multi-view checking, and PCB/BOM/enclosure DFM auditing into tamper-evident `elecb:<sha256>` bundles.

## Use Cases

- **Use Case 1 (Circflow Toolbox & Gate/Logic Safety):** Decode `472` / `01C` EIA-96 SMD markings and color bands, verify `3.3V` vs `5V` logic margins (`I2C`/`SPI`), catch linear-region MOSFET thermal hazards (`IRF540N` driven at `3.3V` -> recommend `AO3400A`/`SI2302`), size LED E24 resistors, and compute IPC-2221 trace widths.
- **Use Case 2 (Circuit Simulation, Physics & PCB-to-Enclosure Handoff):** Run passive schematic ERC (`missing GND`, `floating pin`, `LED without resistor`), solve DC operating points, AC Bode `-3dB` rolloffs, and Transient oscilloscope curves, simulate Faraday induction / transformers / induction motors, audit breadboard/schematic/PCB net parity, and verify JLCPCB DFM + parametric 3D enclosure dimensions.
- **Use Case 3 (Connected USB, Bluetooth & Wi-Fi Devices, Topology Map & Data Extraction):** Enumerate USB-Serial boards (`ESP32`, `RP2040 Pico`, `Arduino`, `FTDI`), scan nearby Bluetooth LE advertisements & Classic BT SPP COM ports (`bleak` WinRT GATT + `AF_BLUETOOTH` RFCOMM + `BTHPORT` registry), inspect/dump/write GATT characteristics, stream/send UART data (`pyserial`), inspect/dump Espressif flash (`esptool`), extract MicroPython filesystems (`mpremote`), scan Wi-Fi LAN (`mDNS`, `SSDP`, `ARP`, IoT TCP), map live 3-bus topologies (`device-map`), control smart devices (`Home Assistant`, `WLED`, `Shelly`, `Tasmota`, `MQTT`, `WebREPL`), and capture Raspberry Pi SSH dumps or `snap:<sha256>` snapshots.
- **Use Case 4 (Browser Workbench UI):** Launch the 6-tab localhost Workbench UI on `http://127.0.0.1:8766/` (`elec_cli.py dashboard --open`) with interactive SVG oscilloscope/Bode waveforms, Circflow sliders, clickable USB/Wi-Fi Device Network Map, and Data Extraction panel.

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
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py wifi-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py device-map --demo --svg demo_topology.svg
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py snapshot --demo --out-dir snapshots/demo
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dashboard --open
```

## Documentation Map

| Guide | Purpose |
|---|---|
| [Operational Contract](CONTEXT.md) | ICM `system_map` inputs, outputs, and non-fabrication boundaries |
| [Workbench UI & REST API](docs/WORKBENCH_UI.md) | Complete 6-tab Browser UI guide (`:8766` vs root `:8765`), clickable 3-bus network map, Bluetooth GATT/RFCOMM panel, extraction panel, and all 29 HTTP routes |
| [USB, Bluetooth & Wi-Fi Devices Guide](docs/USB_AND_WIFI_DEVICES.md) | `VID:PID` & BLE Company IDs, GATT UUIDs, RFCOMM SPP, mDNS/SSDP/MQTT/REST/WebREPL/RPi SSH protocols, network map, snapshots, firmware dumps, and `--confirm` safety gates |
| [Architecture](docs/ARCHITECTURE.md) | 6-layer module stack (`Layer 0`–`Layer 5`), `host_runner` seam, envelope schemas, and invariants |
| [CLI Reference](docs/CLI_REFERENCE.md) | All `37` `elec_cli.py` subcommands, JSON parameter schemas (`calc`/`em-physics`), and fixtures |
| [Worked Use Cases](docs/USE_CASES.md) | Step-by-step CLI and UI playbooks for ESP32/MOSFETs, MNA filters, DFM, Smart Home, and Pi |
| [Video Provenance](docs/PROVENANCE.md) | Mapping of all `11` tools from `https://youtu.be/f_xyAkqJ1gE` (`00:18`–`16:17`) |
| [Operations Runbook](docs/RUNBOOK.md) | Startup, hardware/driver troubleshooting, budgets, and full verification gates |

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `electronics-bench-architect` | [SKILL.md](.agents/skills/electronics-bench-architect/SKILL.md) | [CARD.md](.agents/skills/electronics-bench-architect/CARD.md) |
| `circuit-simulation-erc` | [SKILL.md](.agents/skills/circuit-simulation-erc/SKILL.md) | [CARD.md](.agents/skills/circuit-simulation-erc/CARD.md) |
| `circflow-hardware-toolbox` | [SKILL.md](.agents/skills/circflow-hardware-toolbox/SKILL.md) | [CARD.md](.agents/skills/circflow-hardware-toolbox/CARD.md) |
| `pcb-bom-enclosure-bridge` | [SKILL.md](.agents/skills/pcb-bom-enclosure-bridge/SKILL.md) | [CARD.md](.agents/skills/pcb-bom-enclosure-bridge/CARD.md) |
| `usb-wifi-device-bridge` | [SKILL.md](.agents/skills/usb-wifi-device-bridge/SKILL.md) | [CARD.md](.agents/skills/usb-wifi-device-bridge/CARD.md) |
