"""Synthetic generic-label fixture generator for raw session recall (stdlib only)."""

from __future__ import annotations

from typing import Any


def make_session_recall_manifest() -> dict[str, Any]:
    """Return synthetic fixture covering (a) multi-executor verbatim recall+context, (b) secret held whole, (c) no_hits, (d) post-index edit stale+refresh."""
    return {
        "schema": "mem_core.session_recall_manifest/1",
        "case_id": "CASE-A-SESSION-RECALL",
        "notes": "Synthetic generic-label fixture for raw session recall (zero summarization at ingest).",
        "sessions": [
            {
                "session_id": "Case-A-S1",
                "executor": "Executor-1",
                "labels": ["clean"],
                "turns": [
                    {
                        "turn_index": 0,
                        "timestamp": "2026-12-10T09:00:00Z",
                        "role": "user",
                        "text": "Review retry timeout behavior on Subject-1 before approving Case-A.",
                    },
                    {
                        "turn_index": 1,
                        "timestamp": "2026-12-10T09:02:00Z",
                        "role": "assistant",
                        "text": "Dissenting observation: fallback buffer delayed stall detection on Node-2 during Case-A.",
                    },
                    {
                        "turn_index": 2,
                        "timestamp": "2026-12-10T09:04:00Z",
                        "role": "user",
                        "text": "Preserve raw passage verbatim without summarizing this dissent.",
                    },
                ],
            },
            {
                "session_id": "Case-A-S2",
                "executor": "Executor-2",
                "labels": ["clean", "public"],
                "turns": [
                    {
                        "turn_index": 0,
                        "timestamp": "2026-12-11T11:00:00Z",
                        "role": "assistant",
                        "text": "Confirmed Case-A reproduction on Subject-1 using bounded queue depth.",
                    },
                    {
                        "turn_index": 1,
                        "timestamp": "2026-12-11T11:03:00Z",
                        "role": "assistant",
                        "text": "Case-A trace accidentally included access_token=placeholder_synth_value_99 in log.",
                    },
                ],
            },
        ],
        "queries": [
            {
                "query_id": "q_case_a_dissent",
                "query": "Case-A",
                "context_before": 1,
                "context_after": 1,
                "limit": 10,
            },
            {
                "query_id": "q_no_hits",
                "query": "unmentioned_quartz_token",
                "context_before": 0,
                "context_after": 0,
                "limit": 10,
            },
        ],
        "post_index_edit": {
            "session_id": "Case-A-S3",
            "executor": "Executor-3",
            "labels": ["clean"],
            "turns": [
                {
                    "turn_index": 0,
                    "timestamp": "2026-12-12T08:00:00Z",
                    "role": "user",
                    "text": "Follow-up delta on Subject-1 after initial Case-A index snapshot.",
                }
            ],
        },
        "promotion_evidence": {
            "query_id": "q_case_a_dissent",
            "memory_id": "MEM-SR-001",
            "statement": "Preserve fallback buffer dissent notes during Case-A review before queue tuning.",
        },
    }
