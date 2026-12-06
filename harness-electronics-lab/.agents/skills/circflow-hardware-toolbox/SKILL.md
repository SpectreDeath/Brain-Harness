---
name: circflow-hardware-toolbox
description: Circflow-inspired SMD/EIA-96/color-band decoder, digital logic-level shifter verifier, MOSFET gate-drive analyzer, IC cross-reference finder & IPC-2221 calculators.
---

# Circflow Hardware Toolbox

Local offline counterpart to Circflow (`https://circflow.com/`):
- `smd-decode 01C` / `472` / `4R7` / `104 --kind capacitor` / `"brown,black,red,gold" --kind bands`
- `logic-check 5V_CMOS 3V3_CMOS --bus i2c`
- `mosfet-check IRF540N --v-drive 3.3 --i-load 2.5`
- `cross-ref AO3400A`
- `calc led_resistor|voltage_divider|rc_filter|trace_width|timer_555|battery_life --params '{...}'`
