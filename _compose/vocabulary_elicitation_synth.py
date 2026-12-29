"""Deterministic offline fixture synthesizer for Onto #1 vocabulary-first elicitation.

All records use generic Subject-1/Case-A labels only (zero real names, secrets,
or live LLM/registry/editor probes). Written as LF-normalized JSON so SHA-256
fixture bindings in ``connections.json`` are reproducible across platforms.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import vocabulary_elicitation as vel

MANIFEST_SCHEMA = "portal_core.vocabulary_elicitation_manifest/1"
CASE_ID = "Case-VocabularyElicitation-1"
AS_OF = "2026-12-29T19:00:00Z"
T_1 = "2026-12-29T18:30:00Z"
T_2 = "2026-12-29T18:35:00Z"
T_3 = "2026-12-29T18:40:00Z"
DESC_TEXT = "Domain description covers Case-A agent record and Subject-1 provenance trail."


def _base_case(
    *,
    run_id: str,
    surface: str = "portal_hub",
    with_picks: bool = True,
    with_ambiguity: bool = False,
    resolve_ambiguity: bool = False,
) -> dict[str, Any]:
    desc = vel.build_description_record(
        description_id="desc-1",
        run_id=run_id,
        text=DESC_TEXT,
        recorded_at_utc=T_1,
    )
    dd = desc["description_digest"]
    s1_txt = "Case-A agent record"
    s2_txt = "Subject-1 provenance trail"
    s1_start = DESC_TEXT.index(s1_txt)
    s2_start = DESC_TEXT.index(s2_txt)
    spans = [
        vel.build_span_record(
            span_id="span-1", run_id=run_id, description_id="desc-1", description_digest=dd,
            start_offset=s1_start, end_offset=s1_start + len(s1_txt), span_text=s1_txt, recorded_at_utc=T_1,
        ),
        vel.build_span_record(
            span_id="span-2", run_id=run_id, description_id="desc-1", description_digest=dd,
            start_offset=s2_start, end_offset=s2_start + len(s2_txt), span_text=s2_txt, recorded_at_utc=T_1,
        ),
    ]
    concepts = [
        vel.build_concept_record(
            concept_id="concept-1", run_id=run_id, span_id="span-1", description_digest=dd,
            label="Agent Record", recorded_at_utc=T_1,
        ),
        vel.build_concept_record(
            concept_id="concept-2", run_id=run_id, span_id="span-2", description_digest=dd,
            label="Provenance Trail", recorded_at_utc=T_1,
        ),
    ]
    vocabs = [
        vel.build_vocabulary_record(
            vocabulary_id="vocab-1", run_id=run_id, vocabulary_name="Schema Core",
            term_ids=["term-agent-1", "term-prov-alt"], rule_ids=["rule-edge-1"], recorded_at_utc=T_1,
        ),
        vel.build_vocabulary_record(
            vocabulary_id="vocab-2", run_id=run_id, vocabulary_name="PROV Core",
            term_ids=["term-prov-1"], recorded_at_utc=T_1,
        ),
    ]
    cands = [
        vel.build_candidate_record(
            candidate_id="cand-1", run_id=run_id, span_id="span-1", concept_id="concept-1",
            vocabulary_id="vocab-1", term_id="term-agent-1", surface_text=s1_txt,
            description_digest=dd, recorded_at_utc=T_2,
        ),
        vel.build_candidate_record(
            candidate_id="cand-2", run_id=run_id, span_id="span-2", concept_id="concept-2",
            vocabulary_id="vocab-2", term_id="term-prov-1", surface_text=s2_txt,
            description_digest=dd, recorded_at_utc=T_2,
        ),
    ]
    picks: list[dict[str, Any]] = []
    if with_picks:
        picks = [
            vel.build_pick_record(
                pick_id="pick-1", run_id=run_id, candidate_id="cand-1", concept_id="concept-1",
                vocabulary_id="vocab-1", term_id="term-agent-1", description_digest=dd,
                rationale_text="Human picker adopted term-agent-1 from span-1 provenance.", recorded_at_utc=T_3,
            ),
            vel.build_pick_record(
                pick_id="pick-2", run_id=run_id, candidate_id="cand-2", concept_id="concept-2",
                vocabulary_id="vocab-2", term_id="term-prov-1", description_digest=dd,
                rationale_text="Human picker adopted term-prov-1 from span-2 provenance.", recorded_at_utc=T_3,
            ),
        ]
    ambig: list[dict[str, Any]] = []
    if with_ambiguity:
        cands.append(
            vel.build_candidate_record(
                candidate_id="cand-3", run_id=run_id, span_id="span-2", concept_id="concept-2",
                vocabulary_id="vocab-1", term_id="term-prov-alt", surface_text=s2_txt,
                description_digest=dd, recorded_at_utc=T_2,
            )
        )
        if resolve_ambiguity and with_picks:
            ambig.append(
                vel.build_ambiguous_item_record(
                    ambiguous_id="ambig-1", run_id=run_id, concept_id="concept-2",
                    candidate_ids=["cand-2", "cand-3"], vocabulary_ids=["vocab-1", "vocab-2"],
                    description_digest=dd, resolution_status="resolved",
                    resolution_rationale="Ambiguity resolved by explicit human pick-2 selection.",
                    resolved_pick_id="pick-2", recorded_at_utc=T_3,
                )
            )
        else:
            ambig.append(
                vel.build_ambiguous_item_record(
                    ambiguous_id="ambig-1", run_id=run_id, concept_id="concept-2",
                    candidate_ids=["cand-2", "cand-3"], vocabulary_ids=["vocab-1", "vocab-2"],
                    description_digest=dd, resolution_status="queued", recorded_at_utc=T_3,
                )
            )
    inv = _build_inv(run_id, desc, spans, concepts, vocabs, cands, ambig, picks)
    return {
        "run_id": run_id,
        "surface": surface,
        "inventory": inv,
        "description": desc,
        "spans": spans,
        "concepts": concepts,
        "vocabularies": vocabs,
        "candidate_terms": cands,
        "ambiguous_queue": ambig,
        "pick_records": picks,
    }


def _build_inv(
    run_id: str,
    desc: dict[str, Any],
    spans: list[dict[str, Any]],
    concepts: list[dict[str, Any]],
    vocabs: list[dict[str, Any]],
    cands: list[dict[str, Any]],
    ambig: list[dict[str, Any]],
    picks: list[dict[str, Any]],
) -> dict[str, Any]:
    return vel.build_inventory_record(
        inventory_id="inv-1",
        run_id=run_id,
        recorded_at_utc=T_1,
        expected_description_id=desc["description_id"],
        expected_span_ids=[s["span_id"] for s in spans],
        expected_concept_ids=[c["concept_id"] for c in concepts],
        expected_vocabulary_ids=[v["vocabulary_id"] for v in vocabs],
        expected_candidate_ids=[c["candidate_id"] for c in cands],
        expected_ambiguous_ids=[a["ambiguous_id"] for a in ambig],
        expected_pick_ids=[p["pick_id"] for p in picks],
    )


def make_vocabulary_elicitation_manifest() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    # 1. Honest complete verified (all concepts adopted by explicit human picks).
    cases.append(_base_case(run_id="run-a-complete-verified", surface="portal_hub"))

    # 2. Honest complete verified with resolved ambiguity queue.
    cases.append(
        _base_case(
            run_id="run-b-complete-ambiguity-resolved",
            surface="portal_hub",
            with_picks=True,
            with_ambiguity=True,
            resolve_ambiguity=True,
        )
    )

    # 3. Partial: unpicked candidates remain (proposer data never auto-adopted).
    cases.append(_base_case(run_id="run-c-partial-unpicked-candidates", surface="model_gateway", with_picks=False))

    # 4. Partial: unresolved ambiguity queued alongside one explicit pick.
    c_d = _base_case(
        run_id="run-d-partial-ambiguous-queued",
        surface="model_gateway",
        with_picks=True,
        with_ambiguity=True,
        resolve_ambiguity=False,
    )
    c_d["pick_records"] = [c_d["pick_records"][0]]
    c_d["inventory"] = _build_inv(
        c_d["run_id"], c_d["description"], c_d["spans"], c_d["concepts"],
        c_d["vocabularies"], c_d["candidate_terms"], c_d["ambiguous_queue"], c_d["pick_records"],
    )
    cases.append(c_d)

    # 5. Unknown empty candidates (never "no vocabulary fits").
    c_e = _base_case(run_id="run-e-unknown-empty-candidates", surface="portal_hub", with_picks=False)
    c_e["candidate_terms"] = []
    c_e["inventory"] = _build_inv(
        c_e["run_id"], c_e["description"], c_e["spans"], c_e["concepts"],
        c_e["vocabularies"], c_e["candidate_terms"], c_e["ambiguous_queue"], c_e["pick_records"],
    )
    cases.append(c_e)

    # 6. Unknown stale elicitation (description edited after candidate extraction).
    c_f = _base_case(run_id="run-f-unknown-stale-description", surface="model_gateway", with_picks=True)
    c_f["description"]["text"] = DESC_TEXT + " Edited domain sentence."
    c_f["description"]["description_seal"] = vel.compute_description_seal(c_f["description"])
    cases.append(c_f)

    # 7. Blocked: rules-only ontology record (malformed) + auto-adopted candidate without pick.
    c_g = _base_case(run_id="run-g-blocked-rules-only-and-autoadopt", surface="policy_compile", with_picks=False)
    c_g["vocabularies"].append(
        vel.build_vocabulary_record(
            vocabulary_id="vocab-rules-only",
            run_id=c_g["run_id"],
            vocabulary_name="Rules Only Ontology",
            record_kind="rules_only",
            term_ids=[],
            rule_ids=["rule-only-1"],
            recorded_at_utc=T_1,
        )
    )
    c_g["candidate_terms"][0]["auto_adopted"] = True
    c_g["candidate_terms"][0]["candidate_seal"] = vel.compute_candidate_seal(c_g["candidate_terms"][0])
    c_g["inventory"] = _build_inv(
        c_g["run_id"], c_g["description"], c_g["spans"], c_g["concepts"],
        c_g["vocabularies"], c_g["candidate_terms"], c_g["ambiguous_queue"], c_g["pick_records"],
    )
    cases.append(c_g)

    # 8. Blocked: proposer role swapped into picker + negated pick adoption rationale.
    c_h = _base_case(run_id="run-h-blocked-roleswap-and-negated-pick", surface="policy_compile", with_picks=True)
    c_h["pick_records"][0]["picker_role"] = "proposer"
    c_h["pick_records"][0]["pick_seal"] = vel.compute_pick_seal(c_h["pick_records"][0])
    c_h["pick_records"][1]["rationale_text"] = "Do not adopt this term."
    c_h["pick_records"][1]["pick_seal"] = vel.compute_pick_seal(c_h["pick_records"][1])
    cases.append(c_h)

    return {
        "schema": MANIFEST_SCHEMA,
        "case_id": CASE_ID,
        "as_of_utc": AS_OF,
        "node_id": "repo-a1",
        "notes": "Offline Onto #1 fixture with generic labels only (no live LLM/registry/editor/embedding probes).",
        "cases": cases,
    }


def write_fixture(path: Path) -> Path:
    data = make_vocabulary_elicitation_manifest()
    raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path
