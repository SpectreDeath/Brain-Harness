"""Core unit tests and full negative-test matrix for Synthadoc #1 claim-citation faithfulness audit."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import claim_citation_audit as cca  # noqa: E402

AS_OF = "2026-12-29T12:00:00Z"
T_REC = "2026-12-29T11:30:00Z"
T_OLD = "2026-12-20T00:00:00Z"
T_FUT = "2026-12-30T00:00:00Z"

SRC_LINES = [
    "Header line for Subject-1 documentation.",
    "The gateway validates bounded tokens and only accepts digests v2.1.0 for Subject-1.",
    "Batch 42 completed on 2026-12-01 under /var/data/batch with label \"alpha\".",
    "Audit records remain offline and are available at https://docs.example.invalid/spec.",
]
CLAIM_1 = "The gateway validates bounded tokens and only accepts digests v2.1.0 for Subject-1."
CLAIM_2 = "Batch 42 completed on 2026-12-01 under /var/data/batch with label \"alpha\"."
PAGE_DIG = cca.compute_text_digest("Page-1 canonical body for Subject-1")
SRC_DIG = cca.compute_source_digest(SRC_LINES)


def _corpus(
    run_id: str = "run-cca1",
    *,
    pages: list[dict] | None = None,
    sources: list[dict] | None = None,
    recorded_at_utc: str = T_REC,
    corpus_id: str = "corp-a1",
) -> dict:
    return cca.build_corpus_inventory(
        corpus_id=corpus_id,
        run_id=run_id,
        recorded_at_utc=recorded_at_utc,
        pages=(
            [{"page_id": "page-1", "page_digest": PAGE_DIG, "expected_claim_count": 2}]
            if pages is None
            else pages
        ),
        sources=(
            [
                {
                    "source_id": "src-1",
                    "file_path": "docs/spec.txt",
                    "source_digest": SRC_DIG,
                    "lines": list(SRC_LINES),
                }
            ]
            if sources is None
            else sources
        ),
    )


def _claim(
    claim_id: str,
    claim_text: str,
    line_start: int = 2,
    line_end: int = 2,
    *,
    run_id: str = "run-cca1",
    page_id: str = "page-1",
    source_id: str | None = "src-1",
    file_path: str | None = "docs/spec.txt",
    citations: list[dict] | None = None,
    expected_citation_count: int = 1,
    author_id: str = "author-1",
    auditor_id: str = "auditor-2",
    extra_auditor_context: dict | None = None,
    include_auditor: bool = True,
    cited_lines_override: list[str] | None = None,
    recorded_at_utc: str = T_REC,
    declared_verdict_label: str | None = None,
    declared_payload_shapes: list[str] | None = None,
    cache_entry: dict | None = None,
    claim_digest: str | None = None,
) -> dict:
    cits: list[dict] | None
    if citations is not None:
        cits = citations
    else:
        cits = [
            {
                "citation_id": f"cit-{claim_id}",
                "source_id": source_id,
                "file_path": file_path,
                "line_start": line_start,
                "line_end": line_end,
            }
        ]
    env = None
    if include_auditor:
        clines = (
            cited_lines_override
            if cited_lines_override is not None
            else (SRC_LINES[line_start - 1 : line_end] if (1 <= line_start <= line_end <= len(SRC_LINES)) else [])
        )
        env = cca.build_auditor_envelope(
            claim_id=claim_id,
            auditor_id=auditor_id,
            author_id=author_id,
            claim_text=claim_text,
            cited_lines=clines,
            extra_context=extra_auditor_context,
        )
    return cca.build_claim_record(
        claim_id=claim_id,
        run_id=run_id,
        page_id=page_id,
        claim_text=claim_text,
        expected_citation_count=expected_citation_count,
        citations=cits,
        author_id=author_id,
        recorded_at_utc=recorded_at_utc,
        claim_digest=claim_digest,
        declared_verdict_label=declared_verdict_label,
        declared_payload_shapes=declared_payload_shapes,
        auditor_envelope=env,
        cache_entry=cache_entry,
    )


def _complete_bundle(run_id: str = "run-cca1", *, surface: str = "portal_hub") -> dict:
    return {
        "run_id": run_id,
        "surface": surface,
        "node_id": "repo-a1",
        "corpus_inventory": _corpus(run_id=run_id),
        "claims": [
            _claim("cl-1", CLAIM_1, 2, 2, run_id=run_id),
            _claim("cl-2", CLAIM_2, 3, 3, run_id=run_id),
        ],
        "declared_total_pages": 1,
        "as_of_utc": AS_OF,
    }


def test_benign_complete_shuffle_determinism_and_boundary_at_floor() -> None:
    b = _complete_bundle()
    rep = cca.evaluate_claim_citation_audit(**b)
    assert rep["verdict"] == "faithful_complete"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["promotion_eligible"] is True
    assert rep["absence_claimable"] is False
    assert rep["live_probe_executed"] is False
    assert rep["offline_records_only"] is True
    assert rep["denominator"]["supported_count"] == 2
    assert rep["denominator"]["drift_count"] == 0
    assert rep["denominator"]["unsupported_count"] == 0
    assert rep["denominator"]["broken_citation_count"] == 0
    assert rep["denominator"]["uncited_count"] == 0
    assert rep["page_audits"][0]["page_verdict"] == "faithful_complete"
    assert all(ca["verdict"] == "supported" and ca["absence_claimable"] is False for ca in rep["claim_audits"])

    # Shuffled input produces identical verdict and evaluation_seal.
    rng = random.Random(7)
    b_shuf = copy.deepcopy(b)
    rng.shuffle(b_shuf["claims"])
    rep_shuf = cca.evaluate_claim_citation_audit(**b_shuf)
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]
    assert rep_shuf["verdict"] == rep["verdict"]

    # Boundary-at-floor policy accepted.
    rep_floor = cca.evaluate_claim_citation_audit(
        **b,
        policy={"min_expected_claims_per_page": 1, "min_expected_citations_per_claim": 1, "min_overlap_bps": 10000},
    )
    assert rep_floor["verdict"] == "faithful_complete"

    # Boundary force re-audit after page digest change still completes honestly.
    b_re = _complete_bundle()
    old_cache = cca.build_cache_entry(
        claim_id="cl-1",
        page_digest=cca.compute_text_digest("older-page"),
        source_digest=SRC_DIG,
        line_start=2,
        line_end=2,
        cached_verdict="drift",
        recorded_at_utc=T_REC,
        force_reaudit=True,
    )
    b_re["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, cache_entry=old_cache)
    rep_re = cca.evaluate_claim_citation_audit(**b_re)
    assert rep_re["verdict"] == "faithful_complete"
    assert rep_re["denominator"]["force_reaudit_count"] == 1
    assert rep_re["denominator"]["stale_cache_count"] == 0


def test_missing_empty_null_and_type_coercion_matrix() -> None:
    rep_empty = cca.evaluate_claim_citation_audit()
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["claim_blocked"] is True
    assert rep_empty["absence_claimable"] is False

    b = _complete_bundle()
    assert cca.evaluate_claim_citation_audit(**dict(b, claims=None))["verdict"] == "unknown_incomplete"
    assert cca.evaluate_claim_citation_audit(**dict(b, corpus_inventory=None, claims=None, declared_total_pages=None))["verdict"] == "unknown_incomplete"
    rep_nc = cca.evaluate_claim_citation_audit(**dict(b, corpus_inventory=None))
    assert rep_nc["verdict"] == "blocked_citation_violation"
    assert "ghost_page_id_refused" in rep_nc["refusals"]

    bad_policies = [
        {"unknown_trust_flag": True},
        {"skip_audit": True},
        {"allow_same_identity_auditor": True},
        {"allow_non_blind_auditor": True},
        {"allow_stale_cache_reuse": True},
        {"allow_uncited_supported": True},
        {"allow_broken_citation_drop": True},
        {"allow_drift_as_supported": True},
        {"allow_empty_inventory": True},
        {"allow_weakened_inventory": True},
        {"allow_trust_supplied_counts": True},
        {"allow_skip_seal_verification": True},
        {"allow_narrow_payload_shapes": True},
        {"allow_live_surface_probe": True},
        {"allow_stale_cache_reuse": "false"},  # truthy string trap
        {"max_pages": None},
        {"max_pages": True},  # bool as int
        {"max_pages": 4.5},
        {"max_pages": float("nan")},
        {"max_pages": float("inf")},
        {"max_pages": 0},
        {"max_pages": -1},
        {"max_pages": 10**400},
        {"min_overlap_bps": 100},
        {"min_expected_claims_per_page": 0},
        {"min_expected_citations_per_claim": 0},
    ]
    for pol in bad_policies:
        with pytest.raises(cca.ClaimCitationAuditFailure):
            cca.validate_policy(pol)

    assert cca.validate_policy(None) == cca.DEFAULT_POLICY

    with pytest.raises(cca.ClaimCitationAuditFailure, match="duplicate_json_key"):
        cca.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(cca.ClaimCitationAuditFailure, match="non_finite_constant"):
        cca.strict_loads('{"a": NaN}')
    with pytest.raises(cca.ClaimCitationAuditFailure, match="non_finite_constant"):
        cca.strict_loads('{"a": Infinity}')

    with pytest.raises(cca.ClaimCitationAuditFailure):
        cca.evaluate_claim_citation_audit(**dict(b, as_of_utc=12345))
    with pytest.raises(cca.ClaimCitationAuditFailure):
        cca.evaluate_claim_citation_audit(**dict(b, run_id="bad id spaces"))
    with pytest.raises(cca.ClaimCitationAuditFailure):
        cca.build_cache_entry(
            claim_id="cl-1",
            page_digest=PAGE_DIG,
            source_digest=SRC_DIG,
            line_start=math.nan,  # type: ignore[arg-type]
            line_end=2,
            cached_verdict="supported",
            recorded_at_utc=T_REC,
        )


def test_faithfulness_verdicts_auditor_independence_and_cache_honesty() -> None:
    # 1. Drift: qualifier shift ("only" dropped, "all" added) & synonym widening ("guarantees").
    b_drf = _complete_bundle()
    b_drf["claims"][0] = _claim(
        "cl-1",
        "The gateway guarantees all bounded tokens and accepts digests v2.1.0 for Subject-1.",
        2,
        2,
    )
    rep_drf = cca.evaluate_claim_citation_audit(**b_drf)
    assert rep_drf["verdict"] == "partial_drift"
    assert rep_drf["promotion_eligible"] is False
    assert rep_drf["denominator"]["drift_count"] == 1
    assert rep_drf["page_audits"][0]["page_verdict"] == "partial_drift"

    # 2. Unsupported: negation flip ("fail to" / "refrain from" / curly apostrophe "doesn't").
    for tag, txt in (
        ("fail_to", "The gateway fails to validate bounded tokens and only accepts digests v2.1.0 for Subject-1."),
        ("refrain_from", "The gateway refrains from accepting digests v2.1.0 for Subject-1."),
        ("curly_neg", "The gateway doesn\u2019t validate bounded tokens and only accepts digests v2.1.0 for Subject-1."),
    ):
        b_neg = _complete_bundle()
        b_neg["claims"][0] = _claim("cl-1", txt, 2, 2)
        rep_neg = cca.evaluate_claim_citation_audit(**b_neg)
        assert rep_neg["verdict"] == "blocked_citation_violation", tag
        assert rep_neg["denominator"]["unsupported_count"] == 1, tag

    # 3. Broken citation: out-of-range lines, file path mismatch, missing source, source digest mismatch.
    b_oor = _complete_bundle()
    b_oor["claims"][0] = _claim("cl-1", CLAIM_1, 2, 99)
    assert cca.evaluate_claim_citation_audit(**b_oor)["denominator"]["broken_citation_count"] == 1

    b_path = _complete_bundle()
    b_path["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, file_path="docs/wrong.txt")
    assert cca.evaluate_claim_citation_audit(**b_path)["denominator"]["broken_citation_count"] == 1

    b_sdig = _complete_bundle()
    b_sdig["corpus_inventory"] = _corpus(
        sources=[{"source_id": "src-1", "file_path": "docs/spec.txt", "source_digest": "sha256:" + "0" * 64, "lines": list(SRC_LINES)}]
    )
    rep_sdig = cca.evaluate_claim_citation_audit(**b_sdig)
    assert rep_sdig["verdict"] == "blocked_citation_violation"
    assert "source_digest_mismatch_refused" in rep_sdig["refusals"]

    # 4. Uncited claim stays in denominator, never dropped or counted supported.
    b_unc = _complete_bundle()
    b_unc["claims"][0] = _claim("cl-1", CLAIM_1, citations=[], expected_citation_count=1, cited_lines_override=[])
    rep_unc = cca.evaluate_claim_citation_audit(**b_unc)
    assert rep_unc["verdict"] == "blocked_citation_violation"
    assert rep_unc["denominator"]["uncited_count"] == 1
    assert rep_unc["denominator"]["unique_claim_count"] == 2

    # 5. Same-identity auditor (incl. case/punct variant) never upgrades => blocked/unknown.
    b_same = _complete_bundle()
    b_same["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, author_id="Author-1", auditor_id="author_1")
    rep_same = cca.evaluate_claim_citation_audit(**b_same)
    assert rep_same["verdict"] == "blocked_citation_violation"
    assert "same_identity_auditor_refused" in rep_same["refusals"]
    assert rep_same["denominator"]["same_identity_auditor_count"] == 1
    assert rep_same["denominator"]["supported_count"] == 1

    # 6. Non-blind auditor envelope (original question/context present) => refused & unknown.
    b_nb = _complete_bundle()
    b_nb["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, extra_auditor_context={"original_question": "Is this safe?"})
    rep_nb = cca.evaluate_claim_citation_audit(**b_nb)
    assert rep_nb["verdict"] == "blocked_citation_violation"
    assert "auditor_not_blind_refused" in rep_nb["refusals"]
    assert rep_nb["denominator"]["non_blind_auditor_count"] == 1

    # 7. Cache invalidation when page digest, source digest, or line range changes.
    for tag, kw in (
        ("page_dig", {"page_digest": cca.compute_text_digest("changed-page")}),
        ("src_dig", {"source_digest": cca.compute_text_digest("changed-src")}),
        ("line_rng", {"line_start": 1, "line_end": 2}),
    ):
        b_ca = _complete_bundle()
        ce = cca.build_cache_entry(
            claim_id="cl-1",
            page_digest=kw.get("page_digest", PAGE_DIG),
            source_digest=kw.get("source_digest", SRC_DIG),
            line_start=kw.get("line_start", 2),
            line_end=kw.get("line_end", 2),
            cached_verdict="supported",
            recorded_at_utc=T_REC,
            force_reaudit=False,
        )
        b_ca["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, cache_entry=ce)
        rep_ca = cca.evaluate_claim_citation_audit(**b_ca)
        assert rep_ca["verdict"] == "unknown_incomplete", tag
        assert rep_ca["denominator"]["stale_cache_count"] == 1, tag
        assert rep_ca["promotion_eligible"] is False, tag

    # 8. Valid cache hit with disagreeing cached_verdict refused.
    b_cm = _complete_bundle()
    ce_bad = cca.build_cache_entry(
        claim_id="cl-1",
        page_digest=PAGE_DIG,
        source_digest=SRC_DIG,
        line_start=2,
        line_end=2,
        cached_verdict="unsupported",
        recorded_at_utc=T_REC,
    )
    b_cm["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, cache_entry=ce_bad)
    rep_cm = cca.evaluate_claim_citation_audit(**b_cm)
    assert rep_cm["verdict"] == "blocked_citation_violation"
    assert "cached_verdict_mismatch_refused" in rep_cm["refusals"]

    # 9. De-scoped live surface rejected.
    with pytest.raises(cca.ClaimCitationAuditFailure, match="unsupported_surface"):
        cca.evaluate_claim_citation_audit(**_complete_bundle(surface="live_llm_faithfulness_judge"))

    # 10. Identifier leak refused and redacted across report and KG triples.
    secret = "alice@corp-example.xyz"
    b_id = _complete_bundle()
    b_id["claims"][0] = _claim("cl-1", f"See {secret} in {CLAIM_1}", 2, 2)
    rep_id = cca.evaluate_claim_citation_audit(**b_id)
    assert "identifier_shaped_token_refused" in rep_id["refusals"]
    assert secret not in json.dumps(rep_id)
    assert secret not in json.dumps(cca.export_claim_citation_kg_triples(rep_id))


def test_inventory_completeness_probes_a_through_f() -> None:
    # (a) Expected vs observed claim count mismatch either direction; empty claims on page => unknown.
    b_under = _complete_bundle()
    b_under["claims"] = [b_under["claims"][0]]
    rep_under = cca.evaluate_claim_citation_audit(**b_under)
    assert rep_under["verdict"] == "unknown_incomplete"
    assert rep_under["page_audits"][0]["inventory_mismatch"] is True

    b_empty_pg = _complete_bundle()
    b_empty_pg["claims"] = []
    rep_ep = cca.evaluate_claim_citation_audit(**b_empty_pg)
    assert rep_ep["verdict"] == "unknown_incomplete"
    assert "empty_observed_claims_on_page" in rep_ep["reasons"]

    # Empty citation inventory claiming supported/faithful => blocked contradiction.
    b_unc_fav = _complete_bundle()
    b_unc_fav["claims"][0] = _claim(
        "cl-1", CLAIM_1, citations=[], expected_citation_count=1, declared_verdict_label="supported", cited_lines_override=[]
    )
    rep_uf = cca.evaluate_claim_citation_audit(**b_unc_fav)
    assert rep_uf["verdict"] == "blocked_citation_violation"
    assert "label_contradicts_shape_refused" in rep_uf["refusals"]

    # (b) Absent inventory with favourable verdict; label-only page / citation / source.
    rep_abs = cca.evaluate_claim_citation_audit(
        run_id="run-abs",
        surface="portal_hub",
        node_id="repo-a1",
        corpus_inventory=None,
        claims=None,
        declared_label="faithful",
        as_of_utc=AS_OF,
    )
    assert rep_abs["verdict"] == "blocked_citation_violation"
    assert "label_contradicts_shape_refused" in rep_abs["refusals"]

    b_lbl_pg = _complete_bundle()
    b_lbl_pg["corpus_inventory"] = _corpus(pages=[{"page_id": "page-1", "page_digest": None, "expected_claim_count": 2}])
    assert cca.evaluate_claim_citation_audit(**b_lbl_pg)["verdict"] == "unknown_incomplete"

    b_lbl_cit = _complete_bundle()
    b_lbl_cit["claims"][0] = _claim(
        "cl-1", CLAIM_1, citations=[{"citation_id": "c-lbl", "source_id": "src-1", "file_path": None, "line_start": None, "line_end": None}]
    )
    assert cca.evaluate_claim_citation_audit(**b_lbl_cit)["denominator"]["broken_citation_count"] == 1

    b_lbl_src = _complete_bundle()
    b_lbl_src["corpus_inventory"] = _corpus(sources=[{"source_id": "src-1", "file_path": "docs/spec.txt", "source_digest": None, "lines": None}])
    assert cca.evaluate_claim_citation_audit(**b_lbl_src)["denominator"]["broken_citation_count"] == 2

    # (c) Undeclared payload shapes (changed digits, date, URL, path, version, quoted value, entity label).
    payload_cases = [
        ("changed_version", "The gateway validates bounded tokens and only accepts digests v2.2.0 for Subject-1.", 2, "drift"),
        ("changed_digits", "Batch 43 completed on 2026-12-01 under /var/data/batch with label \"alpha\".", 3, "drift"),
        ("changed_date", "Batch 42 completed on 2026-12-02 under /var/data/batch with label \"alpha\".", 3, "drift"),
        ("changed_path", "Batch 42 completed on 2026-12-01 under /var/data/other with label \"alpha\".", 3, "drift"),
        ("changed_quote", "Batch 42 completed on 2026-12-01 under /var/data/batch with label \"beta\".", 3, "drift"),
        ("changed_entity", "The gateway validates bounded tokens and only accepts digests v2.1.0 for Subject-9.", 2, "drift"),
        ("absent_url", "The gateway validates bounded tokens at https://evil.example.invalid/x for Subject-1.", 2, "unsupported"),
        ("qualifier_only", "The gateway validates bounded tokens and accepts digests v2.1.0 for Subject-1.", 2, "drift"),
    ]
    for tag, txt, ln, exp_v in payload_cases:
        b_p = _complete_bundle()
        b_p["claims"][0] = _claim("cl-1", txt, ln, ln)
        rep_p = cca.evaluate_claim_citation_audit(**b_p)
        ca = next(c for c in rep_p["claim_audits"] if c["claim_id"] == "cl-1")
        assert ca["verdict"] == exp_v, f"{tag}: got {ca['verdict']} ({ca['faithfulness_findings']})"
        assert rep_p["verdict"] != "faithful_complete", tag

    # Punctuation-masked compound term mismatch.
    b_pm = _complete_bundle()
    b_pm["claims"][0] = _claim(
        "cl-1", "The gateway validates read-only tokens and only accepts digests v2.1.0 for Subject-1.", 2, 2
    )
    rep_pm = cca.evaluate_claim_citation_audit(**b_pm)
    assert rep_pm["verdict"] != "faithful_complete"

    # (d) Inventory weakening: dropping pages/expected claims vs reference_corpus; shrinking declared_payload_shapes.
    ref_corp = _corpus(
        pages=[
            {"page_id": "page-1", "page_digest": PAGE_DIG, "expected_claim_count": 3},
            {"page_id": "page-2", "page_digest": PAGE_DIG, "expected_claim_count": 1},
        ]
    )
    rep_wk = cca.evaluate_claim_citation_audit(**_complete_bundle(), reference_corpus=ref_corp)
    assert rep_wk["verdict"] == "blocked_citation_violation"
    assert "inventory_weakened_refused" in rep_wk["refusals"]

    b_ps = _complete_bundle()
    b_ps["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, declared_payload_shapes=["entity_label"])  # omits version!
    rep_ps = cca.evaluate_claim_citation_audit(**b_ps)
    assert rep_ps["verdict"] == "blocked_citation_violation"
    assert "inventory_weakened_refused" in rep_ps["refusals"]

    # (e) Duplicates and ghosts do not inflate coverage.
    b_dup = _complete_bundle()
    b_dup["claims"].append(_claim("cl-dup", "The gateway validates bounded tokens, and only accepts digests v2.1.0 for Subject-1!", 2, 2))
    rep_dup = cca.evaluate_claim_citation_audit(**b_dup)
    assert rep_dup["verdict"] == "blocked_citation_violation"
    assert "duplicate_semantic_claim_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["duplicate_claim_count"] == 1
    assert rep_dup["denominator"]["unique_claim_count"] == 2

    b_cdup = _complete_bundle()
    b_cdup["claims"][0] = _claim(
        "cl-1",
        CLAIM_1,
        citations=[
            {"citation_id": "c1", "source_id": "src-1", "file_path": "docs/spec.txt", "line_start": 2, "line_end": 2},
            {"citation_id": "c2", "source_id": "src-1", "file_path": "docs/spec.txt", "line_start": 2, "line_end": 2},
        ],
    )
    rep_cdup = cca.evaluate_claim_citation_audit(**b_cdup)
    assert rep_cdup["verdict"] == "blocked_citation_violation"
    assert "duplicate_semantic_citation_refused" in rep_cdup["refusals"]
    assert rep_cdup["denominator"]["duplicate_citation_count"] == 1

    b_gp = _complete_bundle()
    b_gp["claims"].append(_claim("cl-gh", CLAIM_1, 2, 2, page_id="ghost-page"))
    rep_gp = cca.evaluate_claim_citation_audit(**b_gp)
    assert "ghost_page_id_refused" in rep_gp["refusals"]
    assert rep_gp["denominator"]["ghost_page_ref_count"] == 1

    b_gs = _complete_bundle()
    b_gs["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, source_id="ghost-src")
    rep_gs = cca.evaluate_claim_citation_audit(**b_gs)
    assert "ghost_source_id_refused" in rep_gs["refusals"]
    assert rep_gs["denominator"]["ghost_source_ref_count"] == 1

    # (e) Subset of pages presented as whole corpus => refused.
    b_sub = _complete_bundle()
    b_sub["declared_total_pages"] = 2
    b_sub["declared_scope"] = "whole_corpus"
    rep_sub = cca.evaluate_claim_citation_audit(**b_sub)
    assert rep_sub["verdict"] == "blocked_citation_violation"
    assert "subset_presented_whole_refused" in rep_sub["refusals"]

    # (f) Legitimately empty corpus with declared_total_pages=0 and no faithful claim => unknown, NOT blocked.
    empty_corp = _corpus(run_id="run-empty", pages=[], sources=[])
    rep_legit = cca.evaluate_claim_citation_audit(
        run_id="run-empty",
        surface="portal_hub",
        node_id="repo-a1",
        corpus_inventory=empty_corp,
        claims=[],
        declared_total_pages=0,
        as_of_utc=AS_OF,
    )
    assert rep_legit["verdict"] == "unknown_incomplete"
    assert "legitimately_empty_inventory_unknown" in rep_legit["reasons"]
    assert rep_legit["refusals"] == []


def test_forgery_reseal_no_source_crosscheck_and_replay() -> None:
    b = _complete_bundle()
    rep = cca.evaluate_claim_citation_audit(**b)

    # Missing seal raises typed failure (never raw KeyError).
    noseal = copy.deepcopy(rep)
    del noseal["evaluation_seal"]
    with pytest.raises(cca.ClaimCitationAuditFailure):
        cca.export_claim_citation_kg_triples(noseal)

    # Post-seal edit rejected.
    tampered = copy.deepcopy(rep)
    tampered["denominator"]["supported_count"] = 99
    with pytest.raises(cca.ClaimCitationAuditFailure, match="forged_evaluation_seal"):
        cca.export_claim_citation_kg_triples(tampered)

    # Re-sealed empty claim_audits rejected across ALL no-source surfaces.
    ghost = copy.deepcopy(rep)
    ghost["claim_audits"] = []
    ghost["denominator"]["raw_claim_count"] = 0
    ghost["denominator"]["unique_claim_count"] = 0
    ghost["denominator"]["supported_count"] = 0
    ghost["evaluation_seal"] = cca.compute_evaluation_seal(ghost)
    for fn in (
        cca.verify_claim_citation_audit,
        cca.export_claim_citation_kg_triples,
        cca.project_to_portal_hub,
        cca.project_to_model_gateway,
        cca.project_to_policy_compile,
    ):
        with pytest.raises(cca.ClaimCitationAuditFailure, match="rederivation_mismatch"):
            fn(ghost)

    # Re-sealed verdict flip from partial_drift to faithful_complete rejected.
    b_d = _complete_bundle()
    b_d["claims"][0] = _claim("cl-1", "The gateway guarantees all bounded tokens and accepts digests v2.1.0 for Subject-1.", 2, 2)
    rep_d = cca.evaluate_claim_citation_audit(**b_d)
    flip = copy.deepcopy(rep_d)
    flip["verdict"] = "faithful_complete"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["promotion_eligible"] = True
    flip["evaluation_seal"] = cca.compute_evaluation_seal(flip)
    with pytest.raises(cca.ClaimCitationAuditFailure, match="rederivation_mismatch"):
        cca.export_claim_citation_kg_triples(flip)

    # Cross-surface / cross-run replay rejected.
    with pytest.raises(cca.ClaimCitationAuditFailure, match="replay_mismatch"):
        cca.verify_claim_citation_audit(rep, surface="model_gateway")
    with pytest.raises(cca.ClaimCitationAuditFailure, match="replay_mismatch"):
        cca.verify_claim_citation_audit(rep, run_id="other-run")

    # Claim digest tampering refused.
    b_cd = _complete_bundle()
    b_cd["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, claim_digest="sha256:" + "f" * 64)
    assert "claim_digest_mismatch_refused" in cca.evaluate_claim_citation_audit(**b_cd)["refusals"]

    # Stale and future timestamps.
    b_old = _complete_bundle()
    b_old["corpus_inventory"] = _corpus(recorded_at_utc=T_OLD)
    assert cca.evaluate_claim_citation_audit(**b_old)["verdict"] == "unknown_incomplete"

    b_fut = _complete_bundle()
    b_fut["claims"][0] = _claim("cl-1", CLAIM_1, 2, 2, recorded_at_utc=T_FUT)
    assert cca.evaluate_claim_citation_audit(**b_fut)["verdict"] == "blocked_citation_violation"

    # Benign no-source & source-rederived verification labels.
    assert cca.verify_claim_citation_audit(rep)["verification_mode"] == "unverifiable_no_source_records"
    assert cca.export_claim_citation_kg_triples(rep)["export_verification"] == "seal_and_shape_only_not_source_rederived"
    assert cca.project_to_model_gateway(rep)["source_binding_verified"] is False
    kg_src = cca.export_claim_citation_kg_triples(rep, verify_source=b)
    assert kg_src["export_verification"] == "source_rederived"
    assert kg_src["absence_claimable"] is False


def test_item0_degenerate_role_swap_scope_subject_and_minors() -> None:
    """Permanent negative tests + benign controls for Synthadoc #1 residuals & head-watch findings."""

    def _single(claim_text: str, source_line: str, **kw: object) -> dict:
        lines = [source_line]
        sdig = cca.compute_source_digest(lines)
        corp = _corpus(
            pages=[{"page_id": "page-1", "page_digest": PAGE_DIG, "expected_claim_count": 1}],
            sources=[{"source_id": "src-1", "file_path": "docs/spec.txt", "source_digest": sdig, "lines": lines}],
        )
        cl = _claim("cl-1", claim_text, 1, 1, cited_lines_override=[source_line], **kw)  # type: ignore[arg-type]
        return cca.evaluate_claim_citation_audit(
            run_id="run-cca1",
            surface="portal_hub",
            node_id="node-a",
            corpus_inventory=corp,
            claims=[cl],
            declared_total_pages=1,
            as_of_utc=AS_OF,
        )

    # 1. Degenerate / placeholder / vacuous claims must NEVER read supported or faithful_complete.
    for bad_claim, src_line in [
        ("TODO", "TODO note for Subject-1."),
        ("x", "x marks the record."),
        ("lorem ipsum", "lorem ipsum sample line."),
        ("lorem ipsum dolor sit amet", "lorem ipsum dolor sit amet"),
        ("only", "Subject-1 only reads local files."),
        ("the", "the gateway validates tokens."),
    ]:
        rep_bad = _single(bad_claim, src_line)
        assert rep_bad["claim_audits"][0]["verdict"] == "unknown", bad_claim
        assert rep_bad["verdict"] != "faithful_complete", bad_claim
        assert rep_bad["promotion_eligible"] is False, bad_claim

    # 1b. Benign: single real content word and honest claim still evaluate supported / faithful_complete.
    rep_word = _single("caching", "System enables caching.")
    assert rep_word["claim_audits"][0]["verdict"] == "supported"
    assert rep_word["verdict"] == "faithful_complete"
    assert rep_word["promotion_eligible"] is True

    # 2a. Role-swapped claim with identical token set => unsupported, never supported.
    rep_swap = _single("Subject-1 blocks Subject-2", "Subject-2 blocks Subject-1")
    assert rep_swap["claim_audits"][0]["verdict"] == "unsupported"
    assert "role_or_order_mismatch" in rep_swap["claim_audits"][0]["faithfulness_findings"]
    assert rep_swap["verdict"] == "blocked_citation_violation"
    assert rep_swap["promotion_eligible"] is False

    # 2b. `only`-scope moved => drift, never supported.
    for moved_claim in (
        "Only Subject-1 checks local files",
        "Subject-1 checks local files only",
    ):
        rep_only = _single(moved_claim, "Subject-1 checks only local files")
        assert rep_only["claim_audits"][0]["verdict"] == "drift", moved_claim
        assert "qualifier_scope_mismatch" in rep_only["claim_audits"][0]["faithfulness_findings"], moved_claim
        assert rep_only["verdict"] == "partial_drift", moved_claim
        assert rep_only["promotion_eligible"] is False, moved_claim

    # 2c. Benign: meaning-preserving reorder of independent clauses stays supported.
    rep_reord = _single(
        "Subject-1 caches state; Subject-2 validates input",
        "Subject-2 validates input; Subject-1 caches state",
    )
    assert rep_reord["claim_audits"][0]["verdict"] == "supported"
    assert rep_reord["verdict"] == "faithful_complete"
    assert rep_reord["promotion_eligible"] is True

    # 4a. Minor: no reference_corpus caveats author-declared expected_claim_count (never silently trusted).
    b_noref = _complete_bundle()
    rep_noref = cca.evaluate_claim_citation_audit(**b_noref)
    assert "unverified_declared_page_inventory:no_reference_corpus" in rep_noref["caveats"]
    assert any("reference_corpus" in lim for lim in rep_noref["limitations"])

    # 4b. Minor: claim dropping subject entity => drift (subject_omission), never supported.
    rep_subj = _single("checks local files", "Subject-1 checks local files")
    assert rep_subj["claim_audits"][0]["verdict"] == "drift"
    assert "subject_omission" in rep_subj["claim_audits"][0]["faithfulness_findings"]
    assert rep_subj["verdict"] == "partial_drift"
    assert rep_subj["promotion_eligible"] is False

    # 4c. Minor: subordinate negation & double negation stay fail-closed (never flip to clean).
    rep_sub = _single("Subject-1 checks records, not passwords", "Subject-1 checks records")
    assert rep_sub["claim_audits"][0]["verdict"] == "unsupported"
    assert rep_sub["promotion_eligible"] is False

    rep_dbl = _single("Subject-1 does not fail to check records", "Subject-1 checks records")
    assert rep_dbl["claim_audits"][0]["verdict"] == "unsupported"
    assert rep_dbl["promotion_eligible"] is False

