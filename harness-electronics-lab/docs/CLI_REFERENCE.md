# CLI Reference: `harness-electronics-lab`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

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
| `mqtt-sub` | `HOST TOPIC` (`--port 1883`, `--timeout 2.0`, `--max-messages 10`) | Read-only MQTT v3.1.1 broker topic subscriber in pure stdlib. |
| `mqtt-pub` | `HOST TOPIC PAYLOAD` (`--port 1883`, `--retain`, `--confirm`) | Confirm-gated MQTT v3.1.1 message publisher in pure stdlib. |
| `smart-device` | `BASE_URL` (`--adapter auto\|wled\|shelly\|tasmota\|home_assistant\|moonraker`, `--confirm`) | Inspects or actuates smart home REST devices (Bearer tokens auto-redacted). |
| `webrepl` | `HOST` (`--port 8266`, `--password STR`, `--cmd STR`, `--confirm`) | Pure-stdlib RFC-6455 WebSocket MicroPython WebREPL client. |
| `rpi-exec` | `TARGET` (`--preset sysinfo\|vcgencmd\|usb\|i2c\|gpio\|services`, `--cmd STR`, `--confirm`) | Queries read-only Raspberry Pi SSH telemetry presets or confirmed shell commands. |
| `dashboard` | `--host 127.0.0.1`, `--port 8766`, `--open` | Launches interactive 6-tab dark-mode Electronics & Device Control browser UI. |
