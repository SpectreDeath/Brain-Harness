"""Wave 2 tests: ASN/BGP, pure-stdlib X.509/PEM parser, SPF directives, trackers, OOXML/PDF/JPEG & fuzzing."""

from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path
import random
import struct
import sys
from types import ModuleType
import zipfile

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from osint_core import archive_media, infra_recon, infra_tls_asn, triage  # noqa: E402
from osint_core.io_guard import BudgetExceededError, Budgets, TargetFailure  # noqa: E402


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _der_tlv(tag: int, body: bytes) -> bytes:
    n = len(body)
    if n < 0x80:
        l_enc = bytes([n])
    elif n < 0x100:
        l_enc = bytes([0x81, n])
    else:
        l_enc = bytes([0x82, n >> 8, n & 0xFF])
    return bytes([tag]) + l_enc + body


def _build_synthetic_x509_der() -> bytes:
    # Minimal X.509 v3 DER certificate with Subject CN/O, Issuer CN, Validity, SANs
    ver = _der_tlv(0xA0, _der_tlv(0x02, b"\x02"))  # v3
    serial = _der_tlv(0x02, b"\x01\x02\x03")
    sigalg = _der_tlv(0x30, _der_tlv(0x06, b"\x2a\x86\x48\x86\xf7\x0d\x01\x01\x0b"))  # sha256RSA

    def _rdn(oid_b: bytes, val: str) -> bytes:
        return _der_tlv(0x31, _der_tlv(0x30, _der_tlv(0x06, oid_b) + _der_tlv(0x0C, val.encode("utf-8"))))

    issuer = _der_tlv(0x30, _rdn(b"\x55\x04\x03", "Demo Issuing CA"))
    validity = _der_tlv(0x30, _der_tlv(0x17, b"260101000000Z") + _der_tlv(0x17, b"270101000000Z"))
    subject = _der_tlv(0x30, _rdn(b"\x55\x04\x03", "app.example.org") + _rdn(b"\x55\x04\x0a", "Example Org"))
    spki = _der_tlv(0x30, b"\x00")

    san_seq = _der_tlv(0x30, _der_tlv(0x82, b"app.example.org") + _der_tlv(0x82, b"api.example.org"))
    san_ext = _der_tlv(0x30, _der_tlv(0x06, b"\x55\x1d\x11") + _der_tlv(0x04, san_seq))
    bc_ext = _der_tlv(0x30, _der_tlv(0x06, b"\x55\x1d\x13") + _der_tlv(0x04, _der_tlv(0x30, b"")))
    exts = _der_tlv(0xA3, _der_tlv(0x30, san_ext + bc_ext))

    tbs = _der_tlv(0x30, ver + serial + sigalg + issuer + validity + subject + spki + exts)
    return _der_tlv(0x30, tbs + sigalg + _der_tlv(0x03, b"\x00\x01\x02"))


def test_asn_bgp_and_tls_cert_parsing(tmp_path: Path) -> None:
    asn_p = tmp_path / "ripe.json"
    asn_p.write_text(json.dumps({"data": {"resource": "93.184.216.34", "asns": ["15133"], "prefix": "93.184.216.0/24", "holder": "EDGECAST"}}), encoding="utf-8")
    env_asn = infra_tls_asn.inspect_asn_bgp(asn_p)
    assert env_asn["artifact"]["detected_kind"] == "osint_asn_bgp"
    assert env_asn["facets"]["asn_bgp"]["data"]["asns"] == ["15133"]
    assert triage.triage_target(asn_p)["artifact"]["detected_kind"] == "osint_asn_bgp"

    der = _build_synthetic_x509_der()
    b64 = base64.b64encode(der).decode("ascii")
    pem_p = tmp_path / "cert.pem"
    pem_p.write_text(f"-----BEGIN CERTIFICATE-----\n{b64}\n-----END CERTIFICATE-----\n", encoding="utf-8")

    env_tls = infra_tls_asn.inspect_tls_cert(pem_p)
    lead = env_tls["facets"]["tls_certificate"]["data"]["leaf"]
    assert lead["version"] == 3
    assert lead["subject"]["CN"] == "app.example.org"
    assert lead["subject"]["O"] == "Example Org"
    assert lead["issuer"]["CN"] == "Demo Issuing CA"
    assert lead["subject_alt_names"] == ["app.example.org", "api.example.org"]
    assert lead["is_ca"] is False

    # Truncated DER triggers TargetFailure("truncated")
    bad_der = tmp_path / "trunc.der"
    bad_der.write_bytes(der[:12])
    with pytest.raises(TargetFailure) as exc:
        infra_tls_asn.inspect_tls_cert(bad_der)
    assert exc.value.failure_kind in ("truncated", "malformed")

    cli_inf = _load_cli("osint_infra.py", "osint_inf_w2")
    assert CliRunner().invoke(cli_inf.cli, ["asn", str(asn_p)]).exit_code == 0
    assert CliRunner().invoke(cli_inf.cli, ["tls-cert", str(pem_p)]).exit_code == 0


def test_deep_spf_caa_and_web_trackers(tmp_path: Path) -> None:
    dns_p = tmp_path / "dns_spf.json"
    dns_p.write_text(json.dumps({
        "Answer": [
            {"name": "example.org.", "type": 16, "TTL": 300, "data": "\"v=spf1 include:_spf.google.com ip4:198.51.100.0/24 +all\""},
            {"name": "default._bimi.example.org.", "type": 16, "TTL": 300, "data": "\"v=BIMI1; l=https://example.org/logo.svg\""},
            {"name": "example.org.", "type": 257, "TTL": 300, "data": "0 issue \"letsencrypt.org\""},
        ]
    }), encoding="utf-8")
    env_dns = infra_recon.inspect_dns(dns_p)
    posture = env_dns["facets"]["email_auth_posture"]["data"]
    assert posture["permissive_spf"] is True
    assert posture["spf_parsed"][0]["includes"] == ["_spf.google.com"]
    assert posture["spf_parsed"][0]["ip4"] == ["198.51.100.0/24"]
    assert env_dns["facets"]["dns_records"]["data"]["caa_records"] == ['0 issue "letsencrypt.org"']

    web_p = tmp_path / "trackers.html"
    web_p.write_text(
        "<html><head><link rel='icon' href='/favicon.ico'>"
        "<meta name='google-site-verification' content='tok123'>"
        "<script>gtag('config','G-ABCDE12345'); fbq('init', '9876543210123');</script>"
        "</head><body>GTM-XYZ999 UA-12345-1 pub-1234567890123456</body></html>",
        encoding="utf-8",
    )
    ws = infra_recon.inspect_web_surface(web_p)["facets"]["web_surface"]["data"]
    kinds_ids = {(t["kind"], t["id"]) for t in ws["tracker_ids"]}
    assert ("ga4", "G-ABCDE12345") in kinds_ids
    assert ("gtm", "GTM-XYZ999") in kinds_ids
    assert ("ga_ua", "UA-12345-1") in kinds_ids
    assert ("adsense_pub", "pub-1234567890123456") in kinds_ids
    assert ("fb_pixel", "9876543210123") in kinds_ids
    assert ws["favicon_href"] == "/favicon.ico"
    assert ws["verification_tokens"][0]["name"] == "google-site-verification"


def test_ooxml_zip_slip_xxe_pdf_utf16_xmp_and_fuzz(tmp_path: Path) -> None:
    docx_p = tmp_path / "brief.docx"
    core_xml = '<?xml version="1.0"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>Bob Investigator</dc:creator><dc:title>Case Alpha</dc:title></cp:coreProperties>'
    app_xml = '<?xml version="1.0"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Microsoft Word</Application><Company>Acme OSINT</Company></Properties>'
    with zipfile.ZipFile(docx_p, "w") as zf:
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("docProps/app.xml", app_xml)

    env_docx = archive_media.inspect_media_or_doc_metadata(docx_p)
    assert env_docx["artifact"]["detected_kind"] == "doc_ooxml"
    props = env_docx["facets"]["document_metadata"]["data"]["properties"]
    assert props["creator"] == "Bob Investigator"
    assert props["Company"] == "Acme OSINT"

    # Zip-Slip in docx blocked
    evil_zip = tmp_path / "slip.docx"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../evil.txt", "x")
        zf.writestr("docProps/core.xml", core_xml)
    with pytest.raises(TargetFailure) as slip_exc:
        archive_media.inspect_media_or_doc_metadata(evil_zip)
    assert slip_exc.value.failure_kind == "malformed"

    # XXE inside docProps/core.xml blocked
    xxe_docx = tmp_path / "xxe.docx"
    with zipfile.ZipFile(xxe_docx, "w") as zf:
        zf.writestr("docProps/core.xml", '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x SYSTEM "file:///etc/passwd">]><coreProperties/>')
    with pytest.raises(TargetFailure) as xxe_exc:
        archive_media.inspect_media_or_doc_metadata(xxe_docx)
    assert xxe_exc.value.failure_kind == "malformed"

    # UTF-16BE hex string + XMP in PDF
    author_utf16 = "FEFF" + "Alice Author".encode("utf-16-be").hex()
    pdf_p = tmp_path / "xmp.pdf"
    pdf_p.write_bytes(
        f"%PDF-1.7\n1 0 obj << /Author <{author_utf16}> >> endobj\n"
        "<x:xmpmeta xmlns:x='adobe:ns:meta/' xmlns:xmp='http://ns.adobe.com/xap/1.0/'><xmp:CreatorTool>QPDF Writer</xmp:CreatorTool></x:xmpmeta>\n".encode("latin-1")
    )
    env_pdf = archive_media.inspect_media_or_doc_metadata(pdf_p)
    assert env_pdf["facets"]["document_metadata"]["data"]["info_fields"]["Author"] == "Alice Author"
    assert env_pdf["facets"]["document_metadata"]["data"]["xmp_fields"]["CreatorTool"] == "QPDF Writer"

    # Deterministic 1-byte mutation fuzzing on PDF/DOCX/JPEG must never crash unhandled
    rng = random.Random(42)
    base_blobs = [pdf_p.read_bytes(), docx_p.read_bytes(), b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00II*\x00\x08\x00\x00\x00\xff\xd9"]
    fuzz_p = tmp_path / "fuzz.bin"
    for blob in base_blobs:
        for _ in range(15):
            mut = bytearray(blob)
            idx = rng.randrange(len(mut))
            mut[idx] ^= rng.randint(1, 255)
            fuzz_p.write_bytes(bytes(mut))
            try:
                archive_media.inspect_media_or_doc_metadata(fuzz_p)
            except (TargetFailure, BudgetExceededError):
                pass
