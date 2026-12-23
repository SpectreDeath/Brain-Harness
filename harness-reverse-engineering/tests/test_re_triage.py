"""Tests for _tools/re_core/triage.py, HTML brief rendering, re_triage.py CLI & ROL/facet handoff."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import zlib
from pathlib import Path

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.triage import analyze_entropy, extract_strings_and_iocs, scan_yara, triage_target

TRIAGE_SCRIPT = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "re_triage.py"

_SPEC = importlib.util.spec_from_file_location("re_triage_cli", TRIAGE_SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def test_entropy_polyglot_and_strings_redaction(tmp_path: Path) -> None:
    # Compressed pseudo-random high entropy buffer + polyglot ELF appended
    high_bytes = zlib.compress(os.urandom(4096)) + b"\x7fELF" + b"\x00" * 64
    blob_path = tmp_path / "packed_polyglot.bin"
    blob_path.write_bytes(high_bytes)

    ent = analyze_entropy(blob_path)
    assert ent["facets"]["entropy"]["data"]["overall_entropy"] >= 7.0
    assert ent["facets"]["entropy"]["data"]["packed_suspect"] is True
    assert any(p["signature"] == "elf" and p["offset"] > 0 for p in ent["facets"]["polyglots"]["data"])

    # Strings & secret redaction (GitHub token + URL + IP)
    secret_sample = tmp_path / "strings_sample.bin"
    secret_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6Q7R8"
    payload = f"https://c2.example.org/beacon\n192.168.50.10\n{secret_tok}\n<script>alert(1)</script>\n".encode("ascii")
    secret_sample.write_bytes(payload)

    s_env = extract_strings_and_iocs(secret_sample)
    raw_dump = json.dumps(s_env)
    assert secret_tok not in raw_dump
    assert "https://c2.example.org/beacon" in s_env["facets"]["strings_iocs"]["data"]["urls"]
    assert "192.168.50.10" in s_env["facets"]["strings_iocs"]["data"]["ipv4_addresses"]
    assert len(s_env["facets"]["strings_iocs"]["data"]["secret_exposure_hits"]) >= 1


def test_yara_optional_unavailable_when_missing(tmp_path: Path) -> None:
    sample = tmp_path / "plain.bin"
    sample.write_bytes(b"hello world")
    y_env = scan_yara(sample)
    ym = y_env["facets"]["yara_matches"]
    # If yara happens to be missing (or no rules given), availability MUST be explicit False with reason
    if not ym["availability"]["available"]:
        assert ym["state"] == "unknown"
        assert ym["availability"]["reason"]


def test_yara_compiles_and_matches_when_installed(tmp_path: Path) -> None:
    import pytest

    pytest.importorskip("yara")
    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"HEADER_DEMO_MARKER_12345 trailing bytes")
    rules = tmp_path / "demo.yar"
    rules.write_text('rule demo_marker { strings: $s = "DEMO_MARKER_12345" condition: $s }\n', encoding="utf-8")
    y_env = scan_yara(sample, rules_path=rules)
    ym = y_env["facets"]["yara_matches"]
    assert ym["availability"]["available"] is True
    assert len(ym["data"]) == 1
    assert any(m["rule"] == "demo_marker" for m in ym["data"])


def test_triage_autodetect_elf_directory_html_xss_and_rol_handoff(tmp_path: Path) -> None:
    elf_fixture = HARNESS_ROOT / "fixtures" / "sample_minimal.elf"
    html_out = tmp_path / "brief.html"
    t_env1 = triage_target(elf_fixture, render_html=html_out)
    from re_core.ecosystem_bridges import verify_envelope_integrity

    verify_envelope_integrity(t_env1)
    assert "html_brief" in t_env1["facets"]
    assert t_env1["facets"]["routed_inspector"]["data"] == "binary_forensics"
    assert t_env1["artifact"]["detected_kind"] in ("elf", "elf-binary", "binary-elf") or "elf" in t_env1["artifact"]["detected_kind"]
    html_text = html_out.read_text(encoding="utf-8")
    assert "Triage Brief" in html_text and "mermaid" in html_text

    # XSS escape test via crafted filename/strings
    xss_file = tmp_path / "payload.bin"
    xss_file.write_bytes(b"http://evil.example.com/<script>alert(1)</script> ")
    xss_html = tmp_path / "xss.html"
    triage_target(xss_file, render_html=xss_html)
    xss_rendered = xss_html.read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in xss_rendered

    # Directory triage (Electron marker)
    app_dir = tmp_path / "desktop_app"
    (app_dir / "resources").mkdir(parents=True)
    (app_dir / "resources" / "app.asar").write_bytes(b"\x04\x00\x00\x00")
    d_env = triage_target(app_dir)
    assert d_env["artifact"]["detected_kind"] == "directory-triage"
    assert "electron_asar" in d_env["facets"]["desktop_frameworks"]["data"]

    # Verify standalone triage envelopes without Prime ROL/facet adapters
    t_env2 = triage_target(HARNESS_ROOT / "fixtures" / "sample_minimal.wasm")
    assert t_env1["evidence_id"].startswith("ev:")
    assert t_env2["evidence_id"].startswith("ev:")

    # CLI check
    runner = CliRunner()
    cli_res = runner.invoke(cli, ["triage", str(elf_fixture)])
    assert cli_res.exit_code == 0, cli_res.output


def test_entropy_and_strings_caps_emit_partial_coverage_with_omitted_counts(tmp_path: Path) -> None:
    from re_core.io_guard import Budgets
    from re_core.triage import analyze_entropy, extract_strings_and_iocs

    # Entropy window cap: window_size=64 -> limit=64*512=32768 bytes
    big_p = tmp_path / "big.bin"
    big_p.write_bytes(b"A" * 40_000)
    ent_env = analyze_entropy(big_p, window_size=64)
    ent_f = ent_env["facets"]["entropy"]
    assert ent_f["data"]["windows_truncated"] is True
    assert ent_f["data"]["bytes_not_windowed"] == 40_000 - (64 * 512)
    assert ent_f["coverage"]["status"] == "partial"
    assert ent_f["coverage"]["absence_claimable"] is False

    # Strings cap: 20 unique strings with max_records=5 -> partial + omitted_strings == 15
    str_p = tmp_path / "many_strings.bin"
    str_p.write_bytes(b"\x00".join(f"STR_TOKEN_{i:04d}".encode("ascii") for i in range(20)))
    s_env = extract_strings_and_iocs(str_p, budgets=Budgets(max_records=5))
    s_f = s_env["facets"]["strings_iocs"]
    assert s_f["data"]["strings_truncated"] is True
    assert s_f["data"]["omitted_strings"] == 15
    assert s_f["coverage"]["status"] == "partial"
    assert s_f["coverage"]["omitted_count"] >= 15
    assert s_f["coverage"]["absence_claimable"] is False
