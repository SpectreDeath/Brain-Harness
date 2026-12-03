"""Passive Erlang/Elixir BEAM IFF container & table parser (pre-OTP28 + OTP28 compact atoms)."""

from __future__ import annotations

import struct
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, make_facet, make_signature
from .io_guard import TargetFailure


def _read_compact_atom_len(blob: bytes, pos: int, limit: int) -> tuple[int, int]:
    """Decode OTP 28+ compact atom nibble/varint byte-length prefix."""
    if pos >= limit:
        raise TargetFailure("truncated", "Truncated OTP28 compact atom length", format="beam", offset=pos)
    tag = blob[pos]
    pos += 1
    if (tag & 0x08) == 0:
        return tag >> 4, pos
    if (tag & 0x10) == 0:
        if pos >= limit:
            raise TargetFailure("truncated", "Truncated 2-byte OTP28 compact atom length", format="beam", offset=pos)
        b1 = blob[pos]
        pos += 1
        return ((tag & 0xE0) << 3) | b1, pos
    raise TargetFailure("malformed", f"Unsupported OTP28 compact atom length tag 0x{tag:02x}", format="beam", offset=pos - 1)


def _decode_atom_chunk(payload: bytes, *, is_utf8: bool, max_atoms: int) -> tuple[list[str], bool]:
    if len(payload) < 4:
        raise TargetFailure("truncated", "BEAM atom chunk shorter than 4 bytes", format="beam")
    raw_count = struct.unpack_from(">i", payload, 0)[0]
    compact_otp28 = raw_count < 0
    total_atoms = abs(raw_count)
    limit = len(payload)
    pos = 4
    atoms: list[str] = []
    truncated = False
    for idx in range(total_atoms):
        if idx >= max_atoms:
            truncated = True
            # Still validate at least current remaining sanity by break (bounded per spec)
            break
        if compact_otp28:
            slen, pos = _read_compact_atom_len(payload, pos, limit)
        else:
            if pos >= limit:
                raise TargetFailure("truncated", f"Truncated BEAM atom length at index {idx}", format="beam", offset=pos)
            slen = payload[pos]
            pos += 1
        if pos + slen > limit:
            raise TargetFailure("truncated", f"BEAM atom[{idx}] declares length {slen} beyond chunk end", format="beam", offset=pos)
        raw_name = payload[pos : pos + slen]
        pos += slen
        if is_utf8:
            try:
                name = raw_name.decode("utf-8", errors="strict")
            except UnicodeDecodeError as exc:
                raise TargetFailure("malformed", f"Invalid UTF-8 in AtU8 atom[{idx}]", format="beam", offset=pos - slen) from exc
        else:
            name = raw_name.decode("latin-1")
        atoms.append(name)
    return atoms, truncated


def _atom_name(atoms: list[str] | None, idx: int) -> str | None:
    if not atoms or idx <= 0 or idx > len(atoms):
        return None
    return atoms[idx - 1]


def _decode_exp_imp_table(payload: bytes, atoms: list[str] | None, *, is_import: bool, max_rows: int) -> tuple[list[dict[str, Any]], bool]:
    if len(payload) < 4:
        raise TargetFailure("truncated", "BEAM ExpT/ImpT chunk shorter than 4 bytes", format="beam")
    count = struct.unpack_from(">I", payload, 0)[0]
    needed = 4 + min(count, max_rows) * 12
    if needed > len(payload):
        raise TargetFailure("truncated", "BEAM export/import table truncated", format="beam")
    rows: list[dict[str, Any]] = []
    for i in range(min(count, max_rows)):
        a, b, c = struct.unpack_from(">III", payload, 4 + i * 12)
        if is_import:
            rows.append({"module": _atom_name(atoms, a), "function": _atom_name(atoms, b), "arity": c})
        else:
            rows.append({"function": _atom_name(atoms, a), "arity": b, "label": c})
    return rows, count > max_rows


def _decode_funt_table(payload: bytes, atoms: list[str] | None, *, max_rows: int) -> tuple[list[dict[str, Any]], bool]:
    if len(payload) < 4:
        raise TargetFailure("truncated", "BEAM FunT chunk shorter than 4 bytes", format="beam")
    count = struct.unpack_from(">I", payload, 0)[0]
    if 4 + min(count, max_rows) * 24 > len(payload):
        raise TargetFailure("truncated", "BEAM FunT table truncated", format="beam")
    rows: list[dict[str, Any]] = []
    for i in range(min(count, max_rows)):
        func_idx, arity, offset, index, nfree, ouniq = struct.unpack_from(">IIIIII", payload, 4 + i * 24)
        rows.append({
            "function": _atom_name(atoms, func_idx),
            "arity": arity,
            "offset": offset,
            "index": index,
            "num_free": nfree,
            "old_uniq": ouniq,
        })
    return rows, count > max_rows


def inspect_beam_bytes(data: bytes, *, max_atoms: int = 4096, max_rows: int = 10_000, max_chunks: int = 128) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse Erlang/Elixir FOR1/BEAM container chunks & core tables without executing bytecode."""
    if len(data) < 12:
        raise TargetFailure("truncated", "File shorter than 12-byte FOR1/BEAM header", format="beam", available_bytes=len(data), required_bytes=12)
    if data[:4] != b"FOR1" or data[8:12] != b"BEAM":
        raise TargetFailure("unrecognized", "Expected FOR1...BEAM IFF header", format="beam")
    form_size = struct.unpack_from(">I", data, 4)[0]
    form_end = 8 + form_size
    if form_size < 4 or form_end > len(data):
        raise TargetFailure("truncated", f"BEAM FOR1 declared size {form_size} exceeds {len(data) - 8} bytes", format="beam")
    trailing_bytes = len(data) - form_end

    pos = 12
    chunks_meta: list[dict[str, Any]] = []
    last_payload: dict[str, bytes] = {}
    while pos < form_end:
        if pos + 8 > form_end:
            raise TargetFailure("truncated", "Truncated BEAM chunk header inside FOR1 form", format="beam", offset=pos)
        tag = data[pos : pos + 4].decode("latin-1")
        clen = struct.unpack_from(">I", data, pos + 4)[0]
        val_off = pos + 8
        padded_len = (clen + 3) & ~3
        if val_off + padded_len > form_end:
            raise TargetFailure("truncated", f"BEAM chunk {tag!r} extends past FOR1 form", format="beam", offset=pos)
        if len(chunks_meta) >= max_chunks:
            raise TargetFailure("selection", f"BEAM chunk count exceeds {max_chunks}", format="beam")
        payload = data[val_off : val_off + clen]
        chunks_meta.append({"index": len(chunks_meta), "tag": tag, "offset": pos, "size": clen})
        last_payload[tag] = payload
        pos = val_off + padded_len

    # OTP last-chunk-wins + empty AtU8 fallback to Atom
    atoms: list[str] | None = None
    atom_trunc = False
    if "AtU8" in last_payload:
        atu8, trunc = _decode_atom_chunk(last_payload["AtU8"], is_utf8=True, max_atoms=max_atoms)
        if atu8 or "Atom" not in last_payload:
            atoms, atom_trunc = atu8, trunc
        else:
            atoms, atom_trunc = _decode_atom_chunk(last_payload["Atom"], is_utf8=False, max_atoms=max_atoms)
    elif "Atom" in last_payload:
        atoms, atom_trunc = _decode_atom_chunk(last_payload["Atom"], is_utf8=False, max_atoms=max_atoms)

    module_name = atoms[0] if atoms else None
    exports, exp_t = _decode_exp_imp_table(last_payload["ExpT"], atoms, is_import=False, max_rows=max_rows) if "ExpT" in last_payload else (None, False)
    imports, imp_t = _decode_exp_imp_table(last_payload["ImpT"], atoms, is_import=True, max_rows=max_rows) if "ImpT" in last_payload else (None, False)
    lambdas, fun_t = _decode_funt_table(last_payload["FunT"], atoms, max_rows=max_rows) if "FunT" in last_payload else (None, False)

    code_hdr: dict[str, Any] | None = None
    if "Code" in last_payload:
        cp = last_payload["Code"]
        if len(cp) < 20:
            raise TargetFailure("truncated", "BEAM Code chunk shorter than 20 bytes", format="beam")
        sub_sz, instr_set, op_max, lbl_cnt, fn_cnt = struct.unpack_from(">IIIII", cp, 0)
        code_hdr = {
            "sub_size": sub_sz,
            "instruction_set": instr_set,
            "opcode_max": op_max,
            "label_count": lbl_cnt,
            "function_count": fn_cnt,
            "bytecode_bytes": max(0, len(cp) - (4 + sub_sz)),
        }

    partial = atom_trunc or exp_t or imp_t or fun_t or trailing_bytes > 0
    cov = CoverageDeclaration.partial(scope="container-entries") if partial else CoverageDeclaration.complete(scope="container-entries")
    summary = {
        "module": module_name,
        "form_size": form_size,
        "trailing_bytes": trailing_bytes,
        "chunk_count": len(chunks_meta),
        "atom_count": len(atoms) if atoms is not None else None,
        "export_count": len(exports) if exports is not None else None,
        "import_count": len(imports) if imports is not None else None,
        "lambda_count": len(lambdas) if lambdas is not None else None,
        "code": code_hdr,
    }
    facets = [
        make_facet("beam_summary", summary, coverage=cov),
        make_facet("chunks", chunks_meta, item_count=len(chunks_meta)),
        make_facet("atoms", atoms, availability=FacetAvailability(True) if atoms is not None else FacetAvailability(False, "No AtU8/Atom chunk present"), coverage=cov),
        make_facet("exports", exports, availability=FacetAvailability(True) if exports is not None else FacetAvailability(False, "No ExpT chunk present"), coverage=cov),
        make_facet("imports", imports, availability=FacetAvailability(True) if imports is not None else FacetAvailability(False, "No ImpT chunk present"), coverage=cov),
        make_facet("lambdas", lambdas, availability=FacetAvailability(True) if lambdas is not None else FacetAvailability(False, "No FunT chunk present"), coverage=cov),
    ]
    sigs = [make_signature("format", "erlang_beam", {"module": module_name, "chunk_count": len(chunks_meta)})]
    return "erlang-beam", f"Erlang BEAM ({module_name or 'unknown'})", facets, sigs
