"""Passive unified RE triage gateway: entropy, polyglots, redacted IOCs, optional YARA, auto-routing & HTML briefs."""

from __future__ import annotations

from collections import Counter
import math
from pathlib import Path
import re
import struct
from typing import Any
import zipfile

from ._bnd_bytecode import is_hermes_bytecode, is_lua_bytecode
from ._dd_web_captures import has_qlog_header
from ._fw_boot import has_android_super_header, has_esp_nvs_header
from ._fw_mcuboot import has_mcuboot_header
from ._fw_containers import UF2_MAGIC_START0, UF2_MAGIC_START1, has_uefi_nvram_store
from ._fw_dtb import DTBO_MAGIC, FDT_MAGIC
from ._fw_romfs import has_romfs_magic
from ._fw_ubi import has_ubi_magic
from ._log_audit_unix import has_auditd_header, has_k8s_audit_header, has_systemd_journal_magic
from ._pkg_archives import _EXPOSURE_RULES, _redact, scan_bytes_for_exposure
from ._pkg_iso9660 import has_iso9660_magic
from .binary_forensics import inspect_binary
from .bundle_audit import (
    inspect_godot_pck,
    inspect_hermes_bytecode,
    inspect_il2cpp_metadata,
    inspect_lua_bytecode,
    inspect_macos_pkg,
    inspect_unityfs,
    inspect_v8_cache,
    inspect_wxapkg,
)
from .data_debug_forensics import inspect_apple_ips, inspect_asset_header, inspect_erlang_beam, inspect_sqlite, inspect_web_capture
from .envelope import CoverageDeclaration, FacetAvailability, build_envelope, make_artifact, make_facet, make_signature
from .firmware_carve import inspect_boot_or_flash, inspect_gpu_shader, inspect_romfs_image, inspect_ubi_image
from .firmware_forensics import inspect_firmware_image
from .forensic_logs import inspect_audit_log, inspect_evtx, inspect_ntfs_metadata, inspect_pcap
from .html_brief import bar_chart, esc, mermaid_block, mermaid_label, meta_grid, render_page, section, table
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path, sha256_file
from .model_audit import audit_pickle_artifact, inspect_model_artifact
from .package_audit import inspect_package
from .release_diff import audit_release_exposure, dir_digest

_ASCII_RE = re.compile(rb"[\x20-\x7e]{4,512}")
_UTF16LE_RE = re.compile(rb"(?:[\x20-\x7e]\x00){4,256}")
_URL_RE = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{4,200}")
_IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b")
_DOMAIN_RE = re.compile(r"\b(?:[a-z0-9-]{2,63}\.)+(?:com|net|org|io|dev|app|ru|cn|onion|local|internal)\b", re.IGNORECASE)

_PACKER_MARKERS = (b"UPX!", b"UPX0", b"UPX1", b"ASPack", b"MPRESS", b".nsp0", b"MEI\x0c", b"PyInstaller")
_POLYGLOT_MAGICS: tuple[tuple[bytes, str], ...] = (
    (b"\x7fELF", "elf"),
    (b"MZ", "pe_or_dos"),
    (b"PK\x03\x04", "zip_local_header"),
    (b"PK\x05\x06", "zip_eocd"),
    (b"%PDF-", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"SQLite format 3\x00", "sqlite3"),
    (b"\xd0\x0d\xfe\xed", "fdt_dtb"),
)


def shannon_entropy(data: bytes | memoryview) -> float:
    """Compute Shannon entropy in bits/byte [0.0, 8.0]."""
    n = len(data)
    if n == 0:
        return 0.0
    counts = Counter(data)
    ent = 0.0
    for c in counts.values():
        p = c / n
        ent -= p * math.log2(p)
    return round(ent, 4)


def detect_polyglots_bytes(data: bytes) -> list[dict[str, Any]]:
    """Detect embedded or appended secondary container signatures at non-zero offsets."""
    findings: list[dict[str, Any]] = []
    # Bound scan window cleanly to first 1 MiB + tail 64 KiB
    windows: list[tuple[int, bytes]] = [(0, data[: 1024 * 1024])]
    if len(data) > 1024 * 1024:
        tail_off = max(1024 * 1024, len(data) - 65536)
        windows.append((tail_off, data[tail_off:]))

    seen: set[tuple[str, int]] = set()
    for base_off, chunk in windows:
        for magic, label in _POLYGLOT_MAGICS:
            start = 1 if base_off == 0 else 0
            while len(findings) < 32:
                idx = chunk.find(magic, start)
                if idx < 0:
                    break
                abs_off = base_off + idx
                if abs_off > 0 and (label, abs_off) not in seen:
                    seen.add((label, abs_off))
                    findings.append({"signature": label, "offset": abs_off})
                start = idx + len(magic)
    return findings


_MAX_ENTROPY_WINDOWS = 512
_MAX_PACKER_SCAN_BYTES = 2 * 1024 * 1024
_MAX_ASCII_SCAN_BYTES = 4 * 1024 * 1024
_MAX_UTF16_SCAN_BYTES = 2 * 1024 * 1024
_MAX_IOC_JOIN_STRINGS = 2000
_MAX_IOC_SAMPLE_STRINGS = 200
_MAX_IOC_LIST_ITEMS = 100
_MAX_EXPOSURE_FINDINGS = 100


def _analyze_entropy_bytes(data: bytes, *, window_size: int = 256) -> dict[str, Any]:
    overall = shannon_entropy(data)
    win_ents: list[float] = []
    step = max(64, window_size)
    window_limit = step * _MAX_ENTROPY_WINDOWS
    bytes_not_windowed = max(0, len(data) - window_limit)
    if len(data) > 0:
        for off in range(0, min(len(data), window_limit), step):
            win_ents.append(shannon_entropy(data[off : off + step]))
    high_wins = sum(1 for e in win_ents if e >= 7.2)
    high_ratio = round(high_wins / len(win_ents), 4) if win_ents else 0.0
    packer_bytes_unscanned = max(0, len(data) - _MAX_PACKER_SCAN_BYTES)
    packer_hits = [m.decode("latin-1", errors="replace") for m in _PACKER_MARKERS if m in data[:_MAX_PACKER_SCAN_BYTES]]
    packed_suspect = overall >= 7.2 or high_ratio >= 0.65 or bool(packer_hits)
    return {
        "overall_entropy": overall,
        "window_size": window_size,
        "windows_sampled": len(win_ents),
        "windows_truncated": bytes_not_windowed > 0,
        "bytes_not_windowed": bytes_not_windowed,
        "packer_scan_truncated": packer_bytes_unscanned > 0,
        "bytes_not_packer_scanned": packer_bytes_unscanned,
        "max_window_entropy": max(win_ents) if win_ents else overall,
        "min_window_entropy": min(win_ents) if win_ents else overall,
        "high_entropy_windows": high_wins,
        "high_entropy_ratio": high_ratio,
        "packer_markers": packer_hits,
        "packed_suspect": packed_suspect,
    }


def _entropy_coverage(ent: dict[str, Any]) -> CoverageDeclaration:
    if ent["windows_truncated"] or ent["packer_scan_truncated"]:
        omitted_bytes = max(int(ent["bytes_not_windowed"]), int(ent["bytes_not_packer_scanned"]))
        return CoverageDeclaration.partial(omitted_count=omitted_bytes, scope="root", truncated=True)
    return CoverageDeclaration.complete("root")


def analyze_entropy(path: str | Path, *, window_size: int = 256, budgets: Budgets | None = None) -> dict[str, Any]:
    """Analyze byte-level entropy & packing indicators inside bounded read limits."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="entropy")
    digest = sha256_file(p, max_bytes=b.max_bytes, operation="entropy_hash")
    ent = _analyze_entropy_bytes(raw, window_size=window_size)
    polys = detect_polyglots_bytes(raw)
    art = make_artifact(sanitize_path(p), digest, len(raw), "entropy-analysis", f"entropy={ent['overall_entropy']:.2f} packed={ent['packed_suspect']}")
    facets = {
        "entropy": make_facet("entropy", ent, coverage=_entropy_coverage(ent)),
        "polyglots": make_facet("polyglots", polys, coverage=CoverageDeclaration.complete("root"), item_count=len(polys)),
    }
    sigs = [make_signature("heuristic", "entropy_profile", {"overall": ent["overall_entropy"], "packed_suspect": ent["packed_suspect"]})]
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="re_triage.entropy", budgets=b)


def _scrub_secret_spans(raw_text: bytes) -> str:
    """Redact only recognized secret spans inside a string while preserving URLs/IPs/benign text."""
    out = raw_text
    for rule_id, rx in _EXPOSURE_RULES:
        out = rx.sub(lambda m: f"[REDACTED:{rule_id}:{_redact(m.group(0))}]".encode("utf-8"), out)
    return out.decode("utf-8", errors="replace")


def _extract_iocs_bytes(data: bytes, *, min_len: int = 4, max_records: int = 10_000) -> dict[str, Any]:
    # Scrub raw bytes first for secrets before returning strings
    ascii_truncated = len(data) > _MAX_ASCII_SCAN_BYTES
    utf16_truncated = len(data) > _MAX_UTF16_SCAN_BYTES
    exposures = scan_bytes_for_exposure(data[:_MAX_ASCII_SCAN_BYTES], "target", max_findings=_MAX_EXPOSURE_FINDINGS)
    exposures_truncated = ascii_truncated or len(exposures) >= _MAX_EXPOSURE_FINDINGS
    raw_strings: list[str] = []
    seen: set[str] = set()
    omitted_strings = 0
    for m in _ASCII_RE.finditer(data[:_MAX_ASCII_SCAN_BYTES]):
        s_raw = m.group(0)
        if len(s_raw) >= min_len:
            scrubbed = _scrub_secret_spans(s_raw)
            if scrubbed not in seen:
                seen.add(scrubbed)
                if len(raw_strings) >= max_records:
                    omitted_strings += 1
                else:
                    raw_strings.append(scrubbed)
    for m in _UTF16LE_RE.finditer(data[:_MAX_UTF16_SCAN_BYTES]):
        s_txt = m.group(0).decode("utf-16-le", errors="ignore")
        if len(s_txt) >= min_len:
            scrubbed = _scrub_secret_spans(s_txt.encode("utf-8", errors="replace"))
            if scrubbed not in seen:
                seen.add(scrubbed)
                if len(raw_strings) >= max_records:
                    omitted_strings += 1
                else:
                    raw_strings.append(scrubbed)

    joined_truncated = len(raw_strings) > _MAX_IOC_JOIN_STRINGS
    joined = "\n".join(raw_strings[:_MAX_IOC_JOIN_STRINGS])
    all_urls = sorted(set(_URL_RE.findall(joined)))
    all_ipv4s = sorted(set(_IPV4_RE.findall(joined)))
    all_domains = sorted(set(_DOMAIN_RE.findall(joined)))
    urls = all_urls[:_MAX_IOC_LIST_ITEMS]
    ipv4s = all_ipv4s[:_MAX_IOC_LIST_ITEMS]
    domains = all_domains[:_MAX_IOC_LIST_ITEMS]

    return {
        "string_count": len(raw_strings),
        "sample_strings": raw_strings[:_MAX_IOC_SAMPLE_STRINGS],
        "sample_strings_omitted": max(0, len(raw_strings) - _MAX_IOC_SAMPLE_STRINGS),
        "strings_truncated": omitted_strings > 0,
        "omitted_strings": omitted_strings,
        "scan_truncated": ascii_truncated or utf16_truncated or joined_truncated,
        "bytes_not_ascii_scanned": max(0, len(data) - _MAX_ASCII_SCAN_BYTES),
        "bytes_not_utf16_scanned": max(0, len(data) - _MAX_UTF16_SCAN_BYTES),
        "urls": urls,
        "omitted_urls": max(0, len(all_urls) - len(urls)),
        "ipv4_addresses": ipv4s,
        "omitted_ipv4s": max(0, len(all_ipv4s) - len(ipv4s)),
        "domains": domains,
        "omitted_domains": max(0, len(all_domains) - len(domains)),
        "secret_exposure_hits": exposures,
        "exposures_truncated": exposures_truncated,
    }


def _iocs_coverage(iocs: dict[str, Any]) -> CoverageDeclaration:
    omitted_items = (
        int(iocs["omitted_strings"])
        + int(iocs["omitted_urls"])
        + int(iocs["omitted_ipv4s"])
        + int(iocs["omitted_domains"])
        + int(iocs["sample_strings_omitted"])
    )
    if iocs["strings_truncated"] or iocs["scan_truncated"] or iocs["exposures_truncated"] or omitted_items > 0:
        return CoverageDeclaration.partial(omitted_count=omitted_items, scope="container-entries", truncated=True)
    return CoverageDeclaration.complete("container-entries")


def extract_strings_and_iocs(path: str | Path, *, min_len: int = 4, budgets: Budgets | None = None) -> dict[str, Any]:
    """Extract ASCII/UTF-16LE strings and classify IOCs with automatic secret redaction."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="strings")
    digest = sha256_file(p, max_bytes=b.max_bytes, operation="strings_hash")
    iocs = _extract_iocs_bytes(raw, min_len=min_len, max_records=b.max_records)
    cov = _iocs_coverage(iocs)
    art = make_artifact(sanitize_path(p), digest, len(raw), "strings-iocs", f"{iocs['string_count']} strings")
    facets = {"strings_iocs": make_facet("strings_iocs", iocs, coverage=cov, item_count=iocs["string_count"])}
    sigs = [make_signature("ioc_summary", "strings_and_iocs", {"urls": len(iocs["urls"]), "secrets": len(iocs["secret_exposure_hits"])})]
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="re_triage.strings", budgets=b)


def scan_yara(path: str | Path, rules_path: str | Path | None = None, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Optional passive YARA scanner with explicit FacetAvailability when yara-python is absent."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="yara_scan")
    digest = sha256_file(p, max_bytes=b.max_bytes, operation="yara_hash")
    art = make_artifact(sanitize_path(p), digest, len(raw), "yara-scan", "YARA passive scan")

    try:
        import yara  # type: ignore[import-not-found]
    except ImportError:
        facets = {
            "yara_matches": make_facet(
                "yara_matches",
                availability=FacetAvailability(False, "Optional yara-python package is not installed in this environment."),
            )
        }
        return build_envelope(artifact=art, facets=facets, signatures=[], tool="re_triage.yara", budgets=b)

    if not rules_path:
        facets = {
            "yara_matches": make_facet(
                "yara_matches",
                availability=FacetAvailability(False, "No --rules YARA rule file supplied."),
            )
        }
        return build_envelope(artifact=art, facets=facets, signatures=[], tool="re_triage.yara", budgets=b)

    rules_src = bounded_read_bytes(Path(rules_path), b.max_member_bytes, operation="read_yara_rules").decode("utf-8", errors="replace")
    compiled = yara.compile(source=rules_src)
    matches = [{"rule": m.rule, "tags": list(m.tags)} for m in compiled.match(data=raw, timeout=5)]
    facets = {"yara_matches": make_facet("yara_matches", matches, item_count=len(matches))}
    sigs = [make_signature("yara", m["rule"]) for m in matches[:16]]
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="re_triage.yara", budgets=b)


def _route_specialist(path: Path, raw: bytes, budgets: Budgets) -> tuple[str | None, dict[str, Any] | None]:
    ext = path.suffix.lower()
    head = raw[:128]
    # Native binaries (ELF, PE, Mach-O, WASM)
    if (
        head.startswith(b"\x7fELF")
        or head.startswith(b"MZ")
        or head[:4] in (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\x00asm")
    ):
        return "binary_forensics", inspect_binary(path, budgets=budgets)
    # Firmware containers (DTB, DTBO, Image4, UEFI _FVH, UF2, iHex, SREC)
    if len(head) >= 4 and struct.unpack_from(">I", head, 0)[0] in (FDT_MAGIC, DTBO_MAGIC):
        return "firmware_forensics", inspect_firmware_image(path, budgets=budgets)
    if head.startswith(b"\x30") and (b"IMG4" in head[:32] or b"IM4P" in head[:32] or b"IM4M" in head[:32]):
        return "firmware_forensics", inspect_firmware_image(path, budgets=budgets)
    if len(head) >= 44 and head[40:44] == b"_FVH":
        return "firmware_forensics", inspect_firmware_image(path, budgets=budgets)
    if len(raw) >= 512 and struct.unpack_from("<II", head, 0) == (UF2_MAGIC_START0, UF2_MAGIC_START1):
        return "firmware_forensics", inspect_firmware_image(path, budgets=budgets)
    if has_uefi_nvram_store(raw):
        return "firmware_forensics", inspect_firmware_image(path, budgets=budgets)
    stripped_head = head.lstrip()
    if ext in (".hex", ".ihex", ".srec", ".s19", ".s28", ".s37") or stripped_head.startswith(b":") or (
        stripped_head.startswith(b"S") and len(stripped_head) >= 2 and chr(stripped_head[1]).isdigit()
    ):
        return "firmware_forensics", inspect_firmware_image(path, budgets=budgets)
    # BEAM / SQLite / IPS / Assets
    if head.startswith(b"FOR1") and head[8:12] == b"BEAM":
        return "data_debug_forensics.beam", inspect_erlang_beam(path, budgets=budgets)
    if head[:16] == b"SQLite format 3\x00":
        return "data_debug_forensics.sqlite", inspect_sqlite(path, budgets=budgets)
    if ext == ".ips":
        return "data_debug_forensics.ips", inspect_apple_ips(path, budgets=budgets)
    if head[:4] in (b"DDS ", b"glTF", b"OggS") or head[:12] in (b"\xabKTX 20\xbb\r\n\x1a\n", b"\xabKTX 11\xbb\r\n\x1a\n"):
        return "data_debug_forensics.asset", inspect_asset_header(path, budgets=budgets)
    # Wave 3: ML models & pickle streams
    if head[:4] == b"GGUF" or ext == ".safetensors":
        return "model_audit.model", inspect_model_artifact(path, budgets=budgets)
    if ext in (".pkl", ".pickle", ".pt", ".pth"):
        return "model_audit.pickle", audit_pickle_artifact(path, budgets=budgets)
    # Wave 3: Standalone/game/macOS containers
    if head[:4] == b"GDPC" or ext == ".pck":
        return "bundle_audit.godot_pck", inspect_godot_pck(path, budgets=budgets)
    if head.startswith(b"UnityFS\x00"):
        return "bundle_audit.unityfs", inspect_unityfs(path, budgets=budgets)
    if len(head) >= 8 and struct.unpack_from("<I", head, 0)[0] == 0xFAB11BAF:
        return "bundle_audit.il2cpp", inspect_il2cpp_metadata(path, budgets=budgets)
    if head[:4] == b"xar!":
        return "bundle_audit.macos_pkg", inspect_macos_pkg(path, budgets=budgets)
    if ext == ".wxapkg" or (len(head) >= 14 and head[0] == 0xBE and head[13] == 0xED):
        return "bundle_audit.wxapkg", inspect_wxapkg(path, budgets=budgets)
    if ext == ".jsc" and len(head) >= 4 and (struct.unpack_from("<I", head, 0)[0] & 0xFFFF0000) == 0xC0DE0000:
        return "bundle_audit.v8_cache", inspect_v8_cache(path, budgets=budgets)
    if is_hermes_bytecode(raw) or ext == ".hbc":
        return "bundle_audit.hermes_bytecode", inspect_hermes_bytecode(path, budgets=budgets)
    if is_lua_bytecode(raw) or ext == ".luac":
        return "bundle_audit.lua_bytecode", inspect_lua_bytecode(path, budgets=budgets)
    # Wave 3 & Wave 4: Boot/flash, UBI, romfs, Android super & GPU shaders
    if has_ubi_magic(raw):
        return "firmware_carve.ubi", inspect_ubi_image(path, budgets=budgets)
    if has_romfs_magic(raw):
        return "firmware_carve.romfs", inspect_romfs_image(path, budgets=budgets)
    if (
        head.startswith(b"ANDROID!")
        or head[:4] in (b"AVB0", b"CrAU", b"bFLT")
        or struct.unpack_from("<I", head, 0)[0] == 0xED26FF3A
        or struct.unpack_from(">I", head, 0)[0] == 0x27051956
        or has_android_super_header(raw)
        or has_esp_nvs_header(raw)
        or has_mcuboot_header(raw)
    ):
        return "firmware_carve.boot", inspect_boot_or_flash(path, budgets=budgets)
    if head[:4] in (b"DXBC", b"MTLB") or struct.unpack_from("<I", head, 0)[0] == 0x07230203 or struct.unpack_from(">I", head, 0)[0] == 0x07230203:
        return "firmware_carve.gpu_shader", inspect_gpu_shader(path, budgets=budgets)
    # Wave 3: EVTX, PCAP/PCAPNG, NTFS
    if head.startswith(b"ElfFile\x00") or ext == ".evtx":
        return "forensic_logs.evtx", inspect_evtx(path, budgets=budgets)
    if ext in (".pcap", ".pcapng") or struct.unpack_from("<I", head, 0)[0] in (0xA1B2C3D4, 0xA1B23C4D, 0x0A0D0D0A):
        return "forensic_logs.pcap", inspect_pcap(path, budgets=budgets)
    if len(raw) >= 1024 and head[:4] == b"FILE" and ext in (".mft", ".bin"):
        return "forensic_logs.ntfs", inspect_ntfs_metadata(path, budgets=budgets)
    if has_systemd_journal_magic(raw) or has_k8s_audit_header(raw) or has_auditd_header(raw):
        return "forensic_logs.audit_log", inspect_audit_log(path, budgets=budgets)
    # Offline web captures (SAZ, Playwright trace ZIP, qlog)
    if ext in (".saz", ".qlog", ".sqlog") or has_qlog_header(raw):
        return "data_debug_forensics.capture", inspect_web_capture(path, budgets=budgets)
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path, "r") as zf:
                znames = zf.namelist()[:200]
            if any(n.endswith((".trace", ".network")) for n in znames) or any(n.lower().startswith("raw/") and n.lower().endswith(("_c.txt", "_s.txt")) for n in znames):
                return "data_debug_forensics.capture", inspect_web_capture(path, budgets=budgets)
        except zipfile.BadZipFile:
            pass
    # Package archives & bytecode (including SWF & ISO 9660)
    if (
        has_iso9660_magic(raw)
        or head[:3] in (b"FWS", b"CWS", b"ZWS")
        or head.startswith(b"PK\x03\x04")
        or head.startswith(b"!<arch>\ndebian")
        or head[:4] == b"\xed\xab\xee\xdb"
        or head[:4] == b"\xca\xfe\xba\xbe"
        or ext in (".iso", ".swf", ".zip", ".apk", ".aab", ".ipa", ".hap", ".hsp", ".whl", ".nupkg", ".msix", ".asar", ".vsix", ".deb", ".rpm", ".tar", ".tgz", ".gz", ".pyc", ".class", ".jar")
    ):
        return "package_audit", inspect_package(path, budgets=budgets)
    return None, None


def _detect_desktop_frameworks(root: Path) -> list[str]:
    markers: list[str] = []
    if any(root.rglob("app.asar")):
        markers.append("electron_asar")
    if any(p.parts[-3:] == ("resources", "app", "package.json") for p in root.rglob("package.json")):
        markers.append("electron_unpacked_app")
    if any(root.rglob("*.pck")):
        markers.append("godot_pck")
    if any(root.rglob("*PyInstaller*")) or any(root.rglob("PYZ-*.pyz")):
        markers.append("pyinstaller")
    if (root / "tauri.conf.json").exists() or any(root.rglob("WebView2Loader.dll")):
        markers.append("tauri_or_webview2")
    return sorted(markers)


def render_triage_brief(envelope: dict[str, Any]) -> str:
    """Render a self-contained dark-mode XSS-safe HTML triage brief for any triage_target envelope."""
    art = envelope["artifact"]
    facets = envelope["facets"]
    meta_items = [
        ("Target", art["path"]),
        ("Kind", art["detected_kind"]),
        ("Size", f"{art['size_bytes']} bytes"),
        ("SHA-256", art["sha256"][:24] + "..."),
        ("Summary", art["magic_summary"]),
    ]
    sections_html = [section("Artifact Overview", meta_grid(meta_items))]

    ent = (facets.get("entropy") or {}).get("data")
    if isinstance(ent, dict):
        sections_html.append(section("Entropy & Packing", bar_chart({
            "Overall Entropy (x100)": int(ent["overall_entropy"] * 100),
            "Max Window (x100)": int(ent["max_window_entropy"] * 100),
            "High-Entropy Windows": ent["high_entropy_windows"],
        })))

    iocs = (facets.get("strings_iocs") or {}).get("data")
    if isinstance(iocs, dict):
        sections_html.append(section("Strings & Redacted IOCs", bar_chart({
            "Strings": iocs["string_count"],
            "URLs": len(iocs["urls"]),
            "IPv4": len(iocs["ipv4_addresses"]),
            "Domains": len(iocs["domains"]),
            "Secret Exposure Hits": len(iocs["secret_exposure_hits"]),
        })))
        if iocs["urls"] or iocs["domains"] or iocs["ipv4_addresses"]:
            rows = (
                [["URL", u] for u in iocs["urls"][:20]]
                + [["IPv4", ip] for ip in iocs["ipv4_addresses"][:20]]
                + [["Domain", d] for d in iocs["domains"][:20]]
            )
            sections_html.append(section("Extracted Network Indicators", table(["Kind", "Value"], rows, code_columns=frozenset({1}))))

    routed = (facets.get("routed_inspector") or {}).get("data")
    if isinstance(routed, str):
        m_src = (
            "flowchart LR\n"
            f'  T["{mermaid_label(art["path"])}"] --> K["{mermaid_label(art["detected_kind"])}"]\n'
            f'  K --> R["{mermaid_label(routed)}"]\n'
        )
        sections_html.append(section("Routing Graph", mermaid_block(m_src)))

    facet_rows = [
        [name, f.get("state", "unknown"), str(f.get("availability", {}).get("available")), str(f.get("availability", {}).get("reason") or "")]
        for name, f in sorted(facets.items())
    ]
    sections_html.append(section("Facet Coverage Matrix", table(["Facet", "State", "Available", "Reason / Note"], facet_rows)))
    return render_page(f"Triage Brief: {esc(art['path'])}", heading=f"Triage Brief — {art['path']}", sections=sections_html, mermaid=True)


def triage_target(
    path: str | Path,
    *,
    render_html: str | Path | None = None,
    rules_path: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Unified single-command triage gateway for files or directories with optional HTML brief output."""
    b = budgets or Budgets()
    p = Path(path)
    if not p.exists():
        raise TargetFailure("selection", f"Target does not exist: {sanitize_path(p)}", path=sanitize_path(p))

    if p.is_dir():
        digest_info = dir_digest(p, budgets=b)
        exp_env = audit_release_exposure(p, budgets=b)
        frameworks = _detect_desktop_frameworks(p)
        cov_dir = (
            CoverageDeclaration.complete("container-entries")
            if digest_info.get("status") == "complete"
            else CoverageDeclaration.partial(scope="container-entries")
        )
        merged_facets: dict[str, dict[str, Any]] = {
            "directory_identity": make_facet("directory_identity", digest_info, coverage=cov_dir),
            "release_exposure": exp_env["facets"]["release_exposure"],
            "desktop_frameworks": make_facet("desktop_frameworks", frameworks, item_count=len(frameworks)),
            "routed_inspector": make_facet("routed_inspector", "directory_audit"),
        }
        member_cnt = int(digest_info.get("member_count") or 0)
        art = make_artifact(
            sanitize_path(p),
            str(digest_info.get("sha256") or exp_env["artifact"]["sha256"]),
            int(digest_info.get("total_bytes") or 0),
            "directory-triage",
            f"Directory triage ({member_cnt} members)",
        )
        env = build_envelope(
            artifact=art,
            facets=merged_facets,
            signatures=[make_signature("format", "directory_triage", {"member_count": member_cnt})]
            + [make_signature("framework", fw) for fw in frameworks],
            tool="re_triage.triage",
            budgets=b,
        )
    else:
        raw = bounded_read_bytes(p, b.max_bytes, operation="triage")
        digest = sha256_file(p, max_bytes=b.max_bytes, operation="triage_hash")
        ent = _analyze_entropy_bytes(raw)
        polys = detect_polyglots_bytes(raw)
        iocs = _extract_iocs_bytes(raw, max_records=b.max_records)
        try:
            routed_name, specialist_env = _route_specialist(p, raw, b)
        except TargetFailure as exc:
            if exc.partial_observation is None:
                exc.partial_observation = {"size_bytes": len(raw), "sha256": digest}
            raise
        yara_env = scan_yara(p, rules_path=rules_path, budgets=b)

        facets: dict[str, dict[str, Any]] = {
            "entropy": make_facet("entropy", ent, coverage=_entropy_coverage(ent)),
            "polyglots": make_facet("polyglots", polys, coverage=CoverageDeclaration.complete("root"), item_count=len(polys)),
            "strings_iocs": make_facet("strings_iocs", iocs, coverage=_iocs_coverage(iocs), item_count=iocs["string_count"]),
            "yara_matches": yara_env["facets"]["yara_matches"],
            "routed_inspector": make_facet(
                "routed_inspector",
                routed_name,
                availability=FacetAvailability(True) if routed_name else FacetAvailability(False, "No deeper container inspector matched magic/extension; generic triage facets available."),
                coverage=CoverageDeclaration.complete("root") if routed_name else CoverageDeclaration(status="unknown"),
            ),
        }
        sigs = [
            make_signature("heuristic", "entropy_profile", {"overall": ent["overall_entropy"], "packed_suspect": ent["packed_suspect"]}),
        ]
        detected_kind = "generic-artifact"
        magic_sum = f"Generic triage (entropy={ent['overall_entropy']:.2f})"
        if specialist_env:
            detected_kind = specialist_env["artifact"]["detected_kind"]
            magic_sum = specialist_env["artifact"]["magic_summary"]
            sigs.extend(specialist_env["signatures"])
            for k, v in specialist_env["facets"].items():
                if k not in facets:
                    facets[k] = v

        art = make_artifact(
            sanitize_path(p),
            digest,
            len(raw),
            detected_kind,
            magic_sum,
            polyglot_warnings=tuple(f"{pl['signature']}@{pl['offset']}" for pl in polys[:8]),
        )
        env = build_envelope(artifact=art, facets=facets, signatures=sigs, tool="re_triage.triage", budgets=b)

    if render_html:
        html_out = Path(render_html)
        html_out.parent.mkdir(parents=True, exist_ok=True)
        html_out.write_text(render_triage_brief(env), encoding="utf-8")
        # Re-seal envelope so adding html_brief never invalidates evidence_id.
        sealed_facets = {**env["facets"], "html_brief": make_facet("html_brief", {"rendered_path": sanitize_path(html_out)})}
        env = build_envelope(
            artifact=env["artifact"],
            facets=sealed_facets,
            signatures=env["signatures"],
            tool=env["provider"]["tool"],
            plugin=env["provider"]["plugin"],
            budgets=b,
        )

    return env
