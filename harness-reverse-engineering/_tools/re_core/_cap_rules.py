"""CAPA-lite declarative static capability rule & cryptographic constant matcher (pure Python stdlib)."""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path
from typing import Any

from .binary_forensics import inspect_binary
from .io_guard import TargetFailure

_RULES_PATH = Path(__file__).with_name("_rules_builtin.json")
_ASCII_SCAN_RE = re.compile(rb"[\x20-\x7e]{4,256}")

_AES_FWD_SBOX_16 = bytes.fromhex("637c777bf26b6fc53001672bfed7ab76")
_AES_INV_SBOX_16 = bytes.fromhex("52096ad53036a538bf40a39e81f3d7fb")
_CHACHA20_SIGMA = b"expand 32-byte k"
_CHACHA20_TAU = b"expand 16-byte k"
_SHA256_K_PAIR_LE = struct.pack("<II", 0x428A2F98, 0x71374491)
_SHA256_K_PAIR_BE = struct.pack(">II", 0x428A2F98, 0x71374491)
_CRC32_TBL_PAIR_LE = struct.pack("<II", 0x77073096, 0xEE0E612C)
_CRC32_TBL_PAIR_BE = struct.pack(">II", 0x77073096, 0xEE0E612C)


def detect_crypto_constants(data: bytes) -> list[dict[str, Any]]:
    """Scan bounded binary slice for well-known block/stream/hash cryptographic tables & constants."""
    window = data[: 4 * 1024 * 1024]
    signatures: tuple[tuple[bytes, str, str], ...] = (
        (_AES_FWD_SBOX_16, "AES_SBOX_FWD", "symmetric_block_cipher"),
        (_AES_INV_SBOX_16, "AES_SBOX_INV", "symmetric_block_cipher"),
        (_CHACHA20_SIGMA, "CHACHA20_SALSA20_SIGMA", "stream_cipher"),
        (_CHACHA20_TAU, "SALSA20_TAU", "stream_cipher"),
        (_SHA256_K_PAIR_LE, "SHA256_ROUND_CONSTANTS_LE", "hash"),
        (_SHA256_K_PAIR_BE, "SHA256_ROUND_CONSTANTS_BE", "hash"),
        (_CRC32_TBL_PAIR_LE, "CRC32_IEEE_TABLE_LE", "checksum"),
        (_CRC32_TBL_PAIR_BE, "CRC32_IEEE_TABLE_BE", "checksum"),
    )
    hits: list[dict[str, Any]] = []
    for needle, name, family in signatures:
        off = window.find(needle)
        if off >= 0:
            hits.append({"algorithm": name, "family": family, "offset": off, "offset_hex": f"0x{off:x}"})
    return hits


def _load_rules(extra_rules_path: Path | None) -> list[dict[str, Any]]:
    rules = json.loads(_RULES_PATH.read_text(encoding="utf-8"))
    if extra_rules_path is not None:
        try:
            custom = json.loads(extra_rules_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TargetFailure("malformed", f"Invalid custom capability rule JSON: {exc}", format="json") from exc
        if isinstance(custom, list):
            rules.extend(custom)
    return rules


def analyze_capabilities_bytes(
    path: Path,
    raw: bytes,
    *,
    extra_rules_path: Path | None = None,
    max_records: int = 10_000,
) -> dict[str, Any]:
    """Match declarative capability rules & crypto constants against imports, strings, and binary metadata."""
    imported_names: set[str] = set()
    binary_kind = "raw"
    try:
        bin_env = inspect_binary(path)
        binary_kind = bin_env["artifact"]["detected_kind"]
        pe_imp = (bin_env["facets"].get("pe_imports") or {}).get("data") or {}
        for grp in pe_imp.get("imports", []) + pe_imp.get("delay_imports", []):
            for fn in grp.get("functions", []):
                if fn.get("name"):
                    imported_names.add(str(fn["name"]))
    except TargetFailure:
        pass

    strings_found: set[str] = set()
    for m in _ASCII_SCAN_RE.finditer(raw[: 4 * 1024 * 1024]):
        strings_found.add(m.group(0).decode("ascii", errors="ignore"))
        if len(strings_found) >= max_records:
            break

    # Tokenize words inside strings for non-import matching fallback
    string_joined = "\n".join(strings_found)
    rules = _load_rules(extra_rules_path)
    matched_caps: list[dict[str, Any]] = []

    for rule in rules:
        rule_imps = set(rule.get("imports") or [])
        rule_strs = set(rule.get("strings") or [])
        imp_hits = sorted(imported_names & rule_imps)
        str_hits = sorted(s for s in rule_strs if s in string_joined)
        # Also catch API symbols in ELF/Mach-O strings when import table isn't PE
        if not imp_hits and rule_imps:
            imp_hits = sorted(sym for sym in rule_imps if sym in strings_found)
        total = len(set(imp_hits) | set(str_hits))
        if total >= int(rule.get("min_matches", 1)):
            matched_caps.append({
                "id": rule["id"],
                "name": rule["name"],
                "attack": rule.get("attack"),
                "severity": rule.get("severity", "info"),
                "matched_imports": imp_hits,
                "matched_strings": str_hits,
            })

    crypto_hits = detect_crypto_constants(raw)
    return {
        "binary_kind": binary_kind,
        "capability_count": len(matched_caps),
        "capabilities": matched_caps,
        "crypto_constant_count": len(crypto_hits),
        "crypto_constants": crypto_hits,
    }
