"""Host OS hardware transport adapters (pyserial, esptool, mpremote, bleak BLE, PowerShell PnP, ARP, OpenSSH)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import ipaddress
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS_DIR = _HARNESS_ROOT / "_tools"
if _TOOLS_DIR.is_dir() and str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from elec_core.device_bridge import (  # noqa: E402
    DEMO_BT_DEVICES,
    RPI_SYSTEM_DUMP_SCRIPT,
    _normalize_bt_mac,
    bt_rfcomm_interact,
    build_device_network_map,
    build_rpi_ssh_plan,
    discover_bluetooth_devices,
    discover_usb_devices,
    discover_wifi_devices,
    extract_smart_device_dump,
    identify_bt_hardware,
    identify_usb_hardware,
    inspect_firmware_image,
    mqtt_interact,
    pack_device_snapshot,
    parse_rpi_system_dump_output,
    resolve_gatt_uuid,
)
from elec_core.envelope import CoverageDeclaration, make_envelope, make_facet, make_signature  # noqa: E402
from elec_core.io_guard import TargetFailure, redact_sensitive_text, sha256_hex  # noqa: E402

try:
    import serial  # type: ignore[import-untyped]
    import serial.tools.list_ports  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional driver fallback
    serial = None  # type: ignore[assignment]

try:
    import bleak  # type: ignore[import-untyped]
    from bleak import BleakClient, BleakScanner  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional driver fallback
    bleak = None  # type: ignore[assignment]
    BleakClient = None  # type: ignore[assignment,misc]
    BleakScanner = None  # type: ignore[assignment,misc]


def _run_coro(coro: Any) -> Any:
    """Execute an async bleak coroutine safely whether or not an event loop is already active."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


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


def extract_firmware_dump(
    port: str,
    *,
    out_path: str | Path | None = None,
    offset: int = 0,
    size: int = 0x10000,
    baud: int = 115200,
) -> dict[str, Any]:
    """Extract read-only ESP32/ESP8266 flash binary via `esptool read_flash` & inspect headers/partitions."""
    clean_port = str(port or "").strip()
    if not clean_port:
        raise TargetFailure("selection", "Serial port is required for firmware dump", operation="extract_firmware_dump")
    if not _module_available("esptool"):
        raise TargetFailure("access", "esptool is not installed; run `python -m pip install esptool`", operation="extract_firmware_dump")
    if offset < 0 or size <= 0 or size > 16 * 1024 * 1024:
        raise TargetFailure("selection", "Flash size must be in 1..16 MiB and offset >= 0", operation="extract_firmware_dump")

    if out_path is not None:
        dest = Path(out_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
    else:
        tmp_dir = Path(tempfile.mkdtemp(prefix="elec_fw_dump_"))
        dest = tmp_dir / f"flash_{hex(offset)}_{hex(size)}.bin"

    argv = [sys.executable, "-m", "esptool", "--port", clean_port, "--baud", str(int(baud)), "read_flash", str(hex(offset)), str(hex(size)), str(dest)]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TargetFailure("io", f"esptool read_flash timed out on {clean_port}: {exc}", operation="extract_firmware_dump") from exc

    if proc.returncode != 0 or not dest.is_file():
        raise TargetFailure("io", f"esptool read_flash failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}", operation="extract_firmware_dump")

    insp = inspect_firmware_image(dest, base_offset=offset)
    data = {
        **insp["facets"]["firmware_dump"]["data"],
        "port": clean_port,
        "baud": int(baud),
        "saved_path": str(dest),
    }
    return make_envelope(
        target_path=str(dest),
        detected_kind="elec_firmware_dump",
        facets={"firmware_dump": make_facet("firmware_dump", data, coverage=CoverageDeclaration.complete("root"), item_count=len(data.get("partition_table") or ()) or 1)},
        signatures=[make_signature("host_transports", "esptool_read_flash", {"port": clean_port, "offset": offset, "size": size})],
        source_mode="offline_capture",
        sha256=data["sha256"],
        size_bytes=data["size_bytes"],
    )


def extract_mpremote_fs_dump(
    *,
    target: str = "auto",
    out_dir: str | Path | None = None,
    max_files: int = 24,
) -> dict[str, Any]:
    """List & read text/code files (`boot.py`, `main.py`, configs) from a MicroPython board via `mpremote`."""
    ls_env = run_mpremote_action("ls", target=target, expr_or_path=":")
    ls_out = ls_env["facets"]["mpremote"]["data"]["stdout"]
    entries: list[str] = []
    for raw_ln in ls_out.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("ls :"):
            continue
        parts = ln.split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            fname = parts[1].strip()
            if not fname.endswith("/"):
                entries.append(fname)

    dest_dir = Path(out_dir).resolve() if out_dir is not None else None
    if dest_dir is not None:
        dest_dir.mkdir(parents=True, exist_ok=True)

    dumped_files: list[dict[str, Any]] = []
    for fname in entries[:max_files]:
        remote_spec = f":{fname}"
        try:
            cat_env = run_mpremote_action("cat", target=target, expr_or_path=remote_spec)
            raw_content = cat_env["facets"]["mpremote"]["data"]["stdout"]
            clean_txt, _ = redact_sensitive_text(raw_content)
            saved_to = None
            if dest_dir is not None:
                safe_name = Path(fname).name
                fp = dest_dir / safe_name
                fp.write_text(clean_txt + "\n", encoding="utf-8")
                saved_to = str(fp)
            dumped_files.append({
                "name": fname,
                "bytes": len(clean_txt.encode("utf-8")),
                "sha256": sha256_hex(clean_txt),
                "saved_path": saved_to,
                "preview": clean_txt[:400],
            })
        except TargetFailure as exc:
            dumped_files.append({"name": fname, "error": exc.reason})

    data = {"target": target, "listed_count": len(entries), "extracted_count": len(dumped_files), "files": dumped_files}
    return make_envelope(
        target_path=f"mpremote://{target}",
        detected_kind="elec_mpremote_fs_dump",
        facets={"mpremote_fs_dump": make_facet("mpremote_fs_dump", data, coverage=CoverageDeclaration.complete("root"), item_count=len(dumped_files))},
        signatures=[make_signature("host_transports", "mpremote_fs_dump", {"count": len(dumped_files)})],
        source_mode="offline_capture",
    )


def extract_serial_dump(
    port: str,
    *,
    out_path: str | Path | None = None,
    baudrate: int = 115200,
    read_lines: int = 100,
    timeout_s: float = 3.0,
    write_query: str = "",
    confirm: bool = False,
) -> dict[str, Any]:
    """Capture a bounded UART telemetry/EEPROM text dump from a USB-Serial device."""
    res = serial_transact(port, baudrate=baudrate, write_data=write_query, read_lines=read_lines, timeout_s=timeout_s, confirm=confirm)
    d = res["facets"]["serial_io"]["data"]
    if not d.get("executed"):
        return res
    raw_txt = "\n".join(d.get("lines") or ())
    clean_txt, _ = redact_sensitive_text(raw_txt)
    saved_to = None
    if out_path is not None:
        dest = Path(out_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(clean_txt + ("\n" if clean_txt else ""), encoding="utf-8")
        saved_to = str(dest)
    dump_data = {**d, "sha256": sha256_hex(clean_txt), "saved_path": saved_to, "transcript_preview": clean_txt[:1000]}
    return make_envelope(
        target_path=str(saved_to or port),
        detected_kind="elec_serial_dump",
        facets={"serial_dump": make_facet("serial_dump", dump_data, coverage=CoverageDeclaration.complete("root"), item_count=int(d.get("line_count", 0)))},
        signatures=[make_signature("host_transports", "serial_dump", {"port": port})],
        source_mode="offline_capture",
    )


def extract_rpi_system_dump(target: str, *, port: int = 22, out_dir: str | Path | None = None) -> dict[str, Any]:
    """Collect a read-only multi-section Raspberry Pi system dump (OS, thermals, USB, I2C, GPIO, services) over SSH."""
    plan = build_rpi_ssh_plan(target, preset="custom", custom_command=RPI_SYSTEM_DUMP_SCRIPT, port=port)
    if shutil.which("ssh") is None:
        raise TargetFailure("access", "OpenSSH (`ssh`) executable not found on PATH", operation="extract_rpi_system_dump")
    try:
        proc = subprocess.run(plan["argv"], capture_output=True, text=True, timeout=20, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TargetFailure("io", f"SSH system dump timed out on {plan['target']}: {exc}", operation="extract_rpi_system_dump") from exc
    if proc.returncode != 0:
        clean_err, _ = redact_sensitive_text(proc.stderr.strip() or proc.stdout.strip())
        raise TargetFailure("io", f"SSH system dump exited {proc.returncode}: {clean_err}", operation="extract_rpi_system_dump")

    sections = parse_rpi_system_dump_output(proc.stdout)
    saved_to = None
    if out_dir is not None:
        dest = Path(out_dir).resolve() / "rpi_system_dump.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps({"target": plan["target"], "sections": sections}, indent=2) + "\n", encoding="utf-8")
        saved_to = str(dest)
    data = {"target": plan["target"], "port": plan["port"], "section_count": len(sections), "sections": sections, "saved_path": saved_to}
    return make_envelope(
        target_path=f"ssh://{plan['target']}:{plan['port']}",
        detected_kind="elec_rpi_system_dump",
        facets={"rpi_system_dump": make_facet("rpi_system_dump", data, coverage=CoverageDeclaration.complete("root"), item_count=len(sections))},
        signatures=[make_signature("host_transports", "rpi_system_dump", {"target": plan["target"]})],
        source_mode="offline_capture",
    )


def _decode_gatt_bytes(raw: bytes) -> dict[str, Any]:
    """Decode raw GATT characteristic bytes into hex, redacted UTF-8 text (if printable), and integer hints."""
    out: dict[str, Any] = {"length": len(raw), "hex": raw[:256].hex()}
    if raw:
        txt = raw.decode("utf-8", errors="replace")
        printable = sum(1 for ch in txt if ch.isprintable() or ch in "\r\n\t")
        if printable >= max(1, int(len(txt) * 0.85)):
            clean, redactions = redact_sensitive_text(txt.rstrip("\x00"))
            out["utf8"] = clean
            if redactions:
                out["redacted_fields"] = redactions
        if len(raw) in (1, 2, 4):
            out["uint_le"] = int.from_bytes(raw, "little", signed=False)
    return out


def scan_bluetooth_devices(*, timeout_s: float = 4.0) -> dict[str, Any]:
    """Scan nearby BLE advertisements via bleak plus paired BTHPORT/BTHENUM SPP & Windows PnP Bluetooth devices."""
    base_env = discover_bluetooth_devices()
    base_data = base_env["facets"]["bluetooth_devices"]["data"]
    by_mac: dict[str, dict[str, Any]] = {}
    for row in base_data.get("devices") or ():
        mac = _normalize_bt_mac(str(row.get("address") or ""))
        if mac:
            by_mac[mac] = dict(row)

    adapters: list[dict[str, Any]] = [{"name": a, "source": "sysfs"} for a in (base_data.get("adapters") or ())]
    limitations: list[str] = []

    if sys.platform == "win32":
        ps_cmd = (
            "Get-PnpDevice -PresentOnly -Class Bluetooth | "
            "Select-Object FriendlyName,InstanceId,Status | ConvertTo-Json -Compress"
        )
        try:
            proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, timeout=6, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                raw_pnp = json.loads(proc.stdout)
                if isinstance(raw_pnp, dict):
                    raw_pnp = [raw_pnp]
                for item in raw_pnp if isinstance(raw_pnp, list) else ():
                    inst = str(item.get("InstanceId") or "")
                    fname = str(item.get("FriendlyName") or "")
                    if inst.upper().startswith("USB\\"):
                        adapters.append({"name": fname, "instance_id": inst, "status": item.get("Status"), "source": "win32_pnp"})
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            pass

    if BleakScanner is not None:
        async def _ble_discover() -> dict[str, tuple[Any, Any]]:
            return await BleakScanner.discover(timeout=max(0.5, min(float(timeout_s), 15.0)), return_adv=True)

        try:
            discovered = _run_coro(_ble_discover())
            for dev, adv in discovered.values():
                mac = _normalize_bt_mac(getattr(dev, "address", ""))
                if not mac:
                    continue
                adv_name = getattr(adv, "local_name", None) or getattr(dev, "name", None) or ""
                mfg_raw = dict(getattr(adv, "manufacturer_data", None) or {})
                mfg_ids = sorted(int(k) for k in mfg_raw.keys())
                mfg_hex = {f"0x{int(k):04X}": bytes(v).hex() for k, v in mfg_raw.items()}
                svc_uuids = [str(u).lower() for u in (getattr(adv, "service_uuids", None) or ())]
                rssi = getattr(adv, "rssi", None)
                existing = dict(by_mac.get(mac) or {})
                merged_name = adv_name or existing.get("name") or f"BLE-{mac[-5:].replace(':', '')}"
                merged_mids = sorted({*mfg_ids, *(existing.get("manufacturer_ids") or ())})
                merged_svcs = list(dict.fromkeys([*(existing.get("service_uuids") or ()), *svc_uuids]))
                ident = identify_bt_hardware(address=mac, name=merged_name, manufacturer_ids=merged_mids, service_uuids=merged_svcs)
                sources = list(dict.fromkeys([*(existing.get("discovery_sources") or ()), "bleak_ble_scan"]))
                kind = "ble+spp" if existing.get("spp_port") else ("paired+ble" if existing else "ble")
                by_mac[mac] = {
                    **existing,
                    "address": mac,
                    "name": merged_name,
                    "kind": kind,
                    "rssi": rssi if rssi is not None else existing.get("rssi"),
                    "manufacturer_ids": merged_mids,
                    "manufacturer_data_hex": mfg_hex,
                    "service_uuids": merged_svcs,
                    "resolved_services": [resolve_gatt_uuid(u) for u in merged_svcs],
                    "vendor": ident["vendor"],
                    "family": ident["family"],
                    "tools": ident["tools"],
                    "discovery_sources": sources,
                    "metadata": {**(existing.get("metadata") or {}), "tx_power": getattr(adv, "tx_power", None)},
                }
        except Exception as exc:  # pragma: no cover - OS Bluetooth radio runtime failures
            limitations.append(f"bleak BLE scan unavailable: {exc}")
    else:
        limitations.append("bleak package not installed; using OS paired-device registry only.")

    devices = sorted(
        by_mac.values(),
        key=lambda d: (0 if d.get("rssi") is not None else 1, -(int(d["rssi"]) if isinstance(d.get("rssi"), (int, float)) else -999), str(d.get("name") or "")),
    )
    data = {
        "schema": "elec_core.bt_discovery/1",
        "platform": sys.platform,
        "bleak_available": BleakScanner is not None,
        "adapters": adapters,
        "af_bluetooth_supported": base_data.get("af_bluetooth_supported", False),
        "rfcomm_supported": base_data.get("rfcomm_supported", False),
        "device_count": len(devices),
        "devices": devices,
    }
    return make_envelope(
        target_path="bluetooth_discovery",
        detected_kind="elec_bt_discovery",
        facets={"bluetooth_devices": make_facet("bluetooth_devices", data, coverage=CoverageDeclaration.complete("root"), item_count=len(devices))},
        signatures=[make_signature("host_transports", "bt_scan", {"count": len(devices), "bleak": BleakScanner is not None})],
        limitations=limitations or None,
        source_mode="offline_capture",
    )


def ble_gatt_inspect(
    address: str,
    *,
    timeout_s: float = 8.0,
    read_chars: bool = False,
    max_reads: int = 64,
) -> dict[str, Any]:
    """Connect to a BLE peripheral via bleak, enumerate GATT services/characteristics & optionally dump readable values."""
    if BleakClient is None:
        raise TargetFailure("access", "bleak package is not installed; install bleak to inspect BLE GATT services.", operation="ble_gatt_inspect")
    mac = _normalize_bt_mac(address)
    if not mac:
        raise TargetFailure("selection", f"Invalid Bluetooth address: {address!r}", operation="ble_gatt_inspect")

    async def _inspect() -> dict[str, Any]:
        services_out: list[dict[str, Any]] = []
        reads_done = 0
        async with BleakClient(mac, timeout=max(2.0, min(float(timeout_s), 20.0))) as client:
            for svc in client.services:
                suuid = str(svc.uuid).lower()
                chars_out: list[dict[str, Any]] = []
                for ch in svc.characteristics:
                    cuuid = str(ch.uuid).lower()
                    props = [str(p) for p in (getattr(ch, "properties", None) or ())]
                    c_entry: dict[str, Any] = {
                        "uuid": cuuid,
                        "description": resolve_gatt_uuid(cuuid),
                        "handle": getattr(ch, "handle", None),
                        "properties": props,
                    }
                    if read_chars and "read" in props and reads_done < max_reads:
                        reads_done += 1
                        try:
                            raw = await client.read_gatt_char(ch.uuid)
                            c_entry["value"] = _decode_gatt_bytes(bytes(raw))
                        except Exception as exc:
                            c_entry["read_error"] = str(exc)
                    chars_out.append(c_entry)
                services_out.append({
                    "uuid": suuid,
                    "description": resolve_gatt_uuid(suuid),
                    "characteristic_count": len(chars_out),
                    "characteristics": chars_out,
                })
        return {"services": services_out, "reads_done": reads_done}

    try:
        res = _run_coro(_inspect())
    except TargetFailure:
        raise
    except Exception as exc:
        raise TargetFailure("io", f"BLE GATT inspection failed on {mac}: {exc}", operation="ble_gatt_inspect") from exc

    svcs = res["services"]
    total_chars = sum(int(s["characteristic_count"]) for s in svcs)
    data = {
        "schema": "elec_core.ble_gatt/1",
        "address": mac,
        "read_chars": bool(read_chars),
        "reads_done": res["reads_done"],
        "service_count": len(svcs),
        "characteristic_count": total_chars,
        "services": svcs,
    }
    return make_envelope(
        target_path=f"ble://{mac}",
        detected_kind="elec_ble_gatt",
        facets={"ble_gatt": make_facet("ble_gatt", data, coverage=CoverageDeclaration.complete("root"), item_count=total_chars)},
        signatures=[make_signature("host_transports", "ble_gatt", {"services": len(svcs), "chars": total_chars})],
        source_mode="offline_capture",
    )


def ble_char_io(
    address: str,
    char_uuid: str,
    *,
    value_utf8: str = "",
    value_hex: str = "",
    write: bool = False,
    timeout_s: float = 8.0,
    confirm: bool = False,
) -> dict[str, Any]:
    """Read or confirm-gated write a single BLE GATT characteristic via bleak."""
    mac = _normalize_bt_mac(address)
    cuuid = str(char_uuid or "").strip().lower()
    if not mac or not cuuid:
        raise TargetFailure("selection", "Both Bluetooth address and characteristic UUID are required.", operation="ble_char_io")

    if write:
        if value_hex.strip():
            try:
                payload = bytes.fromhex(re.sub(r"\s+", "", value_hex.strip()))
            except ValueError as exc:
                raise TargetFailure("selection", f"Invalid value_hex for BLE write: {exc}", operation="ble_char_io") from exc
        else:
            payload = value_utf8.encode("utf-8")
        if not payload:
            raise TargetFailure("selection", "Provide value_utf8 or value_hex for BLE characteristic write.", operation="ble_char_io")
        if not confirm:
            return make_envelope(
                target_path=f"ble://{mac}/{cuuid}",
                detected_kind="elec_ble_char_io",
                facets={"ble_char_io": make_facet("ble_char_io", {
                    "address": mac,
                    "char_uuid": cuuid,
                    "description": resolve_gatt_uuid(cuuid),
                    "write": True,
                    "confirm_required": True,
                    "blocked": True,
                    "reason": "Writing a BLE GATT characteristic modifies peripheral state and requires confirm=True (--confirm or Arm BT Write).",
                    "payload_hex": payload[:64].hex(),
                })},
                signatures=[make_signature("host_transports", "ble_write_guard", {"char_uuid": cuuid})],
                source_mode="offline_capture",
            )
    else:
        payload = b""

    if BleakClient is None:
        raise TargetFailure("access", "bleak package is not installed; install bleak for BLE GATT read/write.", operation="ble_char_io")

    async def _char_op() -> dict[str, Any]:
        async with BleakClient(mac, timeout=max(2.0, min(float(timeout_s), 20.0))) as client:
            if write:
                await client.write_gatt_char(cuuid, payload)
                return {"written_bytes": len(payload), "payload_hex": payload[:64].hex()}
            raw = await client.read_gatt_char(cuuid)
            return {"value": _decode_gatt_bytes(bytes(raw))}

    try:
        op_res = _run_coro(_char_op())
    except Exception as exc:
        raise TargetFailure("io", f"BLE characteristic {'write' if write else 'read'} failed on {mac}/{cuuid}: {exc}", operation="ble_char_io") from exc

    data = {
        "schema": "elec_core.ble_char_io/1",
        "address": mac,
        "char_uuid": cuuid,
        "description": resolve_gatt_uuid(cuuid),
        "write": bool(write),
        **op_res,
    }
    return make_envelope(
        target_path=f"ble://{mac}/{cuuid}",
        detected_kind="elec_ble_char_io",
        facets={"ble_char_io": make_facet("ble_char_io", data, coverage=CoverageDeclaration.complete("root"), item_count=1)},
        signatures=[make_signature("host_transports", "ble_char_io", {"write": bool(write)})],
        source_mode="offline_capture",
    )


def capture_device_snapshot(
    *,
    out_dir: str | Path | None = None,
    label: str = "elec-lab-snapshot",
    demo: bool = False,
    smart_url: str = "",
    smart_adapter: str = "auto",
    bearer_token: str | None = None,
    mqtt_host: str = "",
    mqtt_port: int = 1883,
    mqtt_topic: str = "#",
    rpi_target: str = "",
    bt_address: str = "",
    bt_timeout_s: float = 3.0,
    probe_hosts: list[str] | tuple[str, ...] = (),
    auto_arp: bool = True,
    wifi_timeout_s: float = 0.8,
) -> dict[str, Any]:
    """Capture a unified hardware/network snapshot across USB, Bluetooth, Wi-Fi, Topology Map, Smart Home, MQTT & Raspberry Pi."""
    sections: dict[str, Any] = {}
    if demo:
        nmap = build_device_network_map(demo=True)
        sections["usb_devices"] = discover_usb_devices(injected_ports=())
        sections["bluetooth_devices"] = discover_bluetooth_devices(injected_devices=DEMO_BT_DEVICES)
        sections["network_map"] = nmap
    else:
        usb_env = scan_host_usb_devices()
        bt_env = scan_bluetooth_devices(timeout_s=bt_timeout_s)
        hosts = list(probe_hosts)
        if auto_arp:
            for ip in discover_lan_neighbors():
                if ip not in hosts:
                    hosts.append(ip)
        wifi_env = discover_wifi_devices(timeout_s=wifi_timeout_s, probe_hosts=hosts)
        nmap = build_device_network_map(usb_envelope=usb_env, wifi_envelope=wifi_env, bt_envelope=bt_env)
        sections["usb_devices"] = usb_env
        sections["bluetooth_devices"] = bt_env
        sections["wifi_devices"] = wifi_env
        sections["network_map"] = nmap

    if smart_url.strip():
        try:
            sections["smart_device_dump"] = extract_smart_device_dump(smart_url.strip(), adapter=smart_adapter, bearer_token=bearer_token)
        except TargetFailure as exc:
            sections["smart_device_dump"] = {"error": exc.reason}

    if mqtt_host.strip():
        try:
            sections["mqtt_snapshot"] = mqtt_interact(mqtt_host.strip(), port=int(mqtt_port), action="subscribe", topic=mqtt_topic, timeout_s=1.5)
        except TargetFailure as exc:
            sections["mqtt_snapshot"] = {"error": exc.reason}

    if rpi_target.strip():
        try:
            sections["rpi_system_dump"] = extract_rpi_system_dump(rpi_target.strip(), out_dir=out_dir)
        except TargetFailure as exc:
            sections["rpi_system_dump"] = {"error": exc.reason}

    if bt_address.strip():
        try:
            sections["ble_gatt_dump"] = ble_gatt_inspect(bt_address.strip(), read_chars=True)
        except TargetFailure as exc:
            sections["ble_gatt_dump"] = {"error": exc.reason}

    return pack_device_snapshot(sections, label=label, out_dir=out_dir)


def build_live_dashboard_host_runner() -> dict[str, Any]:
    """Bundle live host transport callbacks for injection into the pure-stdlib Browser Workbench UI."""
    return {
        "usb_scan": scan_host_usb_devices,
        "bt_scan": scan_bluetooth_devices,
        "bt_gatt": ble_gatt_inspect,
        "bt_char_io": ble_char_io,
        "bt_rfcomm": bt_rfcomm_interact,
        "discover_lan_hosts": discover_lan_neighbors,
        "serial_io": serial_transact,
        "esptool": run_esptool_action,
        "mpremote": run_mpremote_action,
        "rpi_ssh": run_rpi_ssh,
        "extract_firmware": extract_firmware_dump,
        "extract_mpremote": extract_mpremote_fs_dump,
        "extract_serial": extract_serial_dump,
        "extract_rpi_system": extract_rpi_system_dump,
        "capture_snapshot": capture_device_snapshot,
    }
