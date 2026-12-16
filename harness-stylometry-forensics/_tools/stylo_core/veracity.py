"""Pure-stdlib epistemic veracity & synthetic source de-anonymization (ported from SME ``gatekeeper_logic.py`` & ``sda_engine.py``)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
import math
import statistics
from typing import Any

from .document import TextDocument, seal_text_envelope, split_sentences, tokenize_words
from .envelope import make_signature
from .fingerprint import cosine_similarity


def calculate_shannon_entropy(text: str) -> float:
    """Compute Shannon entropy in bits per character."""
    if not text:
        return 0.0
    counts = Counter(text)
    length = len(text)
    entropy = 0.0
    for count in counts.values():
        p = count / length
        entropy -= p * math.log2(p)
    return round(entropy, 6)


def calculate_burstiness(text_or_doc: str | TextDocument) -> float:
    """Compute sentence-length burstiness (standard deviation in words across sentences)."""
    sentences = text_or_doc.sentences if isinstance(text_or_doc, TextDocument) else split_sentences(text_or_doc)
    if len(sentences) < 2:
        return 0.0
    lengths = [len(s.split()) for s in sentences]
    return round(statistics.stdev(lengths), 6) if len(lengths) >= 2 else 0.0


def _trigrams(tokens: Sequence[str]) -> set[tuple[str, str, str]]:
    if len(tokens) < 3:
        return set()
    return set(zip(tokens, tokens[1:], tokens[2:]))


def calculate_vault_proximity(text_or_doc: str | TextDocument, vault_texts: Sequence[str] | None = None) -> float:
    """Compute max trigram containment overlap against synthetic reference vault samples."""
    if not vault_texts:
        return 0.0
    tokens = text_or_doc.tokens if isinstance(text_or_doc, TextDocument) else tokenize_words(text_or_doc)
    text_grams = _trigrams(tokens)
    if not text_grams:
        return 0.0
    max_sim = 0.0
    for sample in vault_texts:
        v_grams = _trigrams(tokenize_words(sample))
        if not v_grams:
            continue
        sim = len(text_grams & v_grams) / len(text_grams)
        if sim > max_sim:
            max_sim = sim
    return round(max_sim, 6)


def calculate_normalized_trust_score(
    entropy: float,
    burstiness: float,
    vault_proximity: float = 0.0,
) -> dict[str, Any]:
    """Compute Normalized Trust Score (NTS 0-100) from entropy, burstiness & vault containment."""
    entropy_deficit = max(0.0, 4.5 - entropy)
    entropy_penalty = entropy_deficit * 25.0
    burstiness_deficit = max(0.0, 6.0 - burstiness)
    burstiness_penalty = burstiness_deficit * 8.0
    vault_penalty = vault_proximity * 60.0

    nts = round(max(0.0, min(100.0 - (entropy_penalty + burstiness_penalty + vault_penalty), 100.0)), 1)
    if nts < 50.0:
        label = "Synthetic Hazard"
        signal = "WARNING: SYNTHETIC SIGNAL DETECTED"
    elif nts > 80.0:
        label = "Grounded Human Content"
        signal = "VERIFIED: HUMAN AUTHORSHIP SIGNALS"
    else:
        label = "Indeterminate"
        signal = "CAUTION: MIXED SIGNALS"

    return {
        "nts": nts,
        "label": label,
        "signal": signal,
        "components": {
            "entropy": round(entropy, 4),
            "burstiness": round(burstiness, 4),
            "vault_proximity": round(vault_proximity, 4),
            "penalties": {
                "entropy_deficit": round(entropy_penalty, 2),
                "burstiness_penalty": round(burstiness_penalty, 2),
                "vault_penalty": round(vault_penalty, 2),
            },
        },
    }


def analyze_model_origin(text_or_doc: str | TextDocument, signatures_doc: dict[str, Any] | None) -> dict[str, Any]:
    """Compare relative feature-word frequencies against model-family signature vectors (SDA)."""
    if not signatures_doc or "features" not in signatures_doc or "families" not in signatures_doc:
        return {"detected_family": "Unknown", "confidence": 0.0, "similarity_scores": {}, "signatures_loaded": False}

    features = [str(f).lower() for f in signatures_doc.get("features") or []]
    families = signatures_doc.get("families") or {}
    if isinstance(text_or_doc, TextDocument):
        counts = text_or_doc.token_counts
        total = len(text_or_doc.tokens)
    else:
        words = tokenize_words(text_or_doc)
        counts = Counter(words)
        total = len(words)

    if not total or not features:
        return {"detected_family": "Unknown", "confidence": 0.0, "similarity_scores": {}, "signatures_loaded": True}

    vec_a = [counts.get(feat, 0) / total for feat in features]
    scores: dict[str, float] = {}
    best_family = "Unknown"
    max_sim = 0.0
    for family_name, family_data in sorted(families.items()):
        vec_b = family_data.get("vector") if isinstance(family_data, dict) else None
        if not isinstance(vec_b, list) or len(vec_b) != len(vec_a):
            continue
        sim = cosine_similarity(vec_a, [float(x) for x in vec_b])
        scores[family_name] = round(sim, 4)
        if sim > max_sim:
            max_sim = sim
            best_family = family_name

    confidence = round(max_sim * 100.0, 1)
    detected = best_family if confidence >= 80.0 else "Unknown"
    return {
        "detected_family": detected,
        "best_candidate": best_family,
        "confidence": confidence,
        "similarity_scores": scores,
        "signatures_loaded": True,
    }


def audit_veracity(
    text_or_doc: str | TextDocument,
    *,
    vault_texts: Sequence[str] | None = None,
    signatures_doc: dict[str, Any] | None = None,
    source_label: str = "inline:text",
) -> dict[str, Any]:
    """Run NTS epistemic veracity scoring + SDA model-origin check inside ``stylo_core.envelope/1``."""
    doc = TextDocument.coerce(text_or_doc, operation="audit_veracity")
    entropy = calculate_shannon_entropy(doc.text)
    burstiness = calculate_burstiness(doc)
    vault_prox = calculate_vault_proximity(doc, vault_texts)
    nts_report = calculate_normalized_trust_score(entropy, burstiness, vault_prox)
    sda_report = analyze_model_origin(doc, signatures_doc)

    data = {
        "trust_score": nts_report,
        "model_origin": sda_report,
    }
    limitations: list[str] = []
    if not vault_texts:
        limitations.append("No reference vault samples supplied; vault_proximity evaluated at 0.0.")
    if not sda_report["signatures_loaded"]:
        limitations.append("No model-family signatures supplied; SDA origin attribution skipped.")

    sigs = [make_signature("veracity", "normalized_trust_score", {"nts": nts_report["nts"], "label": nts_report["label"]})]
    if sda_report["detected_family"] != "Unknown":
        sigs.append(make_signature("veracity", f"sda_family:{sda_report['detected_family']}", {"confidence": sda_report["confidence"]}))

    return seal_text_envelope(
        doc,
        source_label=source_label,
        detected_kind="veracity_audit",
        facet_name="veracity",
        facet_data=data,
        scope="veracity",
        item_count=1,
        signatures=sigs,
        limitations=limitations,
    )
