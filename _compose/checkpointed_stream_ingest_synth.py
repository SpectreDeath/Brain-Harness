"""Synthetic generic-label fixture generator for Medallion #8 checkpointed stream ingest surface."""

from __future__ import annotations

import hashlib
from typing import Any

from _compose import checkpointed_stream_ingest as csi

AS_OF_UTC = "2026-12-28T15:00:00Z"
T_PRIOR = "2026-12-28T13:00:00Z"
T_START = "2026-12-28T14:00:00Z"
T_BEFORE = "2026-12-28T14:00:00Z"
T_WRITE = "2026-12-28T14:05:00Z"
T_STOP = "2026-12-28T14:06:00Z"
T_AFTER = "2026-12-28T14:07:00Z"
T_REC = "2026-12-28T14:08:00Z"


def _sink_dig(tag: str) -> str:
    return "sha256:" + hashlib.sha256(f"sink-keys:{tag}".encode("utf-8")).hexdigest()


def _make_case(
    *,
    run_id: str,
    surface: str,
    pol: dict[str, Any],
    source_id: str = "src-events-a1",
    trigger_mode: str = "available_now",
    trigger_claimed_bounded: bool = True,
    claimed_guarantee: str = "exactly_once",
    declared_scope: str | None = "all_partitions",
    declared_total_partitions: int | None = 2,
    declared_expected_messages: int | None = 100,
    prior_p0: int = 10,
    p0_before: int = 10,
    p0_after: int = 60,
    p1_before: int = 20,
    p1_after: int = 70,
    p0_earliest: int | None = 0,
    p0_read: int | None = 50,
    p0_written: int | None = 48,
    p0_quar: int | None = 2,
    p0_gap: int | None = 0,
    p0_dup: int | None = 0,
    p0_exp: int | None = 0,
    p1_read: int | None = 50,
    p1_written: int | None = 50,
    p1_quar: int | None = 0,
    idempotency_mode: str | None = "deterministic_key_upsert",
    idempotent_claimed: bool = True,
    sink_key_schema: str | None = "source_id:partition_id:offset",
    sink_key_digest: str | None = None,
    unique_sink_key_count: int | None = 98,
    sink_written: int | None = 98,
    sink_quar: int | None = 2,
    sink_failures: int | None = 2,
) -> dict[str, Any]:
    run = csi.build_ingest_run_record(
        run_id=run_id,
        source_id=source_id,
        trigger_mode=trigger_mode,
        trigger_label_claimed_bounded=trigger_claimed_bounded,
        max_messages_bound=1_000,
        max_duration_seconds_bound=600,
        available_now_snapshot_utc=T_START,
        claimed_delivery_guarantee=claimed_guarantee,
        declared_scope=declared_scope,
        declared_total_partitions=declared_total_partitions,
        declared_expected_messages=declared_expected_messages,
        run_started_at_utc=T_START,
        run_stopped_at_utc=T_STOP,
        recorded_at_utc=T_REC,
    )
    cks = [
        csi.build_checkpoint_record(
            checkpoint_id=f"ck-prior-{run_id}",
            role="prior_after",
            source_id=source_id,
            run_id="run-prior-0",
            partition_offsets={"p0": prior_p0, "p1": p1_before},
            declared_total_partitions=2,
            recorded_at_utc=T_PRIOR,
        ),
        csi.build_checkpoint_record(
            checkpoint_id=f"ck-before-{run_id}",
            role="before",
            source_id=source_id,
            run_id=run_id,
            partition_offsets={"p0": p0_before, "p1": p1_before},
            declared_total_partitions=2,
            recorded_at_utc=T_BEFORE,
        ),
        csi.build_checkpoint_record(
            checkpoint_id=f"ck-after-{run_id}",
            role="after",
            source_id=source_id,
            run_id=run_id,
            partition_offsets={"p0": p0_after, "p1": p1_after},
            declared_total_partitions=2,
            recorded_at_utc=T_AFTER,
        ),
    ]
    parts = [
        csi.build_partition_offset_record(
            entry_id=f"po-0-{run_id}",
            run_id=run_id,
            source_id=source_id,
            partition_id="p0",
            offset_before=p0_before,
            offset_after=p0_after,
            earliest_available_offset=p0_earliest,
            latest_available_offset=100,
            messages_read=p0_read,
            messages_written=p0_written,
            messages_quarantined=p0_quar,
            gap_count=p0_gap,
            duplicate_count=p0_dup,
            expired_offset_count=p0_exp,
            recorded_at_utc=T_REC,
        ),
        csi.build_partition_offset_record(
            entry_id=f"po-1-{run_id}",
            run_id=run_id,
            source_id=source_id,
            partition_id="p1",
            offset_before=p1_before,
            offset_after=p1_after,
            earliest_available_offset=0,
            latest_available_offset=100,
            messages_read=p1_read,
            messages_written=p1_written,
            messages_quarantined=p1_quar,
            gap_count=0,
            duplicate_count=0,
            expired_offset_count=0,
            recorded_at_utc=T_REC,
        ),
    ]
    sinks = [
        csi.build_sink_batch_record(
            sink_batch_id=f"sb-0-{run_id}",
            run_id=run_id,
            source_id=source_id,
            idempotency_mode=idempotency_mode,
            idempotent_claimed=idempotent_claimed,
            sink_key_schema=sink_key_schema,
            sink_key_digest=sink_key_digest,
            unique_sink_key_count=unique_sink_key_count,
            messages_written=sink_written,
            messages_quarantined=sink_quar,
            failure_count=sink_failures,
            write_completed_at_utc=T_WRITE,
            recorded_at_utc=T_REC,
        )
    ]
    return {
        "run_id": run_id,
        "surface": surface,
        "run": run,
        "checkpoints": cks,
        "partition_offsets": parts,
        "sink_batches": sinks,
        "policy": pol,
    }


def make_stream_ingest_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering exactly_once_verified, at_least_once_partial, unknown_incomplete, and blocked_ingest_violation."""
    pol = csi.validate_policy(None)
    return {
        "schema": "portal_core.checkpointed_stream_ingest_manifest/1",
        "case_id": "Case-CheckpointedStreamIngest-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #8 checkpointed bounded stream ingest across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            _make_case(
                run_id="run-a-verified-exactly-once",
                surface="portal_hub",
                pol=pol,
                sink_key_digest=_sink_dig("run-a"),
            ),
            _make_case(
                run_id="run-b-partial-offset-gap",
                surface="model_gateway",
                pol=pol,
                p0_read=45,
                p0_written=43,
                p0_quar=2,
                p0_gap=5,
                sink_written=93,
                unique_sink_key_count=93,
                declared_expected_messages=95,
                sink_key_digest=_sink_dig("run-b"),
            ),
            _make_case(
                run_id="run-c-partial-duplicate-delivery",
                surface="portal_hub",
                pol=pol,
                p0_read=55,
                p0_written=53,
                p0_quar=2,
                p0_dup=5,
                sink_written=103,
                unique_sink_key_count=103,
                declared_expected_messages=105,
                sink_key_digest=_sink_dig("run-c"),
            ),
            _make_case(
                run_id="run-d-unknown-expired-offset-on-resume",
                surface="model_gateway",
                pol=pol,
                p0_earliest=15,
                p0_exp=None,
                sink_key_digest=_sink_dig("run-d"),
            ),
            _make_case(
                run_id="run-e-blocked-checkpoint-regression-replay",
                surface="policy_compile",
                pol=pol,
                prior_p0=25,
                p0_before=10,
                sink_key_digest=_sink_dig("run-e"),
            ),
            _make_case(
                run_id="run-f-blocked-checkpoint-ahead-of-sink",
                surface="policy_compile",
                pol=pol,
                p0_written=40,
                sink_written=90,
                unique_sink_key_count=90,
                sink_key_digest=_sink_dig("run-f"),
            ),
            _make_case(
                run_id="run-g-blocked-label-only-idempotency",
                surface="policy_compile",
                pol=pol,
                idempotency_mode="none",
                sink_key_schema=None,
                sink_key_digest=None,
                unique_sink_key_count=None,
            ),
            _make_case(
                run_id="run-h-blocked-unbounded-trigger-labelled-bounded",
                surface="policy_compile",
                pol=pol,
                trigger_mode="continuous",
                trigger_claimed_bounded=True,
                sink_key_digest=_sink_dig("run-h"),
            ),
        ],
    }
