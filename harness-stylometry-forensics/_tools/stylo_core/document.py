"""Shared pre-tokenized document, corpus profile & envelope-sealing primitives for ``stylo_core``."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, sha256_hex
from .io_guard import TargetFailure

_SENTENCE_SPLIT_RX = re.compile(r"[.!?]+")
_ALPHA_WORD_RX = re.compile(r"\b[a-zA-Z]+\b")
_ALL_TOKEN_RX = re.compile(r"\b\w+\b")


def tokenize_words(text: str) -> list[str]:
    """Extract lowercase alphanumeric word tokens."""
    if not text:
        return []
    return [w.lower() for w in _ALL_TOKEN_RX.findall(text)]


def split_sentences(text: str) -> list[str]:
    """Split text into non-empty stripped sentences."""
    return [s.strip() for s in _SENTENCE_SPLIT_RX.split(text) if s.strip()]


@dataclass(frozen=True, slots=True)
class TextDocument:
    """Immutable pre-tokenized text representation with deterministic UTF-8 provenance."""

    text: str
    raw_bytes: bytes
    sha256: str
    size_bytes: int
    sentences: tuple[str, ...]
    tokens: tuple[str, ...]
    alpha_words: tuple[str, ...]
    token_counts: Counter[str]

    @classmethod
    def from_text(cls, text: str, *, operation: str = "analyze_text") -> TextDocument:
        if not isinstance(text, str) or not text.strip():
            raise TargetFailure("selection", "Input text must be a non-empty string", operation=operation)
        raw_bytes = text.encode("utf-8")
        tokens = tuple(tokenize_words(text))
        alpha_words = tuple(w.lower() for w in _ALPHA_WORD_RX.findall(text))
        sentences = tuple(split_sentences(text))
        return cls(
            text=text,
            raw_bytes=raw_bytes,
            sha256=sha256_hex(raw_bytes),
            size_bytes=len(raw_bytes),
            sentences=sentences,
            tokens=tokens,
            alpha_words=alpha_words,
            token_counts=Counter(tokens),
        )

    @classmethod
    def coerce(cls, value: str | TextDocument, *, operation: str = "analyze_text") -> TextDocument:
        if isinstance(value, cls):
            return value
        return cls.from_text(value, operation=operation)


@dataclass(frozen=True, slots=True)
class CorpusProfile:
    """Normalized author/impostor corpus with pre-tokenized aggregate counts."""

    author: str
    samples: tuple[str, ...]
    document: TextDocument

    @property
    def token_counts(self) -> Counter[str]:
        return self.document.token_counts

    @property
    def token_count(self) -> int:
        return len(self.document.tokens)


def normalize_corpora(
    raw: Mapping[str, str | Sequence[str]],
    *,
    operation: str = "normalize_corpora",
    allow_single_string: bool = True,
) -> dict[str, list[str]]:
    """Normalize ``{author: str | list[str]}`` mappings into validated non-empty sample lists."""
    if not isinstance(raw, Mapping) or not raw:
        raise TargetFailure("selection", "Corpora mapping must be a non-empty object", operation=operation)
    normalized: dict[str, list[str]] = {}
    for author, entries in sorted(raw.items()):
        if isinstance(entries, str):
            if not allow_single_string:
                raise TargetFailure("malformed", f"Corpus {author!r} must be a list of strings", operation=operation)
            samples = [entries] if entries.strip() else []
        elif isinstance(entries, Sequence):
            samples = [str(item) for item in entries if str(item).strip()]
        else:
            raise TargetFailure("malformed", f"Corpus {author!r} must be a string or list of strings", operation=operation)
        if not samples:
            raise TargetFailure("selection", f"Corpus {author!r} contains no non-empty text samples", operation=operation)
        normalized[str(author)] = samples
    return normalized


def build_corpus_profiles(
    raw: Mapping[str, str | Sequence[str]],
    *,
    operation: str = "build_corpus_profiles",
) -> dict[str, CorpusProfile]:
    """Normalize corpora and pre-tokenize each author's joined profile once."""
    norm = normalize_corpora(raw, operation=operation)
    profiles: dict[str, CorpusProfile] = {}
    for author, samples in norm.items():
        joined = "\n\n".join(samples)
        doc = TextDocument.from_text(joined, operation=operation)
        if not doc.tokens:
            raise TargetFailure("selection", f"Corpus {author!r} contains no valid word tokens", operation=operation)
        profiles[author] = CorpusProfile(author=author, samples=tuple(samples), document=doc)
    return profiles


def seal_text_envelope(
    doc: TextDocument,
    *,
    source_label: str,
    detected_kind: str,
    facet_name: str,
    facet_data: Any,
    scope: str,
    item_count: int | None,
    coverage: CoverageDeclaration | None = None,
    signatures: list[dict[str, Any]] | None = None,
    limitations: list[str] | None = None,
) -> dict[str, Any]:
    """Wrap analyzed facet data in a SHA-256-sealed ``stylo_core.envelope/1``."""
    cov = coverage or CoverageDeclaration.complete(scope)
    facet = make_facet(facet_name, facet_data, coverage=cov, item_count=item_count)
    return make_envelope(
        target_path=source_label,
        detected_kind=detected_kind,
        facets={facet_name: facet},
        signatures=signatures or [],
        limitations=limitations or [],
        sha256=doc.sha256,
        size_bytes=doc.size_bytes,
    )
