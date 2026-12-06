```ascii
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL: usb-wifi-device-bridge                                        │
│ Category: electronics_engineering / device_io                        │
│ Version: 1.0.0                                                       │
│ Invocation: /usb-wifi-device-bridge                                  │
│ Triggers: "usb", "serial", "com port", "esp32", "raspberry pi", "wifi"│
│ Requires: none (pure-stdlib + optional pyserial/esptool/mpremote)    │
│ Provides: "elec_usb_discovery", "elec_wifi_discovery", "elec_mqtt"   │
│ Target: Live USB-Serial, MCU bootloader/REPL & Wi-Fi smart devices   │
└──────────────────────────────────────────────────────────────────────┘
```

# USB & Wi-Fi Device Bridge — Companion Summary Card

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Discover Bus** | Enumerate USB VID:PID ports & Wi-Fi mDNS/SSDP nodes | `elec_usb_discovery` / `elec_wifi_discovery` | Connected endpoints & ports identified safely |
| **Stage 2: Read Telemetry** | Run read-only UART, `esptool chip_id`, HTTP GET, MQTT sub or RPi `sysinfo` | `elec_serial_io` / `elec_smart_device` | Bounded read completes within timeout |
| **Stage 3: Safety Gate** | Inspect write/flash/actuate actions (`--confirm` check) | `confirm_required` gate | State-mutating TX/POST/flash blocked unless confirmed |
| **Stage 4: Execute & Seal** | Emit confirmed command results & pack `ev:<sha256>` envelopes | `ev:<sha256>` | Auth headers/tokens redacted cleanly |

## Mandatory Invariants Checklist

- [ ] **Read-Before-Write Safety**: Refuse serial writes, MQTT publishes, smart-device mutations, WebREPL commands, or firmware flashes unless `confirm=True` (`--confirm`).
- [ ] **Secret Redaction**: Never leak Wi-Fi credentials, SSH passwords, or Home Assistant bearer tokens into envelopes or logs.
