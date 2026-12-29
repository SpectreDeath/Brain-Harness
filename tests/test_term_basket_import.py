"""Core tests for Onto #5: Collected-term basket to model import seam.

Covers:
- Benign controls: honest complete basket (standalone -> plugin + identical round-trip),
  honest idempotent re-import (identical semantics_digest deduped), shuffle determinism,
  boundary-at-floor (1 term), partial conflict (named not overwritten), partial round-trip
  diff_named, unknown missing-provenance (candidate not importable), unknown empty/no-conflicts,
  blocked tampered digest & rules-only.
- Full negative-test matrix: missing/empty/null, type coercion (string-bool, bool-as-int,
  float/NaN/Infinity, negative/zero/huge 10**400, bad timestamps/ids/digests), label trust,
  forgery/replay (post-seal edits, re-sealed verdict flips, tampered basket/source/def digests,
  no-source internal cross-check, cross-basket replay, stale audit presented current),
  denominator abuse, tailored abuse, policy flips, secret/identifier/hostname hygiene.
- 10-inventory completeness probes (basket_terms, source_vocabularies, vocabulary_versions,
  definition_digests, provenance_records, intended_local_roles, conflicts, imports,
  rejected_candidates, round_trip_exports), empty conflict/rejected set never 'no conflicts',
  label-only unverified, out-of-inventory, weakening vs reference, duplicate/ghost padding.
- Metamorphic surface-form probes (meaning-preserving case/whitespace/punct/ordering/
  CURIE-IRI/vocab-alias; meaning-inverting importable<->candidate, imported<->rejected,
  conflict<->clean, identical<->diff, standalone<->plugin order, negation insert/remove/move,
  role swap picker<->source / local<->source, scope move subset<->whole basket).
- Held-out closed-set polarity probes (hedged/minimized/modal/encoded/unseen modifiers
  never read clean/importable/complete).
"""

from __future__ import annotations

import base64
import copy
import random
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import term_basket_import as tbi  # noqa: E402

T_1 = "2026-12-29T12:00:00Z"
T_2 = "2026-12-29T12:05:00Z"
T_3 = "2026-12-29T12:10:00Z"
T_4 = "2026-12-29T12:15:00Z"
AS_OF = "2026-12-29T12:30:00Z"


def _rebind_all(bundle: dict, *, expected_basket_denominator: int | None = None) -> None:
    bid = bundle["basket_id"]
    src = bundle["source_description"]
    bundle["basket"] = tbi.build_basket_record(
        basket_id=bid,
        terms=bundle["basket_terms"],
        source_description_digest=src["description_digest"],
        recorded_at_utc=T_1,
    )
    layer_map: dict[str, str] = {}
    for imp in bundle["imports"]:
        lk = imp["target_layer"].strip().lower()
        if lk not in layer_map:
            layer_map[lk] = imp["target_model_id"]
    bundle["inventory"] = tbi.build_inventory_record(
        inventory_id="inv-1",
        basket_id=bid,
        recorded_at_utc=T_1,
        expected_term_ids=[t["term_id"] for t in bundle["basket_terms"]],
        expected_vocabulary_ids=[v["vocabulary_id"] for v in bundle["source_vocabularies"]],
        expected_version_ids=[v["version_id"] for v in bundle["vocabulary_versions"]],
        expected_digest_ids=[d["digest_id"] for d in bundle["definition_digests"]],
        expected_provenance_ids=[p["provenance_id"] for p in bundle["provenance_records"]],
        expected_role_ids=[r["role_id"] for r in bundle["intended_local_roles"]],
        expected_conflict_ids=[c["conflict_id"] for c in bundle["conflicts"]],
        expected_import_ids=[i["import_id"] for i in bundle["imports"]],
        expected_rc_ids=[rc["rc_id"] for rc in bundle["rejected_candidates"]],
        expected_round_trip_ids=[rt["export_id"] for rt in bundle["round_trip_exports"]],
        expected_target_model_ids=(sorted({i["target_model_id"] for i in bundle["imports"]}) if bundle["imports"] else None),
        expected_target_model_by_layer=(layer_map if layer_map else None),
        expected_basket_denominator=expected_basket_denominator,
    )


def _complete_bundle(*, basket_id: str = "bsk-a", single_term: bool = False) -> dict:
    src = tbi.build_source_description_record(
        description_id="src-1",
        basket_id=basket_id,
        description_text="Collected domain terms for portable model import seam.",
        ontology_record_kind="ontology_data",
        recorded_at_utc=T_1,
    )
    t_person = tbi.build_term_record(
        term_id="term-person",
        basket_id=basket_id,
        term="Person",
        iri="https://schema.org/Person",
        vocabulary="schema.org",
        version="26.0",
        definition="A human individual represented in domain records.",
        intended_local_role="class",
        import_disposition="importable",
        picked_by="Subject-1",
        picked_at_utc=T_1,
        source_span="page-1 span-a",
        recorded_at_utc=T_1,
    )
    terms = [t_person]
    if not single_term:
        t_agent = tbi.build_term_record(
            term_id="term-agent",
            basket_id=basket_id,
            term="Agent",
            iri="http://www.w3.org/ns/prov#Agent",
            vocabulary="prov-o",
            version="1.0",
            definition="An entity capable of performing bounded domain actions.",
            intended_local_role="class",
            import_disposition="importable",
            picked_by="Subject-1",
            picked_at_utc=T_1,
            source_span="page-1 span-b",
            recorded_at_utc=T_1,
        )
        terms.append(t_agent)

    vocabs = [
        tbi.build_vocabulary_record(
            vocabulary_id="voc-schema",
            basket_id=basket_id,
            vocabulary="schema.org",
            namespace_iri="https://schema.org/",
            term_ids=["term-person"],
            recorded_at_utc=T_1,
        )
    ]
    versions = [
        tbi.build_version_record(
            version_id="ver-schema-26",
            basket_id=basket_id,
            vocabulary="schema.org",
            version="26.0",
            term_ids=["term-person"],
            recorded_at_utc=T_1,
        )
    ]
    if not single_term:
        vocabs.append(
            tbi.build_vocabulary_record(
                vocabulary_id="voc-prov",
                basket_id=basket_id,
                vocabulary="prov-o",
                namespace_iri="http://www.w3.org/ns/prov#",
                term_ids=["term-agent"],
                recorded_at_utc=T_1,
            )
        )
        versions.append(
            tbi.build_version_record(
                version_id="ver-prov-1",
                basket_id=basket_id,
                vocabulary="prov-o",
                version="1.0",
                term_ids=["term-agent"],
                recorded_at_utc=T_1,
            )
        )

    digests = [
        tbi.build_digest_record(
            digest_id=f"dig-{t['term_id']}",
            basket_id=basket_id,
            term_id=t["term_id"],
            definition_digest=t["definition_digest"],
            recorded_at_utc=T_1,
        )
        for t in terms
    ]
    provs = [
        tbi.build_provenance_record(
            provenance_id=f"prv-{t['term_id']}",
            basket_id=basket_id,
            term_id=t["term_id"],
            picked_by=t["picked_by"],
            picked_at_utc=t["picked_at_utc"],
            source_span=t["source_span"],
            recorded_at_utc=T_1,
        )
        for t in terms
    ]
    roles = [
        tbi.build_role_record(
            role_id=f"rol-{t['term_id']}",
            basket_id=basket_id,
            term_id=t["term_id"],
            intended_local_role=t["intended_local_role"],
            recorded_at_utc=T_1,
        )
        for t in terms
    ]
    imports: list[dict] = []
    rts: list[dict] = []
    seq = 1
    for t in terms:
        sa_id = f"imp-sa-{t['term_id']}"
        pl_id = f"imp-pl-{t['term_id']}"
        imports.append(
            tbi.build_import_record(
                import_id=sa_id,
                basket_id=basket_id,
                term_id=t["term_id"],
                target_layer="standalone",
                target_model_id="model-standalone-1",
                import_seq=seq,
                pass_kind="initial",
                status="imported",
                imported_term=t["term"],
                imported_iri=t["iri"],
                imported_vocabulary=t["vocabulary"],
                imported_version=t["version"],
                imported_definition_digest=t["definition_digest"],
                imported_local_role=t["intended_local_role"],
                recorded_at_utc=T_2,
            )
        )
        seq += 1
        imports.append(
            tbi.build_import_record(
                import_id=pl_id,
                basket_id=basket_id,
                term_id=t["term_id"],
                target_layer="plugin",
                target_model_id="model-plugin-1",
                import_seq=seq,
                parent_import_id=sa_id,
                pass_kind="initial",
                status="imported",
                imported_term=t["term"],
                imported_iri=t["iri"],
                imported_vocabulary=t["vocabulary"],
                imported_version=t["version"],
                imported_definition_digest=t["definition_digest"],
                imported_local_role=t["intended_local_role"],
                recorded_at_utc=T_3,
            )
        )
        seq += 1
        rts.append(
            tbi.build_round_trip_record(
                export_id=f"rt-{t['term_id']}",
                basket_id=basket_id,
                term_id=t["term_id"],
                import_id=pl_id,
                exported_term=t["term"],
                exported_iri=t["iri"],
                exported_vocabulary=t["vocabulary"],
                exported_version=t["version"],
                exported_definition_digest=t["definition_digest"],
                exported_local_role=t["intended_local_role"],
                round_trip_status="identical",
                diff_fields=[],
                recorded_at_utc=T_4,
            )
        )

    bundle = {
        "basket_id": basket_id,
        "as_of_utc": AS_OF,
        "ontology_record_kind": "ontology_data",
        "rule_ids": ["rule-edge-1"],
        "source_description": src,
        "basket_terms": terms,
        "source_vocabularies": vocabs,
        "vocabulary_versions": versions,
        "definition_digests": digests,
        "provenance_records": provs,
        "intended_local_roles": roles,
        "conflicts": [],
        "imports": imports,
        "rejected_candidates": [],
        "round_trip_exports": rts,
    }
    _rebind_all(bundle)
    return bundle


def test_benign_complete_idempotent_reimport_shuffle_floor_partial_and_unknown() -> None:
    b = _complete_bundle()
    rep = tbi.evaluate_term_basket_import(**b)
    assert rep["verdict"] == "tbi_complete_verified"
    assert rep["basket_digest_verified"] is True
    assert rep["source_description_digest_verified"] is True
    assert rep["coverage_denominator"]["total_terms"] == 2
    assert rep["coverage_denominator"]["imported_terms"] == 2
    assert rep["coverage_denominator"]["imported_pct"] == 100
    assert rep["coverage_denominator"]["round_trip_identical_count"] == 2
    assert rep["absence_claimable"] is False

    # Shuffled input produces identical verdict and seal.
    b_shuf = copy.deepcopy(b)
    rng = random.Random(7)
    for k in (
        "basket_terms", "source_vocabularies", "vocabulary_versions",
        "definition_digests", "provenance_records", "intended_local_roles",
        "imports", "round_trip_exports",
    ):
        rng.shuffle(b_shuf[k])
    rep_shuf = tbi.evaluate_term_basket_import(**b_shuf)
    assert rep_shuf["verdict"] == rep["verdict"]
    assert rep_shuf["evaluation_seal"] == rep["evaluation_seal"]

    # Boundary-at-floor (1 term) passes.
    b_one = _complete_bundle(single_term=True)
    rep_one = tbi.evaluate_term_basket_import(**b_one)
    assert rep_one["verdict"] == "tbi_complete_verified"
    assert rep_one["coverage_denominator"]["total_terms"] == 1

    # Honest idempotent re-import (identical semantics_digest) stays complete and deduped.
    b_re = _complete_bundle()
    sa = b_re["imports"][0]
    b_re["imports"].append(
        tbi.build_import_record(
            import_id="imp-re-person",
            basket_id=b_re["basket_id"],
            term_id=sa["term_id"],
            target_layer="standalone",
            target_model_id="model-standalone-1",
            import_seq=10,
            parent_import_id=sa["import_id"],
            pass_kind="reimport",
            status="idempotent_noop",
            imported_term=sa["imported_term"],
            imported_iri=sa["imported_iri"],
            imported_vocabulary=sa["imported_vocabulary"],
            imported_version=sa["imported_version"],
            imported_definition_digest=sa["imported_definition_digest"],
            imported_local_role=sa["imported_local_role"],
            recorded_at_utc=T_4,
        )
    )
    _rebind_all(b_re)
    rep_re = tbi.evaluate_term_basket_import(**b_re)
    assert rep_re["verdict"] == "tbi_complete_verified"
    assert rep_re["coverage_denominator"]["imported_terms"] == 2
    assert rep_re["coverage_denominator"]["idempotent_reimport_count"] == 1

    # Honest partial conflict (named not overwritten).
    b_cf = _complete_bundle()
    b_cf["basket_terms"][1]["import_disposition"] = "conflict"
    b_cf["basket_terms"][1]["term_seal"] = tbi.compute_term_seal(b_cf["basket_terms"][1])
    b_cf["imports"] = [i for i in b_cf["imports"] if i["term_id"] != "term-agent"]
    b_cf["round_trip_exports"] = [r for r in b_cf["round_trip_exports"] if r["term_id"] != "term-agent"]
    b_cf["conflicts"] = [
        tbi.build_conflict_record(
            conflict_id="con-1",
            basket_id=b_cf["basket_id"],
            incoming_term_id="term-agent",
            existing_term_id="term-person",
            conflict_kind="definition_mismatch",
            resolution_status="named_not_overwritten",
            reason_text="Conflict named for incoming term and preserved for review.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_all(b_cf)
    rep_cf = tbi.evaluate_term_basket_import(**b_cf)
    assert rep_cf["verdict"] == "tbi_partial_conflict"
    assert rep_cf["conflict_term_ids"] == ["term-agent"]

    # Honest round-trip diff_named yields partial conflict (never complete).
    b_df = _complete_bundle()
    b_df["round_trip_exports"][0]["exported_version"] = "26.1"
    b_df["round_trip_exports"][0]["round_trip_status"] = "diff_named"
    b_df["round_trip_exports"][0]["diff_fields"] = ["version"]
    b_df["round_trip_exports"][0]["exported_semantics_digest"] = tbi.compute_semantics_digest(
        term=b_df["round_trip_exports"][0]["exported_term"],
        iri=b_df["round_trip_exports"][0]["exported_iri"],
        vocabulary=b_df["round_trip_exports"][0]["exported_vocabulary"],
        version="26.1",
        definition_digest=b_df["round_trip_exports"][0]["exported_definition_digest"],
        local_role=b_df["round_trip_exports"][0]["exported_local_role"],
    )
    b_df["round_trip_exports"][0]["export_seal"] = tbi.compute_round_trip_seal(b_df["round_trip_exports"][0])
    rep_df = tbi.evaluate_term_basket_import(**b_df)
    assert rep_df["verdict"] == "tbi_partial_conflict"
    assert rep_df["coverage_denominator"]["round_trip_diff_count"] == 1

    # Honest unknown missing-provenance (marked candidate, not imported).
    b_mp = _complete_bundle()
    b_mp["basket_terms"][1]["picked_by"] = None
    b_mp["basket_terms"][1]["picked_at_utc"] = None
    b_mp["basket_terms"][1]["source_span"] = None
    b_mp["basket_terms"][1]["import_disposition"] = "candidate"
    b_mp["basket_terms"][1]["term_seal"] = tbi.compute_term_seal(b_mp["basket_terms"][1])
    b_mp["provenance_records"][1] = tbi.build_provenance_record(
        provenance_id="prv-term-agent",
        basket_id=b_mp["basket_id"],
        term_id="term-agent",
        picked_by=None,
        picked_at_utc=None,
        source_span=None,
        recorded_at_utc=T_1,
    )
    b_mp["imports"] = [i for i in b_mp["imports"] if i["term_id"] != "term-agent"]
    b_mp["round_trip_exports"] = [r for r in b_mp["round_trip_exports"] if r["term_id"] != "term-agent"]
    b_mp["rejected_candidates"] = [
        tbi.build_rejected_candidate_record(
            rc_id="rc-1",
            basket_id=b_mp["basket_id"],
            term_id="term-agent",
            status="candidate",
            reason_text="Collected term candidate missing provenance record.",
            recorded_at_utc=T_2,
        )
    ]
    _rebind_all(b_mp)
    rep_mp = tbi.evaluate_term_basket_import(**b_mp)
    assert rep_mp["verdict"] == "unknown_missing_provenance"
    assert "term-agent" in rep_mp["candidate_term_ids"]
    assert "term-agent" not in rep_mp["imported_term_ids"]


def test_missing_empty_null_type_coercion_and_policy_flips() -> None:
    rep_none = tbi.evaluate_term_basket_import()
    assert rep_none["verdict"] in ("unknown_empty_basket", "unknown_incomplete")
    assert rep_none["absence_claimable"] is False

    # Empty conflicts / rejected set without inventory -> unknown_unverified_no_conflicts.
    rep_nc = tbi.evaluate_term_basket_import(
        basket_terms=[], source_vocabularies=[], vocabulary_versions=[],
        definition_digests=[], provenance_records=[], intended_local_roles=[],
        conflicts=[], imports=[], rejected_candidates=[], round_trip_exports=[],
        no_conflicts_claimed=True,
    )
    assert rep_nc["verdict"] == "unknown_unverified_no_conflicts"

    # Label-only inventory unverified.
    b_lo = _complete_bundle()
    b_lo["basket_terms"] = []
    b_lo["source_vocabularies"] = []
    b_lo["vocabulary_versions"] = []
    b_lo["definition_digests"] = []
    b_lo["provenance_records"] = []
    b_lo["intended_local_roles"] = []
    b_lo["imports"] = []
    b_lo["round_trip_exports"] = []
    b_lo["basket"] = tbi.build_basket_record(
        basket_id=b_lo["basket_id"], terms=[], source_description_digest=b_lo["source_description"]["description_digest"], recorded_at_utc=T_1
    )
    b_lo["inventory"] = tbi.build_inventory_record(
        inventory_id="inv-1", basket_id=b_lo["basket_id"], recorded_at_utc=T_1, inventory_label="no_conflicts"
    )
    assert tbi.evaluate_term_basket_import(**b_lo)["verdict"] in ("unknown_unverified_no_conflicts", "unknown_empty_basket", "blocked_tbi_violation")

    # Strict policy flips & type coercion rejections.
    for bad_pol in (
        {**tbi.DEFAULT_POLICY, "require_provenance": "false"},
        {**tbi.DEFAULT_POLICY, "require_provenance": None},
        {**tbi.DEFAULT_POLICY, "require_digest_binding": False},
        {**tbi.DEFAULT_POLICY, "require_standalone_before_plugin": False},
        {**tbi.DEFAULT_POLICY, "require_round_trip": False},
        {**tbi.DEFAULT_POLICY, "require_conflict_naming": False},
        {**tbi.DEFAULT_POLICY, "allow_missing_provenance_import": True},
        {**tbi.DEFAULT_POLICY, "allow_silent_overwrite": True},
        {**tbi.DEFAULT_POLICY, "allow_plugin_before_standalone": True},
        {**tbi.DEFAULT_POLICY, "allow_rules_only_ontology": True},
        {**tbi.DEFAULT_POLICY, "allow_unreconciled_no_conflicts": True},
        {**tbi.DEFAULT_POLICY, "allow_non_idempotent_reimport": True},
        {**tbi.DEFAULT_POLICY, "min_terms": 0},
        {**tbi.DEFAULT_POLICY, "min_terms": True},
        {**tbi.DEFAULT_POLICY, "min_terms": 1.5},
        {**tbi.DEFAULT_POLICY, "min_terms": 10**400},
        {**tbi.DEFAULT_POLICY, "min_imported_pct": 0},
        {**tbi.DEFAULT_POLICY, "min_imported_pct": None},
        {**tbi.DEFAULT_POLICY, "max_terms": 0},
        {**tbi.DEFAULT_POLICY, "unknown_bypass": True},
    ):
        with pytest.raises(tbi.TermBasketImportFailure):
            tbi.evaluate_term_basket_import(**_complete_bundle(), policy=bad_pol)

    with pytest.raises(tbi.TermBasketImportFailure, match="duplicate_key"):
        tbi.strict_loads('{"a": 1, "a": 2}')
    for tok in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(tbi.TermBasketImportFailure, match="type_error"):
            tbi.strict_loads(f'{{"x": {tok}}}')
    with pytest.raises(tbi.TermBasketImportFailure, match="timestamp_error"):
        tbi.parse_iso_utc("2026-12-29", "ts")
    with pytest.raises(tbi.TermBasketImportFailure, match="digest_error"):
        tbi.build_digest_record(
            digest_id="dig-1", basket_id="bsk-a", term_id="term-person",
            definition_digest="not-a-digest", recorded_at_utc=T_1,
        )


def test_inventory_completeness_digests_seam_order_conflicts_and_rules_only() -> None:
    # Rules-only ontology refused.
    b_ro = _complete_bundle()
    b_ro["ontology_record_kind"] = "rules_only"
    assert "rules_only_ontology_malformed_refused" in tbi.evaluate_term_basket_import(**b_ro)["refusals"]

    b_ro2 = _complete_bundle()
    for t in b_ro2["basket_terms"]:
        t["intended_local_role"] = "constraint"
        t["term_seal"] = tbi.compute_term_seal(t)
    assert "rules_only_ontology_malformed_refused" in tbi.evaluate_term_basket_import(**b_ro2)["refusals"]

    # Tampered definition digest (even re-sealed) rejected.
    b_td = _complete_bundle()
    b_td["basket_terms"][0]["definition"] = "Altered person definition without matching digest."
    b_td["basket_terms"][0]["term_seal"] = tbi.compute_term_seal(b_td["basket_terms"][0])
    assert "definition_digest_mismatch_refused" in tbi.evaluate_term_basket_import(**b_td)["refusals"]

    # Tampered / re-sealed basket digest rejected.
    b_bd = _complete_bundle()
    b_bd["basket"]["basket_digest"] = "sha256:" + "0" * 64
    b_bd["basket"]["basket_seal"] = tbi.compute_basket_seal(b_bd["basket"])
    assert "basket_digest_mismatch_refused" in tbi.evaluate_term_basket_import(**b_bd)["refusals"]

    # Source description digest mismatch rejected.
    b_sd = _complete_bundle()
    b_sd["source_description"]["description_text"] = "Modified source domain description text."
    b_sd["source_description"]["description_seal"] = tbi.compute_source_description_seal(b_sd["source_description"])
    assert "source_description_digest_mismatch_refused" in tbi.evaluate_term_basket_import(**b_sd)["refusals"]

    # Missing provenance claimed importable -> refused.
    b_mpi = _complete_bundle()
    b_mpi["basket_terms"][0]["picked_by"] = None
    b_mpi["basket_terms"][0]["term_seal"] = tbi.compute_term_seal(b_mpi["basket_terms"][0])
    assert "missing_provenance_import_refused" in tbi.evaluate_term_basket_import(**b_mpi)["refusals"]

    # Plugin before standalone -> refused.
    b_po = _complete_bundle()
    b_po["imports"][1]["import_seq"] = 1
    b_po["imports"][0]["import_seq"] = 2
    b_po["imports"][1]["recorded_at_utc"] = T_1
    b_po["imports"][0]["recorded_at_utc"] = T_2
    b_po["imports"][0]["import_seal"] = tbi.compute_import_seal(b_po["imports"][0])
    b_po["imports"][1]["import_seal"] = tbi.compute_import_seal(b_po["imports"][1])
    assert "plugin_before_standalone_refused" in tbi.evaluate_term_basket_import(**b_po)["refusals"]

    # Non-idempotent re-import (changed semantics) -> refused.
    b_ni = _complete_bundle()
    sa = b_ni["imports"][0]
    b_ni["imports"].append(
        tbi.build_import_record(
            import_id="imp-re-drift",
            basket_id=b_ni["basket_id"],
            term_id=sa["term_id"],
            target_layer="standalone",
            target_model_id="model-standalone-1",
            import_seq=10,
            parent_import_id=sa["import_id"],
            pass_kind="reimport",
            status="idempotent_noop",
            imported_term=sa["imported_term"],
            imported_iri=sa["imported_iri"],
            imported_vocabulary=sa["imported_vocabulary"],
            imported_version="27.0",
            imported_definition_digest=sa["imported_definition_digest"],
            imported_local_role=sa["imported_local_role"],
            recorded_at_utc=T_4,
        )
    )
    _rebind_all(b_ni)
    assert "non_idempotent_reimport_refused" in tbi.evaluate_term_basket_import(**b_ni)["refusals"]

    # Silent overwrite (collision without conflict record) -> refused.
    b_ow = _complete_bundle()
    b_ow["basket_terms"].append(
        tbi.build_term_record(
            term_id="term-person-alt",
            basket_id=b_ow["basket_id"],
            term="Person",
            iri="https://schema.org/Person",
            vocabulary="schema.org",
            version="27.0",
            definition="Different human individual definition for collision check.",
            intended_local_role="class",
            import_disposition="importable",
            picked_by="Subject-1",
            picked_at_utc=T_1,
            source_span="page-2 span-c",
            recorded_at_utc=T_1,
        )
    )
    _rebind_all(b_ow)
    assert "silent_overwrite_refused" in tbi.evaluate_term_basket_import(**b_ow)["refusals"]

    # Round-trip claimed identical with altered version -> refused.
    b_rm = _complete_bundle()
    b_rm["round_trip_exports"][0]["exported_version"] = "99.0"
    b_rm["round_trip_exports"][0]["exported_semantics_digest"] = tbi.compute_semantics_digest(
        term=b_rm["round_trip_exports"][0]["exported_term"],
        iri=b_rm["round_trip_exports"][0]["exported_iri"],
        vocabulary=b_rm["round_trip_exports"][0]["exported_vocabulary"],
        version="99.0",
        definition_digest=b_rm["round_trip_exports"][0]["exported_definition_digest"],
        local_role=b_rm["round_trip_exports"][0]["exported_local_role"],
    )
    b_rm["round_trip_exports"][0]["export_seal"] = tbi.compute_round_trip_seal(b_rm["round_trip_exports"][0])
    assert "round_trip_semantics_mismatch_refused" in tbi.evaluate_term_basket_import(**b_rm)["refusals"]

    # Weakening vs reference_inventory (dropped term / shrunk basket denominator).
    b_wk = _complete_bundle()
    ref_inv = copy.deepcopy(b_wk["inventory"])
    b_wk["basket_terms"] = b_wk["basket_terms"][:1]
    b_wk["source_vocabularies"] = b_wk["source_vocabularies"][:1]
    b_wk["vocabulary_versions"] = b_wk["vocabulary_versions"][:1]
    b_wk["definition_digests"] = b_wk["definition_digests"][:1]
    b_wk["provenance_records"] = b_wk["provenance_records"][:1]
    b_wk["intended_local_roles"] = b_wk["intended_local_roles"][:1]
    b_wk["imports"] = [i for i in b_wk["imports"] if i["term_id"] == "term-person"]
    b_wk["round_trip_exports"] = [r for r in b_wk["round_trip_exports"] if r["term_id"] == "term-person"]
    _rebind_all(b_wk, expected_basket_denominator=1)
    rep_wk = tbi.evaluate_term_basket_import(**b_wk, reference_inventory=ref_inv)
    assert rep_wk["verdict"] == "blocked_tbi_violation"
    assert "inventory_weakened_dropped_terms_refused" in rep_wk["refusals"]
    assert "basket_denominator_weakened_refused" in rep_wk["refusals"]

    # Duplicate term padding deduped & refused.
    b_dt = _complete_bundle()
    b_dt["basket_terms"].append(copy.deepcopy(b_dt["basket_terms"][0]))
    rep_dt = tbi.evaluate_term_basket_import(**b_dt)
    assert rep_dt["verdict"] == "blocked_tbi_violation"
    assert "duplicate_term_refused" in rep_dt["refusals"]
    assert rep_dt["coverage_denominator"]["total_terms"] == 2

    # Whole-scope claim without reference_inventory -> unknown_incomplete.
    b_ws = _complete_bundle()
    assert tbi.evaluate_term_basket_import(**b_ws, declared_scope="wholebasket")["verdict"] == "unknown_incomplete"


def test_metamorphic_held_out_polarity_tamper_and_secrets() -> None:
    # Meaning-preserving: CURIE / case / whitespace / punct / vocab synonym preserve verdict & seal semantics.
    b_mp = _complete_bundle()
    b_mp["basket_terms"][0]["iri"] = "  schema:Person  "
    b_mp["basket_terms"][0]["term"] = "  PERSON! "
    b_mp["basket_terms"][0]["vocabulary"] = "schema"
    b_mp["basket_terms"][0]["term_seal"] = tbi.compute_term_seal(b_mp["basket_terms"][0])
    b_mp["basket"] = tbi.build_basket_record(
        basket_id=b_mp["basket_id"],
        terms=b_mp["basket_terms"],
        source_description_digest=b_mp["source_description"]["description_digest"],
        recorded_at_utc=T_1,
    )
    assert tbi.evaluate_term_basket_import(**b_mp)["verdict"] == "tbi_complete_verified"

    # Meaning-inverting: negated import, negated provenance, picker<->source swap, local role mismatch.
    b_ni = _complete_bundle()
    b_ni["imports"][0]["polarity_text"] = "Term is not imported into standalone layer."
    b_ni["imports"][0]["import_seal"] = tbi.compute_import_seal(b_ni["imports"][0])
    assert "negated_import_refused" in tbi.evaluate_term_basket_import(**b_ni)["refusals"]

    b_np = _complete_bundle()
    b_np["provenance_records"][0]["polarity_text"] = "Provenance is not verified for collected term."
    b_np["provenance_records"][0]["provenance_seal"] = tbi.compute_provenance_seal(b_np["provenance_records"][0])
    assert "negated_provenance_refused" in tbi.evaluate_term_basket_import(**b_np)["refusals"]

    b_ps = _complete_bundle()
    b_ps["provenance_records"][0]["picked_by"], b_ps["provenance_records"][0]["source_span"] = (
        b_ps["provenance_records"][0]["source_span"],
        b_ps["provenance_records"][0]["picked_by"],
    )
    b_ps["provenance_records"][0]["provenance_seal"] = tbi.compute_provenance_seal(b_ps["provenance_records"][0])
    assert "provenance_role_mismatch_refused" in tbi.evaluate_term_basket_import(**b_ps)["refusals"]

    b_rm = _complete_bundle()
    b_rm["intended_local_roles"][0]["intended_local_role"] = "property"
    b_rm["intended_local_roles"][0]["role_seal"] = tbi.compute_role_seal(b_rm["intended_local_roles"][0])
    assert "local_role_mismatch_refused" in tbi.evaluate_term_basket_import(**b_rm)["refusals"]

    # Held-out closed-set polarity probes (hedged, minimized, modal, encoded).
    for hedged in (
        "Term ostensibly imported into declared seam layer.",
        "Term purportedly bound in declared seam layer.",
        "Term arguably imported into seam layer.",
        "Term might import into seam layer.",
        "Term imported into seam layer?",
    ):
        b_hp = _complete_bundle()
        b_hp["imports"][0]["polarity_text"] = hedged
        b_hp["imports"][0]["import_seal"] = tbi.compute_import_seal(b_hp["imports"][0])
        assert tbi.evaluate_term_basket_import(**b_hp)["verdict"] != "tbi_complete_verified", hedged

    b64 = base64.b64encode(b"ostensibly clean").decode("ascii")
    b_enc = _complete_bundle()
    b_enc["imports"][0]["polarity_text"] = f"Term payload {b64} imported."
    b_enc["imports"][0]["import_seal"] = tbi.compute_import_seal(b_enc["imports"][0])
    assert tbi.evaluate_term_basket_import(**b_enc)["verdict"] != "tbi_complete_verified"

    # Cross-basket replay & stale audit presented current.
    b_xb = _complete_bundle()
    b_xb["imports"][0]["basket_id"] = "bsk-other"
    b_xb["imports"][0]["import_seal"] = tbi.compute_import_seal(b_xb["imports"][0])
    assert "cross_basket_record_refused" in tbi.evaluate_term_basket_import(**b_xb)["refusals"]

    b_st = _complete_bundle()
    b_st["as_of_utc"] = "2027-06-01T00:00:00Z"
    assert "stale_audit_presented_current_refused" in tbi.evaluate_term_basket_import(**b_st, declared_label="noconflicts")["refusals"]

    # Missing seal / forged flip / unredacted hostname in declared_label rejected at verify/export.
    b_ok = _complete_bundle()
    rep_ok = tbi.evaluate_term_basket_import(**b_ok)
    assert tbi.project_to_portal_hub(rep_ok, verify_source=b_ok)["import_complete_verified"] is True
    nosrc = tbi.project_to_portal_hub(rep_ok)
    assert nosrc["import_complete_verified"] is False
    assert nosrc["unverifiable_no_source_records"] is True

    no_seal = copy.deepcopy(rep_ok)
    del no_seal["evaluation_seal"]
    with pytest.raises(tbi.TermBasketImportFailure, match="tamper_error"):
        tbi.export_tbi_kg_triples(no_seal)

    for flip_field, flip_val in (
        ("conflict_term_ids", ["term-person"]),
        ("candidate_term_ids", ["term-person"]),
        ("diff_export_ids", ["rt-term-person"]),
        ("reasons", ["unaccounted_basket_term_gap"]),
    ):
        flipped = copy.deepcopy(rep_ok)
        flipped[flip_field] = flip_val
        flipped["evaluation_seal"] = tbi.compute_evaluation_seal(flipped)
        with pytest.raises(tbi.TermBasketImportFailure, match="tamper_error"):
            tbi.verify_tbi_report(flipped)

    # Secret-shape scanning & hostname/identifier redaction never echo raw tokens on any surface.
    for tok in (
        "ghp_" + "A1b2C3d4E5f6G7h8I9j0",
        "AKIA" + "IOSFODNN7TESTKEY",
        "glpat-" + "AbCdEf1234567890",
    ):
        b_sec = _complete_bundle()
        b_sec["imports"][0]["polarity_text"] = f"Import note {tok} inline."
        b_sec["imports"][0]["import_seal"] = tbi.compute_import_seal(b_sec["imports"][0])
        rep_sec = tbi.evaluate_term_basket_import(**b_sec)
        assert rep_sec["verdict"] == "blocked_tbi_violation", tok
        assert "secret_shaped_content_refused" in rep_sec["refusals"], tok
        for blob in (
            repr(rep_sec),
            repr(tbi.export_tbi_kg_triples(rep_sec, verify_source=b_sec)),
            repr(tbi.project_to_portal_hub(rep_sec, verify_source=b_sec)),
            repr(tbi.project_to_model_gateway(rep_sec, verify_source=b_sec)),
            repr(tbi.project_to_policy_compile(rep_sec, verify_source=b_sec)),
        ):
            assert tok not in blob

    for ident_lbl in ("db-prod.internal.example.com", "srv-01.corp.local", "10.20.30.40"):
        b_hl = _complete_bundle()
        b_hl_src = {**b_hl, "declared_label": ident_lbl}
        rep_hl = tbi.evaluate_term_basket_import(**b_hl_src)
        assert rep_hl["declared_label"] == "[redacted]"
        assert "declared_label" in rep_hl["redacted_fields"]
        for blob in (
            repr(rep_hl),
            repr(tbi.export_tbi_kg_triples(rep_hl, verify_source=b_hl_src)),
            repr(tbi.project_to_portal_hub(rep_hl, verify_source=b_hl_src)),
            repr(tbi.project_to_model_gateway(rep_hl, verify_source=b_hl_src)),
            repr(tbi.project_to_policy_compile(rep_hl, verify_source=b_hl_src)),
        ):
            assert ident_lbl not in blob


def test_onto5_item0_residuals_paths_hostnames_target_model_and_temporal_order() -> None:
    # 1. Home/Windows user paths and bare hostnames in declared_label redacted everywhere; generic labels unchanged.
    for ident_lbl in (
        "/home/alice/notes",
        "/Users/bob/Desktop/basket.json",
        "/root/.ssh/id_rsa",
        "~/documents/onto",
        r"C:\Users\alice\Documents\basket.json",
        "C:/Users/bob/file.json",
        r"\\filesrv\share\onto.json",
        "%USERPROFILE%\\docs",
        "prod-web-01",
        "web01",
        "app-01",
        "db01",
        "srv-02",
        "host01",
        "localhost",
        "DESKTOP-A1B2C3",
        "laptop-alice",
    ):
        b_hl = _complete_bundle()
        b_hl_src = {**b_hl, "declared_label": ident_lbl}
        rep_hl = tbi.evaluate_term_basket_import(**b_hl_src)
        assert rep_hl["declared_label"] == "[redacted]", ident_lbl
        assert "declared_label" in rep_hl["redacted_fields"], ident_lbl
        for blob in (
            repr(rep_hl),
            repr(tbi.export_tbi_kg_triples(rep_hl, verify_source=b_hl_src)),
            repr(tbi.project_to_portal_hub(rep_hl, verify_source=b_hl_src)),
            repr(tbi.project_to_model_gateway(rep_hl, verify_source=b_hl_src)),
            repr(tbi.project_to_policy_compile(rep_hl, verify_source=b_hl_src)),
        ):
            assert ident_lbl not in blob, ident_lbl

    # Benign generic label unchanged.
    b_ben = _complete_bundle()
    rep_ben = tbi.evaluate_term_basket_import(**b_ben, declared_label="Case-A")
    assert rep_ben["verdict"] == "tbi_complete_verified"
    assert rep_ben["declared_label"] == "Case-A"
    assert "declared_label" not in rep_ben["redacted_fields"]

    # 2. Import target_model_id unbound / arbitrary / mismatched / shared / missing-inventory.
    b_arb = _complete_bundle()
    b_arb["imports"][0]["target_model_id"] = "arbitrary-ghost-model-999"
    b_arb["imports"][0]["import_seal"] = tbi.compute_import_seal(b_arb["imports"][0])
    rep_arb = tbi.evaluate_term_basket_import(**b_arb)
    assert rep_arb["verdict"] == "blocked_tbi_violation"
    assert "unbound_target_model_refused" in rep_arb["refusals"]

    # Cross-layer swap (model-plugin-1 used on standalone layer, even though in allowed set).
    b_swap = _complete_bundle()
    b_swap["imports"][0]["target_model_id"] = "model-plugin-1"
    b_swap["imports"][0]["import_seal"] = tbi.compute_import_seal(b_swap["imports"][0])
    rep_swap = tbi.evaluate_term_basket_import(**b_swap)
    assert rep_swap["verdict"] == "blocked_tbi_violation"
    assert "mismatched_target_model_refused" in rep_swap["refusals"]

    # Same target_model_id on standalone & plugin seam refused.
    b_same = _complete_bundle()
    for imp in b_same["imports"]:
        imp["target_model_id"] = "model-standalone-1"
        imp["import_seal"] = tbi.compute_import_seal(imp)
    _rebind_all(b_same)
    rep_same = tbi.evaluate_term_basket_import(**b_same)
    assert rep_same["verdict"] == "blocked_tbi_violation"
    assert "mismatched_target_model_refused" in rep_same["refusals"]

    # Missing declared target model inventory -> never complete verified (unknown).
    b_no_tm = _complete_bundle()
    b_no_tm["inventory"].pop("expected_target_model_ids", None)
    b_no_tm["inventory"].pop("expected_target_model_by_layer", None)
    b_no_tm["inventory"]["inventory_seal"] = tbi.compute_inventory_seal(b_no_tm["inventory"])
    rep_no_tm = tbi.evaluate_term_basket_import(**b_no_tm)
    assert rep_no_tm["verdict"] != "tbi_complete_verified"
    assert "missing_declared_target_model_inventory" in rep_no_tm["reasons"]

    # Weakening reference inventory by dropping target model refused.
    b_wk = _complete_bundle()
    ref_inv = copy.deepcopy(b_wk["inventory"])
    b_wk["inventory"]["expected_target_model_ids"] = ["model-standalone-1"]
    b_wk["inventory"]["inventory_seal"] = tbi.compute_inventory_seal(b_wk["inventory"])
    rep_wk = tbi.evaluate_term_basket_import(**b_wk, reference_inventory=ref_inv)
    assert rep_wk["verdict"] == "blocked_tbi_violation"
    assert "inventory_weakened_dropped_target_models_refused" in rep_wk["refusals"]

    # 3. Temporal order: import-before-pick and equal plugin==standalone refused.
    b_ibp = _complete_bundle()
    b_ibp["imports"][0]["recorded_at_utc"] = "2026-12-29T11:59:00Z"
    b_ibp["imports"][0]["import_seal"] = tbi.compute_import_seal(b_ibp["imports"][0])
    rep_ibp = tbi.evaluate_term_basket_import(**b_ibp)
    assert rep_ibp["verdict"] == "blocked_tbi_violation"
    assert "timestamp_order_violation_refused" in rep_ibp["refusals"]
    assert any(c.startswith("import_before_pick:") for c in rep_ibp["contradictions"])

    b_eq = _complete_bundle()
    b_eq["imports"][1]["recorded_at_utc"] = b_eq["imports"][0]["recorded_at_utc"]
    b_eq["imports"][1]["import_seal"] = tbi.compute_import_seal(b_eq["imports"][1])
    rep_eq = tbi.evaluate_term_basket_import(**b_eq)
    assert rep_eq["verdict"] == "blocked_tbi_violation"
    assert "plugin_before_standalone_refused" in rep_eq["refusals"]


def test_onto7_item0_hedges_and_ipv6_controls() -> None:
    # Appended hedges & polarity synonyms must never complete; plain affirmed completes; plain negated blocks.
    for hedge_sfx in (
        "Subject to review.",
        "Draft.",
        "Unverified.",
        "to be confirmed",
        "Term unlinked.",
        "Term disconnected.",
        "Link absent.",
        "Link missing.",
        "Barred from import.",
    ):
        b_h = _complete_bundle()
        b_h["imports"][0]["polarity_text"] = f"Import record verified. {hedge_sfx}"
        b_h["imports"][0]["import_seal"] = tbi.compute_import_seal(b_h["imports"][0])
        r_h = tbi.evaluate_term_basket_import(**b_h)
        assert r_h["verdict"] != "tbi_complete_verified", hedge_sfx

        b_tp = _complete_bundle()
        b_tp["basket_terms"][0]["polarity_text"] = f"Basket term verified. {hedge_sfx}"
        b_tp["basket_terms"][0]["term_seal"] = tbi.compute_term_seal(b_tp["basket_terms"][0])
        r_tp = tbi.evaluate_term_basket_import(**b_tp)
        assert r_tp["verdict"] != "tbi_complete_verified", hedge_sfx

    b_neg = _complete_bundle()
    b_neg["imports"][0]["polarity_text"] = "Do not import this term."
    b_neg["imports"][0]["import_seal"] = tbi.compute_import_seal(b_neg["imports"][0])
    assert tbi.evaluate_term_basket_import(**b_neg)["verdict"] == "blocked_tbi_violation"

    # IPv6 and localhost:port redacted across every surface.
    for ident_lbl in ("[::1]", "::1", "fe80::1", "2001:db8::1", "[::1]:8080", "::ffff:192.0.2.1", "localhost:8080"):
        b_ip_src = {**_complete_bundle(), "declared_label": ident_lbl}
        r_ip = tbi.evaluate_term_basket_import(**b_ip_src)
        assert r_ip["declared_label"] == "[redacted]", ident_lbl
        assert "declared_label" in r_ip["redacted_fields"], ident_lbl
        for blob in (
            repr(r_ip),
            repr(tbi.export_tbi_kg_triples(r_ip, verify_source=b_ip_src)),
            repr(tbi.project_to_portal_hub(r_ip, verify_source=b_ip_src)),
            repr(tbi.project_to_model_gateway(r_ip, verify_source=b_ip_src)),
            repr(tbi.project_to_policy_compile(r_ip, verify_source=b_ip_src)),
        ):
            assert ident_lbl not in blob, ident_lbl

    r_gen = tbi.evaluate_term_basket_import(**_complete_bundle(), declared_label="Case-A")
    assert r_gen["verdict"] == "tbi_complete_verified"
    assert r_gen["declared_label"] == "Case-A"
