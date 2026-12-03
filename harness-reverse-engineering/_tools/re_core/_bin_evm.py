"""Passive EVM bytecode scanner for ``binary_forensics`` (private; stdlib only)."""

from __future__ import annotations

import string
from typing import Any

from .envelope import CoverageDeclaration, make_facet
from .io_guard import BudgetExceededError, TargetFailure

FMT = "evm"
_HEX_CHARS = frozenset(string.hexdigits.encode("ascii"))

# Security-relevant and privileged/external call opcodes
SECURITY_OPCODES: dict[int, tuple[str, str]] = {
    0x32: ("ORIGIN", "tx.origin authentication pattern risk"),
    0x3C: ("EXTCODECOPY", "external code copy"),
    0x55: ("SSTORE", "persistent storage write"),
    0xF0: ("CREATE", "contract deployment"),
    0xF1: ("CALL", "external value/message call"),
    0xF2: ("CALLCODE", "deprecated delegate-like call"),
    0xF4: ("DELEGATECALL", "shared-storage proxy/library execution"),
    0xF5: ("CREATE2", "deterministic contract deployment"),
    0xFA: ("STATICCALL", "read-only external call"),
    0xFF: ("SELFDESTRUCT", "contract destruction / ETH sweep"),
}

KEY_OPCODES: dict[int, str] = {
    0x00: "STOP",
    0x03: "SUB",
    0x10: "LT",
    0x11: "GT",
    0x14: "EQ",
    0x20: "KECCAK256",
    0x35: "CALLDATALOAD",
    0x36: "CALLDATASIZE",
    0x51: "MLOAD",
    0x52: "MSTORE",
    0x54: "SLOAD",
    0x56: "JUMP",
    0x57: "JUMPI",
    0x5B: "JUMPDEST",
    0x5F: "PUSH0",
    0xF3: "RETURN",
    0xFD: "REVERT",
    0xFE: "INVALID",
    **{k: name for k, (name, _) in SECURITY_OPCODES.items()},
}


def _normalize_evm_bytes(raw: bytes) -> tuple[bytes, str]:
    """Accept either raw EVM bytecode or ASCII hex (with/without ``0x`` prefix)."""
    stripped = raw.strip()
    if not stripped:
        raise TargetFailure("truncated", "EVM bytecode input is empty", format=FMT, available_bytes=len(raw), required_bytes=1)

    if stripped[:2].lower() == b"0x":
        hex_body = b"".join(stripped[2:].split())
        if not hex_body:
            raise TargetFailure("truncated", "hex EVM bytecode after 0x prefix is empty", format=FMT)
        if any(b not in _HEX_CHARS for b in hex_body):
            raise TargetFailure("malformed", "non-hex character in 0x-prefixed EVM bytecode", format=FMT)
        if len(hex_body) % 2 != 0:
            raise TargetFailure("malformed", "odd-length hex EVM bytecode", format=FMT, available_bytes=len(hex_body))
        return bytes.fromhex(hex_body.decode("ascii")), "hex"

    compact = b"".join(stripped.split())
    if compact and all(b in _HEX_CHARS for b in compact):
        if len(compact) % 2 != 0:
            raise TargetFailure("malformed", "odd-length hex EVM bytecode", format=FMT, available_bytes=len(compact))
        return bytes.fromhex(compact.decode("ascii")), "hex"

    return raw, "raw"


def _decode_cbor(data: bytes, pos: int, depth: int = 0) -> tuple[Any, int]:
    """Minimal bounded CBOR decoder for Solidity/Vyper metadata maps (max depth 6)."""
    if depth > 6 or pos >= len(data):
        raise ValueError("CBOR bounds/depth exceeded")
    initial = data[pos]
    pos += 1
    major = initial >> 5
    addl = initial & 0x1F

    if major == 7:
        if addl == 20:
            return False, pos
        if addl == 21:
            return True, pos
        if addl in (22, 23):
            return None, pos
        if addl == 24 and pos < len(data):
            return data[pos], pos + 1
        raise ValueError("unsupported CBOR simple value")

    if addl < 24:
        val = addl
    elif addl == 24:
        if pos + 1 > len(data):
            raise ValueError("truncated CBOR uint8")
        val = data[pos]
        pos += 1
    elif addl == 25:
        if pos + 2 > len(data):
            raise ValueError("truncated CBOR uint16")
        val = int.from_bytes(data[pos : pos + 2], "big")
        pos += 2
    elif addl == 26:
        if pos + 4 > len(data):
            raise ValueError("truncated CBOR uint32")
        val = int.from_bytes(data[pos : pos + 4], "big")
        pos += 4
    else:
        raise ValueError("unsupported CBOR length")

    if major == 0:
        return val, pos
    if major == 1:
        return -1 - val, pos
    if major == 2:
        if pos + val > len(data):
            raise ValueError("truncated CBOR byte string")
        return data[pos : pos + val], pos + val
    if major == 3:
        if pos + val > len(data):
            raise ValueError("truncated CBOR text string")
        return data[pos : pos + val].decode("utf-8", errors="replace"), pos + val
    if major == 4:
        items: list[Any] = []
        for _ in range(min(val, 64)):
            item, pos = _decode_cbor(data, pos, depth + 1)
            items.append(item)
        return items, pos
    if major == 5:
        mapping: dict[str, Any] = {}
        for _ in range(min(val, 64)):
            k, pos = _decode_cbor(data, pos, depth + 1)
            v, pos = _decode_cbor(data, pos, depth + 1)
            mapping[str(k)] = v
        return mapping, pos
    raise ValueError(f"unsupported CBOR major type {major}")


def _extract_cbor_metadata(bytecode: bytes) -> tuple[dict[str, Any] | None, int]:
    """Detect Solidity/Vyper CBOR metadata trailer and return ``(metadata_dict, code_end_offset)``."""
    n = len(bytecode)
    if n < 5:
        return None, n
    cbor_len = int.from_bytes(bytecode[-2:], "big")
    if cbor_len < 3 or cbor_len > min(n - 2, 1024):
        return None, n
    start = n - 2 - cbor_len
    cbor_blob = bytecode[start : n - 2]
    # Standard Solidity/Vyper metadata starts with a CBOR map (major type 5 -> 0xa0..0xbf)
    if not cbor_blob or (cbor_blob[0] >> 5) != 5:
        return None, n
    try:
        decoded, consumed = _decode_cbor(cbor_blob, 0)
    except ValueError:
        return None, n
    if consumed != len(cbor_blob) or not isinstance(decoded, dict):
        return None, n

    formatted: dict[str, Any] = {}
    for k, v in decoded.items():
        if k == "solc" and isinstance(v, (bytes, bytearray)) and len(v) == 3:
            formatted["solc"] = f"{v[0]}.{v[1]}.{v[2]}"
        elif isinstance(v, (bytes, bytearray)):
            formatted[k] = bytes(v).hex()
        else:
            formatted[k] = v

    return {
        "offset": start,
        "cbor_length": cbor_len,
        "raw_hex": cbor_blob.hex(),
        "fields": formatted,
    }, start


def _opcode_label(op: int) -> str:
    if op in KEY_OPCODES:
        return KEY_OPCODES[op]
    if 0x60 <= op <= 0x7F:
        return f"PUSH{op - 0x5F}"
    if 0x80 <= op <= 0x8F:
        return f"DUP{op - 0x7F}"
    if 0x90 <= op <= 0x9F:
        return f"SWAP{op - 0x8F}"
    if 0xA0 <= op <= 0xA4:
        return f"LOG{op - 0xA0}"
    return f"OP_0x{op:02X}"


def parse_evm_bytecode(raw: bytes, max_records: int = 10_000) -> dict[str, Any]:
    """Walk EVM bytecode instructions skipping PUSH immediates, identifying dispatcher selectors & metadata."""
    bytecode, input_encoding = _normalize_evm_bytes(raw)
    cbor_meta, code_end = _extract_cbor_metadata(bytecode)
    code_region = bytecode[:code_end]

    pc = 0
    instructions_walked = 0
    truncated_pushes = 0
    push4_events: list[tuple[int, bytes, int]] = []  # (pc, 4-byte imm, instruction_index)
    recent_ops: list[tuple[int, int]] = []  # (inst_idx, opcode)
    opcode_counts: dict[str, int] = {}
    security_hits: dict[str, dict[str, Any]] = {}
    jumpdest_count = 0

    while pc < len(code_region):
        if instructions_walked >= max_records:
            raise BudgetExceededError("max_records", max_records, operation="evm")
        op = code_region[pc]
        label = _opcode_label(op)
        opcode_counts[label] = opcode_counts.get(label, 0) + 1
        recent_ops.append((instructions_walked, op))

        if op == 0x5B:
            jumpdest_count += 1
        if op in SECURITY_OPCODES:
            sec_name, sec_note = SECURITY_OPCODES[op]
            bucket = security_hits.setdefault(sec_name, {"opcode": sec_name, "byte": f"0x{op:02x}", "note": sec_note, "count": 0, "pcs": []})
            bucket["count"] += 1
            if len(bucket["pcs"]) < 16:
                bucket["pcs"].append(pc)

        if 0x60 <= op <= 0x7F:
            imm_len = op - 0x5F
            avail = len(code_region) - (pc + 1)
            if avail < imm_len:
                truncated_pushes += 1
                pc = len(code_region)
            else:
                if op == 0x63:  # PUSH4
                    push4_events.append((pc, code_region[pc + 1 : pc + 5], instructions_walked))
                pc += 1 + imm_len
        else:
            pc += 1
        instructions_walked += 1

    # Detect candidate 4-byte selectors from dispatcher idioms:
    # Solidity: PUSH4 <4B> ; ... ; EQ (within 2 instructions) ; ... ; JUMPI (within 5 instructions)
    # Vyper/binary search: PUSH4 <4B> ; ... ; EQ|LT|GT|SUB ... JUMPI
    selectors_by_hex: dict[str, dict[str, Any]] = {}
    for p4_pc, p4_bytes, inst_idx in push4_events:
        lookahead = [op for idx, op in recent_ops[inst_idx + 1 : inst_idx + 7]]
        if not lookahead:
            continue
        has_eq = 0x14 in lookahead[:3]
        has_cmp = any(op in (0x10, 0x11, 0x03) for op in lookahead[:2])
        has_jumpi = 0x57 in lookahead[:6]
        pattern: str | None = None
        if has_eq and has_jumpi:
            pattern = "push4_eq_jumpi"
        elif has_eq:
            pattern = "push4_eq"
        elif has_cmp and has_jumpi:
            pattern = "push4_cmp_jumpi"
        if pattern is None:
            continue
        sel_hex = "0x" + p4_bytes.hex()
        if sel_hex not in selectors_by_hex:
            selectors_by_hex[sel_hex] = {
                "selector": sel_hex,
                "pc": p4_pc,
                "pattern": pattern,
                "inferred": True,
            }

    selectors = list(selectors_by_hex.values())
    security_list = sorted(security_hits.values(), key=lambda x: (-x["count"], x["opcode"]))
    return {
        "input_encoding": input_encoding,
        "byte_length": len(bytecode),
        "code_size": code_end,
        "instructions_walked": instructions_walked,
        "jumpdest_count": jumpdest_count,
        "push4_count": len(push4_events),
        "truncated_pushes": truncated_pushes,
        "selectors": selectors,
        "security_opcodes": security_list,
        "opcode_counts": dict(sorted(opcode_counts.items())),
        "cbor_metadata": cbor_meta,
    }


def evm_facets(parsed: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build standardized EVM bytecode, selector, and security opcode facets."""
    trunc = parsed["truncated_pushes"]
    cov = CoverageDeclaration.partial(omitted_count=trunc, truncated=True) if trunc else CoverageDeclaration.complete()
    bytecode_facet = make_facet(
        "evm_bytecode",
        {
            "input_encoding": parsed["input_encoding"],
            "byte_length": parsed["byte_length"],
            "code_size": parsed["code_size"],
            "instructions_walked": parsed["instructions_walked"],
            "jumpdest_count": parsed["jumpdest_count"],
            "push4_count": parsed["push4_count"],
            "truncated_pushes": trunc,
            "cbor_metadata": parsed["cbor_metadata"],
            "opcode_counts": parsed["opcode_counts"],
        },
        coverage=cov,
        item_count=parsed["instructions_walked"],
    )
    selectors_facet = make_facet(
        "evm_selectors",
        {
            "candidate_selectors": parsed["selectors"],
            "note": "4-byte selectors are dispatcher PUSH4 candidates inferred from bytecode patterns (keccak preimage unknown offline)",
        },
        coverage=cov,
        item_count=len(parsed["selectors"]),
    )
    security_facet = make_facet(
        "evm_security",
        {
            "security_opcodes": parsed["security_opcodes"],
            "has_delegatecall": any(s["opcode"] == "DELEGATECALL" for s in parsed["security_opcodes"]),
            "has_selfdestruct": any(s["opcode"] == "SELFDESTRUCT" for s in parsed["security_opcodes"]),
            "has_create2": any(s["opcode"] == "CREATE2" for s in parsed["security_opcodes"]),
        },
        coverage=cov,
        item_count=len(parsed["security_opcodes"]),
    )
    return {
        "evm_bytecode": bytecode_facet,
        "evm_selectors": selectors_facet,
        "evm_security": security_facet,
    }
