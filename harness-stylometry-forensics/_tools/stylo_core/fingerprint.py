"""Pure-stdlib linguistic fingerprinting (ported from SME ``src/scribe/engine.py`` & ``pystyl_wrapper.py``)."""

from __future__ import annotations

from collections import Counter
import math
import re
import statistics
from typing import Any

from .document import TextDocument, seal_text_envelope, split_sentences, tokenize_words
from .envelope import make_signature
from .io_guard import TargetFailure

_PASSIVE_VOICE_RX = re.compile(
    r"\b(was|were|is|are|be|been|being|has been|have been|had been)\s+\w+ed\b",
    re.IGNORECASE,
)
_CLAUSE_CONJUNCTION_RX = re.compile(
    r"\b(and|but|or|while|whereas|although|because|since|when|where)\b",
    re.IGNORECASE,
)
_PUNCT_MARKS = (",", ";", ":", "!", "?", "(", ")", '"', "'")


def mendenhall_word_length_distribution(text_or_doc: str | TextDocument) -> dict[int, float]:
    """Compute Mendenhall's Breadth (normalized word-length distribution, lengths 1..20)."""
    tokens = text_or_doc.tokens if isinstance(text_or_doc, TextDocument) else tokenize_words(text_or_doc)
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


def extract_fingerprint_metrics(text_or_doc: str | TextDocument, *, author_id: str | None = None) -> dict[str, Any]:
    """Extract deterministic syntactic, lexical, punctuation, and Mendenhall features."""
    doc = TextDocument.coerce(text_or_doc, operation="extract_fingerprint")
    if not doc.sentences or not doc.tokens:
        raise TargetFailure("selection", "Input text lacks extractable sentences or word tokens", operation="extract_fingerprint")

    sent_lengths = [len(s.split()) for s in doc.sentences]
    avg_sent_len = statistics.mean(sent_lengths)
    sent_len_std = statistics.pstdev(sent_lengths) if len(sent_lengths) > 1 else 0.0
    vocab_basis = doc.alpha_words or doc.tokens
    avg_word_len = statistics.mean([len(w) for w in vocab_basis])
    ttr = len(set(vocab_basis)) / len(vocab_basis)

    passive_hits = len(_PASSIVE_VOICE_RX.findall(doc.text))
    passive_ratio = min(1.0, passive_hits / max(1, len(doc.sentences)))
    active_ratio = max(0.0, 1.0 - passive_ratio)

    clause_counts = [1 + len(_CLAUSE_CONJUNCTION_RX.findall(s)) for s in doc.sentences]
    avg_clause_count = statistics.mean(clause_counts)

    char_scale = max(1, len(doc.text)) / 1000.0
    punct_profile = {mark: round(doc.text.count(mark) / char_scale, 4) for mark in _PUNCT_MARKS}
    punct_profile["em_dash"] = round((doc.text.count("—") + doc.text.count("--")) / char_scale, 4)

    breadth = mendenhall_word_length_distribution(doc)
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
        "char_count": len(doc.text),
        "token_count": len(doc.tokens),
        "sentence_count": len(doc.sentences),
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
    text_or_doc: str | TextDocument,
    *,
    author_id: str | None = None,
    source_label: str = "inline:text",
) -> dict[str, Any]:
    """Extract a linguistic fingerprint and seal it inside a ``stylo_core.envelope/1``."""
    doc = TextDocument.coerce(text_or_doc, operation="extract_fingerprint")
    metrics = extract_fingerprint_metrics(doc, author_id=author_id)
    limitations: list[str] = []
    if metrics["token_count"] < 150:
        limitations.append("Short sample (<150 tokens): stylometric stability is reduced.")
    sigs = [
        make_signature(
            "stylometry",
            "linguistic_fingerprint",
            {"token_count": metrics["token_count"], "ttr": metrics["type_token_ratio"]},
        )
    ]
    return seal_text_envelope(
        doc,
        source_label=source_label,
        detected_kind="text_fingerprint",
        facet_name="fingerprint",
        facet_data=metrics,
        scope="fingerprint",
        item_count=metrics["token_count"],
        signatures=sigs,
        limitations=limitations,
    )


__all__ = [
    "cosine_similarity",
    "extract_fingerprint_metrics",
    "extract_linguistic_fingerprint",
    "mendenhall_word_length_distribution",
    "split_sentences",
    "tokenize_words",
]
