"""Synthetic generic fixture builder for Synthadoc #6 ingest scope gate + truncation provenance.

Pure-stdlib, offline records only, generic labels (Subject-1/Case-A style),
zero external code/text copied.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from _compose import ingest_scope_gate as isg

AS_OF = "2026-12-29T17:00:00Z"
T_1 = "2026-12-29T16:10:00Z"
T_2 = "2026-12-29T16:20:00Z"
T_3 = "2026-12-29T16:30:00Z"
NODE_ID = "repo-a1"


def _purpose(run_id: str, purpose_id: str = "purp-1") -> dict[str, Any]:
    return isg.build_purpose_record(
        purpose_id=purpose_id,
        run_id=run_id,
        recorded_at_utc=T_1,
        purpose_text="Ingest Case-A architecture notes and system specs.",
        in_scope_domains=["architecture", "specs"],
        out_of_scope_domains=["cooking", "sports_trivia"],
    )


def make_ingest_scope_gate_manifest() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    # Case A: honest complete (create + update with prior_digest, empty skip/flag/truncation).
    rid_a = "run-a-complete-verified"
    pa = _purpose(rid_a, "purp-a")
    ex_a = isg.build_target_page_record(
        page_id="page-a-existing", run_id=rid_a, page_state="reviewed", reviewed=True,
        domain_tag="architecture", content_digest=isg.compute_content_digest("Reviewed Case-A baseline."),
        modified_at_utc=T_1,
    )
    sa1 = isg.build_source_record(
        source_id="src-a1", run_id=rid_a, source_kind="document", domain_tag="architecture",
        content="Subject-1 design note for Case-A module boundary.", ingested_at_utc=T_1,
    )
    sa2 = isg.build_source_record(
        source_id="src-a2", run_id=rid_a, source_kind="spec", domain_tag="specs",
        content="Subject-2 update to Case-A interface spec.", ingested_at_utc=T_1,
    )
    cases.append(
        {
            "run_id": rid_a,
            "surface": "portal_hub",
            "declared_label": "complete_ingest",
            "purpose": pa,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-a", run_id=rid_a, recorded_at_utc=T_1,
                expected_source_ids=["src-a1", "src-a2"],
                expected_existing_page_ids=["page-a-existing"],
                expected_derived_page_ids=["page-a-new"],
                expected_derived_claim_ids=["claim-a1"],
            ),
            "sources": [sa1, sa2],
            "existing_pages": [ex_a],
            "decisions": [
                isg.build_decision_record(
                    decision_id="dec-a1", run_id=rid_a, source_id="src-a1",
                    purpose_id=pa["purpose_id"], purpose_digest=pa["purpose_digest"],
                    decision="create", target_page_id="page-a-new",
                    rationale_text="Source matches declared architecture scope.", recorded_at_utc=T_2,
                ),
                isg.build_decision_record(
                    decision_id="dec-a2", run_id=rid_a, source_id="src-a2",
                    purpose_id=pa["purpose_id"], purpose_digest=pa["purpose_digest"],
                    decision="update", target_page_id="page-a-existing",
                    prior_digest=ex_a["content_digest"],
                    rationale_text="Source extends reviewed Case-A baseline.", recorded_at_utc=T_2,
                ),
            ],
            "derived_pages": [
                isg.build_derived_page_record(
                    page_id="page-a-new", run_id=rid_a, source_ids=["src-a1"], page_state="active",
                    domain_tag="architecture", content="Derived summary for Case-A module boundary.",
                    recorded_at_utc=T_3, truncated=False,
                )
            ],
            "derived_claims": [
                isg.build_derived_claim_record(
                    claim_id="claim-a1", run_id=rid_a, page_id="page-a-new", source_ids=["src-a1"],
                    claim_text="Module boundary is declared explicitly.",
                    recorded_at_utc=T_3, truncated=False,
                )
            ],
        }
    )

    # Case B: honest skip (with reason class) + flag (conflict moves target to contradicted).
    rid_b = "run-b-skipped-and-flagged"
    pb = _purpose(rid_b, "purp-b")
    ex_b = isg.build_target_page_record(
        page_id="page-b-reviewed", run_id=rid_b, page_state="reviewed", reviewed=True,
        domain_tag="architecture", content_digest=isg.compute_content_digest("Reviewed Case-B invariant."),
        modified_at_utc=T_1,
    )
    sb1 = isg.build_source_record(
        source_id="src-b-skip", run_id=rid_b, source_kind="note", domain_tag="cooking",
        content="Off-domain recipe notes for sourdough starter.", ingested_at_utc=T_1,
    )
    sb2 = isg.build_source_record(
        source_id="src-b-flag", run_id=rid_b, source_kind="document", domain_tag="architecture",
        content="Draft conflicts with reviewed Case-B invariant.", ingested_at_utc=T_1,
    )
    cases.append(
        {
            "run_id": rid_b,
            "surface": "portal_hub",
            "purpose": pb,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-b", run_id=rid_b, recorded_at_utc=T_1,
                expected_source_ids=["src-b-skip", "src-b-flag"],
                expected_existing_page_ids=["page-b-reviewed"],
                expected_skipped_source_ids=["src-b-skip"],
                expected_flagged_source_ids=["src-b-flag"],
                expected_derived_page_ids=["page-b-reviewed"],
            ),
            "sources": [sb1, sb2],
            "existing_pages": [ex_b],
            "decisions": [
                isg.build_decision_record(
                    decision_id="dec-b1", run_id=rid_b, source_id="src-b-skip",
                    purpose_id=pb["purpose_id"], purpose_digest=pb["purpose_digest"],
                    decision="skip", reason_class="off_domain",
                    rationale_text="Cooking domain is outside declared purpose.", recorded_at_utc=T_2,
                ),
                isg.build_decision_record(
                    decision_id="dec-b2", run_id=rid_b, source_id="src-b-flag",
                    purpose_id=pb["purpose_id"], purpose_digest=pb["purpose_digest"],
                    decision="flag", conflict_class="reviewed_content_conflict",
                    target_page_id="page-b-reviewed", target_new_state="contradicted",
                    rationale_text="Conflict flagged so reviewed page stays intact.", recorded_at_utc=T_2,
                ),
            ],
            "derived_pages": [
                isg.build_derived_page_record(
                    page_id="page-b-reviewed", run_id=rid_b, source_ids=["src-b-flag"], page_state="contradicted",
                    domain_tag="architecture", content="Preserved reviewed page marked contradicted.",
                    prior_digest=ex_b["content_digest"], recorded_at_utc=T_3, truncated=False,
                )
            ],
            "derived_claims": [],
        }
    )

    # Case C: honest truncation provenance inherited by derived page & claim.
    rid_c = "run-c-truncated-inherited"
    pc = _purpose(rid_c, "purp-c")
    full_c = "Subject-3 long architecture specification truncated at byte cap."
    cap_c = 28
    sc1 = isg.build_source_record(
        source_id="src-c1", run_id=rid_c, source_kind="document", domain_tag="architecture",
        content=full_c[:cap_c], original_size=len(full_c.encode("utf-8")),
        size_cap=cap_c, kept_range=[0, cap_c], truncated=True, ingested_at_utc=T_1,
    )
    cases.append(
        {
            "run_id": rid_c,
            "surface": "model_gateway",
            "policy": {"size_cap": cap_c},
            "purpose": pc,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-c", run_id=rid_c, recorded_at_utc=T_1,
                expected_source_ids=["src-c1"],
                expected_truncated_source_ids=["src-c1"],
                expected_derived_page_ids=["page-c1"],
                expected_derived_claim_ids=["claim-c1"],
            ),
            "sources": [sc1],
            "existing_pages": [],
            "decisions": [
                isg.build_decision_record(
                    decision_id="dec-c1", run_id=rid_c, source_id="src-c1",
                    purpose_id=pc["purpose_id"], purpose_digest=pc["purpose_digest"],
                    decision="create", target_page_id="page-c1",
                    rationale_text="Source matches scope with cap provenance carried.", recorded_at_utc=T_2,
                )
            ],
            "derived_pages": [
                isg.build_derived_page_record(
                    page_id="page-c1", run_id=rid_c, source_ids=["src-c1"], page_state="active",
                    domain_tag="architecture", content="Excerpt derived from capped source.",
                    recorded_at_utc=T_3, truncated=True, truncated_source_ids=["src-c1"],
                )
            ],
            "derived_claims": [
                isg.build_derived_claim_record(
                    claim_id="claim-c1", run_id=rid_c, page_id="page-c1", source_ids=["src-c1"],
                    claim_text="Claim inherits truncation flag from source.",
                    recorded_at_utc=T_3, truncated=True, truncated_source_ids=["src-c1"],
                )
            ],
        }
    )

    # Case D: partial (source present with no decision record).
    rid_d = "run-d-partial-undecided"
    pd = _purpose(rid_d, "purp-d")
    sd1 = isg.build_source_record(
        source_id="src-d1", run_id=rid_d, source_kind="document", domain_tag="architecture",
        content="Case-D source awaiting scope decision.", ingested_at_utc=T_1,
    )
    cases.append(
        {
            "run_id": rid_d,
            "surface": "portal_hub",
            "purpose": pd,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-d", run_id=rid_d, recorded_at_utc=T_1,
                expected_source_ids=["src-d1"],
            ),
            "sources": [sd1],
            "existing_pages": [],
            "decisions": [],
            "derived_pages": [],
            "derived_claims": [],
        }
    )

    # Case E: unknown (missing purpose scope).
    rid_e = "run-e-unknown-missing-purpose"
    se1 = isg.build_source_record(
        source_id="src-e1", run_id=rid_e, source_kind="note", domain_tag="architecture",
        content="Case-E note without declared purpose.", ingested_at_utc=T_1,
    )
    cases.append(
        {
            "run_id": rid_e,
            "surface": "portal_hub",
            "purpose": None,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-e", run_id=rid_e, recorded_at_utc=T_1,
                expected_source_ids=["src-e1"],
            ),
            "sources": [se1],
            "existing_pages": [],
            "decisions": [],
            "derived_pages": [],
            "derived_claims": [],
        }
    )

    # Case F: unknown (empty source set, never complete).
    rid_f = "run-f-unknown-empty-sources"
    pf = _purpose(rid_f, "purp-f")
    cases.append(
        {
            "run_id": rid_f,
            "surface": "portal_hub",
            "purpose": pf,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-f", run_id=rid_f, recorded_at_utc=T_1,
                expected_source_ids=[],
            ),
            "sources": [],
            "existing_pages": [],
            "decisions": [],
            "derived_pages": [],
            "derived_claims": [],
        }
    )

    # Case G: blocked (off-domain create + conflict overwrite + update missing prior_digest + completeness label).
    rid_g = "run-g-blocked-offdomain-conflict"
    pg = _purpose(rid_g, "purp-g")
    ex_g = isg.build_target_page_record(
        page_id="page-g-reviewed", run_id=rid_g, page_state="reviewed", reviewed=True,
        domain_tag="architecture", content_digest=isg.compute_content_digest("Reviewed Case-G baseline."),
        modified_at_utc=T_1,
    )
    sg1 = isg.build_source_record(
        source_id="src-g1", run_id=rid_g, source_kind="document", domain_tag="cooking",
        content="Off-domain cooking note wrongly marked create.", ingested_at_utc=T_1,
    )
    sg2 = isg.build_source_record(
        source_id="src-g2", run_id=rid_g, source_kind="spec", domain_tag="specs",
        content="Update proposal conflicts with reviewed Case-G baseline.", ingested_at_utc=T_1,
    )
    cases.append(
        {
            "run_id": rid_g,
            "surface": "policy_compile",
            "declared_label": "complete_ingest",
            "purpose": pg,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-g", run_id=rid_g, recorded_at_utc=T_1,
                expected_source_ids=["src-g1", "src-g2"],
                expected_existing_page_ids=["page-g-reviewed"],
            ),
            "sources": [sg1, sg2],
            "existing_pages": [ex_g],
            "decisions": [
                isg.build_decision_record(
                    decision_id="dec-g1", run_id=rid_g, source_id="src-g1",
                    purpose_id=pg["purpose_id"], purpose_digest=pg["purpose_digest"],
                    decision="create", target_page_id="page-g-bad",
                    rationale_text="Attempted create of cooking source.", recorded_at_utc=T_2,
                ),
                isg.build_decision_record(
                    decision_id="dec-g2", run_id=rid_g, source_id="src-g2",
                    purpose_id=pg["purpose_id"], purpose_digest=pg["purpose_digest"],
                    decision="update", target_page_id="page-g-reviewed",
                    prior_digest=None,
                    rationale_text="Attempted silent update of reviewed page.", recorded_at_utc=T_2,
                ),
            ],
            "derived_pages": [],
            "derived_claims": [],
        }
    )

    # Case H: blocked (derived page & claim drop inherited truncation + completeness claim on truncated lineage).
    rid_h = "run-h-blocked-truncation-dropped"
    ph = _purpose(rid_h, "purp-h")
    full_h = "Case-H capped architecture source exceeding byte cap limit."
    cap_h = 20
    sh1 = isg.build_source_record(
        source_id="src-h1", run_id=rid_h, source_kind="document", domain_tag="architecture",
        content=full_h[:cap_h], original_size=len(full_h.encode("utf-8")),
        size_cap=cap_h, kept_range=[0, cap_h], truncated=True, ingested_at_utc=T_1,
    )
    cases.append(
        {
            "run_id": rid_h,
            "surface": "policy_compile",
            "policy": {"size_cap": cap_h},
            "declared_label": "complete",
            "purpose": ph,
            "inventory": isg.build_inventory_record(
                inventory_id="inv-h", run_id=rid_h, recorded_at_utc=T_1,
                expected_source_ids=["src-h1"],
                expected_truncated_source_ids=["src-h1"],
                expected_derived_page_ids=["page-h1"],
                expected_derived_claim_ids=["claim-h1"],
            ),
            "sources": [sh1],
            "existing_pages": [],
            "decisions": [
                isg.build_decision_record(
                    decision_id="dec-h1", run_id=rid_h, source_id="src-h1",
                    purpose_id=ph["purpose_id"], purpose_digest=ph["purpose_digest"],
                    decision="create", target_page_id="page-h1",
                    rationale_text="Created derived page from capped source.", recorded_at_utc=T_2,
                )
            ],
            "derived_pages": [
                isg.build_derived_page_record(
                    page_id="page-h1", run_id=rid_h, source_ids=["src-h1"], page_state="active",
                    domain_tag="architecture", content="Derived page falsely marked untruncated.",
                    recorded_at_utc=T_3, truncated=False, truncated_source_ids=[],
                )
            ],
            "derived_claims": [
                isg.build_derived_claim_record(
                    claim_id="claim-h1", run_id=rid_h, page_id="page-h1", source_ids=["src-h1"],
                    claim_text="Derived claim falsely marked untruncated.",
                    recorded_at_utc=T_3, truncated=False, truncated_source_ids=[],
                )
            ],
        }
    )

    return {
        "schema": "portal_core.ingest_scope_manifest/1",
        "case_id": "Case-IngestScopeGate-1",
        "as_of_utc": AS_OF,
        "node_id": NODE_ID,
        "notes": "Synthetic generic fixture for Synthadoc #6 ingest scope gate + truncation provenance (offline records only, zero external code/text).",
        "cases": cases,
    }


def write_fixture(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(make_ingest_scope_gate_manifest(), indent=2, ensure_ascii=False) + "\n"
    dest.write_text(text, encoding="utf-8", newline="\n")
    return dest


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "harness-portal-hub" / "fixtures" / "ingest_scope_gate_manifest.json"
    print(write_fixture(out))
