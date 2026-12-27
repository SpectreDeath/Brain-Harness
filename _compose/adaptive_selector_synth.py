"""Synthetic generic-label saved-HTML fixture generator for Pylibs #4 adaptive selector relocation."""

from __future__ import annotations

from typing import Any

from _compose import adaptive_selector as asel

AS_OF_UTC = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"

_EXACT_HTML = (
    "<html><body><main>"
    "<h1>Subject-1 Report</h1>"
    '<article id="clause-alpha" class="clause" data-slot="alpha">Clause alpha verbatim value.</article>'
    "<footer>Case-A Footer</footer>"
    "</main></body></html>"
)
_RELOCATED_HTML = (
    "<html><body><main>"
    "<h1>Subject-1 Report</h1>"
    '<article id="clause-alpha-v2" class="clause card" data-slot="alpha">Clause alpha verbatim value.</article>'
    '<aside><p class="note">Unrelated sidebar text about shipping schedules.</p></aside>'
    "<footer>Case-A Footer</footer>"
    "</main></body></html>"
)
_NEAR_TIE_HTML = (
    "<html><body><main>"
    "<h1>Subject-1 Report</h1>"
    '<article class="clause" data-slot="alpha">Clause alpha verbatim value.</article>'
    '<article class="clause" data-slot="alpha">Clause alpha verbatim value.</article>'
    "<footer>Case-A Footer</footer>"
    "</main></body></html>"
)
_BELOW_FLOOR_HTML = "<html><body><div><p>Completely unrelated weather summary.</p></div></body></html>"
_HIDDEN_HTML = (
    "<html><body><main>"
    "<h1>Subject-1 Report</h1>"
    '<article class="clause" data-slot="alpha" style="display:none">Clause alpha verbatim value.</article>'
    "<footer>Case-A Footer</footer>"
    "</main></body></html>"
)


def _fp(*, fp_id: str, domain: str = "example.test") -> dict[str, Any]:
    return asel.build_fingerprint(
        fingerprint_id=fp_id,
        domain=domain,
        original_selector="#clause-alpha",
        tag="article",
        text="Clause alpha verbatim value.",
        attrs={"id": "clause-alpha", "class": "clause", "data-slot": "alpha"},
        parent_tag="main",
        sibling_tags=["h1", "footer"],
        path=["html", "body", "main", "article"],
        captured_at_utc=T1,
    )


def _doc(*, doc_id: str, html: str, domain: str = "example.test", label: str | None = None) -> dict[str, Any]:
    return asel.build_html_document(
        document_id=doc_id,
        domain=domain,
        html=html,
        captured_at_utc=T1,
        source_url_label=f"fixture://{doc_id}/saved.html",
        declared_label=label,
    )


def make_adaptive_selector_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering exact, relocated, near-tie, below-floor, hidden, and cross-domain cases."""
    fp_main = _fp(fp_id="fp-case-a")
    fp_other = _fp(fp_id="fp-case-f-other-domain", domain="other.test")
    pol = asel.validate_policy(None)

    return {
        "schema": "gov_core.adaptive_selector_manifest/1",
        "case_id": "Case-AdaptiveSelector-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label offline saved-HTML fixture for adaptive selector relocation (Pylibs #4).",
        "cases": [
            {
                "run_id": "run-a-exact-match-verified",
                "surface": "webxtract",
                "fingerprint": fp_main,
                "html_document": _doc(doc_id="doc-case-a", html=_EXACT_HTML),
                "policy": pol,
            },
            {
                "run_id": "run-b-relocated-flagged",
                "surface": "corpus_ingest",
                "fingerprint": fp_main,
                "html_document": _doc(doc_id="doc-case-b", html=_RELOCATED_HTML),
                "policy": pol,
            },
            {
                "run_id": "run-c-unknown-near-tie",
                "surface": "corpus_ingest",
                "fingerprint": fp_main,
                "html_document": _doc(doc_id="doc-case-c", html=_NEAR_TIE_HTML, label="verified"),
                "policy": pol,
            },
            {
                "run_id": "run-d-unknown-below-floor",
                "surface": "webxtract",
                "fingerprint": fp_main,
                "html_document": _doc(doc_id="doc-case-d", html=_BELOW_FLOOR_HTML),
                "policy": pol,
            },
            {
                "run_id": "run-e-blocked-hidden-text",
                "surface": "injection_shield",
                "fingerprint": fp_main,
                "html_document": _doc(doc_id="doc-case-e", html=_HIDDEN_HTML),
                "policy": pol,
            },
            {
                "run_id": "run-f-blocked-domain-mismatch",
                "surface": "webxtract",
                "fingerprint": fp_other,
                "html_document": _doc(doc_id="doc-case-f", html=_EXACT_HTML, domain="example.test"),
                "policy": pol,
            },
        ],
    }
