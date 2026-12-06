"""Tests for the loopback-confined Electronics Workbench browser dashboard and REST APIs."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
from typing import Any
import urllib.error
import urllib.request

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
sys.path.insert(0, str(TOOLS_DIR))

from elec_core.dashboard import create_dashboard_server  # noqa: E402
from elec_core.io_guard import TargetFailure  # noqa: E402


def _http_json(url: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_electronics_dashboard_loopback_and_all_api_endpoints() -> None:
    # 1. Non-loopback host binding must be refused with TargetFailure("access")
    with pytest.raises(TargetFailure) as exc_info:
        create_dashboard_server(HARNESS_ROOT, host="0.0.0.0", port=0)
    assert exc_info.value.failure_kind == "access"

    # 2. Spin up real loopback server on ephemeral port (0)
    srv = create_dashboard_server(HARNESS_ROOT, host="127.0.0.1", port=0)
    host, port = srv.server_address[:2]
    base = f"http://{host}:{port}"
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        # GET / serves standalone dark-mode HTML workbench
        with urllib.request.urlopen(base + "/", timeout=10) as html_resp:
            assert html_resp.status == 200
            html_body = html_resp.read().decode("utf-8")
            assert "harness-electronics-lab UI" in html_body
            assert "/api/simulate" in html_body and "/api/mosfet-check" in html_body

        # GET /api/overview & /api/resources
        code, ov = _http_json(base + "/api/overview")
        assert code == 200 and ov["resource_count"] == 11 and "rc_lowpass" in ov["circuit_presets"]

        code, res = _http_json(base + "/api/resources?free_only=1&no_signup_only=1")
        assert code == 200 and res["facets"]["video_resources"]["data"]["matched_count"] >= 5

        # POST /api/simulate (RC lowpass + ERC trap) & /api/spice
        rc_circuit = ov["circuit_presets"]["rc_lowpass"]["circuit"]
        code, sim = _http_json(base + "/api/simulate", method="POST", body={"circuit": rc_circuit, "probe_node": "vout"})
        assert code == 200 and sim["erc_passed"] is True
        assert 1500.0 <= sim["ac"]["facets"]["ac_bode"]["data"]["cutoff_3db_hz"] <= 1700.0
        assert sim["transient"]["facets"]["transient_scope"]["data"]["v_final"] > 4.9

        trap_circuit = ov["circuit_presets"]["led_erc_trap"]["circuit"]
        code, sim_trap = _http_json(base + "/api/simulate", method="POST", body={"circuit": trap_circuit, "probe_node": "vcc5"})
        assert code == 200
        trap_data = sim_trap["erc"]["facets"]["erc_audit"]["data"]
        assert trap_data["warning_count"] >= 2
        assert "led_current_limit" in {i["rule"] for i in trap_data["issues"]}

        code, sp = _http_json(base + "/api/spice", method="POST", body={"circuit": rc_circuit})
        assert code == 200 and "R1 vin vout 1000.0" in sp["spice"]

        # POST /api/smd-decode, /api/logic-check, /api/mosfet-check, /api/calc, /api/cross-ref
        code, smd = _http_json(base + "/api/smd-decode", method="POST", body={"marking": "01C", "kind": "auto"})
        assert code == 200 and smd["facets"]["smd_decode"]["data"]["ohms"] == 10_000.0

        code, bands = _http_json(base + "/api/smd-decode", method="POST", body={"marking": "brown,black,red,gold", "kind": "bands"})
        assert code == 200 and bands["facets"]["resistor_bands"]["data"]["ohms"] == 1000.0

        code, lvl = _http_json(base + "/api/logic-check", method="POST", body={"driver": "5V_CMOS", "receiver": "3V3_CMOS", "bus": "i2c"})
        assert code == 200 and lvl["facets"]["logic_compatibility"]["data"]["compatible"] is False

        code, fet_bad = _http_json(base + "/api/mosfet-check", method="POST", body={"part": "IRF540N", "v_drive": 3.3, "i_load_a": 2.0})
        assert code == 200 and fet_bad["facets"]["mosfet_gate_drive"]["data"]["safe"] is False

        code, fet_ok = _http_json(base + "/api/mosfet-check", method="POST", body={"part": "AO3400A", "v_drive": 3.3, "i_load_a": 2.0})
        assert code == 200 and fet_ok["facets"]["mosfet_gate_drive"]["data"]["safe"] is True

        code, calc = _http_json(base + "/api/calc", method="POST", body={"calc_kind": "trace_width", "params": {"current_a": 2.0}})
        assert code == 200 and calc["facets"]["calculation"]["data"]["width_mm"] > 0

        code, xref = _http_json(base + "/api/cross-ref", method="POST", body={"query": "AMS1117"})
        assert code == 200 and xref["facets"]["cross_reference"]["data"]["match_count"] >= 1

        # POST /api/em-physics, /api/multiview-sync, /api/bom-dfm, /api/pipeline
        code, mot = _http_json(base + "/api/em-physics", method="POST", body={"model": "induction_motor", "params": {"freq_hz": 60, "poles": 4, "slip": 0.04}})
        assert code == 200 and mot["facets"]["em_physics"]["data"]["rotor_rpm"] == 1728.0

        code, mv = _http_json(base + "/api/multiview-sync", method="POST", body={"views": ov["multiview_sample"]})
        assert code == 200 and mv["facets"]["multiview_sync"]["data"]["views_synchronized"] is True

        code, dfm = _http_json(base + "/api/bom-dfm", method="POST", body={"spec": ov["bom_dfm_sample"]})
        assert code == 200 and dfm["facets"]["bom_dfm"]["data"]["dfm_passed"] is True

        code, pipe = _http_json(base + "/api/pipeline", method="POST", body={})
        assert code == 200 and pipe["bundle_id"].startswith("elecb:") and pipe["matched_count"] == pipe["envelope_count"]

        # GET /api/device-tools & POST /api/usb-scan, /api/wifi-scan, /api/mqtt, /api/webrepl, /api/rpi-ssh
        code, tools = _http_json(base + "/api/device-tools")
        assert code == 200 and tools["facets"]["device_tools"]["data"]["tool_count"] >= 12

        code, usb = _http_json(base + "/api/usb-scan", method="POST", body={})
        assert code == 200 and "usb_devices" in usb["facets"]

        code, bt_scan = _http_json(base + "/api/bt-scan", method="POST", body={})
        assert code == 200 and "bluetooth_devices" in bt_scan["facets"]

        code, bt_rf_guard = _http_json(base + "/api/bt-rfcomm", method="POST", body={"address": "AA:BB:CC:11:22:33", "send_data": "AT"})
        assert code == 200 and bt_rf_guard["facets"]["bt_rfcomm"]["data"]["confirm_required"] is True

        code, wifi = _http_json(base + "/api/wifi-scan", method="POST", body={"timeout_s": 0.2, "auto_arp": False, "probe_hosts": ["127.0.0.1"]})
        assert code == 200 and "wifi_devices" in wifi["facets"]

        code, nmap_demo = _http_json(base + "/api/network-map", method="POST", body={"demo": True})
        assert code == 200
        nm_data = nmap_demo["network_map"]["facets"]["network_map"]["data"]
        assert nm_data["demo"] is True and nm_data["usb_count"] == 3 and nm_data["bt_count"] == 2 and nm_data["wifi_count"] == 5

        code, nmap_live = _http_json(base + "/api/network-map", method="POST", body={"demo": False, "timeout_s": 0.2, "auto_arp": False, "probe_hosts": ["127.0.0.1"]})
        assert code == 200 and nmap_live["network_map"]["facets"]["network_map"]["data"]["node_count"] >= 3

        code, snap = _http_json(base + "/api/extract", method="POST", body={"mode": "workbench_snapshot", "demo": True})
        assert code == 200 and snap["facets"]["device_snapshot"]["data"]["snapshot_id"].startswith("snap:")

        bin_tmp = HARNESS_ROOT / "tests" / "_tmp_fw_ui_test.bin"
        bin_tmp.write_bytes(b"\xe9\x04\x02\x20\x20\x05\x08\x40ESP-IDF-v5.2" + b"\xff" * 64)
        try:
            code, fwi = _http_json(base + "/api/extract", method="POST", body={"mode": "firmware_inspect", "target": str(bin_tmp)})
            assert code == 200 and fwi["facets"]["firmware_dump"]["data"]["verdict"] == "valid_espressif_dump"
        finally:
            bin_tmp.unlink(missing_ok=True)

        code, mq_guard = _http_json(base + "/api/mqtt", method="POST", body={"host": "127.0.0.1", "action": "publish", "topic": "test/led", "payload": "ON"})
        assert code == 200 and mq_guard["facets"]["mqtt"]["data"]["confirm_required"] is True

        code, wr_guard = _http_json(base + "/api/webrepl", method="POST", body={"host": "127.0.0.1", "command": "print(1)"})
        assert code == 200 and wr_guard["facets"]["webrepl"]["data"]["confirm_required"] is True

        code, rpi = _http_json(base + "/api/rpi-ssh", method="POST", body={"target": "pi@127.0.0.1", "preset": "vcgencmd"})
        assert code == 200 and rpi["plan"]["preset"] == "vcgencmd"

        # Malformed request -> HTTP 400 structured TargetFailure
        code, bad = _http_json(base + "/api/calc", method="POST", body={"calc_kind": "led_resistor", "params": "not_an_object"})
        assert code == 400 and bad["failure_kind"] == "malformed"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
