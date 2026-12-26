"""Synthetic generic-label fixture generator for Strata #6 monotonic anti-replay sequence guard."""

from __future__ import annotations

from typing import Any

from _compose import sync_sequence as ss

AS_OF_UTC = "2026-12-26T12:00:00Z"
ISSUED_UTC = "2026-12-26T11:30:00Z"

HASH_1 = "sha256:" + ("1" * 64)
HASH_2 = "sha256:" + ("2" * 64)
HASH_3 = "sha256:" + ("3" * 64)
HASH_ALT = "sha256:" + ("9" * 64)


def make_sync_sequence_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering all required Strata #6 Item 2 scenarios."""
    mount_state = ss.build_guard_state(
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        last_accepted_sequence=5,
        last_accepted_hash=HASH_2,
        last_accepted_artifact_id="art-mount-v5",
        recorded_versions=[
            {"sequence": 3, "content_hash": HASH_1, "artifact_id": "art-mount-v3"},
            {"sequence": 5, "content_hash": HASH_2, "artifact_id": "art-mount-v5"},
        ],
        updated_at_utc=ISSUED_UTC,
    )
    profile_state = ss.build_guard_state(
        channel="chan-profile-a",
        surface="residency_profile",
        fleet_id="fleet-gov-1",
        last_accepted_sequence=5,
        last_accepted_hash=HASH_2,
        last_accepted_artifact_id="art-profile-v5",
        recorded_versions=[
            {"sequence": 3, "content_hash": HASH_1, "artifact_id": "art-profile-v3"},
            {"sequence": 5, "content_hash": HASH_2, "artifact_id": "art-profile-v5"},
        ],
        updated_at_utc=ISSUED_UTC,
    )

    return {
        "schema": "gov_core.sync_sequence_manifest/1",
        "case_id": "Case-SyncSequence-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for monotonic anti-replay sequence guard (Strata #6).",
        "cases": [
            {
                "case_id": "case-a-forward-accept",
                "channel": "chan-mount-a",
                "surface": "knowledge_image_mount",
                "prior_state": mount_state,
                "artifacts": [
                    ss.build_artifact_record(
                        artifact_id="art-mount-v6",
                        channel="chan-mount-a",
                        sequence=6,
                        content_hash=HASH_3,
                        issued_at_utc=ISSUED_UTC,
                        source_surface="knowledge_image_mount",
                        fleet_id="fleet-gov-1",
                    )
                ],
            },
            {
                "case_id": "case-b-replay-refused",
                "channel": "chan-mount-a",
                "surface": "knowledge_image_mount",
                "prior_state": mount_state,
                "artifacts": [
                    ss.build_artifact_record(
                        artifact_id="art-mount-v5-replay",
                        channel="chan-mount-a",
                        sequence=5,
                        content_hash=HASH_2,
                        issued_at_utc=ISSUED_UTC,
                        declared_label="latest",
                        source_surface="knowledge_image_mount",
                        fleet_id="fleet-gov-1",
                    )
                ],
            },
            {
                "case_id": "case-c-downgrade-refused",
                "channel": "chan-profile-a",
                "surface": "residency_profile",
                "prior_state": profile_state,
                "artifacts": [
                    ss.build_artifact_record(
                        artifact_id="art-profile-v4-old",
                        channel="chan-profile-a",
                        sequence=4,
                        content_hash=HASH_1,
                        issued_at_utc=ISSUED_UTC,
                        declared_label="current",
                        source_surface="residency_profile",
                        fleet_id="fleet-gov-1",
                    )
                ],
            },
            {
                "case_id": "case-d-equal-seq-diff-hash-conflict",
                "channel": "chan-mount-a",
                "surface": "knowledge_image_mount",
                "prior_state": mount_state,
                "artifacts": [
                    ss.build_artifact_record(
                        artifact_id="art-mount-v5-conflict",
                        channel="chan-mount-a",
                        sequence=5,
                        content_hash=HASH_ALT,
                        issued_at_utc=ISSUED_UTC,
                        declared_label="verified",
                        source_surface="knowledge_image_mount",
                        fleet_id="fleet-gov-1",
                    )
                ],
            },
            {
                "case_id": "case-e-explicit-rollback-recorded",
                "channel": "chan-profile-a",
                "surface": "residency_profile",
                "prior_state": profile_state,
                "rollback_requests": [
                    ss.build_rollback_request(
                        rollback_id="rb-profile-to-v3",
                        channel="chan-profile-a",
                        target_sequence=3,
                        target_hash=HASH_1,
                        reason="operator-selected-known-good-profile-v3",
                        explicit_version_selection=True,
                        requested_at_utc=ISSUED_UTC,
                        source_surface="residency_profile",
                        fleet_id="fleet-gov-1",
                    )
                ],
            },
            {
                "case_id": "case-f-missing-sequence-unknown",
                "channel": "chan-profile-a",
                "surface": "residency_profile",
                "prior_state": profile_state,
                "artifacts": [
                    ss.build_artifact_record(
                        artifact_id="art-profile-noseq",
                        channel="chan-profile-a",
                        sequence=None,
                        content_hash=HASH_3,
                        issued_at_utc=ISSUED_UTC,
                        declared_label="latest",
                        source_surface="residency_profile",
                        fleet_id="fleet-gov-1",
                    )
                ],
            },
        ],
    }
