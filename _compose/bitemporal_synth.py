"""Synthetic generic-label fixture generator for bi-temporal KG edges (stdlib only)."""

from __future__ import annotations

from typing import Any


def make_bitemporal_manifest() -> dict[str, Any]:
    """Generic fixture covering (a) valid 2020-2023 learned 2024, (b) conflict->gated invalidation, (c) unknown valid_at, (d) no auto-invalidation."""
    return {
        "schema": "kg_core.bitemporal_manifest/1",
        "snapshot_id": "snap-case-a-bitemporal",
        "as_of_export_utc": "2025-06-01T00:00:00Z",
        "events": [
            # (a) valid 2020-2023, learned in 2024
            {
                "label": "ingest-a-valid-2020-2023-learned-2024",
                "op": "ingest",
                "system_now_utc": "2024-01-01T00:00:00Z",
                "edge": {
                    "edge_id": "edge-a1",
                    "subject": "Subject-1",
                    "predicate": "assigned_to_case",
                    "object": "Case-A",
                    "valid_at": "2020-01-01T00:00:00Z",
                    "invalid_at": "2023-01-01T00:00:00Z",
                    "invalid_at_state": "bounded",
                    "source_ref": "src-alpha",
                    "episode_id": "ep-101",
                },
            },
            # (b) / (d) contradiction arrives: bare newer edge coexists as conflict until gated invalidation
            {
                "label": "ingest-b1-initial",
                "op": "ingest",
                "system_now_utc": "2024-02-01T00:00:00Z",
                "edge": {
                    "edge_id": "edge-b1",
                    "subject": "Subject-2",
                    "predicate": "status_in_case",
                    "object": "state-1",
                    "valid_at": "2024-02-01T00:00:00Z",
                    "invalid_at_state": "open",
                    "source_ref": "src-beta-1",
                    "episode_id": "ep-201",
                    "claimed_status": "current",
                },
            },
            {
                "label": "ingest-b2-contradiction-coexists",
                "op": "ingest",
                "system_now_utc": "2024-06-01T00:00:00Z",
                "edge": {
                    "edge_id": "edge-b2",
                    "subject": "Subject-2",
                    "predicate": "status_in_case",
                    "object": "state-2",
                    "valid_at": "2024-06-01T00:00:00Z",
                    "invalid_at_state": "open",
                    "source_ref": "src-beta-2",
                    "episode_id": "ep-202",
                },
                "capture_as": "before_invalidation",
            },
            # Gated invalidation resolves conflict without deleting edge-b1
            {
                "label": "invalidate-b1-gated",
                "op": "invalidate",
                "request": {
                    "edge_id": "edge-b1",
                    "reason_class": "contradiction_resolved",
                    "evidence_ref": "ev-review-2024",
                    "superseding_edge_id": "edge-b2",
                    "invalid_at": "2024-06-01T00:00:00Z",
                    "system_now_utc": "2024-08-01T00:00:00Z",
                },
                "capture_as": "after_invalidation",
            },
            # (c) unknown valid_at edge: NEVER dated by created_at
            {
                "label": "ingest-c-unknown-valid-at",
                "op": "ingest",
                "system_now_utc": "2024-05-01T00:00:00Z",
                "edge": {
                    "edge_id": "edge-c1",
                    "subject": "Subject-3",
                    "predicate": "observed_note",
                    "object": "Case-A",
                    "valid_at": None,
                    "source_ref": "src-gamma",
                    "episode_id": None,
                },
            },
        ],
        "as_of_queries": [
            {"query_id": "a_valid_2021", "axis": "valid", "as_of": "2021-06-01T00:00:00Z", "subject": "Subject-1"},
            {"query_id": "a_known_2021", "axis": "known", "as_of": "2021-06-01T00:00:00Z", "subject": "Subject-1"},
            {"query_id": "a_known_2025", "axis": "known", "as_of": "2025-06-01T00:00:00Z", "subject": "Subject-1"},
            {"query_id": "a_valid_2025", "axis": "valid", "as_of": "2025-06-01T00:00:00Z", "subject": "Subject-1"},
            {"query_id": "b_conflict_coexists", "axis": "known", "as_of": "2024-07-01T00:00:00Z", "subject": "Subject-2", "snapshot_ref": "before_invalidation"},
            {"query_id": "b_known_before_inv", "axis": "known", "as_of": "2024-07-01T00:00:00Z", "subject": "Subject-2", "snapshot_ref": "after_invalidation"},
            {"query_id": "b_known_after_inv", "axis": "known", "as_of": "2024-09-01T00:00:00Z", "subject": "Subject-2", "snapshot_ref": "after_invalidation"},
            {"query_id": "c_valid_unknown", "axis": "valid", "as_of": "2024-06-01T00:00:00Z", "subject": "Subject-3"},
        ],
        "corroboration_checks": [
            {
                "check_id": "subject_2_active_support",
                "subject": "Subject-2",
                "predicate": "status_in_case",
                "as_of_valid_t": "2024-09-01T00:00:00Z",
                "as_of_known_t": "2024-09-01T00:00:00Z",
            }
        ],
    }
