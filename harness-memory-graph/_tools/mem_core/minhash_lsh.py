"""Shannon entropy gate & 32-permutation MinHash/LSH entity deduplication (pure stdlib)."""

from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex


def _char_entropy(text: str) -> float:
    if not text:
        return 0.0
    counts = Counter(text)
    n = len(text)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _shingles(text: str, k: int = 3) -> set[str]:
    clean = " ".join(text.lower().split())
    if len(clean) <= k:
        return {clean} if clean else set()
    return {clean[i : i + k] for i in range(len(clean) - k + 1)}


def _minhash_signature(shingles: set[str], num_perm: int = 32) -> tuple[int, ...]:
    if not shingles:
        return (0,) * num_perm
    sig: list[int] = []
    for p in range(num_perm):
        best = (1 << 64) - 1
        for sh in shingles:
            h = int.from_bytes(hashlib.blake2b(f"{p}:{sh}".encode("utf-8"), digest_size=8).digest(), "big")
            if h < best:
                best = h
        sig.append(best)
    return tuple(sig)


def deduplicate_entities_minhash(
    entities: list[dict[str, Any]],
    *,
    min_entropy_bits: float = 1.5,
    jaccard_threshold: float = 0.65,
    source_label: str = "<minhash_lsh>",
) -> dict[str, Any]:
    """Gate low-entropy noise and cluster near-duplicate entities via 32-perm MinHash/LSH."""
    kept: list[dict[str, Any]] = []
    low_entropy_dropped: list[str] = []
    sigs: list[tuple[int, ...]] = []

    for idx, ent in enumerate(entities):
        eid = str(ent.get("id") or f"ent-{idx + 1:03d}")
        name = str(ent.get("name") or "")
        h = _char_entropy(name)
        if h < min_entropy_bits:
            low_entropy_dropped.append(eid)
            continue
        sh = _shingles(name)
        sig = _minhash_signature(sh, num_perm=32)
        kept.append({"id": eid, "name": name, "entropy_bits": round(h, 4)})
        sigs.append(sig)

    # LSH 8 bands x 4 rows candidate pairs + exact MinHash similarity check
    buckets: dict[tuple[int, tuple[int, ...]], list[int]] = {}
    for i, sig in enumerate(sigs):
        for band in range(8):
            key = (band, sig[band * 4 : (band + 1) * 4])
            buckets.setdefault(key, []).append(i)

    candidate_pairs: set[tuple[int, int]] = set()
    for idxs in buckets.values():
        if len(idxs) > 1:
            for a_i in range(len(idxs)):
                for b_i in range(a_i + 1, len(idxs)):
                    u, v = min(idxs[a_i], idxs[b_i]), max(idxs[a_i], idxs[b_i])
                    candidate_pairs.add((u, v))

    duplicates: list[dict[str, Any]] = []
    merged_into: dict[str, str] = {}
    for u, v in sorted(candidate_pairs):
        sim = sum(1 for a, b in zip(sigs[u], sigs[v]) if a == b) / 32.0
        if sim >= jaccard_threshold:
            duplicates.append({
                "canonical": kept[u]["id"],
                "duplicate": kept[v]["id"],
                "canonical_name": kept[u]["name"],
                "duplicate_name": kept[v]["name"],
                "minhash_similarity": round(sim, 4),
            })
            merged_into[kept[v]["id"]] = kept[u]["id"]

    facets = {
        "minhash_dedup": make_facet(
            "minhash_dedup",
            {
                "input_count": len(entities),
                "low_entropy_dropped": low_entropy_dropped,
                "retained_count": len(kept),
                "duplicate_pair_count": len(duplicates),
                "duplicates": duplicates,
                "merged_into": merged_into,
            },
            coverage=CoverageDeclaration.complete("dedup"),
            item_count=len(entities),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="minhash_lsh_dedup",
        facets=facets,
        signatures=[make_signature("minhash_lsh", "32perm_8band", {"duplicates": len(duplicates)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(duplicates, sort_keys=True)),
    )
