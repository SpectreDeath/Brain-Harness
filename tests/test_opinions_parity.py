"""Tests and cross-harness byte/behavior parity checks for Subjective Logic ``opinion/1``."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import _compose.opinions as compose_opinions  # noqa: E402
from _compose.opinions import (  # noqa: E402
    OPINION_SCHEMA,
    Opinion,
    averaging_fuse,
    conjoin,
    cumulative_fuse,
    discount,
    from_evidence,
    from_point_unknown_depth,
    gate_opinion,
    vacuous,
    vacuous_discount,
)

MIRROR_SPECS = [
    (REPO_ROOT / "harness-osint" / "_tools", "osint_core.opinions"),
    (REPO_ROOT / "harness-knowledge-graph" / "_tools", "kg_core.opinions"),
    (REPO_ROOT / "harness-ontology-spider" / "_tools", "ont_core.opinions"),
    (REPO_ROOT / "harness-portal-hub" / "_tools", "portal_core.opinions"),
]


def test_opinion_shims_reexport_canonical_compose() -> None:
    for tools_dir, mod_name in MIRROR_SPECS:
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        mod = importlib.import_module(mod_name)
        assert mod.OPINION_SCHEMA == OPINION_SCHEMA
        assert mod.Opinion is Opinion
        for sym in compose_opinions.__all__:
            assert getattr(mod, sym) is getattr(compose_opinions, sym), f"{mod_name}.{sym} diverged from _compose.opinions"


def test_evidence_amendment_vectors_weighted_and_unweighted() -> None:
    # From the ACH amendment: Subject-1 5/1, Subject-2 4/1, Subject-3 3/0, Subject-4 2/1
    # Weighted 2x mode (matching ach_matrix -2 disconfirmation): s = 2 * s_raw
    subj1_w = from_evidence(5, 2 * 1, a=0.5, W=2.0)
    assert subj1_w.b == pytest.approx(5 / 9, abs=1e-9)
    assert subj1_w.d == pytest.approx(2 / 9, abs=1e-9)
    assert subj1_w.u == pytest.approx(2 / 9, abs=1e-9)
    assert subj1_w.projected_p == pytest.approx(6 / 9, abs=1e-9)

    subj2_w = from_evidence(4, 2 * 1, a=0.5, W=2.0)
    assert subj2_w.b == pytest.approx(0.5, abs=1e-9)
    assert subj2_w.u == pytest.approx(0.25, abs=1e-9)

    subj3 = from_evidence(3, 0, a=0.5, W=2.0)
    assert subj3.b == pytest.approx(0.6, abs=1e-9)
    assert subj3.d == 0.0
    assert subj3.u == pytest.approx(0.4, abs=1e-9)
    assert subj3.upper == pytest.approx(1.0, abs=1e-9)  # s=0 always hits ceiling 1.0

    # Three-part gate routes s=0 thin claim [0.6, 1.0] to UNCERTAIN (fails b_min=0.65 & u_max=0.35)
    subj3_gate = gate_opinion(subj3, b_min=0.65, u_max=0.35, p_max=0.35)
    assert subj3_gate["decision"] == "UNCERTAIN"

    # Unweighted mode (r=5, s=1)
    subj1_u = from_evidence(5, 1, a=0.5, W=2.0)
    assert subj1_u.b == pytest.approx(0.625, abs=1e-9)
    assert subj1_u.d == pytest.approx(0.125, abs=1e-9)
    assert subj1_u.u == pytest.approx(0.25, abs=1e-9)
    assert subj1_u.projected_p == pytest.approx(0.75, abs=1e-9)
    assert gate_opinion(subj1_u, b_min=0.60, u_max=0.30)["decision"] == "ALLOW"

    # Disconfirmed upper bound <= p_max routes to REFUSE
    disconfirmed = from_evidence(0, 6, a=0.5, W=2.0)
    assert disconfirmed.upper == pytest.approx(0.25, abs=1e-9)
    assert gate_opinion(disconfirmed, p_max=0.35)["decision"] == "REFUSE"


def test_cumulative_vs_averaging_discount_conjunction_and_decay() -> None:
    op1 = from_evidence(3, 1, a=0.5, W=2.0)
    op2 = from_evidence(4, 1, a=0.5, W=2.0)

    # Independent cumulative fusion equals summed evidence counts and shrinks uncertainty
    cum = cumulative_fuse([op1, op2])
    expected_cum = from_evidence(7, 2, a=0.5, W=2.0)
    assert cum.b == pytest.approx(expected_cum.b, abs=1e-9)
    assert cum.d == pytest.approx(expected_cum.d, abs=1e-9)
    assert cum.u == pytest.approx(expected_cum.u, abs=1e-9)
    assert cum.u < op1.u and cum.u < op2.u

    # Dependent averaging fusion does NOT double-count duplicate captures
    dup = averaging_fuse([op1, op1, op1])
    assert dup.b == pytest.approx(op1.b, abs=1e-9)
    assert dup.d == pytest.approx(op1.d, abs=1e-9)
    assert dup.u == pytest.approx(op1.u, abs=1e-9)

    avg = averaging_fuse([op1, op2])
    assert avg.u > cum.u  # preserves genuine epistemic uncertainty without summing sample size

    # Dogmatic limit handles u == 0 cleanly
    dog_a = Opinion(b=0.8, d=0.2, u=0.0, a=0.5)
    dog_b = Opinion(b=0.6, d=0.4, u=0.0, a=0.5)
    dog_cum = cumulative_fuse([dog_a, dog_b])
    assert dog_cum.b == pytest.approx(0.7, abs=1e-9)
    assert dog_cum.u == 0.0

    # Isnad trust discounting propagates distrust/uncertainty upward
    low_trust = from_evidence(1, 3, a=0.5, W=2.0)
    disc = discount(low_trust, from_evidence(8, 0, a=0.5, W=2.0))
    assert disc.b == pytest.approx(low_trust.b * 0.8, abs=1e-9)
    assert disc.u > 0.8

    # Vacuous discounting moves stale claims toward u=1, never false disbelief
    decayed = vacuous_discount(from_evidence(8, 0), retention=0.25)
    assert decayed.b == pytest.approx(0.2, abs=1e-9)
    assert decayed.d == 0.0
    assert decayed.u == pytest.approx(0.8, abs=1e-9)
    assert vacuous_discount(from_evidence(8, 0), retention=0.0).u == pytest.approx(1.0, abs=1e-9)

    # DAG conjunction multiplies belief and propagates uncertainty
    step1 = from_evidence(6, 0)
    step2 = from_evidence(4, 1)
    path_op = conjoin([step1, step2])
    assert path_op.b == pytest.approx(step1.b * step2.b, abs=1e-9)
    assert path_op.projected_p == pytest.approx(step1.projected_p * step2.projected_p, abs=1e-9)

    # Legacy point-estimate adapter preserves non-zero uncertainty even for p=1.0
    legacy = from_point_unknown_depth(1.0, u_default=0.4)
    assert legacy.u == pytest.approx(0.4, abs=1e-9)
    assert legacy.b < 1.0
    payload = legacy.to_dict()
    assert payload["schema"] == OPINION_SCHEMA
    assert abs(payload["b"] + payload["d"] + payload["u"] - 1.0) <= 1e-6
    roundtrip = Opinion.from_dict(payload)
    assert roundtrip.b == pytest.approx(payload["b"], abs=1e-6)

    # Vacuous check
    vac = vacuous()
    assert vac.u == 1.0 and gate_opinion(vac)["decision"] == "UNCERTAIN"


def test_osint_ach_meta_exclusion_source_grouping_and_separate_entity_opinion(tmp_path: Path) -> None:
    osint_tools = REPO_ROOT / "harness-osint" / "_tools"
    if str(osint_tools) not in sys.path:
        sys.path.insert(0, str(osint_tools))
    from osint_core import ach_matrix, entity_resolution  # noqa: E402

    # Build 3 dependent captures from identical source_root ("wire_mirror"), 1 independent capture, and 1 meta caveat row
    def _mk_env(eid: str, source_root: str | None, text: str, *, is_meta: bool = False) -> dict:
        return {
            "evidence_id": eid,
            "meta_only": is_meta,
            "artifact": {"path": f"{eid}.json", "kind": "osint_caveat" if is_meta else "osint_record"},
            "source_provenance": {"source_root": source_root} if source_root else {},
            "facets": {"summary": {"state": "available", "data": {"note": text}}},
            "signatures": [],
        }

    envs = [
        _mk_env("ev:w1", "wire_mirror", "acme global contract active"),
        _mk_env("ev:w2", "wire_mirror", "acme global contract active"),
        _mk_env("ev:w3", "wire_mirror", "acme global contract active"),
        _mk_env("ev:sec1", "sec_edgar", "acme global filing"),
        _mk_env("ev:meta", None, "unconfirmed dissolved caveat", is_meta=True),
    ]
    hyps = [
        {"id": "H1", "label": "Active vendor", "support_keywords": ["acme global"], "contradict_keywords": ["dissolved"]},
    ]
    res_w = ach_matrix.build_ach_matrix(envs, hyps, disconfirmation_weight=2.0)["facets"]["ach_matrix"]["data"]
    assert res_w["excluded_meta_evidence_ids"] == ["ev:meta"]
    r1 = res_w["rankings"][0]
    # Meta caveat row was excluded (inconsistent_count stays 0); 3 wire_mirror rows collapsed to 1 source group + sec_edgar = 2 groups
    assert r1["inconsistent_count"] == 0
    assert r1["effective_source_groups"] == 2
    op_r1 = r1["hypothesis_opinion"]
    assert op_r1["claim_type"] == "ach_hypothesis"
    # With 2 effective groups of (1, 0): r_eff = 2, s_eff = 0, W = 2 -> b = 0.5, u = 0.5 (never inflated to r=4)
    assert op_r1["b"] == pytest.approx(0.5, abs=1e-4)
    assert op_r1["u"] == pytest.approx(0.5, abs=1e-4)

    # Disconfirmation weight switch (2.0 vs 1.0) is explicit
    envs_ref = [
        _mk_env("ev:g1", "src_a", "acme global"),
        _mk_env("ev:g2", "src_b", "dissolved"),
    ]
    w2 = ach_matrix.build_ach_matrix(envs_ref, hyps, disconfirmation_weight=2.0)["facets"]["ach_matrix"]["data"]["rankings"][0]["hypothesis_opinion"]
    w1 = ach_matrix.build_ach_matrix(envs_ref, hyps, disconfirmation_weight=1.0)["facets"]["ach_matrix"]["data"]["rankings"][0]["hypothesis_opinion"]
    assert w2["d"] > w1["d"]
    assert w2["s"] == pytest.approx(2.0, abs=1e-4)
    assert w1["s"] == pytest.approx(1.0, abs=1e-4)

    # Entity identity opinion stays strictly separate with claim_type='entity_identity'
    from osint_core import public_records  # noqa: E402
    p1 = tmp_path / "e1.json"
    p1.write_text('{"cik":"0001112223","name":"Beta Holdings Inc."}', encoding="utf-8")
    p2 = tmp_path / "e2.json"
    p2.write_text('{"cik":"0001112223","name":"Beta Holdings LLC"}', encoding="utf-8")
    cl_res = entity_resolution.resolve_entities([
        public_records.inspect_corporate_filing(p1),
        public_records.inspect_corporate_filing(p2),
    ])["facets"]["entity_clusters"]["data"]["clusters"][0]
    assert cl_res["entity_opinion"]["claim_type"] == "entity_identity"
    assert len(cl_res["confidence_interval"]) == 2


def test_kg_fusion_ontology_gate_recipe_decay_portal_and_dashboard(tmp_path: Path) -> None:
    kg_tools = REPO_ROOT / "harness-knowledge-graph" / "_tools"
    ont_tools = REPO_ROOT / "harness-ontology-spider" / "_tools"
    portal_tools = REPO_ROOT / "harness-portal-hub" / "_tools"
    for p in (kg_tools, ont_tools, portal_tools):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    from kg_core import fuse_triple_envelopes, parse_triples_payload  # noqa: E402
    from ont_core import check_answerable  # noqa: E402
    from portal_core import evaluate_kinetic_action  # noqa: E402
    from _compose.dashboard import render_dashboard_html  # noqa: E402
    from _compose.decision_engine import DecisionConfig, decide_landscape  # noqa: E402
    from _compose.recipe_registry import audit_recipes  # noqa: E402
    from _compose.snap_memory import load_snap_memory, record_episode, score_chain_memory  # noqa: E402

    # B1 KG fusion: independent attributed provenances narrow u more than duplicate same-provenance sighting
    e_osint_1 = parse_triples_payload({"schema": "osint_core.kg_triples/1", "triples": [{"subject": "A", "predicate": "owns", "object": "B", "confidence": 0.85, "provenance": "ev:1"}]})
    e_osint_dup = parse_triples_payload({"schema": "osint_core.kg_triples/1", "triples": [{"subject": "A", "predicate": "owns", "object": "B", "confidence": 0.85, "provenance": "ev:1"}]})
    e_osint_2 = parse_triples_payload({"schema": "osint_core.kg_triples/1", "triples": [{"subject": "A", "predicate": "owns", "object": "B", "confidence": 0.85, "provenance": "ev:2"}]})
    e_re = parse_triples_payload({"schema": "re_core.kg_triples/1", "triples": [{"subject": "A", "predicate": "owns", "object": "B", "confidence": 0.85, "provenance": "ev:3"}]})
    dup_fused = fuse_triple_envelopes([e_osint_1, e_osint_dup])["facets"]["fused_graph"]["data"]["triples"][0]
    same_schema_diff_prov = fuse_triple_envelopes([e_osint_1, e_osint_2])["facets"]["fused_graph"]["data"]
    cross_fused = fuse_triple_envelopes([e_osint_1, e_re])["facets"]["fused_graph"]["data"]
    assert cross_fused["triples"][0]["independent_source_count"] == 2
    assert cross_fused["cross_harness_corroborated_count"] == 1
    assert same_schema_diff_prov["triples"][0]["independent_source_count"] == 2
    assert same_schema_diff_prov["cross_harness_corroborated_count"] == 0
    assert dup_fused["independent_source_count"] == 1
    assert cross_fused["triples"][0]["opinion"]["u"] < dup_fused["opinion"]["u"]

    # A2 Ontology check_answerable three_way mode: thin 1-term match -> UNCERTAIN_REVIEW, unmapped -> UNANSWERABLE_REFUSE
    mvo = {
        "objects": ["Customer"],
        "certified_metrics": [
            {"term": "failed_payment_count", "owner": "billing", "source_of_truth": "billing", "required_fields": ["billing.failed_payments"], "status": "certified"},
            {"term": "renewal_notice_days", "owner": "legal", "source_of_truth": "contract", "required_fields": ["contract.days"], "status": "certified"},
            {"term": "active_customer", "owner": "crm", "source_of_truth": "crm", "required_fields": ["crm.id"], "status": "certified"},
        ],
    }
    thin = check_answerable("show failed_payment_count", mvo, three_way=True)["facets"]["answerable_gate"]["data"]
    assert thin["verdict"] == "UNCERTAIN_REVIEW"
    assert thin["interval_verdict"] == "UNCERTAIN"
    strong = check_answerable("show active_customer failed_payment_count renewal_notice_days", mvo, three_way=True)["facets"]["answerable_gate"]["data"]
    assert strong["verdict"] == "ANSWERABLE"
    bad = check_answerable("what is roas", mvo, three_way=True)["facets"]["answerable_gate"]["data"]
    assert bad["verdict"] == "UNANSWERABLE_REFUSE"

    # B2 Recipe vacuous decay + 1/1 promotion interval guard
    mem_p = tmp_path / "mem.json"
    record_episode(mem_p, query="novel chain", harness_chain=["harness-osint", "harness-geospatial-gis"], receipt_id="compb:" + "1" * 64, timestamp_utc="2026-12-10T00:00:00Z")
    audit = audit_recipes(REPO_ROOT, memory_path=mem_p, min_promote_runs=1, now_utc="2026-12-12T00:00:00Z")
    assert audit["promotion_candidates"]
    assert audit["promotion_candidates"][0]["promotable"] is False  # single 1/1 run too uncertain to auto-promote
    scored_mem = score_chain_memory(load_snap_memory(mem_p), "novel chain", ["harness-osint", "harness-geospatial-gis"], now_utc="2026-12-12T00:00:00Z")
    assert scored_mem["chain_opinion"]["schema"] == OPINION_SCHEMA

    # B3 Decision path conjunction + noisy-input interpretation opinion
    dec = decide_landscape(REPO_ROOT, "audit osint recon exif gps geojson into geospatial gis", config=DecisionConfig(emit_recipe=True))
    assert dec["path_opinion"]["schema"] == OPINION_SCHEMA
    assert dec["interpretation_opinion"]["schema"] == OPINION_SCHEMA
    noisy = decide_landscape(REPO_ROOT, "qwertyuiop asdfghjkl osint", config=DecisionConfig(emit_recipe=False))
    assert noisy["confirm_interpretation"] is True

    # Portal-Hub kinetic gate interval routing
    cat = [{"action_id": "flag_payment", "target_object": "Account", "risk_tier": "auto_with_undo", "required_permissions": ["billing:flag"], "required_params": ["account_id"], "undo_supported": True}]
    wide_call = {"action_id": "flag_payment", "caller": "agent", "caller_permissions": ["billing:flag"], "params": {"account_id": "a1"}, "evidence_refs": ["ev:1"], "opinion": from_evidence(1, 0).to_dict()}
    wide_res = evaluate_kinetic_action(wide_call, cat)["facets"]["kinetic_action"]["data"]
    assert wide_res["decision"] == "REQUIRE_HUMAN_APPROVAL"
    allow_call = {**wide_call, "opinion": from_evidence(6, 0).to_dict()}
    allow_res = evaluate_kinetic_action(allow_call, cat)["facets"]["kinetic_action"]["data"]
    assert allow_res["decision"] == "ALLOW_WITH_UNDO"
    deny_call = {**wide_call, "opinion": from_evidence(0, 6).to_dict()}
    deny_res = evaluate_kinetic_action(deny_call, cat)["facets"]["kinetic_action"]["data"]
    assert deny_res["decision"] == "DENY"

    # A3 Dashboard HTML renders stacked belief/uncertainty/disbelief interval bars
    html = render_dashboard_html()
    assert "renderIntervalBar" in html and "iv-bar" in html


def test_opinion_edge_case_validations_and_multi_dogmatic_permutation_invariance() -> None:
    # Negative / non-finite evidence counts r, s rejected
    with pytest.raises(ValueError):
        Opinion(b=0.5, d=0.25, u=0.25, r=-1.0, s=1.0)
    with pytest.raises(ValueError):
        Opinion(b=0.5, d=0.25, u=0.25, r=1.0, s=float("nan"))

    # Tiny negative float noise in [-1e-9, 0) clamped cleanly to >= 0.0
    tiny = Opinion(b=-1e-10, d=0.5, u=0.5 + 1e-10)
    assert tiny.b == 0.0 and tiny.d + tiny.u == pytest.approx(1.0, abs=1e-9)

    # Invalid simplex rejected by Opinion.from_dict
    with pytest.raises(ValueError):
        Opinion.from_dict({"b": 0.9, "d": 0.9, "u": 0.9})
    with pytest.raises(ValueError):
        Opinion.from_dict({"b": -0.5, "d": 0.5, "u": 1.0})

    # u_default <= 0 rejected by from_point_unknown_depth
    with pytest.raises(ValueError):
        from_point_unknown_depth(0.8, u_default=0.0)
    with pytest.raises(ValueError):
        from_point_unknown_depth(0.8, u_default=-0.1)

    # 3+ dogmatic fusion is permutation-invariant (equal weights for all dogmatic sources)
    d1 = Opinion(b=0.9, d=0.1, u=0.0, a=0.5)
    d2 = Opinion(b=0.6, d=0.4, u=0.0, a=0.5)
    d3 = Opinion(b=0.3, d=0.7, u=0.0, a=0.5)
    f_123 = cumulative_fuse([d1, d2, d3])
    f_321 = cumulative_fuse([d3, d2, d1])
    assert f_123.b == pytest.approx(0.6, abs=1e-9)
    assert f_123.b == pytest.approx(f_321.b, abs=1e-9)
    assert f_123.d == pytest.approx(f_321.d, abs=1e-9)
    assert f_123.u == 0.0

