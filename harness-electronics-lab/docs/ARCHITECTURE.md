# Architecture & Invariants: `harness-electronics-lab`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Architecture (`_tools/elec_core/`)

All electronics simulation, ERC, hardware toolbox calculations, and PCB/BOM audits run purely on Python 3.11+ standard library with zero third-party runtime packages and zero `harness.*` imports:

1. **Layer 0 (Foundation):**
   - `io_guard.py`: `Budgets`, `TargetFailure`, `canonical_json`, `sha256_hex`, bounded readers, secret redaction, `@guarded`.
   - `envelope.py`: Canonical `elec_core.envelope/1` envelopes sealed with `ev:<sha256>` across all non-`evidence_id` keys.
2. **Layer 1 (Solvers & Hardware Toolbox):**
   - `circflow_toolbox.py`: Official 96-value EIA-96 + 3/4-digit + RKM + band SMD decoder, JEDEC/TI digital logic-level margins (`5V_CMOS`/`5V_TTL`/`3V3_CMOS`/`3V3_LVTTL`/`2V5_CMOS`/`1V8_CMOS`), MOSFET gate-drive ohmic hazard detector, component cross-references, and IPC-2221 / E24 / 555 / filter calculators.
   - `circuit_sim.py`: Schematic ERC (`audit_schematic_erc`), pure-stdlib Gaussian-elimination Modified Nodal Analysis for DC (`solve_dc_mna`, piecewise D/LED), AC complex frequency sweep (`solve_ac_bode`), Backward-Euler Transient oscilloscope simulation (`simulate_transient`), Curvo/LabXchange EM & motor physics (`simulate_em_physics`), and SPICE `.cir` export.
   - `device_bridge.py`: Pure-stdlib USB `VID:PID` registry/sysfs enumeration (`winreg`, `/dev/tty*`), RFC 6762 mDNS (`224.0.0.251:5353`), SSDP (`239.255.255.250:1900`), TCP IoT service probing, MQTT v3.1.1 wire client, smart-device HTTP REST adapters (WLED/Shelly/Tasmota/Home Assistant/Moonraker), RFC-6455 MicroPython WebREPL, and Raspberry Pi SSH planning — with optional host transports (`pyserial`, `esptool`, `mpremote`, OpenSSH `ssh`) isolated cleanly under `.agents/skills/usb-wifi-device-bridge/scripts/host_transports.py`.
3. **Layer 2 (CAD/PCB Handoff & Video Directory):**
   - `pcb_bom_bridge.py`: Synchronized Breadboard/Schematic/PCB net verifier (`validate_multiview_sync`), JLCPCB 5mil/0.3mm DFM + parametric 3D enclosure audit (`audit_bom_and_dfm`), and curated directory of the 11 web tools from `https://youtu.be/f_xyAkqJ1gE`.
4. **Layer 3–4 (Bundling & Pipeline):**
   - `elec_bundle.py`: `elecb:<sha256>` bundle packer/verifier, `elec_core.kg_triples/1` exporter, and dark-mode HTML workbench brief with inline SVG Bode and Transient oscilloscope plots.
   - `pipeline.py`: End-to-end `run_electronics_pipeline` orchestration.
