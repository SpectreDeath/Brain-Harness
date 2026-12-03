"""Passive deobfuscation transforms: XOR cribbing, RC4/base64/hex/zlib chains & FLOSS stackstring heuristics."""

from __future__ import annotations

import base64
import codecs
import gzip
import re
import zlib
from typing import Any

from ._pkg_archives import _EXPOSURE_RULES, _redact
from .io_guard import BudgetExceededError, TargetFailure

_CRIB_NEEDLES: tuple[tuple[bytes, str], ...] = (
    (b"This program", "pe_dos_stub"),
    (b"https://", "https_url"),
    (b"http://", "http_url"),
    (b"\x7fELF", "elf_magic"),
    (b"PK\x03\x04", "zip_magic"),
)

# x86/x64 MOV byte ptr [rbp/rsp + disp], imm8 heuristic (c6 45 disp imm8  |  c6 44 24 disp imm8)
_STACKSTR_MOV8_RE = re.compile(rb"(?:\xc6\x45.[\x20-\x7e]|\xc6\x44\x24.[\x20-\x7e]){4,64}")


def _scrub(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    for rule_id, rx in _EXPOSURE_RULES:
        raw = rx.sub(lambda m: f"[REDACTED:{rule_id}:{_redact(m.group(0))}]".encode("utf-8"), raw)
    return raw.decode("utf-8", errors="replace")


def _xor_repeat(data: bytes, key: bytes) -> bytes:
    if not key:
        return data
    klen = len(key)
    return bytes(b ^ key[i % klen] for i, b in enumerate(data))


def _rc4_crypt(data: bytes, key: bytes) -> bytes:
    if not key:
        raise TargetFailure("selection", "RC4 transform requires non-empty key", format="deobf")
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 0xFF
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = bytearray(len(data))
    for idx, byte in enumerate(data):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        out[idx] = byte ^ s[(s[i] + s[j]) & 0xFF]
    return bytes(out)


def crib_xor_bytes(data: bytes, *, max_scan_bytes: int = 512 * 1024, max_hits: int = 32) -> list[dict[str, Any]]:
    """Passive single-byte (0x01..0xff) & repeating-key crib recovery for concealed URLs/headers."""
    window = data[:max_scan_bytes]
    hits: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()

    # 1. Single-byte XOR brute scan (255 keys against known needles)
    for k in range(1, 256):
        xored = bytes(b ^ k for b in window)
        for needle, label in _CRIB_NEEDLES:
            idx = xored.find(needle)
            if idx >= 0:
                snippet = xored[idx : idx + 96].split(b"\x00", 1)[0]
                key_tag = (f"0x{k:02x}", label)
                if key_tag not in seen_keys:
                    seen_keys.add(key_tag)
                    hits.append({
                        "mode": "single_byte_xor",
                        "key_hex": f"0x{k:02x}",
                        "crib": label,
                        "offset": idx,
                        "preview": _scrub(snippet.decode("utf-8", errors="replace")),
                    })
                    if len(hits) >= max_hits:
                        return hits

    # 2. 4-byte repeating XOR crib derivation against >= 8-byte cleartext needles
    for needle, label in _CRIB_NEEDLES:
        nlen = len(needle)
        if nlen < 7:
            continue
        for pos in range(0, len(window) - nlen + 1):
            k4 = bytes(window[pos + i] ^ needle[i] for i in range(4))
            if len(set(k4)) == 1:
                continue  # Already covered by single-byte scan
            if all(window[pos + i] ^ k4[i % 4] == needle[i] for i in range(nlen)):
                # Align repeating key back to offset 0 phase
                aligned_k = bytes(k4[(i - pos) % 4] for i in range(4))
                key_tag = (aligned_k.hex(), label)
                if key_tag not in seen_keys:
                    seen_keys.add(key_tag)
                    dec_slice = _xor_repeat(window[pos : pos + 96], k4).split(b"\x00", 1)[0]
                    hits.append({
                        "mode": "repeating_4byte_xor",
                        "key_hex": aligned_k.hex(),
                        "crib": label,
                        "offset": pos,
                        "preview": _scrub(dec_slice.decode("utf-8", errors="replace")),
                    })
                    if len(hits) >= max_hits:
                        return hits
    return hits


def extract_stackstrings_heuristic(data: bytes, *, max_hits: int = 100) -> list[dict[str, Any]]:
    """FLOSS-lite heuristic extraction of x86/x64 byte-by-byte stack-built strings."""
    window = data[: 2 * 1024 * 1024]
    hits: list[dict[str, Any]] = []
    for m in _STACKSTR_MOV8_RE.finditer(window):
        chunk = m.group(0)
        chars: list[int] = []
        i = 0
        while i + 2 < len(chunk):
            if chunk[i : i + 2] == b"\xc6\x45" and i + 3 < len(chunk):
                chars.append(chunk[i + 3])
                i += 4
            elif chunk[i : i + 3] == b"\xc6\x44\x24" and i + 4 < len(chunk):
                chars.append(chunk[i + 4])
                i += 5
            else:
                i += 1
        text = _scrub(bytes(chars).decode("ascii", errors="ignore"))
        if len(text) >= 4:
            hits.append({"offset": m.start(), "value": text, "confidence": "heuristic"})
            if len(hits) >= max_hits:
                break
    return hits


def apply_transform_chain(data: bytes, chain: list[str], *, key_hex: str = "", max_decomp: int = 16 * 1024 * 1024) -> dict[str, Any]:
    """Apply bounded Binary Refinery / CyberChef-style passive decode transforms safely in memory."""
    cur = data
    key_bytes = bytes.fromhex(key_hex) if key_hex else b""
    for op in chain:
        op_l = op.strip().lower()
        if op_l == "base64":
            cur = base64.b64decode(cur, validate=False)
        elif op_l == "urlsafe_b64":
            cur = base64.urlsafe_b64decode(cur)
        elif op_l == "hex":
            cur = bytes.fromhex(cur.decode("ascii", errors="strict").strip())
        elif op_l == "rot13":
            cur = codecs.decode(cur.decode("utf-8", errors="replace"), "rot_13").encode("utf-8")
        elif op_l == "reverse":
            cur = cur[::-1]
        elif op_l == "xor":
            cur = _xor_repeat(cur, key_bytes)
        elif op_l == "rc4":
            cur = _rc4_crypt(cur, key_bytes)
        elif op_l == "zlib":
            decomp = zlib.decompressobj()
            out = decomp.decompress(cur, max_decomp + 1)
            if len(out) > max_decomp:
                raise BudgetExceededError("max_member_bytes", max_decomp, len(out), operation="deobf_zlib")
            cur = out + decomp.flush()
        elif op_l == "gzip":
            cur = gzip.decompress(cur)
            if len(cur) > max_decomp:
                raise BudgetExceededError("max_member_bytes", max_decomp, len(cur), operation="deobf_gzip")
        else:
            raise TargetFailure("selection", f"Unsupported deobfuscation transform {op!r}", format="deobf")
    if len(cur) > max_decomp:
        raise BudgetExceededError("max_member_bytes", max_decomp, len(cur), operation="deobf_output")
    return {
        "steps_applied": list(chain),
        "output_size": len(cur),
        "text_preview": _scrub(cur[:2048].decode("utf-8", errors="replace")),
        "hex_preview": cur[:256].hex(),
    }
