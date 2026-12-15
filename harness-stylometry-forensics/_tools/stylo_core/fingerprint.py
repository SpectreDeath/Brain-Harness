"""Pure-stdlib linguistic fingerprinting (ported from SME ``src/scribe/engine.py`` & ``pystyl_wrapper.py``)."""

from __future__ import annotations

from collections import Counter
import math
import re
import statistics
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

_SENTENCE_SPLIT_RX = re.compile(r"[.!?]+")
_WORD_RX = re.compile(r"\b[a-zA-Z]+\b")
_ALL_TOKEN_RX = re.compile(r"\b\w+\b")
_PASSIVE_VOICE_RX = re.compile(
    r"\b(was|were|is|are|be|been|being|has been|have been|had been)\s+\w+ed\b",
    re.IGNORECASE,
)
_CLAUSE_CONJUNCTION_RX = re.compile(
    r"\b(and|but|or|while|whereas|although|because|since|when|where)\b",
    re.IGNORECASE,
)
_PUNCT_MARKS = (",", ";", ":", "!", "?", "(", ")", '"', "'")


def tokenize_words(text: str) -> list[str]:
    """Extract lowercase alphanumeric word tokens."""
    if not text:
        return []
    return [w.lower() for w in _ALL_TOKEN_RX.findall(text)]


def split_sentences(text: str) -> list[str]:
    """Split text into non-empty stripped sentences."""
    return [s.strip() for s in _SENTENCE_SPLIT_RX.split(text) if s.strip()]


def mendenhall_word_length_distribution(text: str) -> dict[int, float]:
    """Compute Mendenhall's Breadth (normalized word-length distribution, lengths 1..20)."""
    tokens = tokenize_words(text)
    total = len(tokens)
    if total == 0:
        return {}
    counts = Counter(min(len(tok), 20) for tok in tokens)
    return {length: round(count / total, 6) for length, count in sorted(counts.items())}


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Pure-stdlib cosine similarity clamped to [0.0, 1.0]."""
    if len(vec_a) != len(vec_b):
        raise ValueError(f"Vector dimensionality mismatch: {len(vec_a)} != {len(vec_b)}")
    norm_a = math.sqrt(sum(x * x for x in vec_a))
    norm_b = math.sqrt(sum(x * x for x in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def extract_fingerprint_metrics(text: str, *, author_id: str | None = None) -> dict[str, Any]:
    """Extract deterministic syntactic, lexical, punctuation, and Mendenhall features."""
    if not isinstance(text, str) or not text.strip():
        raise TargetFailure("selection", "Input text must be a non-empty string", operation="extract_fingerprint")

    sentences = split_sentences(text)
    alpha_words = [w.lower() for w in _WORD_RX.findall(text)]
    all_tokens = tokenize_words(text)
    if not sentences or not all_tokens:
        raise TargetFailure("selection", "Input text lacks extractable sentences or word tokens", operation="extract_fingerprint")

    sent_lengths = [len(s.split()) for s in sentences]
    avg_sent_len = statistics.mean(sent_lengths)
    sent_len_std = statistics.pstdev(sent_lengths) if len(sent_lengths) > 1 else 0.0
    word_lengths = [len(w) for w in (alpha_words or all_tokens)]
    avg_word_len = statistics.mean(word_lengths)

    vocab_basis = alpha_words or all_tokens
    ttr = len(set(vocab_basis)) / len(vocab_basis)

    passive_hits = len(_PASSIVE_VOICE_RX.findall(text))
    passive_ratio = min(1.0, passive_hits / max(1, len(sentences)))
    active_ratio = max(0.0, 1.0 - passive_ratio)

    clause_counts = [1 + len(_CLAUSE_CONJUNCTION_RX.findall(s)) for s in sentences]
    avg_clause_count = statistics.mean(clause_counts)

    char_scale = max(1, len(text)) / 1000.0
    punct_profile = {mark: round(text.count(mark) / char_scale, 4) for mark in _PUNCT_MARKS}
    punct_profile["em_dash"] = round((text.count("—") + text.count("--")) / char_scale, 4)

    breadth = mendenhall_word_length_distribution(text)
    breadth_vec = [breadth.get(i, 0.0) for i in range(1, 21)]
    feature_vector = [
        round(min(avg_sent_len / 50.0, 1.0), 6),
        round(min(sent_len_std / 25.0, 1.0), 6),
        round(min(avg_word_len / 12.0, 1.0), 6),
        round(ttr, 6),
        round(passive_ratio, 6),
        round(min(avg_clause_count / 6.0, 1.0), 6),
        *breadth_vec,
    ]

    return {
        "author_id": author_id,
        "char_count": len(text),
        "token_count": len(all_tokens),
        "sentence_count": len(sentences),
        "avg_sentence_length": round(avg_sent_len, 4),
        "sentence_length_std": round(sent_len_std, 4),
        "avg_word_length": round(avg_word_len, 4),
        "type_token_ratio": round(ttr, 4),
        "passive_voice_ratio": round(passive_ratio, 4),
        "active_voice_ratio": round(active_ratio, 4),
        "avg_clause_count": round(avg_clause_count, 4),
        "punctuation_per_1k": punct_profile,
        "mendenhall_breadth": {str(k): v for k, v in breadth.items()},
        "feature_vector": feature_vector,
    }


def extract_linguistic_fingerprint(
    text: str,
    *,
    author_id: str | None = None,
    source_label: str = "inline:text",
) -> dict[str, Any]:
    """Extract a linguistic fingerprint and seal it inside a ``stylo_core.envelope/1``."""
    metrics = extract_fingerprint_metrics(text, author_id=author_id)
    limitations: list[str] = []
    if metrics["token_count"] < 150:
        limitations.append("Short sample (<150 tokens): stylometric stability is reduced.")
    facet = make_facet(
        "fingerprint",
        metrics,
        coverage=CoverageDeclaration.complete("fingerprint"),
        item_count=metrics["token_count"],
    )
    sigs = [
        make_signature(
            "stylometry",
            "linguistic_fingerprint",
            {"token_count": metrics["token_count"], "ttr": metrics["type_token_ratio"]},
        )
    ]
    return make_envelope(
        target_path=source_label,
        detected_kind="text_fingerprint",
        facets={"fingerprint": facet},
        signatures=sigs,
        limitations=limitations,
        sha256=sha256_hex(text.encode("utf-8")),
        size_bytes=len(text.encode("utf-8")),
    )
