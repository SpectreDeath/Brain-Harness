# Workbench UI & HTTP API Reference: `harness-electronics-lab`

Links: [README](../README.md) | [USB & Wi-Fi Devices Guide](USB_AND_WIFI_DEVICES.md) | [Architecture](ARCHITECTURE.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

`harness-electronics-lab` ships with an offline-capable, pure-stdlib dark-mode browser UI ([`dashboard.py`](../_tools/elec_core/dashboard.py)) bound strictly to loopback (`127.0.0.1`, `localhost`, or `::1`).

---

## 1. Two Dashboards in This Repository

| Dashboard | Default URL | Launch Command | Working Directory | Purpose |
|---|---|---|---|---|
| **Electronics Workbench & Device UI** | `http://127.0.0.1:8766/` | `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dashboard --open` | `D:\GitHub\harnesses\harness-electronics-lab` | Interactive MNA circuit simulator, oscilloscope/Bode plots, Circflow calculators, EM physics, DFM/enclosure audit, live **USB/Wi-Fi device interaction**, and the 11 video tools. |
| **Root Fleet Testing & Decision Lab** | `http://127.0.0.1:8765/` | `python _compose/compose_cli.py dashboard --open` | `D:\GitHub\harnesses` | Runs the 26-scenario A/B/C/D benchmark & ablations, tests prompt routing across all 23 harnesses, runs root `pytest` suites, and inspects `Rule-37` `CARD.md` & `landscape_graph.json`. |

> [!TIP]
> You can keep both servers running at the same time — they use separate default TCP ports (`8766` vs `8765`) or custom `--port` values.

---

## 2. Launching Modes (`elec_cli.py` vs Pure-Stdlib Core)

1. **Full Live Hardware Mode (Recommended):**
   ```powershell
   python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dashboard --open
   ```
   When started through [`elec_cli.py`](../.agents/skills/electronics-bench-architect/scripts/elec_cli.py), [`cmd_dashboard`](../.agents/skills/electronics-bench-architect/scripts/elec_cli.py) injects [`build_live_dashboard_host_runner()`](../.agents/skills/usb-wifi-device-bridge/scripts/host_transports.py) into `serve_dashboard(...)`. All USB scanning (`pyserial` + PowerShell `Get-PnpDevice`), UART Serial RX/TX, `esptool`, `mpremote`, ARP neighbor discovery, and Raspberry Pi OpenSSH execution run live from the browser.

2. **Pure-Stdlib Direct Python Mode (Zero Third-Party Dependencies):**
   ```powershell
   python -c "import sys; sys.path.insert(0, '_tools'); from elec_core.dashboard import serve_dashboard; serve_dashboard('.', open_browser=True)"
   ```
   All circuit simulation, Circflow toolbox checks, EM physics, multi-view sync, PCB DFM, pipeline bundles, pure-stdlib USB registry/sysfs discovery (`winreg` / `/dev/tty*`), mDNS/SSDP Wi-Fi scanning, MQTT v3.1.1, smart-device HTTP REST, and WebREPL `:8266` still work natively. Endpoints that require OS host binaries (`serial-io`, `esptool`, `mpremote`, live `rpi-ssh`) return a clear message pointing to `elec_cli.py dashboard` (or return a structured read-only command plan for SSH).

---

## 3. All 6 Interactive UI Tabs Explained

### Tab 1: `Circuit Sim & Oscilloscope`
- **Netlist & Solver Controls:** Choose a built-in preset (`RC Lowpass Filter`, `RL Highpass Filter`, `RLC Damped Tank`, `LED + 3.3V ERC Trap`) or edit the JSON component list live. Configure `Probe Node`, `Transient Stop (s)`, `Scope Steps` (`10..1000`), and `AC Stop (Hz)`.
- **ERC Banner & Issues:** Immediately highlights missing `GND`, floating single-pin nets, LEDs missing series resistors, shorted voltage sources, or MCU-to-peripheral voltage domain mismatches.
- **Transient Oscilloscope SVG:** Displays Backward-Euler time-domain node voltage with `V_min`, `V_max`, `V_rms`, and `V_final` readouts.
- **AC Bode Response SVG:** Plots logarithmic frequency magnitude in dB and extracts the exact `-3dB` cutoff frequency (`fc`).
- **DC Operating Point & SPICE `.cir`:** Shows solved steady-state node voltages and exports an LTspice/ngspice-compatible `.cir` netlist via **Export SPICE `.cir`**.

### Tab 2: `Circflow Toolbox`
- **SMD & Resistor Color-Band Decoder:** Decodes 3-digit (`472`), 4-digit, RKM (`4R7`), 96-entry EIA-96 (`01C`), capacitor pF (`104`), and comma-separated color bands (`brown,black,red,gold`), with one-click example chips.
- **Logic-Level Shifter & Margin Checker:** Evaluates `VOH`, `VIH`, `VOL`, `VIL`, noise margins (`NMH`, `NML`), and overvoltage risk across `5V_CMOS`, `5V_TTL`, `3V3_CMOS`, `3V3_LVTTL`, `2V5_CMOS`, and `1V8_CMOS` on `I2C`, `SPI`, `GPIO`, `UART RX`, or `1-Wire`.
- **MOSFET Gate-Drive & Thermal Safety:** Move the live `Gate Drive (V)` slider (`1.5V`–`12.0V`) across `IRF540N`, `IRLZ44N`, `AO3400A`, `SI2302`, `BSS138`, `2N7000`, and `IRF3205` to inspect linear/ohmic thermal hazards and conduction power loss ($I^2 R_{DS(\text{on})}$).
- **Circflow Circuit Calculators:** Pre-populated parameter editors for `led_resistor` (E24 snapping), `trace_width` (IPC-2221), `rc_filter`, `voltage_divider`, `timer_555`, and `battery_life`.
- **Component Cross-Reference Lookup:** Searches MOSFETs, LDOs, op-amps, MCUs, and level shifters with drop-in alternate suggestions.

### Tab 3: `EM Physics & Motors`
- **Induction Motor:** Line frequency (`Hz`), stator poles, and slip (`0..1`) -> computes synchronous RPM, rotor RPM, slip %, and rotor frequency.
- **Transformer Impedance & Turns:** `N1`, `N2`, `V1`, secondary load impedance -> computes turns ratio, secondary voltage/current, primary current, and reflected impedance.
- **Faraday Electromagnetic Induction:** Turns, flux density `B (T)`, area ($m^2$), `dt (s)` -> computes magnetic flux (Wb), induced EMF (V), current, and power.

### Tab 4: `Multi-View, PCB DFM & Bundle`
- **Multi-View EDA Net Parity (`DesignElectronics` workflow):** Checks refdes and pin-net equality across `breadboard`, `schematic`, and `pcb` JSON blocks. Click **Inject Pin Drift** to toggle a simulated `SDA -> WRONG_NET` fault and verify mismatch detection.
- **JLCPCB DFM, BOM Cost & 3D Enclosure Sizing:** Checks `min_trace_mm` ($\ge 0.127\text{ mm}$ / 5 mil), `min_space_mm`, `min_drill_mm` ($\ge 0.3\text{ mm}$), calculates unit/batch BOM cost & low-stock risk, and outputs outer CNC/3D-printed enclosure dimensions (`outer_x_mm`, `outer_y_mm`, `outer_z_mm`).
- **End-to-End Provenance Pipeline:** One-click button that runs [`run_electronics_pipeline`](../_tools/elec_core/pipeline.py) against [`fixtures/elec_manifest.json`](../fixtures/elec_manifest.json), verifies the `elecb:<sha256>` bundle + nested `ev:<sha256>` digests via `inspect_elec_bundle`, and prints triple/envelope counts.

### Tab 5: `USB, Bluetooth & Wi-Fi Devices`
- **Interactive 3-Bus Device Network Map & Navigator (Top Panel):**
  - Renders a live dark-mode SVG topology connecting your **Workstation Hub** across three hardware wings — **USB / Serial Bus** (cyan), **Bluetooth BLE & Classic SPP** (amber), and **Wi-Fi / LAN** (green) — plus dotted purple protocol links (`MQTT :1883`, `HA / ESPHome`, `BLE Proxy` / `BLE Telemetry`).
  - Click **Scan All & Map Network** for live hardware discovery or **Preview Demo Lab Topology** to explore a sample multi-device lab (`ESP32-S3`, `CP210x`, `RP2040 Pico`, `ESP32-Env-BLE`, `nRF52-UART-Bridge`, `Raspberry Pi 5`, `WLED`, `ESPHome`, `WebREPL`, `Gateway`).
  - Click any device circle on the SVG map to open the **Selected Device Navigator**, inspect its hardware metadata, and trigger **1-click navigation actions** (`Serial Terminal`, `esptool chip_id`, `mpremote ls`, `Inspect GATT`, `Dump GATT Characteristics`, `Read Char`, `RFCOMM SPP`, `Dump Flash`, `Dump MicroPython FS`, `Inspect REST`, `Backup REST Config`, `Subscribe MQTT (#)`, `Capture MQTT Snapshot`, `WebREPL (:8266)`, `Run Pi SSH`, `Dump Pi System State`, `Open Web UI ↗`) that scroll to and pre-fill the target card below.
- **USB / Serial Hardware & Bluetooth LE / Classic SPP Cards:**
  - Leave `Arm Writes (--confirm)` / `Arm BT Write (--confirm)` **unchecked** for safe read-only operations (`Serial Read/Send` listening only, `esptool chip_id`, `mpremote devs`, `mpremote ls`, `Scan BLE & Paired BT`, `Inspect GATT`, `Dump All GATT Chars`, `Read Char`, read-only `RFCOMM SPP`). Check `--confirm` before sending UART TX strings, running `mpremote exec`, writing a BLE GATT characteristic, or transmitting bytes over Classic RFCOMM.
- **Data Extraction (`Snapshot, System Dumps & Firmware Dumps` card):** Supports `workbench_snapshot` (`snap:<sha256>`), `firmware_dump` (`esptool read_flash`), `firmware_inspect` (offline `.bin` `0xE9`/`0xAA50` parser), `mpremote_fs_dump`, `ble_gatt_dump` (`bleak` full readable GATT dump), `rpi_system_dump`, `smart_device_dump`, `mqtt_snapshot`, and `serial_dump`.
- **Wi-Fi LAN Discovery (`mDNS + SSDP + TCP`):** Broadcasts active RFC 6762 mDNS (`224.0.0.251:5353`) and SSDP (`239.255.255.250:1900`), optionally adds ARP neighbors (`Scan ARP Neighbors`), and probes custom hosts across common IoT ports (`22`, `80`, `443`, `1883`, `6053`, `7125`, `8123`, `8266`).
- **Smart Home REST Bridge:** Supports `Auto Detect`, `WLED`, `Shelly Gen2`, `Tasmota`, `Home Assistant`, `Klipper Moonraker`, and `Generic REST`. State-mutating `POST` or command changes require checking `Arm State Mutation`. Bearer tokens are passed in memory only and never echoed in JSON envelopes.
- **MQTT v3.1.1 & MicroPython WebREPL:** Run read-only `MQTT Sub`, confirm-gated `MQTT Pub`, or confirm-gated `WebREPL (:8266)` commands over RFC-6455 WebSockets.
- **Raspberry Pi / Linux SBC SSH:** Select a read-only telemetry preset (`sysinfo`, `vcgencmd`, `usb`, `i2c`, `gpio`, `services`) or enter a custom command (gated behind `Arm Custom Shell`).

### Tab 6: `11 Video Resources`
- Filterable cards covering all `11` electronics engineering sites from `https://youtu.be/f_xyAkqJ1gE` (`BenchTwin`, `Curvo Studio`, `DesignElectronics`, `JLCPCB`, `LabXchange`, `Altium Student Lab`, `CRUMB`, `Circflow`, `Repath-Lake`, `Tinkered`, `OpenBench`) with `Free Only`, `No Signup Only`, keyword filtering, timestamps, and local `elec_cli.py` equivalents.

---

## 4. HTTP REST API Endpoints

All POST bodies are size-capped at **1 MiB** (`1,048,576` bytes), must be valid JSON objects, and return HTTP `400` structured `TargetFailure` JSON on validation, access, or I/O errors.

| Method & Path | Query / JSON Body Fields | Underlying Module / Output |
|---|---|---|
| `GET /`, `GET /index.html` | — | Self-contained HTML/CSS/SVG workbench UI |
| `GET /api/overview` | — | Presets, `logic_families`, `mosfet_parts`, `catalog_categories`, `resource_count` |
| `GET /api/resources` | `?category=...&free_only=1&no_signup_only=1&q=...` | `pcb_bom_bridge.query_video_resources` |
| `GET /api/device-tools` | — | `device_bridge.list_agent_device_tools` |
| `POST /api/simulate` | `{circuit, probe_node, f_start, f_stop, ppd, t_stop_s, steps}` | `erc_audit` + `dc` + `ac` + `transient` |
| `POST /api/spice` | `{circuit}` | `{schema, spice}` SPICE `.cir` string |
| `POST /api/smd-decode` | `{marking, kind}` | `decode_smd_code` / `decode_color_bands` |
| `POST /api/logic-check` | `{driver, receiver, bus}` | `check_logic_levels` envelope |
| `POST /api/mosfet-check` | `{part, v_drive, i_load_a, freq_hz, r_gate_ohm}` | `check_mosfet_gate_drive` envelope |
| `POST /api/calc` | `{calc_kind, params}` | `calc_circuit_tools` envelope |
| `POST /api/cross-ref` | `{query, category}` | `compare_and_cross_reference` envelope |
| `POST /api/em-physics` | `{model, params}` | `simulate_em_physics` envelope |
| `POST /api/multiview-sync` | `{views}` | `validate_multiview_sync` envelope |
| `POST /api/bom-dfm` | `{spec}` | `audit_bom_and_dfm` envelope |
| `POST /api/pipeline` | `{}` | Runs `fixtures/elec_manifest.json` + verifies `elecb:<sha256>` |
| `POST /api/usb-scan` | `{}` | `host_runner.usb_scan()` or `device_bridge.discover_usb_devices()` |
| `POST /api/wifi-scan` | `{probe_hosts, auto_arp, timeout_s}` | `device_bridge.discover_wifi_devices(...)` |
| `POST /api/network-map` | `{demo, probe_hosts, auto_arp, timeout_s, bt_timeout_s}` | `device_bridge.build_device_network_map(...)` + USB, Bluetooth & Wi-Fi scans |
| `POST /api/bt-scan` | `{timeout_s}` | `host_runner.bt_scan(...)` or `device_bridge.discover_bluetooth_devices()` |
| `POST /api/bt-gatt` | `{address, read_chars, timeout_s}` | `host_runner.bt_gatt(...)` *(requires CLI launcher)* |
| `POST /api/bt-char` | `{address, char_uuid, value_utf8, value_hex, write, timeout_s, confirm}` | `host_runner.bt_char_io(...)` *(requires CLI launcher)* |
| `POST /api/bt-rfcomm` | `{address, channel, send_data, listen_s, confirm}` | `device_bridge.bt_rfcomm_interact(...)` (`AF_BLUETOOTH` SPP socket) |
| `POST /api/serial-io` | `{port, baudrate, write_data, read_lines, confirm}` | `host_runner.serial_io(...)` *(requires CLI launcher)* |
| `POST /api/esptool` | `{port, action, baud}` | `host_runner.esptool(...)` *(requires CLI launcher)* |
| `POST /api/mpremote` | `{action, target, expr_or_path, confirm}` | `host_runner.mpremote(...)` *(requires CLI launcher)* |
| `POST /api/mqtt` | `{host, port, action, topic, payload, timeout_s, confirm}` | `device_bridge.mqtt_interact(...)` |
| `POST /api/smart-device` | `{base_url, adapter, endpoint, method, payload, bearer_token, confirm}` | `device_bridge.smart_device_call(...)` |
| `POST /api/webrepl` | `{host, port, password, command, confirm}` | `device_bridge.webrepl_exec(...)` |
| `POST /api/rpi-ssh` | `{target, preset, custom_command, confirm}` | `host_runner.rpi_ssh(...)` or `build_rpi_ssh_plan(...)` |
| `POST /api/extract` | `{mode, target, offset, size, save_path, demo}` | Snapshot, Flash Firmware Dump/Inspect, MicroPython FS, BLE GATT Dump, Pi System Dump, Smart Backup, MQTT or Serial Dump |

### Extraction Modes (`POST /api/extract`)

| `mode` | Expected `target` | Behavior (Pure-Stdlib vs Live CLI Launcher) |
|---|---|---|
| `workbench_snapshot` | *(empty; optional `demo=true`)* | Captures USB + Bluetooth + Wi-Fi + Network Map -> sealed `snap:<sha256>` (writes directory if `save_path` set). |
| `firmware_dump` | Serial port (e.g., `COM4`) | Live `esptool read_flash` (`offset`, `size`) + automatic `0xE9`/`0xAA50` verification *(requires `elec_cli.py dashboard`)*. |
| `firmware_inspect` | Local `.bin` path | Pure-stdlib inspection of an existing flash dump (`SHA-256`, entropy, `0xFF` ratio, partitions). |
| `mpremote_fs_dump` | `auto` or COM port | Lists & extracts MicroPython `boot.py`/`main.py`/configs *(requires `elec_cli.py dashboard`)*. |
| `ble_gatt_dump` | Bluetooth MAC (`AA:BB:CC:11:22:33`) | Connects via `bleak`, enumerates GATT tree, reads up to 64 readable characteristics & redacts secrets *(requires `elec_cli.py dashboard`)*. |
| `rpi_system_dump` | `user@host` (e.g., `pi@raspberrypi.local`) | Consolidated 8-section read-only SSH system dump *(requires `elec_cli.py dashboard`)*. |
| `smart_device_dump` | Base HTTP URL (`http://192.168.1.40`) | Pure-stdlib multi-endpoint backup (`WLED`/`Shelly`/`Tasmota`/`HA`/`Moonraker`) with secret redaction. |
| `mqtt_snapshot` | Broker IP/host | Pure-stdlib read-only subscribe capture (`topic` default `#`). |
| `serial_dump` | Serial port (e.g., `COM4`) | Bounded UART transcript capture *(requires `elec_cli.py dashboard`)*. |
