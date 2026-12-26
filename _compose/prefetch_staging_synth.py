"""Synthetic generic-label fixture generator for Strata #5 DAG lookahead / prefetch staging."""

from __future__ import annotations

from typing import Any

from _compose import prefetch_staging as ps

AS_OF_UTC = "2026-12-26T12:00:00Z"
FRESH_TS = "2026-12-26T11:45:00Z"
STALE_TS = "2026-12-20T00:00:00Z"

DIG_A = "sha256:" + ("1" * 64)
DIG_B = "sha256:" + ("2" * 64)


def make_prefetch_staging_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering all required Strata #5 Item 2 scenarios."""
    steps_paying = [
        ps.build_step_spec(
            step_id="step-next-a",
            step_index=1,
            is_next_step=True,
            declared_needs=["conn-subject-1", "conn-subject-2", "conn-subject-3", "conn-subject-4", "conn-subject-5"],
            allowed_export_surface="internal_pipe",
            confinement_scope="workspace_read",
        )
    ]
    items_paying = [
        ps.build_staging_item(
            item_id=f"item-a-{i}",
            target_step_id="step-next-a",
            resource_ref=f"conn-subject-{i}",
            size_bytes=4096,
            staging_ms=15,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=True,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            source_surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-a",
        )
        for i in range(1, 6)
    ]

    steps_waste = [
        ps.build_step_spec(
            step_id="step-next-b",
            step_index=1,
            is_next_step=True,
            declared_needs=["conn-w-1", "conn-w-2", "conn-w-3", "conn-w-4", "conn-w-5", "conn-w-6"],
            allowed_export_surface="internal_pipe",
            confinement_scope="workspace_read",
        )
    ]
    items_waste = [
        ps.build_staging_item(
            item_id=f"item-b-{i}",
            target_step_id="step-next-b",
            resource_ref=f"conn-w-{i}",
            size_bytes=2048,
            staging_ms=12,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=(i == 1),
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            source_surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-b",
        )
        for i in range(1, 7)
    ]

    steps_stale = [
        ps.build_step_spec(
            step_id="step-mount-c",
            step_index=1,
            is_next_step=True,
            declared_needs=["mount-c-1", "mount-c-2", "mount-c-3", "mount-c-4", "mount-c-5"],
            allowed_export_surface="internal_pipe",
            confinement_scope="workspace_read",
        )
    ]
    items_stale = [
        ps.build_staging_item(
            item_id="item-c-1",
            target_step_id="step-mount-c",
            resource_ref="mount-c-1",
            size_bytes=4096,
            staging_ms=20,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=True,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            source_surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-c",
        ),
        ps.build_staging_item(
            item_id="item-c-2",
            target_step_id="step-mount-c",
            resource_ref="mount-c-2",
            size_bytes=4096,
            staging_ms=20,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_B,
            used=True,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            declared_label="fresh",
            source_surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-c",
        ),
        ps.build_staging_item(
            item_id="item-c-3",
            target_step_id="step-mount-c",
            resource_ref="mount-c-3",
            size_bytes=4096,
            staging_ms=20,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=True,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=STALE_TS,
            declared_label="latest",
            source_surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-c",
        ),
        ps.build_staging_item(
            item_id="item-c-4",
            target_step_id="step-mount-c",
            resource_ref="mount-c-4",
            size_bytes=4096,
            staging_ms=20,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=False,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            source_surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-c",
        ),
        ps.build_staging_item(
            item_id="item-c-5",
            target_step_id="step-mount-c",
            resource_ref="mount-c-5",
            size_bytes=4096,
            staging_ms=20,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=False,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            source_surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-c",
        ),
    ]

    steps_undeclared = [
        ps.build_step_spec(
            step_id="step-next-d",
            step_index=1,
            is_next_step=True,
            declared_needs=[],
            allowed_export_surface="internal_pipe",
            confinement_scope="workspace_read",
            declared_label="prefetchable",
        )
    ]
    items_undeclared = [
        ps.build_staging_item(
            item_id="item-d-1",
            target_step_id="step-next-d",
            resource_ref="undeclared-res-1",
            size_bytes=1024,
            staging_ms=10,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=True,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            declared_label="prefetchable",
            source_surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-d",
        )
    ]

    steps_chunked = [
        ps.build_step_spec(
            step_id="step-mount-e",
            step_index=1,
            is_next_step=True,
            declared_needs=[f"chunk-e-{i}" for i in range(1, 6)],
            allowed_export_surface="internal_pipe",
            confinement_scope="workspace_read",
        )
    ]
    items_chunked = [
        ps.build_staging_item(
            item_id=f"item-e-{i}",
            target_step_id="step-mount-e",
            resource_ref=f"chunk-e-{i}",
            size_bytes=20_000,
            staging_ms=25,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=True,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            source_surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-e",
        )
        for i in range(1, 6)
    ]

    unsealed_item = ps.build_staging_item(
        item_id="item-f-1",
        target_step_id="step-mount-f",
        resource_ref="mount-f-1",
        size_bytes=1024,
        staging_ms=10,
        digest_at_stage=DIG_A,
        digest_at_use=DIG_A,
        used=True,
        export_surface="internal_pipe",
        confinement_scope="workspace_read",
        recorded_at_utc=FRESH_TS,
        declared_label="verified",
        source_surface="knowledge_mount_prefetch",
        fleet_id="fleet-gov-1",
        recipe_id="recipe-case-f",
    )
    del unsealed_item["item_seal"]

    steps_unsealed = [
        ps.build_step_spec(
            step_id="step-mount-f",
            step_index=1,
            is_next_step=True,
            declared_needs=[f"mount-f-{i}" for i in range(1, 6)],
            allowed_export_surface="internal_pipe",
            confinement_scope="workspace_read",
        )
    ]
    items_unsealed = [unsealed_item] + [
        ps.build_staging_item(
            item_id=f"item-f-{i}",
            target_step_id="step-mount-f",
            resource_ref=f"mount-f-{i}",
            size_bytes=1024,
            staging_ms=10,
            digest_at_stage=DIG_A,
            digest_at_use=DIG_A,
            used=True,
            export_surface="internal_pipe",
            confinement_scope="workspace_read",
            recorded_at_utc=FRESH_TS,
            source_surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            recipe_id="recipe-case-f",
        )
        for i in range(2, 6)
    ]

    return {
        "schema": "gov_core.prefetch_staging_manifest/1",
        "case_id": "Case-PrefetchStaging-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-gov-1",
        "notes": "Synthetic generic-label fixture for DAG lookahead / prefetch staging (Strata #5).",
        "cases": [
            {
                "case_id": "case-a-dag-next-step-paying",
                "recipe_id": "recipe-case-a",
                "recipe_class": "class-dag-read",
                "surface": "dag_runner_lookahead",
                "steps": steps_paying,
                "staging_items": items_paying,
            },
            {
                "case_id": "case-b-unused-waste-disabled",
                "recipe_id": "recipe-case-b",
                "recipe_class": "class-dag-read",
                "surface": "dag_runner_lookahead",
                "steps": steps_waste,
                "staging_items": items_waste,
            },
            {
                "case_id": "case-c-stale-staged-discarded",
                "recipe_id": "recipe-case-c",
                "recipe_class": "class-knowledge-mount",
                "surface": "knowledge_mount_prefetch",
                "steps": steps_stale,
                "staging_items": items_stale,
            },
            {
                "case_id": "case-d-undeclared-needs-stage-nothing",
                "recipe_id": "recipe-case-d",
                "recipe_class": "class-dag-read",
                "surface": "dag_runner_lookahead",
                "steps": steps_undeclared,
                "staging_items": items_undeclared,
                "declared_label": "prefetchable",
            },
            {
                "case_id": "case-e-chunked-fast-path-paying",
                "recipe_id": "recipe-case-e",
                "recipe_class": "class-knowledge-mount",
                "surface": "knowledge_mount_prefetch",
                "steps": steps_chunked,
                "staging_items": items_chunked,
                "ingestion_bytes": 100_000,
            },
            {
                "case_id": "case-f-unsealed-item-never-hit",
                "recipe_id": "recipe-case-f",
                "recipe_class": "class-knowledge-mount",
                "surface": "knowledge_mount_prefetch",
                "steps": steps_unsealed,
                "staging_items": items_unsealed,
            },
        ],
    }
