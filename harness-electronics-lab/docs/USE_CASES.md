# Worked Use Cases: `harness-electronics-lab`

Links: [README](../README.md) | [Workbench UI Guide](WORKBENCH_UI.md) | [USB & Wi-Fi Devices Guide](USB_AND_WIFI_DEVICES.md) | [CLI Reference](CLI_REFERENCE.md) | [Provenance](PROVENANCE.md)

## 1. Debug a 3.3V ESP32 MOSFET Gate Drive & I2C Logic Interface
Catch non-saturated MOSFET heating before soldering or ordering boards:
```powershell
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mosfet-check IRF540N --v-drive 3.3 --i-load 3.0
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mosfet-check AO3400A --v-drive 3.3 --i-load 3.0
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py logic-check 5V_CMOS 3V3_CMOS --bus i2c
```
`IRF540N` flags `ohmic_linear_thermal_risk` at `3.3V` and recommends `AO3400A`/`SI2302`; `logic-check` flags overvoltage and prescribes a `BSS138` bidirectional open-drain shifter.

## 2. Verify RC Filter Cutoff & Transient Charging Time
Confirm analytical filter behavior ($f_c = 1591.55\text{ Hz}$, $\tau = 100\ \mu\text{s}$) with zero external SPICE binary needed:
```powershell
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py sim-ac fixtures/rc_lowpass_circuit.json --probe vout
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py sim-transient fixtures/rc_lowpass_circuit.json --probe vout --t-stop 0.001 --steps 200
```

## 3. Decode Mystery SMD Marking & Check Board for JLCPCB + 3D Enclosure
```powershell
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py smd-decode 01C
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py multiview-sync fixtures/multiview_sync_sample.json
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bom-dfm fixtures/bom_dfm_sample.json
```

## 4. Interact with Connected USB (ESP32 / Pico), Bluetooth (BLE / Classic SPP) & Wi-Fi Devices
Discover hardware across all 3 buses, read telemetry safely first, and gate state mutations behind `--confirm`:
```powershell
# USB / Serial / ESP32 / MicroPython
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py usb-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py esp-info COM3 --action chip_id
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mpremote-run ls --target COM3
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py serial-io COM3 --lines 10
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py serial-io COM3 --write "AT+GMR" --confirm

# Bluetooth LE (bleak GATT) & Classic SPP (RFCOMM / BTHPORT)
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-scan --timeout 3.5
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-gatt AA:BB:CC:11:22:33 --read-chars
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-char AA:BB:CC:11:22:33 2a00
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py bt-rfcomm DD:EE:FF:44:55:66 --channel 1

# Wi-Fi LAN Discovery, Smart Devices, MQTT, WebREPL & Raspberry Pi SSH
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py wifi-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py smart-device http://192.168.1.40 --adapter wled
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py smart-device http://192.168.1.10:8123 --adapter home_assistant --endpoint /api/states --token $env:HA_TOKEN
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mqtt-sub 192.168.1.10 "esp32/#" --timeout 3.0
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mqtt-pub 192.168.1.10 cmnd/plug1/POWER ON --confirm
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py webrepl 192.168.1.60 --cmd "import os; print(os.listdir())" --confirm
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py rpi-exec pi@raspberrypi.local --preset vcgencmd
```
- **In the Browser UI:** Open `elec_cli.py dashboard --open`, switch to the **`USB, Bluetooth & Wi-Fi Devices`** tab, click **Scan All & Map Network**, **Scan BLE & Paired BT**, **Scan USB & COM Ports**, or **Scan Wi-Fi / LAN**, click any discovered `COM` port or BT MAC link to load it, and leave `Arm ...` unchecked while inspecting telemetry.

## 5. Extract Snapshots, Firmware Dumps, BLE GATT Dumps & Raspberry Pi / Smart Home Backups
Create tamper-evident backups and inspect extracted flash images:
```powershell
# Capture a unified bench snapshot (USB + Bluetooth + Wi-Fi + Network Map + optional GATT/RPi/Smart/MQTT)
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py snapshot --out-dir snapshots/bench1
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py snapshot --demo --out-dir snapshots/demo

# Extract read-only ESP32 flash via esptool or inspect an existing .bin dump
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-firmware --port COM4 --offset 0x0 --size 0x10000 --out fw_boot.bin
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-firmware --inspect-file fw_boot.bin

# System & GATT dumps: Raspberry Pi (8 SSH sections), BLE GATT characteristics, MicroPython FS, Smart Home, or UART log
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-system --rpi-target pi@raspberrypi.local --out-dir dumps/pi
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-system --bt-address AA:BB:CC:11:22:33 --out-dir dumps/ble
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-system --mpremote-target COM6 --out-dir dumps/pico
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-system --smart-url http://192.168.1.40 --out-dir dumps/wled
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dump-system --serial-port COM4 --lines 100 --out-dir dumps/uart
```
- **In the Browser UI:** Open `elec_cli.py dashboard --open`, go to **`USB, Bluetooth & Wi-Fi Devices`**, click any device node on the SVG Network Map, and click **`Dump Flash`**, **`Dump GATT Characteristics`**, **`Dump MicroPython FS`**, **`Dump Pi System State`**, **`Backup REST Config`**, or **`Capture MQTT Snapshot`** (or use the **`Data Extraction`** panel directly).

## 6. Generate Offline HTML Report & Launch the Full Browser Workbench
```powershell
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py run-pipeline fixtures/elec_manifest.json --html workbench.html --detail summary
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dashboard --open
```

## 7. Snap into Knowledge Graph & Ontology Reasoning
`harness-electronics-lab` emits standard `kg_triples/1`, snapping directly into `harness-knowledge-graph` (`fuse`) and `harness-ontology-spider` (`query-dialog`) via `_compose/`.
