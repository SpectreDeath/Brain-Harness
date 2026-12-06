# Architecture & Invariants: `harness-electronics-lab`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Workbench UI Guide](WORKBENCH_UI.md) | [USB & Wi-Fi Devices Guide](USB_AND_WIFI_DEVICES.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Architecture (`_tools/elec_core/`)

All electronics simulation, ERC, hardware toolbox calculations, PCB/BOM audits, and wire-level discovery run purely on Python 3.11+ standard library with zero third-party runtime packages and zero `harness.*` imports (enforced by [`test_elec_core.py`](../tests/test_elec_core.py)):

1. **Layer 0 (Foundation):**
   - `io_guard.py`: `Budgets`, `TargetFailure`, `canonical_json`, `sha256_hex`, bounded readers, secret redaction (`bearer_token`, `api_key_kv`, `private_key_pem`), `@guarded`.
   - `envelope.py`: Canonical `elec_core.envelope/1` envelopes sealed with `ev:<sha256>` across all non-`evidence_id` keys, plus `deliver_budgeted_result` (`complete` vs `summary`).
2. **Layer 1 (Solvers, Toolbox & Pure-Stdlib Device Wire Seam):**
   - `circflow_toolbox.py`: Official 96-value EIA-96 + 3/4-digit + RKM + band SMD decoder, JEDEC/TI digital logic-level margins (`5V_CMOS`/`5V_TTL`/`3V3_CMOS`/`3V3_LVTTL`/`2V5_CMOS`/`1V8_CMOS`), MOSFET gate-drive ohmic hazard detector, component cross-references, and IPC-2221 / E24 / 555 / filter calculators.
   - `circuit_sim.py`: Schematic ERC (`audit_schematic_erc`), pure-stdlib Gaussian-elimination Modified Nodal Analysis for DC (`solve_dc_mna`, piecewise D/LED), AC complex frequency sweep (`solve_ac_bode`), Backward-Euler Transient oscilloscope simulation (`simulate_transient`), Curvo/LabXchange EM & motor physics (`simulate_em_physics`), and SPICE `.cir` export.
   - `device_bridge.py`: Pure-stdlib USB `VID:PID` registry/sysfs enumeration (`winreg`, `/dev/tty*`), Bluetooth Classic/BLE registry & `BTHENUM` SPP COM discovery (`discover_bluetooth_devices`, `BLE_COMPANY_IDS`, Bluetooth SIG GATT UUID resolver `resolve_gatt_uuid`), Classic RFCOMM SPP socket client (`bt_rfcomm_interact` over `socket.AF_BLUETOOTH`/`BTPROTO_RFCOMM`), RFC 6762 mDNS (`224.0.0.251:5353`), SSDP (`239.255.255.250:1900`), TCP IoT service probing, MQTT v3.1.1 wire client, smart-device HTTP REST adapters (`wled`, `shelly`, `tasmota`, `home_assistant`, `moonraker`, `generic`), RFC-6455 MicroPython WebREPL, Raspberry Pi SSH preset planner (`build_rpi_ssh_plan`), navigable 3-bus Device Network Map + SVG renderer (`build_device_network_map`, `render_network_map_svg`), Espressif flash dump analyzer (`inspect_firmware_image` decoding `0xE9` SPI headers & `0xAA50` partition tables + Shannon entropy), multi-endpoint smart-device backup (`extract_smart_device_dump`), and sealed snapshot packer (`pack_device_snapshot` -> `snap:<sha256>`).
3. **Layer 2 (CAD/PCB Handoff & Video Directory):**
   - `pcb_bom_bridge.py`: Synchronized Breadboard/Schematic/PCB net verifier (`validate_multiview_sync`), JLCPCB 5mil/0.3mm DFM + parametric 3D enclosure audit (`audit_bom_and_dfm`), and curated directory of the 11 web tools from `https://youtu.be/f_xyAkqJ1gE`.
4. **Layer 3–4 (Bundling & Pipeline):**
   - `elec_bundle.py`: `elecb:<sha256>` bundle packer/verifier, `elec_core.kg_triples/1` exporter (`elec_core.kg_triples/1`), and dark-mode HTML workbench brief with inline SVG Bode and Transient oscilloscope plots.
   - `pipeline.py`: End-to-end `run_electronics_pipeline` orchestration.
5. **Layer 5 (Interactive Loopback UI) & Edge Host Transports:**
   - `dashboard.py`: Offline-capable 6-tab dark-mode Browser Workbench (`http://127.0.0.1:8766/`) strictly bound to loopback (`_LOOPBACK_HOSTS`), with injectable `host_runner`.
   - [`host_transports.py`](../.agents/skills/usb-wifi-device-bridge/scripts/host_transports.py) *(lives cleanly at the skill edge outside `_tools/elec_core/`)*: Wraps optional OS drivers/binaries (`pyserial`, `esptool`, `mpremote`, `bleak`, Windows `Get-PnpDevice`, `arp -a`, OpenSSH `ssh.exe`) and host-side BLE/OS extractors (`scan_bluetooth_devices`, `ble_gatt_inspect`, `ble_char_io`, `extract_firmware_dump`, `extract_mpremote_fs_dump`, `extract_serial_dump`, `extract_rpi_system_dump`, `capture_device_snapshot`) while keeping `_tools/elec_core/` 100% AST-pure.

---

## 2. Provenance, Cryptographic Envelopes & Safety Invariants

- **Acylclic Import Hierarchy:** `test_elec_core_ast_purity_and_acyclic_layering` parses every file under `_tools/elec_core/` via Python's `ast` module and fails on cycles (`layer_rank` `0 -> 5`), bare `except:`, `eval`/`exec`, or forbidden imports (`harness`, `requests`, `httpx`, `aiohttp`, `numpy`, `scipy`, `pandas`, `yaml`, `subprocess`, `ctypes`, `pickle`).
- **Cryptographic Integrity:** Every envelope computes `ev:<sha256>` over canonical sorted JSON of all non-`evidence_id` keys. Bundles compute `elecb:<sha256>` across all envelopes and fail immediately with `TargetFailure("integrity")` if any envelope or metadata field is altered.
- **Safety Gates:** Missing-`GND` netlists refuse MNA solving cleanly (`failure_kind="selection"`). State-mutating hardware/IoT commands (UART TX write, MQTT publish, HTTP `POST`/Tasmota command, WebREPL execution, `mpremote exec`/`reset`, custom Raspberry Pi shell) refuse execution unless explicitly confirmed (`confirm=True` / `--confirm`).
