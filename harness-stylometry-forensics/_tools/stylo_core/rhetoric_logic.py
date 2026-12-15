"""Pure-stdlib rhetorical behavior & claim contradiction auditor (ported from SME ``ext_behavior_audit`` & ``ext_logic_auditor``)."""

from __future__ import annotations

from collections import Counter
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .fingerprint import split_sentences, tokenize_words
from .io_guard import Budgets, TargetFailure

EMPHATIC_QUALIFIERS = (
    "in all candor", "to be perfectly honest", "frankly speaking", "truthfully",
    "to tell the truth", "honestly", "in truth", "to be completely frank",
    "let me be clear", "without exaggeration", "to say the least",
    "needless to say", "obviously", "clearly", "undoubtedly", "certainly",
    "indeed", "in fact", "as a matter of fact", "to be sure", "truly",
    "absolutely", "definitely", "surely", "without question",
)

NON_CONTRACTED_DENIALS = (
    "i do not", "i cannot", "i will not", "i would not", "i could not",
    "i should not", "i am not", "i was not", "i were not", "i have not",
    "i had not", "i might not", "i must not", "i shall not", "i can not",
)

RISK_LEXICONS: dict[str, tuple[str, ...]] = {
    "dehumanizing": ("vermin", "parasite", "infestation", "toxic"),
    "distancing": ("collateral", "entities", "units", "case-load"),
}

_NEGATION_STRIP_RX = re.compile(
    r"\b(not|no|never|none|neither|nor|does not|do not|did not|is not|are not|was not|were not|cannot|can not|will not)\b"
)
_STOP_STRIP_RX = re.compile(
    r"\b(the|a|an|this|that|these|those|is|are|was|were|be|been|being|of|in|on|at|by|for|with|to|from)\b"
)

OPPOSITE_TERM_PAIRS: tuple[tuple[str, str], ...] = (
    ("true", "false"), ("yes", "no"), ("good", "bad"), ("right", "wrong"),
    ("increase", "decrease"), ("up", "down"), ("high", "low"), ("big", "small"),
    ("fast", "slow"), ("strong", "weak"), ("positive", "negative"),
    ("success", "failure"), ("begin", "end"), ("start", "stop"),
    ("accept", "reject"), ("include", "exclude"), ("same", "different"),
)

_COMPLETION_TERMS = ("completed", "finished", "done", "accomplished", "achieved", "executed")
_NON_COMPLETION_TERMS = ("not started", "planning", "beginning", "initiating", "starting")


def _extract_claims(text: str, *, max_claims: int) -> tuple[list[str], bool, int]:
    claims: list[str] = []
    seen: set[str] = set()
    truncated = False
    omitted = 0
    for sent in split_sentences(text):
        words = sent.split()
        if len(words) < 3:
            continue
        norm = sent.lower().strip(" .")
        if norm in seen:
            continue
        seen.add(norm)
        if len(claims) >= max_claims:
            truncated = True
            omitted += 1
        else:
            claims.append(sent)
    return claims, truncated, omitted


def _analyze_claim_pair(claim_a: str, claim_b: str) -> dict[str, Any] | None:
    al = claim_a.lower().strip(" .")
    bl = claim_b.lower().strip(" .")

    clean_a = _STOP_STRIP_RX.sub(" ", al)
    clean_b = _STOP_STRIP_RX.sub(" ", bl)
    neg_a = bool(_NEGATION_STRIP_RX.search(clean_a))
    neg_b = bool(_NEGATION_STRIP_RX.search(clean_b))
    if neg_a != neg_b:
        words_a = set(_NEGATION_STRIP_RX.sub(" ", clean_a).split())
        words_b = set(_NEGATION_STRIP_RX.sub(" ", clean_b).split())
        if words_a and words_b:
            jaccard = len(words_a & words_b) / len(words_a | words_b)
            if jaccard >= 0.55:
                return {
                    "claim_a": claim_a,
                    "claim_b": claim_b,
                    "contradiction_type": "direct_negation",
                    "confidence": 0.95,
                    "evidence": f"Direct negation over shared predicate (jaccard={jaccard:.2f})",
                }

    toks_a = set(tokenize_words(al))
    toks_b = set(tokenize_words(bl))
    shared_context = (toks_a & toks_b) - {"the", "is", "are", "was", "were", "a", "an", "to", "in", "of", "and"}
    opp_hits = [
        (t1, t2)
        for t1, t2 in OPPOSITE_TERM_PAIRS
        if (t1 in toks_a and t2 in toks_b) or (t2 in toks_a and t1 in toks_b)
    ]
    if opp_hits and shared_context:
        score = round(min(1.0, 0.4 + 0.3 * len(opp_hits)), 4)
        return {
            "claim_a": claim_a,
            "claim_b": claim_b,
            "contradiction_type": "opposite_terms",
            "confidence": score,
            "evidence": f"Opposite pairs {opp_hits} on shared context {sorted(shared_context)[:4]}",
        }

    comp_a = any(k in al for k in _COMPLETION_TERMS)
    ncomp_b = any(k in bl for k in _NON_COMPLETION_TERMS)
    comp_b = any(k in bl for k in _COMPLETION_TERMS)
    ncomp_a = any(k in al for k in _NON_COMPLETION_TERMS)
    if ((comp_a and ncomp_b) or (comp_b and ncomp_a)) and shared_context:
        return {
            "claim_a": claim_a,
            "claim_b": claim_b,
            "contradiction_type": "semantic_completion",
            "confidence": 0.75,
            "evidence": f"Completion vs non-completion state conflict on {sorted(shared_context)[:4]}",
        }
    return None


def audit_rhetoric_and_logic(
    text: str,
    *,
    budgets: Budgets | None = None,
    source_label: str = "inline:text",
) -> dict[str, Any]:
    """Audit rhetorical deception signals, risk lexicons, and round-robin claim contradictions."""
    if not isinstance(text, str) or not text.strip():
        raise TargetFailure("selection", "Input text must be non-empty for rhetoric audit", operation="audit_rhetoric")

    b = budgets or Budgets()
    lower = text.lower()
    tokens = [t for t in tokenize_words(text) if t.isalpha()]
    ttr = round(len(set(tokens)) / len(tokens), 4) if tokens else 0.0

    counts = Counter(tokens)
    if len(tokens) >= 10 and counts:
        rep_ratio = sum(1 for c in counts.values() if c > 1) / len(counts)
        avg_freq = sum(counts.values()) / len(counts)
        repetitiveness = round((rep_ratio * 0.6) + (min(avg_freq / 10.0, 1.0) * 0.4), 4)
    else:
        repetitiveness = 0.0

    qualifiers = [q for q in EMPHATIC_QUALIFIERS if q in lower]
    denials = [d for d in NON_CONTRACTED_DENIALS if d in lower]
    risk_hits = {
        cat: [term for term in terms if term in tokens or f" {term} " in f" {lower} "]
        for cat, terms in RISK_LEXICONS.items()
    }
    risk_hits = {k: sorted(set(v)) for k, v in risk_hits.items() if v}

    claims, truncated, omitted = _extract_claims(text, max_claims=b.max_claims)
    contradictions: list[dict[str, Any]] = []
    for i in range(len(claims)):
        for j in range(i + 1, len(claims)):
            hit = _analyze_claim_pair(claims[i], claims[j])
            if hit is not None:
                contradictions.append(hit)

    low_diversity = ttr < 0.5
    rhetorical_anomaly = (low_diversity and len(qualifiers) >= 2) or (low_diversity and repetitiveness > 0.7)
    max_contra_conf = max((c["confidence"] for c in contradictions), default=0.0)

    data = {
        "type_token_ratio": ttr,
        "synthetic_repetitiveness_score": repetitiveness,
        "emphatic_qualifiers": qualifiers,
        "emphatic_qualifiers_count": len(qualifiers),
        "non_contracted_denials": denials,
        "non_contracted_denials_count": len(denials),
        "risk_lexicon_hits": risk_hits,
        "rhetorical_anomaly_detected": rhetorical_anomaly,
        "claims_analyzed": len(claims),
        "contradiction_count": len(contradictions),
        "max_contradiction_confidence": round(max_contra_conf, 4),
        "contradictions": contradictions,
    }
    cov = CoverageDeclaration(
        scope="rhetoric_logic",
        status="partial" if truncated else "complete",
        truncated=truncated,
        omitted_count=omitted,
    )
    facet = make_facet(
        "rhetoric_logic",
        data,
        coverage=cov,
        item_count=len(qualifiers) + len(denials) + len(contradictions) + sum(len(v) for v in risk_hits.values()),
    )
    sigs: list[dict[str, Any]] = []
    if rhetorical_anomaly:
        sigs.append(make_signature("rhetoric", "deceptive_synthesis_pattern", {"qualifiers": len(qualifiers), "ttr": ttr}))
    if contradictions:
        sigs.append(make_signature("logic", "claim_contradictions", {"count": len(contradictions), "max_confidence": max_contra_conf}))

    return make_envelope(
        target_path=source_label,
        detected_kind="rhetoric_logic_audit",
        facets={"rhetoric_logic": facet},
        signatures=sigs,
        limitations=["Pattern-based rhetorical and lexical contradiction audit; non-exhaustive semantic entailment."],
        sha256=sha256_hex(text.encode("utf-8")),
        size_bytes=len(text.encode("utf-8")),
    )
