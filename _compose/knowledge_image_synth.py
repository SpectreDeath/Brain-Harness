"""Synthetic generic-label fixtures for portable knowledge images (stdlib only).

All labels are strictly generic (``Case-A``, ``Subject-1``, ``entry-1``).
"""

from __future__ import annotations

import copy
from typing import Any

from _compose.knowledge_image import build_manifest

DEFAULT_AS_OF = "2026-12-26T12:00:00Z"
DEFAULT_CREATED = "2026-12-26T10:00:00Z"
VALID_FROM = "2026-12-01T00:00:00Z"
VALID_UNTIL = "2027-01-31T23:59:59Z"
EXPIRED_FROM = "2025-01-01T00:00:00Z"
EXPIRED_UNTIL = "2025-06-01T00:00:00Z"


def _entry(
    entry_id: str,
    claim_id: str,
    stance: str,
    content: str,
    *,
    derivation: str,
    origin_label: str,
    authority_label: str = "standard",
    captured_at: str = DEFAULT_CREATED,
    valid_from: str = VALID_FROM,
    valid_until: str = VALID_UNTIL,
    kind: str = "claim",
    source_id: str | None = None,
) -> dict[str, Any]:
    prov: dict[str, Any] = {
        "origin_label": origin_label,
        "captured_at": captured_at,
        "derivation": derivation,
    }
    if source_id is not None:
        prov["source_id"] = source_id
    return {
        "entry_id": entry_id,
        "kind": kind,
        "claim_id": claim_id,
        "stance": stance,
        "content": content,
        "provenance": prov,
        "temporal": {"valid_from": valid_from, "valid_until": valid_until},
        "authority_label": authority_label,
    }


def make_image_a() -> dict[str, Any]:
    """Image A: Case-A claims with independent support, opposition, qualification, and syndicated dupes."""
    return build_manifest(
        image_id="image-alpha",
        image_name="Case-A Primary Image",
        created_at=DEFAULT_CREATED,
        authority_label="standard",
        ttl_seconds=86_400,
        provenance={
            "origin_label": "origin-alpha",
            "captured_at": DEFAULT_CREATED,
            "derivation": "capture-alpha-v1",
        },
        entries=[
            # claim-1: 2 independent supports + 1 syndicated duplicate + 1 opposition + 1 qualification
            _entry(
                "entry-a1",
                "claim-1",
                "support",
                "Subject-1 record indicates condition X observed in Case-A.",
                derivation="drv-indep-1",
                origin_label="origin-sensor-1",
                authority_label="reviewed",
            ),
            _entry(
                "entry-a2",
                "claim-1",
                "support",
                "Independent log corroborates condition X in Case-A.",
                derivation="drv-indep-2",
                origin_label="origin-log-2",
                authority_label="reviewed",
            ),
            _entry(
                "entry-a3",
                "claim-1",
                "support",
                "Syndicated copy of entry-a1 observation for Case-A.",
                derivation="drv-indep-1",  # SAME derivation => NOT independent!
                origin_label="origin-sensor-1",
                authority_label="reviewed",
            ),
            _entry(
                "entry-a4",
                "claim-1",
                "opposition",
                "Counter-observation notes condition X absent in subset of Case-A.",
                derivation="drv-opp-1",
                origin_label="origin-audit-1",
                authority_label="reviewed",
            ),
            _entry(
                "entry-a5",
                "claim-1",
                "qualification",
                "Condition X applies only within declared observation window.",
                derivation="drv-qual-1",
                origin_label="origin-note-1",
                authority_label="standard",
            ),
            # claim-2: only syndicated duplicates (same derivation) => insufficient for min_independent_support=2
            _entry(
                "entry-a6",
                "claim-2",
                "support",
                "Single-origin report on Case-A property Y.",
                derivation="drv-synd-only",
                origin_label="origin-synd-1",
                authority_label="reviewed",
            ),
            _entry(
                "entry-a7",
                "claim-2",
                "support",
                "Mirror copy of single-origin report on Case-A property Y.",
                derivation="drv-synd-only",
                origin_label="origin-synd-1",
                authority_label="reviewed",
            ),
            # claim-3: expired support only => temporally inapplicable at DEFAULT_AS_OF
            _entry(
                "entry-a8",
                "claim-3",
                "support",
                "Expired observation for Case-A property Z.",
                derivation="drv-exp-1",
                origin_label="origin-exp-1",
                authority_label="reviewed",
                valid_from=EXPIRED_FROM,
                valid_until=EXPIRED_UNTIL,
            ),
            # claim-4: 3 entries where 1 is stronger (high authority + fresh) vs 2 lower, to test minimality
            _entry(
                "entry-a9",
                "claim-4",
                "support",
                "Primary observation for Case-A property W.",
                derivation="drv-w-1",
                origin_label="origin-w-1",
                authority_label="reviewed",
            ),
            _entry(
                "entry-a10",
                "claim-4",
                "support",
                "Secondary observation for Case-A property W.",
                derivation="drv-w-2",
                origin_label="origin-w-2",
                authority_label="reviewed",
            ),
            _entry(
                "entry-a11",
                "claim-4",
                "support",
                "Tertiary observation for Case-A property W.",
                derivation="drv-w-3",
                origin_label="origin-w-3",
                authority_label="standard",
            ),
        ],
    )


def make_image_b_conflict() -> dict[str, Any]:
    """Image B: conflicts with Image A on ``claim-1`` (different stance and content/digest)."""
    return build_manifest(
        image_id="image-beta",
        image_name="Case-A Secondary Image",
        created_at=DEFAULT_CREATED,
        authority_label="standard",
        ttl_seconds=86_400,
        provenance={
            "origin_label": "origin-beta",
            "captured_at": DEFAULT_CREATED,
            "derivation": "capture-beta-v1",
        },
        entries=[
            _entry(
                "entry-b1",
                "claim-1",
                "opposition",
                "Image-B disputes condition X for Case-A.",
                derivation="drv-beta-1",
                origin_label="origin-beta-audit",
                authority_label="reviewed",
            ),
        ],
    )


def make_image_c_three_way() -> dict[str, Any]:
    """Image C: introduces a third conflicting entry on ``claim-1``."""
    return build_manifest(
        image_id="image-gamma",
        image_name="Case-A Third Image",
        created_at=DEFAULT_CREATED,
        authority_label="standard",
        ttl_seconds=86_400,
        provenance={
            "origin_label": "origin-gamma",
            "captured_at": DEFAULT_CREATED,
            "derivation": "capture-gamma-v1",
        },
        entries=[
            _entry(
                "entry-c1",
                "claim-1",
                "qualification",
                "Image-C qualifies condition X for Case-A.",
                derivation="drv-gamma-1",
                origin_label="origin-gamma-audit",
                authority_label="standard",
            ),
        ],
    )


def make_empty_image() -> dict[str, Any]:
    return build_manifest(
        image_id="image-empty",
        image_name="Empty Image",
        created_at=DEFAULT_CREATED,
        authority_label="declared",
        ttl_seconds=86_400,
        provenance={
            "origin_label": "origin-empty",
            "captured_at": DEFAULT_CREATED,
            "derivation": "empty-v1",
        },
        entries=[],
    )


def make_tampered_image_a() -> dict[str, Any]:
    m = copy.deepcopy(make_image_a())
    m["entries"][0]["content"] = "TAMPERED content after manifest sealing."
    return m


def make_fixture_bundle() -> dict[str, Any]:
    """Generic fixture bundle exercising (a) mount+min-set, (b) tamper, (c) conflict, (d) insufficient, (e) opposition."""
    return {
        "schema": "knowledge_image.fixture_bundle/1",
        "as_of": DEFAULT_AS_OF,
        "image_a": make_image_a(),
        "image_b_conflict": make_image_b_conflict(),
        "image_c_three_way": make_image_c_three_way(),
        "empty_image": make_empty_image(),
        "tampered_image_a": make_tampered_image_a(),
        "plans": {
            "claim_1_min2": {
                "schema": "knowledge_image.plan/1",
                "claim_id": "claim-1",
                "min_independent_support": 2,
                "require_opposition_surfaced": True,
                "as_of": DEFAULT_AS_OF,
            },
            "claim_2_syndicated_only": {
                "schema": "knowledge_image.plan/1",
                "claim_id": "claim-2",
                "min_independent_support": 2,
                "require_opposition_surfaced": True,
                "as_of": DEFAULT_AS_OF,
            },
            "claim_3_expired_only": {
                "schema": "knowledge_image.plan/1",
                "claim_id": "claim-3",
                "min_independent_support": 1,
                "require_opposition_surfaced": True,
                "as_of": DEFAULT_AS_OF,
            },
            "claim_4_min1_of_3": {
                "schema": "knowledge_image.plan/1",
                "claim_id": "claim-4",
                "min_independent_support": 1,
                "require_opposition_surfaced": True,
                "as_of": DEFAULT_AS_OF,
                "authority_labels": ["reviewed"],
            },
        },
    }
