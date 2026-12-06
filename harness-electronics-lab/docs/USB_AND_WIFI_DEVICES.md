# USB, Bluetooth & Wi-Fi Device Bridge Guide: `harness-electronics-lab`

Links: [README](../README.md) | [Workbench UI Guide](WORKBENCH_UI.md) | [Architecture](ARCHITECTURE.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md)

This guide documents how `harness-electronics-lab` discovers and safely communicates with real embedded microcontrollers, single-board computers (SBCs), smart home REST endpoints, Bluetooth peripherals, MQTT brokers, and wireless REPLs across **USB/Serial**, **Bluetooth (BLE GATT + Classic SPP)**, and **Wi-Fi LAN**.

---

## 1. Agent Hardware Stack & Design Split

Every USB/Bluetooth/Wi-Fi capability is split across two clean layers:
1. **Pure-Stdlib Protocol Core ([`device_bridge.py`](../_tools/elec_core/device_bridge.py)):** Zero third-party runtime dependencies and zero `subprocess`/`ctypes` calls. Implements:
   - Cross-platform USB COM/`/dev/tty*` registry/sysfs discovery + 19-entry `VID:PID` hardware fingerprinter.
   - Pure-stdlib Bluetooth registry & `BTHENUM` SPP COM port discovery (`winreg` `BTHPORT\Parameters\Devices` + Linux `/sys/class/bluetooth`), BLE Company ID & Bluetooth SIG/Nordic UART GATT UUID resolution (`resolve_gatt_uuid`), and Classic RFCOMM SPP sockets (`bt_rfcomm_interact` via `socket.AF_BLUETOOTH` / `BTPROTO_RFCOMM`).
   - RFC 6762 active mDNS (`224.0.0.251:5353`) DNS-SD query builder & response decoder (`A`, `PTR`, `TXT`, `SRV`, pointer compression `0xC0`).
   - SSDP / UPnP (`239.255.255.250:1900`) `M-SEARCH` multicast discovery.
   - TCP non-destructive service banner probe across `22`, `80`, `443`, `1883`, `6053`, `7125`, `8123`, `8266`.
   - Raw MQTT v3.1.1 client (`CONNECT`, `CONNACK`, `PUBLISH`, `SUBSCRIBE`, `SUBACK`, `DISCONNECT`).
   - HTTP/JSON smart-device REST adapters (`WLED`, `Shelly Gen2`, `Tasmota`, `Home Assistant`, `Klipper Moonraker`, `Generic`).
   - RFC-6455 WebSocket MicroPython WebREPL client (`ws://<host>:8266`).
   - Injection-safe Raspberry Pi SSH preset command planner (`build_rpi_ssh_plan`).
2. **Host Transport Skill Layer ([`host_transports.py`](../.agents/skills/usb-wifi-device-bridge/scripts/host_transports.py)):** Wraps optional installed hardware drivers and OS binaries (`pyserial 3.5`, `esptool 5.7.0`, `mpremote 1.29.0`, `bleak 3.1.0`, Windows `Get-PnpDevice`, `arp -a`, OpenSSH `ssh.exe`) and is injected cleanly into [`elec_cli.py`](../.agents/skills/electronics-bench-architect/scripts/elec_cli.py) and `dashboard --open`.

---

## 2. Read-Before-Write Safety Contract

Autonomous agents MUST inspect device state safely before altering physical GPIO pins, relays, filesystems, or flash memory. All mutating transports enforce `confirm=False` by default and return `"confirm_required": true` until `--confirm` (CLI) or an `Arm ...` checkbox (Browser UI) is set:

| Operation | Read-Only Default (No `--confirm` needed) | Mutating / State-Changing (Requires `--confirm`) |
|---|---|---|
| **USB Discovery** | `usb-scan` | *(always read-only)* |
| **Bluetooth Scan & GATT** | `bt-scan`, `bt-gatt ADDR --read-chars`, `bt-char ADDR UUID` | `bt-char ADDR UUID --write-utf8 ... --confirm` |
| **Bluetooth Classic RFCOMM** | `bt-rfcomm ADDR --channel 1` (listen-only) | `bt-rfcomm ADDR --send "AT\r\n" --confirm` |
| **UART Serial** | `serial-io COM3 --lines 10` (listen/read telemetry) | `serial-io COM3 --write "AT" --confirm` |
| **Espressif Bootloader** | `esp-info COM3 --action chip_id\|flash_id\|read_mac` | Firmware flash outside `elec_core` |
| **MicroPython (`mpremote`)** | `devs`, `ls`, `cat` | `exec`, `reset` (`--confirm`) |
| **Wi-Fi Scan** | `wifi-scan` (mDNS + SSDP + TCP connect check) | *(always read-only)* |
| **MQTT Broker** | `mqtt-sub HOST TOPIC` | `mqtt-pub HOST TOPIC PAYLOAD --confirm` |
| **Smart Home REST** | `GET` info/states (`Tasmota Status 0` allowed) | `POST` or non-Status Tasmota `cmnd=` (`--confirm`) |
| **MicroPython WebREPL** | *(returns guarded plan if unconfirmed)* | `webrepl HOST --cmd "..." --confirm` |
| **Raspberry Pi SSH** | Presets: `sysinfo`, `vcgencmd`, `usb`, `i2c`, `gpio`, `services` | Custom shell: `--cmd "..." --confirm` |

> [!CAUTION]
> Never pass sensitive tokens (e.g. Home Assistant long-lived tokens or WebREPL passwords) into circuit manifests or unredacted logs. `smart_device_call` transmits `Bearer` headers only in memory over the HTTP request and invokes `redact_sensitive_text(...)` before recording URLs or stderr in `ev:<sha256>` envelopes.

---

## 3. Supported USB Hardware IDs (`VID:PID` Fingerprinting)

| `VID` | `PID` | Vendor / Bridge Chip | Target Board Family | Default Baud | Suggested CLI Tools |
|---|---|---|---|---:|---|
| `303A` | `1001` | Espressif USB-JTAG/Serial | ESP32-S3 / C3 / C6 (`esp32`) | `115200` | `esptool`, `mpremote`, `serial-io` |
| `303A` | `0002` | Espressif USB-CDC | ESP32-S2 (`esp32`) | `115200` | `esptool`, `mpremote`, `serial-io` |
| `10C4` | `EA60` | Silicon Labs CP2102/CP2104 | ESP32 DevKit / UART Bridge | `115200` | `esptool`, `mpremote`, `serial-io` |
| `1A86` | `7523` | QinHeng CH340 | ESP32 / Arduino clones | `115200` | `esptool`, `mpremote`, `arduino-cli`, `serial-io` |
| `1A86` | `55D4` | QinHeng CH9102 | ESP32-C3 / S3 UART | `115200` | `esptool`, `mpremote`, `serial-io` |
| `0403` | `6001` / `6015` | FTDI FT232R / FT-X | General UART / FTDI (`uart_bridge`) | `115200` | `serial-io`, `esptool`, `arduino-cli` |
| `2E8A` | `0005` / `0003` | Raspberry Pi RP2040 | Pico MicroPython CDC / UF2 Bootloader | `115200` | `mpremote`, `serial-io`, `uf2_copy`, `picotool` |
| `2341` / `2A03` | `*` | Arduino / Arduino.org | Uno / Mega / MKR (`arduino`) | `9600` | `arduino-cli`, `serial-io` |
| `239A` | `*` | Adafruit | Feather / CircuitPython (`circuitpython`) | `115200` | `mpremote`, `serial-io` |
| `0483` | `*` | STMicroelectronics | STM32 VCP / ST-Link (`stm32`) | `115200` | `serial-io`, `stlink` |
| `16C0` | `*` | PJRC | Teensy USB Serial (`teensy`) | `115200` | `arduino-cli`, `serial-io` |
| `1915` | `*` | Nordic Semiconductor | nRF52 / nRF53 CDC (`nordic_ble`) | `115200` | `serial-io` |
| `0D28` | `*` | ARM Mbed | CMSIS-DAP / BBC micro:bit | `115200` | `mpremote`, `serial-io` |
| `0925` | `3881` | Saleae / Cypress | FX2LP Logic Analyzer | — | `sigrok-cli`, `pulseview` |

On Windows, `usb-scan` merges pure-stdlib `winreg` (`HKLM\HARDWARE\DEVICEMAP\SERIALCOMM` + `SYSTEM\CurrentControlSet\Enum\USB`) with `pyserial.tools.list_ports` and `Get-PnpDevice` so non-COM USB interfaces (such as RP2040 UF2 bootloaders, ST-Link, or FX2 logic analyzers) are detected too.

---

## 4. Wi-Fi / LAN Service Discovery & IoT Protocols

### Multicast & TCP Discovery (`wifi-scan`)
1. Sends DNS-SD PTR queries on UDP `224.0.0.251:5353` for:
   - `_services._dns-sd._udp.local`, `_esphome._tcp.local`, `_http._tcp.local`, `_ssh._tcp.local`, `_mqtt._tcp.local`, `_matter._tcp.local`, `_arduino._tcp.local`, `_hap._tcp.local`
2. Sends SSDP `M-SEARCH` (`ST: ssdp:all`) on UDP `239.255.255.250:1900`.
3. Collects local private ARP neighbors (`arp -a`, skipped with `--no-arp`) plus any explicit `--probe-host` targets and checks TCP connectivity on:
   - `22` (`ssh` — Raspberry Pi / Linux SBC)
   - `80` / `443` (`http` / `https` — WLED / Shelly / Tasmota / router web UI)
   - `1883` (`mqtt` — Mosquitto / IoT broker)
   - `6053` (`esphome` — ESPHome Native API)
   - `7125` (`moonraker` — Klipper 3D Printer API)
   - `8123` (`home_assistant` — Home Assistant Core)
   - `8266` (`webrepl` — MicroPython WebREPL)

### Smart-Device Adapter Auto-Detection (`smart-device`)
When `--adapter auto` is selected without an explicit `--endpoint`, probes run in sequence until an HTTP `2xx`/`3xx` JSON reply succeeds:
1. `wled` -> `/json/info`
2. `shelly` -> `/rpc/Shelly.GetDeviceInfo`
3. `tasmota` -> `/cm?cmnd=Status%200`
4. `home_assistant` -> `/api/` *(pass `--token` if auth is enabled)*
5. `moonraker` -> `/server/info`
6. `generic` -> `/`

### Raspberry Pi SSH Presets (`rpi-exec`)
Targets validate cleanly against shell metacharacters (`;`, `&`, `|`, `` ` ``, `$`, newlines) and execute via `ssh -o BatchMode=yes -o ConnectTimeout=5`:
- `sysinfo`: Kernel version, `/proc/device-tree/model`, uptime, LAN IPs (`hostname -I`)
- `vcgencmd`: SoC temperature & `get_throttled` under-voltage/thermal bitmask
- `usb`: `lsusb` + `/dev/ttyUSB*` / `/dev/ttyACM*` devices attached to the Pi
- `i2c`: `i2cdetect` scan across available `/dev/i2c-*` buses
- `gpio`: `pinctrl` / `raspi-gpio get` / `gpioinfo` pin states
- `services`: Running systemd units (`mosquitto`, `homeassistant`, `klipper`, etc.)

---

## 5. Navigable 3-Bus Network Topology Map (`device-map` & Dashboard Tab 5)

`build_device_network_map(...)` combines USB, Bluetooth, and Wi-Fi scan envelopes into an `ev:<sha256>` graph (`elec_core.device_network_map/1`) with center controller hub, USB/Serial wing (cyan), Bluetooth BLE & Classic SPP wing (amber), Wi-Fi/LAN wing (green), inferred protocol cross-links (`MQTT_PUBSUB`, `INTEGRATES_WITH`, `BLE_PROXY_BRIDGE`, `BLE_GATEWAY`), and per-node `nav_actions`:

```powershell
# Scan live buses & emit topology JSON + standalone SVG diagram
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py device-map --svg topology.svg

# Preview sample 3-bus USB + Bluetooth + Wi-Fi lab
python .agents/skills/electronics-bench-architect/scripts/elec_cli.py device-map --demo --svg demo_topology.svg
```

In the Browser Workbench (`elec_cli.py dashboard --open`, **USB, Bluetooth & Wi-Fi Devices** tab), clicking any device node in the SVG highlights its active links and exposes one-click navigation buttons to jump directly into Serial UART, `esptool`, `mpremote`, BLE GATT Inspector / Char I/O, Classic RFCOMM SPP, Smart Home REST, MQTT, WebREPL, Raspberry Pi SSH, Data Extraction, or the device's web UI.

---

## 6. Device Data Extraction: Snapshots, System & Firmware Dumps

Read-only extraction captures hardware state cleanly, redacts keys/passwords, and seals outputs with SHA-256 (`snap:<sha256>` + `ev:<sha256>`):

- **Unified Workbench Snapshot (`snapshot`):** Captures USB inventory, Bluetooth (`bt-scan` + optional `--bt-address` GATT dump), Wi-Fi scan, Network Map, plus optional Smart Home REST config, MQTT broker topic capture, and Raspberry Pi SSH dump into `snapshot_manifest.json`.
- **ESP32 / ESP8266 Flash Firmware Dump (`dump-firmware`):**
  - **Live extraction:** Runs read-only `esptool read_flash <offset> <size> <out.bin>` (bounded `1..16 MiB`).
  - **Automatic image verification (`inspect_firmware_image`):** Checks Espressif `0xE9` SPI boot headers, decodes `0xAA 0x50` partition tables (`nvs`, `otadata`, `app0`, `spiffs`, `littlefs`), measures `0xFF` erase ratio & Shannon entropy (`0..8`), and computes SHA-256/MD5 + sanitized ASCII string previews.
- **BLE GATT, MicroPython, Pi & Serial Dumps (`dump-system`):**
  - `--bt-address AA:BB:CC:11:22:33`: Connects via `bleak`, enumerates all GATT services/characteristics, reads up to `64` readable characteristics (UTF-8 / uint_le / hex), and redacts secrets.
  - `--rpi-target pi@raspberrypi.local`: Consolidated 8-section Pi telemetry dump (`SYSINFO`, `VCGENCMD`, `MEMDISK`, `NET`, `USB`, `I2C`, `GPIO`, `SERVICES`), written to `rpi_system_dump.json` when `--out-dir` is given.
  - `--mpremote-target COM3`: Lists `:` and pulls MicroPython code/config files (`boot.py`, `main.py`, configs) with SHA-256 checksums.
  - `--smart-url http://192.168.1.40`: Backs up multi-endpoint REST configs (`WLED`: `/json/info`, `/json/state`, `/json/presets`; `Shelly Gen2`: `GetDeviceInfo`/`GetConfig`/`GetStatus`; `Tasmota`: `Status 0`; `Home Assistant`: `/api/config`, `/api/states`; `Klipper Moonraker`: `/server/info`, `/printer/objects/list`) with recursive secret redaction (`password`, `secret`, `token`, `psk`, `api_key`, `passphrase`).
  - `--serial-port COM3 --lines 100`: Captures a bounded UART transcript to `serial_capture.txt` + SHA-256.

### Output Verdicts & Snapshot Format
- **`inspect_firmware_image` Verdicts:**
  - `valid_espressif_dump`: Contains valid `0xE9` SPI boot header(s) and/or `0xAA 0x50` partition table entries (`factory`, `ota_0`, `nvs`, `spiffs`, `littlefs`).
  - `empty_or_erased_flash`: No Espressif headers/partitions found and `> 98%` `0xFF` (erased) or `0x00` bytes.
  - `non_blank_binary_dump`: Populated binary data without standard Espressif boot headers.
- **`pack_device_snapshot` Output:** Emits `snapshot_id` (`snap:<sha256>`) inside `elec_core.device_snapshot/1` (`ev:<sha256>`), writing `snapshot_manifest.json` plus one `<section>.json` per captured section when `--out-dir` is set.
