# Worked Use Cases: `harness-electronics-lab`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Provenance](PROVENANCE.md)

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

## 4. Interact with Connected USB (ESP32 / Pico) & Wi-Fi (Raspberry Pi / Smart Home) Devices
Discover hardware, read telemetry safely first, and gate state mutations behind `--confirm`:
```powershell
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py usb-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py esp-info COM3 --action chip_id
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mpremote-run ls --target COM3
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py wifi-scan
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py smart-device http://192.168.1.40 --adapter wled
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py rpi-exec pi@raspberrypi.local --preset vcgencmd
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py mqtt-pub 192.168.1.10 cmnd/plug1/POWER ON --confirm
```

## 5. Snap into Knowledge Graph & Ontology Reasoning
`harness-electronics-lab` emits standard `kg_triples/1`, snapping directly into `harness-knowledge-graph` (`fuse`) and `harness-ontology-spider` (`query-dialog`) via `_compose/`.
