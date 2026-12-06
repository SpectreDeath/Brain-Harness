"""Host OS hardware transport adapters (pyserial, esptool, mpremote, PowerShell PnP, ARP, OpenSSH)."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS_DIR = _HARNESS_ROOT / "_tools"
if _TOOLS_DIR.is_dir() and str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from elec_core.device_bridge import (  # noqa: E402
    build_rpi_ssh_plan,
    discover_usb_devices,
    identify_usb_hardware,
)
from elec_core.envelope import CoverageDeclaration, make_envelope, make_facet, make_signature  # noqa: E402
from elec_core.io_guard import TargetFailure, redact_sensitive_text  # noqa: E402

try:
    import serial  # type: ignore[import-untyped]
    import serial.tools.list_ports  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional driver fallback
    serial = None  # type: ignore[assignment]


def scan_host_usb_devices() -> dict[str, Any]:
    """Enumerate USB-Serial / COM / PnP boards using pyserial + PowerShell/winreg + pure-stdlib VID:PID fingerprinting."""
    collected: dict[str, dict[str, Any]] = {}

    # 1. Pure-stdlib baseline (winreg / POSIX sysfs)
    base_env = discover_usb_devices()
    for dev in base_env["facets"]["usb_devices"]["data"]["devices"]:
        collected[str(dev["port"])] = dev

    # 2. pyserial list_ports enrichment when installed
    if serial is not None:
        try:
            for p in serial.tools.list_ports.comports():
                vid = f"{p.vid:04X}" if getattr(p, "vid", None) else ""
                pid = f"{p.pid:04X}" if getattr(p, "pid", None) else ""
                desc = str(getattr(p, "description", "") or p.device)
                hw = identify_usb_hardware(vid or None, pid or None, desc)
                collected[str(p.device)] = {
                    "port": str(p.device),
                    "device_path": str(p.device),
                    "friendly_name": desc,
                    "pnp_id": str(getattr(p, "hwid", "") or "") or None,
                    "serial_number": str(getattr(p, "serial_number", "") or "") or None,
                    "manufacturer": str(getattr(p, "manufacturer", "") or "") or None,
                    **hw,
                }
        except Exception:
            pass

    # 3. Windows PnP non-COM embedded devices (e.g. UF2 bootloaders, ST-Link, USB-JTAG)
    pnp_extra: list[dict[str, Any]] = []
    if sys.platform == "win32":
        ps = shutil.which("powershell")
        if ps:
            cmd = (
                "Get-PnpDevice -PresentOnly | "
                "Where-Object { $_.InstanceId -match 'VID_(303A|10C4|1A86|0403|2E8A|2341|2A03|0483|239A|16C0|1915|0D28|0925)' } | "
                "Select-Object FriendlyName,InstanceId,Class,Status | ConvertTo-Json -Compress"
            )
            try:
                proc = subprocess.run([ps, "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=6, check=False)
                raw = proc.stdout.strip()
                if raw:
                    parsed = json.loads(raw)
                    rows = parsed if isinstance(parsed, list) else [parsed]
                    for row in rows:
                        iid = str(row.get("InstanceId") or "")
                        fn = str(row.get("FriendlyName") or iid)
                        com_m = re.search(r"\((COM\d+)\)", fn, re.I)
                        vid_m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", iid, re.I)
                        hw = identify_usb_hardware(vid_m.group(1) if vid_m else None, vid_m.group(2) if vid_m else None, fn)
                        if com_m:
                            port = com_m.group(1).upper()
                            if port not in collected:
                                collected[port] = {"port": port, "device_path": port, "friendly_name": fn, "pnp_id": iid, **hw}
                        else:
                            pnp_extra.append({"port": str(row.get("Class") or "USB"), "device_path": iid, "friendly_name": fn, "pnp_id": iid, "status": row.get("Status"), **hw})
            except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
                pass

    all_devs = sorted(collected.values(), key=lambda d: str(d.get("port", ""))) + pnp_extra
    data = {
        "platform": sys.platform,
        "pyserial_available": serial is not None,
        "esptool_available": _module_available("esptool"),
        "mpremote_available": _module_available("mpremote"),
        "arduino_cli_available": shutil.which("arduino-cli") is not None,
        "ssh_available": shutil.which("ssh") is not None,
        "device_count": len(all_devs),
        "devices": all_devs,
    }
    return make_envelope(
        target_path="host_usb_bus",
        detected_kind="elec_usb_discovery",
        facets={"usb_devices": make_facet("usb_devices", data, coverage=CoverageDeclaration.complete("root"), item_count=len(all_devs))},
        signatures=[make_signature("host_transports", "usb_scan", {"count": len(all_devs)})],
        source_mode="analytical",
    )


def _module_available(mod_name: str) -> bool:
    try:
        __import__(mod_name)
        return True
    except ImportError:
        return False


def discover_lan_neighbors(*, max_hosts: int = 32) -> list[str]:
    """Read local OS ARP table (`arp -a`) to surface active unicast LAN IPs for optional TCP probing."""
    hosts: list[str] = []
    try:
        proc = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=4, check=False)
        for token in re.findall(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", proc.stdout):
            try:
                ip = ipaddress.ip_address(token)
            except ValueError:
                continue
            if ip.is_private and not ip.is_multicast and not token.endswith(".255") and not token.endswith(".1"):
                if token not in hosts:
                    hosts.append(token)
                    if len(hosts) >= max_hosts:
                        break
    except (subprocess.TimeoutExpired, OSError):
        pass
    return hosts


def serial_transact(
    port: str,
    *,
    baudrate: int = 115200,
    write_data: str = "",
    read_lines: int = 10,
    timeout_s: float = 2.0,
    confirm: bool = False,
) -> dict[str, Any]:
    """Read UART telemetry lines or send a confirmed TX command over USB serial (`pyserial` or PowerShell fallback)."""
    clean_port = str(port or "").strip()
    if not clean_port:
        raise TargetFailure("selection", "Serial port name is required (e.g., COM3 or /dev/ttyUSB0)", operation="serial_transact")
    if int(baudrate) <= 0 or read_lines < 0 or read_lines > 500:
        raise TargetFailure("selection", "Invalid baudrate or read_lines (0..500)", operation="serial_transact")

    if write_data and not confirm:
        data = {
            "executed": False,
            "confirm_required": True,
            "port": clean_port,
            "baudrate": int(baudrate),
            "pending_write": write_data,
            "reason": "Safety gate: pass confirm=True (--confirm) before writing TX bytes to a serial device.",
        }
        return make_envelope(
            target_path=clean_port,
            detected_kind="elec_serial_io",
            facets={"serial_io": make_facet("serial_io", data, coverage=CoverageDeclaration.complete("root"), item_count=0)},
            signatures=[make_signature("host_transports", "serial_guarded", {"confirmed": False})],
            source_mode="analytical",
        )

    lines: list[str] = []
    if serial is not None:
        try:
            with serial.Serial(port=clean_port, baudrate=int(baudrate), timeout=max(0.1, float(timeout_s))) as ser:
                if write_data:
                    payload = write_data if write_data.endswith("\n") else write_data + "\r\n"
                    ser.write(payload.encode("utf-8"))
                    ser.flush()
                for _ in range(max(1, read_lines)):
                    raw_line = ser.readline()
                    if not raw_line:
                        break
                    lines.append(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
        except Exception as exc:
            raise TargetFailure("io", f"Serial I/O failed on {clean_port}: {exc}", operation="serial_transact") from exc
    elif sys.platform == "win32":
        raise TargetFailure("access", "pyserial is required for direct COM port streaming on Windows; run pip install pyserial", operation="serial_transact")
    else:
        raise TargetFailure("access", "pyserial is not installed in this Python environment", operation="serial_transact")

    data = {
        "executed": True,
        "port": clean_port,
        "baudrate": int(baudrate),
        "wrote": bool(write_data),
        "line_count": len(lines),
        "lines": lines,
    }
    return make_envelope(
        target_path=clean_port,
        detected_kind="elec_serial_io",
        facets={"serial_io": make_facet("serial_io", data, coverage=CoverageDeclaration.complete("root"), item_count=len(lines))},
        signatures=[make_signature("host_transports", "serial_rw", {"port": clean_port, "baud": int(baudrate)})],
        source_mode="analytical",
    )


def run_esptool_action(port: str, *, action: str = "chip_id", baud: int = 115200, confirm: bool = False) -> dict[str, Any]:
    """Query Espressif ROM bootloader (`chip_id`, `flash_id`, `read_mac`) or plan confirmed flash actions."""
    act = action.strip().lower()
    allowed_ro = {"chip_id", "flash_id", "read_mac"}
    if act not in allowed_ro:
        raise TargetFailure("selection", f"Unsupported esptool inspection action {action!r}; use {sorted(allowed_ro)}", operation="run_esptool_action")
    if not _module_available("esptool"):
        raise TargetFailure("access", "esptool is not installed; install with `python -m pip install esptool`", operation="run_esptool_action")
    clean_port = str(port or "").strip()
    if not clean_port:
        raise TargetFailure("selection", "Serial port is required for esptool", operation="run_esptool_action")

    argv = [sys.executable, "-m", "esptool", "--port", clean_port, "--baud", str(int(baud)), act]
    if not confirm and act not in allowed_ro:
        return make_envelope(
            target_path=clean_port,
            detected_kind="elec_esptool",
            facets={"esptool": make_facet("esptool", {"executed": False, "confirm_required": True, "argv": argv}, coverage=CoverageDeclaration.complete("root"), item_count=0)},
            source_mode="analytical",
        )
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TargetFailure("io", f"esptool timed out on {clean_port}: {exc}", operation="run_esptool_action") from exc

    data = {"executed": True, "port": clean_port, "action": act, "returncode": proc.returncode, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}
    if proc.returncode != 0:
        raise TargetFailure("io", f"esptool failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}", operation="run_esptool_action")
    return make_envelope(
        target_path=clean_port,
        detected_kind="elec_esptool",
        facets={"esptool": make_facet("esptool", data, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("host_transports", f"esptool_{act}", {"port": clean_port})],
        source_mode="analytical",
    )


def run_mpremote_action(action: str = "devs", *, target: str = "auto", expr_or_path: str = "", confirm: bool = False) -> dict[str, Any]:
    """Interact with MicroPython devices over USB via `mpremote` (`devs`, `ls`, `cat` read-only; `exec`/`reset` confirm-gated)."""
    act = action.strip().lower()
    if act not in {"devs", "ls", "cat", "exec", "reset"}:
        raise TargetFailure("selection", f"Unknown mpremote action {action!r}", operation="run_mpremote_action")
    if not _module_available("mpremote"):
        raise TargetFailure("access", "mpremote is not installed; install with `python -m pip install mpremote`", operation="run_mpremote_action")
    is_mutating = act in {"exec", "reset"}
    if is_mutating and not confirm:
        data = {
            "executed": False,
            "confirm_required": True,
            "action": act,
            "target": target,
            "expr_or_path": expr_or_path,
            "reason": f"Safety gate: pass confirm=True (--confirm) before running mpremote {act!r}.",
        }
        return make_envelope(
            target_path=target,
            detected_kind="elec_mpremote",
            facets={"mpremote": make_facet("mpremote", data, coverage=CoverageDeclaration.complete("root"), item_count=0)},
            source_mode="analytical",
        )

    argv = [sys.executable, "-m", "mpremote"]
    if act == "devs":
        argv.append("devs")
    else:
        if target and target != "auto":
            argv.extend(["connect", target])
        if act == "ls":
            argv.extend(["fs", "ls", expr_or_path or ":"])
        elif act == "cat":
            if not expr_or_path:
                raise TargetFailure("selection", "Path required for mpremote cat (e.g., :boot.py)", operation="run_mpremote_action")
            argv.extend(["fs", "cat", expr_or_path])
        elif act == "exec":
            if not expr_or_path:
                raise TargetFailure("selection", "Python expression required for mpremote exec", operation="run_mpremote_action")
            argv.extend(["exec", expr_or_path])
        elif act == "reset":
            argv.append("soft-reset")

    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TargetFailure("io", f"mpremote timed out: {exc}", operation="run_mpremote_action") from exc

    data = {"executed": True, "action": act, "target": target, "returncode": proc.returncode, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}
    if proc.returncode != 0:
        raise TargetFailure("io", f"mpremote exited {proc.returncode}: {proc.stderr.strip() or proc.stdout.strip()}", operation="run_mpremote_action")
    return make_envelope(
        target_path=target,
        detected_kind="elec_mpremote",
        facets={"mpremote": make_facet("mpremote", data, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("host_transports", f"mpremote_{act}", {})],
        source_mode="analytical",
    )


def run_rpi_ssh(target: str, *, preset: str = "sysinfo", custom_command: str = "", port: int = 22, confirm: bool = False) -> dict[str, Any]:
    """Run read-only Raspberry Pi telemetry presets (`sysinfo`, `vcgencmd`, `usb`, `i2c`, `gpio`, `services`) or confirm-gated custom shell."""
    plan = build_rpi_ssh_plan(target, preset=preset, custom_command=custom_command, port=port)
    if not plan["readonly"] and not confirm:
        data = {
            **plan,
            "executed": False,
            "confirm_required": True,
            "reason": "Safety gate: pass confirm=True (--confirm) before executing custom non-preset commands on Raspberry Pi.",
        }
        return make_envelope(
            target_path=f"ssh://{plan['target']}:{plan['port']}",
            detected_kind="elec_rpi_ssh",
            facets={"rpi_ssh": make_facet("rpi_ssh", data, coverage=CoverageDeclaration.complete("root"), item_count=0)},
            signatures=[make_signature("host_transports", "rpi_ssh_guarded", {"confirmed": False})],
            source_mode="analytical",
        )

    if shutil.which("ssh") is None:
        raise TargetFailure("access", "OpenSSH (`ssh`) executable not found on PATH", operation="run_rpi_ssh")

    try:
        proc = subprocess.run(plan["argv"], capture_output=True, text=True, timeout=12, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TargetFailure("io", f"SSH command timed out connecting to {plan['target']}: {exc}", operation="run_rpi_ssh") from exc

    clean_out, _ = redact_sensitive_text(proc.stdout.strip())
    clean_err, _ = redact_sensitive_text(proc.stderr.strip())
    if proc.returncode != 0:
        raise TargetFailure("io", f"SSH exited {proc.returncode} on {plan['target']}: {clean_err or clean_out}", operation="run_rpi_ssh")

    data = {**plan, "executed": True, "returncode": proc.returncode, "stdout": clean_out, "stderr": clean_err}
    return make_envelope(
        target_path=f"ssh://{plan['target']}:{plan['port']}",
        detected_kind="elec_rpi_ssh",
        facets={"rpi_ssh": make_facet("rpi_ssh", data, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("host_transports", f"rpi_{plan['preset']}", {"target": plan["target"]})],
        source_mode="analytical",
    )


def build_live_dashboard_host_runner() -> dict[str, Any]:
    """Bundle live host transport callbacks for injection into the pure-stdlib Browser Workbench UI."""
    return {
        "usb_scan": scan_host_usb_devices,
        "discover_lan_hosts": discover_lan_neighbors,
        "serial_io": serial_transact,
        "esptool": run_esptool_action,
        "mpremote": run_mpremote_action,
        "rpi_ssh": run_rpi_ssh,
    }
