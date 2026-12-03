"""Passive native binary metadata: PE Rich Header, Load Config, Initializers, and Kernel Driver deep facets."""

from __future__ import annotations

import struct
from typing import Any

from ._bin_elf import ET_REL, parse_elf, section_blob, section_bytes as elf_section_bytes
from ._bin_macho import is_macho_magic, parse_macho, section_bytes as macho_section_bytes
from ._bin_pe import DIR_IMPORT, parse_pe, rva_to_offset, section_bytes as pe_section_bytes
from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import TargetFailure

DIR_TLS = 9
DIR_LOAD_CONFIG = 10

_GUARD_FLAGS = {
    0x00000100: "CF_INSTRUMENTED",
    0x00000200: "CFW_INSTRUMENTED",
    0x00000400: "CF_FUNCTION_TABLE_PRESENT",
    0x00000800: "SECURITY_COOKIE_UNUSED",
    0x00001000: "PROTECT_DELAYLOAD_IAT",
    0x00002000: "DELAYLOAD_IAT_IN_ITS_OWN_SECTION",
    0x00004000: "CF_EXPORT_SUPPRESSION_INFO_PRESENT",
    0x00008000: "CF_ENABLE_EXPORT_SUPPRESSION",
    0x00010000: "CF_LONGJUMP_TABLE_PRESENT",
    0x00100000: "EH_CONTINUATION_TABLE_PRESENT",
}

_KERNEL_SYS_CATEGORIES = {
    "wdm_core": {"IoCreateDevice", "IoDeleteDevice", "IoCreateSymbolicLink", "IofCompleteRequest", "ExAllocatePool", "ExAllocatePoolWithTag", "ExAllocatePool2"},
    "wdf_kmdf": {"WdfVersionBind", "WdfDriverCreate", "WdfDeviceCreate", "WdfIoQueueCreate"},
    "ndis_net": {"NdisMRegisterMiniportDriver", "NdisRegisterProtocolDriver", "NdisAllocateNetBufferList"},
    "minifilter": {"FltRegisterFilter", "FltStartFiltering", "FltUnregisterFilter"},
    "registry_hooks": {"CmRegisterCallback", "CmRegisterCallbackEx", "PsSetCreateProcessNotifyRoutine", "PsSetLoadImageNotifyRoutine", "ObRegisterCallbacks"},
}


def _rotl32(val: int, bits: int) -> int:
    bits &= 31
    return ((val << bits) | (val >> (32 - bits))) & 0xFFFFFFFF


def extract_pe_rich_header(data: bytes) -> dict[str, Any]:
    """Locate, XOR-decode, and checksum-verify the MS PE Rich Header between DOS stub and e_lfanew."""
    if len(data) < 64 or data[:2] != b"MZ":
        raise TargetFailure("unrecognized", "Not a PE/MZ binary", format="pe")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew <= 0x40 or e_lfanew > len(data):
        return {"present": False, "reason": "No stub space before PE signature"}
    stub = data[: min(e_lfanew, 4096)]
    rich_idx = stub.find(b"Rich", 0x40)
    if rich_idx < 0 or rich_idx + 8 > len(stub):
        return {"present": False, "entries": [], "checksum_valid": None}
    xor_key = struct.unpack_from("<I", stub, rich_idx + 4)[0]
    dans_sig = struct.pack("<I", 0x536E6144 ^ xor_key)  # "DanS" ^ key
    dans_idx = stub.rfind(dans_sig, 0x40, rich_idx)
    if dans_idx < 0:
        raise TargetFailure("malformed", "Found PE Rich trailer without matching XOR DanS sentinel", format="pe", offset=rich_idx)

    entries: list[dict[str, Any]] = []
    comp_sum = 0
    pos = dans_idx + 16
    while pos + 8 <= rich_idx:
        comp_id_enc, cnt_enc = struct.unpack_from("<II", stub, pos)
        comp_id = comp_id_enc ^ xor_key
        cnt = cnt_enc ^ xor_key
        prod_id = (comp_id >> 16) & 0xFFFF
        build_id = comp_id & 0xFFFF
        entries.append({"prod_id": prod_id, "build_id": build_id, "comp_id": f"0x{comp_id:08x}", "object_count": cnt})
        comp_sum = (comp_sum + _rotl32(comp_id, cnt)) & 0xFFFFFFFF
        pos += 8

    # MS Rich checksum: dans_idx + sum(rotl32(dos_byte_at_i, i) for i < dans_idx with [0x3c..0x3f] zeroed) + comp_sum
    dos_sum = dans_idx
    for i in range(dans_idx):
        b = 0 if 0x3C <= i < 0x40 else stub[i]
        dos_sum = (dos_sum + _rotl32(b, i)) & 0xFFFFFFFF
    expected_key = (dos_sum + comp_sum) & 0xFFFFFFFF

    return {
        "present": True,
        "dans_offset": dans_idx,
        "rich_offset": rich_idx,
        "xor_key": f"0x{xor_key:08x}",
        "expected_checksum": f"0x{expected_key:08x}",
        "checksum_valid": xor_key == expected_key,
        "entry_count": len(entries),
        "entries": entries,
    }


def extract_pe_load_config(data: bytes, *, max_records: int = 10_000) -> dict[str, Any]:
    """Parse IMAGE_LOAD_CONFIG_DIRECTORY32/64 (CFG flags, SecurityCookie, SEH, GuardCF table bounds)."""
    img = parse_pe(data, max_records)
    if DIR_LOAD_CONFIG >= len(img.data_dirs):
        return {"present": False}
    lc_rva, lc_sz = img.data_dirs[DIR_LOAD_CONFIG]
    if not lc_rva or not lc_sz:
        return {"present": False}
    off = rva_to_offset(img, lc_rva)
    if off is None or off + 4 > len(img.data):
        raise TargetFailure("malformed", "Load Config RVA lies outside mapped PE sections", format="pe")

    decl_size = struct.unpack_from("<I", img.data, off)[0]
    avail = min(decl_size, lc_sz, len(img.data) - off)
    is64 = img.bits == 64
    out: dict[str, Any] = {"present": True, "bits": img.bits, "declared_size": decl_size, "available_size": avail}

    def _ptr(rel: int) -> str | None:
        sz = 8 if is64 else 4
        if rel + sz > avail:
            return None
        v = struct.unpack_from("<Q" if is64 else "<I", img.data, off + rel)[0]
        return f"0x{v:x}" if v else None

    if is64:
        # Win64 IMAGE_LOAD_CONFIG_DIRECTORY64 offsets:
        # SecurityCookie=88, SEHandlerTable=96, SEHandlerCount=104, GuardCFCheckFunctionPointer=112,
        # GuardCFFunctionTable=128, GuardCFFunctionCount=136, GuardFlags=144
        out["security_cookie"] = _ptr(88)
        out["se_handler_table"] = _ptr(96)
        out["se_handler_count"] = struct.unpack_from("<Q", img.data, off + 104)[0] if avail >= 112 else None
        out["guard_cf_check_fn"] = _ptr(112)
        out["guard_cf_function_table"] = _ptr(128)
        out["guard_cf_function_count"] = struct.unpack_from("<Q", img.data, off + 136)[0] if avail >= 144 else None
        gf = struct.unpack_from("<I", img.data, off + 144)[0] if avail >= 148 else 0
    else:
        # Win32 IMAGE_LOAD_CONFIG_DIRECTORY32 offsets:
        # SecurityCookie=60, SEHandlerTable=64, SEHandlerCount=68, GuardCFCheckFunctionPointer=72,
        # GuardCFFunctionTable=80, GuardCFFunctionCount=84, GuardFlags=88
        out["security_cookie"] = _ptr(60)
        out["se_handler_table"] = _ptr(64)
        out["se_handler_count"] = struct.unpack_from("<I", img.data, off + 68)[0] if avail >= 72 else None
        out["guard_cf_check_fn"] = _ptr(72)
        out["guard_cf_function_table"] = _ptr(80)
        out["guard_cf_function_count"] = struct.unpack_from("<I", img.data, off + 84)[0] if avail >= 88 else None
        gf = struct.unpack_from("<I", img.data, off + 88)[0] if avail >= 92 else 0

    out["guard_flags_raw"] = f"0x{gf:08x}"
    out["guard_flags"] = [name for bit, name in sorted(_GUARD_FLAGS.items()) if gf & bit]
    return out


def extract_native_initializers(data: bytes, *, max_records: int = 10_000) -> dict[str, Any]:
    """Extract ELF init/fini arrays, PE TLS callbacks + .CRT initializers, and Mach-O mod_init_func."""
    if len(data) >= 4 and data[:4] == b"\x7fELF":
        img = parse_elf(data, max_records)
        step = 8 if img.bits == 64 else 4
        fmt = img.endian + ("Q" if img.bits == 64 else "I")
        sections_out: dict[str, list[str]] = {}
        for sname in (".preinit_array", ".init_array", ".fini_array"):
            st, blob, _ = elf_section_bytes(img, sname)
            if st == "found" and blob:
                ptrs = [
                    f"0x{struct.unpack_from(fmt, blob, i)[0]:x}"
                    for i in range(0, min(len(blob), max_records * step) - (step - 1), step)
                ]
                sections_out[sname] = ptrs
        return {"container": "elf", "arrays": sections_out, "has_initializers": any(sections_out.values())}

    if len(data) >= 2 and data[:2] == b"MZ":
        img = parse_pe(data, max_records)
        tls_callbacks: list[str] = []
        if DIR_TLS < len(img.data_dirs):
            tls_rva, tls_sz = img.data_dirs[DIR_TLS]
            tls_off = rva_to_offset(img, tls_rva) if tls_rva else None
            cb_va_off = 24 if img.bits == 64 else 12
            ptr_fmt = "<Q" if img.bits == 64 else "<I"
            ptr_sz = 8 if img.bits == 64 else 4
            if tls_off is not None and tls_sz >= cb_va_off + ptr_sz and tls_off + cb_va_off + ptr_sz <= len(img.data):
                cb_va = struct.unpack_from(ptr_fmt, img.data, tls_off + cb_va_off)[0]
                if cb_va >= img.image_base:
                    cb_file_off = rva_to_offset(img, cb_va - img.image_base)
                    while cb_file_off is not None and cb_file_off + ptr_sz <= len(img.data) and len(tls_callbacks) < max_records:
                        fn_va = struct.unpack_from(ptr_fmt, img.data, cb_file_off)[0]
                        if fn_va == 0:
                            break
                        tls_callbacks.append(f"0x{fn_va:x}")
                        cb_file_off += ptr_sz

        crt_sections: dict[str, list[str]] = {}
        ptr_fmt = "<Q" if img.bits == 64 else "<I"
        ptr_sz = 8 if img.bits == 64 else 4
        for sec in img.sections:
            if sec["name"].startswith((".CRT$XC", ".CRT$XT")):
                st, blob, _ = pe_section_bytes(img, sec["name"])
                if st == "found" and blob:
                    vals = [
                        f"0x{struct.unpack_from(ptr_fmt, blob, i)[0]:x}"
                        for i in range(0, min(len(blob), max_records * ptr_sz) - (ptr_sz - 1), ptr_sz)
                        if struct.unpack_from(ptr_fmt, blob, i)[0] != 0
                    ]
                    if vals:
                        crt_sections[sec["name"]] = vals
        return {"container": "pe", "tls_callbacks": tls_callbacks, "crt_sections": crt_sections, "has_initializers": bool(tls_callbacks or crt_sections)}

    if is_macho_magic(data):
        parsed = parse_macho(data, max_records)
        found: dict[str, list[str]] = {}
        for sl_idx, sl in enumerate(parsed.get("slices", [])):
            ptr_sz = 8 if sl["class"] == 64 else 4
            fmt = "<Q" if sl["class"] == 64 else "<I"
            for seg_sect in ("__DATA/__mod_init_func", "__DATA_CONST/__mod_init_func", "__DATA/__mod_term_func", "__DATA_CONST/__mod_term_func"):
                blob = (sl.get("_sections") or {}).get(seg_sect)
                if blob:
                    found[f"slice{sl_idx}:{seg_sect}"] = [
                        f"0x{struct.unpack_from(fmt, blob, i)[0]:x}"
                        for i in range(0, min(len(blob), max_records * ptr_sz) - (ptr_sz - 1), ptr_sz)
                    ]
        return {"container": "macho", "sections": found, "has_initializers": bool(found)}

    raise TargetFailure("unrecognized", "Initializer extraction supports ELF, PE, and Mach-O", format="binary")


def extract_kernel_driver_deep(data: bytes, *, max_records: int = 10_000) -> dict[str, Any]:
    """Deep passive Linux .ko (__ksymtab_gpl, hardware aliases) and Windows .sys (WDM/WDF/NDIS) driver facets."""
    if len(data) >= 4 and data[:4] == b"\x7fELF":
        img = parse_elf(data, max_records)
        if img.e_type != ET_REL:
            return {"driver_kind": "not_relocatable_ko", "is_driver": False}
        aliases: list[str] = []
        st_m, m_blob, _ = elf_section_bytes(img, ".modinfo")
        if st_m == "found" and m_blob:
            for item in m_blob.split(b"\x00"):
                if item.startswith(b"alias="):
                    aliases.append(item[6:].decode("utf-8", errors="replace"))
        st_ks, ks_blob, _ = elf_section_bytes(img, "__ksymtab_strings")
        exported_ksym = [s.decode("utf-8", errors="replace") for s in (ks_blob or b"").split(b"\x00") if s][:max_records]
        has_gpl_tab = elf_section_bytes(img, "__ksymtab_gpl")[0] == "found"
        has_ksymtab = elf_section_bytes(img, "__ksymtab")[0] == "found"
        return {
            "driver_kind": "linux_ko",
            "is_driver": bool(st_m == "found"),
            "hardware_aliases": aliases[:max_records],
            "has_ksymtab": has_ksymtab,
            "has_ksymtab_gpl": has_gpl_tab,
            "exported_ksym_strings": exported_ksym,
        }

    if len(data) >= 2 and data[:2] == b"MZ":
        from ._bin_pe import imports_facet  # reuse existing passive PE import parser

        img = parse_pe(data, max_records)
        e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
        opt_off = e_lfanew + 24
        subsystem = struct.unpack_from("<H", data, opt_off + 68)[0] if opt_off + 70 <= len(data) else 0
        imp_res = imports_facet(img)
        imported_fns = {
            str(fn.get("name"))
            for dll in (imp_res.get("data") or {}).get("imports", [])
            for fn in dll.get("functions", [])
            if fn.get("name")
        }
        frameworks = {
            cat: sorted(imported_fns & syms)
            for cat, syms in _KERNEL_SYS_CATEGORIES.items()
            if imported_fns & syms
        }
        return {
            "driver_kind": "windows_sys",
            "is_driver": subsystem == 1 or bool(frameworks),
            "subsystem": subsystem,
            "is_native_subsystem": subsystem == 1,
            "kernel_frameworks": frameworks,
        }

    raise TargetFailure("unrecognized", "Driver inspection supports ELF (.ko) and PE (.sys)", format="driver")
