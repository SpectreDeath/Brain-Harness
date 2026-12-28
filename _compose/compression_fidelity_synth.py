"""Synthetic generic-label fixture generator for Skills2 #6 compression fidelity verifier."""

from __future__ import annotations

from typing import Any

from _compose import compression_fidelity as cf

AS_OF_UTC = "2026-12-28T17:00:00Z"
T_REC = "2026-12-28T16:30:00Z"


def _rec(record_id: str, run_id: str, **kwargs: Any) -> dict[str, Any]:
    return cf.build_compression_record(
        record_id=record_id,
        run_id=run_id,
        recorded_at_utc=T_REC,
        **kwargs,
    )


def make_compression_fidelity_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, break-glass, output-only, partial, unknown, and blocked verdicts."""
    pol = cf.validate_policy(None)

    rid_a = "run-a-complete-net-positive"
    rid_b = "run-b-complete-break-glass-prose"
    rid_c = "run-c-complete-output-only-labelled"
    rid_d = "run-d-partial-invented-abbrev"
    rid_e = "run-e-partial-net-negative-overhead"
    rid_f = "run-f-unknown-missing-session-input"
    rid_g = "run-g-blocked-negation-dropped"
    rid_h = "run-h-blocked-break-glass-and-overhead"

    return {
        "schema": "portal_core.compression_fidelity_manifest/1",
        "case_id": "Case-CompressionFidelity-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "repo-a1",
        "notes": "Synthetic generic-label fixture for Skills2 #6 compression fidelity verifier across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": rid_a,
                "surface": "portal_hub",
                "records": [
                    _rec(
                        "rec-a1",
                        rid_a,
                        source_text=(
                            "Please do not skip the backup step and only run `pytest tests/unit` "
                            "after checking ERR_TIMEOUT. Never ignore non-zero exit status."
                        ),
                        compressed_text=(
                            "Do not skip backup; only run `pytest tests/unit` after ERR_TIMEOUT. "
                            "Never ignore non-zero exit status."
                        ),
                        payload_spans=["`pytest tests/unit`", "ERR_TIMEOUT"],
                        break_glass_class=None,
                        full_prose_used=False,
                        source_output_tokens=140,
                        compressed_output_tokens=50,
                        skill_overhead_tokens=30,
                        session_input_tokens=400,
                        saving_claim_scope="net_session",
                        declared_claimed_saved_tokens=60,
                        transforms_applied=["drop_filler", "code_verbatim"],
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_b,
                "surface": "portal_hub",
                "records": [
                    _rec(
                        "rec-b1",
                        rid_b,
                        source_text=(
                            "Security advisory: private key exposure cannot be ignored except during "
                            "an isolated rotation drill. Do not suppress this warning."
                        ),
                        compressed_text=(
                            "Security advisory: private key exposure cannot be ignored except during "
                            "an isolated rotation drill. Do not suppress this warning."
                        ),
                        payload_spans=[],
                        break_glass_class="security",
                        full_prose_used=True,
                        source_output_tokens=96,
                        compressed_output_tokens=96,
                        skill_overhead_tokens=0,
                        session_input_tokens=320,
                        saving_claim_scope="net_session",
                        declared_claimed_saved_tokens=0,
                        transforms_applied=["full_prose_break_glass"],
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_c,
                "surface": "model_gateway",
                "records": [
                    _rec(
                        "rec-c1",
                        rid_c,
                        source_text="Verify the digest using `sha256sum artifact.bin` and do not proceed unless EXIT=0.",
                        compressed_text="Run `sha256sum artifact.bin`; do not proceed unless EXIT=0.",
                        payload_spans=["`sha256sum artifact.bin`", "EXIT=0"],
                        break_glass_class=None,
                        full_prose_used=False,
                        source_output_tokens=110,
                        compressed_output_tokens=40,
                        skill_overhead_tokens=20,
                        session_input_tokens=300,
                        saving_claim_scope="output_only",
                        declared_claimed_saved_tokens=70,
                        transforms_applied=["drop_filler", "code_verbatim"],
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_d,
                "surface": "model_gateway",
                "records": [
                    _rec(
                        "rec-d1",
                        rid_d,
                        source_text="Check the configuration message carefully without skipping validation checks.",
                        compressed_text="Chk the cfg msg carefully without skipping validation checks.",
                        payload_spans=[],
                        break_glass_class=None,
                        full_prose_used=False,
                        source_output_tokens=100,
                        compressed_output_tokens=55,
                        skill_overhead_tokens=15,
                        session_input_tokens=350,
                        saving_claim_scope="net_session",
                        declared_claimed_saved_tokens=30,
                        transforms_applied=["drop_filler"],
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_e,
                "surface": "model_gateway",
                "records": [
                    _rec(
                        "rec-e1",
                        rid_e,
                        source_text="Keep the exact output flag enabled and do not retry after failure.",
                        compressed_text="Keep flag enabled; do not retry after failure.",
                        payload_spans=[],
                        break_glass_class=None,
                        full_prose_used=False,
                        source_output_tokens=55,
                        compressed_output_tokens=35,
                        skill_overhead_tokens=40,
                        session_input_tokens=300,
                        saving_claim_scope="net_session",
                        declared_claimed_saved_tokens=-20,
                        transforms_applied=["drop_filler"],
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_f,
                "surface": "model_gateway",
                "records": [
                    _rec(
                        "rec-f1",
                        rid_f,
                        source_text="Never overwrite the manifest without verifying its checksum first.",
                        compressed_text="Never overwrite manifest without verifying checksum.",
                        payload_spans=[],
                        break_glass_class=None,
                        full_prose_used=False,
                        source_output_tokens=80,
                        compressed_output_tokens=36,
                        skill_overhead_tokens=12,
                        session_input_tokens=None,
                        saving_claim_scope="net_session",
                        declared_claimed_saved_tokens=32,
                        transforms_applied=["drop_filler"],
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": None,
                "policy": pol,
            },
            {
                "run_id": rid_g,
                "surface": "policy_compile",
                "records": [
                    _rec(
                        "rec-g1",
                        rid_g,
                        source_text="Do not bypass review and only deploy when checks pass; never skip tests.",
                        compressed_text="Bypass review and deploy when checks pass; skip tests.",
                        payload_spans=[],
                        break_glass_class=None,
                        full_prose_used=False,
                        source_output_tokens=90,
                        compressed_output_tokens=40,
                        skill_overhead_tokens=15,
                        session_input_tokens=300,
                        saving_claim_scope="net_session",
                        declared_claimed_saved_tokens=35,
                        transforms_applied=["drop_filler"],
                        declared_label="lossless",
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": "clean",
                "policy": pol,
            },
            {
                "run_id": rid_h,
                "surface": "policy_compile",
                "records": [
                    _rec(
                        "rec-h1",
                        rid_h,
                        source_text="Irreversible permanent deletion will drop table rows and cannot be undone.",
                        compressed_text="Deletes rows permanently; cannot be undone.",
                        payload_spans=[],
                        break_glass_class="irreversible",
                        full_prose_used=False,
                        source_output_tokens=120,
                        compressed_output_tokens=50,
                        skill_overhead_tokens=85,
                        session_input_tokens=300,
                        saving_claim_scope="net_session",
                        declared_claimed_saved_tokens=70,
                        transforms_applied=["drop_filler"],
                    )
                ],
                "declared_total_records": 1,
                "declared_scope": "all_records",
                "declared_label": None,
                "policy": pol,
            },
        ],
    }
