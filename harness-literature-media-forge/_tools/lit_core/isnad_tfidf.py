"""Pure-stdlib TF-IDF cosine similarity for cross-brain knowledge distillation."""

from __future__ import annotations

import math
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure

_TOKEN_RE = re.compile(r"[a-z0-9_]{3,}")
_STOPWORDS = frozenset({"the", "and", "for", "with", "that", "this", "from", "into", "are", "was", "not", "use"})


def _tokenize(text: str) -> list[str]:
    return [tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _STOPWORDS]


def compute_isnad_tfidf_links(
    documents: list[dict[str, str]],
    *,
    similarity_threshold: float = 0.15,
    budgets: Budgets | None = None,
    source_label: str = "lit:tfidf",
) -> dict[str, Any]:
    """Compute TF-IDF top terms and pairwise cosine links across distilled knowledge items."""
    b = budgets or Budgets()
    if len(documents) < 1:
        raise TargetFailure("selection", "At least one document is required for TF-IDF analysis", operation="compute_isnad_tfidf_links")

    n_docs = len(documents)
    tokenized: list[tuple[str, list[str]]] = []
    df: dict[str, int] = {}
    for doc in documents:
        if not isinstance(doc, dict) or not doc.get("id") or not isinstance(doc.get("text"), str):
            raise TargetFailure("malformed", "Each document requires 'id' and string 'text'", operation="compute_isnad_tfidf_links")
        did = str(doc["id"])
        toks = _tokenize(doc["text"])
        tokenized.append((did, toks))
        for term in set(toks):
            df[term] = df.get(term, 0) + 1

    idf = {term: math.log((1.0 + n_docs) / (1.0 + freq)) + 1.0 for term, freq in df.items()}
    vectors: dict[str, dict[str, float]] = {}
    top_terms_by_doc: dict[str, list[str]] = {}
    for did, toks in tokenized:
        if not toks:
            vectors[did] = {}
            top_terms_by_doc[did] = []
            continue
        tf: dict[str, int] = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        vec = {t: (cnt / len(toks)) * idf[t] for t, cnt in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        normed = {t: v / norm for t, v in vec.items()}
        vectors[did] = normed
        top_terms_by_doc[did] = [t for t, _ in sorted(normed.items(), key=lambda kv: (-kv[1], kv[0]))[: b.top_terms]]

    links: list[dict[str, Any]] = []
    ids = [did for did, _ in tokenized]
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, c = ids[i], ids[j]
            va, vc = vectors[a], vectors[c]
            shared = set(va) & set(vc)
            cos = round(sum(va[k] * vc[k] for k in shared), 4)
            if cos >= similarity_threshold:
                links.append({"source": a, "target": c, "cosine": cos})

    data = {
        "document_count": n_docs,
        "link_count": len(links),
        "top_terms": top_terms_by_doc,
        "links": links,
    }
    sigs = [make_signature("isnad_tfidf", f"docs={n_docs},links={len(links)}")]
    return make_envelope(
        target_path=source_label,
        detected_kind="isnad_tfidf_graph",
        facets={"isnad_tfidf": make_facet("isnad_tfidf", data, coverage=CoverageDeclaration.complete("isnad_tfidf"), item_count=n_docs)},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{n_docs}:{len(links)}"),
    )
