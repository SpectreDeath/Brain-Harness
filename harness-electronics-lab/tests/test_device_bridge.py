"""Tests for USB/Serial VID:PID discovery, mDNS/SSDP, MQTT, REST smart devices, WebREPL & RPi SSH planner."""

from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
from pathlib import Path
import socket
import struct
import sys
import threading
from types import ModuleType
from typing import Any

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "electronics-bench-architect" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from elec_core import device_bridge  # noqa: E402
from elec_core.io_guard import TargetFailure  # noqa: E402


def _load_cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location("elec_cli_dev_test", SCRIPTS_DIR / "elec_cli.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["elec_cli_dev_test"] = mod
    spec.loader.exec_module(mod)
    return mod


def _build_mock_mdns_response() -> bytes:
    """Construct a valid compressed DNS-SD mDNS packet advertising an ESPHome node."""
    def _lbl(name: str) -> bytes:
        return b"".join(bytes([len(p)]) + p.encode("utf-8") for p in name.split(".")) + b"\x00"

    hdr = struct.pack("!HHHHHH", 0, 0x8400, 0, 4, 0, 0)
    svc = "_esphome._tcp.local"
    inst = "esp-sensor._esphome._tcp.local"
    host = "esp-sensor.local"
    txt = b"\x0bboard=esp32"

    r_ptr = _lbl(svc) + struct.pack("!HHI", 12, 1, 120) + struct.pack("!H", len(_lbl(inst))) + _lbl(inst)
    r_srv = _lbl(inst) + struct.pack("!HHI", 33, 1, 120) + struct.pack("!HHHH", 6 + len(_lbl(host)), 0, 0, 6053) + _lbl(host)
    r_txt = _lbl(inst) + struct.pack("!HHI", 16, 1, 120) + struct.pack("!H", len(txt)) + txt
    r_a = _lbl(host) + struct.pack("!HHIH", 1, 1, 120, 4) + socket.inet_aton("192.168.1.77")
    return hdr + r_ptr + r_srv + r_txt + r_a


def test_usb_discovery_and_mdns_ssdp_tcp_wifi_scan() -> None:
    usb_env = device_bridge.discover_usb_devices(
        injected_ports=[
            {"port": "COM4", "pnp_id": "USB\\VID_303A&PID_1001\\ABC"},
            {"port": "COM5", "pnp_id": "USB\\VID_10C4&PID_EA60\\DEF"},
            {"port": "/dev/ttyACM0", "pnp_id": "USB\\VID_2E8A&PID_0005\\PICO"},
        ]
    )
    devs = usb_env["facets"]["usb_devices"]["data"]["devices"]
    assert len(devs) == 3
    by_port = {d["port"]: d for d in devs}
    assert by_port["COM4"]["family"] == "esp32" and "esptool" in by_port["COM4"]["tools"]
    assert by_port["COM5"]["chip"] == "CP2102/CP2104 UART"
    assert by_port["/dev/ttyACM0"]["family"] == "raspberry_pi_pico"

    # Verify mDNS query & response decoding + SSDP + real loopback TCP port probe
    q_pkt = device_bridge.build_mdns_query(["_esphome._tcp.local"])
    assert b"_esphome" in q_pkt

    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.bind(("127.0.0.1", 0))
    srv_sock.listen(1)
    tcp_port = srv_sock.getsockname()[1]

    ssdp_pkt = (
        b"HTTP/1.1 200 OK\r\n"
        b"LOCATION: http://192.168.1.1:1900/desc.xml\r\n"
        b"SERVER: Linux/5.15 UPnP/1.0\r\n"
        b"ST: upnp:rootdevice\r\n"
        b"USN: uuid:demo-gateway\r\n\r\n"
    )
    wifi_env = device_bridge.discover_wifi_devices(
        injected_mdns_packets=[(_build_mock_mdns_response(), "192.168.1.77")],
        injected_ssdp_packets=[(ssdp_pkt, "192.168.1.1")],
        probe_hosts=["127.0.0.1"],
        ports=[tcp_port],
    )
    srv_sock.close()

    wdata = wifi_env["facets"]["wifi_devices"]["data"]
    assert wdata["device_count"] == 3
    by_ip = {d["ip"]: d for d in wdata["devices"]}
    assert 6053 in by_ip["192.168.1.77"]["ports"]
    assert by_ip["192.168.1.77"]["metadata"]["board"] == "esp32"
    assert "ssdp" in by_ip["192.168.1.1"]["discovery_sources"]
    assert tcp_port in by_ip["127.0.0.1"]["ports"]


def test_mqtt_webrepl_smart_device_and_rpi_ssh_safety_gates() -> None:
    # 1. Confirm gates on MQTT publish & WebREPL
    mq_refused = device_bridge.mqtt_interact("127.0.0.1", action="publish", topic="home/relay", payload="ON", confirm=False)
    assert mq_refused["facets"]["mqtt"]["data"]["confirm_required"] is True

    wr_refused = device_bridge.webrepl_exec("127.0.0.1", command="machine.reset()", confirm=False)
    assert wr_refused["facets"]["webrepl"]["data"]["confirm_required"] is True

    # 2. Live loopback MQTT mock broker testing subscribe & confirmed publish
    received_topics: list[str] = []
    broker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    broker.bind(("127.0.0.1", 0))
    broker.listen(4)
    b_port = broker.getsockname()[1]

    def _serve_mqtt() -> None:
        for _ in range(2):
            conn, _ = broker.accept()
            try:
                conn.recv(256)  # CONNECT
                conn.sendall(b"\x20\x02\x00\x00")  # CONNACK rc=0
                pkt = conn.recv(256)
                if pkt and (pkt[0] & 0xF0) == 0x80:  # SUBSCRIBE -> send SUBACK + sample PUBLISH
                    conn.sendall(b"\x90\x03\x00\x01\x00")
                    conn.sendall(device_bridge.mqtt_build_publish("esp32/temp", '{"c":24.5}'))
                elif pkt and (pkt[0] & 0xF0) == 0x30:
                    pub = device_bridge.mqtt_parse_publish(pkt[2:])
                    received_topics.append(f"{pub['topic']}={pub['payload']}")
            finally:
                conn.close()

    t_mq = threading.Thread(target=_serve_mqtt, daemon=True)
    t_mq.start()

    sub_res = device_bridge.mqtt_interact("127.0.0.1", port=b_port, action="subscribe", topic="esp32/#", timeout_s=0.4, max_messages=1)
    assert sub_res["facets"]["mqtt"]["data"]["messages"][0]["topic"] == "esp32/temp"

    pub_res = device_bridge.mqtt_interact("127.0.0.1", port=b_port, action="publish", topic="esp32/led", payload="ON", confirm=True)
    t_mq.join(timeout=3)
    broker.close()
    assert pub_res["facets"]["mqtt"]["data"]["executed"] is True
    assert "esp32/led=ON" in received_topics

    # 3. Live loopback Smart Device REST server + confirm gate & token redaction
    class _SmartHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/json/info":
                body = json.dumps({"ver": "0.14.0", "name": "WLED-Bench", "leds": {"count": 30}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            body = json.dumps({"on": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer(("127.0.0.1", 0), _SmartHandler)
    h_port = httpd.server_address[1]
    t_http = threading.Thread(target=httpd.serve_forever, daemon=True)
    t_http.start()
    try:
        auto_res = device_bridge.smart_device_call(f"http://127.0.0.1:{h_port}")["facets"]["smart_device"]["data"]
        assert auto_res["adapter"] == "wled" and auto_res["response"]["name"] == "WLED-Bench"

        guarded_post = device_bridge.smart_device_call(f"http://127.0.0.1:{h_port}", endpoint="/json/state", method="POST", payload={"on": True}, confirm=False)
        assert guarded_post["facets"]["smart_device"]["data"]["confirm_required"] is True

        exec_post = device_bridge.smart_device_call(f"http://127.0.0.1:{h_port}", endpoint="/json/state", method="POST", payload={"on": True}, bearer_token="secret-tok-123", confirm=True)
        assert exec_post["facets"]["smart_device"]["data"]["http_status"] == 200
        assert "secret-tok-123" not in json.dumps(exec_post)
    finally:
        httpd.shutdown()
        httpd.server_close()

    # 4. Live loopback WebSocket WebREPL server
    ws_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ws_srv.bind(("127.0.0.1", 0))
    ws_srv.listen(1)
    ws_port = ws_srv.getsockname()[1]

    def _serve_ws() -> None:
        conn, _ = ws_srv.accept()
        try:
            req = conn.recv(2048).decode("utf-8")
            key_line = [ln for ln in req.splitlines() if ln.lower().startswith("sec-websocket-key:")][0]
            key = key_line.split(":", 1)[1].strip()
            accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode("ascii")
            conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode("ascii"))
            conn.recv(512)
            msg = b"esp32 micropython"
            conn.sendall(bytes([0x81, len(msg)]) + msg)
        finally:
            conn.close()

    t_ws = threading.Thread(target=_serve_ws, daemon=True)
    t_ws.start()
    wr_res = device_bridge.webrepl_exec("127.0.0.1", port=ws_port, command="print(sys.platform)", confirm=True)
    t_ws.join(timeout=3)
    ws_srv.close()
    assert "esp32 micropython" in wr_res["facets"]["webrepl"]["data"]["output"]

    # 5. RPi SSH planner validates shell metacharacters & builds read-only vs custom plan
    plan = device_bridge.build_rpi_ssh_plan("pi@raspberrypi.local", preset="vcgencmd")
    assert plan["readonly"] is True and "vcgencmd" in plan["remote_command"]
    with pytest.raises(TargetFailure) as ssh_exc:
        device_bridge.build_rpi_ssh_plan("pi@host;rm -rf /")
    assert ssh_exc.value.failure_kind == "selection"

    # 6. Network Map topology builder & SVG export + CLI smoke
    nmap_demo = device_bridge.build_device_network_map(demo=True)
    nm_data = nmap_demo["facets"]["network_map"]["data"]
    assert nm_data["usb_count"] == 3 and nm_data["wifi_count"] == 5
    nodes_by_id = {n["id"]: n for n in nm_data["nodes"]}
    assert any(a["id"] == "esptool_chip" for a in nodes_by_id["usb:COM4"]["nav_actions"])
    assert any(a["id"] == "rpi_ssh" for a in nodes_by_id["wifi:192.168.1.20"]["nav_actions"])
    svg_txt = device_bridge.render_network_map_svg(nmap_demo)
    assert svg_txt.startswith("<svg") and "192.168.1.20" in svg_txt

    runner = CliRunner()
    cli_mod = _load_cli()
    assert runner.invoke(cli_mod.cli, ["device-tools"]).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["usb-scan"]).exit_code == 0
    assert runner.invoke(cli_mod.cli, ["wifi-scan", "--no-arp", "--timeout", "0.2"]).exit_code == 0
    svg_out = HARNESS_ROOT / "tests" / "_tmp_map_smoke.svg"
    try:
        map_res = runner.invoke(cli_mod.cli, ["device-map", "--demo", "--svg", str(svg_out)])
        assert map_res.exit_code == 0 and svg_out.is_file()
    finally:
        svg_out.unlink(missing_ok=True)


def test_firmware_inspection_rpi_dump_smart_backup_and_snapshot(tmp_path: Path) -> None:
    # 1. Synthetic Espressif flash dump with 0xE9 bootloader header + 0xAA50 partition table
    buf = bytearray(b"\xff" * 0x9000)
    buf[0x1000 : 0x1000 + 8] = b"\xe9\x04\x02\x20\x20\x05\x08\x40"  # ESP32 DIO 4MB entry 0x40080520
    buf[0x1040 : 0x1040 + 34] = b"ESP-IDF v5.2.1 secret_key=abcdef99"
    # Partition entry 1: nvs (data/nvs @ 0x9000 size 0x6000)
    buf[0x8000 : 0x8020] = struct.pack("<2sBBII16sI", b"\xaa\x50", 0x01, 0x02, 0x9000, 0x6000, b"nvs\x00" + b"\x00" * 12, 0)
    # Partition entry 2: app0 (app/ota_0 @ 0x10000 size 0x140000)
    buf[0x8020 : 0x8040] = struct.pack("<2sBBII16sI", b"\xaa\x50", 0x00, 0x10, 0x10000, 0x140000, b"app0\x00" + b"\x00" * 11, 0)
    buf[0x8040 : 0x8042] = b"\xeb\xeb"

    fw_file = tmp_path / "esp32_dump.bin"
    fw_file.write_bytes(bytes(buf))
    fw_env = device_bridge.inspect_firmware_image(fw_file)
    fwd = fw_env["facets"]["firmware_dump"]["data"]
    assert fwd["verdict"] == "valid_espressif_dump"
    assert fwd["esp_image_headers"][0]["spi_mode"] == "DIO" and fwd["esp_image_headers"][0]["flash_size"] == "4MB"
    assert [p["name"] for p in fwd["partition_table"]] == ["nvs", "app0"]
    assert "abcdef99" not in " ".join(fwd["ascii_strings_preview"])

    # 2. Parse RPi multi-section SSH dump + secret redaction
    raw_rpi = (
        "<<<SECTION:SYSINFO>>>\nLinux rpi5 6.6.0\n<<<SECTION:VCGENCMD>>>\ntemp=48.2'C\n"
        "<<<SECTION:I2C>>>\n/dev/i2c-1\napi_key=should_not_leak_999\n"
    )
    secs = device_bridge.parse_rpi_system_dump_output(raw_rpi)
    assert secs["SYSINFO"] == "Linux rpi5 6.6.0" and "48.2" in secs["VCGENCMD"]
    assert "should_not_leak_999" not in secs["I2C"]

    # 3. Smart-Device config dump against loopback server + recursive secret redaction + Snapshot Pack + CLIs
    class _DumpHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            payloads = {
                "/json/info": {"ver": "0.14.0", "name": "WLED-Test"},
                "/json/state": {"on": True, "bri": 128, "wifi_psk": "topsecret123"},
                "/json/presets": {"1": {"n": "Warm"}},
            }
            data = payloads.get(self.path)
            if data is None:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    httpd = HTTPServer(("127.0.0.1", 0), _DumpHandler)
    h_port = httpd.server_address[1]
    t_http = threading.Thread(target=httpd.serve_forever, daemon=True)
    t_http.start()
    try:
        sd_dump = device_bridge.extract_smart_device_dump(f"http://127.0.0.1:{h_port}")
    finally:
        httpd.shutdown()
        httpd.server_close()

    sd_data = sd_dump["facets"]["smart_device_dump"]["data"]
    assert sd_data["adapter"] == "wled" and sd_data["endpoint_count"] == 3
    assert "topsecret123" not in json.dumps(sd_data)

    snap_dir = tmp_path / "snap_out"
    snap = device_bridge.pack_device_snapshot({"firmware": fw_env, "smart": sd_dump}, out_dir=snap_dir)
    sdata = snap["facets"]["device_snapshot"]["data"]
    assert sdata["snapshot_id"].startswith("snap:") and (snap_dir / "snapshot_manifest.json").is_file()

    runner = CliRunner()
    cli_mod = _load_cli()
    cli_fw = runner.invoke(cli_mod.cli, ["dump-firmware", "--inspect-file", str(fw_file)])
    assert cli_fw.exit_code == 0 and json.loads(cli_fw.output)["facets"]["firmware_dump"]["data"]["verdict"] == "valid_espressif_dump"
    cli_snap = runner.invoke(cli_mod.cli, ["snapshot", "--demo", "--out-dir", str(tmp_path / "cli_snap")])
    assert cli_snap.exit_code == 0 and (tmp_path / "cli_snap" / "snapshot_manifest.json").is_file()


def test_bluetooth_discovery_rfcomm_and_3bus_network_map(tmp_path: Path) -> None:
    """Verify Bluetooth SIG UUID resolution, injected BLE/SPP discovery, guarded RFCOMM sockets, 3-bus map & CLI."""
    assert device_bridge.resolve_gatt_uuid("181a") == "Environmental Sensing"
    assert device_bridge.resolve_gatt_uuid("00002a6e-0000-1000-8000-00805f9b34fb") == "Temperature"
    assert device_bridge.resolve_gatt_uuid("6e400001-b5a3-f393-e0a9-e50e24dcca9e").startswith("Nordic UART")

    ident = device_bridge.identify_bt_hardware(address="aabbcc112233", name="ESP32-Lab", manufacturer_ids=[0x02E5])
    assert ident["address"] == "AA:BB:CC:11:22:33"
    assert ident["vendor"] == "Espressif Systems" and ident["family"] == "esp32_ble"

    bt_env = device_bridge.discover_bluetooth_devices(injected_devices=device_bridge.DEMO_BT_DEVICES)
    bdata = bt_env["facets"]["bluetooth_devices"]["data"]
    assert bdata["device_count"] == 2
    assert bdata["devices"][0]["vendor"] == "Espressif Systems"
    assert bdata["devices"][1]["spp_port"] == "COM9"

    # RFCOMM TX blocked without confirm=True
    rf_guard = device_bridge.bt_rfcomm_interact("AA:BB:CC:11:22:33", send_data="AT\r\n", confirm=False)
    assert rf_guard["facets"]["bt_rfcomm"]["data"]["confirm_required"] is True

    # RFCOMM read/write via injectable stdlib socket factory + secret redaction
    class _FakeRfcommSocket:
        def __init__(self) -> None:
            self.sent = b""
            self.connected: tuple[str, int] | None = None
            self.chunks = [b"OK+TEMP=24.6C password=supersecret42\n", b""]

        def settimeout(self, t: float) -> None:
            return

        def connect(self, addr: tuple[str, int]) -> None:
            self.connected = addr

        def sendall(self, data: bytes) -> None:
            self.sent += data

        def recv(self, n: int) -> bytes:
            return self.chunks.pop(0) if self.chunks else b""

        def close(self) -> None:
            return

    fake_sock = _FakeRfcommSocket()
    rf_ok = device_bridge.bt_rfcomm_interact(
        "dd:ee:ff:44:55:66",
        channel=1,
        send_data="AT+READ\r\n",
        confirm=True,
        _socket_factory=lambda *a: fake_sock,
    )
    rf_data = rf_ok["facets"]["bt_rfcomm"]["data"]
    assert fake_sock.connected == ("DD:EE:FF:44:55:66", 1)
    assert fake_sock.sent == b"AT+READ\r\n"
    assert rf_data["tx_bytes"] == 9 and "OK+TEMP=24.6C" in rf_data["rx_text"]
    assert "supersecret42" not in rf_data["rx_text"]

    # 3-bus USB + Bluetooth + Wi-Fi Demo Topology Map & SVG
    nmap = device_bridge.build_device_network_map(demo=True)
    ndata = nmap["facets"]["network_map"]["data"]
    assert ndata["usb_count"] == 3 and ndata["bt_count"] == 2 and ndata["wifi_count"] == 5
    node_ids = {n["id"] for n in ndata["nodes"]}
    assert {"host:workstation", "bus:usb_serial", "bus:bluetooth", "bus:wifi_lan", "bt:AA:BB:CC:11:22:33", "bt:DD:EE:FF:44:55:66"} <= node_ids
    assert any(e["relation"] == "BLE_PROXY_BRIDGE" for e in ndata["edges"])

    svg = device_bridge.render_network_map_svg(nmap)
    assert "#f0883e" in svg and "ESP32-Env-BLE" in svg and "nRF52-UART-Bridge" in svg

    runner = CliRunner()
    cli_mod = _load_cli()
    cli_rf_guard = runner.invoke(cli_mod.cli, ["bt-rfcomm", "DD:EE:FF:44:55:66", "--send", "AT"])
    assert cli_rf_guard.exit_code == 0 and json.loads(cli_rf_guard.output)["facets"]["bt_rfcomm"]["data"]["confirm_required"] is True
    cli_ch_guard = runner.invoke(cli_mod.cli, ["bt-char", "AA:BB:CC:11:22:33", "2a00", "--write-utf8", "hi"])
    assert cli_ch_guard.exit_code == 0 and json.loads(cli_ch_guard.output)["facets"]["ble_char_io"]["data"]["confirm_required"] is True
    cli_dm = runner.invoke(cli_mod.cli, ["device-map", "--demo"])
    assert cli_dm.exit_code == 0 and json.loads(cli_dm.output)["facets"]["network_map"]["data"]["bt_count"] == 2


def test_smart_device_blocks_metadata_dns_and_cross_host_auth_redirect() -> None:
    from unittest.mock import patch
    import urllib.request

    # 1. Literal link-local / cloud metadata IPs and hostnames refused
    for bad in (
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.10.20/",
        "http://metadata.google.internal/",
        "http://0.0.0.0/",
    ):
        with pytest.raises(device_bridge.TargetFailure) as exc:
            device_bridge._check_smart_device_target(bad)
        assert exc.value.failure_kind == "access"

    # 2. Hostname resolving to link-local/metadata IP refused
    with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.169.254", 80))]):
        with pytest.raises(device_bridge.TargetFailure) as exc_dns:
            device_bridge._check_smart_device_target("http://smart-bulb.local/")
        assert exc_dns.value.failure_kind == "access"

    # 3. Cross-host redirect carrying Authorization refused
    handler = device_bridge._SafeSmartDeviceRedirect("192.168.1.50", True)
    req = urllib.request.Request("http://192.168.1.50/api/status", headers={"Authorization": "Bearer tok"})
    with pytest.raises(device_bridge.TargetFailure) as exc_redir:
        handler.redirect_request(req, None, 302, "Found", {}, "http://evil.example/steal")
    assert exc_redir.value.failure_kind == "access"

    # 4. RFC1918 LAN target allowed (LAN-by-design trust boundary)
    parsed_lan = device_bridge._check_smart_device_target("http://192.168.1.50:8123/api/")
    assert parsed_lan.hostname == "192.168.1.50"
