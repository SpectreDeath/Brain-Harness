"""Passive MCUboot v2 image header and TLV trailer parser (stdlib only)."""

from __future__ import annotations

import hashlib
import struct
from typing import Any

from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure

MCUBOOT_MAGIC = 0x96F3B83D
MCUBOOT_LEGACY_V1_MAGIC = 0x96F3B83C
MCUBOOT_HEADER_MIN_BYTES = 32
MCUBOOT_TLV_INFO_BYTES = 4
MCUBOOT_TLV_RECORD_HEADER_BYTES = 4
MCUBOOT_PROTECTED_TLV_MAGIC = 0x6908
MCUBOOT_TLV_MAGIC = 0x6907
MCUBOOT_INLINE_TLV_LIMIT = 128

_FLAG_BITS: tuple[tuple[int, str], ...] = (
    (0x00000001, "pic"),
    (0x00000004, "encrypted-aes128"),
    (0x00000008, "encrypted-aes256"),
    (0x00000010, "non-bootable"),
    (0x00000020, "ram-load"),
    (0x00000100, "rom-fixed"),
    (0x00000200, "compressed-lzma1"),
    (0x00000400, "compressed-lzma2"),
    (0x00000800, "compressed-arm-thumb"),
)
_KNOWN_FLAGS_MASK = 0x00000F3D
_ENCRYPTED_FLAGS_MASK = 0x0000000C
_COMPRESSED_FLAGS_MASK = 0x00000E00

_TLV_TYPE_NAMES: dict[int, str] = {
    0x01: "keyhash",
    0x02: "pubkey",
    0x10: "sha256",
    0x11: "sha384",
    0x12: "sha512",
    0x20: "rsa2048-pss",
    0x21: "ecdsa224",
    0x22: "ecdsa-sig",
    0x23: "rsa3072-pss",
    0x24: "ed25519",
    0x25: "sig-pure",
    0x30: "enc-rsa2048",
    0x31: "enc-kw",
    0x32: "enc-ec256",
    0x33: "enc-x25519",
    0x40: "dependency",
    0x50: "sec-cnt",
    0x60: "boot-record",
}

_DIGEST_SPECS: dict[int, tuple[str, int]] = {
    0x10: ("sha256", 32),
    0x11: ("sha384", 48),
    0x12: ("sha512", 64),
}
_KEYHASH_BYTES = frozenset(size for _, size in _DIGEST_SPECS.values())

# sig-pure (0x25) is a 1-byte flag rather than a signature payload.
_SIGNATURE_TYPES: dict[int, str] = {
    0x20: "rsa2048-pss",
    0x21: "ecdsa224",
    0x22: "ecdsa-sig",
    0x23: "rsa3072-pss",
    0x24: "ed25519",
}

_ENCRYPTION_TLV_TYPES: dict[int, str] = {
    0x30: "enc-rsa2048",
    0x31: "enc-kw",
    0x32: "enc-ec256",
    0x33: "enc-x25519",
}


def has_mcuboot_header(data: bytes) -> bool:
    """Return True if data begins with an MCUboot v2 or legacy v1 LE magic."""
    if len(data) < 4:
        return False
    magic = struct.unpack_from("<I", data, 0)[0]
    return magic in (MCUBOOT_MAGIC, MCUBOOT_LEGACY_V1_MAGIC)


def _unpack_version(data: bytes, offset: int) -> dict[str, Any]:
    major, minor, revision, build_num = struct.unpack_from("<BBHI", data, offset)
    return {
        "major": major,
        "minor": minor,
        "revision": revision,
        "build_num": build_num,
        "text": f"{major}.{minor}.{revision}+{build_num}",
    }


def _parse_tlv_area(
    data: bytes,
    area: str,
    base_offset: int,
    expected_magic: int,
) -> dict[str, Any]:
    if base_offset + MCUBOOT_TLV_INFO_BYTES > len(data):
        raise TargetFailure(
            "truncated",
            f"byte offset {base_offset}: MCUboot {area} TLV info header is truncated",
            format="mcuboot",
            offset=base_offset,
            field="image_tlv_info",
            available_bytes=len(data),
            required_bytes=base_offset + MCUBOOT_TLV_INFO_BYTES,
        )
    magic, total_bytes = struct.unpack_from("<HH", data, base_offset)
    if magic != expected_magic:
        raise TargetFailure(
            "malformed",
            f"byte offset {base_offset}: expected TLV info magic 0x{expected_magic:04x}, found 0x{magic:04x}",
            format="mcuboot",
            offset=base_offset,
            field="it_magic",
        )
    if total_bytes < MCUBOOT_TLV_INFO_BYTES:
        raise TargetFailure(
            "malformed",
            f"byte offset {base_offset + 2}: it_tlv_tot {total_bytes} is smaller than 4 bytes",
            format="mcuboot",
            offset=base_offset + 2,
            field="it_tlv_tot",
        )
    end_offset = base_offset + total_bytes
    if end_offset > len(data):
        raise TargetFailure(
            "truncated",
            f"byte offset {base_offset}: {area} TLV area declares {total_bytes} bytes, but file ends at {len(data)}",
            format="mcuboot",
            offset=base_offset,
            field=f"{area}_tlv",
            available_bytes=len(data),
            required_bytes=end_offset,
        )

    records: list[dict[str, Any]] = []
    digests: list[dict[str, Any]] = []
    signatures: list[dict[str, Any]] = []
    dependencies: list[dict[str, Any]] = []
    encryption_tlvs: list[str] = []
    security_counter: int | None = None
    pending_keyhash: str | None = None

    cursor = base_offset + MCUBOOT_TLV_INFO_BYTES
    index = 0
    while cursor < end_offset:
        if cursor + MCUBOOT_TLV_RECORD_HEADER_BYTES > end_offset:
            raise TargetFailure(
                "malformed",
                f"byte offset {cursor}: {area} TLV entry {index} header overruns TLV area",
                format="mcuboot",
                offset=cursor,
                field="image_tlv_entry",
            )
        t_type, t_len = struct.unpack_from("<HH", data, cursor)
        val_start = cursor + MCUBOOT_TLV_RECORD_HEADER_BYTES
        val_end = val_start + t_len
        if val_end > end_offset:
            raise TargetFailure(
                "malformed",
                f"byte offset {cursor}: {area} TLV entry {index} (type 0x{t_type:02x}) declares {t_len} bytes past TLV area",
                format="mcuboot",
                offset=cursor,
                field="it_len",
            )
        value = data[val_start:val_end]
        records.append({
            "area": area,
            "index": index,
            "type": t_type,
            "type_name": _TLV_TYPE_NAMES.get(t_type),
            "offset": cursor,
            "length": t_len,
        })

        if t_type in _DIGEST_SPECS:
            pending_keyhash = None
            alg, expected_len = _DIGEST_SPECS[t_type]
            if t_len != expected_len:
                raise TargetFailure(
                    "malformed",
                    f"byte offset {cursor}: {alg} TLV declares {t_len} bytes, expected {expected_len}",
                    format="mcuboot",
                    offset=cursor,
                    field=alg,
                )
            digests.append({"area": area, "algorithm": alg, "declared": value.hex()})
        elif t_type == 0x01:
            if t_len not in _KEYHASH_BYTES:
                raise TargetFailure(
                    "malformed",
                    f"byte offset {cursor}: keyhash TLV declares {t_len} bytes, expected 32, 48, or 64",
                    format="mcuboot",
                    offset=cursor,
                    field="keyhash",
                )
            pending_keyhash = value.hex()
        elif t_type in _SIGNATURE_TYPES:
            signatures.append({
                "area": area,
                "type": t_type,
                "algorithm": _SIGNATURE_TYPES[t_type],
                "length": t_len,
                "keyhash": pending_keyhash,
                "status": "unverified",
            })
            pending_keyhash = None
        else:
            # Any non-signature TLV breaks keyhash -> signature adjacency.
            pending_keyhash = None
            if t_type in _ENCRYPTION_TLV_TYPES:
                enc_name = _ENCRYPTION_TLV_TYPES[t_type]
                if enc_name not in encryption_tlvs:
                    encryption_tlvs.append(enc_name)
            elif t_type == 0x40:
                if t_len != 12:
                    raise TargetFailure(
                        "malformed",
                        f"byte offset {cursor}: dependency TLV declares {t_len} bytes, expected 12",
                        format="mcuboot",
                        offset=cursor,
                        field="dependency",
                    )
                dep_ver = _unpack_version(data, val_start + 4)
                dependencies.append({"image_id": data[val_start], **dep_ver})
            elif t_type == 0x50:
                if t_len != 4:
                    raise TargetFailure(
                        "malformed",
                        f"byte offset {cursor}: sec-cnt TLV declares {t_len} bytes, expected 4",
                        format="mcuboot",
                        offset=cursor,
                        field="sec-cnt",
                    )
                if security_counter is None:
                    security_counter = struct.unpack_from("<I", data, val_start)[0]

        cursor = val_end
        index += 1

    return {
        "total_bytes": total_bytes,
        "end_offset": end_offset,
        "records": records,
        "digests": digests,
        "signatures": signatures,
        "dependencies": dependencies,
        "encryption_tlvs": encryption_tlvs,
        "security_counter": security_counter,
    }


def _verify_digests(
    data: bytes,
    protected_end: int,
    declared_digests: list[dict[str, Any]],
    *,
    encrypted: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    if not declared_digests:
        return [], []
    if encrypted:
        return [
            {
                "area": item["area"],
                "algorithm": item["algorithm"],
                "declared": item["declared"],
                "computed": None,
                "status": "encrypted-unverified",
            }
            for item in declared_digests
        ], []

    hashed_region = data[:protected_end]
    computed_cache: dict[str, str] = {}
    results: list[dict[str, Any]] = []
    limitations: list[str] = []
    for item in declared_digests:
        alg = item["algorithm"]
        if alg not in computed_cache:
            computed_cache[alg] = hashlib.new(alg, hashed_region).hexdigest()
        computed_hex = computed_cache[alg]
        valid = computed_hex == item["declared"]
        if not valid:
            limitations.append(
                f"MCUboot {item['area']} {alg} TLV does not match header + payload + protected TLVs: "
                f"declared {item['declared']}, computed {computed_hex}"
            )
        results.append({
            "area": item["area"],
            "algorithm": alg,
            "declared": item["declared"],
            "computed": computed_hex,
            "status": "valid" if valid else "invalid",
        })
    return results, limitations


def inspect_mcuboot_bytes(
    data: bytes,
    *,
    max_records: int = 10_000,
) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse MCUboot 0x96F3B83D header, protected/unprotected TLV areas, and digests passively."""
    if len(data) < MCUBOOT_HEADER_MIN_BYTES:
        if len(data) >= 4 and struct.unpack_from("<I", data, 0)[0] == MCUBOOT_LEGACY_V1_MAGIC:
            raise TargetFailure(
                "unsupported",
                "Legacy MCUboot v1 images (magic 0x96f3b83c) are not supported; only 0x96f3b83d images are decoded.",
                format="mcuboot",
                offset=0,
                field="ih_magic",
            )
        raise TargetFailure(
            "truncated",
            f"MCUboot header is truncated: {len(data)} bytes, expected at least {MCUBOOT_HEADER_MIN_BYTES}",
            format="mcuboot",
            offset=0,
            field="image_header",
            available_bytes=len(data),
            required_bytes=MCUBOOT_HEADER_MIN_BYTES,
        )

    magic, load_addr, hdr_size, prot_tlv_size, img_size, flags = struct.unpack_from("<IIHHII", data, 0)
    if magic == MCUBOOT_LEGACY_V1_MAGIC:
        raise TargetFailure(
            "unsupported",
            "Legacy MCUboot v1 images (magic 0x96f3b83c) are not supported; only 0x96f3b83d images are decoded.",
            format="mcuboot",
            offset=0,
            field="ih_magic",
        )
    if magic != MCUBOOT_MAGIC:
        raise TargetFailure(
            "malformed",
            f"MCUboot magic mismatch: expected 0x{MCUBOOT_MAGIC:08x}, found 0x{magic:08x}",
            format="mcuboot",
            offset=0,
            field="ih_magic",
        )
    if hdr_size < MCUBOOT_HEADER_MIN_BYTES:
        raise TargetFailure(
            "malformed",
            f"byte offset 8: ih_hdr_size {hdr_size} is smaller than the 32-byte image_header",
            format="mcuboot",
            offset=8,
            field="ih_hdr_size",
        )
    if prot_tlv_size != 0 and prot_tlv_size < MCUBOOT_TLV_INFO_BYTES:
        raise TargetFailure(
            "malformed",
            f"byte offset 10: nonzero ih_protect_tlv_size {prot_tlv_size} is smaller than 4 bytes",
            format="mcuboot",
            offset=10,
            field="ih_protect_tlv_size",
        )

    payload_end = hdr_size + img_size
    protected_end = payload_end + prot_tlv_size
    if len(data) < protected_end:
        raise TargetFailure(
            "truncated",
            f"MCUboot image is truncated: header ({hdr_size} B), payload ({img_size} B), and protected TLVs ({prot_tlv_size} B) "
            f"require {protected_end} bytes, found {len(data)}",
            format="mcuboot",
            offset=0,
            field="image_size",
            available_bytes=len(data),
            required_bytes=protected_end,
        )

    version = _unpack_version(data, 20)
    pad1 = struct.unpack_from("<I", data, 28)[0]
    flag_names = [name for bit, name in _FLAG_BITS if (flags & bit) != 0]
    unknown_flags = (flags & ~_KNOWN_FLAGS_MASK) & 0xFFFFFFFF
    encrypted_flag = (flags & _ENCRYPTED_FLAGS_MASK) != 0
    compressed_flag = (flags & _COMPRESSED_FLAGS_MASK) != 0

    protected_area = None
    if prot_tlv_size > 0:
        protected_area = _parse_tlv_area(data, "protected", payload_end, MCUBOOT_PROTECTED_TLV_MAGIC)
        if protected_area["total_bytes"] != prot_tlv_size:
            raise TargetFailure(
                "malformed",
                f"byte offset {payload_end + 2}: protected it_tlv_tot {protected_area['total_bytes']} "
                f"disagrees with ih_protect_tlv_size {prot_tlv_size}",
                format="mcuboot",
                offset=payload_end + 2,
                field="ih_protect_tlv_size",
            )

    unprotected_area = None
    image_end = protected_end
    if len(data) >= protected_end + MCUBOOT_TLV_INFO_BYTES:
        next_magic = struct.unpack_from("<H", data, protected_end)[0]
        if next_magic == MCUBOOT_TLV_MAGIC:
            unprotected_area = _parse_tlv_area(data, "unprotected", protected_end, MCUBOOT_TLV_MAGIC)
            image_end = unprotected_area["end_offset"]
        elif next_magic == MCUBOOT_PROTECTED_TLV_MAGIC:
            raise TargetFailure(
                "malformed",
                f"byte offset {protected_end}: unexpected protected TLV magic 0x6908 after ih_protect_tlv_size {prot_tlv_size}",
                format="mcuboot",
                offset=protected_end,
                field="it_magic",
            )

    encryption_tlvs: list[str] = []
    for area_obj in (protected_area, unprotected_area):
        if area_obj:
            for item in area_obj["encryption_tlvs"]:
                if item not in encryption_tlvs:
                    encryption_tlvs.append(item)

    encrypted = encrypted_flag or bool(encryption_tlvs)
    declared_digests = (
        (protected_area["digests"] if protected_area else [])
        + (unprotected_area["digests"] if unprotected_area else [])
    )
    digests, limitations = _verify_digests(data, protected_end, declared_digests, encrypted=encrypted)

    trailing_bytes = len(data) - image_end
    trailing_erased_only = True
    if trailing_bytes > 0:
        trailing_erased_only = all(b == 0xFF for b in data[image_end:])

    if encrypted:
        limitations.append(
            "MCUboot image declares payload encryption; wrapped keys are not exported and plaintext TLV hashes are not checked against ciphertext."
        )
    if compressed_flag:
        limitations.append(
            "MCUboot header sets a compression flag; payload bytes remain compressed without decompression."
        )
    if trailing_bytes > 0:
        if trailing_erased_only:
            limitations.append(
                f"{trailing_bytes} byte(s) of 0xff flash padding/trailer follow the MCUboot image starting at offset {image_end}."
            )
        else:
            limitations.append(
                f"{trailing_bytes} non-erased byte(s) follow the MCUboot image starting at offset {image_end} (swap trailer or appended data)."
            )

    all_records = (
        (protected_area["records"] if protected_area else [])
        + (unprotected_area["records"] if unprotected_area else [])
    )
    rec_limit = min(MCUBOOT_INLINE_TLV_LIMIT, max(1, max_records))
    kept_records = all_records[:rec_limit]
    omitted_records = max(0, len(all_records) - len(kept_records))

    signatures = (
        (protected_area["signatures"] if protected_area else [])
        + (unprotected_area["signatures"] if unprotected_area else [])
    )
    dependencies = (
        (protected_area["dependencies"] if protected_area else [])
        + (unprotected_area["dependencies"] if unprotected_area else [])
    )
    security_counter = (
        protected_area["security_counter"]
        if protected_area and protected_area["security_counter"] is not None
        else (unprotected_area["security_counter"] if unprotected_area else None)
    )

    has_invalid_digest = any(d["status"] == "invalid" for d in digests)
    non_erased_trailing = trailing_bytes > 0 and not trailing_erased_only
    hdr_cov = (
        CoverageDeclaration(status="unknown")
        if (has_invalid_digest or non_erased_trailing or encrypted)
        else CoverageDeclaration.complete()
    )

    header_meta = {
        "magic": f"0x{magic:08x}",
        "load_address": f"0x{load_addr:08x}",
        "header_size": hdr_size,
        "protected_tlv_size": prot_tlv_size,
        "unprotected_tlv_size": unprotected_area["total_bytes"] if unprotected_area else None,
        "image_size": img_size,
        "flags": f"0x{flags:08x}",
        "flag_names": flag_names,
        "unknown_flags": f"0x{unknown_flags:08x}",
        "version": version,
        "pad1": pad1,
        "encrypted": encrypted,
        "compressed": compressed_flag,
        "encryption_tlvs": encryption_tlvs,
        "security_counter": security_counter,
        "trailing_bytes": trailing_bytes,
        "trailing_erased_only": trailing_erased_only,
        "limitations": limitations,
    }

    tlv_cov = (
        CoverageDeclaration.partial(omitted_count=omitted_records)
        if omitted_records > 0
        else CoverageDeclaration.complete()
    )
    facets = [
        make_facet("mcuboot_header", header_meta, coverage=hdr_cov),
        make_facet("mcuboot_tlv_records", kept_records, coverage=tlv_cov, item_count=len(kept_records)),
        make_facet("mcuboot_digests", digests, item_count=len(digests)),
        make_facet("mcuboot_signatures", signatures, item_count=len(signatures)),
        make_facet("mcuboot_dependencies", dependencies, item_count=len(dependencies)),
    ]

    if not digests:
        digest_summary = "none"
    elif encrypted:
        digest_summary = "encrypted-unverified"
    elif has_invalid_digest:
        digest_summary = "invalid"
    else:
        digest_summary = "valid"

    sigs = [
        make_signature(
            "format",
            "mcuboot",
            {
                "version": version["text"],
                "flags": flag_names,
                "digest_status": digest_summary,
                "signature_count": len(signatures),
            },
        )
    ]
    return "mcuboot-image", f"MCUboot image v{version['text']} ({img_size} B payload)", facets, sigs
