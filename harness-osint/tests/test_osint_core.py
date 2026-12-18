"""Tests for _tools/osint_core pure-stdlib modules, AST guards, and CLI scripts."""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
import struct
import sys
from types import ModuleType
import zlib

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
OSINT_DIR = TOOLS_DIR / "osint_core"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from osint_core import archive_media, case_bundle, entity_pivots, infra_recon, triage  # noqa: E402
from osint_core.io_guard import BudgetExceededError, Budgets, TargetFailure  # noqa: E402


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _build_synthetic_jpeg_with_gps() -> bytes:
    tiff = bytearray(b"II*\x00" + struct.pack("<I", 8))
    # IFD0 at 8: 3 entries -> 2 + 36 + 4 = 42 bytes -> ends at 50
    tiff += struct.pack("<H", 3)
    tiff += struct.pack("<HHII", 0x010F, 2, 6, 50)   # Make = Canon\0
    tiff += struct.pack("<HHII", 0x0110, 2, 6, 56)   # Model = EOSR5\0
    tiff += struct.pack("<HHII", 0x8825, 4, 1, 62)   # GPS IFD at 62
    tiff += struct.pack("<I", 0)
    tiff += b"Canon\x00" + b"EOSR5\x00"
    # GPS IFD at 62: 4 entries -> 2 + 48 + 4 = 54 bytes -> ends at 116
    tiff += struct.pack("<H", 4)
    tiff += struct.pack("<HHI", 1, 2, 2) + b"N\x00\x00\x00"
    tiff += struct.pack("<HHII", 2, 5, 3, 116)
    tiff += struct.pack("<HHI", 3, 2, 2) + b"W\x00\x00\x00"
    tiff += struct.pack("<HHII", 4, 5, 3, 140)
    tiff += struct.pack("<I", 0)
    # Latitude: 37 deg, 46 min, 30 sec -> 37.775
    tiff += struct.pack("<IIIIII", 37, 1, 46, 1, 30, 1)
    # Longitude: 122 deg, 25 min, 9 sec -> -122.419167
    tiff += struct.pack("<IIIIII", 122, 1, 25, 1, 9, 1)

    app1_payload = b"Exif\x00\x00" + bytes(tiff)
    app1 = b"\xff\xe1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload
    return b"\xff\xd8" + app1 + b"\xff\xd9"


def test_osint_core_ast_purity_and_acyclic_layering() -> None:
    forbidden = {"harness", "requests", "httpx", "aiohttp", "bs4", "yaml", "subprocess", "ctypes", "pickle"}
    layer_rank = {
        "io_guard": 0,
        "envelope": 0,
        "infra_recon": 1,
        "infra_tls_asn": 1,
        "archive_media": 1,
        "dev_attrib": 1,
        "public_records": 1,
        "public_power": 1,
        "tabular_scout": 1,
        "transcript_intel": 1,
        "comms_forensics": 1,
        "entity_pivots": 2,
        "provenance_eval": 2,
        "ach_matrix": 2,
        "entity_resolution": 3,
        "osint_bridges": 3,
        "case_bundle": 3,
        "case_manager": 3,
        "cloud_storage": 4,
        "threat_intel": 4,
        "cross_source_reasoner": 4,
        "triage": 4,
        "case_dashboard": 5,
        "osint_pipeline": 5,
    }
    for py in sorted(OSINT_DIR.glob("*.py")):
        src = py.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py))
        mod_stem = py.stem
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                raise AssertionError(f"Bare except in {py.name}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                raise AssertionError(f"eval/exec call in {py.name}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden, f"{py.name} imports forbidden {top}"
            if isinstance(node, ast.ImportFrom):
                if node.module and node.module.split(".")[0] in forbidden:
                    raise AssertionError(f"{py.name} imports forbidden {node.module}")
                if node.level == 1 and node.module and mod_stem in layer_rank and node.module in layer_rank:
                    assert layer_rank[node.module] <= layer_rank[mod_stem], f"Layer cycle in {py.name} -> {node.module}"


def test_rdap_dns_ct_and_web_surface(tmp_path: Path) -> None:
    rdap_p = tmp_path / "rdap.json"
    rdap_p.write_text(json.dumps({
        "objectClassName": "domain",
        "ldhName": "example.org",
        "status": ["client transfer prohibited"],
        "nameservers": [{"ldhName": "ns1.example.org"}],
        "events": [{"eventAction": "registration", "eventDate": "1995-08-14T04:00:00Z"}],
        "secureDNS": {"delegationSigned": True},
        "entities": [{"handle": "REG-1", "roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Alice Admin"], ["email", {}, "text", "alice@example.org"], ["tel", {}, "text", "+1-555-0100"]]]}],
    }), encoding="utf-8")
    env_rdap = infra_recon.inspect_rdap(rdap_p, redact_pii=True)
    assert env_rdap["artifact"]["detected_kind"] == "osint_rdap"
    rdata = env_rdap["facets"]["rdap_registration"]["data"]
    assert rdata["dnssec_signed"] is True
    assert rdata["entities"][0]["vcard"]["email_present"] is True
    assert "alice@example.org" not in json.dumps(env_rdap)

    dns_p = tmp_path / "dns.json"
    dns_p.write_text(json.dumps({
        "Status": 0,
        "Answer": [
            {"name": "example.org.", "type": 1, "TTL": 300, "data": "93.184.216.34"},
            {"name": "example.org.", "type": 16, "TTL": 300, "data": "\"v=spf1 -all\""},
            {"name": "_dmarc.example.org.", "type": 16, "TTL": 300, "data": "\"v=DMARC1; p=reject\""},
        ],
    }), encoding="utf-8")
    env_dns = infra_recon.inspect_dns(dns_p)
    assert env_dns["facets"]["email_auth_posture"]["data"]["has_spf"] is True
    assert env_dns["facets"]["email_auth_posture"]["data"]["has_dmarc"] is True

    # DNS without TXT keeps email_auth_posture unknown (never false absent)
    dns_notxt = tmp_path / "dns_a.json"
    dns_notxt.write_text(json.dumps({"Answer": [{"name": "example.org", "type": 1, "TTL": 60, "data": "1.2.3.4"}]}), encoding="utf-8")
    env_notxt = infra_recon.inspect_dns(dns_notxt)
    assert env_notxt["facets"]["email_auth_posture"]["state"] == "unknown"

    ct_p = tmp_path / "ct.json"
    ct_p.write_text(json.dumps([{"id": 1, "common_name": "*.example.org", "name_value": "www.example.org\napi.example.org", "issuer_name": "Let's Encrypt", "not_before": "2026-01-01", "not_after": "2026-04-01"}]), encoding="utf-8")
    env_ct = infra_recon.inspect_ct_logs(ct_p)
    assert env_ct["facets"]["ct_certificates"]["data"]["unique_subdomains"] == ["api.example.org", "www.example.org"]

    web_p = tmp_path / "capture.json"
    web_p.write_text(json.dumps({
        "status_code": 200,
        "headers": {"Server": "nginx/1.25", "Authorization": "Bearer secret-tok-12345"},
        "body": "<html><head><title>Demo</title><meta name='generator' content='Hugo 0.120'></head><body><a href='https://cdn.example.org/a.js'>x</a></body></html>",
    }), encoding="utf-8")
    env_web = infra_recon.inspect_web_surface(web_p)
    ws = env_web["facets"]["web_surface"]["data"]
    assert ws["headers"]["authorization"] == "<REDACTED>"
    assert "secret-tok-12345" not in json.dumps(env_web)
    assert all(t["inferred"] is True for t in ws["tech_fingerprints"])


def test_wayback_xxe_feeds_jpeg_gps_png_bomb_and_pdf(tmp_path: Path) -> None:
    cdx_p = tmp_path / "cdx.json"
    cdx_p.write_text(json.dumps([
        ["urlkey", "timestamp", "original", "mimetype", "statuscode", "digest", "length"],
        ["org,example)/", "20240101000000", "https://example.org/", "text/html", "200", "SHA1A", "1200"],
        ["org,example)/", "20250601120000", "https://example.org/", "text/html", "301", "SHA1B", "300"],
    ]), encoding="utf-8")
    wb = archive_media.inspect_wayback_cdx(cdx_p)
    assert wb["facets"]["wayback_timeline"]["data"]["capture_count"] == 2
    assert wb["facets"]["wayback_timeline"]["data"]["unique_digests"] == 2

    rss_xxe = tmp_path / "evil.xml"
    rss_xxe.write_text("<?xml version='1.0'?><!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><rss/>", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc:
        archive_media.inspect_news_feed(rss_xxe)
    assert exc.value.failure_kind == "malformed"

    gdelt_p = tmp_path / "gdelt.json"
    gdelt_p.write_text(json.dumps({"articles": [{"title": "OSINT Notice", "url": "https://news.example.org/story", "seendate": "20260102T030000Z"}]}), encoding="utf-8")
    feed_env = archive_media.inspect_news_feed(gdelt_p)
    assert feed_env["facets"]["news_mentions"]["data"]["article_count"] == 1

    jpg_p = tmp_path / "photo.jpg"
    jpg_p.write_bytes(_build_synthetic_jpeg_with_gps())
    jpg_env = archive_media.inspect_media_or_doc_metadata(jpg_p)
    assert jpg_env["facets"]["document_metadata"]["data"]["Make"] == "Canon"
    gps = jpg_env["facets"]["gps_coordinates"]["data"]
    assert abs(gps["latitude"] - 37.775) < 1e-4
    assert abs(gps["longitude"] + 122.419167) < 1e-4

    # PNG zTXt zip bomb guard
    bomb = zlib.compress(b"A" * 10_000)
    ztxt_payload = b"Description\x00\x00" + bomb
    png_bomb = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ztxt_payload)) + b"zTXt" + ztxt_payload + struct.pack(">I", zlib.crc32(b"zTXt" + ztxt_payload))
        + struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND"))
    )
    png_p = tmp_path / "bomb.png"
    png_p.write_bytes(png_bomb)
    with pytest.raises(BudgetExceededError) as bexc:
        archive_media.inspect_media_or_doc_metadata(png_p, budgets=Budgets(max_decompress_bytes=128))
    assert bexc.value.parameter == "max_decompress_bytes"

    pdf_p = tmp_path / "doc.pdf"
    pdf_p.write_bytes(b"%PDF-1.7\n1 0 obj << /Author (Jane Analyst) /Producer (LibreOffice) /OpenAction 2 0 R >> endobj\n%%EOF\n")
    pdf_env = archive_media.inspect_media_or_doc_metadata(pdf_p)
    assert pdf_env["facets"]["document_metadata"]["data"]["info_fields"]["Author"] == "Jane Analyst"
    assert "/OpenAction" in pdf_env["facets"]["document_metadata"]["data"]["suspicious_actions"]


def test_pivots_case_bundle_integrity_exports_and_clis(tmp_path: Path) -> None:
    case_dir = tmp_path / "case_alpha"
    case_dir.mkdir()
    (case_dir / "note1.txt").write_text("See https://github.com/octocat and https://example.org/p Authorization: Bearer supersecret99\n", encoding="utf-8")
    (case_dir / "note2.txt").write_text("Followup on https://example.org/other by ghp_1234567890abcdef1234\n", encoding="utf-8")
    (case_dir / "photo.jpg").write_bytes(_build_synthetic_jpeg_with_gps())

    e1 = entity_pivots.extract_osint_indicators(case_dir / "note1.txt")
    assert "supersecret99" not in json.dumps(e1)
    assert e1["facets"]["osint_indicators"]["data"]["social_handles"] == [{"platform": "github", "handle": "octocat"}]
    e2 = entity_pivots.extract_osint_indicators(case_dir / "note2.txt")
    e3 = archive_media.inspect_media_or_doc_metadata(case_dir / "photo.jpg")

    corr = entity_pivots.correlate_entity_pivots([e1, e2, e3])
    pivots = corr["facets"]["entity_pivots"]["data"]["pivots"]
    assert any(p["pivot_type"] == "shared_domain" and p["value"] == "example.org" and p["inferred"] is True for p in pivots)

    bundle = case_bundle.pack_case_bundle([e1, e2, e3, corr], case_metadata={"case_id": "OSINT-42"})
    assert bundle["evidence_format"] == 2
    assert bundle["bundle_id"].startswith("case:")

    # Filter & integrity checks
    only_jpg = case_bundle.inspect_case_bundle(bundle, kind="media_jpeg")
    assert only_jpg["matched_count"] == 1
    with pytest.raises(TargetFailure) as sel_exc:
        case_bundle.inspect_case_bundle(bundle, evidence_id_filter="ev:missing")
    assert sel_exc.value.failure_kind == "selection"

    tampered = json.loads(json.dumps(bundle))
    tampered["entries"][0]["envelope"]["artifact"]["detected_kind"] = "forged"
    with pytest.raises(TargetFailure) as int_exc:
        case_bundle.inspect_case_bundle(tampered)
    assert int_exc.value.failure_kind == "integrity"

    # Exports
    kg = case_bundle.export_knowledge_graph_triples(bundle)
    assert kg["subject"] == bundle["bundle_id"]
    assert any(t["inferred"] is True and t["predicate"] == "correlates_evidence" for t in kg["triples"])
    geo = case_bundle.export_geospatial_geojson(bundle)
    assert geo["type"] == "FeatureCollection" and len(geo["features"]) == 1
    isnad = case_bundle.export_isnad_claims(bundle)
    assert any(c["lineage_status"] in ("VERIFIED", "OBSERVED [LOCAL]") for c in isnad["claims"])
    assert any(c["lineage_status"] == "HYPOTHESIS [UNVERIFIED]" for c in isnad["claims"])

    # Directory triage + XSS-safe HTML
    brief = tmp_path / "brief.html"
    dir_env = triage.triage_target(case_dir, html_out=brief)
    assert dir_env["facets"]["case_inventory"]["data"]["scanned_files"] == 3
    assert brief.is_file() and "OSINT Triage Brief" in brief.read_text(encoding="utf-8")

    # CLIs
    runner = CliRunner()
    cli_tr = _load_cli("osint_triage.py", "osint_triage_cli_t")
    cli_inf = _load_cli("osint_infra.py", "osint_infra_cli_t")
    cli_med = _load_cli("osint_media_archive.py", "osint_media_cli_t")

    env1_p = tmp_path / "e1.json"
    env3_p = tmp_path / "e3.json"
    bnd_p = tmp_path / "case.json"
    env1_p.write_text(json.dumps(e1), encoding="utf-8")
    env3_p.write_text(json.dumps(e3), encoding="utf-8")

    assert runner.invoke(cli_tr.cli, ["bundle-pack", str(env1_p), str(env3_p), "--case-id", "C1", "-o", str(bnd_p)]).exit_code == 0
    bres = runner.invoke(cli_tr.cli, ["bundle-inspect", str(bnd_p), "--filter-kind", "media_jpeg", "--detail", "summary"])
    assert bres.exit_code == 0 and json.loads(bres.output)["delivery_mode"] == "summary"
    assert runner.invoke(cli_tr.cli, ["geojson-export", str(bnd_p)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["kg-export", str(bnd_p)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["isnad-export", str(bnd_p)]).exit_code == 0
    assert runner.invoke(cli_med.cli, ["metadata", str(case_dir / "photo.jpg")]).exit_code == 0
    assert runner.invoke(cli_inf.cli, ["rdap", "--help"]).exit_code == 0


def test_case_management_and_cloud_storage_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from osint_core import case_manager, cloud_storage

    cases_dir = tmp_path / "cases"
    created = case_manager.create_case(
        cases_dir,
        case_id="OSINT-CASE-101",
        title="Acme Cloud Vault Audit",
        lead="analyst-1",
        tags=["maritime", "gdrive"],
        summary="Tracking access_token=secret_should_redact_123 leaks",
    )
    assert created["evidence_id"].startswith("ev:")
    assert "secret_should_redact_123" not in json.dumps(created)

    # Lifecycle transition, evidence attachment & secret-redacted note
    active = case_manager.transition_case_status(cases_dir, "OSINT-CASE-101", status="active", reason="Collection started")
    assert active["facets"]["case_record"]["data"]["status"] == "active"

    sample_cap = tmp_path / "rdap_cap.json"
    sample_cap.write_text('{"domain": "example.org"}', encoding="utf-8")
    with_ev = case_manager.add_case_evidence(cases_dir, "OSINT-CASE-101", evidence_path=sample_cap, kind="rdap", label="Primary RDAP")
    assert len(with_ev["facets"]["case_record"]["data"]["evidence"]) == 1

    with_note = case_manager.add_case_note(cases_dir, "OSINT-CASE-101", note="Bearer ghp_1234567890abcdef123456 leaked in paste")
    assert "ghp_1234567890abcdef123456" not in json.dumps(with_note)
    assert "<REDACTED:" in with_note["facets"]["case_record"]["data"]["notes"][0]["text"]

    # Duplicate evidence & tamper-chain integrity detection
    with pytest.raises(TargetFailure) as dup_exc:
        case_manager.add_case_evidence(cases_dir, "OSINT-CASE-101", evidence_path=sample_cap, kind="rdap", label="Primary RDAP")
    assert dup_exc.value.failure_kind == "conflict"

    case_json_path = cases_dir / "OSINT-CASE-101" / "case.json"
    raw_case = json.loads(case_json_path.read_text(encoding="utf-8"))
    raw_case["events"][0]["summary"] = "Tampered history"
    case_json_path.write_text(json.dumps(raw_case), encoding="utf-8")
    with pytest.raises(TargetFailure) as tamper_exc:
        case_manager.get_case(cases_dir, "OSINT-CASE-101")
    assert tamper_exc.value.failure_kind == "integrity"

    # Fresh case for cloud linking & multi-provider inventory checks
    case_manager.create_case(cases_dir, case_id="OSINT-CLD-202", title="Cloud Evidence Link")
    parsed_url = cloud_storage.parse_cloud_uri("https://drive.google.com/drive/folders/1AbCDefGhIJkLmNoPq?usp=sharing")
    assert parsed_url["provider"] == "gdrive" and parsed_url["canonical_uri"] == "gdrive://folders/1AbCDefGhIJkLmNoPq"
    assert cloud_storage.parse_cloud_uri("s3://osint-vault/cases/202")["provider"] == "s3"

    with pytest.raises(TargetFailure):
        cloud_storage.parse_cloud_uri("http://insecure.example.com/folder")

    linked = cloud_storage.link_cloud_to_case(
        cases_dir,
        "OSINT-CLD-202",
        uri="https://drive.google.com/drive/folders/1AbCDefGhIJkLmNoPq",
        label="Investigation Drive",
    )
    assert linked["facets"]["cloud_link"]["data"]["canonical_uri"] == "gdrive://folders/1AbCDefGhIJkLmNoPq"

    inv_env = cloud_storage.ingest_cloud_inventory(
        HARNESS_ROOT / "fixtures" / "cloud_gdrive_sample.json",
        remote_uri="gdrive://folders/1AbCDefGhIJkLmNoPq",
        case_id="OSINT-CLD-202",
    )
    inv_data = inv_env["facets"]["cloud_inventory"]["data"]
    assert inv_data["provider"] == "gdrive"
    assert inv_data["item_count"] == 2
    assert inv_data["public_exposure_count"] == 1

    dropbox_inv = cloud_storage.ingest_cloud_inventory(
        {"entries": [{"path_lower": "/cases/c1.pdf", "name": "c1.pdf", ".tag": "file", "size": 100}]},
        provider="dropbox",
    )
    assert dropbox_inv["facets"]["cloud_inventory"]["data"]["item_count"] == 1

    sync_env = cloud_storage.build_cloud_sync_plan(cases_dir, "OSINT-CLD-202")
    assert sync_env["facets"]["cloud_sync_plan"]["data"]["operation_count"] == 1
    assert sync_env["facets"]["cloud_sync_plan"]["data"]["operations"][0]["blocked_by_readonly"] is True

    # CLI round-trip for case-* and cloud-* commands
    runner = CliRunner()
    cli_tr = _load_cli("osint_triage.py", "osint_triage_cli_case_t")
    cli_cases = tmp_path / "cli_cases"
    assert runner.invoke(cli_tr.cli, ["case-create", "CLI-CASE-1", "--title", "CLI Test Case", "--cases-dir", str(cli_cases)]).exit_code == 0
    assert json.loads(runner.invoke(cli_tr.cli, ["case-list", "--cases-dir", str(cli_cases)]).output)["case_count"] == 1
    assert runner.invoke(cli_tr.cli, ["case-show", "CLI-CASE-1", "--cases-dir", str(cli_cases)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["case-add-evidence", "CLI-CASE-1", "--file", str(sample_cap), "--cases-dir", str(cli_cases)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["case-note", "CLI-CASE-1", "--note", "Checked domain WHOIS", "--cases-dir", str(cli_cases)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["case-status", "CLI-CASE-1", "active", "--cases-dir", str(cli_cases)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["cloud-link", "CLI-CASE-1", "s3://evidence-bucket/cli-case", "--cases-dir", str(cli_cases)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["cloud-ingest", str(HARNESS_ROOT / "fixtures" / "cloud_gdrive_sample.json")]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["cloud-sync-plan", "CLI-CASE-1", "--cases-dir", str(cli_cases)]).exit_code == 0

    # Mocked `gdrive` plugin CLI adapter test (verifies clean error on auth failure and clean envelope on JSON output)
    monkeypatch.setattr(cli_tr.shutil, "which", lambda name: None)
    missing_cli = runner.invoke(cli_tr.cli, ["cloud-pull-gdrive", "https://drive.google.com/drive/folders/1AbCDefGhIJkLmNoPq"])
    assert missing_cli.exit_code == 1
    assert "gdrive CLI is not on PATH" in missing_cli.output

    class _FakeProc:
        def __init__(self, rc: int, out: str, err: str = "") -> None:
            self.returncode = rc
            self.stdout = out
            self.stderr = err

    monkeypatch.setattr(cli_tr.shutil, "which", lambda name: "gdrive")
    monkeypatch.setattr(
        cli_tr.subprocess,
        "run",
        lambda *a, **kw: _FakeProc(0, (HARNESS_ROOT / "fixtures" / "cloud_gdrive_sample.json").read_text(encoding="utf-8")),
    )
    pulled = runner.invoke(cli_tr.cli, ["cloud-pull-gdrive", "1AbCDefGhIJkLmNoPq"])
    assert pulled.exit_code == 0
    assert json.loads(pulled.output)["facets"]["cloud_inventory"]["data"]["item_count"] == 2

    monkeypatch.setattr(
        cli_tr.subprocess,
        "run",
        lambda *a, **kw: _FakeProc(
            1,
            "",
            "listing files: googleapi: Error 403: Quota exceeded (RATE_LIMIT_EXCEEDED), rateLimitExceeded",
        ),
    )
    rate_limited = runner.invoke(cli_tr.cli, ["cloud-pull-gdrive", "1AbCDefGhIJkLmNoPq"])
    assert rate_limited.exit_code == 1
    rate_err = json.loads(rate_limited.output)["error"]
    assert rate_err["code"] == "host_io_failed"
    assert rate_err["retryable"] is True
    assert rate_err["retry_class"] == "same_call"
    assert rate_err["details"]["status_code"] == 403


def test_virustotal_threat_intel_ingestion_enrichment_and_case_attach(tmp_path: Path) -> None:
    from osint_core import case_manager, threat_intel

    # 1. Indicator classification & normalization
    sha_sample = "a" * 64
    md5_sample = "b" * 32
    assert threat_intel.classify_indicator(sha_sample)["vt_mcp_tool"] == "get_file_report"
    assert threat_intel.classify_indicator(md5_sample)["hash_algorithm"] == "md5"
    assert threat_intel.classify_indicator("Example.ORG.")["indicator"] == "example.org"
    assert threat_intel.classify_indicator("93.184.216.34")["vt_mcp_tool"] == "get_ip_report"

    url_info = threat_intel.classify_indicator("https://portal.example.org/login?access_token=secret_url_tok_999")
    assert url_info["vt_mcp_tool"] == "get_url_report"
    assert "disclosure_warning" in url_info
    assert "secret_url_tok_999" not in url_info["redacted_display"]

    for bad in ("93.184.216.0/24", "[2001:db8::1]", "not a valid indicator", ""):
        with pytest.raises(TargetFailure):
            threat_intel.classify_indicator(bad)

    # 2. VirusTotal v3 API fixture ingestion
    v3_env = threat_intel.ingest_virustotal_report(HARNESS_ROOT / "fixtures" / "vt_report_sample.json")
    v3_facet = v3_env["facets"]["virustotal_report"]
    v3_data = v3_facet["data"]
    assert v3_data["source_format"] == "vt_v3_api"
    assert v3_data["verdict"]["classification"] == "malicious_detected"
    assert v3_data["verdict"]["safety_proven"] is False
    assert v3_data["analysis_date_utc"] is not None
    assert v3_data["retrieved_at_utc"] is None
    assert "Trojan.GenericKD.123456" in v3_data["detection_labels"]
    assert "EngineAlpha" not in json.dumps(v3_data["detection_labels"])

    # 3. VTAI MCP 0-detection domain report (zero detections never prove safety; redacts secrets)
    vtai_domain_env = threat_intel.ingest_virustotal_report({
        "domain": "clean-looking.example.org",
        "type": "domain",
        "status": "found",
        "retrieved_at": "2026-12-06T12:00:00Z",
        "analysis_date": "2026-12-01T00:00:00Z",
        "stats": {"malicious": 0, "suspicious": 0, "undetected": 70, "harmless": 0},
        "ai_insights": "Observed URI query access_token=leaked_vt_secret_777 in historical crawl",
    })
    vtai_facet = vtai_domain_env["facets"]["virustotal_report"]
    vtai_data = vtai_facet["data"]
    assert vtai_data["verdict"]["classification"] == "no_detections_unproven"
    assert vtai_facet["coverage"]["absence_claimable"] is False
    assert any("every URL hosted on that domain" in lim for lim in vtai_data["limitations"])
    assert "leaked_vt_secret_777" not in json.dumps(vtai_domain_env)

    # 4. NotFoundError / unknown report keeps 3-valued state="unknown"
    nf_env = threat_intel.ingest_virustotal_report(
        {"error": {"code": "NotFoundError", "message": "not found"}},
        indicator="93.184.216.34",
        indicator_type="ip",
    )
    nf_facet = nf_env["facets"]["virustotal_report"]
    assert nf_facet["state"] == "unknown"
    assert nf_facet["data"]["verdict"]["classification"] == "unknown_not_found"

    # 5. Case custody attachment + integrity verification
    cases_dir = tmp_path / "cases"
    case_manager.create_case(cases_dir, case_id="OSINT-VT-1", title="VT Evidence Custody Test")
    attached = threat_intel.attach_virustotal_to_case(
        cases_dir,
        "OSINT-VT-1",
        HARNESS_ROOT / "fixtures" / "vt_report_sample.json",
    )
    assert attached["schema"] == threat_intel.VT_CASE_ATTACHMENT_SCHEMA
    verified_case = case_manager.get_case(cases_dir, "OSINT-VT-1")
    assert len(verified_case["facets"]["case_record"]["data"]["evidence"]) == 1

    # 6. Deduplicated enrichment plan (downgrades query URLs, skips RFC1918 IP)
    plan_env = threat_intel.build_enrichment_plan({
        "sha256": sha_sample,
        "domains": ["Sub.Example.ORG", "sub.example.org."],
        "ips": ["10.0.0.5", "93.184.216.34", "93.184.216.34"],
        "urls": ["https://secret.example.org/cb?access_token=abc123456"],
    })
    plan_data = plan_env["facets"]["enrichment_plan"]["data"]
    assert plan_data["estimated_quota_queries"] == 4
    assert plan_data["downgraded_url_count"] == 1
    assert plan_data["skipped_non_public_ips"] == ["10.0.0.5"]
    assert {q["vt_mcp_tool"] for q in plan_data["queries"]} == {"get_file_report", "get_domain_report", "get_ip_report"}

    # 7. CLI round-trip for vt-ingest and ioc-enrich
    runner = CliRunner()
    cli_tr = _load_cli("osint_triage.py", "osint_triage_cli_vt_t")
    standalone = runner.invoke(cli_tr.cli, ["vt-ingest", str(HARNESS_ROOT / "fixtures" / "vt_report_sample.json")])
    assert standalone.exit_code == 0
    assert json.loads(standalone.output)["facets"]["virustotal_report"]["data"]["verdict"]["classification"] == "malicious_detected"

    missing_case = runner.invoke(cli_tr.cli, ["vt-ingest", str(HARNESS_ROOT / "fixtures" / "vt_report_sample.json"), "--attach"])
    assert missing_case.exit_code == 1

    assert runner.invoke(cli_tr.cli, ["case-create", "OSINT-VT-CLI", "--title", "VT CLI Attach Case", "--cases-dir", str(cases_dir)]).exit_code == 0
    cli_attach = runner.invoke(
        cli_tr.cli,
        ["vt-ingest", str(HARNESS_ROOT / "fixtures" / "vt_report_sample.json"), "--attach", "--case-id", "OSINT-VT-CLI", "--cases-dir", str(cases_dir)],
    )
    assert cli_attach.exit_code == 0

    enrich_cli = runner.invoke(
        cli_tr.cli,
        ["ioc-enrich", "--target", str(HARNESS_ROOT / "fixtures" / "vt_report_sample.json"), "--indicator", "example.org", "--case-id", "OSINT-VT-1", "--cases-dir", str(cases_dir)],
    )
    assert enrich_cli.exit_code == 0
    assert json.loads(enrich_cli.output)["facets"]["enrichment_plan"]["data"]["estimated_quota_queries"] >= 2


def test_case_manager_entities_tasks_search_audit_and_dossier(tmp_path: Path) -> None:
    from click.testing import CliRunner
    from osint_core.case_manager import (
        add_case_entity,
        add_case_task,
        audit_all_cases,
        create_case,
        export_case_dossier,
        search_cases,
        update_case_task,
    )
    from osint_core.io_guard import TargetFailure

    sys.path.insert(0, str(HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"))
    import osint_triage as cli_tr  # noqa: E402

    cases_dir = tmp_path / "cases"
    create_case(cases_dir, case_id="OSINT-CM-1", title="Beacon Domain Pivot", lead="alice", tags=["infra", "c2"])
    ent_env = add_case_entity(
        cases_dir,
        "OSINT-CM-1",
        entity_type="domain",
        value="C2.Example.ORG",
        role="primary_subject",
        confidence=0.95,
        notes="Found with bearer=ghp_1234567890abcdef1234",
    )
    ents = ent_env["facets"]["case_record"]["data"]["entities"]
    assert len(ents) == 1
    assert ents[0]["value"] == "c2.example.org"
    assert "<REDACTED:github_pat>" in ents[0]["notes"]

    # Duplicate (entity_type, value) must fail deterministically as conflict/invalid_input.
    try:
        add_case_entity(cases_dir, "OSINT-CM-1", entity_type="domain", value="c2.example.org", confidence=1.0)
        raise AssertionError("Expected TargetFailure on duplicate entity")
    except TargetFailure as exc:
        assert exc.category == "invalid_input"

    t_env = add_case_task(cases_dir, "OSINT-CM-1", title="Inspect RDAP & CT logs", assignee="bob", priority="high")
    tid = t_env["facets"]["case_record"]["data"]["tasks"][0]["task_id"]
    assert tid == "T-001"
    u_env = update_case_task(cases_dir, "OSINT-CM-1", tid, status="done", outcome="Registrar verified")
    assert u_env["facets"]["case_record"]["data"]["tasks"][0]["status"] == "done"

    s_env = search_cases(cases_dir, "c2.example.org")
    s_data = s_env["facets"]["case_search"]["data"]
    assert s_data["hit_count"] == 1
    assert "entities" in s_data["matches"][0]["matched_sections"]

    exp_dir = tmp_path / "exports"
    rec_dir = tmp_path / "records"
    d_env = export_case_dossier(cases_dir, "OSINT-CM-1", out_dir=exp_dir, records_dir=rec_dir)
    assert (exp_dir / "OSINT-CM-1_dossier.md").is_file()
    assert (exp_dir / "OSINT-CM-1_dossier.html").is_file()
    assert (rec_dir / "case-osint-cm-1.md").is_file()
    assert (rec_dir / "_index.md").is_file()
    assert "c2.example.org" in d_env["facets"]["case_dossier"]["data"]["dossier_markdown"]

    audit_ok = audit_all_cases(cases_dir, rebuild_index=True)["facets"]["case_audit"]["data"]
    assert audit_ok["all_valid"] is True
    assert audit_ok["valid_count"] == 1
    assert audit_ok["index_rebuilt"] is True

    # CLI wiring checks
    runner = CliRunner()
    assert runner.invoke(cli_tr.cli, ["case-add-entity", "OSINT-CM-1", "--type", "ip", "--value", "93.184.216.34", "--cases-dir", str(cases_dir)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["case-task", "OSINT-CM-1", "--title", "Verify PTR", "--cases-dir", str(cases_dir)]).exit_code == 0
    assert runner.invoke(cli_tr.cli, ["case-task", "OSINT-CM-1", "--task-id", "T-002", "--status", "in_progress", "--cases-dir", str(cases_dir)]).exit_code == 0
    cli_search = runner.invoke(cli_tr.cli, ["case-search", "93.184.216.34", "--cases-dir", str(cases_dir)])
    assert cli_search.exit_code == 0
    assert json.loads(cli_search.output)["facets"]["case_search"]["data"]["hit_count"] == 1
    cli_exp = runner.invoke(cli_tr.cli, ["case-export", "OSINT-CM-1", "--no-sync-records", "--cases-dir", str(cases_dir)])
    assert cli_exp.exit_code == 0

    # Tamper detection on fleet audit
    case_json = cases_dir / "OSINT-CM-1" / "case.json"
    tampered = json.loads(case_json.read_text(encoding="utf-8"))
    tampered["events"][0]["summary"] = "Tampered Externally"
    case_json.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
    audit_bad = audit_all_cases(cases_dir)["facets"]["case_audit"]["data"]
    assert audit_bad["all_valid"] is False
    assert audit_bad["invalid_count"] == 1
    try:
        export_case_dossier(cases_dir, "OSINT-CM-1")
        raise AssertionError("Expected TargetFailure on tampered case")
    except TargetFailure as exc:
        assert exc.category == "integrity_mismatch"


def test_case_manager_repo_isolation_and_multi_source_in_place(tmp_path: Path, monkeypatch: object) -> None:
    from click.testing import CliRunner
    from osint_core.case_manager import (
        add_case_evidence,
        audit_sources,
        connect_data_source,
        create_case,
        disconnect_data_source,
        export_case_dossier,
        list_cases_across_sources,
        list_connected_sources,
        load_sources_registry,
        search_cases_across_sources,
    )
    from osint_core.io_guard import TargetFailure

    sys.path.insert(0, str(HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"))
    import osint_triage as cli_tr  # noqa: E402

    # 1. Refusal: creating cases or connecting directories inside the git repository must fail by default.
    in_repo_dir = HARNESS_ROOT / "_should_never_create_cases"
    try:
        create_case(in_repo_dir, case_id="REPO-NO-1", title="Blocked In-Repo Case")
        raise AssertionError("Expected TargetFailure refusing in-repo case creation")
    except TargetFailure as exc:
        assert exc.category == "unavailable"
    assert not in_repo_dir.exists()

    reg_path = tmp_path / "external_state" / "sources.json"
    monkeypatch.setenv("HARNESS_OSINT_SOURCES_FILE", str(reg_path))  # type: ignore[attr-defined]
    try:
        connect_data_source(HARNESS_ROOT / "fixtures", registry_path=reg_path)
        raise AssertionError("Expected TargetFailure refusing in-repo source connection")
    except TargetFailure as exc:
        assert exc.category == "unavailable"

    # 2. Multi-source in-place workflow: two completely external roots, edited directly where stored.
    ext_alpha = tmp_path / "drive_alpha"
    ext_beta = tmp_path / "drive_beta"
    ext_alpha.mkdir()
    ext_beta.mkdir()
    ext_capture = tmp_path / "shared_vault" / "capture.json"
    ext_capture.parent.mkdir()
    ext_capture.write_text('{"domain": "pivot.example.net"}', encoding="utf-8")

    connect_data_source(ext_alpha, source_id="alpha", label="Alpha Drive", mode="read_write", registry_path=reg_path)
    connect_data_source(ext_beta, source_id="beta", label="Beta Vault", mode="read_only", kind="synced_cloud", registry_path=reg_path)

    listed_sources = list_connected_sources(registry_path=reg_path)["facets"]["data_sources"]["data"]
    assert listed_sources["source_count"] == 2
    assert all(not s["in_repo"] for s in listed_sources["sources"])

    create_case(ext_alpha, case_id="EXT-A-1", title="External Alpha Case")
    ev_env = add_case_evidence(ext_alpha, "EXT-A-1", evidence_path=ext_capture, kind="whois", label="In-Place WHOIS")
    ev_entry = ev_env["facets"]["case_record"]["data"]["evidence"][0]
    assert ev_entry["storage_mode"] == "in_place_reference"
    assert ev_entry["imported_into_repo"] is False
    # Pre-seed a read-only case in beta (as an existing external source) and inspect across both.
    create_case(ext_beta, case_id="EXT-B-1", title="External Beta Reference")

    _, srcs = load_sources_registry(reg_path)
    fed_list = list_cases_across_sources(srcs)
    assert fed_list["case_count"] == 2
    assert {c["source_id"] for c in fed_list["cases"]} == {"alpha", "beta"}

    fed_search = search_cases_across_sources(srcs, "Alpha")["facets"]["case_search"]["data"]
    assert fed_search["hit_count"] == 1
    assert fed_search["matches"][0]["source_id"] == "alpha"

    fed_audit = audit_sources(srcs, rebuild_index=True)["facets"]["case_audit"]["data"]
    assert fed_audit["all_valid"] is True
    assert fed_audit["total_cases"] == 2
    # Read-only source beta must NOT have index.json rewritten when rebuild_index=True runs.
    assert any(s["source_id"] == "beta" and s["index_rebuilt"] is False for s in fed_audit["sources"])

    # Exporting inside ext_alpha writes directly inside ext_alpha without touching HARNESS_ROOT/records
    ex_env = export_case_dossier(ext_alpha, "EXT-A-1", out_dir=ext_alpha / "EXT-A-1" / "exports", records_dir=ext_alpha / "_records")
    assert (ext_alpha / "EXT-A-1" / "exports" / "EXT-A-1_dossier.md").is_file()
    assert (ext_alpha / "_records" / "case-ext-a-1.md").is_file()
    assert "EXT-A-1" in ex_env["facets"]["case_dossier"]["data"]["dossier_markdown"]

    # 3. CLI source management + blocking mutations against read_only source and omitting --source when ambiguous
    runner = CliRunner()
    res_list = runner.invoke(cli_tr.cli, ["source-list"])
    assert res_list.exit_code == 0
    assert json.loads(res_list.output)["facets"]["data_sources"]["data"]["source_count"] == 2

    res_ro = runner.invoke(cli_tr.cli, ["case-create", "SHOULD-FAIL", "--title", "Read Only", "--source", "beta"])
    assert res_ro.exit_code != 0

    res_cli_list = runner.invoke(cli_tr.cli, ["case-list"])
    assert res_cli_list.exit_code == 0
    assert json.loads(res_cli_list.output)["case_count"] == 2

    # Disconnecting leaves on-disk data completely intact.
    disconnect_data_source("beta", registry_path=reg_path)
    assert (ext_beta / "EXT-B-1" / "case.json").is_file()

    # Re-connecting a folder whose index.json is missing/stale still reports live case_count matching source-list.
    (ext_beta / "index.json").unlink(missing_ok=True)
    reconn = connect_data_source(ext_beta, source_id="beta", registry_path=reg_path)
    assert reconn["facets"]["data_source_connection"]["data"]["case_count"] == 1


def test_cross_source_reasoning_engine_and_cli(tmp_path: Path, monkeypatch: object) -> None:
    from click.testing import CliRunner
    from osint_core.case_manager import (
        add_case_entity,
        add_case_note,
        add_case_task,
        connect_data_source,
        create_case,
        load_sources_registry,
    )
    from osint_core.cross_source_reasoner import reason_across_sources

    sys.path.insert(0, str(HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"))
    import osint_triage as cli_tr  # noqa: E402

    src_a = tmp_path / "vault_a"
    src_b = tmp_path / "vault_b"
    src_drops = tmp_path / "raw_drops"
    for d in (src_a, src_b, src_drops):
        d.mkdir()
    reg_path = tmp_path / "state" / "sources.json"
    monkeypatch.setenv("HARNESS_OSINT_SOURCES_FILE", str(reg_path))  # type: ignore[attr-defined]

    connect_data_source(src_a, source_id="alpha", label="Active Alpha", mode="read_write", registry_path=reg_path)
    connect_data_source(src_b, source_id="archive", label="Archive Beta", mode="read_only", registry_path=reg_path)
    connect_data_source(src_drops, source_id="drops", label="Raw Drops", mode="read_only", registry_path=reg_path)

    create_case(src_a, case_id="CASE-A-1", title="Acme Beacon Review")
    add_case_entity(src_a, "CASE-A-1", entity_type="org", value="Acme Corp")
    add_case_entity(src_a, "CASE-A-1", entity_type="domain", value="c2.example.org")
    add_case_task(src_a, "CASE-A-1", title="Pivot shared C2 infrastructure", priority="high")

    create_case(src_b, case_id="CASE-B-9", title="Historical Acme Holding Case")
    add_case_entity(src_b, "CASE-B-9", entity_type="org", value="ACME Corporation LLC")
    add_case_note(src_b, "CASE-B-9", note="Observed relay 93.184.216.34 talking to c2.example.org", hypothesis_id="H-001")

    # Drop a raw unindexed capture file directly into the third external folder.
    (src_drops / "beacon_capture.json").write_text(
        json.dumps({"observed_ip": "93.184.216.34", "beacon_url": "https://c2.example.org/checkin"}),
        encoding="utf-8",
    )

    _, srcs = load_sources_registry(reg_path)
    env = reason_across_sources(srcs, question="How are Acme and c2.example.org connected across sources?")
    data = env["facets"]["cross_source_reasoning"]["data"]

    assert data["source_count"] == 3
    assert data["cross_source_bridge_count"] >= 3
    bridge_vals = {(b["entity_type"], b["value"]): b for b in data["cross_source_bridges"]}
    assert ("domain", "c2.example.org") in bridge_vals
    assert bridge_vals[("domain", "c2.example.org")]["source_count"] == 3
    assert ("ip", "93.184.216.34") in bridge_vals
    assert ("org_norm", "acme") in bridge_vals

    assert data["cluster_count"] >= 1
    top_cluster = data["clusters"][0]
    assert top_cluster["cross_source"] is True
    assert top_cluster["source_count"] == 3
    assert len(data["hypotheses"]) == 1
    assert len(data["recommended_actions"]) >= 1
    assert len(data["timeline"]) >= 6
    assert "c2.example.org" in data["summary_markdown"]
    assert "flowchart LR" in data["mermaid_graph"]

    # CLI test for case-reason (JSON and Markdown modes)
    runner = CliRunner()
    res_json = runner.invoke(cli_tr.cli, ["case-reason", "Trace Acme C2", "--indicator", "93.184.216.34"])
    assert res_json.exit_code == 0
    reason_env = json.loads(res_json.output)
    assert reason_env["facets"]["cross_source_reasoning"]["data"]["cluster_count"] >= 1

    # kg-export projects case-reason bridges/clusters (inferred=True) and case_record entities (inferred=False).
    reason_kg = case_bundle.export_knowledge_graph_triples(reason_env)
    preds = {(t["predicate"], t["inferred"]) for t in reason_kg["triples"]}
    assert ("groups_node", True) in preds
    assert ("mentions_domain", True) in preds
    # Canonical case:<CASE_ID> unifies case-reason clusters and case_record nodes with valid_from set.
    assert any(t["predicate"] == "groups_node" and t["object"] == "case:CASE-A-1" and t.get("valid_from") for t in reason_kg["triples"])

    case_show_env = json.loads(runner.invoke(cli_tr.cli, ["case-show", "CASE-A-1", "--source", "alpha"]).output)
    case_kg = case_bundle.export_knowledge_graph_triples(case_show_env)
    assert any(
        t["subject"] == "case:CASE-A-1"
        and t["predicate"] == "tracks_entity"
        and t["object"] == "org:Acme Corp"
        and t["inferred"] is False
        and t.get("valid_from")
        for t in case_kg["triples"]
    )

    raw_case_kg = case_bundle.export_knowledge_graph_triples(json.loads((src_a / "CASE-A-1" / "case.json").read_text(encoding="utf-8")))
    assert raw_case_kg["subject"] == "case:CASE-A-1"
    assert any(t["object"] == "domain:c2.example.org" for t in raw_case_kg["triples"])

    res_md = runner.invoke(cli_tr.cli, ["case-reason", "--format", "markdown"])
    assert res_md.exit_code == 0
    assert "# Cross-Source OSINT Reasoning Brief" in res_md.output


def test_workspace_init_scaffolding_and_idempotency(tmp_path: Path, monkeypatch: object) -> None:
    from osint_core.case_manager import WORKSPACE_STANDARD_DIRS, init_investigation_workspace

    sys.path.insert(0, str(HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"))
    import osint_triage as cli_tr  # noqa: E402

    in_repo_ws = HARNESS_ROOT / "_should_never_init_ws"
    with pytest.raises(TargetFailure) as exc_info:
        init_investigation_workspace(in_repo_ws)
    assert exc_info.value.category == "unavailable"
    assert not in_repo_ws.exists()

    reg_path = tmp_path / "state" / "sources.json"
    monkeypatch.setenv("HARNESS_OSINT_SOURCES_FILE", str(reg_path))  # type: ignore[attr-defined]
    ws_root = tmp_path / "new_investigation"

    runner = CliRunner()
    res = runner.invoke(cli_tr.cli, ["workspace-init", str(ws_root), "--label", "New Investigation", "--kind", "synced_cloud"])
    assert res.exit_code == 0, res.output
    ws_data = json.loads(res.output)["facets"]["workspace_init"]["data"]
    assert ws_data["created_dirs"] == list(WORKSPACE_STANDARD_DIRS)
    assert ws_data["connected_source"]["kind"] == "synced_cloud"
    assert (ws_root / "cases" / "index.json").is_file()
    assert (ws_root / "_records" / "_index.md").is_file()
    readme_file = ws_root / "README.md"
    assert readme_file.is_file()
    readme_file.write_text("# Custom Notes\n", encoding="utf-8")

    # Auto-connected cases/ directory works directly with case-create without --source or --cases-dir.
    res_case = runner.invoke(cli_tr.cli, ["case-create", "WS-001", "--title", "Initial Lead"])
    assert res_case.exit_code == 0, res_case.output
    assert (ws_root / "cases" / "WS-001" / "case.json").is_file()

    # Re-running workspace-init is idempotent and preserves existing files.
    res2 = runner.invoke(cli_tr.cli, ["workspace-init", str(ws_root)])
    assert res2.exit_code == 0, res2.output
    ws_data2 = json.loads(res2.output)["facets"]["workspace_init"]["data"]
    assert ws_data2["created_dirs"] == []
    assert ws_data2["created_files"] == []
    assert readme_file.read_text(encoding="utf-8") == "# Custom Notes\n"
