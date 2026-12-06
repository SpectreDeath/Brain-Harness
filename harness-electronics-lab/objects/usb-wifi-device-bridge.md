# Object: USB & Wi-Fi Device Bridge

Links: [Objects Index](_index.md) | [CLI Reference](../docs/CLI_REFERENCE.md)

- **Core module:** [`_tools/elec_core/device_bridge.py`](../_tools/elec_core/device_bridge.py) (100% pure stdlib)
- **Host transports:** [`.agents/skills/usb-wifi-device-bridge/scripts/host_transports.py`](../.agents/skills/usb-wifi-device-bridge/scripts/host_transports.py) (`pyserial`, `esptool`, `mpremote`, `ssh`, Windows `Get-PnpDevice`, ARP)
- **Protocols:** USB-Serial `VID:PID` (`winreg`/sysfs), mDNS (`224.0.0.251:5353`), SSDP (`239.255.255.250:1900`), MQTT v3.1.1, HTTP REST (WLED/Shelly/Tasmota/Home Assistant/Moonraker), MicroPython WebREPL (`:8266`), Raspberry Pi SSH.
- **Topology & Extraction:** Navigable Device Network Map + SVG (`device-map`), unified `snap:<sha256>` snapshots (`snapshot`), read-only ESP32/8266 flash extraction & `0xE9`/`0xAA50` header verification (`dump-firmware`), Raspberry Pi 8-section SSH system dumps & MicroPython FS / Smart Home / UART capture (`dump-system`).
