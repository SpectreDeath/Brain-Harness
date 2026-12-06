---
name: usb-wifi-device-bridge
description: Interact with connected USB/Serial, Bluetooth (BLE GATT + Classic SPP), and Wi-Fi devices (ESP32, nRF52, Raspberry Pi, MQTT, WLED & WebREPL) with read-first gates. Do not use for offensive pentesting.
---

# USB, Bluetooth & Wi-Fi Device Bridge

Live hardware discovery & interaction across USB/UART, Bluetooth LE / Classic SPP, and LAN/Wi-Fi protocols:
- `usb-scan`: Enumerate USB-Serial/COM/TTY & PnP devices (`VID:PID` chip identification for CP210x, CH340, Espressif USB-JTAG, FTDI, RP2040/Pico, Arduino, ST-Link)
- `bt-scan`, `bt-gatt`, `bt-char`, `bt-rfcomm`: Scan nearby BLE advertisements via `bleak` + paired Windows `BTHPORT`/`BTHENUM` COM ports, enumerate & dump GATT services/characteristics, perform confirm-gated GATT characteristic writes, and connect to Classic Bluetooth SPP/RFCOMM sockets (`AF_BLUETOOTH`).
- `serial-io`: Bounded UART read / AT / JSON-line query via `pyserial` (with write gated by `--confirm`)
- `esp-info` / `mpremote-run`: Espressif ROM bootloader (`esptool`) & MicroPython REPL/filesystem (`mpremote`) inspection or confirmed actions
- `wifi-scan`: Pure-stdlib active mDNS (`224.0.0.251:5353`), SSDP (`239.255.255.250:1900`), LAN neighbor & TCP IoT service probe (`22`, `80`, `1883`, `6053`, `8123`, `8266`)
- `smart-device`, `mqtt-sub`, `mqtt-pub`, `webrepl`, `rpi-exec`: Control smart home REST endpoints, MQTT v3.1.1 topics, MicroPython WebREPL, and Raspberry Pi SSH presets safely.
- `device-map`, `snapshot`, `dump-firmware`, `dump-system`: Build navigable 3-bus (USB+Bluetooth+Wi-Fi) topology SVG maps, extract read-only ESP32/8266 flash binaries (`0xE9`/`0xAA50` partition verification), dump BLE GATT characteristics, pull MicroPython filesystems, capture Raspberry Pi multi-section SSH dumps, and seal hardware/smart-home snapshots (`snap:<sha256>`).

## Anti-Patterns
- **Unconfirmed Hardware Write** — Never transmit UART TX, MQTT publish, GATT write, or RFCOMM bytes without `--confirm`.
