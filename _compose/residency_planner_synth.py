"""Synthetic generic-label fixture generator for Strata #1 residency planner."""

from __future__ import annotations

from typing import Any

from _compose import knowledge_image as ki
from _compose import residency_planner as rp

AS_OF_UTC = "2026-12-26T12:00:00Z"
FRESH_CREATED_UTC = "2026-12-26T11:30:00Z"
KI_CREATED_UTC = "2026-12-26T10:00:00Z"
KI_VALID_FROM = "2026-12-01T00:00:00Z"
KI_VALID_UNTIL = "2027-01-31T23:59:59Z"


def _item(
    item_id: str,
    tier: str,
    size: int,
    *,
    pinned: bool = False,
    label: str | None = None,
    surface: str = "context_economizer",
) -> dict[str, Any]:
    it: dict[str, Any] = {
        "schema": rp.ITEM_SCHEMA,
        "item_id": item_id,
        "declared_tier": tier,
        "size": size,
        "pinned": pinned,
        "source_surface": surface,
    }
    if label is not None:
        it["declared_label"] = label
    return it


def _make_ki_manifest() -> dict[str, Any]:
    return ki.build_manifest(
        image_id="image-residency-case-a",
        image_name="Case-A Residency Image",
        created_at=KI_CREATED_UTC,
        authority_label="standard",
        ttl_seconds=86_400,
        provenance={
            "origin_label": "origin-residency-alpha",
            "captured_at": KI_CREATED_UTC,
            "derivation": "residency-fixture-v1",
        },
        entries=[
            {
                "entry_id": "entry-c1",
                "kind": "claim",
                "claim_id": "claim-1",
                "stance": "support",
                "content": "Subject-1 working set claim for Case-A residency bridge.",
                "provenance": {
                    "origin_label": "origin-sensor-1",
                    "captured_at": KI_CREATED_UTC,
                    "derivation": "drv-res-1",
                },
                "temporal": {"valid_from": KI_VALID_FROM, "valid_until": KI_VALID_UNTIL},
                "authority_label": "reviewed",
            },
            {
                "entry_id": "entry-s1",
                "kind": "source",
                "claim_id": "claim-1",
                "stance": "qualification",
                "content": "Supporting source context for Subject-1 in Case-A.",
                "provenance": {
                    "origin_label": "origin-log-1",
                    "captured_at": KI_CREATED_UTC,
                    "derivation": "drv-res-2",
                },
                "temporal": {"valid_from": KI_VALID_FROM, "valid_until": KI_VALID_UNTIL},
                "authority_label": "standard",
            },
        ],
    )


def make_residency_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering fits-hot, overflow eviction, profile prefill, unknown miss, static off, harmful adaptation, and knowledge_image mount."""
    prefill_profile = rp.build_profile(
        profile_id="prof-case-c",
        surface="context_economizer",
        fleet_id="fleet-ctx-1",
        created_at_utc=FRESH_CREATED_UTC,
        observations=[
            {"item_id": "ctx-item-c", "observed_hits": 25, "last_use_step": 12, "size": 50},
            {"item_id": "ctx-item-a", "observed_hits": 18, "last_use_step": 10, "size": 50},
            {"item_id": "ctx-item-b", "observed_hits": 2, "last_use_step": 1, "size": 50},
        ],
        provenance={
            "source_label": "ctx-trace-fixture-1",
            "recorded_at_utc": FRESH_CREATED_UTC,
            "derivation": "freq-rank-v1",
        },
        declared_label="recorded",
    )

    return {
        "schema": "ctx_core.residency_manifest/1",
        "case_id": "Case-Residency-1",
        "as_of_utc": AS_OF_UTC,
        "fleet_id": "fleet-ctx-1",
        "notes": "Synthetic generic-label fixture for measured working-set residency planning under hard tier budgets (Strata #1).",
        "cases": [
            {
                "case_id": "case-a-fits-hot",
                "surface": "context_economizer",
                "tier_budgets": {"hot": 120, "warm": 200, "cold": 400},
                "items": [
                    _item("ctx-item-1", "hot", 40),
                    _item("ctx-item-2", "hot", 40),
                ],
                "access_events": [
                    {"step": 0, "item_id": "ctx-item-1"},
                    {"step": 1, "item_id": "ctx-item-2"},
                    {"step": 2, "item_id": "ctx-item-1"},
                ],
                "policy": {"adaptation_mode": "off"},
                "profile": None,
            },
            {
                "case_id": "case-b-overflow-evicts-coldest",
                "surface": "context_economizer",
                "tier_budgets": {"hot": 100, "warm": 200, "cold": 400},
                "items": [
                    _item("ctx-hot-a", "hot", 50),
                    _item("ctx-hot-b", "hot", 50),
                    _item("ctx-warm-c", "warm", 50),
                ],
                "access_events": [
                    {"step": 0, "item_id": "ctx-hot-b"},
                    {"step": 1, "item_id": "ctx-hot-a"},
                    {"step": 2, "item_id": "ctx-hot-a"},
                    {"step": 3, "item_id": "ctx-warm-c"},
                    {"step": 4, "item_id": "ctx-warm-c"},
                    {"step": 5, "item_id": "ctx-warm-c"},
                ],
                "policy": {
                    "adaptation_mode": "on",
                    "adapt_every": 4,
                    "adapt_swaps": 1,
                    "decay": 0.5,
                },
                "profile": None,
            },
            {
                "case_id": "case-c-profile-prefill-hits",
                "surface": "context_economizer",
                "tier_budgets": {"hot": 100, "warm": 200, "cold": 400},
                "items": [
                    _item("ctx-item-a", "warm", 50),
                    _item("ctx-item-b", "hot", 50),
                    _item("ctx-item-c", "warm", 50),
                ],
                "access_events": [
                    {"step": 0, "item_id": "ctx-item-c"},
                    {"step": 1, "item_id": "ctx-item-a"},
                    {"step": 2, "item_id": "ctx-item-c"},
                ],
                "policy": {"adaptation_mode": "off"},
                "profile": prefill_profile,
            },
            {
                "case_id": "case-d-miss-reads-unknown",
                "surface": "context_economizer",
                "tier_budgets": {"hot": 100, "warm": 200, "cold": 400},
                "items": [
                    _item("ctx-known-1", "hot", 40),
                ],
                "access_events": [
                    {"step": 0, "item_id": "ctx-known-1"},
                    {"step": 1, "item_id": "ctx-missing-item"},
                ],
                "policy": {"adaptation_mode": "off"},
                "profile": None,
            },
            {
                "case_id": "case-e-adaptation-off-static",
                "surface": "context_economizer",
                "tier_budgets": {"hot": 100, "warm": 200, "cold": 400},
                "items": [
                    _item("ctx-st-a", "hot", 50),
                    _item("ctx-st-b", "hot", 50),
                    _item("ctx-st-c", "warm", 50),
                    _item("ctx-st-d", "warm", 50),
                ],
                "access_events": [
                    {"step": 0, "item_id": "ctx-st-c"},
                    {"step": 1, "item_id": "ctx-st-a"},
                    {"step": 2, "item_id": "ctx-st-d"},
                    {"step": 3, "item_id": "ctx-st-b"},
                ],
                "policy": {"adaptation_mode": "off"},
                "profile": None,
            },
            {
                "case_id": "case-f-harmful-adaptation-surfaced",
                "surface": "context_economizer",
                "tier_budgets": {"hot": 100, "warm": 200, "cold": 400},
                "items": [
                    _item("ctx-ad-a", "hot", 50),
                    _item("ctx-ad-b", "hot", 50),
                    _item("ctx-ad-c", "warm", 50),
                    _item("ctx-ad-d", "warm", 50),
                ],
                "access_events": [
                    {"step": i, "item_id": iid}
                    for i, iid in enumerate(
                        [
                            "ctx-ad-c",
                            "ctx-ad-a",
                            "ctx-ad-d",
                            "ctx-ad-b",
                            "ctx-ad-c",
                            "ctx-ad-a",
                            "ctx-ad-d",
                            "ctx-ad-b",
                        ]
                    )
                ],
                "policy": {
                    "adaptation_mode": "on",
                    "adapt_every": 1,
                    "adapt_swaps": 1,
                    "decay": 0.5,
                },
                "declared_label": "optimal",
                "profile": None,
            },
            {
                "case_id": "case-g-knowledge-image-mount",
                "surface": "knowledge_image_mount",
                "tier_budgets": {"hot": 1024, "warm": 4096, "cold": 8192},
                "knowledge_image_manifest": _make_ki_manifest(),
                "access_events": [
                    {"step": 0, "item_id": "entry-c1"},
                    {"step": 1, "item_id": "entry-s1"},
                    {"step": 2, "item_id": "entry-c1"},
                ],
                "policy": {"adaptation_mode": "off"},
                "profile": None,
            },
        ],
    }
