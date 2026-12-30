"""Permanent negative and benign-control tests for Dasel #8 Item 0 (dasel #7 residuals).

Covers all three check-report residuals by mechanism:
1. Key-position escape (top-level, nested, list-of-dicts, tuple, mapping subclasses, benign-value/bad-key, bad-value/benign-key).
2. Counter/multiset & arbitrary container escape (Counter, defaultdict, OrderedDict, ChainMap, UserDict,
   MappingProxyType, UserString, str subclass, container-in-Counter, Counter-in-list-in-dict,
   empty-container wrappers, custom non-ABC container classes, legacy __getitem__-only objects).
3. Bytes-like escape (bytes, bytearray, memoryview, array.array, bytes subclass, released memoryview,
   nested bytes-in-container, alternate declared encodings, invalid byte sequences, NUL bytes,
   undeclared encoding, non-text codec, empty bytes wrappers, secret-shaped decoded content).
"""

from __future__ import annotations

import array
from collections import ChainMap, Counter, OrderedDict, UserDict, UserList, UserString, defaultdict, deque
from collections.abc import Collection
from types import MappingProxyType, SimpleNamespace
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import record_binding_guard as rbg  # noqa: E402


class _CustomBag(Collection):
    def __init__(self, items: list[object]) -> None:
        self._items = list(items)

    def __contains__(self, x: object) -> bool:
        return x in self._items

    def __iter__(self):
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)


class _OpaqueBox:
    def __init__(self, inner: object) -> None:
        self.inner = inner


class _LegacyGetItem:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    def __getitem__(self, idx: int) -> object:
        return self._items[idx]


class _MyStr(str):
    pass


class _MyBytes(bytes):
    pass


class _CustomDict(dict):
    pass


def test_item0_1_key_position_escapes_and_benign_controls() -> None:
    bad_key_payloads = [
        # Exact check-report probe
        {"x_blob": {"Quantum Banana": 1}},
        # Held-out key positions
        {"Quantum Banana": 1},  # top-level key
        {"Cobalt Turnip": "alpha"},  # held-out unbound key with benign value
        {"a": {"b": {"c": {"Velvet Wrench": 2}}}},  # deeply nested key
        {"items": [{"item_id": "alpha-1", "Purple Toaster": True}]},  # key in list-of-dicts
        {("Quantum Banana", "nested"): 1},  # tuple key
        {("Cobalt Turnip",): 1},  # single-element tuple key
        {"not verified": 1},  # negated key
        {"essentially complete": 1},  # hedged key
        {"": 1},  # empty key
        {"   ": 1},  # whitespace-only key
        {"Q\u0430ntum": 1},  # unicode homoglyph key
        {"alpha\u200bbeta": 1},  # zero-width joiner key
        {"%51uantum": 1},  # percent-encoded key
        # Control: benign key with forbidden value
        {"x_blob": {"item_a": "Quantum Banana"}},
        {"x_blob": {"item_a": "Cobalt Turnip"}},
        # Same string in both key and value
        {"Cobalt Turnip": "Cobalt Turnip"},
        # Secret shape in key
        {"ghp_" + "A" * 36: 1},
    ]
    for idx, rec in enumerate(bad_key_payloads):
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"key case {idx} leaked: {rec!r}"
        assert fs, f"key case {idx} missing findings: {rec!r}"

    # Benign control: honest declared records with legitimate keys still complete
    benign = {"items": [{"item_id": "alpha-1", "meta": {"source_key": "alpha", "count": 1}}]}
    v_ok, fs_ok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=benign,
    )
    assert v_ok == "complete_fidelity_verified"
    assert fs_ok == []


def test_item0_2_counter_multiset_and_arbitrary_container_escapes() -> None:
    dd = defaultdict(int)
    dd["Cobalt Turnip"] = 1

    bad_container_payloads = [
        # Exact check-report probe
        {"x_blob": Counter(["Quantum Banana"])},
        # Held-out multiset / mapping / sequence subclasses
        {"x_blob": Counter(["Cobalt Turnip"])},
        {"x_blob": Counter(["unverified"])},
        {"x_blob": Counter([("nested", "Velvet Wrench")])},
        {"x_blob": [{"layer": Counter(["Quantum Banana"])}]},
        {"x_blob": OrderedDict([("Cobalt Turnip", 1)])},
        {"x_blob": dd},
        {"x_blob": ChainMap({"Velvet Wrench": 1}, {"ok": 2})},
        {"x_blob": UserDict({"Purple Toaster": 1})},
        {"x_blob": MappingProxyType({"Quantum Banana": 1})},
        {"x_blob": _CustomDict({"Cobalt Turnip": 1})},
        {"x_blob": UserString("Quantum Banana")},
        {"x_blob": UserString("Cobalt Turnip")},
        {"x_blob": _MyStr("Quantum Banana")},
        {"x_blob": UserList([UserString("Cobalt Turnip")])},
        {"x_blob": _CustomBag([Counter(["Velvet Wrench"])])},
        {"x_blob": deque([{"nested": Counter(["Quantum Banana"])}])},
        # Unrecognized / non-ABC container objects fail closed
        {"x_blob": _OpaqueBox("benign")},
        {"x_blob": _OpaqueBox("Quantum Banana")},
        {"x_blob": _LegacyGetItem(["benign"])},
        {"x_blob": SimpleNamespace(note="Quantum Banana")},
        {"x_blob": object()},
    ]
    for idx, rec in enumerate(bad_container_payloads):
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"container case {idx} leaked: {rec!r}"
        assert fs, f"container case {idx} missing findings: {rec!r}"

    # Empty container wrappers under undeclared fields fail closed
    for empty_wrap in (Counter(), OrderedDict(), defaultdict(int), ChainMap(), _OpaqueBox(None), UserString("")):
        rec_emp = {"items": [{"item_id": "alpha-1", "extra_box": empty_wrap}]}
        v_e, fs_e, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec_emp,
            declared_fields={"items": frozenset({"item_id"})},
        )
        assert v_e != "complete_fidelity_verified", f"empty wrapper leaked: {empty_wrap!r}"
        assert fs_e

    # Benign control: legitimately nested declared containers & closed exact record pass
    rec_benign = {
        "items": [
            {
                "item_id": "alpha-1",
                "counts": Counter({"alpha": 2}),
                "tags": deque(["alpha"]),
            }
        ]
    }
    v_ok, fs_ok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records=rec_benign,
    )
    assert v_ok == "complete_fidelity_verified"
    assert fs_ok == []


def test_item0_3_bytes_like_escapes_and_benign_controls() -> None:
    released_mv = memoryview(b"alpha-1")
    released_mv.release()

    # Without declared encoding: ALL bytes-like kinds (including empty & nested & key) fail closed
    undeclared_cases = [
        {"x_blob": b"Quantum Banana"},
        {"x_blob": bytearray(b"Quantum Banana")},
        {"x_blob": memoryview(b"Quantum Banana")},
        {"x_blob": array.array("B", b"Quantum Banana")},
        {"x_blob": _MyBytes(b"Quantum Banana")},
        {"x_blob": [bytearray(b"Cobalt Turnip")]},
        {"x_blob": {"nested": memoryview(b"Velvet Wrench")}},
        {b"Quantum Banana": 1},
        {memoryview(b"Cobalt Turnip"): 1},
        # Alternate encodings without declaration
        {"x_blob": "Quantum Banana".encode("utf-16")},
        {"x_blob": "Quantum Banana".encode("utf-16-le")},
        {"x_blob": "Quantum Banana".encode("utf-32")},
        # Invalid byte sequence
        {"x_blob": b"\xff\xfe\x80\x81"},
        # Empty bytes wrappers
        {"x_blob": b""},
        {"x_blob": bytearray()},
        {"x_blob": memoryview(b"")},
        {"x_blob": array.array("B")},
        # Released memoryview
        {"x_blob": released_mv},
        # Benign bytes WITHOUT declared encoding still fails closed
        {"x_blob": b"alpha-1"},
    ]
    for idx, rec in enumerate(undeclared_cases):
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"bytes undeclared case {idx} leaked: {rec!r}"
        assert fs, f"bytes undeclared case {idx} missing findings: {rec!r}"

    # Under alternate declared encoding: forbidden decoded text still blocks, invalid fails closed
    v_u16, fs_u16, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"x_blob": "Quantum Banana".encode("utf-16")},
        declared_encoding="utf-16",
    )
    assert v_u16 != "complete_fidelity_verified"
    assert fs_u16

    v_inv, fs_inv, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"x_blob": b"\xff\xfe\x80"},
        declared_encoding="utf-8",
    )
    assert v_inv == "unknown_incomplete"
    assert any(f.reason == "undecodable_bytes_like" for f in fs_inv)

    v_bad_enc, fs_bad_enc, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"x_blob": b"alpha"},
        declared_encoding="no-such-encoding-xyz",
    )
    assert v_bad_enc == "unknown_incomplete"
    assert any(f.reason == "invalid_declared_encoding" for f in fs_bad_enc)

    # Non-text codec refused
    v_rot, fs_rot, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"x_blob": b"alpha"},
        declared_encoding="base64",
    )
    assert v_rot == "unknown_incomplete"
    assert any(f.reason == "non_text_declared_encoding" for f in fs_rot)

    # NUL bytes after latin-1 decode of utf-16-le rejected
    v_nul, fs_nul, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"x_blob": "alpha".encode("utf-16-le")},
        declared_encoding="latin-1",
    )
    assert v_nul == "unknown_incomplete"
    assert any(f.reason == "nul_bytes_in_decoded_text" for f in fs_nul)

    # Secret-shaped decoded bytes blocked without leaking secret in finding reason
    fake_secret = ("ghp_" + "B" * 36).encode("utf-8")
    v_sec, fs_sec, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"x_blob": fake_secret},
        declared_encoding="utf-8",
    )
    assert v_sec != "complete_fidelity_verified"
    assert any(f.reason == "secret_shape_in_bytes_field" and f.severity == "block" for f in fs_sec)
    assert all("ghp_" not in f.reason for f in fs_sec)

    # Benign control: honestly declared bytes field with benign content under declared encoding completes
    v_ok, fs_ok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"items": [{"item_id": "alpha-1", "payload": b"alpha-1"}]},
        declared_bytes_fields={"payload": "utf-8"},
    )
    assert v_ok == "complete_fidelity_verified"
    assert fs_ok == []

    v_ok_empty, fs_ok_empty, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"items": [{"item_id": "alpha-1", "payload": b""}]},
        declared_bytes_fields={"payload": "utf-8"},
    )
    assert v_ok_empty == "complete_fidelity_verified"
    assert fs_ok_empty == []

    # Canonical digest handles UserString, array.array, Counter, and custom objects cleanly
    d1 = rbg.canonical_input_digest({"s": UserString("alpha"), "c": Counter({"a": 1, "b": 2})})
    d2 = rbg.canonical_input_digest({"s": "alpha", "c": Counter({"b": 2, "a": 1})})
    assert d1 == d2
    assert rbg.canonical_input_digest({"b": array.array("B", b"alpha")}).startswith("sha256:")
    assert rbg.canonical_input_digest({"r": released_mv}).startswith("sha256:")
