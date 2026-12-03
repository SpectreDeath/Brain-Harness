"""REA `rea-directory-tree` v1 content-addressed directory identity (stdlib only).

Encoding (docs/reference/directory-identity.md in morluto/rea v7.0):

    "rea-directory-tree" NUL  u32be(1)  u64be(record count)  record*
    record   = u8(kind)  field(path)  kind-specific fields
    field(b) = u64be(byte length of b)  b

Symlinks are recorded, never followed. FIFOs/sockets/devices are recorded and never opened.
A walk stopped by a limit or an unreadable member is `partial` and has NO digest.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import stat
from typing import Any

from .io_guard import TargetFailure

ALGORITHM = "rea-directory-tree"
VERSION = 1
HEADER = ALGORITHM.encode("ascii") + b"\x00"
EMPTY_ROOT_SHA256 = "b28a57a57239d69019456fc9079821c5f31911fc656d15ff77703cb13991b3b6"

KIND_FILE, KIND_DIR, KIND_SYMLINK, KIND_FIFO, KIND_SOCKET, KIND_BLOCK, KIND_CHAR = 1, 2, 3, 4, 5, 6, 7
KIND_NAMES = {
    KIND_FILE: "file", KIND_DIR: "directory", KIND_SYMLINK: "symlink", KIND_FIFO: "fifo",
    KIND_SOCKET: "socket", KIND_BLOCK: "block-device", KIND_CHAR: "char-device",
}


@dataclass(frozen=True, slots=True)
class DirectoryRecord:
    path: bytes
    kind: int
    content_sha256: bytes | None = None  # 32 raw bytes, regular files only
    target: bytes | None = None  # symlink target bytes exactly as stored

    @property
    def path_text(self) -> str:
        return self.path.decode("utf-8")

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path_text, "kind": KIND_NAMES[self.kind]}
        if self.content_sha256 is not None:
            out["sha256"] = self.content_sha256.hex()
        if self.target is not None:
            out["target"] = self.target.decode("utf-8", errors="replace")
        return out


@dataclass(slots=True)
class DirectoryIdentity:
    status: str  # "complete" | "partial"
    sha256: str | None
    member_count: int
    limitations: list[str] = field(default_factory=list)
    records: list[DirectoryRecord] = field(default_factory=list)

    @property
    def root_digest(self) -> dict[str, Any]:
        if self.status == "complete":
            return {"algorithm": ALGORITHM, "version": VERSION, "sha256": self.sha256}
        return {"algorithm": ALGORITHM, "version": VERSION, "status": "partial", "limitations": list(self.limitations)}

    @property
    def subject(self) -> dict[str, Any]:
        if self.status == "complete":
            return {"kind": "directory", "algorithm": ALGORITHM, "version": VERSION, "sha256": self.sha256}
        return {"kind": "unknown", "reason": "not-observed"}

    def to_dict(self, *, include_records: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "identity": self.subject, "root_digest": self.root_digest,
            "member_count": self.member_count, "limitations": list(self.limitations),
        }
        if include_records:
            out["records"] = [r.describe() for r in self.records]
        return out


def _field(raw: bytes) -> bytes:
    return len(raw).to_bytes(8, "big") + raw


def encode_records(records: list[DirectoryRecord]) -> bytes:
    """Canonical byte string for already-collected records (sorted by path bytes here)."""
    ordered = sorted(records, key=lambda r: r.path)
    out = bytearray(HEADER)
    out += VERSION.to_bytes(4, "big")
    out += len(ordered).to_bytes(8, "big")
    for rec in ordered:
        out += bytes([rec.kind]) + _field(rec.path)
        if rec.kind == KIND_FILE:
            if rec.content_sha256 is None or len(rec.content_sha256) != 32:
                raise ValueError("regular-file record requires 32 raw SHA-256 bytes")
            out += rec.content_sha256
        elif rec.kind == KIND_SYMLINK:
            out += _field(rec.target or b"")
    return bytes(out)


def digest_records(records: list[DirectoryRecord]) -> str:
    return hashlib.sha256(encode_records(records)).hexdigest()


def _kind_of(mode: int) -> int | None:
    for test, kind in (
        (stat.S_ISLNK, KIND_SYMLINK), (stat.S_ISREG, KIND_FILE), (stat.S_ISDIR, KIND_DIR),
        (stat.S_ISFIFO, KIND_FIFO), (stat.S_ISSOCK, KIND_SOCKET), (stat.S_ISBLK, KIND_BLOCK),
        (stat.S_ISCHR, KIND_CHAR),
    ):
        if test(mode):
            return kind
    return None


def _hash_file(path: str, expected_size: int) -> bytes | None:
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            total += len(chunk)
            digest.update(chunk)
    return digest.digest() if total == expected_size else None


def compute_directory_identity(
    root: str | os.PathLike[str],
    *,
    max_members: int = 10_000,
    max_file_bytes: int = 256 * 1024 * 1024,
    max_total_bytes: int = 2 * 1024 * 1024 * 1024,
) -> DirectoryIdentity:
    """Walk ``root`` without following symlinks and return its `rea-directory-tree` v1 identity."""
    root_path = Path(root)
    if not root_path.is_dir():
        raise TargetFailure("selection", "target is not a directory", operation="directory-identity", path=root_path)

    records: list[DirectoryRecord] = []
    limitations: list[str] = []
    total_bytes = 0
    stack: list[tuple[str, bytes]] = [(str(root_path), b"")]
    stopped = False

    while stack and not stopped:
        dir_path, prefix = stack.pop()
        try:
            entries = list(os.scandir(dir_path))
        except OSError as exc:
            limitations.append(f"cannot read directory {prefix.decode('utf-8', 'replace') or '.'}: {exc.strerror}")
            continue
        for entry in entries:
            try:
                name_bytes = os.fsencode(entry.name)
                name_bytes.decode("utf-8")
            except UnicodeError:
                limitations.append("member name is not valid UTF-8")
                continue
            rel = prefix + (b"/" if prefix else b"") + name_bytes
            if len(records) >= max_members:
                limitations.append(f"max_members={max_members} reached")
                stopped = True
                break
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                limitations.append(f"cannot stat {rel.decode('utf-8', 'replace')}: {exc.strerror}")
                continue
            kind = _kind_of(st.st_mode)
            if kind is None:
                limitations.append(f"unknown member kind {rel.decode('utf-8', 'replace')}")
                continue
            if kind == KIND_DIR:
                records.append(DirectoryRecord(rel, kind))
                stack.append((entry.path, rel))
            elif kind == KIND_SYMLINK:
                try:
                    target = os.fsencode(os.readlink(entry.path))
                except OSError as exc:
                    limitations.append(f"cannot read symlink {rel.decode('utf-8', 'replace')}: {exc.strerror}")
                    continue
                records.append(DirectoryRecord(rel, kind, target=target))
            elif kind == KIND_FILE:
                if st.st_size > max_file_bytes or total_bytes + st.st_size > max_total_bytes:
                    limitations.append(f"byte allowance reached at {rel.decode('utf-8', 'replace')}")
                    continue
                try:
                    digest = _hash_file(entry.path, st.st_size)
                except OSError as exc:
                    limitations.append(f"cannot read {rel.decode('utf-8', 'replace')}: {exc.strerror}")
                    continue
                if digest is None:
                    limitations.append(f"{rel.decode('utf-8', 'replace')} changed during read")
                    continue
                total_bytes += st.st_size
                records.append(DirectoryRecord(rel, kind, content_sha256=digest))
            else:
                records.append(DirectoryRecord(rel, kind))

    records.sort(key=lambda r: r.path)
    if limitations:
        return DirectoryIdentity("partial", None, len(records), limitations, records)
    return DirectoryIdentity("complete", digest_records(records), len(records), [], records)
