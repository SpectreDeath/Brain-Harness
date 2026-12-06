---
schema: "harness_card/1"
name: "harness-electronics-lab"
domain: "electronics_engineering"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/electronics-bench-architect/scripts/elec_cli.py"
capabilities: ["circuit_mna_simulation", "schematic_erc_check", "smd_eia96_decoding", "logic_level_shifter_check", "mosfet_gate_drive_check", "component_cross_reference", "em_physics_motor_sim", "pcb_dfm_bom_audit", "multiview_eda_sync", "electronics_video_resources", "usb_serial_device_bridge", "bluetooth_ble_gatt_bridge", "wifi_iot_mqtt_rpi_bridge", "device_snapshot_extraction"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-reverse-engineering", "harness-security-forensics"]
invariants: ["Ground & Matrix Safety", "Pure-Stdlib Core Seam", "Interface & FET Margin Honesty"]
---

```ascii
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-electronics-lab                                                                                                                                                                                              │
│ Category: electronics_engineering                                                                                                                                                                                           │
│ Version: 1.0.0                                                                                                                                                                                                              │
│ Invocation: python .agents/skills/electronics-bench-architect/scripts/elec_cli.py                                                                                                                                           │
│ Triggers: "electronics", "circuit", "mna", "bode", "transient", "erc", "mosfet", "smd"                                                                                                                                      │
│ Requires: "json/any"                                                                                                                                                                                                        │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                                                                                                   │
│ Target: Simulate electrical circuits (DC/AC Bode/Transient MNA), run schematic ERC, compute Circflow SMD/logic/MOSFET/trace engineering checks, model EM/motor physics, and verify multi-view PCB/BOM DFM & enclosure fits. │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Electronics Lab, Circuit MNA Simulation & PCB/BOM Design Harness (`harness-electronics-lab`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Simulate electrical circuits (DC/AC Bode/Transient MNA), run schematic ERC, compute Circflow SMD/logic/MOSFET/trace engineering checks, model EM/motor physics, and verify multi-view PCB/BOM DFM & enclosure fits.
- **Epistemic Stance:** Equations and MNA matrix solves first: never invent cutoff frequencies, gate-drive saturation safety, or PCB clearances; every solver output seals inputs/hashes into ev:<sha256> and elecb:<sha256>.
- **ICM Form:** `system_map` | **Core Package:** `elec_core`

### Use Cases

- **Use Case 1 (Circflow Toolbox & Gate/Logic Safety):** Decode `472` / `01C` EIA-96 SMD markings and color bands, verify `3.3V` vs `5V` logic margins (`I2C`/`SPI`), catch linear-region MOSFET thermal hazards (`IRF540N` driven at `3.3V` -> recommend `AO3400A`/`SI2302`), size LED E24 resistors, and compute IPC-2221 trace widths.
- **Use Case 2 (Circuit Simulation, Physics & PCB-to-Enclosure Handoff):** Run passive schematic ERC (`missing GND`, `floating pin`, `LED without resistor`), solve DC operating points, AC Bode `-3dB` rolloffs, and Transient oscilloscope curves, simulate Faraday induction / transformers / induction motors, audit breadboard/schematic/PCB net parity, and verify JLCPCB DFM + parametric 3D enclosure dimensions.
- **Use Case 3 (Connected USB, Bluetooth & Wi-Fi Devices, Topology Map & Data Extraction):** Enumerate USB-Serial boards (`ESP32`, `RP2040 Pico`, `Arduino`, `FTDI`), scan nearby Bluetooth LE advertisements & Classic BT SPP COM ports (`bleak` WinRT GATT + `AF_BLUETOOTH` RFCOMM + `BTHPORT` registry), inspect/dump/write GATT characteristics, stream/send UART data (`pyserial`), inspect/dump Espressif flash (`esptool`), extract MicroPython filesystems (`mpremote`), scan Wi-Fi LAN (`mDNS`, `SSDP`, `ARP`, IoT TCP), map live 3-bus topologies (`device-map`), control smart devices (`Home Assistant`, `WLED`, `Shelly`, `Tasmota`, `MQTT`, `WebREPL`), and capture Raspberry Pi SSH dumps or `snap:<sha256>` snapshots.
- **Use Case 4 (Browser Workbench UI):** Launch the 6-tab localhost Workbench UI on `http://127.0.0.1:8766/` (`elec_cli.py dashboard --open`) with interactive SVG oscilloscope/Bode waveforms, Circflow sliders, clickable USB/Wi-Fi Device Network Map, and Data Extraction panel.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Select Resource or Intaking Netlist** | Load circuit JSON, view maps, PCB/BOM spec, or match user need to curated web resources | `validated_netlist_or_spec` | Bounded JSON validates cleanly against max_nodes and max_components |
| **Stage 2: Electrical Rules & Interface Safety Gate** | Run ERC (GND/floating/LED resistor), logic-level margins, and MOSFET Vgs check before sizing | `erc_and_safety_verdicts` | Zero unflagged ground, overvoltage, or ohmic-FET thermal hazards |
| **Stage 3: Quantitative MNA & DFM Solving** | Compute DC operating point, AC Bode -3dB curve, Transient Backward-Euler scope & JLCPCB DFM/enclosure sizing | `sealed_envelopes` | All analytical envelopes carry ev:<sha256> and finite numeric waveforms |
| **Stage 4: SPICE, Bundle & Knowledge Graph Handoff** | Pack elecb:<sha256> bundle, export SPICE .cir / workbench SVG HTML, and project kg_triples/1 | `kg_triples/1` | Bundle checksum and KG triples verified for downstream fusion |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/elec_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `resources` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py resources` | List websites & tools featured in the source YouTube video mapped to local elec_cli equivalents. |
| `smd-decode` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py smd-decode` | Decode SMD 3/4-digit, RKM, EIA-96 resistor markings, capacitor pF codes, or comma-separated color bands. |
| `logic-check` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py logic-check` | Verify digital VOH/VIH/VOL/VIL margins and recommend level shifters. |
| `mosfet-check` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mosfet-check` | Check whether an N-channel MOSFET is safely enhanced at v_drive or stuck in the ohmic region. |
| `calc` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py calc` | Run Circflow-inspired electronics calculators (LED E24 resistor, IPC-2221 trace width, 555 timer, etc.). |
| `cross-ref` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py cross-ref` | Compare parameters and surface alternate/drop-in electronics components. |
| `erc-check` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py erc-check` | Run BenchTwin/OpenBench Electrical Rules Check (missing GND, floating pins, LED resistor, voltage collisions). |
| `sim-dc` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py sim-dc` | Run pure-stdlib DC MNA operating point solver. |
| `sim-ac` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py sim-ac` | Run Repath-Lake-style AC frequency sweep returning Bode magnitude (dB), phase & -3dB cutoff. |
| `sim-transient` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py sim-transient` | Run OpenBench/CRUMB-style time-domain oscilloscope transient simulation (Backward Euler MNA). |
| `em-physics` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py em-physics` | Run Curvo Studio / LabXchange-style Faraday induction, transformer, or induction motor calculations. |
| `export-spice` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py export-spice` | Export standard SPICE .cir netlist from circuit JSON. |
| `multiview-sync` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py multiview-sync` | Verify breadboard, schematic & PCB net synchronization (DesignElectronics check). |
| `bom-dfm` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bom-dfm` | Run JLCPCB DFM design-rule audit, BOM cost/stock risk & parametric 3D enclosure sizing. |
| `inspect-bundle` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py inspect-bundle` | Verify elecb:<sha256> bundle and nested ev:<sha256> envelope checksums. |
| `kg-export` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py kg-export` | Export elec_core.kg_triples/1 from a bundle or envelope. |
| `run-pipeline` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py run-pipeline` | Run end-to-end passive electronics pipeline -> bundle/2 & kg_triples/1. |
| `device-tools` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py device-tools` | List USB/Serial and Wi-Fi agent protocols and tools (pyserial, esptool, mpremote, mDNS, MQTT, REST, SSH). |
| `usb-scan` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py usb-scan` | Discover connected USB-Serial/COM/PnP microcontrollers (ESP32, Pico, Arduino, FTDI, ST-Link). |
| `serial-io` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py serial-io` | Read UART telemetry lines or send a confirm-gated TX line over USB serial. |
| `esp-info` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py esp-info` | Read-only Espressif ESP32/ESP8266 ROM bootloader inspection via esptool. |
| `mpremote-run` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mpremote-run` | Inspect or run commands on MicroPython USB boards (ESP32, Pico) via mpremote. |
| `wifi-scan` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py wifi-scan` | Discover Wi-Fi/LAN IoT devices via pure-stdlib mDNS, SSDP & TCP service probes. |
| `bt-scan` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-scan` | Scan nearby Bluetooth LE advertisements (bleak) & paired Classic/SPP COM devices. |
| `bt-gatt` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-gatt` | Inspect BLE GATT services & characteristics (optionally dumping all readable values). |
| `bt-char` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-char` | Read or confirm-gated write a single BLE GATT characteristic. |
| `bt-rfcomm` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-rfcomm` | Connect to a Classic Bluetooth SPP / RFCOMM channel (listen-only by default). |
| `device-map` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py device-map` | Build navigable USB + Bluetooth + Wi-Fi device topology graph and optional SVG map. |
| `mqtt-sub` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mqtt-sub` | Subscribe read-only to an MQTT v3.1.1 broker topic. |
| `mqtt-pub` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mqtt-pub` | Publish a confirm-gated MQTT v3.1.1 message to an IoT broker. |
| `smart-device` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py smart-device` | Inspect or actuate WLED, Shelly, Tasmota, Home Assistant & Klipper Moonraker REST endpoints. |
| `webrepl` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py webrepl` | Execute MicroPython WebREPL commands over Wi-Fi WebSocket (:8266). |
| `rpi-exec` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py rpi-exec` | Query Raspberry Pi telemetry presets or run confirm-gated SSH commands. |
| `snapshot` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py snapshot` | Capture a sealed hardware/network snapshot across USB, Bluetooth, Wi-Fi, Topology Map, Smart Home & Raspberry Pi. |
| `dump-firmware` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-firmware` | Extract read-only ESP32/8266 flash dump via esptool or inspect an existing .bin (0xE9 headers, 0xAA50 partitions, SHA-256). |
| `dump-system` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-system` | Extract read-only Raspberry Pi system dump, MicroPython FS, BLE GATT dump, Smart Home backup, or UART capture. |
| `dashboard` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dashboard` | Launch interactive localhost Electronics Workbench & Device Control browser UI. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse circuit/BOM/resource triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Run formal SHACL-AF / PROV-O policy audit over BOM & safety triples |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Native binary and firmware disassembly belong to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `k8s_rbac_audit`** — Kubernetes manifest and cluster RBAC auditing belong to harness-cloud-k8s. (Delegate to `harness-cloud-k8s`)
- **Do NOT use for `network_forensics`** — Security forensics and SARIF correlation belong to harness-security-forensics. (Delegate to `harness-security-forensics`)

## Mandatory Invariants Checklist

- [ ] **Ground & Matrix Safety**: Refuse singular/floating MNA matrices or circuits lacking GND ('0'/'GND') before returning numerical voltages.
- [ ] **Pure-Stdlib Core Seam**: Keep _tools/elec_core purely Python stdlib with zero third-party or harness.* imports.
- [ ] **Interface & FET Margin Honesty**: Flag 5V->3.3V overvoltage and Vgs < Vgs_full linear-region MOSFET heating explicitly.
