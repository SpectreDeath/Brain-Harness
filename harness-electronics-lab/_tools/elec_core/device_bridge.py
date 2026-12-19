"""Layer 1: Pure-stdlib USB, Serial, Wi-Fi (mDNS/SSDP/TCP), MQTT, WebREPL & Smart-Device adapter seam."""

from __future__ import annotations

import base64
import glob
import hashlib
import html
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import struct
import sys
import time
from typing import Any, Sequence
import urllib.error
import urllib.parse
import urllib.request

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import TargetFailure, canonical_json, redact_sensitive_text, sha256_hex, utc_now_iso

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows hosts
    winreg = None  # type: ignore[assignment]

MDNS_MCAST_ADDR = "224.0.0.251"
MDNS_PORT = 5353
SSDP_MCAST_ADDR = "239.255.255.250"
SSDP_PORT = 1900

DEFAULT_MDNS_SERVICES: tuple[str, ...] = (
    "_services._dns-sd._udp.local",
    "_esphome._tcp.local",
    "_http._tcp.local",
    "_ssh._tcp.local",
    "_mqtt._tcp.local",
    "_matter._tcp.local",
    "_arduino._tcp.local",
    "_hap._tcp.local",
)

COMMON_IOT_PORTS: dict[int, tuple[str, str]] = {
    22: ("ssh", "Raspberry Pi / Linux SSH"),
    80: ("http", "HTTP Device / WLED / Tasmota / Shelly Web UI"),
    443: ("https", "HTTPS Device API"),
    1883: ("mqtt", "MQTT v3.1.1/5.0 Broker (Mosquitto)"),
    6053: ("esphome", "ESPHome Native Protobuf API"),
    7125: ("moonraker", "Klipper 3D Printer Moonraker API"),
    8123: ("home_assistant", "Home Assistant Core HTTP/WS"),
    8266: ("webrepl", "MicroPython WebREPL WebSocket"),
}

USB_VID_PID_CATALOG: tuple[dict[str, Any], ...] = (
    {"vid": "303A", "pid": "1001", "vendor": "Espressif", "chip": "ESP32 USB-JTAG/Serial", "family": "esp32", "default_baud": 115200, "tools": ["esptool", "mpremote", "serial-io"]},
    {"vid": "303A", "pid": "0002", "vendor": "Espressif", "chip": "ESP32-S2 USB-CDC", "family": "esp32", "default_baud": 115200, "tools": ["esptool", "mpremote", "serial-io"]},
    {"vid": "303A", "pid": "*", "vendor": "Espressif", "chip": "Espressif Native USB", "family": "esp32", "default_baud": 115200, "tools": ["esptool", "mpremote", "serial-io"]},
    {"vid": "10C4", "pid": "EA60", "vendor": "Silicon Labs", "chip": "CP2102/CP2104 UART", "family": "esp32_or_uart", "default_baud": 115200, "tools": ["esptool", "mpremote", "serial-io"]},
    {"vid": "1A86", "pid": "7523", "vendor": "QinHeng", "chip": "CH340 USB-Serial", "family": "esp32_arduino_uart", "default_baud": 115200, "tools": ["esptool", "mpremote", "arduino-cli", "serial-io"]},
    {"vid": "1A86", "pid": "55D4", "vendor": "QinHeng", "chip": "CH9102 USB-Serial", "family": "esp32_uart", "default_baud": 115200, "tools": ["esptool", "mpremote", "serial-io"]},
    {"vid": "0403", "pid": "6001", "vendor": "FTDI", "chip": "FT232R USB-UART", "family": "uart_bridge", "default_baud": 115200, "tools": ["serial-io", "esptool", "arduino-cli"]},
    {"vid": "0403", "pid": "6015", "vendor": "FTDI", "chip": "FT-X / FT231X UART", "family": "uart_bridge", "default_baud": 115200, "tools": ["serial-io"]},
    {"vid": "2E8A", "pid": "0005", "vendor": "Raspberry Pi", "chip": "RP2040 MicroPython CDC", "family": "raspberry_pi_pico", "default_baud": 115200, "tools": ["mpremote", "serial-io"]},
    {"vid": "2E8A", "pid": "0003", "vendor": "Raspberry Pi", "chip": "RP2040 UF2 Bootloader", "family": "raspberry_pi_pico", "default_baud": 115200, "tools": ["uf2_copy", "picotool"]},
    {"vid": "2E8A", "pid": "*", "vendor": "Raspberry Pi", "chip": "RP2040 / Pi Debugprobe", "family": "raspberry_pi_pico", "default_baud": 115200, "tools": ["mpremote", "openocd", "serial-io"]},
    {"vid": "2341", "pid": "*", "vendor": "Arduino", "chip": "Arduino Official USB", "family": "arduino", "default_baud": 9600, "tools": ["arduino-cli", "serial-io"]},
    {"vid": "2A03", "pid": "*", "vendor": "Arduino.org", "chip": "Arduino AVR/ARM USB", "family": "arduino", "default_baud": 9600, "tools": ["arduino-cli", "serial-io"]},
    {"vid": "239A", "pid": "*", "vendor": "Adafruit", "chip": "CircuitPython / UF2 Board", "family": "circuitpython", "default_baud": 115200, "tools": ["mpremote", "serial-io"]},
    {"vid": "0483", "pid": "*", "vendor": "STMicroelectronics", "chip": "STM32 Virtual COM / ST-Link", "family": "stm32", "default_baud": 115200, "tools": ["serial-io", "stlink"]},
    {"vid": "16C0", "pid": "*", "vendor": "PJRC", "chip": "Teensy USB Serial", "family": "teensy", "default_baud": 115200, "tools": ["arduino-cli", "serial-io"]},
    {"vid": "1915", "pid": "*", "vendor": "Nordic Semi", "chip": "nRF52 / nRF53 USB CDC", "family": "nordic_ble", "default_baud": 115200, "tools": ["serial-io"]},
    {"vid": "0D28", "pid": "*", "vendor": "ARM Mbed", "chip": "CMSIS-DAP / BBC micro:bit", "family": "mbed_dap", "default_baud": 115200, "tools": ["mpremote", "serial-io"]},
    {"vid": "0925", "pid": "3881", "vendor": "Saleae / Cypress", "chip": "FX2LP Logic Analyzer", "family": "logic_analyzer", "default_baud": 0, "tools": ["sigrok-cli", "pulseview"]},
)

AGENT_HW_TOOLS_CATALOG: tuple[dict[str, Any], ...] = (
    {"name": "pyserial", "transport": "usb_serial", "role": "Cross-platform UART COM/TTY enumeration & serial R/W", "targets": ["ESP32", "Arduino", "RP2040", "AT modems", "SCPI instruments"]},
    {"name": "esptool", "transport": "usb_serial", "role": "Espressif ROM bootloader flash, chip_id, flash_id & MAC inspection", "targets": ["ESP8266", "ESP32", "ESP32-S2", "ESP32-S3", "ESP32-C3", "ESP32-C6"]},
    {"name": "mpremote", "transport": "usb_serial", "role": "MicroPython REPL execution, filesystem sync (ls/cp/cat) & soft reset", "targets": ["ESP32 MicroPython", "Raspberry Pi Pico RP2040", "STM32 Pyboard"]},
    {"name": "arduino-cli", "transport": "usb_serial", "role": "Board detection, headless compile/upload & serial monitor", "targets": ["Arduino AVR", "SAMD", "ESP32", "Teensy"]},
    {"name": "Serial MCP", "transport": "usb_serial", "role": "Agent JSON-RPC bridge exposing list_ports/read/write UART streams safely", "targets": ["Any USB-UART/CDC device"]},
    {"name": "mDNS / Zeroconf", "transport": "wifi_lan", "role": "Multicast DNS (224.0.0.251:5353) discovery for _esphome, _ssh, _mqtt, _matter", "targets": ["ESPHome", "Raspberry Pi", "HomeKit/HAP", "Arduino OTA"]},
    {"name": "SSDP / UPnP", "transport": "wifi_lan", "role": "UDP 239.255.255.250:1900 M-SEARCH discovery for smart home gateways & plugs", "targets": ["Routers", "Hue/Smart hubs", "Media & DLNA", "Sonos"]},
    {"name": "MQTT (paho / raw TCP 1883)", "transport": "wifi_lan", "role": "Pub/Sub telemetry & actuator commands to local brokers", "targets": ["Mosquitto on RPi", "Tasmota", "Zigbee2MQTT", "ESP32 MQTT nodes"]},
    {"name": "Home Assistant / WLED / Shelly / Tasmota REST", "transport": "wifi_lan", "role": "HTTP/JSON state inspection & guarded smart-device actuation", "targets": ["Home Assistant", "WLED LED strips", "Shelly relays", "Tasmota plugs"]},
    {"name": "MicroPython WebREPL (WS 8266)", "transport": "wifi_lan", "role": "Wireless Python REPL over RFC-6455 WebSocket on port 8266", "targets": ["ESP32/ESP8266 MicroPython Wi-Fi"]},
    {"name": "OpenSSH (ssh / scp)", "transport": "wifi_lan", "role": "Encrypted shell, GPIO/I2C inspection & vcgencmd telemetry on Linux SBCs", "targets": ["Raspberry Pi OS", "BeagleBone", "Orange Pi"]},
    {"name": "bleak (WinRT / BlueZ / CoreBluetooth)", "transport": "bluetooth_ble", "role": "Async BLE advertisement scan, GATT service/characteristic read/write & full GATT dump", "targets": ["ESP32-S3/C3 BLE", "nRF52/nRF53", "RP2040-W BLE", "BLE Sensors"]},
    {"name": "RFCOMM / Bluetooth SPP", "transport": "bluetooth_classic", "role": "Classic Bluetooth Serial Port Profile (AF_BLUETOOTH / BTHENUM COM) telemetry & TX", "targets": ["HC-05/HC-06", "ESP32 BT Classic", "OBD-II / GPS pucks"]},
)

BLE_COMPANY_IDS: dict[int, str] = {
    0x0002: "Intel Corp.",
    0x0006: "Microsoft",
    0x000A: "Qualcomm / CSR",
    0x000D: "Texas Instruments",
    0x000F: "Broadcom / Raspberry Pi",
    0x0030: "STMicroelectronics",
    0x0046: "MediaTek",
    0x004C: "Apple",
    0x0059: "Nordic Semiconductor",
    0x0075: "Samsung Electronics",
    0x00E0: "Google",
    0x0131: "Cypress / Infineon",
    0x0157: "Anhui Huami (Amazfit)",
    0x02E5: "Espressif Systems",
    0x038F: "Xiaomi",
    0x0822: "Adafruit Industries",
}

GATT_SERVICE_UUIDS: dict[str, str] = {
    "1800": "Generic Access",
    "1801": "Generic Attribute",
    "180a": "Device Information",
    "180d": "Heart Rate",
    "180f": "Battery Service",
    "1815": "Automation IO",
    "181a": "Environmental Sensing",
    "181c": "User Data",
    "1827": "Mesh Provisioning",
    "fe95": "Xiaomi MiJia / MiBeacon",
    "ffe0": "HM-10 / Telink Serial Bridge",
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e": "Nordic UART Service (NUS)",
}

GATT_CHAR_UUIDS: dict[str, str] = {
    "2a00": "Device Name",
    "2a01": "Appearance",
    "2a19": "Battery Level",
    "2a24": "Model Number String",
    "2a25": "Serial Number String",
    "2a26": "Firmware Revision String",
    "2a27": "Hardware Revision String",
    "2a28": "Software Revision String",
    "2a29": "Manufacturer Name String",
    "2a37": "Heart Rate Measurement",
    "2a6e": "Temperature",
    "2a6f": "Humidity",
    "2a6d": "Pressure",
    "ffe1": "HM-10 Serial RX/TX",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e": "NUS RX Characteristic (Write)",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e": "NUS TX Characteristic (Notify/Read)",
}


def resolve_gatt_uuid(uuid: str) -> str:
    """Resolve a 16-bit/128-bit Bluetooth GATT service or characteristic UUID to a friendly name."""
    raw = str(uuid or "").strip().lower()
    if not raw:
        return "Unknown UUID"
    if raw in GATT_SERVICE_UUIDS:
        return GATT_SERVICE_UUIDS[raw]
    if raw in GATT_CHAR_UUIDS:
        return GATT_CHAR_UUIDS[raw]
    if raw.startswith("0000") and raw.endswith("-0000-1000-8000-00805f9b34fb") and len(raw) == 36:
        short = raw[4:8]
        if short in GATT_SERVICE_UUIDS:
            return GATT_SERVICE_UUIDS[short]
        if short in GATT_CHAR_UUIDS:
            return GATT_CHAR_UUIDS[short]
    return raw


def _normalize_bt_mac(raw: str) -> str:
    cleaned = re.sub(r"[^0-9A-Fa-f]", "", str(raw or ""))
    if len(cleaned) == 12:
        return ":".join(cleaned[i : i + 2].upper() for i in range(0, 12, 2))
    return str(raw or "").strip().upper()


def identify_bt_hardware(
    *,
    address: str = "",
    name: str = "",
    manufacturer_ids: Sequence[int] | None = None,
    service_uuids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Identify Bluetooth silicon vendor, device family & recommended diagnostic tools."""
    mids = [int(m) for m in (manufacturer_ids or []) if isinstance(m, int) or str(m).isdigit()]
    vendor = next((BLE_COMPANY_IDS[m] for m in mids if m in BLE_COMPANY_IDS), "")
    svcs_low = " ".join(str(s).lower() for s in (service_uuids or []))
    low_name = str(name or "").lower()

    if 0x02E5 in mids or "esp" in low_name:
        family = "esp32_ble"
        vendor = vendor or "Espressif Systems"
        tools = ["bt-gatt", "bt-char", "bt-rfcomm"]
    elif 0x0059 in mids or "6e400001" in svcs_low or "nrf" in low_name or "adafruit" in low_name:
        family = "nordic_uart_ble"
        vendor = vendor or "Nordic Semiconductor"
        tools = ["bt-gatt", "bt-char"]
    elif "ffe0" in svcs_low or "hc-05" in low_name or "hc-06" in low_name or "spp" in low_name:
        family = "bt_spp_serial"
        vendor = vendor or "Classic / HM-10 Serial Bridge"
        tools = ["bt-rfcomm", "bt-gatt"]
    elif "181a" in svcs_low or "180f" in svcs_low or "sensor" in low_name:
        family = "ble_sensor_node"
        vendor = vendor or "Bluetooth SIG Sensor"
        tools = ["bt-gatt", "bt-char"]
    else:
        family = "bluetooth_device"
        vendor = vendor or "Bluetooth Device"
        tools = ["bt-gatt", "bt-char"]

    return {
        "address": _normalize_bt_mac(address),
        "vendor": vendor,
        "family": family,
        "tools": tools,
    }

RPI_READONLY_PRESETS: dict[str, tuple[str, str]] = {
    "sysinfo": ("uname -a; cat /proc/device-tree/model 2>/dev/null || true; uptime; hostname -I", "OS, Pi board model, uptime & LAN IPs"),
    "vcgencmd": ("vcgencmd measure_temp 2>/dev/null || cat /sys/class/thermal/thermal_zone0/temp; vcgencmd get_throttled 2>/dev/null || true", "SoC temperature & under-voltage/throttle flags"),
    "usb": ("lsusb; ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true", "USB hubs, bridges & connected MCUs on Pi USB ports"),
    "i2c": ("i2cdetect -l 2>/dev/null; for b in /dev/i2c-*; do bnum=${b##*-}; echo \"=== i2c-$bnum ===\"; i2cdetect -y \"$bnum\" 2>/dev/null || true; done", "Attached I2C sensor bus addresses"),
    "gpio": ("pinctrl 2>/dev/null || raspi-gpio get 2>/dev/null || gpioinfo 2>/dev/null | head -n 45", "BCM GPIO pin alt-function & logic levels"),
    "services": ("systemctl list-units --type=service --state=running --no-pager | head -n 30", "Active daemons (mosquitto, homeassistant, klipper, ssh)"),
}


def identify_usb_hardware(vid: str | None = None, pid: str | None = None, friendly_name: str = "") -> dict[str, Any]:
    """Match USB VID/PID or PnP description to controller family & recommended agent CLI tools."""
    v = (vid or "").strip().upper().replace("0X", "")
    p = (pid or "").strip().upper().replace("0X", "")
    if v and p:
        for row in USB_VID_PID_CATALOG:
            if row["vid"] == v and row["pid"] == p:
                return dict(row)
    if v:
        for row in USB_VID_PID_CATALOG:
            if row["vid"] == v and row["pid"] == "*":
                return dict(row)
    low = friendly_name.lower()
    if "cp210" in low:
        return dict(USB_VID_PID_CATALOG[3])
    if "ch340" in low or "ch341" in low:
        return dict(USB_VID_PID_CATALOG[4])
    if "ftdi" in low or "ft232" in low:
        return dict(USB_VID_PID_CATALOG[6])
    if "arduino" in low:
        return dict(USB_VID_PID_CATALOG[11])
    if "pico" in low or "rp2040" in low:
        return dict(USB_VID_PID_CATALOG[8])
    return {
        "vid": v or "UNKNOWN",
        "pid": p or "UNKNOWN",
        "vendor": "Generic",
        "chip": "USB-Serial / Unknown Device",
        "family": "generic_serial",
        "default_baud": 115200,
        "tools": ["serial-io"],
    }


def _extract_vid_pid(text: str) -> tuple[str | None, str | None]:
    m = re.search(r"(?i)VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", text)
    if m:
        return m.group(1).upper(), m.group(2).upper()
    m2 = re.search(r"(?i)([0-9A-F]{4}):([0-9A-F]{4})", text)
    if m2:
        return m2.group(1).upper(), m2.group(2).upper()
    return None, None


def _scan_windows_registry_ports() -> list[dict[str, Any]]:
    if winreg is None:
        return []
    raw_ports: list[tuple[str, str]] = []
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
        idx = 0
        while True:
            try:
                dev_path, com_name, _ = winreg.EnumValue(key, idx)
                raw_ports.append((str(com_name), str(dev_path)))
                idx += 1
            except OSError:
                break
        winreg.CloseKey(key)
    except OSError:
        return []

    usb_meta: dict[str, dict[str, str]] = {}
    try:
        usb_root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\USB")
        vi = 0
        while True:
            try:
                vp_name = winreg.EnumKey(usb_root, vi)
                vi += 1
            except OSError:
                break
            try:
                vp_key = winreg.OpenKey(usb_root, vp_name)
                ii = 0
                while True:
                    try:
                        inst = winreg.EnumKey(vp_key, ii)
                        ii += 1
                    except OSError:
                        break
                    try:
                        inst_key = winreg.OpenKey(vp_key, inst)
                        friendly = ""
                        port_name = ""
                        try:
                            friendly = str(winreg.QueryValueEx(inst_key, "FriendlyName")[0])
                        except OSError:
                            pass
                        try:
                            dev_params = winreg.OpenKey(inst_key, "Device Parameters")
                            port_name = str(winreg.QueryValueEx(dev_params, "PortName")[0])
                            winreg.CloseKey(dev_params)
                        except OSError:
                            pass
                        winreg.CloseKey(inst_key)
                        if not port_name and "(COM" in friendly:
                            pm = re.search(r"\((COM\d+)\)", friendly, re.I)
                            if pm:
                                port_name = pm.group(1).upper()
                        if port_name:
                            usb_meta[port_name.upper()] = {"pnp_id": f"USB\\{vp_name}\\{inst}", "friendly_name": friendly}
                    except OSError:
                        continue
                winreg.CloseKey(vp_key)
            except OSError:
                continue
        winreg.CloseKey(usb_root)
    except OSError:
        pass

    results: list[dict[str, Any]] = []
    for com_name, dev_path in sorted(raw_ports, key=lambda r: r[0]):
        meta = usb_meta.get(com_name.upper(), {})
        pnp_id = meta.get("pnp_id", "")
        friendly = meta.get("friendly_name", dev_path)
        vid, pid = _extract_vid_pid(pnp_id)
        hw = identify_usb_hardware(vid, pid, friendly)
        results.append({
            "port": com_name,
            "device_path": dev_path,
            "friendly_name": friendly,
            "pnp_id": pnp_id or None,
            **hw,
        })
    return results


def _scan_posix_serial_ports() -> list[dict[str, Any]]:
    ports: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*", "/dev/cu.usb*", "/dev/cu.SLAB*", "/dev/cu.wchusb*"):
        for match in sorted(glob.glob(pattern)):
            if match in seen:
                continue
            seen.add(match)
            name = Path(match).name
            vid, pid, friendly = None, None, match
            sys_dev = Path(f"/sys/class/tty/{name}/device")
            try:
                resolved = sys_dev.resolve()
                for parent in (resolved, resolved.parent, resolved.parent.parent):
                    vf, pf = parent / "idVendor", parent / "idProduct"
                    if vf.is_file() and pf.is_file():
                        vid = vf.read_text(encoding="utf-8", errors="ignore").strip().upper()
                        pid = pf.read_text(encoding="utf-8", errors="ignore").strip().upper()
                        prod = parent / "product"
                        if prod.is_file():
                            friendly = prod.read_text(encoding="utf-8", errors="ignore").strip()
                        break
            except OSError:
                pass
            hw = identify_usb_hardware(vid, pid, friendly)
            ports.append({"port": match, "device_path": match, "friendly_name": friendly, "pnp_id": None, **hw})
    return ports


def discover_usb_devices(*, injected_ports: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Discover USB-Serial / COM / TTY boards via pure-stdlib host registry/sysfs & identify chip families."""
    devices: list[dict[str, Any]] = []
    if injected_ports is not None:
        for raw in injected_ports:
            port = str(raw.get("port") or raw.get("device") or "").strip()
            if not port:
                continue
            vid, pid = _extract_vid_pid(str(raw.get("pnp_id") or raw.get("hwid") or ""))
            vid = str(raw.get("vid") or vid or "")
            pid = str(raw.get("pid") or pid or "")
            friendly = str(raw.get("friendly_name") or raw.get("description") or port)
            hw = identify_usb_hardware(vid or None, pid or None, friendly)
            devices.append({
                "port": port,
                "device_path": str(raw.get("device_path") or port),
                "friendly_name": friendly,
                "pnp_id": raw.get("pnp_id"),
                **hw,
            })
        mode = "offline_capture"
    else:
        devices = _scan_windows_registry_ports() if sys.platform == "win32" else _scan_posix_serial_ports()
        mode = "analytical"

    data = {
        "platform": sys.platform,
        "device_count": len(devices),
        "devices": devices,
        "supported_families": sorted({str(r["family"]) for r in USB_VID_PID_CATALOG}),
    }
    return make_envelope(
        target_path="usb_serial_bus",
        detected_kind="elec_usb_discovery",
        facets={"usb_devices": make_facet("usb_devices", data, coverage=CoverageDeclaration.complete("root"), item_count=len(devices))},
        signatures=[make_signature("device_bridge", "usb_scan", {"count": len(devices)})],
        source_mode=mode,
    )


def _encode_dns_name(name: str) -> bytes:
    parts = [p for p in name.strip(".").split(".") if p]
    return b"".join(bytes([len(p)]) + p.encode("utf-8") for p in parts) + b"\x00"


def _decode_dns_name(buf: bytes, offset: int, *, depth: int = 0) -> tuple[str, int]:
    if depth > 10 or offset >= len(buf):
        return "", min(len(buf), offset + 1)
    labels: list[str] = []
    cur = offset
    jumped = False
    end_off = offset
    while cur < len(buf):
        ln = buf[cur]
        if ln == 0:
            if not jumped:
                end_off = cur + 1
            break
        if (ln & 0xC0) == 0xC0:
            if cur + 1 >= len(buf):
                break
            ptr = ((ln & 0x3F) << 8) | buf[cur + 1]
            if not jumped:
                end_off = cur + 2
                jumped = True
            sub_name, _ = _decode_dns_name(buf, ptr, depth=depth + 1)
            if sub_name:
                labels.append(sub_name)
            break
        cur += 1
        labels.append(buf[cur : cur + ln].decode("utf-8", errors="replace"))
        cur += ln
        if not jumped:
            end_off = cur
    return ".".join(labels), end_off


def build_mdns_query(services: Sequence[str] = DEFAULT_MDNS_SERVICES, *, tx_id: int = 0) -> bytes:
    """Build an RFC 6762 multicast DNS PTR query packet."""
    svcs = [s for s in services if s.strip()]
    header = struct.pack("!HHHHHH", tx_id & 0xFFFF, 0x0000, len(svcs), 0, 0, 0)
    questions = b"".join(_encode_dns_name(svc) + struct.pack("!HH", 12, 1) for svc in svcs)
    return header + questions


def parse_mdns_response(packet: bytes) -> dict[str, Any]:
    """Decode RFC 6762 DNS-SD records (A, PTR, TXT, SRV, AAAA) cleanly."""
    if len(packet) < 12:
        return {"records": [], "a_records": {}, "ptr_records": [], "srv_records": [], "txt_records": []}
    _, _, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", packet[:12])
    off = 12
    for _ in range(qdcount):
        if off >= len(packet):
            return {"records": [], "a_records": {}, "ptr_records": [], "srv_records": [], "txt_records": []}
        _, off = _decode_dns_name(packet, off)
        off += 4

    records: list[dict[str, Any]] = []
    a_records: dict[str, str] = {}
    ptr_records: list[dict[str, str]] = []
    srv_records: list[dict[str, Any]] = []
    txt_records: list[dict[str, Any]] = []

    total_rr = ancount + nscount + arcount
    for _ in range(total_rr):
        if off + 10 > len(packet):
            break
        rname, off = _decode_dns_name(packet, off)
        if off + 10 > len(packet):
            break
        rtype, rclass, ttl, rdlen = struct.unpack("!HHIH", packet[off : off + 10])
        off += 10
        rdata_start = off
        rdata_end = min(len(packet), off + rdlen)
        rdata = packet[rdata_start:rdata_end]
        rec: dict[str, Any] = {"name": rname, "type": rtype, "ttl": ttl, "class": rclass & 0x7FFF}
        if rtype == 1 and len(rdata) == 4:
            ip = socket.inet_ntoa(rdata)
            rec["kind"] = "A"
            rec["ip"] = ip
            a_records[rname.lower()] = ip
        elif rtype == 12:
            target, _ = _decode_dns_name(packet, rdata_start)
            rec["kind"] = "PTR"
            rec["target"] = target
            ptr_records.append({"service": rname, "instance": target})
        elif rtype == 33 and len(rdata) >= 6:
            prio, weight, port = struct.unpack("!HHH", rdata[:6])
            target, _ = _decode_dns_name(packet, rdata_start + 6)
            rec["kind"] = "SRV"
            rec.update({"priority": prio, "weight": weight, "port": port, "target": target})
            srv_records.append({"instance": rname, "port": port, "target": target})
        elif rtype == 16:
            rec["kind"] = "TXT"
            kv: dict[str, str] = {}
            pos = 0
            while pos < len(rdata):
                sln = rdata[pos]
                pos += 1
                item = rdata[pos : pos + sln].decode("utf-8", errors="replace")
                pos += sln
                if "=" in item:
                    k, v = item.split("=", 1)
                    kv[k] = v
                elif item:
                    kv[item] = "true"
            rec["txt"] = kv
            txt_records.append({"instance": rname, "txt": kv})
        else:
            rec["kind"] = f"TYPE_{rtype}"
        records.append(rec)
        off = rdata_end

    return {
        "records": records,
        "a_records": a_records,
        "ptr_records": ptr_records,
        "srv_records": srv_records,
        "txt_records": txt_records,
    }


def build_ssdp_msearch(*, st: str = "ssdp:all", mx: int = 2) -> bytes:
    """Build an SSDP UPnP M-SEARCH multicast discovery datagram."""
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_MCAST_ADDR}:{SSDP_PORT}\r\n"
        'MAN: "ssdp:discover"\r\n'
        f"MX: {max(1, int(mx))}\r\n"
        f"ST: {st}\r\n\r\n"
    )
    return msg.encode("utf-8")


def parse_ssdp_response(packet: bytes, *, source_ip: str = "") -> dict[str, Any]:
    text = packet.decode("utf-8", errors="replace")
    headers: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return {
        "ip": source_ip,
        "location": headers.get("location", ""),
        "server": headers.get("server", ""),
        "st": headers.get("st", ""),
        "usn": headers.get("usn", ""),
    }


def probe_tcp_ports(host: str, ports: Sequence[int] = tuple(COMMON_IOT_PORTS), *, timeout_s: float = 0.25) -> list[dict[str, Any]]:
    """Open short non-destructive TCP sockets to identify common IoT / SBC services."""
    open_services: list[dict[str, Any]] = []
    for port in ports:
        p = int(port)
        if not (1 <= p <= 65535):
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        try:
            if sock.connect_ex((host, p)) == 0:
                svc, desc = COMMON_IOT_PORTS.get(p, (f"tcp_{p}", "Open TCP service"))
                open_services.append({"port": p, "service": svc, "description": desc})
        except OSError:
            pass
        finally:
            sock.close()
    return open_services


def _collect_udp_replies(payload: bytes, addr: tuple[str, int], timeout_s: float, *, max_packets: int = 64) -> list[tuple[bytes, str]]:
    replies: list[tuple[bytes, str]] = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(min(0.25, max(0.05, timeout_s)))
        sock.sendto(payload, addr)
        deadline = time.monotonic() + max(0.1, timeout_s)
        while len(replies) < max_packets and time.monotonic() < deadline:
            try:
                data, peer = sock.recvfrom(4096)
                replies.append((data, str(peer[0])))
            except socket.timeout:
                continue
            except OSError:
                break
    except OSError:
        pass
    finally:
        sock.close()
    return replies


def discover_wifi_devices(
    *,
    timeout_s: float = 1.2,
    probe_hosts: Sequence[str] = (),
    ports: Sequence[int] = tuple(COMMON_IOT_PORTS),
    injected_mdns_packets: Sequence[tuple[bytes, str]] | None = None,
    injected_ssdp_packets: Sequence[tuple[bytes, str]] | None = None,
) -> dict[str, Any]:
    """Discover Wi-Fi / LAN smart devices & SBCs via mDNS (224.0.0.251:5353), SSDP (239.255.255.250:1900), and TCP probes."""
    if injected_mdns_packets is not None or injected_ssdp_packets is not None:
        mdns_raw = list(injected_mdns_packets or ())
        ssdp_raw = list(injected_ssdp_packets or ())
        source_mode = "offline_capture"
    else:
        mdns_raw = _collect_udp_replies(build_mdns_query(), (MDNS_MCAST_ADDR, MDNS_PORT), timeout_s)
        ssdp_raw = _collect_udp_replies(build_ssdp_msearch(), (SSDP_MCAST_ADDR, SSDP_PORT), timeout_s)
        source_mode = "analytical"

    devices_by_key: dict[str, dict[str, Any]] = {}

    def _entry(key: str, ip: str = "", hostname: str = "") -> dict[str, Any]:
        if key not in devices_by_key:
            devices_by_key[key] = {
                "id": key,
                "ip": ip,
                "hostname": hostname,
                "services": [],
                "ports": [],
                "discovery_sources": [],
                "metadata": {},
            }
        dev = devices_by_key[key]
        if ip and not dev["ip"]:
            dev["ip"] = ip
        if hostname and not dev["hostname"]:
            dev["hostname"] = hostname
        return dev

    for pkt, peer_ip in mdns_raw:
        dec = parse_mdns_response(pkt)
        resolved_ips = {**dec["a_records"]}
        for srv in dec["srv_records"]:
            target = srv["target"].lower()
            ip = resolved_ips.get(target, peer_ip)
            dev = _entry(ip or target, ip=ip, hostname=srv["target"])
            if "mdns" not in dev["discovery_sources"]:
                dev["discovery_sources"].append("mdns")
            svc_label = f"{srv['instance']} (port {srv['port']})"
            if svc_label not in dev["services"]:
                dev["services"].append(svc_label)
            if srv["port"] not in dev["ports"]:
                dev["ports"].append(srv["port"])
        for ptr in dec["ptr_records"]:
            ip = resolved_ips.get(ptr["instance"].lower(), peer_ip)
            dev = _entry(ip or ptr["instance"], ip=ip, hostname=ptr["instance"])
            if "mdns" not in dev["discovery_sources"]:
                dev["discovery_sources"].append("mdns")
            if ptr["service"] not in dev["services"]:
                dev["services"].append(ptr["service"])
        for t in dec["txt_records"]:
            dev = _entry(peer_ip or t["instance"], ip=peer_ip)
            dev["metadata"].update(t["txt"])
        if not dec["srv_records"] and not dec["ptr_records"] and dec["a_records"]:
            for hname, ip in dec["a_records"].items():
                dev = _entry(ip, ip=ip, hostname=hname)
                if "mdns" not in dev["discovery_sources"]:
                    dev["discovery_sources"].append("mdns")

    for pkt, peer_ip in ssdp_raw:
        parsed = parse_ssdp_response(pkt, source_ip=peer_ip)
        dev = _entry(peer_ip or parsed["usn"], ip=peer_ip, hostname=parsed.get("server") or peer_ip)
        if "ssdp" not in dev["discovery_sources"]:
            dev["discovery_sources"].append("ssdp")
        if parsed["st"] and parsed["st"] not in dev["services"]:
            dev["services"].append(parsed["st"])
        if parsed["location"]:
            dev["metadata"]["ssdp_location"] = parsed["location"]

    for host in probe_hosts:
        clean_host = str(host or "").strip()
        if not clean_host:
            continue
        open_svcs = probe_tcp_ports(clean_host, ports=ports)
        if open_svcs:
            dev = _entry(clean_host, ip=clean_host, hostname=clean_host)
            if "tcp_probe" not in dev["discovery_sources"]:
                dev["discovery_sources"].append("tcp_probe")
            for item in open_svcs:
                if item["port"] not in dev["ports"]:
                    dev["ports"].append(item["port"])
                if item["service"] not in dev["services"]:
                    dev["services"].append(item["service"])

    devices = sorted(devices_by_key.values(), key=lambda d: (d["ip"], d["hostname"]))
    data = {
        "mdns_packets_received": len(mdns_raw),
        "ssdp_packets_received": len(ssdp_raw),
        "probed_hosts": list(probe_hosts),
        "device_count": len(devices),
        "devices": devices,
    }
    return make_envelope(
        target_path="wifi_lan_discovery",
        detected_kind="elec_wifi_discovery",
        facets={"wifi_devices": make_facet("wifi_devices", data, coverage=CoverageDeclaration.complete("root"), item_count=len(devices))},
        signatures=[make_signature("device_bridge", "wifi_scan", {"count": len(devices)})],
        source_mode=source_mode,
    )


def mqtt_encode_remaining_length(length: int) -> bytes:
    if length < 0 or length > 268_435_455:
        raise ValueError("MQTT remaining length out of range")
    out = bytearray()
    val = length
    while True:
        encoded = val % 128
        val //= 128
        if val > 0:
            encoded |= 128
        out.append(encoded)
        if val <= 0:
            break
    return bytes(out)


def _mqtt_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


def mqtt_build_connect(client_id: str = "elec-lab", *, username: str | None = None, password: str | None = None, keepalive_s: int = 30) -> bytes:
    flags = 0x02  # Clean Session
    payload = _mqtt_str(client_id)
    if username is not None:
        flags |= 0x80
        payload += _mqtt_str(username)
        if password is not None:
            flags |= 0x40
            payload += _mqtt_str(password)
    var_hdr = _mqtt_str("MQTT") + bytes([0x04, flags]) + struct.pack("!H", keepalive_s)
    rem = len(var_hdr) + len(payload)
    return b"\x10" + mqtt_encode_remaining_length(rem) + var_hdr + payload


def mqtt_build_publish(topic: str, message: str, *, retain: bool = False) -> bytes:
    var_hdr = _mqtt_str(topic)
    payload = message.encode("utf-8")
    pkt_type = 0x31 if retain else 0x30
    return bytes([pkt_type]) + mqtt_encode_remaining_length(len(var_hdr) + len(payload)) + var_hdr + payload


def mqtt_build_subscribe(topic: str, *, packet_id: int = 1, qos: int = 0) -> bytes:
    var_hdr = struct.pack("!H", packet_id & 0xFFFF)
    payload = _mqtt_str(topic) + bytes([qos & 0x03])
    return b"\x82" + mqtt_encode_remaining_length(len(var_hdr) + len(payload)) + var_hdr + payload


def _read_mqtt_packet(sock: socket.socket) -> tuple[int, bytes] | None:
    first = sock.recv(1)
    if not first:
        return None
    pkt_type = first[0]
    mult = 1
    rem_len = 0
    while True:
        b_raw = sock.recv(1)
        if not b_raw:
            return None
        b = b_raw[0]
        rem_len += (b & 0x7F) * mult
        if (b & 0x80) == 0:
            break
        mult *= 128
    buf = bytearray()
    while len(buf) < rem_len:
        chunk = sock.recv(rem_len - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return pkt_type, bytes(buf)


def mqtt_parse_publish(body: bytes) -> dict[str, str]:
    if len(body) < 2:
        return {"topic": "", "payload": ""}
    tlen = struct.unpack("!H", body[:2])[0]
    topic = body[2 : 2 + tlen].decode("utf-8", errors="replace")
    msg = body[2 + tlen :].decode("utf-8", errors="replace")
    return {"topic": topic, "payload": msg}


def mqtt_interact(
    host: str,
    *,
    port: int = 1883,
    action: str = "subscribe",
    topic: str = "#",
    payload: str = "",
    retain: bool = False,
    username: str | None = None,
    password: str | None = None,
    timeout_s: float = 2.0,
    max_messages: int = 10,
    confirm: bool = False,
) -> dict[str, Any]:
    """Pure-stdlib MQTT v3.1.1 broker interaction: read-only subscribe or confirm-gated publish."""
    act = action.strip().lower()
    if act not in {"publish", "subscribe"}:
        raise TargetFailure("selection", f"Unknown MQTT action {action!r}; use publish or subscribe", operation="mqtt_interact")
    if not str(host or "").strip() or not str(topic or "").strip():
        raise TargetFailure("selection", "MQTT host and topic are required", operation="mqtt_interact")

    if act == "publish" and not confirm:
        data = {
            "executed": False,
            "confirm_required": True,
            "action": "publish",
            "host": host,
            "port": port,
            "topic": topic,
            "payload": payload,
            "reason": "Safety gate: pass confirm=True (--confirm) to publish state-mutating MQTT messages.",
        }
        return make_envelope(
            target_path=f"mqtt://{host}:{port}/{topic}",
            detected_kind="elec_mqtt_action",
            facets={"mqtt": make_facet("mqtt", data, coverage=CoverageDeclaration.complete("root"), item_count=0)},
            signatures=[make_signature("device_bridge", "mqtt_publish_guarded", {"confirmed": False})],
            source_mode="analytical",
        )

    messages: list[dict[str, str]] = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(max(0.2, float(timeout_s)))
    try:
        sock.connect((host, int(port)))
        sock.sendall(mqtt_build_connect(username=username, password=password))
        ack = _read_mqtt_packet(sock)
        if not ack or (ack[0] & 0xF0) != 0x20 or len(ack[1]) < 2 or ack[1][1] != 0:
            rc_byte = ack[1][1] if ack and len(ack[1]) >= 2 else -1
            raise TargetFailure("access", f"MQTT broker refused CONNECT (CONNACK rc={rc_byte})", operation="mqtt_interact")

        if act == "publish":
            sock.sendall(mqtt_build_publish(topic, payload, retain=retain))
            sock.sendall(b"\xe0\x00")
            data = {"executed": True, "action": "publish", "host": host, "port": port, "topic": topic, "payload": payload, "retain": retain}
        else:
            sock.sendall(mqtt_build_subscribe(topic, packet_id=1))
            deadline = time.monotonic() + max(0.2, float(timeout_s))
            while len(messages) < max_messages and time.monotonic() < deadline:
                sock.settimeout(max(0.05, min(0.5, deadline - time.monotonic())))
                try:
                    pkt = _read_mqtt_packet(sock)
                except socket.timeout:
                    break
                if pkt is None:
                    break
                ptype, body = pkt
                if (ptype & 0xF0) == 0x30:
                    messages.append(mqtt_parse_publish(body))
            try:
                sock.sendall(b"\xe0\x00")
            except OSError:
                pass
            data = {"executed": True, "action": "subscribe", "host": host, "port": port, "topic": topic, "message_count": len(messages), "messages": messages}
    except OSError as exc:
        raise TargetFailure("io", f"MQTT TCP error talking to {host}:{port}: {exc}", operation="mqtt_interact") from exc
    finally:
        sock.close()

    return make_envelope(
        target_path=f"mqtt://{host}:{port}/{topic}",
        detected_kind="elec_mqtt_action",
        facets={"mqtt": make_facet("mqtt", data, coverage=CoverageDeclaration.complete("root"), item_count=len(messages) or 1)},
        signatures=[make_signature("device_bridge", f"mqtt_{act}", {"host": host, "port": port})],
        source_mode="analytical",
    )


_METADATA_HOSTS = frozenset({"169.254.169.254", "metadata.google.internal", "metadata.goog"})


def _is_forbidden_device_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Reject link-local/metadata (169.254.0.0/16, fe80::/10), unspecified, and multicast IPs.

    Trust boundary (LAN-by-design): RFC1918 private and loopback addresses remain
    allowed because smart-home/IoT bench devices (Home Assistant, WLED, Shelly,
    Moonraker, local mock servers) normally sit on the operator's LAN or host.
    """
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast


def _check_smart_device_target(url: str) -> urllib.parse.ParseResult:
    """Validate smart-device HTTP(S) target URL (LAN allowed; metadata/link-local/unspecified/multicast blocked)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        raise TargetFailure("selection", f"Invalid smart-device URL {url!r}; expected http(s)://host...", operation="smart_device_call")
    host = parsed.hostname.strip().rstrip(".").lower()
    if host in _METADATA_HOSTS:
        raise TargetFailure("access", f"Refused cloud metadata target {host!r} for smart-device call", operation="smart_device_call")
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if _is_forbidden_device_ip(ip_obj):
            raise TargetFailure("access", f"Refused link-local/unspecified/multicast IP {host!r} for smart-device call", operation="smart_device_call")
        return parsed
    # Resolve hostname and block any link-local/metadata/unspecified/multicast address
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        # Offline/unresolvable hostnames fall through to the connect error path on request
        return parsed
    for info in infos:
        addr_str = str(info[4][0]).split("%", 1)[0]
        try:
            rip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        if _is_forbidden_device_ip(rip):
            raise TargetFailure("access", f"Refused hostname {host!r} resolving to forbidden IP {addr_str!r}", operation="smart_device_call")
    return parsed


class _SafeSmartDeviceRedirect(urllib.request.HTTPRedirectHandler):
    """Block redirects to cloud metadata endpoints or cross-host redirects carrying auth."""

    def __init__(self, initial_host: str, has_auth: bool) -> None:
        self._initial_host = initial_host
        self._has_auth = has_auth

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        rp = _check_smart_device_target(abs_url)
        target_host = (rp.hostname or "").strip().rstrip(".").lower()
        if self._has_auth and target_host != self._initial_host:
            raise TargetFailure("access", f"Refused cross-host redirect ({self._initial_host} -> {target_host}) with Authorization header", operation="smart_device_call")
        return super().redirect_request(req, fp, code, msg, headers, abs_url)


def _http_json(url: str, *, method: str = "GET", body: Any = None, headers: dict[str, str] | None = None, timeout_s: float = 4.0) -> tuple[int, Any]:
    parsed = _check_smart_device_target(url)
    initial_host = (parsed.hostname or "").strip().rstrip(".").lower()
    raw = None
    req_hdrs = {"Accept": "application/json"}
    if headers:
        req_hdrs.update(headers)
    has_auth = any(k.lower() == "authorization" for k in req_hdrs)
    if body is not None:
        raw = json.dumps(body).encode("utf-8") if not isinstance(body, (bytes, str)) else (body.encode("utf-8") if isinstance(body, str) else body)
        req_hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=raw, method=method.upper(), headers=req_hdrs)
    opener = urllib.request.build_opener(_SafeSmartDeviceRedirect(initial_host, has_auth))
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(text)
            except json.JSONDecodeError:
                return resp.status, text[:4096]
    except urllib.error.HTTPError as err:
        text = err.read().decode("utf-8", errors="replace")
        return err.code, text[:2048]
    except OSError as exc:
        raise TargetFailure("io", f"Smart device HTTP error reaching {url}: {exc}", operation="smart_device_call") from exc


def smart_device_call(
    base_url: str,
    *,
    adapter: str = "auto",
    endpoint: str = "",
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    bearer_token: str | None = None,
    confirm: bool = False,
    timeout_s: float = 4.0,
) -> dict[str, Any]:
    """Query or control smart-home/IoT REST devices (Home Assistant, WLED, Shelly Gen2, Tasmota, Moonraker)."""
    base = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise TargetFailure("selection", f"Invalid device base URL {base_url!r}", operation="smart_device_call")

    meth = method.strip().upper()
    is_mutating = meth not in {"GET", "HEAD"} or ("cmnd=" in endpoint.lower() and "status" not in endpoint.lower())
    if is_mutating and not confirm:
        data = {
            "executed": False,
            "confirm_required": True,
            "base_url": base,
            "endpoint": endpoint,
            "method": meth,
            "reason": "Safety gate: pass confirm=True (--confirm) before mutating smart-device state.",
        }
        return make_envelope(
            target_path=base,
            detected_kind="elec_smart_device",
            facets={"smart_device": make_facet("smart_device", data, coverage=CoverageDeclaration.complete("root"), item_count=0)},
            signatures=[make_signature("device_bridge", "smart_device_guarded", {"confirmed": False})],
            source_mode="analytical",
        )

    hdrs = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
    chosen = adapter.strip().lower()
    if endpoint:
        target_url = f"{base}/{endpoint.lstrip('/')}"
        status, body = _http_json(target_url, method=meth, body=payload, headers=hdrs, timeout_s=timeout_s)
    elif chosen == "auto":
        probes = (
            ("wled", "/json/info"),
            ("shelly", "/rpc/Shelly.GetDeviceInfo"),
            ("tasmota", "/cm?cmnd=Status%200"),
            ("home_assistant", "/api/"),
            ("moonraker", "/server/info"),
            ("generic", "/"),
        )
        status, body, target_url = 0, None, base
        for cand_adapter, path in probes:
            try:
                st, b_out = _http_json(base + path, headers=hdrs, timeout_s=min(2.0, timeout_s))
            except TargetFailure:
                continue
            if 200 <= st < 400:
                chosen = cand_adapter
                target_url = base + path
                status, body = st, b_out
                break
        if status == 0:
            raise TargetFailure("access", f"No supported smart-device REST endpoint responded at {base}", operation="smart_device_call")
    else:
        default_paths = {
            "wled": "/json/info",
            "shelly": "/rpc/Shelly.GetDeviceInfo",
            "tasmota": "/cm?cmnd=Status%200",
            "home_assistant": "/api/states",
            "moonraker": "/server/info",
            "generic": "/",
        }
        if chosen not in default_paths:
            raise TargetFailure("selection", f"Unknown smart-device adapter {adapter!r}", operation="smart_device_call")
        target_url = base + default_paths[chosen]
        status, body = _http_json(target_url, method=meth, body=payload, headers=hdrs, timeout_s=timeout_s)

    redacted_url, _ = redact_sensitive_text(target_url)
    data = {
        "executed": True,
        "adapter": chosen,
        "method": meth,
        "url": redacted_url,
        "http_status": status,
        "response": body,
    }
    return make_envelope(
        target_path=base,
        detected_kind="elec_smart_device",
        facets={"smart_device": make_facet("smart_device", data, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("device_bridge", f"smart_{chosen}", {"status": status})],
        source_mode="analytical",
    )


def _ws_send_text(sock: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    ln = len(payload)
    if ln < 126:
        hdr = bytes([0x81, 0x80 | ln]) + mask
    elif ln < 65536:
        hdr = bytes([0x81, 0xFE]) + struct.pack("!H", ln) + mask
    else:
        hdr = bytes([0x81, 0xFF]) + struct.pack("!Q", ln) + mask
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(hdr + masked)


def _ws_recv_text(sock: socket.socket) -> str:
    hdr = sock.recv(2)
    if len(hdr) < 2:
        return ""
    ln = hdr[1] & 0x7F
    if ln == 126:
        ln = struct.unpack("!H", sock.recv(2))[0]
    elif ln == 127:
        ln = struct.unpack("!Q", sock.recv(8))[0]
    if hdr[1] & 0x80:
        mask = sock.recv(4)
    else:
        mask = b""
    buf = bytearray()
    while len(buf) < ln:
        chunk = sock.recv(ln - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    if mask:
        return bytes(b ^ mask[i % 4] for i, b in enumerate(buf)).decode("utf-8", errors="replace")
    return bytes(buf).decode("utf-8", errors="replace")


def webrepl_exec(
    host: str,
    *,
    port: int = 8266,
    password: str = "",
    command: str = "import sys; print(sys.platform, sys.implementation)",
    confirm: bool = False,
    timeout_s: float = 3.0,
) -> dict[str, Any]:
    """Pure-stdlib RFC-6455 WebSocket MicroPython WebREPL client (ws://host:8266)."""
    if not str(host or "").strip():
        raise TargetFailure("selection", "WebREPL host is required", operation="webrepl_exec")
    if not confirm:
        data = {
            "executed": False,
            "confirm_required": True,
            "host": host,
            "port": port,
            "command": command,
            "reason": "Safety gate: pass confirm=True (--confirm) to execute MicroPython statements over WebREPL.",
        }
        return make_envelope(
            target_path=f"ws://{host}:{port}",
            detected_kind="elec_webrepl",
            facets={"webrepl": make_facet("webrepl", data, coverage=CoverageDeclaration.complete("root"), item_count=0)},
            signatures=[make_signature("device_bridge", "webrepl_guarded", {"confirmed": False})],
            source_mode="analytical",
        )

    key_b64 = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = base64.b64encode(hashlib.sha1((key_b64 + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode("ascii")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(max(0.5, float(timeout_s)))
    output_chunks: list[str] = []
    try:
        sock.connect((host, int(port)))
        req = (
            f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key_b64}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        resp_hdr = sock.recv(2048).decode("utf-8", errors="replace")
        if "101" not in resp_hdr.splitlines()[0] or expected_accept not in resp_hdr:
            raise TargetFailure("access", "WebSocket handshake rejected by WebREPL server", operation="webrepl_exec")
        if password:
            _ws_send_text(sock, password + "\r\n")
        _ws_send_text(sock, command.rstrip() + "\r\n")
        deadline = time.monotonic() + min(1.5, timeout_s)
        while time.monotonic() < deadline:
            sock.settimeout(0.35)
            try:
                chunk = _ws_recv_text(sock)
                if not chunk:
                    break
                output_chunks.append(chunk)
            except socket.timeout:
                break
    except OSError as exc:
        raise TargetFailure("io", f"WebREPL error talking to {host}:{port}: {exc}", operation="webrepl_exec") from exc
    finally:
        sock.close()

    data = {"executed": True, "host": host, "port": port, "command": command, "output": "".join(output_chunks)}
    return make_envelope(
        target_path=f"ws://{host}:{port}",
        detected_kind="elec_webrepl",
        facets={"webrepl": make_facet("webrepl", data, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("device_bridge", "webrepl_exec", {"host": host})],
        source_mode="analytical",
    )


def build_rpi_ssh_plan(target: str, *, preset: str = "sysinfo", custom_command: str = "", port: int = 22) -> dict[str, Any]:
    """Resolve a Raspberry Pi SSH diagnostic preset or custom shell command safely."""
    clean_target = str(target or "").strip()
    if not clean_target or any(c in clean_target for c in (";", "&", "|", "`", "$", "\n", "\r")):
        raise TargetFailure("selection", "Invalid SSH target host (expected user@host or hostname/IP)", operation="build_rpi_ssh_plan")

    if custom_command.strip():
        remote_cmd = custom_command.strip()
        is_readonly = False
        desc = "Custom SSH command"
    else:
        key = preset.strip().lower()
        if key not in RPI_READONLY_PRESETS:
            raise TargetFailure("selection", f"Unknown RPi preset {preset!r}; choose from {sorted(RPI_READONLY_PRESETS)}", operation="build_rpi_ssh_plan")
        remote_cmd, desc = RPI_READONLY_PRESETS[key]
        is_readonly = True

    argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-p", str(int(port)), clean_target, remote_cmd]
    return {"target": clean_target, "port": int(port), "preset": preset if not custom_command else "custom", "description": desc, "readonly": is_readonly, "remote_command": remote_cmd, "argv": argv}


def list_agent_device_tools() -> dict[str, Any]:
    """Return structured catalog of industry-standard USB/Wi-Fi device tools used by AI agents."""
    data = {"tool_count": len(AGENT_HW_TOOLS_CATALOG), "tools": list(AGENT_HW_TOOLS_CATALOG)}
    return make_envelope(
        target_path="agent_device_tools",
        detected_kind="elec_device_tools_catalog",
        facets={"device_tools": make_facet("device_tools", data, coverage=CoverageDeclaration.complete("root"), item_count=len(AGENT_HW_TOOLS_CATALOG))},
        signatures=[make_signature("device_bridge", "tools_catalog", {"count": len(AGENT_HW_TOOLS_CATALOG)})],
        source_mode="analytical",
    )


DEMO_USB_PORTS: tuple[dict[str, Any], ...] = (
    {"port": "COM4", "pnp_id": "USB\\VID_303A&PID_1001\\ESP32S3_DEMO", "friendly_name": "USB JTAG/serial debug unit (COM4)"},
    {"port": "COM5", "pnp_id": "USB\\VID_10C4&PID_EA60\\CP2102_ESP32", "friendly_name": "Silicon Labs CP210x USB to UART Bridge (COM5)"},
    {"port": "COM6", "pnp_id": "USB\\VID_2E8A&PID_0005\\PICO_MPY", "friendly_name": "Raspberry Pi Pico MicroPython CDC (COM6)"},
)

DEMO_WIFI_DEVICES: tuple[dict[str, Any], ...] = (
    {
        "id": "192.168.1.20",
        "ip": "192.168.1.20",
        "hostname": "raspberrypi.local",
        "services": ["_ssh._tcp.local (port 22)", "_mqtt._tcp.local (port 1883)", "home_assistant"],
        "ports": [22, 1883, 8123],
        "discovery_sources": ["mdns", "tcp_probe"],
        "metadata": {"model": "Raspberry Pi 5", "role": "edge_hub"},
    },
    {
        "id": "192.168.1.40",
        "ip": "192.168.1.40",
        "hostname": "wled-bench.local",
        "services": ["_http._tcp.local (port 80)", "http"],
        "ports": [80],
        "discovery_sources": ["mdns", "tcp_probe"],
        "metadata": {"firmware": "WLED"},
    },
    {
        "id": "192.168.1.45",
        "ip": "192.168.1.45",
        "hostname": "esp-climate.local",
        "services": ["_esphome._tcp.local (port 6053)", "esphome"],
        "ports": [6053],
        "discovery_sources": ["mdns", "tcp_probe"],
        "metadata": {"board": "esp32dev", "mac": "A4CF12AABBCC"},
    },
    {
        "id": "192.168.1.60",
        "ip": "192.168.1.60",
        "hostname": "esp-webrepl.local",
        "services": ["webrepl", "mqtt"],
        "ports": [8266],
        "discovery_sources": ["tcp_probe"],
        "metadata": {"firmware": "MicroPython"},
    },
    {
        "id": "192.168.1.1",
        "ip": "192.168.1.1",
        "hostname": "lan-gateway.local",
        "services": ["upnp:rootdevice", "http"],
        "ports": [80],
        "discovery_sources": ["ssdp", "tcp_probe"],
        "metadata": {"ssdp_location": "http://192.168.1.1:1900/rootDesc.xml"},
    },
)

DEMO_BT_DEVICES: tuple[dict[str, Any], ...] = (
    {
        "address": "AA:BB:CC:11:22:33",
        "name": "ESP32-Env-BLE",
        "kind": "ble",
        "rssi": -52,
        "manufacturer_ids": [0x02E5],
        "service_uuids": [
            "0000181a-0000-1000-8000-00805f9b34fb",
            "0000180f-0000-1000-8000-00805f9b34fb",
            "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
        ],
        "discovery_sources": ["ble_adv_demo"],
        "metadata": {"tx_power_dbm": 3, "chip": "ESP32-S3", "wifi_companion": "esp-climate.local"},
    },
    {
        "address": "DD:EE:FF:44:55:66",
        "name": "nRF52-UART-Bridge",
        "kind": "ble+spp",
        "rssi": -61,
        "manufacturer_ids": [0x0059],
        "service_uuids": [
            "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
            "0000180a-0000-1000-8000-00805f9b34fb",
        ],
        "rfcomm_channel": 1,
        "spp_port": "COM9",
        "discovery_sources": ["ble_adv_demo", "bt_spp_demo"],
        "metadata": {"chip": "nRF52840", "baud_hint": 115200},
    },
)


def _read_windows_bt_registry() -> list[dict[str, Any]]:
    """Read paired Bluetooth Classic/BLE devices and BT SPP COM mappings from Windows Registry (pure stdlib)."""
    if winreg is None:
        return []
    devices: dict[str, dict[str, Any]] = {}

    spp_by_mac: dict[str, str] = {}
    bthenum_root = r"SYSTEM\CurrentControlSet\Enum\BTHENUM"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, bthenum_root) as root:
            s_idx = 0
            while True:
                try:
                    svc_key_name = winreg.EnumKey(root, s_idx)
                    s_idx += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, svc_key_name) as svc_key:
                        d_idx = 0
                        while True:
                            try:
                                inst_name = winreg.EnumKey(svc_key, d_idx)
                                d_idx += 1
                            except OSError:
                                break
                            mac_match = re.search(r"([0-9A-Fa-f]{12})$", inst_name)
                            if not mac_match:
                                continue
                            mac = _normalize_bt_mac(mac_match.group(1))
                            try:
                                with winreg.OpenKey(svc_key, f"{inst_name}\\Device Parameters") as dp:
                                    port_val, _ = winreg.QueryValueEx(dp, "PortName")
                                    if str(port_val).upper().startswith("COM"):
                                        spp_by_mac[mac] = str(port_val).upper()
                            except OSError:
                                pass
                except OSError:
                    continue
    except OSError:
        pass

    bth_root = r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, bth_root) as key:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(key, idx)
                    idx += 1
                except OSError:
                    break
                mac = _normalize_bt_mac(sub_name)
                if len(mac) != 17:
                    continue
                name_str = ""
                vid_val = None
                pid_val = None
                try:
                    with winreg.OpenKey(key, sub_name) as dev_key:
                        try:
                            raw_name, _ = winreg.QueryValueEx(dev_key, "Name")
                            if isinstance(raw_name, (bytes, bytearray)):
                                name_str = bytes(raw_name).split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()
                            else:
                                name_str = str(raw_name).strip()
                        except OSError:
                            pass
                        for attr, store in (("VID", "vid"), ("PID", "pid")):
                            try:
                                v, _ = winreg.QueryValueEx(dev_key, attr)
                                if store == "vid":
                                    vid_val = int(v)
                                else:
                                    pid_val = int(v)
                            except OSError:
                                pass
                except OSError:
                    pass
                mids = [vid_val] if isinstance(vid_val, int) and vid_val > 0 else []
                ident = identify_bt_hardware(address=mac, name=name_str, manufacturer_ids=mids)
                row: dict[str, Any] = {
                    "address": mac,
                    "name": name_str or f"BT-{mac[-5:].replace(':', '')}",
                    "kind": "paired_spp" if mac in spp_by_mac else "paired_bt",
                    "rssi": None,
                    "manufacturer_ids": mids,
                    "service_uuids": [],
                    "discovery_sources": ["win32_bthport_registry"],
                    "vendor": ident["vendor"],
                    "family": ident["family"],
                    "tools": ident["tools"],
                    "metadata": {k: v for k, v in (("vid", vid_val), ("pid", pid_val)) if v is not None},
                }
                if mac in spp_by_mac:
                    row["spp_port"] = spp_by_mac[mac]
                    row["rfcomm_channel"] = 1
                devices[mac] = row
    except OSError:
        pass
    return list(devices.values())


def discover_bluetooth_devices(
    *,
    injected_devices: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Discover Bluetooth Classic & BLE devices via pure-stdlib Windows BTHPORT/BTHENUM registry, Linux sysfs, or test injection."""
    devices: list[dict[str, Any]] = []
    adapters: list[str] = []

    if injected_devices is not None:
        source_mode = "offline_capture"
        for item in injected_devices:
            addr = _normalize_bt_mac(str(item.get("address") or ""))
            name = str(item.get("name") or item.get("friendly_name") or addr or "BLE Device")
            mids = list(item.get("manufacturer_ids") or [])
            svcs = list(item.get("service_uuids") or [])
            ident = identify_bt_hardware(address=addr, name=name, manufacturer_ids=mids, service_uuids=svcs)
            devices.append({
                **item,
                "address": addr,
                "name": name,
                "vendor": item.get("vendor") or ident["vendor"],
                "family": item.get("family") or ident["family"],
                "tools": list(item.get("tools") or ident["tools"]),
                "resolved_services": [resolve_gatt_uuid(u) for u in svcs],
            })
    else:
        source_mode = "analytical"
        devices.extend(_read_windows_bt_registry())
        if os.name != "nt":
            for hci_path in sorted(glob.glob("/sys/class/bluetooth/hci*")):
                adapters.append(Path(hci_path).name)

    data = {
        "schema": "elec_core.bt_discovery/1",
        "platform": sys.platform,
        "adapters": adapters,
        "af_bluetooth_supported": hasattr(socket, "AF_BLUETOOTH"),
        "rfcomm_supported": hasattr(socket, "BTPROTO_RFCOMM"),
        "device_count": len(devices),
        "devices": devices,
    }
    return make_envelope(
        target_path="bluetooth_discovery",
        detected_kind="elec_bt_discovery",
        facets={"bluetooth_devices": make_facet("bluetooth_devices", data, coverage=CoverageDeclaration.complete("root"), item_count=len(devices))},
        signatures=[make_signature("device_bridge", "bt_discovery", {"count": len(devices), "rfcomm": data["rfcomm_supported"]})],
        source_mode=source_mode,
    )


def bt_rfcomm_interact(
    address: str,
    *,
    channel: int = 1,
    send_data: str = "",
    listen_s: float = 1.5,
    max_bytes: int = 4096,
    confirm: bool = False,
    _socket_factory: Any = None,
) -> dict[str, Any]:
    """Connect to a Classic Bluetooth SPP / RFCOMM channel using pure-stdlib Python AF_BLUETOOTH sockets."""
    mac = _normalize_bt_mac(address)
    if len(mac) != 17:
        raise TargetFailure("selection", f"Invalid Bluetooth MAC address: {address!r}", operation="bt_rfcomm_interact")
    ch = int(channel)
    if ch < 1 or ch > 30:
        raise TargetFailure("selection", f"RFCOMM channel must be between 1 and 30, got {ch}", operation="bt_rfcomm_interact")

    if send_data and not confirm:
        return make_envelope(
            target_path=f"bt-rfcomm://{mac}:{ch}",
            detected_kind="elec_bt_rfcomm",
            facets={"bt_rfcomm": make_facet("bt_rfcomm", {
                "address": mac,
                "channel": ch,
                "confirm_required": True,
                "blocked": True,
                "reason": "Sending TX bytes over Bluetooth RFCOMM requires confirm=True (--confirm or Arm BT Write).",
                "tx_preview": redact_sensitive_text(send_data[:120])[0],
            })},
            signatures=[make_signature("device_bridge", "rfcomm_guard", {"channel": ch})],
            source_mode="analytical",
        )

    if _socket_factory is None and (not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM")):
        raise TargetFailure("unsupported", "This Python build / OS does not expose socket.AF_BLUETOOTH + BTPROTO_RFCOMM.", operation="bt_rfcomm_interact")

    rx_chunks: list[bytes] = []
    tx_bytes = 0
    sock = _socket_factory(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM) if _socket_factory else socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    try:
        sock.settimeout(max(0.2, min(float(listen_s), 15.0)))
        sock.connect((mac, ch))
        if send_data:
            payload = send_data.encode("utf-8")
            sock.sendall(payload)
            tx_bytes = len(payload)
        while sum(len(c) for c in rx_chunks) < max_bytes:
            try:
                chunk = sock.recv(min(1024, max_bytes - sum(len(c) for c in rx_chunks)))
            except (TimeoutError, socket.timeout):
                break
            if not chunk:
                break
            rx_chunks.append(chunk)
    except OSError as exc:
        raise TargetFailure("io", f"RFCOMM connection to {mac} ch={ch} failed: {exc}", operation="bt_rfcomm_interact") from exc
    finally:
        try:
            sock.close()
        except OSError:
            pass

    raw_bytes = b"".join(rx_chunks)
    rx_text, redactions = redact_sensitive_text(raw_bytes.decode("utf-8", errors="replace"))
    data = {
        "schema": "elec_core.bt_rfcomm/1",
        "address": mac,
        "channel": ch,
        "tx_bytes": tx_bytes,
        "rx_bytes": len(raw_bytes),
        "rx_hex": raw_bytes[:256].hex(),
        "rx_text": rx_text,
        "redacted_fields": redactions,
    }
    return make_envelope(
        target_path=f"bt-rfcomm://{mac}:{ch}",
        detected_kind="elec_bt_rfcomm",
        facets={"bt_rfcomm": make_facet("bt_rfcomm", data, coverage=CoverageDeclaration.complete("root"), item_count=len(raw_bytes))},
        signatures=[make_signature("device_bridge", "bt_rfcomm", {"channel": ch, "rx_bytes": len(raw_bytes)})],
        source_mode="offline_capture" if _socket_factory else "analytical",
    )


def _classify_wifi_role_and_actions(dev: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    ip = str(dev.get("ip") or dev.get("id") or "")
    host = str(dev.get("hostname") or ip)
    ports = [int(p) for p in (dev.get("ports") or []) if isinstance(p, (int, float)) or str(p).isdigit()]
    svcs_low = " ".join(str(s).lower() for s in (dev.get("services") or []))
    meta_low = " ".join(f"{k}={v}".lower() for k, v in (dev.get("metadata") or {}).items())
    combined = f"{host.lower()} {svcs_low} {meta_low}"

    if "raspberry" in combined or (22 in ports and 1883 in ports):
        role = "raspberry_pi"
    elif 8123 in ports or "home_assistant" in combined:
        role = "home_assistant"
    elif "wled" in combined:
        role = "smart_light_wled"
    elif "tasmota" in combined or "shelly" in combined:
        role = "smart_relay"
    elif 6053 in ports or "esphome" in combined:
        role = "esphome_node"
    elif 8266 in ports or "webrepl" in combined:
        role = "micropython_webrepl"
    elif 7125 in ports or "moonraker" in combined:
        role = "klipper_printer"
    elif 1883 in ports or "mqtt" in combined:
        role = "mqtt_broker"
    elif "upnp" in combined or "ssdp" in combined or ip.endswith(".1"):
        role = "ssdp_gateway"
    else:
        role = "wifi_device"

    actions: list[dict[str, Any]] = []
    if ip and (22 in ports or "ssh" in svcs_low or "raspberry" in combined):
        target_host = host if host and "." in host and " " not in host else ip
        actions.append({
            "id": "rpi_ssh",
            "label": "Run Pi SSH (vcgencmd)",
            "panel": "rpi",
            "params": {"target": f"pi@{target_host}", "preset": "vcgencmd"},
        })
        actions.append({
            "id": "extract_dump",
            "label": "Dump Pi System State",
            "panel": "extract",
            "params": {"mode": "rpi_system_dump", "rpi_target": f"pi@{target_host}"},
        })
    if ip and any(p in ports for p in (80, 443, 8123, 7125)) or any(k in svcs_low for k in ("http", "home_assistant", "moonraker")):
        http_port = 8123 if 8123 in ports else (7125 if 7125 in ports else (443 if 443 in ports and 80 not in ports else 80))
        scheme = "https" if http_port == 443 else "http"
        base_url = f"{scheme}://{ip}" if http_port in (80, 443) else f"{scheme}://{ip}:{http_port}"
        adapter = "home_assistant" if http_port == 8123 or "home_assistant" in combined else (
            "moonraker" if http_port == 7125 else ("wled" if "wled" in combined else ("shelly" if "shelly" in combined else ("tasmota" if "tasmota" in combined else "auto")))
        )
        actions.append({
            "id": "smart_device",
            "label": f"Inspect REST ({adapter})",
            "panel": "smart",
            "params": {"base_url": base_url, "adapter": adapter, "method": "GET"},
        })
        actions.append({
            "id": "extract_dump",
            "label": f"Backup {adapter.upper()} Config",
            "panel": "extract",
            "params": {"mode": "smart_device_dump", "base_url": base_url, "adapter": adapter},
        })
        actions.append({"id": "open_url", "label": "Open Web UI", "url": base_url})
    if ip and (1883 in ports or "mqtt" in svcs_low):
        actions.append({
            "id": "mqtt_sub",
            "label": "Subscribe MQTT (#)",
            "panel": "mqtt",
            "params": {"host": ip, "port": 1883, "topic": "#"},
        })
        actions.append({
            "id": "extract_dump",
            "label": "Capture MQTT Snapshot",
            "panel": "extract",
            "params": {"mode": "mqtt_snapshot", "mqtt_host": ip, "mqtt_port": 1883},
        })
    if ip and (8266 in ports or "webrepl" in svcs_low):
        actions.append({
            "id": "webrepl",
            "label": "WebREPL (:8266)",
            "panel": "webrepl",
            "params": {"host": ip, "port": 8266, "command": "import sys; print(sys.platform)"},
        })
    if ip:
        actions.append({"id": "probe_host", "label": "Re-Probe TCP Ports", "panel": "wifi", "params": {"probe_host": ip}})
    return role, actions


def build_device_network_map(
    *,
    usb_envelope: dict[str, Any] | None = None,
    wifi_envelope: dict[str, Any] | None = None,
    bt_envelope: dict[str, Any] | None = None,
    host_label: str = "Workstation Hub (elec-lab)",
    demo: bool = False,
) -> dict[str, Any]:
    """Compile USB, Bluetooth & Wi-Fi discovered devices into a navigable topology graph with 1-click UI actions."""
    if demo:
        usb_envelope = discover_usb_devices(injected_ports=DEMO_USB_PORTS)
        wifi_devs = list(DEMO_WIFI_DEVICES)
        bt_envelope = discover_bluetooth_devices(injected_devices=DEMO_BT_DEVICES)
        mode = "offline_capture"
    else:
        wifi_devs = list(((wifi_envelope or {}).get("facets") or {}).get("wifi_devices", {}).get("data", {}).get("devices") or [])
        mode = "analytical"

    usb_devs = list(((usb_envelope or {}).get("facets") or {}).get("usb_devices", {}).get("data", {}).get("devices") or [])
    bt_devs = list(((bt_envelope or {}).get("facets") or {}).get("bluetooth_devices", {}).get("data", {}).get("devices") or [])

    nodes: list[dict[str, Any]] = [
        {"id": "host:workstation", "label": host_label, "subtitle": "Host Controller", "kind": "hub", "role": "controller", "transport": "host", "tier": 0, "nav_actions": []},
        {"id": "bus:usb_serial", "label": f"USB / Serial Bus ({len(usb_devs)})", "subtitle": "COM / TTY / PnP VID:PID", "kind": "bus", "role": "usb_bus", "transport": "usb", "tier": 1, "nav_actions": []},
        {"id": "bus:bluetooth", "label": f"Bluetooth BLE & SPP ({len(bt_devs)})", "subtitle": "WinRT BLE / BTHPORT / RFCOMM", "kind": "bus", "role": "bluetooth_bus", "transport": "bluetooth", "tier": 1, "nav_actions": []},
        {"id": "bus:wifi_lan", "label": f"Wi-Fi / LAN ({len(wifi_devs)})", "subtitle": "mDNS / SSDP / TCP / ARP", "kind": "bus", "role": "wifi_bus", "transport": "wifi", "tier": 1, "nav_actions": []},
    ]
    edges: list[dict[str, Any]] = [
        {"from": "host:workstation", "to": "bus:usb_serial", "relation": "USB_CONTROLLER", "kind": "bus", "label": "USB Host"},
        {"from": "host:workstation", "to": "bus:bluetooth", "relation": "BT_ADAPTER", "kind": "bus", "label": "BLE 5.x / RFCOMM"},
        {"from": "host:workstation", "to": "bus:wifi_lan", "relation": "WIFI_NIC", "kind": "bus", "label": "LAN / Wi-Fi"},
    ]

    for idx, dev in enumerate(usb_devs):
        port = str(dev.get("port") or f"USB-{idx}")
        chip = str(dev.get("chip") or "USB Device")
        family = str(dev.get("family") or "generic_serial")
        baud = int(dev.get("default_baud") or 115200)
        tools = list(dev.get("tools") or ["serial-io"])
        vid_pid = f"{dev.get('vid', '????')}:{dev.get('pid', '????')}"
        nid = f"usb:{port}"
        nav: list[dict[str, Any]] = []
        if baud > 0:
            nav.append({"id": "serial_io", "label": f"Serial Terminal ({port})", "panel": "usb", "params": {"port": port, "baud": baud}})
        if "esptool" in tools:
            nav.append({"id": "esptool_chip", "label": "esptool chip_id", "panel": "usb", "params": {"port": port, "action": "chip_id", "baud": baud or 115200}})
            nav.append({"id": "extract_dump", "label": f"Dump Flash ({port})", "panel": "extract", "params": {"mode": "firmware_dump", "port": port, "baud": baud or 115200}})
        if "mpremote" in tools:
            nav.append({"id": "mpremote_ls", "label": "mpremote ls", "panel": "usb", "params": {"action": "ls", "target": port}})
            nav.append({"id": "extract_dump", "label": f"Dump MicroPython FS ({port})", "panel": "extract", "params": {"mode": "mpremote_fs_dump", "target": port}})
        nodes.append({
            "id": nid,
            "label": f"{port} ({chip})",
            "subtitle": f"{vid_pid} · {family}",
            "kind": "device",
            "role": family,
            "transport": "usb",
            "tier": 2,
            "address": port,
            "details": dev,
            "nav_actions": nav,
        })
        edges.append({"from": "bus:usb_serial", "to": nid, "relation": "USB_ATTACHED", "kind": "usb", "label": f"{baud} baud" if baud else vid_pid})

    mqtt_broker_ids: list[str] = []
    ha_hub_ids: list[str] = []
    wifi_node_roles: list[tuple[str, str, dict[str, Any]]] = []

    for idx, dev in enumerate(wifi_devs):
        ip = str(dev.get("ip") or "")
        host = str(dev.get("hostname") or ip or f"wifi-{idx}")
        ports = [int(p) for p in (dev.get("ports") or []) if isinstance(p, (int, float)) or str(p).isdigit()]
        sources = list(dev.get("discovery_sources") or [])
        role, nav = _classify_wifi_role_and_actions(dev)
        nid = f"wifi:{ip or host}"
        port_txt = ",".join(str(p) for p in ports) if ports else ("/".join(sources) or "lan")
        nodes.append({
            "id": nid,
            "label": host if host != ip else ip,
            "subtitle": f"{ip} · {role} [{port_txt}]",
            "kind": "device",
            "role": role,
            "transport": "wifi",
            "tier": 2,
            "address": ip or host,
            "details": dev,
            "nav_actions": nav,
        })
        edges.append({"from": "bus:wifi_lan", "to": nid, "relation": "LAN_REACHABLE", "kind": "wifi", "label": "+".join(sources) or "tcp"})
        if 1883 in ports or role == "mqtt_broker":
            mqtt_broker_ids.append(nid)
        if 8123 in ports or role == "home_assistant":
            ha_hub_ids.append(nid)
        wifi_node_roles.append((nid, role, dev))

    bt_node_records: list[tuple[str, dict[str, Any]]] = []
    for idx, dev in enumerate(bt_devs):
        addr = _normalize_bt_mac(str(dev.get("address") or f"BT-{idx}"))
        name = str(dev.get("name") or addr)
        family = str(dev.get("family") or "bluetooth_device")
        vendor = str(dev.get("vendor") or "Bluetooth")
        kind_bt = str(dev.get("kind") or "ble")
        rssi = dev.get("rssi")
        svcs = list(dev.get("service_uuids") or [])
        nid = f"bt:{addr}"
        nav: list[dict[str, Any]] = [
            {"id": "bt_gatt", "label": f"Inspect GATT ({name[:16]})", "panel": "bluetooth", "params": {"address": addr, "read_chars": False}},
            {"id": "extract_dump", "label": "Dump GATT Characteristics", "panel": "extract", "params": {"mode": "ble_gatt_dump", "bt_address": addr}},
            {"id": "bt_char_read", "label": "Read Char (2a00 / NUS)", "panel": "bluetooth", "params": {"address": addr, "char_uuid": "6e400003-b5a3-f393-e0a9-e50e24dcca9e" if any("6e400001" in str(u).lower() for u in svcs) else "2a00"}},
        ]
        if "spp" in kind_bt or dev.get("spp_port") or dev.get("rfcomm_channel"):
            nav.append({
                "id": "bt_rfcomm",
                "label": f"RFCOMM SPP ch={int(dev.get('rfcomm_channel') or 1)}",
                "panel": "bluetooth",
                "params": {"address": addr, "channel": int(dev.get("rfcomm_channel") or 1)},
            })
        if dev.get("spp_port"):
            nav.append({
                "id": "serial_io",
                "label": f"BT COM ({dev['spp_port']})",
                "panel": "usb",
                "params": {"port": str(dev["spp_port"]), "baud": int((dev.get("metadata") or {}).get("baud_hint") or 115200)},
            })
        sub_parts = [addr, vendor]
        if rssi is not None:
            sub_parts.append(f"{rssi} dBm")
        elif dev.get("spp_port"):
            sub_parts.append(str(dev["spp_port"]))
        nodes.append({
            "id": nid,
            "label": name,
            "subtitle": " · ".join(sub_parts),
            "kind": "device",
            "role": family,
            "transport": "bluetooth",
            "tier": 2,
            "address": addr,
            "details": dev,
            "nav_actions": nav,
        })
        edge_lbl = f"{rssi} dBm" if rssi is not None else kind_bt
        edges.append({"from": "bus:bluetooth", "to": nid, "relation": "BT_RADIO_LINK", "kind": "bluetooth", "label": edge_lbl})
        bt_node_records.append((nid, dev))

    # Cross-device logical protocol links (MQTT clients <-> broker, ESPHome/smart <-> HA hub, BLE <-> Wi-Fi proxies)
    for nid, role, dev in wifi_node_roles:
        svcs_txt = " ".join(str(s).lower() for s in (dev.get("services") or []))
        for bid in mqtt_broker_ids:
            if nid != bid and ("mqtt" in svcs_txt or role in {"smart_relay", "micropython_webrepl"}):
                edges.append({"from": nid, "to": bid, "relation": "MQTT_PUBSUB", "kind": "protocol", "label": "MQTT :1883"})
        for hid in ha_hub_ids:
            if nid != hid and role in {"esphome_node", "smart_light_wled", "smart_relay"}:
                edges.append({"from": nid, "to": hid, "relation": "INTEGRATES_WITH", "kind": "protocol", "label": "HA / ESPHome"})

    for bnid, bdev in bt_node_records:
        comp = str((bdev.get("metadata") or {}).get("wifi_companion") or "").lower()
        for wnid, wrole, wdev in wifi_node_roles:
            whost = str(wdev.get("hostname") or "").lower()
            if (comp and comp == whost) or (wrole == "esphome_node" and "esp" in str(bdev.get("family") or "")):
                edges.append({"from": bnid, "to": wnid, "relation": "BLE_PROXY_BRIDGE", "kind": "protocol", "label": "BLE Proxy"})
            elif wrole in {"raspberry_pi", "home_assistant"} and str(bdev.get("family") or "") in {"ble_sensor_node", "nordic_uart_ble", "esp32_ble"}:
                edges.append({"from": bnid, "to": wnid, "relation": "BLE_GATEWAY", "kind": "protocol", "label": "BLE Telemetry"})

    data = {
        "schema": "elec_core.device_network_map/1",
        "demo": demo,
        "usb_count": len(usb_devs),
        "bt_count": len(bt_devs),
        "wifi_count": len(wifi_devs),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
    }
    return make_envelope(
        target_path="device_network_map",
        detected_kind="elec_device_network_map",
        facets={"network_map": make_facet("network_map", data, coverage=CoverageDeclaration.complete("root"), item_count=len(nodes))},
        signatures=[make_signature("device_bridge", "network_map", {"nodes": len(nodes), "edges": len(edges), "demo": demo})],
        source_mode=mode,
    )


def render_network_map_svg(map_envelope_or_data: dict[str, Any], *, width: int = 920, height: int = 440) -> str:
    """Render a standalone dark-mode SVG device network topology map."""
    if "facets" in map_envelope_or_data:
        data = map_envelope_or_data["facets"]["network_map"]["data"]
    else:
        data = map_envelope_or_data

    nodes = list(data.get("nodes") or [])
    edges = list(data.get("edges") or [])
    usb_nodes = [n for n in nodes if n.get("kind") == "device" and n.get("transport") == "usb"]
    bt_nodes = [n for n in nodes if n.get("kind") == "device" and n.get("transport") == "bluetooth"]
    wifi_nodes = [n for n in nodes if n.get("kind") == "device" and n.get("transport") == "wifi"]

    pos: dict[str, tuple[float, float]] = {
        "host:workstation": (width * 0.5, height * 0.5),
        "bus:usb_serial": (width * 0.30, height * 0.28),
        "bus:bluetooth": (width * 0.30, height * 0.72),
        "bus:wifi_lan": (width * 0.70, height * 0.50),
    }

    def _place_band(items: list[dict[str, Any]], x: float, y_min: float, y_max: float) -> None:
        count = max(1, len(items))
        for i, item in enumerate(items):
            y = (y_min + y_max) * 0.5 if count == 1 else (y_min + (i / (count - 1)) * max(40.0, y_max - y_min))
            pos[str(item["id"])] = (x, y)

    _place_band(usb_nodes, width * 0.11, 38.0, height * 0.45)
    _place_band(bt_nodes, width * 0.11, height * 0.57, height - 38.0)
    _place_band(wifi_nodes, width * 0.87, 44.0, height - 44.0)

    edge_svg: list[str] = []
    for e in edges:
        src, dst = str(e.get("from")), str(e.get("to"))
        if src not in pos or dst not in pos:
            continue
        x1, y1 = pos[src]
        x2, y2 = pos[dst]
        kind = str(e.get("kind") or "bus")
        stroke = (
            "#39c5cf" if kind == "usb"
            else ("#f0883e" if kind == "bluetooth"
                  else ("#3fb950" if kind == "wifi" else ("#bc8cff" if kind == "protocol" else "#58a6ff")))
        )
        dash = ' stroke-dasharray="5 4"' if kind == "protocol" else ""
        edge_svg.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="1.8" opacity="0.75"{dash} />')

    node_svg: list[str] = []
    for n in nodes:
        nid = str(n["id"])
        if nid not in pos:
            continue
        x, y = pos[nid]
        kind = str(n.get("kind") or "device")
        tr = str(n.get("transport") or "")
        fill = (
            "#1f6feb" if kind == "hub"
            else ("#1c222b" if kind == "bus"
                  else ("#0d3a42" if tr == "usb" else ("#3d230d" if tr == "bluetooth" else "#123426")))
        )
        stroke = (
            "#58a6ff" if kind == "hub"
            else ("#8b949e" if kind == "bus"
                  else ("#39c5cf" if tr == "usb" else ("#f0883e" if tr == "bluetooth" else "#3fb950")))
        )
        r = 22 if kind == "hub" else (16 if kind == "bus" else 13)
        lbl = html.escape(str(n.get("label") or nid)[:28])
        sub = html.escape(str(n.get("subtitle") or "")[:32])
        node_svg.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="2" />'
            f'<text x="{x:.1f}" y="{y + r + 13:.1f}" fill="#e6edf3" font-size="11" font-family="Segoe UI,sans-serif" text-anchor="middle">{lbl}</text>'
            f'<text x="{x:.1f}" y="{y + r + 25:.1f}" fill="#8b949e" font-size="9.5" font-family="Consolas,monospace" text-anchor="middle">{sub}</text>'
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'style="background:#0d1117;border:1px solid #30363d;border-radius:8px;">'
        + "".join(edge_svg)
        + "".join(node_svg)
        + "</svg>"
    )


_ESP_PART_TYPES = {0x00: "app", 0x01: "data"}
_ESP_PART_SUBTYPES = {
    (0x00, 0x00): "factory",
    (0x00, 0x10): "ota_0",
    (0x00, 0x11): "ota_1",
    (0x01, 0x00): "ota",
    (0x01, 0x01): "phy",
    (0x01, 0x02): "nvs",
    (0x01, 0x03): "coredump",
    (0x01, 0x04): "nvs_keys",
    (0x01, 0x05): "efuse",
    (0x01, 0x06): "undefined",
    (0x01, 0x80): "esphttpd",
    (0x01, 0x81): "fat",
    (0x01, 0x82): "spiffs",
    (0x01, 0x83): "littlefs",
}
_ESP_FLASH_SIZES = {0: "1MB", 1: "2MB", 2: "4MB", 3: "8MB", 4: "16MB", 5: "32MB", 6: "64MB", 7: "128MB"}
_ESP_FLASH_MODES = {0: "QIO", 1: "QOUT", 2: "DIO", 3: "DOUT"}

RPI_SYSTEM_DUMP_SCRIPT = (
    "for sec in SYSINFO VCGENCMD MEMDISK NET USB I2C GPIO SERVICES; do "
    "echo \"<<<SECTION:$sec>>>\"; "
    "case $sec in "
    "SYSINFO) uname -a; cat /proc/device-tree/model 2>/dev/null || true; uptime ;; "
    "VCGENCMD) vcgencmd measure_temp 2>/dev/null || cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || true; vcgencmd get_throttled 2>/dev/null || true ;; "
    "MEMDISK) free -m 2>/dev/null || head -n 5 /proc/meminfo; df -h / 2>/dev/null || true ;; "
    "NET) ip -brief addr 2>/dev/null || hostname -I ;; "
    "USB) lsusb 2>/dev/null || true; ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true ;; "
    "I2C) ls /dev/i2c-* 2>/dev/null || true ;; "
    "GPIO) pinctrl 2>/dev/null | head -n 45 || raspi-gpio get 2>/dev/null | head -n 45 || true ;; "
    "SERVICES) systemctl list-units --type=service --state=running --no-pager 2>/dev/null | head -n 25 || true ;; "
    "esac; done"
)


def parse_rpi_system_dump_output(raw_stdout: str) -> dict[str, str]:
    """Parse section-delimited Raspberry Pi SSH dump output with secret redaction."""
    sections: dict[str, str] = {}
    cur_key = "RAW"
    buf: list[str] = []
    for line in raw_stdout.splitlines():
        m = re.match(r"^<<<SECTION:([A-Z0-9_]+)>>>$", line.strip())
        if m:
            if buf:
                clean, _ = redact_sensitive_text("\n".join(buf).strip())
                sections[cur_key] = clean
            cur_key = m.group(1)
            buf = []
        else:
            buf.append(line)
    if buf or cur_key != "RAW":
        clean, _ = redact_sensitive_text("\n".join(buf).strip())
        sections[cur_key] = clean
    return sections


def _shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = float(len(data))
    ent = 0.0
    for c in counts:
        if c:
            p = c / n
            ent -= p * math.log2(p)
    return round(ent, 4)


def _redact_nested_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            low = str(k).lower()
            if any(tok in low for tok in ("password", "secret", "token", "psk", "api_key", "passphrase")) and isinstance(v, str) and v:
                out[k] = "<REDACTED:field>"
            else:
                out[k] = _redact_nested_secrets(v)
        return out
    if isinstance(obj, list):
        return [_redact_nested_secrets(x) for x in obj]
    if isinstance(obj, str):
        clean, _ = redact_sensitive_text(obj)
        return clean
    return obj


def _parse_espressif_partitions(raw: bytes) -> list[dict[str, Any]]:
    partitions: list[dict[str, Any]] = []
    # Scan 32-byte aligned offsets or start at 0x8000 / 0x0 for 0xAA 0x50 magic
    idx = raw.find(b"\xaa\x50")
    while idx != -1 and idx + 32 <= len(raw):
        entry = raw[idx : idx + 32]
        if entry[:2] == b"\xaa\x50":
            ptype, subtype, offset, size = struct.unpack("<BBII", entry[2:12])
            raw_label = entry[12:28].split(b"\x00", 1)[0]
            label = raw_label.decode("utf-8", errors="replace").strip()
            flags = struct.unpack("<I", entry[28:32])[0]
            if label and size > 0:
                partitions.append({
                    "name": label,
                    "type": _ESP_PART_TYPES.get(ptype, f"0x{ptype:02x}"),
                    "subtype": _ESP_PART_SUBTYPES.get((ptype, subtype), f"0x{subtype:02x}"),
                    "offset": f"0x{offset:x}",
                    "size": f"0x{size:x}",
                    "size_bytes": size,
                    "encrypted": bool(flags & 0x1),
                })
        idx += 32
        if idx + 32 <= len(raw) and raw[idx : idx + 2] == b"\xeb\xeb":
            break
        if len(partitions) >= 32:
            break
    return partitions


def inspect_firmware_image(
    source: bytes | bytearray | str | Path,
    *,
    source_label: str = "firmware_dump.bin",
    base_offset: int = 0,
    max_strings: int = 35,
    max_bytes: int = 16 * 1024 * 1024,
) -> dict[str, Any]:
    """Analyze a flash/firmware binary dump (SHA-256, ESP32 0xE9 headers, 0xAA50 partitions, entropy, blank ratio & strings)."""
    if isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
        label = source_label
    else:
        p = Path(source)
        if not p.is_file():
            raise TargetFailure("access", f"Firmware file not found: {p.name}", operation="inspect_firmware_image", path=p)
        sz = p.stat().st_size
        if sz > max_bytes:
            raise TargetFailure("truncated", f"Firmware dump exceeds {max_bytes} bytes ({sz})", operation="inspect_firmware_image", path=p)
        raw = p.read_bytes()
        label = p.name

    if not raw:
        raise TargetFailure("malformed", "Firmware dump is 0 bytes", operation="inspect_firmware_image")
    if len(raw) > max_bytes:
        raise TargetFailure("truncated", f"Firmware buffer exceeds {max_bytes} bytes", operation="inspect_firmware_image")

    sha256 = hashlib.sha256(raw).hexdigest()
    md5 = hashlib.md5(raw, usedforsecurity=False).hexdigest()  # noqa: S324 - informational dump checksum
    total = len(raw)
    ff_cnt = raw.count(0xFF)
    zero_cnt = raw.count(0x00)
    blank_ff_ratio = round(ff_cnt / total, 4)
    zero_ratio = round(zero_cnt / total, 4)
    entropy = _shannon_entropy(raw)

    # Probe common Espressif bootloader/app header offsets (relative to dump)
    image_headers: list[dict[str, Any]] = []
    for off in (0x0, 0x1000, 0x10000):
        if off + 8 <= total and raw[off] == 0xE9:
            seg_cnt = raw[off + 1]
            spi_mode = _ESP_FLASH_MODES.get(raw[off + 2], f"0x{raw[off + 2]:02x}")
            flash_byte = raw[off + 3]
            flash_sz = _ESP_FLASH_SIZES.get((flash_byte >> 4) & 0x0F, "unknown")
            entry_addr = struct.unpack("<I", raw[off + 4 : off + 8])[0]
            image_headers.append({
                "dump_offset": f"0x{off:x}",
                "flash_offset": f"0x{base_offset + off:x}",
                "magic": "0xE9",
                "segments": seg_cnt,
                "spi_mode": spi_mode,
                "flash_size": flash_sz,
                "entry_point": f"0x{entry_addr:08x}",
            })

    partitions = _parse_espressif_partitions(raw)

    # Bounded printable ASCII strings preview with redaction
    raw_strings = [m.group(0).decode("ascii", errors="ignore") for m in re.finditer(rb"[ -~]{5,80}", raw[: min(len(raw), 512 * 1024)])]
    seen_str: list[str] = []
    for s in raw_strings:
        clean_s, _ = redact_sensitive_text(s)
        if clean_s not in seen_str:
            seen_str.append(clean_s)
            if len(seen_str) >= max_strings:
                break

    verdict = (
        "valid_espressif_dump"
        if (image_headers or partitions)
        else ("empty_or_erased_flash" if (blank_ff_ratio > 0.98 or zero_ratio > 0.98) else "non_blank_binary_dump")
    )
    data = {
        "source": label,
        "base_offset": f"0x{base_offset:x}",
        "size_bytes": total,
        "sha256": sha256,
        "md5": md5,
        "shannon_entropy": entropy,
        "blank_ff_ratio": blank_ff_ratio,
        "zero_ratio": zero_ratio,
        "verdict": verdict,
        "esp_image_headers": image_headers,
        "partition_table": partitions,
        "ascii_strings_preview": seen_str,
    }
    return make_envelope(
        target_path=label,
        detected_kind="elec_firmware_dump",
        facets={"firmware_dump": make_facet("firmware_dump", data, coverage=CoverageDeclaration.complete("root"), item_count=len(partitions) or 1)},
        signatures=[make_signature("device_bridge", "firmware_inspect", {"verdict": verdict, "sha256": sha256[:16]})],
        source_mode="offline_capture",
        sha256=sha256,
        size_bytes=total,
    )


def extract_smart_device_dump(
    base_url: str,
    *,
    adapter: str = "auto",
    bearer_token: str | None = None,
    timeout_s: float = 4.0,
) -> dict[str, Any]:
    """Capture read-only state & config backup across multi-endpoint smart-device REST APIs (secrets redacted)."""
    probe = smart_device_call(base_url, adapter=adapter, bearer_token=bearer_token, confirm=False, timeout_s=timeout_s)
    chosen = str(probe["facets"]["smart_device"]["data"]["adapter"])
    extra_paths: dict[str, tuple[str, ...]] = {
        "wled": ("/json/info", "/json/state", "/json/presets"),
        "shelly": ("/rpc/Shelly.GetDeviceInfo", "/rpc/Shelly.GetConfig", "/rpc/Shelly.GetStatus"),
        "tasmota": ("/cm?cmnd=Status%200",),
        "home_assistant": ("/api/config", "/api/states"),
        "moonraker": ("/server/info", "/printer/objects/list"),
        "generic": ("/",),
    }
    endpoints = extra_paths.get(chosen, ("/",))
    captured: dict[str, Any] = {}
    for ep in endpoints:
        try:
            call = smart_device_call(base_url, adapter=chosen, endpoint=ep, method="GET", bearer_token=bearer_token, timeout_s=timeout_s)
            captured[ep] = _redact_nested_secrets(call["facets"]["smart_device"]["data"].get("response"))
        except TargetFailure as exc:
            captured[ep] = {"error": exc.reason}

    data = {
        "base_url": base_url.strip().rstrip("/"),
        "adapter": chosen,
        "endpoint_count": len(captured),
        "endpoints": captured,
    }
    return make_envelope(
        target_path=base_url,
        detected_kind="elec_smart_device_dump",
        facets={"smart_device_dump": make_facet("smart_device_dump", data, coverage=CoverageDeclaration.complete("root"), item_count=len(captured))},
        signatures=[make_signature("device_bridge", f"dump_{chosen}", {"endpoints": len(captured)})],
        source_mode="analytical",
    )


def pack_device_snapshot(
    sections: dict[str, Any],
    *,
    label: str = "elec-lab-snapshot",
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Bundle extracted device dumps, telemetry, USB/Wi-Fi scans & network maps into a sealed snapshot manifest."""
    redacted_sections = _redact_nested_secrets(sections)
    created_utc = utc_now_iso()
    core = {
        "schema": "elec_core.device_snapshot/1",
        "label": label,
        "created_at_utc": created_utc,
        "section_keys": sorted(redacted_sections.keys()),
        "sections": redacted_sections,
    }
    snap_id = "snap:" + sha256_hex(canonical_json(core))
    manifest = {**core, "snapshot_id": snap_id}

    written_files: list[str] = []
    if out_dir is not None:
        target_dir = Path(out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        m_file = target_dir / "snapshot_manifest.json"
        m_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written_files.append(str(m_file))
        for skey, sdata in redacted_sections.items():
            safe_key = re.sub(r"[^A-Za-z0-9_.-]+", "_", skey)
            sec_file = target_dir / f"{safe_key}.json"
            sec_file.write_text(json.dumps(sdata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            written_files.append(str(sec_file))

    summary_data = {
        "snapshot_id": snap_id,
        "label": label,
        "created_at_utc": created_utc,
        "section_count": len(redacted_sections),
        "section_keys": sorted(redacted_sections.keys()),
        "written_files": written_files,
        "snapshot": manifest,
    }
    return make_envelope(
        target_path=str(out_dir or label),
        detected_kind="elec_device_snapshot",
        facets={"device_snapshot": make_facet("device_snapshot", summary_data, coverage=CoverageDeclaration.complete("root"), item_count=len(redacted_sections))},
        signatures=[make_signature("device_bridge", "device_snapshot", {"snapshot_id": snap_id[:24]})],
        source_mode="offline_capture",
    )
