"""Wave 2 tests: Fiddler .saz, Playwright trace .zip, and aioquic qlog offline captures."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import zipfile

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
if str(HARNESS_ROOT / "_tools") not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core.data_debug_forensics import diff_api_har, inspect_web_capture  # noqa: E402
from re_core.triage import triage_target  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "dd_cli_w2",
    HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "data_debug_forensics.py",
)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def test_saz_capture_redaction_paging_and_api_diff(tmp_path: Path) -> None:
    saz_p = tmp_path / "traffic.saz"
    with zipfile.ZipFile(saz_p, "w") as zf:
        zf.writestr(
            "raw/1_c.txt",
            "GET https://user:pwsecret@api.example.test/users/42 HTTP/1.1\r\nAuthorization: Bearer super_secret_tok_123456\r\nAccept: application/json\r\n\r\n",
        )
        zf.writestr("raw/1_s.txt", "HTTP/1.1 200 OK\r\nSet-Cookie: session=abc\r\nContent-Type: application/json\r\n\r\n{}")
        zf.writestr("raw/2_c.txt", "POST https://api.example.test/items HTTP/1.1\r\n\r\n")
        zf.writestr("raw/2_s.txt", "HTTP/1.1 201 Created\r\n\r\n")

    env = inspect_web_capture(saz_p, offset=0, limit=1)
    serialized = json.dumps(env)
    assert "super_secret_tok_123456" not in serialized
    assert "pwsecret" not in serialized
    assert env["artifact"]["detected_kind"] == "saz-capture"
    assert env["facets"]["saz_summary"]["data"]["page"] == {"offset": 0, "limit": 1, "returned": 1, "total": 2, "next_offset": 1}
    assert env["facets"]["saz_sessions"]["coverage"]["status"] == "unknown"

    # api-diff accepts .saz directly
    spec_p = tmp_path / "openapi.json"
    spec_p.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/users/{id}": {"get": {}}}}), encoding="utf-8")
    diff_env = diff_api_har(spec_p, saz_p)
    assert diff_env["facets"]["api_diff"]["data"]["covered_endpoints"] == ["GET /users/{id}"]

    # Triage auto-routing
    assert triage_target(saz_p)["facets"]["routed_inspector"]["data"] == "data_debug_forensics.capture"


def test_playwright_trace_zip_slip_redaction_and_qlog(tmp_path: Path) -> None:
    pw_p = tmp_path / "trace.zip"
    with zipfile.ZipFile(pw_p, "w") as zf:
        zf.writestr("../escape.txt", "bad")
        zf.writestr(
            "trace.trace",
            "\n".join([
                json.dumps({"type": "context-options", "version": 10}),
                json.dumps({"type": "before", "class": "Page", "method": "goto", "url": "https://alice:topsecret@app.test/login"}),
                "{corrupt json line",
                json.dumps({"type": "console", "text": "Bearer ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"}),
            ]),
        )

    env = inspect_web_capture(pw_p)
    raw = json.dumps(env)
    assert "topsecret" not in raw and "ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" not in raw
    assert env["artifact"]["detected_kind"] == "playwright-trace"
    assert env["facets"]["playwright_summary"]["data"]["unsafe_paths"] == ["../escape.txt"]
    assert env["facets"]["playwright_summary"]["data"]["malformed_lines"] == 1
    assert env["facets"]["playwright_events"]["coverage"]["status"] == "partial"

    # qlog 0.3 JSON-lines
    qlog_p = tmp_path / "conn.qlog"
    qlog_p.write_text(
        "\n".join([
            json.dumps({"qlog_version": "0.3", "qlog_format": "JSON-SEQ", "trace": {"title": "quic"}}),
            json.dumps({"time": 12.5, "name": "transport:packet_sent", "data": {"header": {"packet_type": "initial"}}}),
        ]),
        encoding="utf-8",
    )
    qenv = inspect_web_capture(qlog_p)
    assert qenv["artifact"]["detected_kind"] == "qlog-capture"
    assert qenv["facets"]["qlog_summary"]["data"]["total_events"] == 1

    res = CliRunner().invoke(cli, ["capture", str(qlog_p)])
    assert res.exit_code == 0 and json.loads(res.output)["artifact"]["detected_kind"] == "qlog-capture"
