"""Zero-copy GGUF v2/v3 & Safetensors header/tensor/metadata inspector (REA model-artifacts.md)."""

from __future__ import annotations

import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Any, BinaryIO

from ._pkg_archives import _EXPOSURE_RULES, _redact
from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import BudgetExceededError, Budgets, TargetFailure, sanitize_path

_GGUF_TYPES = {
    0: "UINT8",
    1: "INT8",
    2: "UINT16",
    3: "INT16",
    4: "UINT32",
    5: "INT32",
    6: "FLOAT32",
    7: "BOOL",
    8: "STRING",
    9: "ARRAY",
    10: "UINT64",
    11: "INT64",
    12: "FLOAT64",
}

_GGML_TYPES: dict[int, tuple[str, int, int]] = {
    # id: (name, block_size_elems, type_size_bytes) - None means variable/ambiguous
    0: ("F32", 1, 4),
    1: ("F16", 1, 2),
    2: ("Q4_0", 32, 18),
    3: ("Q4_1", 32, 20),
    6: ("Q5_0", 32, 22),
    7: ("Q5_1", 32, 24),
    8: ("Q8_0", 32, 34),
    # Q8_1 (9) deliberately omitted from fixed byte-length calculation due to b1500 vs modern layout ambiguity
    24: ("I8", 1, 1),
    25: ("I16", 1, 2),
    26: ("I32", 1, 4),
    27: ("I64", 1, 8),
    28: ("F64", 1, 8),
    30: ("BF16", 1, 2),
}


def _scrub(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    for rule_id, rx in _EXPOSURE_RULES:
        raw = rx.sub(lambda m: f"[REDACTED:{rule_id}:{_redact(m.group(0))}]".encode("utf-8"), raw)
    return raw.decode("utf-8", errors="replace")


def _fmt_float(val: float) -> Any:
    if math.isnan(val):
        return "NaN"
    if math.isinf(val):
        return "+Infinity" if val > 0 else "-Infinity"
    if val == 0.0 and math.copysign(1.0, val) < 0:
        return "-0"
    return val


def _read_exact(fh: BinaryIO, n: int, h: Any, *, field: str) -> bytes:
    buf = fh.read(n)
    if len(buf) < n:
        raise TargetFailure("truncated", f"Unexpected EOF reading {field}", format="gguf", field=field, available_bytes=len(buf), required_bytes=n)
    h.update(buf)
    return buf


def _read_gguf_str(fh: BinaryIO, e: str, h: Any, *, max_len: int = 1024 * 1024) -> str:
    slen = struct.unpack(e + "Q", _read_exact(fh, 8, h, field="gguf_str_len"))[0]
    if slen > max_len:
        raise BudgetExceededError("max_member_bytes", max_len, slen, operation="gguf_string")
    return _scrub(_read_exact(fh, slen, h, field="gguf_str").decode("utf-8", errors="strict"))


def _read_gguf_val(fh: BinaryIO, vtype: int, e: str, h: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        raise TargetFailure("malformed", "GGUF nested array depth exceeded", format="gguf")
    if vtype == 0:
        return struct.unpack("B", _read_exact(fh, 1, h, field="u8"))[0]
    if vtype == 1:
        return struct.unpack("b", _read_exact(fh, 1, h, field="i8"))[0]
    if vtype == 2:
        return struct.unpack(e + "H", _read_exact(fh, 2, h, field="u16"))[0]
    if vtype == 3:
        return struct.unpack(e + "h", _read_exact(fh, 2, h, field="i16"))[0]
    if vtype == 4:
        return struct.unpack(e + "I", _read_exact(fh, 4, h, field="u32"))[0]
    if vtype == 5:
        return struct.unpack(e + "i", _read_exact(fh, 4, h, field="i32"))[0]
    if vtype == 6:
        return _fmt_float(struct.unpack(e + "f", _read_exact(fh, 4, h, field="f32"))[0])
    if vtype == 7:
        return bool(_read_exact(fh, 1, h, field="bool")[0])
    if vtype == 8:
        return _read_gguf_str(fh, e, h)
    if vtype == 10:
        return str(struct.unpack(e + "Q", _read_exact(fh, 8, h, field="u64"))[0])
    if vtype == 11:
        return str(struct.unpack(e + "q", _read_exact(fh, 8, h, field="i64"))[0])
    if vtype == 12:
        return _fmt_float(struct.unpack(e + "d", _read_exact(fh, 8, h, field="f64"))[0])
    if vtype == 9:
        elem_type, count = struct.unpack(e + "IQ", _read_exact(fh, 12, h, field="array_hdr"))
        if count > 10_000_000:
            raise BudgetExceededError("max_records", 10_000_000, count, operation="gguf_array")
        preview = []
        for idx in range(count):
            val = _read_gguf_val(fh, elem_type, e, h, depth=depth + 1)
            if idx < 8:
                preview.append(val)
        return {
            "element_type": _GGUF_TYPES.get(elem_type, str(elem_type)),
            "count": str(count),
            "preview": preview,
            "preview_complete": count <= 8,
        }
    raise TargetFailure("malformed", f"Unknown GGUF metadata type {vtype}", format="gguf")


def inspect_gguf_file(path: Path, *, hash_mode: str = "header", budgets: Budgets) -> tuple[str | None, str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Read GGUF header, typed metadata KV, and tensor directory without loading tensor weights."""
    file_size = path.stat().st_size
    hdr_hash = hashlib.sha256()
    with path.open("rb") as fh:
        magic = _read_exact(fh, 4, hdr_hash, field="magic")
        if magic != b"GGUF":
            raise TargetFailure("unrecognized", "Expected GGUF magic bytes", format="gguf")
        ver_bytes = _read_exact(fh, 4, hdr_hash, field="version")
        le_ver = struct.unpack("<I", ver_bytes)[0]
        be_ver = struct.unpack(">I", ver_bytes)[0]
        if le_ver in (2, 3):
            e, version = "<", le_ver
        elif be_ver in (2, 3):
            if be_ver == 2:
                raise TargetFailure("unsupported", "Big-endian GGUF requires version 3", format="gguf", field="version")
            e, version = ">", be_ver
        else:
            raise TargetFailure(
                "unsupported",
                f"Unsupported GGUF version bytes {ver_bytes.hex()} (le={le_ver}, be={be_ver})",
                format="gguf",
                field="version",
            )

        tensor_count, kv_count = struct.unpack(e + "QQ", _read_exact(fh, 16, hdr_hash, field="counts"))
        if kv_count > budgets.max_records or tensor_count > budgets.max_records:
            raise BudgetExceededError("max_records", budgets.max_records, max(kv_count, tensor_count), operation="gguf_counts")

        metadata: dict[str, Any] = {}
        for _ in range(kv_count):
            key = _read_gguf_str(fh, e, hdr_hash)
            vtype = struct.unpack(e + "I", _read_exact(fh, 4, hdr_hash, field="kv_type"))[0]
            metadata[key] = _read_gguf_val(fh, vtype, e, hdr_hash)

        alignment = metadata.get("general.alignment", 32)
        if not isinstance(alignment, int) or alignment <= 0 or (alignment % 8) != 0:
            raise TargetFailure("malformed", f"Invalid GGUF alignment {alignment!r} (must be positive multiple of 8)", format="gguf", field="general.alignment")

        tensors: list[dict[str, Any]] = []
        for _ in range(tensor_count):
            tname = _read_gguf_str(fh, e, hdr_hash)
            ndims = struct.unpack(e + "I", _read_exact(fh, 4, hdr_hash, field="n_dims"))[0]
            if ndims > 16:
                raise TargetFailure("malformed", f"Tensor {tname!r} has excessive ndims={ndims}", format="gguf")
            dims = list(struct.unpack(e + f"{ndims}Q", _read_exact(fh, ndims * 8, hdr_hash, field="dims")))
            ttype_id, rel_off = struct.unpack(e + "IQ", _read_exact(fh, 12, hdr_hash, field="tensor_type_off"))
            tinfo = _GGML_TYPES.get(ttype_id)
            byte_len: int | None = None
            if tinfo and dims:
                elems = 1
                for d in dims:
                    elems *= d
                _tname_str, bsz, tsz = tinfo
                if elems % bsz == 0:
                    byte_len = (elems // bsz) * tsz
            tensors.append({
                "name": tname,
                "type_id": ttype_id,
                "type_name": tinfo[0] if tinfo else None,
                "dims": [str(d) for d in dims],
                "relative_offset": str(rel_off),
                "byte_length": str(byte_len) if byte_len is not None else None,
            })

        header_length = fh.tell()
        rem = header_length % alignment
        pad_needed = (alignment - rem) if rem else 0
        if pad_needed and header_length < file_size:
            if header_length + pad_needed > file_size:
                raise TargetFailure("truncated", "Partial GGUF alignment gap before tensor payload", format="gguf")
            _ = fh.read(pad_needed)
        tensor_data_offset = header_length + (pad_needed if header_length < file_size else 0)

        full_sha: str | None = None
        if hash_mode == "full":
            fh.seek(0)
            fh_hash = hashlib.sha256()
            while True:
                blk = fh.read(1024 * 1024)
                if not blk:
                    break
                fh_hash.update(blk)
            full_sha = fh_hash.hexdigest()

    hdr_sha = hdr_hash.hexdigest()
    summary = {
        "format": "gguf",
        "version": version,
        "byte_order": "little" if e == "<" else "big",
        "alignment": alignment,
        "header_length": header_length,
        "header_sha256": hdr_sha,
        "tensor_data_offset": tensor_data_offset,
        "hash_mode": hash_mode,
        "metadata_count": len(metadata),
        "tensor_count": len(tensors),
        "architecture": metadata.get("general.architecture"),
    }
    facets = [
        make_facet("model_header", summary),
        make_facet("model_metadata", metadata, item_count=len(metadata)),
        make_facet("model_tensors", tensors, item_count=len(tensors)),
    ]
    sigs = [make_signature("format", "gguf", {"version": version, "arch": str(metadata.get("general.architecture") or "unknown")})]
    return full_sha, "model-gguf", f"GGUF v{version} ({len(tensors)} tensors, {metadata.get('general.architecture', 'unknown')})", facets, sigs


def inspect_safetensors_file(path: Path, *, hash_mode: str = "header", budgets: Budgets) -> tuple[str | None, str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Zero-copy atomic safetensors header + tensor offset verifier."""
    file_size = path.stat().st_size
    if file_size < 8:
        raise TargetFailure("truncated", "Safetensors file shorter than 8 bytes", format="safetensors")
    with path.open("rb") as fh:
        hdr_len = struct.unpack("<Q", fh.read(8))[0]
        if hdr_len > budgets.max_member_bytes or hdr_len + 8 > file_size:
            raise TargetFailure("malformed", f"Invalid safetensors header length {hdr_len}", format="safetensors")
        hdr_raw = fh.read(hdr_len)
        hdr_sha = hashlib.sha256(hdr_raw).hexdigest()
        full_sha = None
        if hash_mode == "full":
            fh.seek(0)
            h = hashlib.sha256()
            while True:
                blk = fh.read(1024 * 1024)
                if not blk:
                    break
                h.update(blk)
            full_sha = h.hexdigest()

    try:
        parsed = json.loads(hdr_raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"Invalid safetensors JSON header: {exc}", format="safetensors") from exc
    if not isinstance(parsed, dict):
        raise TargetFailure("malformed", "Safetensors header must be a JSON object", format="safetensors")

    meta_raw = parsed.get("__metadata__") or {}
    meta_clean = {str(k): _scrub(str(v)) for k, v in meta_raw.items()} if isinstance(meta_raw, dict) else {}
    payload_size = file_size - (8 + hdr_len)
    tensors: list[dict[str, Any]] = []
    intervals: list[tuple[int, int, str]] = []
    for name in sorted(k for k in parsed if k != "__metadata__"):
        if len(tensors) >= budgets.max_records:
            raise BudgetExceededError("max_records", budgets.max_records, len(parsed), operation="safetensors")
        desc = parsed[name]
        if not isinstance(desc, dict) or "data_offsets" not in desc:
            raise TargetFailure("malformed", f"Malformed tensor descriptor for {name!r}", format="safetensors")
        offsets = desc["data_offsets"]
        if not isinstance(offsets, list) or len(offsets) != 2 or not all(isinstance(x, int) for x in offsets):
            raise TargetFailure("malformed", f"Invalid data_offsets for tensor {name!r}", format="safetensors")
        start, end = offsets[0], offsets[1]
        if start < 0 or end < start or end > payload_size:
            raise TargetFailure("malformed", f"Tensor {name!r} data_offsets [{start}, {end}] out of payload bounds {payload_size}", format="safetensors")
        intervals.append((start, end, name))
        tensors.append({
            "name": name,
            "dtype": desc.get("dtype"),
            "shape": [str(s) for s in (desc.get("shape") or [])],
            "data_offsets": [str(start), str(end)],
            "byte_length": str(end - start),
        })

    intervals.sort()
    for i in range(1, len(intervals)):
        if intervals[i][0] < intervals[i - 1][1]:
            raise TargetFailure("malformed", f"Overlapping safetensors data_offsets between {intervals[i - 1][2]!r} and {intervals[i][2]!r}", format="safetensors")

    summary = {
        "format": "safetensors",
        "header_length": 8 + hdr_len,
        "header_sha256": hdr_sha,
        "hash_mode": hash_mode,
        "tensor_count": len(tensors),
        "metadata_keys": sorted(meta_clean),
    }
    facets = [
        make_facet("model_header", summary),
        make_facet("model_metadata", meta_clean, item_count=len(meta_clean)),
        make_facet("model_tensors", tensors, item_count=len(tensors)),
    ]
    sigs = [make_signature("format", "safetensors", {"tensors": len(tensors)})]
    return full_sha, "model-safetensors", f"Safetensors ({len(tensors)} tensors)", facets, sigs
