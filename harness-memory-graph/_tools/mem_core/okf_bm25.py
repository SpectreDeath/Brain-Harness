"""Git-native OKF BM25 pre-edit knowledge scoping & RRF hybrid fusion."""

from __future__ import annotations

from collections import Counter
import json
import math
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

_TOKEN_RX = re.compile(r"[a-z0-9_]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RX.findall(text.lower())


def rank_okf_bm25(
    documents: list[dict[str, Any]],
    *,
    query: str,
    k1: float = 1.5,
    b: float = 0.75,
    top_k: int = 10,
    source_label: str = "<okf_bm25>",
) -> dict[str, Any]:
    """Rank Git-native OKF knowledge documents using Okapi BM25."""
    if not documents:
        raise TargetFailure("selection", "documents list cannot be empty", operation="rank_okf_bm25", path=source_label)
    q_tokens = _tokenize(query)
    if not q_tokens:
        raise TargetFailure("selection", "query cannot be empty", operation="rank_okf_bm25", path=source_label)

    doc_tokens = [_tokenize(f"{d.get('title', '')} {d.get('text', '')}") for d in documents]
    n_docs = len(documents)
    avgdl = sum(len(t) for t in doc_tokens) / max(1, n_docs)

    df: Counter[str] = Counter()
    for toks in doc_tokens:
        for term in set(toks):
            df[term] += 1

    scored: list[dict[str, Any]] = []
    for idx, (doc, toks) in enumerate(zip(documents, doc_tokens)):
        tf_map = Counter(toks)
        dl = len(toks)
        score = 0.0
        for qt in q_tokens:
            if qt not in tf_map:
                continue
            tf = tf_map[qt]
            n_q = df[qt]
            idf = math.log(1.0 + (n_docs - n_q + 0.5) / (n_q + 0.5))
            denom = tf + k1 * (1.0 - b + b * (dl / max(1.0, avgdl)))
            score += idf * ((tf * (k1 + 1.0)) / max(1e-9, denom))
        scored.append({
            "doc_id": str(doc.get("doc_id") or f"doc-{idx + 1:03d}"),
            "title": str(doc.get("title") or ""),
            "bm25_score": round(score, 6),
        })

    scored.sort(key=lambda x: (-x["bm25_score"], x["doc_id"]))
    top = scored[:top_k]

    facets = {
        "okf_bm25": make_facet(
            "okf_bm25",
            {
                "query": query,
                "corpus_size": n_docs,
                "top_doc_id": top[0]["doc_id"] if top else None,
                "rankings": top,
            },
            coverage=CoverageDeclaration.complete("okf_bm25"),
            item_count=len(top),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="okf_bm25_ranking",
        facets=facets,
        signatures=[make_signature("okf_bm25", top[0]["doc_id"] if top else "none", {"corpus": n_docs})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps({"q": query, "top": top}, sort_keys=True)),
    )
