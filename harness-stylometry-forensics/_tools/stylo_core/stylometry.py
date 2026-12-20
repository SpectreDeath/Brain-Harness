"""Pure-stdlib stylometry: Kilgariff Chi-squared, Rolling Delta, Zeta lexicon & seeded Impostors."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
import math
import random
import statistics
from typing import Any

from .document import (
    CorpusProfile,
    TextDocument,
    build_corpus_profiles,
    seal_text_envelope,
    tokenize_words,
)
from .envelope import CoverageDeclaration, make_signature
from .fingerprint import cosine_similarity, extract_fingerprint_metrics
from .io_guard import Budgets, TargetFailure


def _chi_squared_from_counts(
    count_a: Counter[str],
    len_a: int,
    count_b: Counter[str],
    len_b: int,
    *,
    top_n: int = 100,
) -> float:
    if len_a <= 0 or len_b <= 0:
        raise TargetFailure("selection", "Both texts must contain tokens for Chi-squared comparison", operation="kilgariff_chi_squared")
    if top_n <= 0:
        raise TargetFailure("selection", "top_n must be > 0", operation="kilgariff_chi_squared")

    joint = count_a + count_b
    vocab = [word for word, _ in joint.most_common(top_n)]
    distance = 0.0
    eps = 1e-10
    for word in vocab:
        freq_a = count_a[word] / len_a
        freq_b = count_b[word] / len_b
        distance += ((freq_a - freq_b) ** 2) / (freq_a + freq_b + eps)
    return round(distance, 6)


def kilgariff_chi_squared(text_a: str, text_b: str, *, top_n: int = 100) -> float:
    """Symmetric Kilgariff Chi-squared distance over the joint top-N most frequent words."""
    tokens_a = tokenize_words(text_a)
    tokens_b = tokenize_words(text_b)
    return _chi_squared_from_counts(Counter(tokens_a), len(tokens_a), Counter(tokens_b), len(tokens_b), top_n=top_n)


def calculate_zeta_scores(
    texts_a: Sequence[str],
    texts_b: Sequence[str],
    *,
    min_freq: int = 2,
    top_n: int = 10,
) -> dict[str, Any]:
    """Compute Craig's Zeta contrastive lexical markers across two real author corpora."""
    if not texts_a or not texts_b:
        raise TargetFailure("selection", "Both author A and author B require at least one text sample", operation="calculate_zeta_scores")

    docs_a = [set(tokenize_words(t)) for t in texts_a if tokenize_words(t)]
    docs_b = [set(tokenize_words(t)) for t in texts_b if tokenize_words(t)]
    if not docs_a or not docs_b:
        raise TargetFailure("selection", "Author corpora contain no valid tokens", operation="calculate_zeta_scores")

    vocab = set().union(*docs_a, *docs_b)
    scores: dict[str, float] = {}
    for word in vocab:
        count_a = sum(1 for d in docs_a if word in d)
        count_b = sum(1 for d in docs_b if word in d)
        if count_a + count_b < min_freq:
            continue
        zeta = (count_a / len(docs_a)) - (count_b / len(docs_b))
        if abs(zeta) > 0.0:
            scores[word] = round(zeta, 6)

    ranked = sorted(scores.items(), key=lambda kv: (-abs(kv[1]), kv[0]))
    preferred_a = [{"word": w, "zeta": z} for w, z in ranked if z > 0][:top_n]
    preferred_b = [{"word": w, "zeta": z} for w, z in ranked if z < 0][:top_n]
    return {
        "docs_a_count": len(docs_a),
        "docs_b_count": len(docs_b),
        "vocab_evaluated": len(scores),
        "preferred_a": preferred_a,
        "preferred_b": preferred_b,
    }


def compare_authors(
    target_text: str | TextDocument,
    candidates: Mapping[str, str | Sequence[str]] | Mapping[str, CorpusProfile],
    *,
    top_n: int = 100,
    source_label: str = "inline:target",
) -> dict[str, Any]:
    """Rank candidate authors against target text using Chi-squared, fingerprint cosine & Zeta."""
    doc = TextDocument.coerce(target_text, operation="compare_authors")
    profiles = (
        dict(candidates)  # type: ignore[arg-type]
        if candidates and all(isinstance(v, CorpusProfile) for v in candidates.values())
        else build_corpus_profiles(candidates, operation="compare_authors")  # type: ignore[arg-type]
    )
    if not profiles:
        raise TargetFailure("selection", "At least one candidate author corpus is required", operation="compare_authors")

    target_fp = extract_fingerprint_metrics(doc, author_id="unknown")
    rankings: list[dict[str, Any]] = []

    for author, prof in sorted(profiles.items()):
        chi_sq = _chi_squared_from_counts(doc.token_counts, len(doc.tokens), prof.token_counts, prof.token_count, top_n=top_n)
        cand_fp = extract_fingerprint_metrics(prof.document, author_id=author)
        fp_sim = cosine_similarity(target_fp["feature_vector"], cand_fp["feature_vector"])
        combined_score = round((fp_sim * 0.5) + (0.5 / (1.0 + chi_sq)), 6)
        rankings.append({
            "author": author,
            "chi_squared_distance": chi_sq,
            "fingerprint_similarity": round(fp_sim, 6),
            "combined_score": combined_score,
            "candidate_tokens": cand_fp["token_count"],
        })

    rankings.sort(key=lambda item: (-item["combined_score"], item["chi_squared_distance"], item["author"]))
    top_author = rankings[0]["author"]
    margin = round(rankings[0]["combined_score"] - rankings[1]["combined_score"], 6) if len(rankings) > 1 else rankings[0]["combined_score"]

    zeta_contrast: dict[str, Any] | None = None
    if len(rankings) >= 2:
        a1, a2 = rankings[0]["author"], rankings[1]["author"]
        zeta_contrast = {
            "author_a": a1,
            "author_b": a2,
            **calculate_zeta_scores(profiles[a1].samples, profiles[a2].samples, min_freq=1, top_n=8),
        }

    limitations = ["Probabilistic ranking only; authorship attribution requires calibrated reference corpora."]
    if target_fp["token_count"] < 150:
        limitations.append("Target sample has <150 tokens; Chi-squared MFW variance may be elevated.")

    data = {
        "top_candidate": top_author,
        "confidence_margin": margin,
        "rankings": rankings,
        "zeta_contrast": zeta_contrast,
    }
    return seal_text_envelope(
        doc,
        source_label=source_label,
        detected_kind="author_comparison",
        facet_name="stylometry",
        facet_data=data,
        scope="stylometry",
        item_count=len(rankings),
        signatures=[make_signature("attribution", "compare_authors", {"top_candidate": top_author, "margin": margin})],
        limitations=limitations,
    )


def analyze_rolling_delta(
    target_text: str | TextDocument,
    candidates: Mapping[str, str | Sequence[str]] | Mapping[str, CorpusProfile],
    *,
    window_size: int = 80,
    step: int = 40,
    top_n: int = 100,
    budgets: Budgets | None = None,
    source_label: str = "inline:target",
) -> dict[str, Any]:
    """Sliding-window Rolling Delta tracking mid-document authorship shifts and volatility."""
    b = budgets or Budgets()
    if window_size <= 0 or step <= 0:
        raise TargetFailure("selection", "window_size and step must be > 0", operation="analyze_rolling_delta")

    doc = TextDocument.coerce(target_text, operation="analyze_rolling_delta")
    if not doc.tokens:
        raise TargetFailure("selection", "Target text contains no tokens", operation="analyze_rolling_delta")

    profiles = (
        dict(candidates)  # type: ignore[arg-type]
        if candidates and all(isinstance(v, CorpusProfile) for v in candidates.values())
        else build_corpus_profiles(candidates, operation="analyze_rolling_delta")  # type: ignore[arg-type]
    )

    tokens = doc.tokens
    windows: list[tuple[int, tuple[str, ...]]] = []
    truncated = False
    omitted = 0
    if len(tokens) <= window_size:
        windows.append((0, tokens))
    else:
        idx = 0
        while idx + window_size <= len(tokens):
            if len(windows) >= b.max_windows:
                truncated = True
                omitted += 1
            else:
                windows.append((idx, tokens[idx : idx + window_size]))
            idx += step

    series: dict[str, list[float]] = {author: [] for author in profiles}
    window_starts: list[int] = []
    winners: list[str] = []
    best_dists: list[float] = []

    for start_idx, win_tokens in windows:
        window_starts.append(start_idx)
        win_counts = Counter(win_tokens)
        win_len = len(win_tokens)
        best_author = ""
        best_dist = float("inf")
        for author, prof in profiles.items():
            dist = _chi_squared_from_counts(win_counts, win_len, prof.token_counts, prof.token_count, top_n=top_n)
            series[author].append(dist)
            if dist < best_dist:
                best_dist = dist
                best_author = author
        winners.append(best_author)
        best_dists.append(best_dist)

    volatility = {
        author: round(statistics.pstdev(dists), 6) if len(dists) > 1 else 0.0
        for author, dists in series.items()
    }
    shifts: list[dict[str, Any]] = []
    for i in range(1, len(winners)):
        prev_d, cur_d = best_dists[i - 1], best_dists[i]
        author_changed = winners[i] != winners[i - 1]
        dist_spike = (prev_d > 0 and cur_d >= prev_d * 5.0 and (cur_d - prev_d) >= 0.5) or (
            cur_d > 0 and prev_d >= cur_d * 5.0 and (prev_d - cur_d) >= 0.5
        )
        if author_changed or dist_spike:
            reason = "author_switch_and_distance_spike" if (author_changed and dist_spike) else (
                "author_switch" if author_changed else "distance_spike"
            )
            shifts.append({
                "window_start": window_starts[i],
                "from_author": winners[i - 1],
                "to_author": winners[i],
                "prev_best_distance": round(prev_d, 6),
                "curr_best_distance": round(cur_d, 6),
                "reason": reason,
            })

    cov = CoverageDeclaration(
        scope="stylometry",
        status="partial" if truncated else "complete",
        truncated=truncated,
        omitted_count=omitted,
    )
    limitations: list[str] = []
    if len(tokens) <= window_size:
        limitations.append(f"Document shorter than window_size={window_size}; collapsed into 1 window.")

    data = {
        "window_size": window_size,
        "step": step,
        "window_count": len(window_starts),
        "windows": window_starts,
        "window_winners": winners,
        "series": series,
        "volatility": volatility,
        "shift_events": shifts,
        "shift_detected": len(shifts) > 0,
    }
    return seal_text_envelope(
        doc,
        source_label=source_label,
        detected_kind="rolling_delta",
        facet_name="stylometry",
        facet_data=data,
        scope="stylometry",
        item_count=len(window_starts),
        coverage=cov,
        signatures=[make_signature("stylometry", "rolling_delta", {"window_count": len(window_starts), "shifts": len(shifts)})],
        limitations=limitations,
    )


def _normalized_mfw_distance(vocab_a: Counter[str], vocab_b: Counter[str], mfws: list[str]) -> float:
    total_a = sum(vocab_a.values()) or 1
    total_b = sum(vocab_b.values()) or 1
    sq_sum = 0.0
    for word in mfws:
        fa = vocab_a.get(word, 0) / total_a
        fb = vocab_b.get(word, 0) / total_b
        sq_sum += (fa - fb) ** 2
    return math.sqrt(sq_sum)


def verify_impostors(
    target_text: str | TextDocument,
    suspect_author_id: str,
    suspect_texts: Sequence[str],
    impostor_corpora: Mapping[str, str | Sequence[str]] | Mapping[str, CorpusProfile],
    *,
    iterations: int = 100,
    mfw_size: int = 50,
    seed: int = 42,
    source_label: str = "inline:target",
) -> dict[str, Any]:
    """Deterministic seeded Impostors Method verification against real suspect & impostor corpora."""
    if not suspect_texts:
        raise TargetFailure("selection", f"Suspect author {suspect_author_id!r} requires non-empty text samples", operation="verify_impostors")
    if iterations <= 0 or mfw_size <= 0:
        raise TargetFailure("selection", "iterations and mfw_size must be > 0", operation="verify_impostors")

    doc = TextDocument.coerce(target_text, operation="verify_impostors")
    if not doc.tokens:
        raise TargetFailure("selection", "Target text contains no tokens", operation="verify_impostors")

    suspect_doc = TextDocument.from_text("\n\n".join(str(t) for t in suspect_texts), operation="verify_impostors")
    if not suspect_doc.token_counts:
        raise TargetFailure("selection", f"Suspect corpus {suspect_author_id!r} has no tokens", operation="verify_impostors")

    imp_profiles = (
        dict(impostor_corpora)  # type: ignore[arg-type]
        if impostor_corpora and all(isinstance(v, CorpusProfile) for v in impostor_corpora.values())
        else build_corpus_profiles(impostor_corpora, operation="verify_impostors")  # type: ignore[arg-type]
    )
    impostor_vocabs = {
        imp_id: prof.token_counts
        for imp_id, prof in sorted(imp_profiles.items())
        if imp_id != suspect_author_id and prof.token_counts
    }
    if not impostor_vocabs:
        raise TargetFailure("selection", "No valid impostor vocabularies remain after excluding suspect", operation="verify_impostors")

    combined_freq = Counter(doc.token_counts) + Counter(suspect_doc.token_counts)
    for vc in impostor_vocabs.values():
        combined_freq += vc
    all_words = sorted(w for w, _ in combined_freq.most_common(max(mfw_size * 4, len(combined_freq))))
    sample_k = min(mfw_size, len(all_words))

    rng = random.Random(seed)
    suspect_wins = 0
    for _ in range(iterations):
        selected = rng.sample(all_words, sample_k)
        s_dist = _normalized_mfw_distance(doc.token_counts, suspect_doc.token_counts, selected)
        imp_dists = [_normalized_mfw_distance(doc.token_counts, vc, selected) for vc in impostor_vocabs.values()]
        if s_dist < min(imp_dists):
            suspect_wins += 1

    confidence = round(suspect_wins / iterations, 6)
    verified = confidence >= 0.5
    data = {
        "suspect_author_id": suspect_author_id,
        "verified": verified,
        "confidence": confidence,
        "suspect_wins": suspect_wins,
        "iterations": iterations,
        "mfw_size_used": sample_k,
        "impostor_pool_size": len(impostor_vocabs),
        "seed": seed,
    }
    return seal_text_envelope(
        doc,
        source_label=source_label,
        detected_kind="impostors_verification",
        facet_name="stylometry",
        facet_data=data,
        scope="stylometry",
        item_count=iterations,
        signatures=[make_signature("verification", "impostors_method", {"suspect": suspect_author_id, "confidence": confidence, "verified": verified})],
        limitations=["Impostors score reflects bootstrap win-rate over supplied corpus only."],
    )
