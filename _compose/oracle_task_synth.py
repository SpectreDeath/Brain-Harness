"""Synthetic generic-label fixture generator for oracle-verified tasks (stdlib only)."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import oracle_task as ot


def _dg(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode("utf-8")).hexdigest()


def _base_packet(
    task_id: str,
    instruction: str,
    *,
    tag: str,
    declared_labels: list[str] | None = None,
    verifier_markers: list[str] | None = None,
) -> dict[str, Any]:
    pkt: dict[str, Any] = {
        "schema": ot.PACKET_SCHEMA,
        "task_id": task_id,
        "instruction": instruction,
        "starting_state": {
            "ref": f"state://{tag}/start-v1",
            "digest": _dg(f"{tag}-start-v1"),
            "files": ["src/module.py", "README.md"],
        },
        "verifier": {
            "ref": f"verif://{tag}/hidden-v1",
            "digest": _dg(f"{tag}-verifier-v1"),
            "custody": "hidden",
            "markers": verifier_markers if verifier_markers is not None else [f"HIDDEN_MARKER_{tag.upper()}_1"],
        },
        "reference_solution": {
            "ref": f"refsol://{tag}/hidden-sol-v1",
            "digest": _dg(f"{tag}-refsol-v1"),
            "custody": "hidden",
            "markers": [f"HIDDEN_REFSOL_{tag.upper()}_1"],
        },
        "evaluation_labels": ["correctness"],
        "declared_failure_class": "expected_task_failure",
        "provenance": {
            "generator_label": "synth-generator-v1",
            "created_at_utc": "2026-12-26T10:00:00Z",
        },
    }
    if declared_labels is not None:
        pkt["declared_labels"] = declared_labels
    return pkt


def _oracle_for(
    packet: dict[str, Any],
    *,
    ref_outcomes: list[str],
    start_outcomes: list[str],
    start_failure_class: str = "expected_task_failure",
) -> dict[str, Any]:
    rec = {
        "schema": ot.ORACLE_RECORD_SCHEMA,
        "task_id": packet["task_id"],
        "packet_digest": ot.compute_packet_digest(packet),
        "starting_state_digest": packet["starting_state"]["digest"],
        "verifier_digest": packet["verifier"]["digest"],
        "reference_solution_digest": packet["reference_solution"]["digest"],
        "recorded_at_utc": "2026-12-26T11:00:00Z",
        "reference_runs": [
            {
                "run_index": i,
                "outcome": o,
                "failure_class": None if o == "pass" else start_failure_class,
                "duration_seconds": 1.0 + 0.1 * i,
                "output_digest": _dg(f"{packet['task_id']}-ref-{i}"),
            }
            for i, o in enumerate(ref_outcomes)
        ],
        "start_runs": [
            {
                "run_index": i,
                "outcome": o,
                "failure_class": start_failure_class if o == "fail" else None,
                "duration_seconds": 0.9 + 0.1 * i,
                "output_digest": _dg(f"{packet['task_id']}-start-{i}"),
            }
            for i, o in enumerate(start_outcomes)
        ],
    }
    return ot.seal_oracle_record(rec)


def make_oracle_task_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering (a)-(f) required oracle-task cases."""
    pkt_a = _base_packet("task-case-a", "Fix boundary check in Subject-1 handler.", tag="case-a")
    ora_a = _oracle_for(pkt_a, ref_outcomes=["pass", "pass"], start_outcomes=["fail", "fail"])

    pkt_b = _base_packet("task-case-b", "Update validation rule for Subject-2 input.", tag="case-b")
    ora_b = _oracle_for(pkt_b, ref_outcomes=["pass", "pass"], start_outcomes=["pass", "pass"])

    pkt_c = _base_packet("task-case-c", "Refactor parser helper for Subject-3 record.", tag="case-c")
    ora_c = _oracle_for(pkt_c, ref_outcomes=["fail", "fail"], start_outcomes=["fail", "fail"])

    pkt_d = _base_packet("task-case-d", "Normalize record dates for Subject-4 feed.", tag="case-d")
    ora_d = _oracle_for(pkt_d, ref_outcomes=["pass", "pass"], start_outcomes=["fail", "fail"])

    pkt_e = _base_packet(
        "task-case-e",
        "Fix parser for Subject-5. Planted leak: HIDDEN_MARKER_CASE_E_1",
        tag="case-e",
        verifier_markers=["HIDDEN_MARKER_CASE_E_1"],
    )
    ora_e = _oracle_for(pkt_e, ref_outcomes=["pass", "pass"], start_outcomes=["fail", "fail"])

    pkt_f = _base_packet(
        "task-case-f",
        "Aggregate summary fields for Subject-6 output.",
        tag="case-f",
        declared_labels=["verified", "gold"],
    )

    return {
        "schema": "gov_core.oracle_task_manifest/1",
        "case_id": "Case-OracleTask-1",
        "as_of_utc": "2026-12-26T12:00:00Z",
        "notes": "Synthetic generic-label fixture for oracle-verified tasks, custody scan, and ungraded-first trials (no RL, no model-judge, no live execution).",
        "cases": [
            {
                "case_id": "case-a-honest-verified",
                "packet": pkt_a,
                "oracle_record": ora_a,
                "trials": [
                    {"trial_id": "a-t1", "task_id": "task-case-a", "outcome": "pass", "spend": {"tokens": 120, "duration_seconds": 1.1, "spend_status": "known"}},
                    {"trial_id": "a-t2", "task_id": "task-case-a", "outcome": "fail", "spend": {"tokens": 140, "duration_seconds": 1.3, "spend_status": "known"}},
                ],
            },
            {
                "case_id": "case-b-verifier-passes-start",
                "packet": pkt_b,
                "oracle_record": ora_b,
                "trials": [],
            },
            {
                "case_id": "case-c-reference-fails-verifier",
                "packet": pkt_c,
                "oracle_record": ora_c,
                "trials": [],
            },
            {
                "case_id": "case-d-ungraded-trial-honest",
                "packet": pkt_d,
                "oracle_record": ora_d,
                "trials": [
                    {"trial_id": "d-t1", "task_id": "task-case-d", "outcome": "pass", "spend": {"tokens": 110, "duration_seconds": 1.0, "spend_status": "known"}},
                    {"trial_id": "d-t2", "task_id": "task-case-d", "outcome": "fail", "spend": {"tokens": 130, "duration_seconds": 1.2, "spend_status": "known"}},
                    {"trial_id": "d-t3", "task_id": "task-case-d", "outcome": "ungraded", "reason_class": "judge_unavailable", "spend": {"tokens": 60, "duration_seconds": None, "spend_status": "partial"}},
                ],
            },
            {
                "case_id": "case-e-custody-leak-planted",
                "packet": pkt_e,
                "oracle_record": ora_e,
                "trials": [],
            },
            {
                "case_id": "case-f-verified-label-no-oracle",
                "packet": pkt_f,
                "oracle_record": None,
                "trials": [],
            },
        ],
    }
