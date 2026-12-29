"""Synthetic generic-label fixture generator for Synthadoc #1 claim-citation faithfulness audit."""

from __future__ import annotations

from typing import Any

from _compose import claim_citation_audit as cca

AS_OF_UTC = "2026-12-29T12:00:00Z"
T_REC = "2026-12-29T11:30:00Z"

SRC_LINES: tuple[str, ...] = (
    "Header line for Subject-1 documentation.",
    "The gateway validates bounded tokens and only accepts digests v2.1.0 for Subject-1.",
    'Batch 42 completed on 2026-12-01 under /var/data/batch with label "alpha".',
    "Audit records remain offline and are available at https://docs.example.invalid/spec.",
)
CLAIM_1 = "The gateway validates bounded tokens and only accepts digests v2.1.0 for Subject-1."
CLAIM_2 = 'Batch 42 completed on 2026-12-01 under /var/data/batch with label "alpha".'
PAGE_DIG = cca.compute_text_digest("Page-1 canonical body for Subject-1")
SRC_DIG = cca.compute_source_digest(SRC_LINES)


def _corpus(run_id: str, *, expected_claim_count: int = 2) -> dict[str, Any]:
    return cca.build_corpus_inventory(
        corpus_id="corp-a1",
        run_id=run_id,
        recorded_at_utc=T_REC,
        pages=[
            {
                "page_id": "page-1",
                "page_digest": PAGE_DIG,
                "expected_claim_count": expected_claim_count,
            }
        ],
        sources=[
            {
                "source_id": "src-1",
                "file_path": "docs/spec.txt",
                "source_digest": SRC_DIG,
                "lines": list(SRC_LINES),
            }
        ],
    )


def _claim(
    claim_id: str,
    run_id: str,
    claim_text: str,
    line_start: int = 2,
    line_end: int = 2,
    *,
    citations: list[dict[str, Any]] | None = None,
    expected_citation_count: int = 1,
    author_id: str = "author-1",
    auditor_id: str = "auditor-2",
    extra_context: dict[str, Any] | None = None,
    cited_lines_override: list[str] | None = None,
    declared_verdict_label: str | None = None,
    cache_entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cits = (
        citations
        if citations is not None
        else [
            {
                "citation_id": f"cit-{claim_id}",
                "source_id": "src-1",
                "file_path": "docs/spec.txt",
                "line_start": line_start,
                "line_end": line_end,
            }
        ]
    )
    clines = (
        cited_lines_override
        if cited_lines_override is not None
        else (list(SRC_LINES[line_start - 1 : line_end]) if (1 <= line_start <= line_end <= len(SRC_LINES)) else [])
    )
    env = cca.build_auditor_envelope(
        claim_id=claim_id,
        auditor_id=auditor_id,
        author_id=author_id,
        claim_text=claim_text,
        cited_lines=clines,
        extra_context=extra_context,
    )
    return cca.build_claim_record(
        claim_id=claim_id,
        run_id=run_id,
        page_id="page-1",
        claim_text=claim_text,
        expected_citation_count=expected_citation_count,
        citations=cits,
        author_id=author_id,
        recorded_at_utc=T_REC,
        declared_verdict_label=declared_verdict_label,
        auditor_envelope=env,
        cache_entry=cache_entry,
    )


def make_claim_citation_audit_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial drift, unknown, and blocked verdicts."""
    rid_a = "run-a-complete-faithful"
    rid_b = "run-b-complete-force-reaudit"
    rid_c = "run-c-partial-drift-qualifier"
    rid_d = "run-d-partial-drift-payload-version"
    rid_e = "run-e-unknown-inventory-mismatch"
    rid_f = "run-f-unknown-stale-cache"
    rid_g = "run-g-blocked-unsupported-and-broken"
    rid_h = "run-h-blocked-uncited-and-nonblind"

    cache_force = cca.build_cache_entry(
        claim_id="b-cl-1",
        page_digest=cca.compute_text_digest("older-page-body"),
        source_digest=SRC_DIG,
        line_start=2,
        line_end=2,
        cached_verdict="drift",
        recorded_at_utc=T_REC,
        force_reaudit=True,
    )
    cache_stale = cca.build_cache_entry(
        claim_id="f-cl-1",
        page_digest=PAGE_DIG,
        source_digest=cca.compute_text_digest("older-source-body"),
        line_start=2,
        line_end=2,
        cached_verdict="supported",
        recorded_at_utc=T_REC,
        force_reaudit=False,
    )

    return {
        "schema": "portal_core.claim_citation_audit_manifest/1",
        "case_id": "Case-ClaimCitationAudit-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Synthadoc #1 claim-citation faithfulness audit across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": rid_a,
                "surface": "portal_hub",
                "corpus_inventory": _corpus(rid_a),
                "claims": [
                    _claim("a-cl-1", rid_a, CLAIM_1, 2, 2),
                    _claim("a-cl-2", rid_a, CLAIM_2, 3, 3),
                ],
                "declared_total_pages": 1,
            },
            {
                "run_id": rid_b,
                "surface": "model_gateway",
                "corpus_inventory": _corpus(rid_b),
                "claims": [
                    _claim("b-cl-1", rid_b, CLAIM_1, 2, 2, cache_entry=cache_force),
                    _claim("b-cl-2", rid_b, CLAIM_2, 3, 3),
                ],
                "declared_total_pages": 1,
            },
            {
                "run_id": rid_c,
                "surface": "portal_hub",
                "corpus_inventory": _corpus(rid_c),
                "claims": [
                    _claim(
                        "c-cl-1",
                        rid_c,
                        "The gateway guarantees all bounded tokens and accepts digests v2.1.0 for Subject-1.",
                        2,
                        2,
                    ),
                    _claim("c-cl-2", rid_c, CLAIM_2, 3, 3),
                ],
                "declared_total_pages": 1,
            },
            {
                "run_id": rid_d,
                "surface": "model_gateway",
                "corpus_inventory": _corpus(rid_d),
                "claims": [
                    _claim(
                        "d-cl-1",
                        rid_d,
                        "The gateway validates bounded tokens and only accepts digests v2.2.0 for Subject-1.",
                        2,
                        2,
                    ),
                    _claim("d-cl-2", rid_d, CLAIM_2, 3, 3),
                ],
                "declared_total_pages": 1,
            },
            {
                "run_id": rid_e,
                "surface": "portal_hub",
                "corpus_inventory": _corpus(rid_e, expected_claim_count=2),
                "claims": [
                    _claim("e-cl-1", rid_e, CLAIM_1, 2, 2),
                ],
                "declared_total_pages": 1,
            },
            {
                "run_id": rid_f,
                "surface": "policy_compile",
                "corpus_inventory": _corpus(rid_f),
                "claims": [
                    _claim("f-cl-1", rid_f, CLAIM_1, 2, 2, cache_entry=cache_stale),
                    _claim("f-cl-2", rid_f, CLAIM_2, 3, 3),
                ],
                "declared_total_pages": 1,
            },
            {
                "run_id": rid_g,
                "surface": "portal_hub",
                "corpus_inventory": _corpus(rid_g),
                "claims": [
                    _claim(
                        "g-cl-1",
                        rid_g,
                        "The gateway fails to validate bounded tokens and only accepts digests v2.1.0 for Subject-1.",
                        2,
                        2,
                    ),
                    _claim("g-cl-2", rid_g, CLAIM_2, 3, 99),
                ],
                "declared_total_pages": 1,
            },
            {
                "run_id": rid_h,
                "surface": "policy_compile",
                "corpus_inventory": _corpus(rid_h),
                "claims": [
                    _claim(
                        "h-cl-1",
                        rid_h,
                        CLAIM_1,
                        citations=[],
                        expected_citation_count=1,
                        cited_lines_override=[],
                        declared_verdict_label="supported",
                    ),
                    _claim(
                        "h-cl-2",
                        rid_h,
                        CLAIM_2,
                        3,
                        3,
                        extra_context={"original_question": "Does this pass audit?"},
                    ),
                ],
                "declared_total_pages": 1,
            },
        ],
    }
