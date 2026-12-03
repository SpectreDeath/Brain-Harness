"""Passive Devicetree FDT (0xd00dfeed) and DTBO (0xd7b7ab1e) parser."""

from __future__ import annotations

import struct
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import TargetFailure, unpack_at

FDT_MAGIC = 0xD00DFEED
DTBO_MAGIC = 0xD7B7AB1E

FDT_BEGIN_NODE = 0x00000001
FDT_END_NODE = 0x00000002
FDT_PROP = 0x00000003
FDT_NOP = 0x00000004
FDT_END = 0x00000009

_PHANDLE_REF_PROPS = frozenset({
    "interrupt-parent",
    "clocks",
    "resets",
    "phys",
    "dmas",
    "mboxes",
    "power-domains",
    "iommus",
    "memory-region",
    "nvmem-cells",
    "pinctrl-0",
    "pinctrl-1",
})


def _read_cstr_checked(blob: bytes, offset: int, limit: int, *, field: str) -> tuple[str, int, int]:
    """Read NUL-terminated UTF-8/ASCII string up to limit; return (text, end_excl_nul_plus_pad, nonzero_pad)."""
    end = blob.find(b"\x00", offset, limit)
    if end < 0:
        raise TargetFailure("truncated", f"Unterminated string in {field}", format="fdt", offset=offset, field=field)
    text = blob[offset:end].decode("utf-8", errors="replace")
    raw_len = (end - offset) + 1
    padded_end = offset + ((raw_len + 3) & ~3)
    if padded_end > limit:
        raise TargetFailure("truncated", f"Truncated string padding in {field}", format="fdt", offset=offset, field=field)
    pad_bytes = blob[end + 1 : padded_end]
    nonzero_pad = sum(1 for b in pad_bytes if b != 0)
    return text, padded_end, nonzero_pad


def _decode_stringlist(raw: bytes) -> list[str] | None:
    if not raw or raw[-1] != 0:
        return None
    parts = raw[:-1].split(b"\x00")
    out: list[str] = []
    for part in parts:
        if any(b < 0x20 or b > 0x7E for b in part):
            return None
        out.append(part.decode("ascii"))
    return out


def _summarize_prop(raw: bytes) -> dict[str, Any]:
    info: dict[str, Any] = {
        "size": len(raw),
        "hex_preview": raw[:256].hex(),
    }
    if len(raw) > 256:
        info["preview_truncated"] = True
    strings = _decode_stringlist(raw)
    if strings is not None:
        info["strings"] = strings[:32]
    elif len(raw) == 4:
        info["u32"] = struct.unpack(">I", raw)[0]
    elif len(raw) == 8:
        info["u64"] = struct.unpack(">Q", raw)[0]
    elif len(raw) > 0 and len(raw) % 4 == 0 and len(raw) <= 64:
        info["cells"] = list(struct.unpack(f">{len(raw) // 4}I", raw))
    return info


def parse_fdt_blob(blob: bytes, *, max_records: int = 10_000, offset_base: int = 0) -> dict[str, Any]:
    """Parse a single FDT blob starting at byte 0 of blob."""
    if len(blob) < 40:
        raise TargetFailure(
            "truncated",
            "FDT header shorter than 40 bytes",
            format="fdt",
            offset=offset_base,
            available_bytes=len(blob),
            required_bytes=40,
        )
    (
        magic,
        totalsize,
        off_dt_struct,
        off_dt_strings,
        off_mem_rsvmap,
        version,
        last_comp_version,
        boot_cpuid_phys,
        size_dt_strings,
        size_dt_struct,
    ) = unpack_at(">10I", blob, 0, format="fdt", field="fdt_header")

    if magic != FDT_MAGIC:
        raise TargetFailure(
            "unrecognized",
            f"Expected FDT magic 0xd00dfeed, got 0x{magic:08x}",
            format="fdt",
            offset=offset_base,
        )
    if version < 16 or last_comp_version > 17 or last_comp_version > version:
        raise TargetFailure(
            "unsupported",
            f"Unsupported FDT version={version} last_comp_version={last_comp_version}",
            format="fdt",
            offset=offset_base,
        )
    if totalsize < 40:
        raise TargetFailure("malformed", f"FDT totalsize {totalsize} < 40", format="fdt", offset=offset_base)
    if totalsize > len(blob):
        raise TargetFailure(
            "truncated",
            f"FDT totalsize {totalsize} exceeds available {len(blob)} bytes",
            format="fdt",
            offset=offset_base,
            available_bytes=len(blob),
            required_bytes=totalsize,
        )
    if off_mem_rsvmap > totalsize or off_dt_struct + size_dt_struct > totalsize or off_dt_strings + size_dt_strings > totalsize:
        raise TargetFailure("malformed", "FDT section offsets exceed totalsize", format="fdt", offset=offset_base)

    trailing_bytes = len(blob) - totalsize

    # Memory reservation block
    mem_reservations: list[dict[str, str]] = []
    rsv_off = off_mem_rsvmap
    while rsv_off + 16 <= totalsize:
        addr, size = struct.unpack_from(">QQ", blob, rsv_off)
        rsv_off += 16
        if addr == 0 and size == 0:
            break
        mem_reservations.append({"address": f"0x{addr:x}", "size": f"0x{size:x}"})
        if len(mem_reservations) >= max_records:
            break

    # Walk flattened structure block
    struct_end = off_dt_struct + size_dt_struct
    strings_blob = blob[off_dt_strings : off_dt_strings + size_dt_strings]
    pos = off_dt_struct
    stack: list[str] = []
    nodes: list[dict[str, Any]] = []
    phandles: dict[int, str] = {}
    chosen_props: dict[str, Any] = {}
    alias_props: dict[str, Any] = {}
    pending_refs: list[tuple[str, str, int]] = []
    root_compatible: list[str] = []
    root_model: str | None = None
    nonzero_padding_count = 0
    truncated_tree = False
    end_seen = False

    node_by_path: dict[str, dict[str, Any]] = {}

    while pos + 4 <= struct_end:
        token = struct.unpack_from(">I", blob, pos)[0]
        pos += 4
        if token == FDT_NOP:
            continue
        if token == FDT_END:
            end_seen = True
            break
        if token == FDT_BEGIN_NODE:
            name, pos, nz = _read_cstr_checked(blob, pos, struct_end, field="node_name")
            nonzero_padding_count += nz
            if not stack:
                path = "/" if name == "" else f"/{name}"
            elif stack[-1] == "/":
                path = f"/{name}"
            else:
                path = f"{stack[-1]}/{name}"
            stack.append(path)
            if len(nodes) >= max_records:
                truncated_tree = True
                continue
            entry = {"path": path, "name": name or "/", "properties": {}}
            nodes.append(entry)
            node_by_path[path] = entry
        elif token == FDT_END_NODE:
            if not stack:
                raise TargetFailure("malformed", "Unmatched FDT_END_NODE", format="fdt", offset=offset_base + pos - 4)
            stack.pop()
        elif token == FDT_PROP:
            if pos + 8 > struct_end:
                raise TargetFailure("truncated", "Truncated FDT_PROP header", format="fdt", offset=offset_base + pos)
            prop_len, nameoff = struct.unpack_from(">II", blob, pos)
            pos += 8
            if nameoff >= len(strings_blob):
                raise TargetFailure("malformed", f"FDT property nameoff {nameoff} out of range", format="fdt", offset=offset_base + pos - 4)
            nul = strings_blob.find(b"\x00", nameoff)
            if nul < 0:
                raise TargetFailure("malformed", "Unterminated FDT property name in strings block", format="fdt", offset=offset_base + pos - 4)
            prop_name = strings_blob[nameoff:nul].decode("utf-8", errors="replace")
            padded_len = (prop_len + 3) & ~3
            if pos + padded_len > struct_end:
                raise TargetFailure("truncated", f"Truncated FDT_PROP value for {prop_name}", format="fdt", offset=offset_base + pos)
            raw_val = blob[pos : pos + prop_len]
            pad_slice = blob[pos + prop_len : pos + padded_len]
            nonzero_padding_count += sum(1 for b in pad_slice if b != 0)
            pos += padded_len

            if not stack:
                raise TargetFailure("malformed", f"FDT_PROP {prop_name!r} outside any node", format="fdt", offset=offset_base + pos)
            cur_path = stack[-1]
            if not truncated_tree and cur_path in node_by_path and len(node_by_path[cur_path]["properties"]) < 512:
                summary = _summarize_prop(raw_val)
                node_by_path[cur_path]["properties"][prop_name] = summary
                if cur_path == "/":
                    if prop_name == "compatible" and "strings" in summary:
                        root_compatible = summary["strings"]
                    elif prop_name == "model" and "strings" in summary and summary["strings"]:
                        root_model = summary["strings"][0]
                elif cur_path == "/chosen":
                    chosen_props[prop_name] = summary.get("strings", summary.get("u32", summary["hex_preview"]))
                elif cur_path == "/aliases" and "strings" in summary and summary["strings"]:
                    alias_props[prop_name] = summary["strings"][0]

                if prop_name in ("phandle", "linux,phandle") and len(raw_val) == 4:
                    ph_val = struct.unpack(">I", raw_val)[0]
                    if ph_val:
                        phandles[ph_val] = cur_path
                elif len(raw_val) == 4 and (prop_name in _PHANDLE_REF_PROPS or prop_name.endswith(("-parent", "-supply", "-endpoint"))):
                    ref_val = struct.unpack(">I", raw_val)[0]
                    if ref_val:
                        pending_refs.append((cur_path, prop_name, ref_val))
        else:
            raise TargetFailure("malformed", f"Unknown FDT structure token 0x{token:08x}", format="fdt", offset=offset_base + pos - 4)

    if not end_seen:
        raise TargetFailure("truncated", "Missing FDT_END token in structure block", format="fdt", offset=offset_base + pos)
    if stack:
        raise TargetFailure("malformed", f"Unclosed FDT nodes at FDT_END: {stack}", format="fdt", offset=offset_base + pos)

    phandle_references = [
        {
            "from_node": frm,
            "property": prop,
            "phandle": ph,
            "target_path": phandles.get(ph),
        }
        for frm, prop, ph in pending_refs
        if ph in phandles or prop in _PHANDLE_REF_PROPS
    ]

    limitations: list[str] = []
    if trailing_bytes > 0:
        limitations.append(f"{trailing_bytes} trailing bytes after FDT totalsize")
    if nonzero_padding_count > 0:
        limitations.append(f"DTSpec 5.4.1 nonzero padding detected ({nonzero_padding_count} byte(s))")
    if truncated_tree:
        limitations.append(f"Node list truncated at max_records={max_records}")

    return {
        "header": {
            "magic": f"0x{magic:08x}",
            "totalsize": totalsize,
            "version": version,
            "last_comp_version": last_comp_version,
            "boot_cpuid_phys": boot_cpuid_phys,
            "off_dt_struct": off_dt_struct,
            "size_dt_struct": size_dt_struct,
            "off_dt_strings": off_dt_strings,
            "size_dt_strings": size_dt_strings,
            "off_mem_rsvmap": off_mem_rsvmap,
        },
        "trailing_bytes": trailing_bytes,
        "nonzero_padding_bytes": nonzero_padding_count,
        "mem_reservations": mem_reservations,
        "derived": {
            "root_model": root_model,
            "root_compatible": root_compatible,
            "chosen": chosen_props,
            "aliases": alias_props,
            "phandle_targets": {str(k): v for k, v in sorted(phandles.items())},
            "phandle_references": phandle_references,
        },
        "node_count": len(nodes),
        "nodes": nodes,
        "truncated": truncated_tree,
        "limitations": limitations,
    }


def inspect_devicetree_bytes(data: bytes, *, max_records: int = 10_000) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse FDT or DTBO bytes and return (detected_kind, magic_summary, facets, signatures)."""
    if len(data) < 8:
        raise TargetFailure("truncated", "File too short for Devicetree header", format="fdt", available_bytes=len(data), required_bytes=8)
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic == FDT_MAGIC:
        parsed = parse_fdt_blob(data, max_records=max_records)
        cov = CoverageDeclaration.partial(scope="container-entries") if parsed["truncated"] or parsed["limitations"] else CoverageDeclaration.complete(scope="container-entries")
        facets = [
            make_facet("fdt_header", parsed["header"]),
            make_facet("mem_reservations", parsed["mem_reservations"], item_count=len(parsed["mem_reservations"])),
            make_facet("derived", parsed["derived"]),
            make_facet("nodes", parsed["nodes"], coverage=cov, item_count=parsed["node_count"]),
        ]
        if parsed["limitations"]:
            facets.append(make_facet("limitations", parsed["limitations"], item_count=len(parsed["limitations"])))
        sigs = [make_signature("format", "devicetree_fdt", {"version": parsed["header"]["version"], "node_count": parsed["node_count"]})]
        for comp in parsed["derived"]["root_compatible"][:4]:
            sigs.append(make_signature("compatible", comp))
        return "devicetree-fdt", f"FDT v{parsed['header']['version']} ({parsed['node_count']} nodes)", facets, sigs

    if magic == DTBO_MAGIC:
        if len(data) < 32:
            raise TargetFailure("truncated", "DTBO header shorter than 32 bytes", format="dtbo", available_bytes=len(data), required_bytes=32)
        magic, total_size, header_size, entry_size, entry_count, entries_off, page_size, version = struct.unpack_from(">8I", data, 0)
        if total_size > len(data):
            raise TargetFailure("truncated", f"DTBO total_size {total_size} exceeds {len(data)}", format="dtbo", available_bytes=len(data), required_bytes=total_size)
        if entry_size < 32 or entries_off + entry_count * entry_size > total_size:
            raise TargetFailure("malformed", "DTBO entry table extends past total_size", format="dtbo")
        entries: list[dict[str, Any]] = []
        truncated = False
        for i in range(min(entry_count, max_records)):
            eoff = entries_off + i * entry_size
            dt_size, dt_offset, dt_id, dt_rev, c0, c1, c2, c3 = struct.unpack_from(">8I", data, eoff)
            if dt_offset + dt_size > len(data):
                raise TargetFailure("truncated", f"DTBO entry {i} extends beyond file", format="dtbo", offset=eoff)
            sub = parse_fdt_blob(data[dt_offset : dt_offset + dt_size], max_records=max_records, offset_base=dt_offset)
            entries.append({
                "index": i,
                "id": f"0x{dt_id:x}",
                "rev": f"0x{dt_rev:x}",
                "custom": [c0, c1, c2, c3],
                "offset": dt_offset,
                "size": dt_size,
                "root_model": sub["derived"]["root_model"],
                "root_compatible": sub["derived"]["root_compatible"],
                "node_count": sub["node_count"],
                "nodes": sub["nodes"],
            })
        if entry_count > max_records:
            truncated = True
        facets = [
            make_facet("dtbo_header", {
                "magic": f"0x{magic:08x}",
                "total_size": total_size,
                "header_size": header_size,
                "entry_size": entry_size,
                "entry_count": entry_count,
                "page_size": page_size,
                "version": version,
            }),
            make_facet(
                "dtbo_entries",
                entries,
                coverage=CoverageDeclaration.partial(scope="container-entries") if truncated else CoverageDeclaration.complete(scope="container-entries"),
                item_count=len(entries),
            ),
            make_facet("fdt_header", availability=FacetAvailability(False, "Container is DTBO; inspect dtbo_entries for embedded FDT blobs")),
        ]
        sigs = [make_signature("format", "android_dtbo", {"entry_count": entry_count, "version": version})]
        return "devicetree-dtbo", f"Android DTBO v{version} ({entry_count} entries)", facets, sigs

    raise TargetFailure("unrecognized", f"Expected FDT (0xd00dfeed) or DTBO (0xd7b7ab1e) magic, got 0x{magic:08x}", format="fdt")
