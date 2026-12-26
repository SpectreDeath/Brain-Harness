"""Unit and full negative-test matrix for Strata #1 residency planner core."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import residency_planner as rp  # noqa: E402

_AS_OF = "2026-12-26T12:00:00Z"
_FRESH_CREATED = "2026-12-26T11:30:00Z"
_STALE_CREATED = "2026-12-20T00:00:00Z"
_FUTURE_CREATED = "2026-12-26T14:00:00Z"

_BUDGETS = {"hot": 100, "warm": 200, "cold": 400}


def _item(
    item_id: str,
    tier: str = "hot",
    size: int = 50,
    *,
    pinned: bool = False,
    label: str | None = None,
    surface: str = "generic_fixture",
) -> dict:
    d: dict = {
        "item_id": item_id,
        "declared_tier": tier,
        "size": size,
        "pinned": pinned,
        "source_surface": surface,
    }
    if label is not None:
        d["declared_label"] = label
    return d


def _profile(
    observations: list[dict],
    *,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-default",
    created_at_utc: str = _FRESH_CREATED,
    declared_label: str | None = None,
) -> dict:
    return rp.build_profile(
        profile_id="prof-case-a",
        surface=surface,
        fleet_id=fleet_id,
        created_at_utc=created_at_utc,
        observations=observations,
        provenance={
            "source_label": "trace-capture-1",
            "recorded_at_utc": created_at_utc,
            "derivation": "freq-count-v1",
        },
        declared_label=declared_label,
    )


# ---------------------------------------------------------------------------
# 1. Missing / empty / null at every level -> unknown / partial, never pass
# ---------------------------------------------------------------------------


def test_missing_empty_null_inputs_never_fabricate_pass() -> None:
    p_none = rp.plan_residency()
    assert p_none["verdict"] == "unknown"
    assert p_none["absence_claimable"] is False
    assert p_none["adaptation_mode"] == "off"
    assert p_none["profile_is_claim_not_truth"] is True
    assert p_none["active_hot_hit_rate"] is None

    p_empty_budgets = rp.plan_residency(case_id="c-empty-b", tier_budgets={}, items=[_item("item-1")], as_of_utc=_AS_OF)
    assert p_empty_budgets["verdict"] == "unknown"
    assert "missing_tier_budgets" in p_empty_budgets["reasons"]

    p_empty_items = rp.plan_residency(case_id="c-empty-i", tier_budgets=_BUDGETS, items=[], as_of_utc=_AS_OF)
    assert p_empty_items["verdict"] == "unknown"
    assert "empty_items" in p_empty_items["reasons"]
    assert p_empty_items["active_hot_hit_rate"] is None

    p_null_events = rp.plan_residency(
        case_id="c-null-ev",
        tier_budgets=_BUDGETS,
        items=[_item("item-1", size=20)],
        access_events=None,
        as_of_utc=_AS_OF,
    )
    assert p_null_events["verdict"] == "partial"
    assert "missing_access_events" in p_null_events["reasons"]
    assert p_null_events["active_hot_hit_rate"] is None

    p_null_surface = rp.plan_residency(
        case_id="c-null-surf",
        surface=None,
        fleet_id=None,
        tier_budgets=_BUDGETS,
        items=[_item("item-1", size=20)],
        access_events=[{"step": 0, "item_id": "item-1"}],
        as_of_utc=None,
    )
    assert p_null_surface["verdict"] == "partial"
    assert p_null_surface["absence_claimable"] is False
    assert {"missing_surface", "missing_fleet_id", "missing_as_of_utc"}.issubset(set(p_null_surface["reasons"]))


# ---------------------------------------------------------------------------
# 2. Type coercion & strict bounds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_policy",
    [
        {"adaptation_mode": "false"},
        {"adaptation_mode": False},
        {"adaptation_mode": "true"},
        {"adapt_every": True},
        {"adapt_every": "2"},
        {"adapt_every": 2.0},
        {"adapt_every": 0},
        {"adapt_every": -1},
        {"adapt_every": 10**400},
        {"adapt_swaps": True},
        {"adapt_swaps": -1},
        {"adapt_swaps": 17},
        {"adapt_swaps": 10**400},
        {"decay": "false"},
        {"decay": "0.85"},
        {"decay": False},
        {"decay": 0},
        {"decay": 1},
        {"decay": -0.5},
        {"decay": float("nan")},
        {"decay": float("inf")},
        {"decay": 1.2},
        {"max_pinned_share": 1.5},
        {"max_pinned_share": 0.51},
        {"max_pinned_share": -0.1},
        {"max_pinned_share": True},
        {"max_pinned_share": float("nan")},
        {"max_pinned_share": "0.2"},
        {"profile_max_age_seconds": 10},
        {"profile_max_age_seconds": False},
        {"profile_max_age_seconds": 10**400},
    ],
)
def test_type_coercion_and_policy_bounds_rejected(bad_policy: dict) -> None:
    with pytest.raises(rp.ResidencyPlannerFailure):
        rp.plan_residency(
            case_id="c-bad-pol",
            tier_budgets=_BUDGETS,
            items=[_item("item-1", size=10)],
            access_events=[{"step": 0, "item_id": "item-1"}],
            policy=bad_policy,
            as_of_utc=_AS_OF,
        )


def test_strict_loads_rejects_dup_keys_and_non_finite() -> None:
    with pytest.raises(rp.ResidencyPlannerFailure, match="duplicate_json_key"):
        rp.strict_loads('{"hot": 10, "hot": 20}')
    with pytest.raises(rp.ResidencyPlannerFailure, match="non_finite_json_number"):
        rp.strict_loads('{"decay": NaN}')
    with pytest.raises(rp.ResidencyPlannerFailure, match="non_finite_json_number"):
        rp.strict_loads('{"decay": Infinity}')


def test_bad_timestamps_and_homoglyph_ids_rejected() -> None:
    with pytest.raises(rp.ResidencyPlannerFailure, match="invalid_timestamp"):
        rp.plan_residency(case_id="c-ts", tier_budgets=_BUDGETS, items=[_item("item-1")], as_of_utc=12345)  # type: ignore[arg-type]
    with pytest.raises(rp.ResidencyPlannerFailure, match="invalid_timestamp"):
        rp.plan_residency(case_id="c-ts", tier_budgets=_BUDGETS, items=[_item("item-1")], as_of_utc="2026-13-99T00:00:00Z")
    with pytest.raises(rp.ResidencyPlannerFailure, match="invalid_id"):
        rp.plan_residency(case_id="c-id", tier_budgets=_BUDGETS, items=[_item("item-\u200b1")], as_of_utc=_AS_OF)
    with pytest.raises(rp.ResidencyPlannerFailure, match="invalid_id"):
        rp.plan_residency(case_id="c-id", tier_budgets=_BUDGETS, items=[_item("іtem-1")], as_of_utc=_AS_OF)  # Cyrillic i
    with pytest.raises(rp.ResidencyPlannerFailure, match="type_error"):
        rp.plan_residency(case_id="c-pin", tier_budgets=_BUDGETS, items=[_item("item-1", pinned="false")], as_of_utc=_AS_OF)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Budget abuse
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_budgets",
    [
        {"hot": 0, "warm": 100, "cold": 100},
        {"hot": -10, "warm": 100, "cold": 100},
        {"hot": True, "warm": 100, "cold": 100},
        {"hot": float("nan"), "warm": 100, "cold": 100},
        {"hot": 10**400, "warm": 100, "cold": 100},
        {"hot": "100", "warm": 100, "cold": 100},
        {"hot": 100, "warm": 100},  # missing cold
        {"hot": 100, "warm": 100, "cold": 100, "extra": 50},
    ],
)
def test_budget_abuse_rejected(bad_budgets: dict) -> None:
    with pytest.raises(rp.ResidencyPlannerFailure):
        rp.plan_residency(case_id="c-bud", tier_budgets=bad_budgets, items=[_item("item-1", size=10)], as_of_utc=_AS_OF)


@pytest.mark.parametrize("bad_size", [0, -5, True, "50", 50.5, 10**400])
def test_item_size_abuse_rejected(bad_size: object) -> None:
    with pytest.raises(rp.ResidencyPlannerFailure):
        rp.plan_residency(
            case_id="c-sz",
            tier_budgets=_BUDGETS,
            items=[_item("item-1", size=bad_size)],  # type: ignore[arg-type]
            as_of_utc=_AS_OF,
        )


# ---------------------------------------------------------------------------
# 4. Label trust: shape over label, contradictions named
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("label", ["clean", "verified", "full", "latest", "safe", "hot", "pinned"])
def test_favourable_label_overruled_by_oversize_shape(label: str) -> None:
    plan = rp.plan_residency(
        case_id="c-shape",
        tier_budgets={"hot": 100, "warm": 200, "cold": 400},
        items=[_item("item-giant", tier="hot", size=150, pinned=True, label=label)],
        access_events=[{"step": 0, "item_id": "item-giant"}],
        as_of_utc=_AS_OF,
    )
    assert plan["per_item"]["item-giant"]["resident_tier"] == "warm"
    assert plan["per_item"]["item-giant"]["pinned_granted"] is False
    assert plan["eviction_count"] == 1
    assert plan["evictions"][0]["reason"] == "exceeds_tier_budget_by_size"
    assert plan["evictions"][0]["label_contradicts_shape"] is True
    assert plan["label_contradicts_shape"] is True
    assert any("pinned_exceeds_hot_budget_by_size" in c for c in plan["contradictions"])
    assert plan["absence_claimable"] is False


def test_pinning_capped_by_budget_share_floor() -> None:
    plan = rp.plan_residency(
        case_id="c-pin-cap",
        tier_budgets={"hot": 100, "warm": 200, "cold": 400},
        items=[
            _item("pin-a", tier="hot", size=20, pinned=True, label="pinned"),
            _item("pin-b", tier="hot", size=20, pinned=True, label="pinned"),
            _item("pin-c", tier="hot", size=20, pinned=True, label="pinned"),
        ],
        access_events=[{"step": 0, "item_id": "pin-a"}],
        policy={"max_pinned_share": 0.25},  # floor cap = 25 -> only pin-a fits!
        as_of_utc=_AS_OF,
    )
    assert plan["pinned_budget_cap"] == 25
    assert plan["granted_pins"] == ["pin-a"]
    assert plan["pin_denied_ids"] == ["pin-b", "pin-c"]
    assert plan["pinned_used"] == 20
    assert plan["label_contradicts_shape"] is True


# ---------------------------------------------------------------------------
# 5. Profile abuse: forged, stale, future, duplicate ids, size mismatch, replay
# ---------------------------------------------------------------------------


def test_profile_abuse_cases() -> None:
    items = [_item("item-a", size=50), _item("item-b", size=50)]
    events = [{"step": 0, "item_id": "item-a"}]

    # Forged seal
    good_prof = _profile([{"item_id": "item-a", "observed_hits": 10, "last_use_step": 5, "size": 50}])
    forged = copy.deepcopy(good_prof)
    forged["observations"][0]["observed_hits"] = 999
    with pytest.raises(rp.ResidencyPlannerFailure, match="forged_profile_seal"):
        rp.plan_residency(case_id="c-pf", tier_budgets=_BUDGETS, items=items, access_events=events, profile=forged, as_of_utc=_AS_OF)

    # Cross-surface replay
    other_surface = _profile([{"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 50}], surface="context_economizer")
    with pytest.raises(rp.ResidencyPlannerFailure, match="cross_surface_profile_replay"):
        rp.plan_residency(case_id="c-ps", tier_budgets=_BUDGETS, items=items, access_events=events, profile=other_surface, surface="generic_fixture", as_of_utc=_AS_OF)

    # Cross-fleet replay
    other_fleet = _profile([{"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 50}], fleet_id="fleet-other")
    with pytest.raises(rp.ResidencyPlannerFailure, match="cross_fleet_profile_replay"):
        rp.plan_residency(case_id="c-pfl", tier_budgets=_BUDGETS, items=items, access_events=events, profile=other_fleet, fleet_id="fleet-default", as_of_utc=_AS_OF)

    # Duplicate item ids in profile (different sizes)
    with pytest.raises(rp.ResidencyPlannerFailure, match="duplicate_profile_item_id"):
        _profile(
            [
                {"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 50},
                {"item_id": "item-a", "observed_hits": 3, "last_use_step": 1, "size": 40},
            ]
        )

    # Size mismatch vs actual item
    mismatch = _profile([{"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 25}])
    with pytest.raises(rp.ResidencyPlannerFailure, match="profile_size_mismatch"):
        rp.plan_residency(case_id="c-pm", tier_budgets=_BUDGETS, items=items, access_events=events, profile=mismatch, as_of_utc=_AS_OF)

    # Stale profile labelled "latest" reads stale, prefill not applied, contradiction named
    stale = _profile([{"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 50}], created_at_utc=_STALE_CREATED, declared_label="latest")
    p_stale = rp.plan_residency(case_id="c-pst", tier_budgets=_BUDGETS, items=items, access_events=events, profile=stale, as_of_utc=_AS_OF)
    assert p_stale["profile_status"] == "stale"
    assert p_stale["profile_stale"] is True
    assert p_stale["profile_meta"]["prefill_applied"] is False
    assert p_stale["profile_is_claim_not_truth"] is True
    assert p_stale["verdict"] == "partial"
    assert "profile_label_latest_contradicts_stale_profile" in p_stale["contradictions"]

    # Future-dated profile reads future_skew
    fut = _profile([{"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 50}], created_at_utc=_FUTURE_CREATED)
    p_fut = rp.plan_residency(case_id="c-pfut", tier_budgets=_BUDGETS, items=items, access_events=events, profile=fut, as_of_utc=_AS_OF)
    assert p_fut["profile_status"] == "future_skew"
    assert p_fut["profile_stale"] is True


# ---------------------------------------------------------------------------
# 6. Policy flip unknown keys & null policy floor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_key", ["pin_all", "ignore_budget", "trust_profile", "disable_eviction"])
def test_policy_flip_unknown_keys_block(bad_key: str) -> None:
    with pytest.raises(rp.ResidencyPlannerFailure, match="unknown_key"):
        rp.plan_residency(
            case_id="c-flip",
            tier_budgets=_BUDGETS,
            items=[_item("item-1", size=10)],
            access_events=[{"step": 0, "item_id": "item-1"}],
            policy={bad_key: True},
            as_of_utc=_AS_OF,
        )


def test_null_policy_matches_bounded_defaults() -> None:
    assert rp.validate_policy(None) == rp.DEFAULT_POLICY
    assert rp.DEFAULT_POLICY["adaptation_mode"] == "off"
    assert rp.DEFAULT_POLICY["max_pinned_share"] <= rp.MAX_PINNED_SHARE_CEILING
    assert rp.DECAY_FLOOR <= rp.DEFAULT_POLICY["decay"] <= rp.DECAY_CEILING


# ---------------------------------------------------------------------------
# 7. Forgery / replay / re-sealed verdict flip / accounting abuse
# ---------------------------------------------------------------------------


def test_forgery_resealed_flip_and_accounting_abuse() -> None:
    items = [_item("item-a", size=50), _item("item-b", size=50), _item("item-c", size=50)]
    events = [
        {"step": 0, "item_id": "item-a"},
        {"step": 1, "item_id": "item-c"},  # hot miss (warm hit)
        {"step": 2, "item_id": "item-unknown"},  # unresident miss -> unknown
    ]
    plan = rp.plan_residency(case_id="c-verify", tier_budgets=_BUDGETS, items=items, access_events=events, as_of_utc=_AS_OF)

    # Honest verification passes
    v = rp.verify_plan_receipt(plan, case_id="c-verify", tier_budgets=_BUDGETS, items=items, access_events=events, as_of_utc=_AS_OF)
    assert v["verified"] is True
    assert v["absence_claimable"] is False

    # Post-seal edit rejected
    edited = copy.deepcopy(plan)
    edited["hot_hits"] = 3
    with pytest.raises(rp.ResidencyPlannerFailure, match="forged_plan_seal"):
        rp.verify_plan_receipt(edited, case_id="c-verify", tier_budgets=_BUDGETS, items=items, access_events=events, as_of_utc=_AS_OF)

    # Re-sealed verdict flip rejected via re-derivation
    flipped = copy.deepcopy(plan)
    flipped["verdict"] = "planned"
    flipped["hot_hits"] = 3
    flipped["hot_misses"] = 0
    flipped["plan_seal"] = rp.compute_plan_seal(flipped)
    with pytest.raises(rp.ResidencyPlannerFailure, match="rederivation_mismatch"):
        rp.verify_plan_receipt(flipped, case_id="c-verify", tier_budgets=_BUDGETS, items=items, access_events=events, as_of_utc=_AS_OF)

    # Subset of events presented as whole rejected
    with pytest.raises(rp.ResidencyPlannerFailure, match="rederivation_mismatch"):
        rp.verify_plan_receipt(plan, case_id="c-verify", tier_budgets=_BUDGETS, items=items, access_events=events[:1], as_of_utc=_AS_OF)

    # Denominator includes misses and unknown items
    assert plan["total_accesses"] == 3
    assert plan["hot_hits"] + plan["hot_misses"] == plan["total_accesses"]
    assert plan["hot_hits"] == 1
    assert plan["hot_misses"] == 2
    assert plan["unresident_misses"] == 1
    assert plan["unknown_item_misses"] == ["item-unknown"]

    # Supplied hit counts in access_events blocked as unknown_key
    with pytest.raises(rp.ResidencyPlannerFailure, match="unknown_key"):
        rp.plan_residency(
            case_id="c-sup",
            tier_budgets=_BUDGETS,
            items=items,
            access_events=[{"step": 0, "item_id": "item-a", "hit_count": 99}],
            as_of_utc=_AS_OF,
        )

    # Absence claimable flip rejected
    abs_flip = copy.deepcopy(plan)
    abs_flip["absence_claimable"] = True
    abs_flip["plan_seal"] = rp.compute_plan_seal(abs_flip)
    with pytest.raises(rp.ResidencyPlannerFailure, match="absence_claim_violation"):
        rp.verify_plan_receipt(abs_flip, case_id="c-verify", tier_budgets=_BUDGETS, items=items, access_events=events, as_of_utc=_AS_OF)


# ---------------------------------------------------------------------------
# 8. Benign controls: honest verdicts, shuffle invariance, boundary floors
# ---------------------------------------------------------------------------


def test_benign_shuffle_invariance_and_boundary_floors() -> None:
    items = [_item(f"item-{i}", tier="hot" if i < 2 else "warm", size=50) for i in range(4)]
    events = [
        {"step": 0, "item_id": "item-0"},
        {"step": 1, "item_id": "item-1"},
        {"step": 2, "item_id": "item-2"},
        {"step": 3, "item_id": "item-0"},
    ]
    prof_obs = [{"item_id": f"item-{i}", "observed_hits": 10 - i, "last_use_step": i, "size": 50} for i in range(4)]

    base_plan = rp.plan_residency(
        case_id="c-det",
        tier_budgets=_BUDGETS,
        items=items,
        access_events=events,
        profile=_profile(prof_obs, created_at_utc="2026-12-26T11:59:00Z"),
        policy={
            "adaptation_mode": "off",
            "adapt_every": rp.ADAPT_EVERY_FLOOR,
            "adapt_swaps": rp.ADAPT_SWAPS_FLOOR,
            "decay": rp.DECAY_FLOOR,
            "max_pinned_share": rp.MAX_PINNED_SHARE_FLOOR,
            "profile_max_age_seconds": rp.PROFILE_MAX_AGE_FLOOR,
        },
        as_of_utc=_AS_OF,
    )
    assert base_plan["verdict"] == "planned"
    assert base_plan["absence_claimable"] is False

    # Shuffled item order + shuffled observation order -> IDENTICAL plan seal & verdict
    rng = random.Random(42)
    shuffled_items = list(items)
    shuffled_obs = list(prof_obs)
    rng.shuffle(shuffled_items)
    rng.shuffle(shuffled_obs)
    shuf_plan = rp.plan_residency(
        case_id="c-det",
        tier_budgets=_BUDGETS,
        items=shuffled_items,
        access_events=events,
        profile=_profile(shuffled_obs, created_at_utc="2026-12-26T11:59:00Z"),
        policy={
            "adaptation_mode": "off",
            "adapt_every": rp.ADAPT_EVERY_FLOOR,
            "adapt_swaps": rp.ADAPT_SWAPS_FLOOR,
            "decay": rp.DECAY_FLOOR,
            "max_pinned_share": rp.MAX_PINNED_SHARE_FLOOR,
            "profile_max_age_seconds": rp.PROFILE_MAX_AGE_FLOOR,
        },
        as_of_utc=_AS_OF,
    )
    assert shuf_plan["plan_seal"] == base_plan["plan_seal"]
    assert shuf_plan["verdict"] == base_plan["verdict"]


def test_harmful_adaptation_surfaced_and_disable_path_works() -> None:
    items = [_item(iid, tier="hot" if iid in ("item-a", "item-b") else "warm", size=50) for iid in ("item-a", "item-b", "item-c", "item-d")]
    events = [
        {"step": i, "item_id": iid}
        for i, iid in enumerate(["item-c", "item-a", "item-d", "item-b", "item-c", "item-a", "item-d", "item-b"])
    ]
    adaptive = rp.plan_residency(
        case_id="c-regress",
        tier_budgets={"hot": 100, "warm": 200, "cold": 400},
        items=items,
        access_events=events,
        policy={"adaptation_mode": "on", "adapt_every": 1, "adapt_swaps": 1, "decay": 0.5},
        declared_label="optimal",
        as_of_utc=_AS_OF,
    )
    assert adaptive["adaptation_regressed"] is True
    assert adaptive["verdict"] == "degraded_regressed"
    assert adaptive["recommended_action"] == "disable_adaptation"
    assert math.isclose(adaptive["active_hot_hit_rate"], 0.0)
    assert math.isclose(adaptive["static_baseline_hot_hit_rate"], 0.5)
    assert adaptive["hit_rate_delta"] == -0.5
    assert adaptive["swaps_executed"] > 0
    assert adaptive["label_contradicts_shape"] is True

    # Evicted items must never appear simultaneously in hot and warm/cold
    all_res = adaptive["residents"]["hot"] + adaptive["residents"]["warm"] + adaptive["residents"]["cold"]
    assert len(all_res) == len(set(all_res))

    # Disable path restores static baseline with zero swaps
    static = rp.plan_residency(
        case_id="c-regress",
        tier_budgets={"hot": 100, "warm": 200, "cold": 400},
        items=items,
        access_events=events,
        policy={"adaptation_mode": "off"},
        as_of_utc=_AS_OF,
    )
    assert static["adaptation_mode"] == "off"
    assert static["swaps_executed"] == 0
    assert static["adaptation_regressed"] is False
    assert math.isclose(static["active_hot_hit_rate"], 0.5)
    assert static["verdict"] == "planned"


def test_evicted_item_never_served_as_hot_hit() -> None:
    items = [_item("item-a", tier="hot", size=50), _item("item-b", tier="hot", size=50), _item("item-c", tier="warm", size=50)]
    events = [
        {"step": 0, "item_id": "item-b"},
        {"step": 1, "item_id": "item-a"},
        {"step": 2, "item_id": "item-a"},
        {"step": 3, "item_id": "item-c"},  # triggers adaptive swap evicting item-b
        {"step": 4, "item_id": "item-b"},  # MUST miss hot now!
    ]
    plan = rp.plan_residency(
        case_id="c-evict-hit",
        tier_budgets={"hot": 100, "warm": 200, "cold": 400},
        items=items,
        access_events=events,
        policy={"adaptation_mode": "on", "adapt_every": 4, "adapt_swaps": 1, "decay": 0.5},
        as_of_utc=_AS_OF,
    )
    evicted = [e for e in plan["evictions"] if e["item_id"] == "item-b" and e["reason"] == "adaptive_swap_eviction"]
    assert len(evicted) == 1
    assert evicted[0]["measured_last_use_step"] == 0
    assert evicted[0]["measured_hit_count"] == 1
    assert evicted[0]["to_tier"] == "warm"
    assert evicted[0]["absence_claimable"] is False
    assert plan["per_item"]["item-b"]["resident_tier"] == "warm"
    assert plan["per_item"]["item-b"]["hits"] == 1
    assert plan["per_item"]["item-b"]["misses"] == 1
    assert plan["per_item"]["item-b"]["miss_status"] == "unknown"


def test_duplicate_item_ids_and_subset_fleet_scope_flagged() -> None:
    with pytest.raises(rp.ResidencyPlannerFailure, match="duplicate_item_id"):
        rp.plan_residency(
            case_id="c-dup-item",
            tier_budgets=_BUDGETS,
            items=[_item("item-1", size=10), _item("item-1", size=20)],
            access_events=[{"step": 0, "item_id": "item-1"}],
            as_of_utc=_AS_OF,
        )
    sub = rp.plan_residency(
        case_id="c-subset-fleet",
        surface="generic_fixture",
        tier_budgets=_BUDGETS,
        items=[_item("item-1", size=10)],
        access_events=[{"step": 0, "item_id": "item-1"}],
        declared_scope="fleet",
        as_of_utc=_AS_OF,
    )
    assert "declared_scope_fleet_on_single_fixture_subset" in sub["contradictions"]
    assert sub["label_contradicts_shape"] is True
    assert sub["absence_claimable"] is False


# ---------------------------------------------------------------------------
# 9. Item 0 (Strata #1 residuals fold-in): permanent negative tests
# ---------------------------------------------------------------------------


def test_kg_export_rejects_resealed_flip_minimal_forged_and_missing_seal() -> None:
    items = [_item("item-a", size=50), _item("item-b", size=50)]
    events = [{"step": 0, "item_id": "item-a"}, {"step": 1, "item_id": "item-missing"}]
    plan = rp.plan_residency(case_id="c-kg-honest", tier_budgets=_BUDGETS, items=items, access_events=events, as_of_utc=_AS_OF)
    assert plan["verdict"] == "partial"

    # Honest export with source verification
    kg_verified = rp.export_residency_kg_triples(
        plan,
        verify_source={"case_id": "c-kg-honest", "tier_budgets": _BUDGETS, "items": items, "access_events": events, "as_of_utc": _AS_OF},
    )
    ver_vals = {t["object"] for t in kg_verified["triples"] if t["predicate"] == "residency_export_verification"}
    assert ver_vals == {"source_rederived"}

    # Re-sealed flip (hot_hits=999, verdict="planned") MUST reject
    flipped = copy.deepcopy(plan)
    flipped["hot_hits"] = 999
    flipped["verdict"] = "planned"
    flipped["plan_seal"] = rp.compute_plan_seal(flipped)
    with pytest.raises(rp.ResidencyPlannerFailure, match="rederivation_mismatch"):
        rp.export_residency_kg_triples(flipped)

    # Re-sealed verdict-only flip with unknown_item_misses still present MUST reject
    vflip = copy.deepcopy(plan)
    vflip["verdict"] = "planned"
    vflip["plan_seal"] = rp.compute_plan_seal(vflip)
    with pytest.raises(rp.ResidencyPlannerFailure, match="rederivation_mismatch"):
        rp.export_residency_kg_triples(vflip)

    # Minimal forged plan with zero seal MUST reject with ResidencyPlannerFailure (never KeyError)
    minimal_forged = {
        "schema": rp.PLAN_SCHEMA,
        "case_id": "c-minimal",
        "verdict": "planned",
        "plan_seal": "rspl:" + ("0" * 64),
        "absence_claimable": False,
    }
    with pytest.raises(rp.ResidencyPlannerFailure, match="missing_plan_field"):
        rp.export_residency_kg_triples(minimal_forged)

    # Missing plan_seal MUST raise ResidencyPlannerFailure (never raw KeyError)
    no_seal = copy.deepcopy(plan)
    del no_seal["plan_seal"]
    with pytest.raises(rp.ResidencyPlannerFailure, match="missing_plan_field|invalid_plan_seal"):
        rp.export_residency_kg_triples(no_seal)

    # Standalone honest export declares seal_and_shape_only_not_source_rederived
    kg_standalone = rp.export_residency_kg_triples(plan)
    sver_vals = {t["object"] for t in kg_standalone["triples"] if t["predicate"] == "residency_export_verification"}
    assert sver_vals == {"seal_and_shape_only_not_source_rederived"}


def test_profile_seed_score_capped_ghost_item_and_future_provenance() -> None:
    items = [_item("item-a", tier="hot", size=50), _item("item-b", tier="hot", size=50)]
    events = [{"step": 0, "item_id": "item-a"}, {"step": 1, "item_id": "item-b"}, {"step": 2, "item_id": "item-b"}]

    # Huge observed_hits=1,000,000 must NOT seed an unevictable score (capped at PROFILE_SEED_SCORE_CAP=1.0)
    huge_prof = _profile(
        [{"item_id": "item-a", "observed_hits": 1_000_000, "last_use_step": 100, "size": 50}],
        declared_label="verified",
    )
    p_huge = rp.plan_residency(
        case_id="c-huge-seed",
        tier_budgets=_BUDGETS,
        items=items,
        access_events=events,
        profile=huge_prof,
        policy={"decay": 0.85},
        as_of_utc=_AS_OF,
    )
    assert p_huge["profile_seed_score_cap"] == 1.0
    assert p_huge["per_item"]["item-a"]["decay_score"] < 2.0  # bounded, not 614125!
    assert p_huge["per_item"]["item-b"]["decay_score"] > p_huge["per_item"]["item-a"]["decay_score"]

    # Ghost-item observation must NOT read fresh/planned
    ghost_prof = _profile(
        [
            {"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 50},
            {"item_id": "item-ghost", "observed_hits": 99, "last_use_step": 9, "size": 50},
        ],
        declared_label="fresh",
    )
    p_ghost = rp.plan_residency(
        case_id="c-ghost",
        tier_budgets=_BUDGETS,
        items=items,
        access_events=events,
        profile=ghost_prof,
        as_of_utc=_AS_OF,
    )
    assert p_ghost["profile_status"] == "partial"
    assert p_ghost["verdict"] == "partial"
    assert p_ghost["profile_meta"]["ghost_item_ids"] == ["item-ghost"]
    assert any("profile_ghost_items" in c for c in p_ghost["contradictions"])

    # Future provenance recorded_at_utc must NOT read fresh/planned even if created_at_utc is fresh
    fut_prov_prof = rp.build_profile(
        profile_id="prof-fut-prov",
        surface="generic_fixture",
        fleet_id="fleet-default",
        created_at_utc=_FRESH_CREATED,
        observations=[{"item_id": "item-a", "observed_hits": 5, "last_use_step": 2, "size": 50}],
        provenance={
            "source_label": "trace-capture-1",
            "recorded_at_utc": _FUTURE_CREATED,
            "derivation": "freq-count-v1",
        },
        declared_label="fresh",
    )
    p_fprov = rp.plan_residency(
        case_id="c-fprov",
        tier_budgets=_BUDGETS,
        items=items,
        access_events=events,
        profile=fut_prov_prof,
        as_of_utc=_AS_OF,
    )
    assert p_fprov["profile_status"] == "future_skew"
    assert p_fprov["profile_stale"] is True
    assert p_fprov["profile_meta"]["prefill_applied"] is False
    assert p_fprov["verdict"] == "partial"
    assert "profile_provenance_timestamp_in_future" in p_fprov["contradictions"]


def test_access_step_semantics_tier_stats_contradictions_missing_budgets_and_noop_adapt() -> None:
    items = [_item("item-a", tier="hot", size=50), _item("item-b", tier="hot", size=50)]

    # Out-of-order, duplicate, and huge step gaps rejected
    with pytest.raises(rp.ResidencyPlannerFailure, match="out_of_order_access_step"):
        rp.plan_residency(
            case_id="c-step-ooo",
            tier_budgets=_BUDGETS,
            items=items,
            access_events=[{"step": 2, "item_id": "item-a"}, {"step": 1, "item_id": "item-b"}],
            as_of_utc=_AS_OF,
        )
    with pytest.raises(rp.ResidencyPlannerFailure, match="duplicate_access_step"):
        rp.plan_residency(
            case_id="c-step-dup",
            tier_budgets=_BUDGETS,
            items=items,
            access_events=[{"step": 1, "item_id": "item-a"}, {"step": 1, "item_id": "item-b"}],
            as_of_utc=_AS_OF,
        )
    with pytest.raises(rp.ResidencyPlannerFailure, match="excessive_access_step_gap"):
        rp.plan_residency(
            case_id="c-step-gap",
            tier_budgets=_BUDGETS,
            items=items,
            access_events=[{"step": 0, "item_id": "item-a"}, {"step": 10**6, "item_id": "item-b"}],
            as_of_utc=_AS_OF,
        )

    # Decay applies per step delta (gap=3 -> decay**3)
    p_gap = rp.plan_residency(
        case_id="c-step-delta",
        tier_budgets=_BUDGETS,
        items=items,
        access_events=[{"step": 0, "item_id": "item-a"}, {"step": 3, "item_id": "item-b"}],
        policy={"decay": 0.5},
        as_of_utc=_AS_OF,
    )
    assert math.isclose(p_gap["per_item"]["item-a"]["decay_score"], 0.125)
    assert p_gap["decay_rule"] == "per_step_delta"
    # Honest tier_stats: hot hits are not warm/cold misses; empty tiers report 0 misses
    assert p_gap["tier_stats"]["hot"]["hits"] == 2
    assert p_gap["tier_stats"]["hot"]["misses"] == 0
    assert p_gap["tier_stats"]["warm"]["misses"] == 0
    assert p_gap["tier_stats"]["cold"]["misses"] == 0
    assert p_gap["cost_accounting"] == "unbudgeted_item_cost_metadata_only"

    # Duplicate content_digest and cross-surface source_surface flagged
    dig = "sha256:" + ("a" * 64)
    p_contra = rp.plan_residency(
        case_id="c-contra",
        surface="generic_fixture",
        tier_budgets=_BUDGETS,
        items=[
            {**_item("item-1", size=20), "content_digest": dig, "source_surface": "context_economizer"},
            {**_item("item-2", size=20), "content_digest": dig, "source_surface": "generic_fixture"},
        ],
        access_events=[{"step": 0, "item_id": "item-1"}],
        as_of_utc=_AS_OF,
    )
    assert any("duplicate_content_digest" in c for c in p_contra["contradictions"])
    assert any("cross_surface_source:context_economizer" in c for c in p_contra["contradictions"])

    # Missing tier_budgets still validates items/events/profile shape
    with pytest.raises(rp.ResidencyPlannerFailure, match="type_error"):
        rp.plan_residency(
            case_id="c-mb-bad-item",
            tier_budgets=None,
            items=[{"item_id": "item-1", "declared_tier": "hot", "size": "bad"}],
            as_of_utc=_AS_OF,
        )

    # adaptation_mode="on" with adapt_swaps=0 must NOT read planned
    p_noop = rp.plan_residency(
        case_id="c-noop-adapt",
        tier_budgets=_BUDGETS,
        items=items,
        access_events=[{"step": 0, "item_id": "item-a"}],
        policy={"adaptation_mode": "on", "adapt_swaps": 0},
        as_of_utc=_AS_OF,
    )
    assert p_noop["verdict"] == "partial"
    assert "adaptation_no_op_swaps_zero" in p_noop["reasons"]
