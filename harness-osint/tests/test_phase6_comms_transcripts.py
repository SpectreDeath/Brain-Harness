"""Phase 6 tests: YouTube/WebVTT/SRT transcript intelligence, RFC 5322 .eml hop tracing & RFC 4880 PGP keys."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
from types import ModuleType

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from osint_core import comms_forensics, entity_pivots, transcript_intel, triage  # noqa: E402
from osint_core.io_guard import TargetFailure  # noqa: E402


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _pgp_old_packet(tag: int, body: bytes) -> bytes:
    n = len(body)
    if n < 256:
        return bytes([0x80 | (tag << 2) | 0, n]) + body
    return bytes([0x80 | (tag << 2) | 1]) + struct.pack(">H", n) + body


def _build_synthetic_pgp_armor(uid_text: str) -> tuple[str, str]:
    # RFC 4880 v4 RSA Public-Key Packet (ver=4, time=1700000000, algo=1 RSA, n+e MPIs)
    pub_body = struct.pack(">BIB", 4, 1700000000, 1) + b"\x00\x08\xab" + b"\x00\x11\x01\x00\x01"
    expected_fpr = hashlib.sha1(b"\x99" + struct.pack(">H", len(pub_body)) + pub_body).hexdigest().upper()
    blob = _pgp_old_packet(6, pub_body) + _pgp_old_packet(13, uid_text.encode("utf-8"))
    b64 = base64.b64encode(blob).decode("ascii")
    armor = f"-----BEGIN PGP PUBLIC KEY BLOCK-----\n\n{b64}\n-----END PGP PUBLIC KEY BLOCK-----\n"
    return armor, expected_fpr


def test_transcripts_youtube_vtt_srt_and_unavailable(tmp_path: Path) -> None:
    yt_p = tmp_path / "yt.json"
    yt_p.write_text(json.dumps({
        "status": "ok",
        "video_id": "dQw4w9WgXcQ",
        "captions_available": True,
        "transcript": [
            {"text": "ALICE: Check https://osint.example.org/data Authorization: Bearer secret123456", "start": 12.5, "duration": 3.0},
            {"text": "We mention Acme Holdings again", "start": 25.0, "duration": 2.5},
        ],
    }), encoding="utf-8")
    env_yt = transcript_intel.inspect_transcript(yt_p, keyword="Acme")
    tr = env_yt["facets"]["transcript"]["data"]
    assert tr["speakers"] == ["ALICE"]
    assert tr["mentioned_domains"] == ["osint.example.org"]
    assert tr["keyword_hits"][0]["citation"] == "[t=25.0s]"
    assert "secret123456" not in json.dumps(env_yt)
    assert triage.triage_target(yt_p)["artifact"]["detected_kind"] == "osint_transcript"

    yt_err = tmp_path / "yt_err.json"
    yt_err.write_text(json.dumps({"status": "error", "video_id": "abc", "captions_available": False, "error_code": "TRANSCRIPTS_DISABLED", "error": "Disabled"}), encoding="utf-8")
    env_err = transcript_intel.inspect_transcript(yt_err)
    assert env_err["facets"]["transcript"]["state"] == "unknown"

    vtt_p = tmp_path / "hearing.vtt"
    vtt_p.write_text("WEBVTT\n\n00:01:02.500 --> 00:01:05.000\n<c>CHAIR: Review https://example.gov/bill</c>\n", encoding="utf-8")
    env_vtt = transcript_intel.inspect_transcript(vtt_p)
    assert env_vtt["facets"]["transcript"]["data"]["segments"][0]["start_s"] == 62.5
    assert triage.triage_target(vtt_p)["facets"]["transcript"]["data"]["mentioned_domains"] == ["example.gov"]


def test_eml_headers_pgp_key_and_clis(tmp_path: Path) -> None:
    eml_p = tmp_path / "msg.eml"
    eml_p.write_bytes(
        b"From: Sender <alice@osint.example.org>\r\n"
        b"To: Bob <bob@target.example.net>\r\n"
        b"Date: Thu, 4 Dec 2026 06:00:00 -0500\r\n"
        b"Message-ID: <12345@mail-out.osint.example.org>\r\n"
        b"Authentication-Results: mx.target.example.net; spf=pass; dkim=pass; dmarc=pass\r\n"
        b"Received: from relay2.target.example.net ([93.184.216.34]) by mx.target.example.net; Thu, 4 Dec 2026\r\n"
        b"Received: from localhost (127.0.0.1) by mail-out.osint.example.org; Thu, 4 Dec 2026\r\n"
        b"\r\n"
        b"<html><script>never_executed()</script></html>\r\n"
    )
    env_eml = comms_forensics.inspect_eml_headers(eml_p, redact_pii=True)
    eh = env_eml["facets"]["email_headers"]["data"]
    assert eh["hop_count"] == 2
    assert eh["hops"][0]["from_host"] == "localhost"  # reversed chronological origin first
    assert eh["public_hop_ips"] == ["93.184.216.34"]
    assert eh["auth_results"] == {"spf": "pass", "dkim": "pass", "dmarc": "pass"}
    assert "alice@osint.example.org" not in json.dumps(env_eml)
    assert triage.triage_target(eml_p)["artifact"]["detected_kind"] == "osint_eml_headers"

    armor, exp_fpr = _build_synthetic_pgp_armor("Alice Analyst <alice@osint.example.org>")
    asc_p = tmp_path / "alice.asc"
    asc_p.write_text(armor, encoding="utf-8")
    env_pgp = comms_forensics.inspect_pgp_key(asc_p)
    pk = env_pgp["facets"]["pgp_public_key"]["data"]
    assert pk["fingerprint"] == exp_fpr
    assert pk["key_id"] == exp_fpr[-16:]
    assert pk["algorithm"] == "RSA"
    assert pk["user_ids"] == ["Alice Analyst <alice@osint.example.org>"]

    # Cross-correlate osint.example.org across EML + transcript/PGP
    cor = entity_pivots.correlate_entity_pivots([env_eml, env_pgp])
    assert isinstance(cor["evidence_id"], str)

    bad_asc = tmp_path / "bad.asc"
    bad_asc.write_text("not pgp", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc:
        comms_forensics.inspect_pgp_key(bad_asc)
    assert exc.value.failure_kind == "unrecognized"

    cli_c = _load_cli("osint_comms.py", "osint_comms_p6")
    runner = CliRunner()
    assert runner.invoke(cli_c.cli, ["eml-headers", str(eml_p)]).exit_code == 0
    assert runner.invoke(cli_c.cli, ["pgp-key", str(asc_p)]).exit_code == 0
