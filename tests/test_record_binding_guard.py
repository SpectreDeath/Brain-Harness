"""Permanent negative & benign-control tests for Item 0: shared record-binding guard and CQS privatives."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import (  # noqa: E402
    competency_question_session as cqs,
    guardrail_checker_placement as gcp,
    ladder_rung_honesty as lrh,
    polarity_guard as pg,
    record_binding_guard as rbg,
    relation_provenance_entity as rpe,
    reuse_audit as ra,
    term_basket_import as tbi,
    vocab_overlap_mapping as vom,
    vocabulary_elicitation as ve,
)

FIXTURES = _REPO_ROOT / "harness-portal-hub" / "fixtures"

_HELD_OUT_PRIVATIVES = (
    "orphaned",
    "stranded",
    "isolated",
    "separated",
    "vetoed",
    "cancelled",
    "marooned",
    "estranged",
    "severed",
    "banished",
    "rescinded",
    "abrogated",
    "annulled",
    "decoupled",
    "unmoored",
    "expelled",
)


def _load_complete_case(filename: str) -> dict:
    data = json.loads((FIXTURES / filename).read_text(encoding="utf-8"))
    case = copy.deepcopy(data["cases"][0])
    if "as_of_utc" not in case and "as_of_utc" in data:
        case["as_of_utc"] = data["as_of_utc"]
    return case


def _eval_cqs(case: dict) -> dict:
    return cqs.evaluate_competency_question_session(
        session_id=case["session_id"],
        as_of_utc=case["as_of_utc"],
        ontology_record_kind=case.get("ontology_record_kind", "ontology_data"),
        rule_ids=case.get("rule_ids", ()),
        inventory=case["inventory"],
        sessions=case["sessions"],
        questions=case["questions"],
        question_classes=case["question_classes"],
        model_elements=case["model_elements"],
        answers=case["answers"],
        gaps=case["gaps"],
        unknown_questions=case["unknown_questions"],
        budgets=case["budgets"],
        policy=case.get("policy"),
    )


def _reseal_cqs_case(case: dict) -> dict:
    """Recompute valid seals after mutating a CQS case so tests hit polarity/binding, not seal forgery."""
    c = copy.deepcopy(case)
    for q in c["questions"]:
        q["question_seal"] = cqs.compute_question_seal(q)
    for a in c["answers"]:
        a["answer_seal"] = cqs.compute_answer_seal(a)
    return c


def test_cqs_privative_question_and_answer_never_complete() -> None:
    base = _load_complete_case("competency_question_session_manifest.json")
    ok_rep = _eval_cqs(base)
    assert ok_rep["verdict"] == "cqs_complete_verified"

    for word in _HELD_OUT_PRIVATIVES:
        # 1) Privative in positive/structural question_text (infix)
        mut_q = copy.deepcopy(base)
        mut_q["questions"][0]["question_text"] = f"Is Person {word} from Agent in declared model?"
        rep_q = _eval_cqs(_reseal_cqs_case(mut_q))
        assert rep_q["verdict"] != "cqs_complete_verified", f"question_text privative leaked: {word}"

        # 2) Privative in negative-class question_text
        mut_qn = copy.deepcopy(base)
        mut_qn["questions"][1]["question_text"] = f"Are duplicate identifier records {word} by UniqueId?"
        rep_qn = _eval_cqs(_reseal_cqs_case(mut_qn))
        assert rep_qn["verdict"] != "cqs_complete_verified", f"negative question_text privative leaked: {word}"

        # 3) Bare privative in answer_text (prefix/infix/appended)
        for text in (
            f"{word.capitalize()} Person linked to Agent in declared model.",
            f"Person is {word} from Agent in declared model.",
            f"Person linked to Agent in declared model; {word}.",
        ):
            mut_a = copy.deepcopy(base)
            mut_a["answers"][0]["answer_text"] = text
            rep_a = _eval_cqs(_reseal_cqs_case(mut_a))
            assert rep_a["verdict"] != "cqs_complete_verified", f"answer_text privative leaked: {word!r} in {text!r}"

    # Plain negated answer still blocks cleanly.
    mut_neg = copy.deepcopy(base)
    mut_neg["answers"][0]["answer_text"] = "Answer is not verified by declared model elements."
    rep_neg = _eval_cqs(_reseal_cqs_case(mut_neg))
    assert rep_neg["verdict"] == "blocked_cqs_violation"


def test_polarity_guard_strict_disallows_leaking_generic_words() -> None:
    for w in ("separated", "rejected", "blocking", "drift", "truncated", "violation", "exhausted", "demoted", "paused"):
        res = pg.analyze_closed_polarity(f"Record is {w} in declared model.", role="generic", strict_affirmed=True)
        assert res.polarity != "affirmed", f"strict_affirmed leaked generic word: {w}"
    # Benign plain affirmed still reads affirmed.
    ok = pg.analyze_closed_polarity("Record is verified and bound to declared source.", role="generic", strict_affirmed=True)
    assert ok.polarity == "affirmed"
    # Even caller extra_allowed_terms cannot smuggle disallowed words under strict_affirmed=True.
    smug = pg.analyze_closed_polarity(
        "Record is separated in declared model.",
        role="generic",
        extra_allowed_terms=("separated",),
        strict_affirmed=True,
    )
    assert smug.polarity != "affirmed"


def test_guard_complete_verdict_fails_closed_when_unguarded_or_mismatched() -> None:
    # Unguarded call on any surface (including every de-scoped non-onto surface) fails closed.
    for surf in ("new_unregistered_surface", *rbg.UNRETROFITTED_DESCOPED_SURFACES):
        verdict, findings = rbg.guard_complete_verdict(
            surface=surf,
            candidate_verdict=f"{surf}_complete_verified",
            complete_verdicts=frozenset({f"{surf}_complete_verified"}),
            binding_result=None,
        )
        assert verdict == "unknown_incomplete"
        assert findings and findings[0].reason == "missing_record_binding_guard_result"

    # Surface mismatch & input digest mismatch cannot complete.
    fake_res = rbg.RecordBindingResult(
        surface="other_surface",
        input_digest="sha256:" + "0" * 64,
        guard_version=rbg.GUARD_VERSION,
        ok=True,
        has_block=False,
        has_unknown=False,
    )
    v_surf, f_surf = rbg.guard_complete_verdict(
        surface="competency_question_session",
        candidate_verdict="cqs_complete_verified",
        complete_verdicts=frozenset({"cqs_complete_verified"}),
        binding_result=fake_res,
    )
    assert v_surf == "unknown_incomplete"
    assert f_surf[0].reason == "record_binding_surface_mismatch"

    matched_surf = rbg.RecordBindingResult(
        surface="competency_question_session",
        input_digest="sha256:" + "a" * 64,
        guard_version=rbg.GUARD_VERSION,
        ok=True,
        has_block=False,
        has_unknown=False,
    )
    v_dig, f_dig = rbg.guard_complete_verdict(
        surface="competency_question_session",
        candidate_verdict="cqs_complete_verified",
        complete_verdicts=frozenset({"cqs_complete_verified"}),
        binding_result=matched_surf,
        expected_input_digest="sha256:" + "b" * 64,
    )
    assert v_dig == "unknown_incomplete"
    assert f_dig[0].reason == "record_binding_digest_mismatch"


def test_shared_guard_all_five_axes_and_substituted_identity_across_onto_surfaces() -> None:
    cases = {
        "vocabulary_elicitation": "vocabulary_elicitation_manifest.json",
        "reuse_audit": "reuse_audit_manifest.json",
        "ladder_rung_honesty": "ladder_rung_honesty_manifest.json",
        "competency_question_session": "competency_question_session_manifest.json",
        "term_basket_import": "term_basket_import_manifest.json",
        "vocab_overlap_mapping": "vocab_overlap_mapping_manifest.json",
        "guardrail_checker_placement": "guardrail_checker_placement_manifest.json",
        "relation_provenance_entity": "relation_provenance_entity_manifest.json",
    }
    # Benign controls: every onto #1-#8 complete fixture passes the shared guard cleanly.
    loaded: dict[str, dict] = {}
    for surf, fname in cases.items():
        c = _load_complete_case(fname)
        loaded[surf] = c
        res = rbg.verify_record_bindings(
            rbg.ONTOLOGY_SURFACE_CONTRACTS[surf],
            c,
            inventory=c.get("inventory"),
            as_of_utc=c.get("as_of_utc"),
        )
        assert res.ok, f"benign control failed for {surf}: {[f.as_dict() for f in res.findings]}"

    # Axis 1: Substituted identity ("Quantum Banana") across surfaces not singled out in brief.
    for surf, col, field in (
        ("reuse_audit", "model_terms", "label"),
        ("ladder_rung_honesty", "terms", "label"),
        ("term_basket_import", "basket_terms", "term"),
        ("vocab_overlap_mapping", "source_terms", "term"),
        ("relation_provenance_entity", "terms", "label"),
        ("guardrail_checker_placement", "constraints", "label"),
        ("competency_question_session", "model_elements", "label"),
    ):
        bad = copy.deepcopy(loaded[surf])
        bad[col][0][field] = "Quantum Banana"
        res = rbg.verify_record_bindings(rbg.ONTOLOGY_SURFACE_CONTRACTS[surf], bad, inventory=bad.get("inventory"))
        assert not res.ok, f"substituted identity passed on {surf}.{col}[0].{field}"

    # Axis 1b: Copied digest mismatch in vocabulary_elicitation.
    bad_ve = copy.deepcopy(loaded["vocabulary_elicitation"])
    bad_ve["spans"][0]["description_digest"] = "sha256:" + "f" * 64
    res_ve = rbg.verify_record_bindings(rbg.ONTOLOGY_SURFACE_CONTRACTS["vocabulary_elicitation"], bad_ve, inventory=bad_ve.get("inventory"))
    assert not res_ve.ok and any(f.axis == "identity" for f in res_ve.findings)

    # Axis 2: Ghost reference in relation_provenance_entity.
    bad_ref = copy.deepcopy(loaded["relation_provenance_entity"])
    bad_ref["edges"][0]["source_id"] = "src-ghost-missing"
    res_ref = rbg.verify_record_bindings(rbg.ONTOLOGY_SURFACE_CONTRACTS["relation_provenance_entity"], bad_ref, inventory=bad_ref.get("inventory"))
    assert not res_ref.ok and any(f.axis == "reference" and f.reason == "ghost_reference" for f in res_ref.findings)

    # Axis 4: Timestamp ordering (answer before question) in CQS.
    bad_ts = copy.deepcopy(loaded["competency_question_session"])
    bad_ts["answers"][0]["recorded_at_utc"] = "2020-01-01T00:00:00Z"
    res_ts = rbg.verify_record_bindings(rbg.ONTOLOGY_SURFACE_CONTRACTS["competency_question_session"], bad_ts, inventory=bad_ts.get("inventory"))
    assert not res_ts.ok and any(f.axis == "state" for f in res_ts.findings)

    # Axis 5: Inventory subset beside complete fails closed.
    bad_inv = copy.deepcopy(loaded["reuse_audit"])
    bad_inv["model_terms"] = bad_inv["model_terms"][:1]
    res_inv = rbg.verify_record_bindings(rbg.ONTOLOGY_SURFACE_CONTRACTS["reuse_audit"], bad_inv, inventory=bad_inv.get("inventory"))
    assert not res_inv.ok and any(f.axis == "inventory" for f in res_inv.findings)

    # End-to-end evaluator check on substituted identity for an unnamed onto surface (reuse_audit).
    ra_base = loaded["reuse_audit"]
    ra_bad = copy.deepcopy(ra_base)
    ra_bad["model_terms"][0]["label"] = "Quantum Banana"
    ra_bad["model_terms"][0]["model_term_seal"] = ra.compute_model_term_seal(ra_bad["model_terms"][0])
    ra_rep = ra.evaluate_reuse_audit(
        run_id=ra_bad["run_id"],
        as_of_utc=ra_bad["as_of_utc"],
        inventory=ra_bad["inventory"],
        source_vocabularies=ra_bad["source_vocabularies"],
        model_terms=ra_bad["model_terms"],
        borrowed_terms=ra_bad["borrowed_terms"],
        coined_terms=ra_bad["coined_terms"],
        overlap_conflicts=ra_bad["overlap_conflicts"],
        specialist_reaches=ra_bad["specialist_reaches"],
        semantic_drifts=ra_bad["semantic_drifts"],
        policy=ra_bad.get("policy"),
    )
    assert ra_rep["verdict"] != "reuse_audit_complete_verified"


def test_onto_modules_expose_shared_guard_import() -> None:
    for mod in (ve, ra, lrh, cqs, tbi, vom, gcp, rpe):
        assert hasattr(mod, "_rbg_verify") and hasattr(mod, "_rbg_guard_complete")


def test_every_complete_verified_surface_is_retrofitted_through_shared_guard() -> None:
    """Dynamically enumerate every *_complete_verified emitter in _compose/*.py (no hand list)."""
    import re

    assert rbg.UNRETROFITTED_DESCOPED_SURFACES == ()
    compose_dir = _REPO_ROOT / "_compose"
    emit_rx = re.compile(r'verdict\s*=\s*"([a-z0-9_]*complete_verified)"')
    discovered: list[tuple[str, str]] = []
    for p in sorted(compose_dir.glob("*.py")):
        if p.name == "record_binding_guard.py":
            continue
        txt = p.read_text(encoding="utf-8")
        for tok in sorted(set(emit_rx.findall(txt))):
            discovered.append((p.stem, tok))
            assert "record_binding_guard" in txt, f"{p.name} emits {tok} without record_binding_guard!"
            assert p.stem in rbg.SURFACE_BINDING_CONTRACTS, f"{p.stem} missing contract in SURFACE_BINDING_CONTRACTS!"
            assert tok in rbg.SURFACE_BINDING_CONTRACTS[p.stem].complete_verdicts, (
                f"{tok} not registered in {p.stem} contract complete_verdicts!"
            )
    # Sanity floor: at least the 18 known *_complete_verified emitters discovered.
    assert len(discovered) >= 18


def test_unnamed_surface_trust_tier_promotion_and_ipv6_hostname_redaction() -> None:
    from _compose import trust_tier_promotion as ttp

    fixture = json.loads((FIXTURES / "trust_tier_promotion_manifest.json").read_text(encoding="utf-8"))
    as_of = fixture["as_of_utc"]
    base = copy.deepcopy(fixture["cases"][0])
    # Benign control completes cleanly.
    rep_ok = ttp.evaluate_trust_tier_promotion(
        run_id=base["run_id"],
        surface=base["surface"],
        node_id=fixture["node_id"],
        records=base["records"],
        current_source_digests=base["current_source_digests"],
        as_of_utc=as_of,
        policy=base.get("policy"),
        declared_total_datasets=base.get("declared_total_datasets"),
    )
    assert rep_ok["verdict"] == "tier_promotion_complete_verified"

    # Substituted-identity / TODO / hedged / privative declared_label must NOT complete.
    for bad_lbl in ("Quantum Banana", "TODO", "maybe complete", "orphaned", "provisional"):
        rep_bad = ttp.evaluate_trust_tier_promotion(
            run_id=base["run_id"],
            surface=base["surface"],
            node_id=fixture["node_id"],
            records=base["records"],
            current_source_digests=base["current_source_digests"],
            as_of_utc=as_of,
            policy=base.get("policy"),
            declared_total_datasets=base.get("declared_total_datasets"),
            declared_label=bad_lbl,
        )
        assert rep_bad["verdict"] != "tier_promotion_complete_verified", f"label leaked: {bad_lbl!r}"

    # TODO source_file (resealed) must NOT complete.
    sf_bad = copy.deepcopy(base)
    sf_bad["records"][0]["source_file"] = "TODO"
    sf_bad["records"][0]["record_seal"] = ttp.compute_record_seal(sf_bad["records"][0])
    rep_sf = ttp.evaluate_trust_tier_promotion(
        run_id=sf_bad["run_id"],
        surface=sf_bad["surface"],
        node_id=fixture["node_id"],
        records=sf_bad["records"],
        current_source_digests=sf_bad["current_source_digests"],
        as_of_utc=as_of,
        policy=sf_bad.get("policy"),
        declared_total_datasets=sf_bad.get("declared_total_datasets"),
    )
    assert rep_sf["verdict"] != "tier_promotion_complete_verified"

    # IPv6 / bracketed IPv6 / localhost:port / hostname labels NEVER echoed verbatim.
    for ident in ("2001:db8::1", "[2001:db8::1]:8443", "localhost:8080", "prod-db.internal"):
        rep_id = ttp.evaluate_trust_tier_promotion(
            run_id=base["run_id"],
            surface=base["surface"],
            node_id=fixture["node_id"],
            records=base["records"],
            current_source_digests=base["current_source_digests"],
            as_of_utc=as_of,
            policy=base.get("policy"),
            declared_total_datasets=base.get("declared_total_datasets"),
            declared_label=ident,
        )
        assert rep_id["verdict"] != "tier_promotion_complete_verified", ident
        assert ident not in str(rep_id), f"raw identifier leaked on trust_tier_promotion: {ident}"
        assert rep_id["declared_label"] == "[REDACTED_IDENTIFIER_LABEL]"


def test_every_favourable_verdict_surface_in_compose_routes_through_shared_guard() -> None:
    """Class-based (NOT spelling-bound) check derived dynamically from _compose/*.py."""
    import re

    compose_dir = _REPO_ROOT / "_compose"
    assign_rx = re.compile(
        r'(?:^\s*(?:overall_)?verdict\s*=|\bcandidate_verdict\s*=)\s*"([a-z][a-z0-9_]*)"',
        re.MULTILINE,
    )
    skip = {"record_binding_guard.py", "polarity_guard.py", "secret_shape_guard.py"}
    discovered: list[tuple[str, str]] = []
    unguarded: list[tuple[str, str]] = []

    for p in sorted(compose_dir.glob("*.py")):
        if p.name in skip or p.name.endswith("_synth.py"):
            continue
        txt = p.read_text(encoding="utf-8")
        for tok in sorted(set(assign_rx.findall(txt))):
            if not rbg.is_favourable_verdict(tok):
                continue
            discovered.append((p.stem, tok))
            if "record_binding_guard" not in txt:
                unguarded.append((p.stem, tok))
            if p.stem not in rbg.SURFACE_BINDING_CONTRACTS and p.stem not in rbg.FAVOURABLE_SURFACE_REGISTRY:
                unguarded.append((p.stem, f"unregistered:{tok}"))

    assert len(discovered) >= 45, f"Expected broad favourable-verdict coverage, got {len(discovered)}"
    assert unguarded == [], f"Unguarded favourable-verdict emitters found: {unguarded}"

    # An unregistered/unnamed favourable spelling CANNOT emit unguarded (fails closed).
    v, fs, safe_lbl, lbl_red = rbg.guard_favourable_verdict(
        surface="mystery_future_surface",
        candidate_verdict="mystery_pristine_approved",
        records={"items": [{"item_id": "i-1"}]},
        declared_label="/home/alice/secret/report.json",
    )
    assert v == "unknown_incomplete"
    assert fs and fs[0].reason == "unregistered_surface_contract"
    assert lbl_red is True and safe_lbl == "[REDACTED_IDENTIFIER_LABEL]"
    assert "/home/alice" not in str(safe_lbl)


def test_retrofitted_non_complete_verified_spellings_block_abuse_and_preserve_benign() -> None:
    """Verify complete_clean_verified (design_slop_detector) and complete_fidelity_verified (doc_roundtrip_fidelity)."""
    from _compose import design_slop_detector as dsd
    from _compose import doc_roundtrip_fidelity as drf

    # 1) design_slop_detector: complete_clean_verified
    dsd_fx = json.loads((FIXTURES / "design_slop_detector_manifest.json").read_text(encoding="utf-8"))
    dc = copy.deepcopy(dsd_fx["cases"][0])
    dsd_kw = dict(
        run_id=dc["run_id"],
        surface=dc["surface"],
        node_id=dsd_fx["node_id"],
        contexts=dc["contexts"],
        surfaces=dc["surfaces"],
        findings=dc["findings"],
        moves=dc["moves"],
        declared_total_surfaces=dc["declared_total_surfaces"],
        as_of_utc=dsd_fx["as_of_utc"],
        policy=dc.get("policy"),
    )
    assert dsd.evaluate_design_slop_audit(**dsd_kw)["verdict"] == "complete_clean_verified"
    for bad_lbl in ("TODO", "/home/alice/design/page.html", "Quantum Banana", "maybe clean", "2001:db8::1"):
        rep = dsd.evaluate_design_slop_audit(**dsd_kw, declared_label=bad_lbl)
        assert rep["verdict"] != "complete_clean_verified", f"design_slop_detector leaked {bad_lbl!r}"
        if "/" in bad_lbl or ":" in bad_lbl:
            assert bad_lbl not in str(rep), f"raw identifier leaked in design_slop_detector: {bad_lbl}"

    # 2) doc_roundtrip_fidelity: complete_fidelity_verified
    drf_fx = json.loads((FIXTURES / "doc_roundtrip_fidelity_manifest.json").read_text(encoding="utf-8"))
    rc = copy.deepcopy(drf_fx["cases"][0])
    drf_kw = dict(
        run_id=rc["run_id"],
        surface=rc["surface"],
        node_id=drf_fx["node_id"],
        transforms=rc["transforms"],
        parts=rc["parts"],
        spot_checks=rc["spot_checks"],
        declared_total_transforms=rc["declared_total_transforms"],
        as_of_utc=drf_fx["as_of_utc"],
        policy=rc.get("policy"),
    )
    assert drf.evaluate_doc_roundtrip_fidelity(**drf_kw)["verdict"] == "complete_fidelity_verified"
    for bad_lbl in ("TODO", r"C:\Users\alice\doc.docx", "Quantum Banana"):
        rep = drf.evaluate_doc_roundtrip_fidelity(**drf_kw, declared_label=bad_lbl)
        assert rep["verdict"] != "complete_fidelity_verified", f"doc_roundtrip_fidelity leaked {bad_lbl!r}"
        if "\\" in bad_lbl:
            assert bad_lbl not in str(rep)


def test_item0_nested_in_record_labels_and_unnamed_surface_probe() -> None:
    """Item 0.2: nested surface/context/item labels cannot smuggle substituted/degenerate/hedged/privative text."""
    from _compose import design_slop_detector as dsd

    dsd_fx = json.loads((FIXTURES / "design_slop_detector_manifest.json").read_text(encoding="utf-8"))
    dc = copy.deepcopy(dsd_fx["cases"][0])
    for col, seal_fn, seal_key in (
        ("contexts", dsd.compute_context_seal, "context_seal"),
        ("surfaces", dsd.compute_surface_seal, "surface_seal"),
    ):
        for bad_lbl in ("Quantum Banana", "TODO", "maybe clean", "orphaned", "not verified", "provisional"):
            mut = copy.deepcopy(dc)
            mut[col][0]["declared_label"] = bad_lbl
            mut[col][0][seal_key] = seal_fn(mut[col][0])
            rep = dsd.evaluate_design_slop_audit(
                run_id=mut["run_id"],
                surface=mut["surface"],
                node_id=dsd_fx["node_id"],
                contexts=mut["contexts"],
                surfaces=mut["surfaces"],
                findings=mut["findings"],
                moves=mut["moves"],
                declared_total_surfaces=mut["declared_total_surfaces"],
                as_of_utc=dsd_fx["as_of_utc"],
                policy=mut.get("policy"),
            )
            assert rep["verdict"] != "complete_clean_verified", f"nested {col}[0].declared_label leaked {bad_lbl!r}"

    # Benign control: legitimately null nested labels stay null and still complete.
    assert dsd.evaluate_design_slop_audit(
        run_id=dc["run_id"],
        surface=dc["surface"],
        node_id=dsd_fx["node_id"],
        contexts=dc["contexts"],
        surfaces=dc["surfaces"],
        findings=dc["findings"],
        moves=dc["moves"],
        declared_total_surfaces=dc["declared_total_surfaces"],
        as_of_utc=dsd_fx["as_of_utc"],
        policy=dc.get("policy"),
    )["verdict"] == "complete_clean_verified"

    # Unnamed-surface nested custom label field probe through guard_favourable_verdict.
    for bad_field, bad_val in (
        ("surface_label", "Quantum Banana"),
        ("context_label", "Quantum Banana"),
        ("case_label", "maybe verified"),
        ("record_label", "orphaned"),
        ("widget_label", "Quantum Banana"),
        ("reviewer_id", "Quantum Banana"),
        ("actor_id", "fake-actor"),
    ):
        rec = {
            "items": [
                {
                    "item_id": "alpha-1",
                    "description": "Primary alpha verification record",
                    bad_field: bad_val,
                }
            ]
        }
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"generic guard leaked nested {bad_field}={bad_val!r}"
        assert fs


def test_item0_edit_plan_approver_id_and_inventory_label_bound() -> None:
    """Item 0.3: consent approver_id and inventory_label bind strictly through the guard."""
    from _compose import selector_edit_plan as sep

    fx = json.loads((FIXTURES / "selector_edit_plan_manifest.json").read_text(encoding="utf-8"))
    base = copy.deepcopy(fx["cases"][0])
    base["as_of_utc"] = fx["as_of_utc"]

    def _eval(c: dict) -> dict:
        return sep.evaluate_selector_edit_plan(
            plan_id=c["plan_id"],
            as_of_utc=c["as_of_utc"],
            inventory=c["inventory"],
            formats=c["formats"],
            ast_nodes=c["ast_nodes"],
            source_digests=c["source_digests"],
            documents=c["documents"],
            edit_ops=c["edit_ops"],
            target_paths=c["target_paths"],
            before_values=c["before_values"],
            after_values=c["after_values"],
            changed_paths=c["changed_paths"],
            unchanged_remainders=c["unchanged_remainders"],
            conflicting_edits=c["conflicting_edits"],
            applied_records=c["applied_records"],
            unapplied_records=c["unapplied_records"],
            consent_records=c["consent_records"],
            stale_plan_records=c["stale_plan_records"],
            policy=c.get("policy"),
        )

    assert _eval(base)["verdict"] == "edit_plan_complete_verified"

    for bad_actor in ("Quantum Banana", "TODO", "maybe reviewer", "fake-reviewer", "unverified-1", "alice@example.com"):
        mut = copy.deepcopy(base)
        mut["consent_records"][0]["approver_id"] = bad_actor
        mut["consent_records"][0]["consent_seal"] = sep.compute_consent_seal(mut["consent_records"][0])
        assert _eval(mut)["verdict"] != "edit_plan_complete_verified", f"approver_id leaked {bad_actor!r}"

    for bad_ilbl in ("Quantum Banana", "TODO", "maybe complete", "orphaned", "not verified"):
        mut = copy.deepcopy(base)
        mut["inventory"]["inventory_label"] = bad_ilbl
        mut["inventory"]["inventory_seal"] = sep.compute_inventory_seal(mut["inventory"])
        assert _eval(mut)["verdict"] != "edit_plan_complete_verified", f"inventory_label leaked {bad_ilbl!r}"

    # Expected approver inventory binding rejects unrelated valid-looking actor IDs.
    inv_res = rbg.verify_record_bindings(
        rbg.SURFACE_BINDING_CONTRACTS["selector_edit_plan"],
        base,
        inventory={**base["inventory"], "expected_approver_ids": ["reviewer-2"]},
        as_of_utc=base["as_of_utc"],
    )
    assert not inv_res.ok and any(f.reason == "approver_not_in_declared_inventory" for f in inv_res.findings)
