# Operations Runbook: `harness-electronics-lab`

Links: [README](../README.md) | [Workbench UI Guide](WORKBENCH_UI.md) | [USB & Wi-Fi Devices Guide](USB_AND_WIFI_DEVICES.md) | [Architecture](ARCHITECTURE.md) | [CLI Reference](CLI_REFERENCE.md)

## 1. Routine Verification Commands
Run from `D:\GitHub\harnesses\harness-electronics-lab`:
```powershell
python _tools/audit_docs.py
python -m pytest -vv tests
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py run-pipeline fixtures/elec_manifest.json --html workbench.html --detail summary
```

To verify fleet integration, card parity, and landscape routing from repo root `D:\GitHub\harnesses`:
```powershell
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py microkernel-check
python -m pytest -vv tests/test_compose.py tests/test_landscape_microkernel.py tests/test_compose_dashboard.py
```

## 2. Launching the Browser Dashboards
- **Electronics Workbench UI (circuits, Circflow, EM physics, DFM & USB/Wi-Fi devices):**
  ```powershell
  python .agents/skills/electronics-bench-architect/scripts/elec_cli.py dashboard --open
  ```
  Listens on `http://127.0.0.1:8766/` (`--host` strictly refuses non-loopback addresses for safety; pass `--port` to override `8766`).
- **Root Fleet Testing & Ontological Decision Lab Dashboard (from `D:\GitHub\harnesses`):**
  ```powershell
  python _compose/compose_cli.py dashboard --open
  ```
  Listens on `http://127.0.0.1:8765/`. See [Workbench UI Guide](WORKBENCH_UI.md) for a tab-by-tab comparison.

## 3. Budget & Safety Limits (`elec_core.io_guard.Budgets`)
- `max_nodes = 64`, `max_components = 256`, `max_time_steps = 5000`, `max_freq_points = 500`, `max_bytes = 8 MiB` (`1 MiB` HTTP POST cap on dashboard endpoints).
- **Budget & Extract Caps:** Flash read size (`dump-firmware`) is bounded to `1..16 MiB` (`max_bytes = 16 MiB`) with `0xE9`/`0xAA50` verification; HTTP POST bodies on the Browser Workbench cap at `1 MiB`; all extracted snapshots run `redact_sensitive_text` + recursive key-field redaction before writing `snapshot_manifest.json`.
- State-mutating device operations (`serial-io --write`, `bt-char --write-*`, `bt-rfcomm --send`, `mpremote-run exec|reset`, `mqtt-pub`, `smart-device --method POST`, `webrepl`, `rpi-exec --cmd`) require explicit `--confirm` (or checking `Arm ...` in the Workbench UI).

## 4. Hardware & Driver Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| `usb-scan` returns `0` devices on Windows | Board not attached, data-less charging USB cable, or missing CP210x / CH340 driver | Try a known data cable and verify USB device appears in `Get-PnpDevice -PresentOnly` or Windows Device Manager (`Ports (COM & LPT)`). |
| `bt-scan` shows paired registry devices only (no RSSI/BLE adv) | Bluetooth radio switched off in Windows Settings, or `bleak` missing | Turn on Bluetooth radio and run `python -m pip install bleak` (system already checks `Intel(R) Wireless Bluetooth` + `BTHPORT`). |
| `esptool` fails to connect / sync timed out | Serial monitor holds COM port open, or ESP32 needs manual bootloader mode | Close any open serial terminal, hold `BOOT` while tapping `EN/RST`, or lower `--baud 115200`. |
| `dump-firmware` reports `empty_or_erased_flash` | Dumped offset range is unprogrammed (`>98%` `0xFF` or `0x00`) or wrong start address | Verify partition offsets (ESP32 bootloader is usually at `0x1000` and partition table at `0x8000`; ESP32-S3/C3 at `0x0`+`0x8000`) and dump a wider range like `--offset 0x0 --size 0x20000`. |
| `wifi-scan` finds `0` mDNS devices | Windows Firewall blocks multicast UDP `224.0.0.251:5353`, or client isolation is enabled on Wi-Fi | Supply known IPs directly via `--probe-host 192.168.x.y` (or comma-separated in the UI's `Probe Extra Host(s)` box) and verify ARP neighbors. |
| `rpi-exec` fails immediately in `BatchMode=yes` | SSH key authentication is not configured yet for `pi@<host>` | Run `ssh-copy-id` or test `ssh pi@raspberrypi.local hostname` once interactively so passwordless key auth works non-interactively. |
| Optional Python drivers missing on a clean machine | `pyserial`, `esptool`, `mpremote`, or `bleak` not yet installed | Run `python -m pip install pyserial esptool mpremote bleak`. Pure-stdlib simulation, mDNS, SSDP, MQTT, REST, WebREPL, `AF_BLUETOOTH` RFCOMM & `winreg` USB/BT registry discovery work without them. |
