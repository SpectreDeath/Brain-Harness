"""Passive header-only GPU shader & compute code object parsers (SPIR-V, DXBC/DXIL, Metal, AMDGPU/CUDA)."""

from __future__ import annotations

import struct
from typing import Any

from ._bin_elf import parse_elf
from .envelope import make_facet, make_signature
from .io_guard import TargetFailure


def inspect_gpu_shader_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect SPIR-V, DXBC/DXIL, Apple Metal library, or AMDGPU/CUDA ELF code objects."""
    if len(data) < 20:
        raise TargetFailure("truncated", "GPU shader/code object shorter than 20 bytes", format="gpu-shader")

    # 1. SPIR-V (LE 0x07230203 or BE 0x03022307 -> word 0x07230203)
    w0_le = struct.unpack_from("<I", data, 0)[0]
    w0_be = struct.unpack_from(">I", data, 0)[0]
    if w0_le == 0x07230203 or w0_be == 0x07230203:
        e = "<" if w0_le == 0x07230203 else ">"
        magic, ver, gen, bound, schema = struct.unpack_from(e + "5I", data, 0)
        capabilities: list[int] = []
        extensions: list[str] = []
        pos = 20
        while pos + 4 <= len(data) and (len(capabilities) + len(extensions)) < 128:
            word0 = struct.unpack_from(e + "I", data, pos)[0]
            wcount = word0 >> 16
            op = word0 & 0xFFFF
            if wcount == 0 or pos + wcount * 4 > len(data):
                break
            if op == 17 and wcount >= 2:  # OpCapability
                capabilities.append(struct.unpack_from(e + "I", data, pos + 4)[0])
            elif op == 10 and wcount >= 2:  # OpExtension
                raw_s = data[pos + 4 : pos + wcount * 4].split(b"\x00", 1)[0]
                extensions.append(raw_s.decode("utf-8", errors="replace"))
            pos += wcount * 4
        meta = {
            "endianness": "little" if e == "<" else "big",
            "version": f"{(ver >> 16) & 0xff}.{(ver >> 8) & 0xff}",
            "generator_magic": f"0x{gen:08x}",
            "bound": bound,
            "capabilities": capabilities,
            "extensions": extensions,
        }
        return "gpu-spirv", f"SPIR-V v{meta['version']} (bound={bound})", [make_facet("gpu_shader", meta)], [make_signature("format", "spirv", meta)]

    # 2. DirectX DXBC / DXIL container ("DXBC")
    if data[:4] == b"DXBC" and len(data) >= 32:
        digest = data[4:20].hex()
        ver_maj, ver_min, total_sz, chunk_cnt = struct.unpack_from("<HHII", data, 20)
        chunks: list[dict[str, Any]] = []
        offsets_base = 32
        for i in range(min(chunk_cnt, 64)):
            if offsets_base + (i + 1) * 4 > len(data):
                break
            c_off = struct.unpack_from("<I", data, offsets_base + i * 4)[0]
            if c_off + 8 <= len(data):
                ctag = data[c_off : c_off + 4].decode("ascii", errors="replace")
                csz = struct.unpack_from("<I", data, c_off + 4)[0]
                chunks.append({"tag": ctag, "offset": c_off, "size": csz})
        has_dxil = any(c["tag"] == "DXIL" for c in chunks)
        meta = {
            "format": "dxil" if has_dxil else "dxbc",
            "version": f"{ver_maj}.{ver_min}",
            "total_size": total_sz,
            "digest_hex": digest,
            "chunk_count": chunk_cnt,
            "chunks": chunks,
        }
        return "gpu-dxbc", f"DirectX {'DXIL' if has_dxil else 'DXBC'} ({len(chunks)} chunks)", [make_facet("gpu_shader", meta)], [make_signature("format", meta["format"], {"chunks": len(chunks)})]

    # 3. Apple Metal Library ("MTLB")
    if data[:4] == b"MTLB" and len(data) >= 32:
        ver_maj, ver_min = struct.unpack_from("<HH", data, 6)
        meta = {"format": "metallib", "version": f"{ver_maj}.{ver_min}", "size_bytes": len(data)}
        return "gpu-metallib", f"Apple Metal Library (v{ver_maj}.{ver_min})", [make_facet("gpu_shader", meta)], [make_signature("format", "metallib", meta)]

    # 4. ELF GPU Code Objects (AMDGPU=224 / CUDA=190)
    if data[:4] == b"\x7fELF":
        img = parse_elf(data, 4096)
        if img.machine in (190, 224):
            arch = "cuda_cubin" if img.machine == 190 else "amdgpu_hsa"
            meta = {"format": arch, "bits": img.bits, "section_count": len(img.sections)}
            return f"gpu-{arch}", f"GPU ELF ({arch})", [make_facet("gpu_shader", meta)], [make_signature("format", arch, meta)]

    raise TargetFailure("unrecognized", "Expected SPIR-V, DXBC/DXIL, Metal MTLB, or AMDGPU/CUDA ELF", format="gpu-shader")
