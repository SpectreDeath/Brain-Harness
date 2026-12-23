"""Passive Go buildinfo & Rust cargo-auditable SBOM + CycloneDX 1.5 adapter (private; stdlib only)."""

from __future__ import annotations

import json
import struct
import uuid
import zlib
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, make_facet, sha256_hex
from .io_guard import BudgetExceededError, TargetFailure

GO_MAGIC = b"\xff Go buildinf:"
DEFAULT_DECOMPRESS_CAP = 8 * 1024 * 1024


def _uvarint(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 63:
            raise TargetFailure("malformed", "Go buildinfo varint overflow", format="go-buildinfo", offset=pos)
    raise TargetFailure("truncated", "truncated Go buildinfo varint", format="go-buildinfo", offset=pos)


def _decode_go_modinfo_lines(mod_str: str) -> dict[str, Any]:
    """Parse Go runtime/debug BuildInfo string lines (`go`, `path`, `mod`, `dep`, `=>`, `build`)."""
    main_mod: dict[str, str] | None = None
    path_val: str | None = None
    deps: list[dict[str, Any]] = []
    replacements: list[dict[str, str]] = []
    settings: dict[str, str] = {}
    for line in mod_str.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        tag = parts[0]
        if tag == "path" and len(parts) >= 2:
            path_val = parts[1]
        elif tag == "mod" and len(parts) >= 3:
            main_mod = {"name": parts[1], "version": parts[2], "sum": parts[3] if len(parts) >= 4 else ""}
        elif tag == "dep" and len(parts) >= 3:
            deps.append({"name": parts[1], "version": parts[2], "sum": parts[3] if len(parts) >= 4 else ""})
        elif tag == "=>" and len(parts) >= 4:
            replacements.append({"from": parts[1], "from_version": parts[2], "to": parts[3], "to_version": parts[4] if len(parts) >= 5 else ""})
        elif tag == "build" and len(parts) >= 2:
            k, _, v = parts[1].partition("=")
            settings[k] = v
    return {
        "main_path": path_val,
        "main_module": main_mod,
        "dependencies": deps,
        "replacements": replacements,
        "build_settings": settings,
    }


def extract_go_buildinfo(data: bytes, *, section_hint: bytes | None = None) -> dict[str, Any] | None:
    """Detect and parse Go buildinfo (both 1.18+ inline varint and pre-1.18 pointer-indirect)."""
    buf = section_hint if section_hint is not None and GO_MAGIC in section_hint else data
    idx = buf.find(GO_MAGIC)
    if idx < 0:
        return None
    if idx + 32 > len(buf):
        raise TargetFailure("truncated", "Go buildinfo header truncated", format="go-buildinfo", offset=idx)

    ptr_size = buf[idx + 14]
    flags = buf[idx + 15]
    if ptr_size not in (4, 8):
        raise TargetFailure("malformed", f"invalid Go ptrSize {ptr_size}", format="go-buildinfo", offset=idx + 14)

    endian = ">" if (flags & 0x01) else "<"
    inline = bool(flags & 0x02)

    if inline:
        pos = idx + 32
        ver_len, pos = _uvarint(buf, pos)
        if pos + ver_len > len(buf):
            raise TargetFailure("truncated", "Go buildinfo version string truncated", format="go-buildinfo", offset=pos)
        go_version = buf[pos : pos + ver_len].decode("utf-8", errors="replace")
        pos += ver_len
        mod_len, pos = _uvarint(buf, pos)
        if pos + mod_len > len(buf):
            raise TargetFailure("truncated", "Go buildinfo module string truncated", format="go-buildinfo", offset=pos)
        mod_str = buf[pos : pos + mod_len].decode("utf-8", errors="replace")
    else:
        # Pre-1.18: two pointer slots at +16; in synthetic/unrelocated buffers they may hold file offsets
        fmt = endian + ("Q" if ptr_size == 8 else "I")
        ver_ptr = struct.unpack_from(fmt, buf, idx + 16)[0]
        mod_ptr = struct.unpack_from(fmt, buf, idx + 16 + ptr_size)[0]
        go_version = ""
        mod_str = ""
        for ptr, is_ver in ((ver_ptr, True), (mod_ptr, False)):
            if 0 < ptr + ptr_size * 2 <= len(buf):
                s_off, s_len = struct.unpack_from(endian + ("QQ" if ptr_size == 8 else "II"), buf, ptr)
                if 0 < s_off and s_off + s_len <= len(buf):
                    txt = buf[s_off : s_off + s_len].decode("utf-8", errors="replace")
                    if is_ver:
                        go_version = txt
                    else:
                        mod_str = txt

    parsed_mod = _decode_go_modinfo_lines(mod_str)
    return {
        "ecosystem": "golang",
        "format": "inline" if inline else "pointer-indirect",
        "ptr_size": ptr_size,
        "endianness": "big" if endian == ">" else "little",
        "go_version": go_version,
        **parsed_mod,
    }


def _bounded_zlib_decompress(compressed: bytes, max_bytes: int) -> bytes:
    """Decompress zlib stream with an explicit byte ceiling to defeat zip bombs."""
    decomp = zlib.decompressobj()
    try:
        out = decomp.decompress(compressed, max_bytes)
        if not decomp.eof or decomp.unconsumed_tail:
            # Either more compressed data remains or decompressed output hit max_bytes
            raise BudgetExceededError("max_bytes", max_bytes, max_bytes + 1, operation="cargo-auditable")
        out += decomp.flush()
    except zlib.error as exc:
        raise TargetFailure("malformed", f"corrupt zlib stream in .dep-v0: {exc}", format="cargo-auditable") from exc
    return out


def extract_wasm_custom_section(data: bytes, target_name: str) -> bytes | None:
    """Walk a WASM binary's sections passively looking for custom section ``target_name``."""
    if len(data) < 8 or data[:8] != b"\x00asm\x01\x00\x00\x00":
        return None
    pos = 8
    while pos < len(data):
        sec_id = data[pos]
        pos += 1
        sec_len, pos = _uvarint(data, pos)
        if pos + sec_len > len(data):
            raise TargetFailure("truncated", "WASM section extends past EOF", format="wasm", offset=pos)
        if sec_id == 0:
            name_len, n_pos = _uvarint(data, pos)
            if n_pos + name_len <= pos + sec_len:
                name = data[n_pos : n_pos + name_len].decode("utf-8", errors="replace")
                if name == target_name:
                    return data[n_pos + name_len : pos + sec_len]
        pos += sec_len
    return None


def parse_cargo_auditable(compressed: bytes, *, max_bytes: int = DEFAULT_DECOMPRESS_CAP) -> dict[str, Any]:
    raw = _bounded_zlib_decompress(compressed, max_bytes=max_bytes)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid .dep-v0 JSON: {exc}", format="cargo-auditable") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("packages"), list):
        raise TargetFailure("malformed", ".dep-v0 payload must contain a 'packages' list", format="cargo-auditable")
    packages = doc["packages"]
    deps: list[dict[str, Any]] = []
    root_pkg = None
    for pkg in packages:
        if not isinstance(pkg, dict):
            continue
        entry = {
            "name": str(pkg.get("name", "")),
            "version": str(pkg.get("version", "")),
            "source": str(pkg.get("source", "")),
            "kind": str(pkg.get("kind", "")),
            "dependencies": list(pkg.get("dependencies") or []),
            "root": bool(pkg.get("root", False)),
        }
        if entry["root"]:
            root_pkg = entry
        deps.append(entry)
    return {
        "ecosystem": "cargo",
        "format": "cargo-auditable-v0",
        "root_package": root_pkg,
        "packages": deps,
    }


_TOOLCHAIN_MARKERS: tuple[tuple[str, tuple[bytes, ...]], ...] = (
    ("nim", (b"NimMain", b"nimFrame", b"nimZeroMem")),
    ("zig", (b"__zig_probe_stack", b"std.builtin.StackTrace", b"zig_panic")),
    ("ghc", (b"stg_ap_", b"ghczmprim_", b"base_GHCzi", b".note.ghc")),
    ("ocaml", (b"caml_startup", b"camlPervasives", b"camlStdlib")),
    ("dlang", (b"_Dmain", b"_d_throwdwarf", b"rt.dmain2", b"_D3std")),
)


def detect_toolchain_markers(data: bytes) -> list[dict[str, Any]]:
    """Detect Nim, Zig, GHC (Haskell), OCaml, and D runtime/compiler fingerprints in bounded bytes (#16252)."""
    window = data[: min(len(data), 16 * 1024 * 1024)]
    hits: list[dict[str, Any]] = []
    for name, markers in _TOOLCHAIN_MARKERS:
        matched = [m.decode("ascii", errors="replace") for m in markers if m in window]
        if matched:
            hits.append({"toolchain": name, "markers": matched})
    return hits


def sbom_facet(
    *,
    go_info: dict[str, Any] | None = None,
    rust_info: dict[str, Any] | None = None,
    toolchains: list[dict[str, Any]] | None = None,
    unavailable_reason: str | None = None,
) -> dict[str, Any]:
    tc_list = list(toolchains or [])
    if go_info is None and rust_info is None and not tc_list:
        if unavailable_reason:
            return make_facet("sbom", availability=FacetAvailability(False, unavailable_reason))
        return make_facet(
            "sbom",
            {"ecosystems": [], "go": None, "cargo": None, "detected_toolchains": []},
            coverage=CoverageDeclaration.complete("root"),
            item_count=0,
        )

    ecosystems: list[str] = []
    if go_info is not None:
        ecosystems.append("golang")
    if rust_info is not None:
        ecosystems.append("cargo")
    for tc in tc_list:
        ecosystems.append(str(tc["toolchain"]))
    return make_facet(
        "sbom",
        {"ecosystems": ecosystems, "go": go_info, "cargo": rust_info, "detected_toolchains": tc_list},
        coverage=CoverageDeclaration.complete("root"),
        item_count=len(ecosystems),
    )


def to_cyclonedx(sbom_facet_or_envelope: dict[str, Any]) -> dict[str, Any]:
    """Convert an ``sbom`` facet or full envelope into deterministic CycloneDX 1.5 JSON."""
    if "facets" in sbom_facet_or_envelope:
        artifact = sbom_facet_or_envelope.get("artifact") or {}
        art_sha = str(artifact.get("sha256") or sha256_hex(json.dumps(artifact, sort_keys=True)))
        facet_data = ((sbom_facet_or_envelope.get("facets") or {}).get("sbom") or {}).get("data") or {}
    elif "data" in sbom_facet_or_envelope:
        art_sha = sha256_hex(json.dumps(sbom_facet_or_envelope, sort_keys=True))
        facet_data = sbom_facet_or_envelope.get("data") or {}
    else:
        art_sha = sha256_hex(json.dumps(sbom_facet_or_envelope, sort_keys=True))
        facet_data = sbom_facet_or_envelope

    det_uuid = uuid.UUID(bytes=bytes.fromhex(art_sha[:32]))
    components: list[dict[str, Any]] = []
    dependencies: list[dict[str, Any]] = []

    go_info = facet_data.get("go")
    if isinstance(go_info, dict):
        main_mod = go_info.get("main_module") or {}
        root_ref = None
        if main_mod.get("name"):
            root_ref = f"pkg:golang/{main_mod['name']}@{main_mod.get('version', 'unknown')}"
            components.append({"type": "application", "bom-ref": root_ref, "name": main_mod["name"], "version": main_mod.get("version", ""), "purl": root_ref})
        dep_refs: list[str] = []
        for dep in go_info.get("dependencies") or []:
            purl = f"pkg:golang/{dep['name']}@{dep.get('version', '')}"
            dep_refs.append(purl)
            components.append({"type": "library", "bom-ref": purl, "name": dep["name"], "version": dep.get("version", ""), "purl": purl})
        if root_ref:
            dependencies.append({"ref": root_ref, "dependsOn": dep_refs})

    rust_info = facet_data.get("cargo")
    if isinstance(rust_info, dict):
        pkgs = rust_info.get("packages") or []
        idx_to_ref = {
            i: f"pkg:cargo/{p['name']}@{p.get('version', '')}"
            for i, p in enumerate(pkgs)
        }
        for i, p in enumerate(pkgs):
            purl = idx_to_ref[i]
            components.append({
                "type": "application" if p.get("root") else "library",
                "bom-ref": purl,
                "name": p["name"],
                "version": p.get("version", ""),
                "purl": purl,
            })
            dep_refs = [idx_to_ref[d] for d in p.get("dependencies") or [] if isinstance(d, int) and d in idx_to_ref]
            dependencies.append({"ref": purl, "dependsOn": dep_refs})

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{det_uuid}",
        "version": 1,
        "components": components,
        "dependencies": dependencies,
    }
