---
name: usb-wifi-device-bridge
description: Interact with connected USB/Serial and Wi-Fi devices (ESP32, Raspberry Pi, MicroPython/CircuitPython, Arduino, MQTT brokers, Home Assistant, WLED, Shelly, Tasmota & WebREPL) with read-first safety gates.
---

# USB & Wi-Fi Device Bridge

Live hardware discovery & interaction across USB/UART and LAN/Wi-Fi protocols:
- `usb-scan`: Enumerate USB-Serial/COM/TTY & PnP devices (`VID:PID` chip identification for CP210x, CH340, Espressif USB-JTAG, FTDI, RP2040/Pico, Arduino, ST-Link)
- `serial-io`: Bounded UART read / AT / JSON-line query via `pyserial` (with write gated by `--confirm`)
- `esp-info` / `mpremote-run`: Espressif ROM bootloader (`esptool`) & MicroPython REPL/filesystem (`mpremote`) inspection or confirmed actions
- `wifi-scan`: Pure-stdlib active mDNS (`224.0.0.251:5353`), SSDP (`239.255.255.250:1900`), LAN neighbor & TCP IoT service probe (`22`, `80`, `1883`, `6053`, `8123`, `8266`)
- `smart-device`, `mqtt-sub`, `mqtt-pub`, `webrepl`, `rpi-exec`: Control smart home REST endpoints, MQTT v3.1.1 topics, MicroPython WebREPL, and Raspberry Pi SSH presets safely.
- `device-map`, `snapshot`, `dump-firmware`, `dump-system`: Build navigable USB+Wi-Fi topology SVG maps, extract read-only ESP32/8266 flash binaries (`0xE9`/`0xAA50` partition verification), pull MicroPython filesystems, capture Raspberry Pi multi-section SSH dumps, and seal hardware/smart-home snapshots (`snap:<sha256>`).
