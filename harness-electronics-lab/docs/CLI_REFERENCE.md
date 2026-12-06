# CLI Reference: `harness-electronics-lab`

Links: [README](../README.md) | [Workbench UI Guide](WORKBENCH_UI.md) | [USB & Wi-Fi Devices Guide](USB_AND_WIFI_DEVICES.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint: `python .agents/skills/electronics-bench-architect/scripts/elec_cli.py`

| Command | Arguments / Options | Purpose |
|---|---|---|
| `resources` | `--category STR`, `--free-only`, `--no-signup-only`, `--query STR` | Lists websites & tools from `https://youtu.be/f_xyAkqJ1gE` mapped to local equivalents. |
| `smd-decode` | `MARKING` (`--kind auto\|resistor\|capacitor\|bands`) | Decodes 3/4-digit, RKM, 96-value EIA-96, capacitor pF codes, or 4/5-band resistor colors. |
| `logic-check` | `DRIVER RECEIVER` (`--bus gpio\|i2c\|spi\|uart_rx\|1wire`) | Checks `VOH`/`VIH`/`VOL`/`VIL` noise margins, overvoltage hazards & recommends level shifters. |
| `mosfet-check` | `PART --v-drive FLOAT` (`--i-load 1.0`, `--freq-hz 0`, `--r-gate 100`) | Flags ohmic-region MOSFET heating (e.g., `IRF540N` @ `3.3V`), computes conduction/switching loss & alternates. |
| `calc` | `led_resistor\|voltage_divider\|rc_filter\|trace_width\|timer_555\|battery_life --params JSON` | Runs Circflow-style calculators with E24 resistor snapping and IPC-2221 trace widths. |
| `cross-ref` | `QUERY` (`--category STR`) | Compares key specs and alternate drop-in replacements for MOSFETs, LDOs, MCUs, op-amps & shifters. |
| `erc-check` | `CIRCUIT_JSON` | Audits missing `GND`, floating single-pin nets, shorted voltage sources, LEDs missing Rs & domain mismatches. |
| `sim-dc` | `CIRCUIT_JSON` | Solves DC operating point node voltages, branch currents, diode conduction & wattage ratings. |
| `sim-ac` | `CIRCUIT_JSON` (`--probe vout`, `--f-start 10`, `--f-stop 1e6`, `--ppd 10`) | Runs complex MNA frequency sweep emitting Bode gain (dB), phase & `-3dB` cutoff. |
| `sim-transient` | `CIRCUIT_JSON` (`--probe vout`, `--t-stop 0.002`, `--steps 200`) | Runs Backward-Euler oscilloscope transient simulation for step/sine/pulse inputs. |
| `em-physics` | `faraday_induction\|transformer\|induction_motor --params JSON` | Computes Faraday EMF, transformer turns/impedance reflection & motor sync/rotor RPM + slip. |
| `export-spice` | `CIRCUIT_JSON` (`-o FILE.cir`) | Exports standard SPICE `.cir` netlist compatible with LTspice/ngspice. |
| `multiview-sync` | `VIEWS_JSON` | Verifies Breadboard vs. Schematic vs. PCB refdes & pin-net parity (`DesignElectronics` workflow). |
| `bom-dfm` | `SPEC_JSON` | Audits JLCPCB 5mil/0.3mm fab rules, BOM unit cost/stock risk & 3D enclosure outer dimensions. |
| `inspect-bundle` | `BUNDLE_JSON` (`--kind STR`) | Cryptographically verifies `elecb:<sha256>` and nested `ev:<sha256>` digests. |
| `kg-export` | `BUNDLE_OR_ENV_JSON` | Projects `elec_core.kg_triples/1` for `harness-knowledge-graph` and `harness-ontology-spider`. |
| `run-pipeline` | `MANIFEST_JSON` (`--html PATH`, `--detail summary\|complete`) | Executes end-to-end passive pipeline emitting `bundle/2`, `kg_triples/1`, and optional SVG HTML brief. |
| `device-tools` | *(none)* | Lists agent USB/Serial and Wi-Fi IoT tools (`pyserial`, `esptool`, `mpremote`, mDNS, SSDP, MQTT, REST, SSH). |
| `usb-scan` | *(none)* | Enumerates connected USB-Serial/COM/PnP boards with `VID:PID` fingerprinting (ESP32, Pico, Arduino, FTDI). |
| `serial-io` | `PORT` (`--baud 115200`, `--write STR`, `--lines 10`, `--confirm`) | Reads UART lines or transmits confirm-gated serial commands via `pyserial`. |
| `esp-info` | `PORT` (`--action chip_id\|flash_id\|read_mac`, `--baud 115200`) | Read-only Espressif ROM bootloader identification via `esptool`. |
| `mpremote-run` | `devs\|ls\|cat\|exec\|reset` (`--target auto`, `--expr STR`, `--confirm`) | Runs MicroPython USB REPL/filesystem operations via `mpremote` (mutating ops require `--confirm`). |
| `wifi-scan` | `--timeout 1.2`, `--probe-host IP`, `--arp/--no-arp` | Discovers LAN/Wi-Fi devices via pure-stdlib mDNS, SSDP & TCP port probes. |
| `device-map` | `--demo`, `--svg PATH`, `--probe-host IP`, `--arp/--no-arp`, `--bt/--no-bt` | Builds a navigable 3-bus USB + Bluetooth + Wi-Fi topology graph (`nav_actions`) and optional SVG map. |
| `bt-scan` | `--timeout 3.5` | Scans nearby BLE advertisements (`bleak` WinRT/BlueZ) + paired Windows BT/SPP COM ports. |
| `bt-gatt` | `ADDRESS` (`--read-chars`, `--timeout 8.0`) | Enumerates GATT services/characteristics (optionally reading all readable values & redacting secrets). |
| `bt-char` | `ADDRESS CHAR_UUID` (`--write-utf8`, `--write-hex`, `--confirm`) | Reads or confirm-gated writes a single BLE GATT characteristic. |
| `bt-rfcomm` | `ADDRESS` (`--channel 1`, `--send STR`, `--listen-s 1.5`, `--confirm`) | Connects to a Classic Bluetooth SPP / RFCOMM channel (listen-only by default). |
| `mqtt-sub` | `HOST TOPIC` (`--port 1883`, `--timeout 2.0`, `--max-messages 10`) | Read-only MQTT v3.1.1 broker topic subscriber in pure stdlib. |
| `mqtt-pub` | `HOST TOPIC PAYLOAD` (`--port 1883`, `--retain`, `--confirm`) | Confirm-gated MQTT v3.1.1 message publisher in pure stdlib. |
| `smart-device` | `BASE_URL` (`--adapter auto\|wled\|shelly\|tasmota\|home_assistant\|moonraker`, `--confirm`) | Inspects or actuates smart home REST devices (Bearer tokens auto-redacted). |
| `webrepl` | `HOST` (`--port 8266`, `--password STR`, `--cmd STR`, `--confirm`) | Pure-stdlib RFC-6455 WebSocket MicroPython WebREPL client. |
| `rpi-exec` | `TARGET` (`--preset sysinfo\|vcgencmd\|usb\|i2c\|gpio\|services`, `--cmd STR`, `--confirm`) | Queries read-only Raspberry Pi SSH telemetry presets or confirmed shell commands. |
| `snapshot` | `--out-dir DIR`, `--demo`, `--bt-address`, `--smart-url`, `--mqtt-host`, `--rpi-target` | Captures a sealed multi-device snapshot across USB, Bluetooth, Wi-Fi, Topology Map & GATT/REST/MQTT/RPi. |
| `dump-firmware` | `--port COM3 --offset 0x0 --size 0x10000 --out fw.bin` or `--inspect-file` | Extracts read-only ESP32/8266 flash via `esptool read_flash` & inspects `0xE9`/`0xAA50` + SHA-256. |
| `dump-system` | `--rpi-target`, `--mpremote-target`, `--bt-address`, `--smart-url`, `--serial-port`, `--out-dir` | Extracts Pi multi-section SSH dump, MicroPython FS files, BLE GATT dump, Smart Home backup, or UART log. |
| `dashboard` | `--host 127.0.0.1`, `--port 8766`, `--open` | Launches interactive 6-tab dark-mode Electronics & Device Control browser UI. |

---

## Parameter Schemas (`calc --params` & `em-physics --params`)

### Calculators (`elec_cli.py calc <KIND> --params '<JSON>'`)

| Calculator (`KIND`) | Required Keys | Optional Keys (with defaults) | Key Outputs |
|---|---|---|---|
| `led_resistor` | `v_supply` | `v_forward` (`2.0`), `i_ma` (`10.0`) | `r_exact_ohm`, `r_e24_ohm`, `actual_ma`, `power_w`, `min_pkg_wattage` |
| `voltage_divider` | `v_in`, `r1_ohm`, `r2_ohm` | `r_load_ohm` (`None`) | `v_out_unloaded`, `v_out_loaded`, `divider_current_ma` |
| `rc_filter` | `r_ohm`, `c_farads` | — | `fc_hz`, `tau_seconds`, `tau_ms` |
| `trace_width` | `current_a` | `temp_rise_c` (`10.0`), `copper_oz` (`1.0`) | `width_mm`, `width_mil`, `area_mil2` |
| `timer_555` | `r1_ohm`, `r2_ohm`, `c_farads` | — | `freq_hz`, `duty_cycle_pct`, `period_s` |
| `battery_life` | `capacity_mah`, `avg_load_ma` | `efficiency` (`0.85`) | `hours`, `days` |

### EM & Motor Models (`elec_cli.py em-physics <MODEL> --params '<JSON>'`)

| Model | Required / Supported Parameters | Key Outputs |
|---|---|---|
| `faraday_induction` | `turns`, `b_tesla`, `area_m2`, `dt_s`, `r_load_ohm` (`10.0`) | `flux_wb`, `induced_emf_v`, `induced_current_a`, `power_w` |
| `transformer` | `n_primary`, `n_secondary`, `v_primary`, `z_load_ohm` (`100.0`), `efficiency` (`0.96`) | `turns_ratio`, `v_secondary_v`, `i_secondary_a`, `i_primary_a`, `z_reflected_ohm` |
| `induction_motor` | `freq_hz` (`60.0`), `poles` (`4`, even), `slip` (`0.04`) | `sync_rpm`, `rotor_rpm`, `slip_pct`, `rotor_freq_hz` |

---

## Bundled Test & Pipeline Fixtures (`fixtures/`)

| Fixture File | Purpose |
|---|---|
| [`elec_manifest.json`](../fixtures/elec_manifest.json) | End-to-end manifest tying circuit MNA, ERC, Circflow, EM physics, multi-view & DFM together |
| [`rc_lowpass_circuit.json`](../fixtures/rc_lowpass_circuit.json) | 5 V step / 1 V AC source driving `1 kOhm` + `100 nF` RC lowpass (`fc = 1591.55 Hz`) |
| [`led_mcu_erc_sample.json`](../fixtures/led_mcu_erc_sample.json) | Intentional ERC trap: 5 V MCU vs 3.3 V peripheral mismatch + LED missing series resistor |
| [`multiview_sync_sample.json`](../fixtures/multiview_sync_sample.json) | Synchronized `ESP32_Sensor_Carrier` breadboard, schematic, and PCB pin-net map |
| [`bom_dfm_sample.json`](../fixtures/bom_dfm_sample.json) | `52 x 38 mm` 2-layer ESP32-S3 carrier spec + BOM cost/stock risk & 3D enclosure inputs |
