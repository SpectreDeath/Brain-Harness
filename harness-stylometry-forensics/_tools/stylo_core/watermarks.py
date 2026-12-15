"""Pure-stdlib invisible Unicode & statistical watermark decoder (ported from SME ``ext_stetho_scan``)."""

from __future__ import annotations

from collections import Counter
import statistics
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .fingerprint import tokenize_words
from .io_guard import TargetFailure

INVISIBLE_MARKERS: dict[str, str] = {
    "\u200b": "ZERO WIDTH SPACE",
    "\u200c": "ZERO WIDTH NON-JOINER",
    "\u200d": "ZERO WIDTH JOINER",
    "\u200e": "LEFT-TO-RIGHT MARK",
    "\u200f": "RIGHT-TO-LEFT MARK",
    "\u202a": "LEFT-TO-RIGHT EMBEDDING",
    "\u202b": "RIGHT-TO-LEFT EMBEDDING",
    "\u202c": "POP DIRECTIONAL FORMATTING",
    "\u202d": "LEFT-TO-RIGHT OVERRIDE",
    "\u202e": "RIGHT-TO-LEFT OVERRIDE",
    "\u2060": "WORD JOINER",
    "\u2061": "FUNCTION APPLICATION",
    "\u2062": "INVISIBLE TIMES",
    "\u2063": "INVISIBLE SEPARATOR",
    "\ufeff": "ZERO WIDTH NO-BREAK SPACE (BOM)",
    "\u034f": "COMBINING GRAPHEME JOINER",
    "\u061c": "ARABIC LETTER MARK",
    "\u180e": "MONGOLIAN VOWEL SEPARATOR",
}

COMMON_FUNCTION_TOKENS = ("the", "of", "and", "to", "a", "in", "is", "it", "for", "that")

PROVIDER_SIGNATURES: dict[str, dict[str, Any]] = {
    "OPENAI": {"common_tokens": ["the", "of", "and", "to", "a", "in", "is", "it"], "z_score_threshold": 2.5},
    "GOOGLE": {"common_tokens": ["the", "of", "and", "to", "a", "in", "for", "is"], "z_score_threshold": 2.2},
    "ANTHROPIC": {"common_tokens": ["the", "of", "and", "to", "a", "in", "that", "is"], "z_score_threshold": 2.8},
    "META": {"common_tokens": ["the", "of", "and", "to", "a", "in", "is", "for"], "z_score_threshold": 2.0},
}

ENGLISH_LETTER_FREQ: dict[str, float] = {
    "e": 12.70, "t": 9.06, "a": 8.17, "o": 7.51, "i": 6.97, "n": 6.75,
    "s": 6.33, "h": 6.09, "r": 5.99, "d": 4.25, "l": 4.03, "c": 2.78,
    "u": 2.76, "m": 2.41, "w": 2.36, "f": 2.23, "g": 2.02, "y": 1.97,
    "p": 1.93, "b": 1.29, "v": 0.98, "k": 0.77, "j": 0.15, "x": 0.15,
    "q": 0.10, "z": 0.07,
}


def detect_invisible_markers(text: str) -> list[dict[str, Any]]:
    """Locate invisible zero-width and directional Unicode characters with exact offsets."""
    hits: list[dict[str, Any]] = []
    for idx, ch in enumerate(text):
        label = INVISIBLE_MARKERS.get(ch)
        if label is not None:
            hits.append({"offset": idx, "codepoint": f"U+{ord(ch):04X}", "name": label})
    return hits


def calculate_token_z_scores(tokens: list[str]) -> dict[str, float]:
    """Compute relative frequency Z-scores across common English function words."""
    if not tokens:
        return {}
    counts = Counter(tokens)
    total = len(tokens)
    freqs = {tok: count / total for tok, count in counts.items()}
    observed = [freqs.get(tok, 0.0) for tok in COMMON_FUNCTION_TOKENS]
    mean_freq = statistics.mean(observed)
    std_dev = statistics.stdev(observed) if len(observed) > 1 else 0.0
    if std_dev <= 0.0:
        return {tok: 0.0 for tok in COMMON_FUNCTION_TOKENS if tok in freqs}
    return {
        tok: round((freqs[tok] - mean_freq) / std_dev, 4)
        for tok in COMMON_FUNCTION_TOKENS
        if tok in freqs
    }


def analyze_letter_deviations(text: str) -> dict[str, float]:
    """Compare observed alphabetic letter percentages against standard English frequencies."""
    counts: Counter[str] = Counter()
    total = 0
    for ch in text.lower():
        if "a" <= ch <= "z":
            counts[ch] += 1
            total += 1
    if total == 0:
        return {}
    return {
        ch: round(((count / total) * 100.0) - ENGLISH_LETTER_FREQ.get(ch, 0.0), 4)
        for ch, count in sorted(counts.items())
    }


def _match_provider_signature(z_scores: dict[str, float]) -> str | None:
    if not z_scores:
        return None
    best_provider: str | None = None
    best_diff = float("inf")
    for provider, spec in PROVIDER_SIGNATURES.items():
        matched = 0
        diff_sum = 0.0
        for tok in spec["common_tokens"]:
            if tok in z_scores:
                diff_sum += abs(abs(z_scores[tok]) - float(spec["z_score_threshold"]))
                matched += 1
        if matched > 0 and diff_sum < best_diff:
            best_diff = diff_sum
            best_provider = provider
    return best_provider if best_diff < 5.0 else None


def scan_watermarks(text: str, *, source_label: str = "inline:text") -> dict[str, Any]:
    """Scan text for invisible Unicode markers and statistical token/letter anomalies."""
    if not isinstance(text, str) or not text.strip():
        raise TargetFailure("selection", "Input text must be non-empty for watermark scan", operation="scan_watermarks")

    markers = detect_invisible_markers(text)
    tokens = tokenize_words(text)
    z_scores = calculate_token_z_scores(tokens)
    provider = _match_provider_signature(z_scores)
    char_devs = analyze_letter_deviations(text)

    score = 0.0
    if markers:
        score += 0.4
    sig_z = [z for z in z_scores.values() if abs(z) > 2.0]
    score += min(len(sig_z) * 0.1, 0.3)
    if provider:
        score += 0.3
    extreme_devs = [d for d in char_devs.values() if abs(d) > 5.0]
    score += min(len(extreme_devs) * 0.05, 0.2)
    confidence = round(min(score, 1.0), 4)

    status = "WATERMARK_SIGNALS_DETECTED" if (markers or provider) else "NO_SIGNALS_DETECTED"
    data = {
        "status": status,
        "has_invisible_markers": bool(markers),
        "invisible_marker_count": len(markers),
        "detected_markers": markers,
        "z_score_analysis": z_scores,
        "provider_signature": provider,
        "extreme_letter_deviations": {k: v for k, v in char_devs.items() if abs(v) > 5.0},
        "confidence_score": confidence,
    }
    facet = make_facet(
        "watermarks",
        data,
        coverage=CoverageDeclaration.complete("watermarks"),
        item_count=len(markers) + (1 if provider else 0),
    )
    sigs: list[dict[str, Any]] = []
    if markers:
        sigs.append(make_signature("watermark", "invisible_unicode_markers", {"count": len(markers)}))
    if provider:
        sigs.append(make_signature("watermark", f"statistical_profile:{provider}", {"confidence": confidence}))

    return make_envelope(
        target_path=source_label,
        detected_kind="watermark_scan",
        facets={"watermarks": facet},
        signatures=sigs,
        limitations=["Function-word Z-score provider matching is heuristic; invisible Unicode markers are deterministic."],
        sha256=sha256_hex(text.encode("utf-8")),
        size_bytes=len(text.encode("utf-8")),
    )
