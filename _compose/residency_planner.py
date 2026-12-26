"""Measured working-set residency planner under hard tier budgets (Strata #1).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #1):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. Manifests and profiles are parsed strictly as inert data.
- Declares three tiers (``hot``, ``warm``, ``cold``) with hard budgets per tier.
  Admission happens strictly within budget; every eviction emits a receipt
  recording what, why, measured ``last_use_step``, ``hit_count``, and
  ``decay_score``.
- Hit/miss accounting is derived strictly by replaying access events (never
  trusted from caller-supplied counts). Every miss reads ``miss_status="unknown"``
  and ``absence_claimable=False`` is present on every verdict, record, eviction
  receipt, and KG export.
- Adaptation knobs (``adapt_every``, ``adapt_swaps``, ``decay``) carry strict
  bounded policy floors. ``adaptation_mode="off"`` is a declared mode, not a
  hidden default. When ``adaptation_mode="on"``, the planner also executes the
  static baseline on the exact same access trace and surfaces any hit-rate
  regression (``verdict="degraded_regressed"``, ``adaptation_regressed=True``,
  ``recommended_action="disable_adaptation"`` — Strata -13-22% lesson).
- Persisted profile pre-fill ranks observed frequencies and is sealed as data
  with declared provenance. A profile is a claim, never truth
  (``profile_is_claim_not_truth=True``); stale profiles read ``stale`` and are
  never pre-filled as current; cross-surface/cross-fleet replays are rejected.
- Shape over label: items carrying favourable labels (``clean``, ``verified``,
  ``full``, ``latest``, ``safe``, ``hot``, ``pinned``) that exceed budget or
  pin-share floor are evicted/refused by size shape with contradiction named.
- Unkeyed SHA-256 seals (``rspp:``, ``rspl:``) provide tamper-evidence against
  accidental edits and inconsistent re-seals, not keyed cryptographic
  signatures. ``verify_plan_receipt`` re-derives every verdict and count from
  source records and rejects disagreements including re-sealed forgeries.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

POLICY_SCHEMA = "residency_planner.policy/1"
ITEM_SCHEMA = "residency_planner.item/1"
PROFILE_SCHEMA = "residency_planner.profile/1"
EVENT_SCHEMA = "residency_planner.access_event/1"
EVICTION_SCHEMA = "residency_planner.eviction/1"
PLAN_SCHEMA = "residency_planner.plan/1"
KG_TRIPLES_SCHEMA = "residency_planner.kg_triples/1"

PROFILE_SEAL_PREFIX = "rspp:"
PLAN_SEAL_PREFIX = "rspl:"

TIERS: tuple[str, ...] = ("hot", "warm", "cold")
ADAPTATION_MODES: tuple[str, ...] = ("off", "on")
VERDICTS: tuple[str, ...] = ("planned", "degraded_regressed", "partial", "blocked", "unknown")
MISS_STATUS = "unknown"

VALID_SURFACES: tuple[str, ...] = (
    "context_economizer",
    "knowledge_image_mount",
    "generic_fixture",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "skill_runtime_loader",
    "live_drive_archive_tier",
    "live_model_kv_cache",
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "hot",
        "pinned",
        "authoritative",
        "optimal",
        "fresh",
    }
)

# Strict ASCII-safe identifier discipline blocks homoglyphs & zero-width chars.
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_PROFILE_SEAL_RX = re.compile(r"^rspp:[0-9a-f]{64}$")
_PLAN_SEAL_RX = re.compile(r"^rspl:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_SAFE_INT = 1_000_000_000
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_ACCESS_STEP_GAP = 10_000
PROFILE_SEED_SCORE_CAP = 1.0

# Hard policy floors / ceilings / defaults (null policy never weaker than defaults).
TIER_BUDGET_FLOOR = 1
TIER_BUDGET_CEILING = 100_000_000
ITEM_SIZE_FLOOR = 1
ITEM_SIZE_CEILING = 100_000_000
ITEM_COST_CEILING = 100_000_000.0

ADAPT_EVERY_FLOOR = 1
ADAPT_EVERY_CEILING = 10_000
ADAPT_SWAPS_FLOOR = 0
ADAPT_SWAPS_CEILING = 16
DECAY_FLOOR = 0.05
DECAY_CEILING = 0.99
MAX_PINNED_SHARE_FLOOR = 0.0
MAX_PINNED_SHARE_CEILING = 0.50
PROFILE_MAX_AGE_FLOOR = 60
PROFILE_MAX_AGE_CEILING = 30 * 86_400

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "adaptation_mode": "off",
    "adapt_every": 2,
    "adapt_swaps": 1,
    "decay": 0.85,
    "max_pinned_share": 0.25,
    "profile_max_age_seconds": 86_400,
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY)
ALLOWED_BUDGET_KEYS = frozenset(TIERS)
ALLOWED_ITEM_KEYS = frozenset(
    {
        "schema",
        "item_id",
        "declared_tier",
        "size",
        "cost",
        "pinned",
        "declared_label",
        "source_surface",
        "content_digest",
    }
)
ALLOWED_EVENT_KEYS = frozenset({"schema", "step", "item_id"})
ALLOWED_PROFILE_KEYS = frozenset(
    {
        "schema",
        "profile_id",
        "surface",
        "fleet_id",
        "created_at_utc",
        "observations",
        "provenance",
        "declared_label",
        "profile_seal",
    }
)
ALLOWED_OBS_KEYS = frozenset({"item_id", "observed_hits", "last_use_step", "size"})
ALLOWED_PROVENANCE_KEYS = frozenset({"source_label", "recorded_at_utc", "derivation"})
ALLOWED_REQUEST_KEYS = frozenset(
    {
        "schema",
        "case_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "tier_budgets",
        "items",
        "access_events",
        "policy",
        "profile",
        "declared_label",
        "declared_scope",
    }
)

RESIDENCY_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (rspp:/rspl:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; verify_plan_receipt re-derives every verdict and count from source records.",
    "Persisted residency profiles are recorded observation claims with declared provenance, never attested ground truth (profile_is_claim_not_truth is always true); stale, future-dated (created_at_utc or provenance.recorded_at_utc), or ghost-item profiles never read fresh/planned.",
    "Profile score seeding is normalized and capped at PROFILE_SEED_SCORE_CAP=1.0 so observed_hits cannot seed an unevictable decay score.",
    "Access events require strictly increasing steps with bounded gap (MAX_ACCESS_STEP_GAP=10000); decay applies per step delta (decay ** delta) and last_use_step never regresses.",
    "Item cost is unbudgeted metadata only (cost_accounting='unbudgeted_item_cost_metadata_only'); residency planning makes no cost-savings claim.",
    "Every miss reads miss_status='unknown' and absence_claimable is always false: non-residency never proves an item does not exist elsewhere.",
    "Hit rates and regression deltas are measured strictly over the supplied offline/fixture access trace; they do not predict future live workload hit rates or total session/billing cost.",
    "Wired surfaces: context_economizer and knowledge_image_mount. De-scoped (unwired) surfaces: skill_runtime_loader, live_drive_archive_tier, live_model_kv_cache.",
)


class ResidencyPlannerFailure(ValueError):
    """Structured rejection raised for invalid types, policy abuse, forgery, or replay."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ResidencyPlannerFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise ResidencyPlannerFailure("non_finite_json_number", f"Rejected JSON constant: {token!r}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise ResidencyPlannerFailure("type_error", "raw_text must be a str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise ResidencyPlannerFailure("oversize_input", f"JSON exceeds max_bytes={max_bytes}")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_dup_keys,
            parse_constant=_reject_json_constant,
        )
    except ResidencyPlannerFailure:
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        raise ResidencyPlannerFailure("malformed_json", str(exc)) from exc


def _check_unknown_keys(obj: Mapping[str, Any], allowed: frozenset[str], ctx: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise ResidencyPlannerFailure("unknown_key", f"Unknown key(s) in {ctx}: {unknown}")


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise ResidencyPlannerFailure("type_error", f"{field} must be a str")
    if not _SAFE_ID_RX.match(val):
        raise ResidencyPlannerFailure("invalid_id", f"{field} failed ASCII-safe ID check: {val!r}")
    return val


def _check_strict_int_range(val: Any, field: str, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise ResidencyPlannerFailure("type_error", f"{field} must be a strict int (no bool/float/str)")
    if val < lo or val > hi:
        raise ResidencyPlannerFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _check_strict_float_range(val: Any, field: str, lo: float, hi: float) -> float:
    if not _is_strict_finite_number(val):
        raise ResidencyPlannerFailure("type_error", f"{field} must be a finite number (no bool/NaN/Inf/str)")
    fval = float(val)
    if fval < lo or fval > hi:
        raise ResidencyPlannerFailure("out_of_bounds", f"{field}={fval} outside [{lo}, {hi}]")
    return fval


def parse_iso_utc(raw: Any, field: str) -> datetime:
    if not isinstance(raw, str) or not _ISO_DT_Z_RX.match(raw):
        raise ResidencyPlannerFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ResidencyPlannerFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {raw!r}") from exc


def _check_label_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise ResidencyPlannerFailure("type_error", f"{field} must be str or null")
    if not _SAFE_ID_RX.match(val):
        raise ResidencyPlannerFailure("invalid_label", f"{field} failed ASCII-safe label check: {val!r}")
    return val


def _check_digest_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not _DIGEST_RX.match(val):
        raise ResidencyPlannerFailure("invalid_digest", f"{field} must match sha256:<64hex>")
    return val


def validate_policy(raw: Any) -> dict[str, Any]:
    """Validate policy with strict floors. ``None`` yields bounded defaults (never weaker)."""
    if raw is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, Mapping):
        raise ResidencyPlannerFailure("type_error", "policy must be an object or null")
    _check_unknown_keys(raw, ALLOWED_POLICY_KEYS, "policy")
    schema = raw.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise ResidencyPlannerFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    mode = raw.get("adaptation_mode", DEFAULT_POLICY["adaptation_mode"])
    if not isinstance(mode, str) or mode not in ADAPTATION_MODES:
        raise ResidencyPlannerFailure(
            "invalid_adaptation_mode",
            f"policy.adaptation_mode must be one of {ADAPTATION_MODES!r} (got {mode!r})",
        )

    adapt_every = _check_strict_int_range(
        raw.get("adapt_every", DEFAULT_POLICY["adapt_every"]),
        "policy.adapt_every",
        ADAPT_EVERY_FLOOR,
        ADAPT_EVERY_CEILING,
    )
    adapt_swaps = _check_strict_int_range(
        raw.get("adapt_swaps", DEFAULT_POLICY["adapt_swaps"]),
        "policy.adapt_swaps",
        ADAPT_SWAPS_FLOOR,
        ADAPT_SWAPS_CEILING,
    )
    decay = _check_strict_float_range(
        raw.get("decay", DEFAULT_POLICY["decay"]),
        "policy.decay",
        DECAY_FLOOR,
        DECAY_CEILING,
    )
    max_pinned_share = _check_strict_float_range(
        raw.get("max_pinned_share", DEFAULT_POLICY["max_pinned_share"]),
        "policy.max_pinned_share",
        MAX_PINNED_SHARE_FLOOR,
        MAX_PINNED_SHARE_CEILING,
    )
    profile_max_age = _check_strict_int_range(
        raw.get("profile_max_age_seconds", DEFAULT_POLICY["profile_max_age_seconds"]),
        "policy.profile_max_age_seconds",
        PROFILE_MAX_AGE_FLOOR,
        PROFILE_MAX_AGE_CEILING,
    )
    return {
        "schema": POLICY_SCHEMA,
        "adaptation_mode": mode,
        "adapt_every": adapt_every,
        "adapt_swaps": adapt_swaps,
        "decay": decay,
        "max_pinned_share": max_pinned_share,
        "profile_max_age_seconds": profile_max_age,
    }


def _validate_budgets(raw: Any) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        raise ResidencyPlannerFailure("type_error", "tier_budgets must be an object")
    _check_unknown_keys(raw, ALLOWED_BUDGET_KEYS, "tier_budgets")
    missing = sorted(set(TIERS) - set(raw.keys()))
    if missing:
        raise ResidencyPlannerFailure("missing_tier_budget", f"Missing required tier budget(s): {missing}")
    return {
        tier: _check_strict_int_range(raw[tier], f"tier_budgets.{tier}", TIER_BUDGET_FLOOR, TIER_BUDGET_CEILING)
        for tier in TIERS
    }


def _validate_item(raw: Any, idx: int, default_surface: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ResidencyPlannerFailure("type_error", f"items[{idx}] must be an object")
    _check_unknown_keys(raw, ALLOWED_ITEM_KEYS, f"items[{idx}]")
    if "schema" in raw and raw["schema"] != ITEM_SCHEMA:
        raise ResidencyPlannerFailure("invalid_schema", f"items[{idx}].schema must be {ITEM_SCHEMA!r}")
    if "item_id" not in raw:
        raise ResidencyPlannerFailure("missing_field", f"items[{idx}] missing item_id")
    item_id = _check_clean_id(raw["item_id"], f"items[{idx}].item_id")

    declared_tier = raw.get("declared_tier")
    if not isinstance(declared_tier, str) or declared_tier not in TIERS:
        raise ResidencyPlannerFailure("invalid_tier", f"items[{idx}].declared_tier must be one of {TIERS!r}")

    if "size" not in raw:
        raise ResidencyPlannerFailure("missing_field", f"items[{idx}] missing size")
    size = _check_strict_int_range(raw["size"], f"items[{idx}].size", ITEM_SIZE_FLOOR, ITEM_SIZE_CEILING)

    raw_cost = raw.get("cost")
    if raw_cost is None:
        cost = float(size)
    else:
        cost = _check_strict_float_range(raw_cost, f"items[{idx}].cost", 0.0001, ITEM_COST_CEILING)

    pinned = raw.get("pinned", False)
    if not isinstance(pinned, bool):
        raise ResidencyPlannerFailure("type_error", f"items[{idx}].pinned must be a strict bool")

    declared_label = _check_label_opt(raw.get("declared_label"), f"items[{idx}].declared_label")
    source_surface = raw.get("source_surface", default_surface)
    if not isinstance(source_surface, str) or source_surface not in VALID_SURFACES:
        raise ResidencyPlannerFailure(
            "invalid_surface",
            f"items[{idx}].source_surface must be one of {VALID_SURFACES!r}",
        )
    content_digest = _check_digest_opt(raw.get("content_digest"), f"items[{idx}].content_digest")

    return {
        "schema": ITEM_SCHEMA,
        "item_id": item_id,
        "declared_tier": declared_tier,
        "size": size,
        "cost": round(cost, 6),
        "pinned": pinned,
        "declared_label": declared_label,
        "source_surface": source_surface,
        "content_digest": content_digest,
    }


def _validate_access_event(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ResidencyPlannerFailure("type_error", f"access_events[{idx}] must be an object")
    _check_unknown_keys(raw, ALLOWED_EVENT_KEYS, f"access_events[{idx}]")
    if "schema" in raw and raw["schema"] != EVENT_SCHEMA:
        raise ResidencyPlannerFailure("invalid_schema", f"access_events[{idx}].schema must be {EVENT_SCHEMA!r}")
    if "step" not in raw:
        raise ResidencyPlannerFailure("missing_field", f"access_events[{idx}] missing step")
    step = _check_strict_int_range(raw["step"], f"access_events[{idx}].step", 0, MAX_SAFE_INT)
    if "item_id" not in raw:
        raise ResidencyPlannerFailure("missing_field", f"access_events[{idx}] missing item_id")
    item_id = _check_clean_id(raw["item_id"], f"access_events[{idx}].item_id")
    return {"step": step, "item_id": item_id}


def _validate_provenance(raw: Any, ctx: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ResidencyPlannerFailure("type_error", f"{ctx} must be an object")
    _check_unknown_keys(raw, ALLOWED_PROVENANCE_KEYS, ctx)
    source_label = _check_clean_id(raw.get("source_label"), f"{ctx}.source_label")
    recorded_at_utc = raw.get("recorded_at_utc")
    parse_iso_utc(recorded_at_utc, f"{ctx}.recorded_at_utc")
    derivation = _check_clean_id(raw.get("derivation"), f"{ctx}.derivation")
    return {
        "source_label": source_label,
        "recorded_at_utc": recorded_at_utc,
        "derivation": derivation,
    }


def _profile_seal_body(profile: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in profile.items() if k != "profile_seal"}


def compute_profile_seal(profile: Mapping[str, Any]) -> str:
    return PROFILE_SEAL_PREFIX + sha256_hex(canonical_json(_profile_seal_body(profile)))


def build_profile(
    *,
    profile_id: str,
    surface: str,
    fleet_id: str,
    created_at_utc: str,
    observations: Sequence[Mapping[str, Any]],
    provenance: Mapping[str, Any],
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a canonical residency profile (data claim with provenance, never truth)."""
    pid = _check_clean_id(profile_id, "profile.profile_id")
    if not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise ResidencyPlannerFailure("invalid_surface", f"profile.surface must be one of {VALID_SURFACES!r}")
    fid = _check_clean_id(fleet_id, "profile.fleet_id")
    parse_iso_utc(created_at_utc, "profile.created_at_utc")
    prov = _validate_provenance(provenance, "profile.provenance")
    label = _check_label_opt(declared_label, "profile.declared_label")
    if not isinstance(observations, Sequence) or isinstance(observations, (str, bytes)):
        raise ResidencyPlannerFailure("type_error", "profile.observations must be a list")

    norm_obs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, raw in enumerate(observations):
        if not isinstance(raw, Mapping):
            raise ResidencyPlannerFailure("type_error", f"profile.observations[{idx}] must be an object")
        _check_unknown_keys(raw, ALLOWED_OBS_KEYS, f"profile.observations[{idx}]")
        iid = _check_clean_id(raw.get("item_id"), f"profile.observations[{idx}].item_id")
        if iid in seen:
            raise ResidencyPlannerFailure("duplicate_profile_item_id", f"Duplicate item_id in profile: {iid!r}")
        seen.add(iid)
        obs_hits = _check_strict_int_range(
            raw.get("observed_hits"),
            f"profile.observations[{idx}].observed_hits",
            0,
            MAX_SAFE_INT,
        )
        last_step = _check_strict_int_range(
            raw.get("last_use_step"),
            f"profile.observations[{idx}].last_use_step",
            0,
            MAX_SAFE_INT,
        )
        size = _check_strict_int_range(
            raw.get("size"),
            f"profile.observations[{idx}].size",
            ITEM_SIZE_FLOOR,
            ITEM_SIZE_CEILING,
        )
        norm_obs.append(
            {
                "item_id": iid,
                "observed_hits": obs_hits,
                "last_use_step": last_step,
                "size": size,
            }
        )

    norm_obs.sort(key=lambda o: o["item_id"])
    prof: dict[str, Any] = {
        "schema": PROFILE_SCHEMA,
        "profile_id": pid,
        "surface": surface,
        "fleet_id": fid,
        "created_at_utc": created_at_utc,
        "observations": norm_obs,
        "provenance": prov,
    }
    if label is not None:
        prof["declared_label"] = label
    prof["profile_seal"] = compute_profile_seal(prof)
    return prof


def _validate_profile(
    raw: Any,
    *,
    expected_surface: str,
    expected_fleet_id: str,
    as_of_dt: datetime | None,
    max_age_seconds: int,
    items_by_id: Mapping[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """Validate seal, replay bindings, duplicate ids, size match, and staleness of a profile."""
    if not isinstance(raw, Mapping):
        raise ResidencyPlannerFailure("type_error", "profile must be an object or null")
    _check_unknown_keys(raw, ALLOWED_PROFILE_KEYS, "profile")
    if raw.get("schema") != PROFILE_SCHEMA:
        raise ResidencyPlannerFailure("invalid_schema", f"profile.schema must be {PROFILE_SCHEMA!r}")

    seal = raw.get("profile_seal")
    if not isinstance(seal, str) or not _PROFILE_SEAL_RX.match(seal):
        raise ResidencyPlannerFailure("invalid_profile_seal", "profile_seal missing or malformed")
    expected_seal = compute_profile_seal(raw)
    if seal != expected_seal:
        raise ResidencyPlannerFailure("forged_profile_seal", "profile_seal mismatch against canonical profile body")

    pid = _check_clean_id(raw.get("profile_id"), "profile.profile_id")
    surface = raw.get("surface")
    if not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise ResidencyPlannerFailure("invalid_surface", f"profile.surface invalid: {surface!r}")
    if surface != expected_surface:
        raise ResidencyPlannerFailure(
            "cross_surface_profile_replay",
            f"profile.surface={surface!r} does not match request surface={expected_surface!r}",
        )
    fleet_id = _check_clean_id(raw.get("fleet_id"), "profile.fleet_id")
    if fleet_id != expected_fleet_id:
        raise ResidencyPlannerFailure(
            "cross_fleet_profile_replay",
            f"profile.fleet_id={fleet_id!r} does not match request fleet_id={expected_fleet_id!r}",
        )

    created_raw = raw.get("created_at_utc")
    created_dt = parse_iso_utc(created_raw, "profile.created_at_utc")
    prov = _validate_provenance(raw.get("provenance"), "profile.provenance")
    recorded_dt = parse_iso_utc(prov["recorded_at_utc"], "profile.provenance.recorded_at_utc")
    label = _check_label_opt(raw.get("declared_label"), "profile.declared_label")

    raw_obs = raw.get("observations")
    if not isinstance(raw_obs, Sequence) or isinstance(raw_obs, (str, bytes)):
        raise ResidencyPlannerFailure("type_error", "profile.observations must be a list")

    obs_list: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, entry in enumerate(raw_obs):
        if not isinstance(entry, Mapping):
            raise ResidencyPlannerFailure("type_error", f"profile.observations[{idx}] must be an object")
        _check_unknown_keys(entry, ALLOWED_OBS_KEYS, f"profile.observations[{idx}]")
        iid = _check_clean_id(entry.get("item_id"), f"profile.observations[{idx}].item_id")
        if iid in seen:
            raise ResidencyPlannerFailure("duplicate_profile_item_id", f"Duplicate item_id in profile: {iid!r}")
        seen.add(iid)
        obs_hits = _check_strict_int_range(
            entry.get("observed_hits"),
            f"profile.observations[{idx}].observed_hits",
            0,
            MAX_SAFE_INT,
        )
        last_step = _check_strict_int_range(
            entry.get("last_use_step"),
            f"profile.observations[{idx}].last_use_step",
            0,
            MAX_SAFE_INT,
        )
        size = _check_strict_int_range(
            entry.get("size"),
            f"profile.observations[{idx}].size",
            ITEM_SIZE_FLOOR,
            ITEM_SIZE_CEILING,
        )
        if iid in items_by_id and items_by_id[iid]["size"] != size:
            raise ResidencyPlannerFailure(
                "profile_size_mismatch",
                f"profile size={size} disagrees with item {iid!r} size={items_by_id[iid]['size']}",
            )
        obs_list.append(
            {
                "item_id": iid,
                "observed_hits": obs_hits,
                "last_use_step": last_step,
                "size": size,
            }
        )

    ghost_item_ids = sorted(o["item_id"] for o in obs_list if o["item_id"] not in items_by_id)
    contradictions: list[str] = []
    if as_of_dt is None:
        status = "unknown"
        stale = False
        age_seconds: int | None = None
        prefill_allowed = False
    else:
        age = (as_of_dt - created_dt).total_seconds()
        prov_age = (as_of_dt - recorded_dt).total_seconds()
        age_seconds = int(age)
        if age < -MAX_FUTURE_SKEW_SECONDS or prov_age < -MAX_FUTURE_SKEW_SECONDS:
            status = "future_skew"
            stale = True
            prefill_allowed = False
            if age < -MAX_FUTURE_SKEW_SECONDS:
                contradictions.append("profile_timestamp_in_future")
            if prov_age < -MAX_FUTURE_SKEW_SECONDS:
                contradictions.append("profile_provenance_timestamp_in_future")
        elif age > max_age_seconds:
            status = "stale"
            stale = True
            prefill_allowed = False
            if label in FAVOURABLE_LABELS:
                contradictions.append(f"profile_label_{label}_contradicts_stale_profile")
        elif ghost_item_ids:
            status = "partial"
            stale = False
            prefill_allowed = True
            contradictions.append(f"profile_ghost_items:{','.join(ghost_item_ids)}")
            if label in FAVOURABLE_LABELS:
                contradictions.append(f"profile_label_{label}_contradicts_ghost_profile")
        else:
            status = "fresh"
            stale = False
            prefill_allowed = True

    meta = {
        "profile_id": pid,
        "surface": surface,
        "fleet_id": fleet_id,
        "created_at_utc": created_raw,
        "age_seconds": age_seconds,
        "max_age_seconds": max_age_seconds,
        "status": status,
        "stale": stale,
        "prefill_applied": prefill_allowed and any(o["item_id"] in items_by_id for o in obs_list),
        "observation_count": len(obs_list),
        "ghost_item_ids": ghost_item_ids,
        "declared_label": label,
        "profile_seal": seal,
        "profile_is_claim_not_truth": True,
        "provenance": copy.deepcopy(dict(raw["provenance"])),
    }
    return meta, obs_list, contradictions


def _plan_seal_body(plan: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in plan.items() if k != "plan_seal"}


def compute_plan_seal(plan: Mapping[str, Any]) -> str:
    return PLAN_SEAL_PREFIX + sha256_hex(canonical_json(_plan_seal_body(plan)))


def _make_eviction_receipt(
    *,
    step: int,
    item: Mapping[str, Any],
    from_tier: str | None,
    to_tier: str | None,
    reason: str,
    last_use_step: int | None,
    hit_count: int,
    decay_score: float,
    pinned_at_eviction: bool,
) -> dict[str, Any]:
    label = item.get("declared_label")
    contradicts = bool(
        pinned_at_eviction
        or from_tier == "hot" and item.get("declared_tier") == "hot"
        or (label in FAVOURABLE_LABELS)
    )
    return {
        "schema": EVICTION_SCHEMA,
        "step": step,
        "item_id": item["item_id"],
        "from_tier": from_tier,
        "to_tier": to_tier,
        "reason": reason,
        "size": item["size"],
        "measured_last_use_step": last_use_step,
        "measured_hit_count": hit_count,
        "measured_decay_score": round(decay_score, 6),
        "pinned_at_eviction": pinned_at_eviction,
        "declared_label": label,
        "label_contradicts_shape": contradicts,
        "absence_claimable": False,
    }


def _simulate_regime(
    *,
    items_by_id: dict[str, dict[str, Any]],
    tier_budgets: dict[str, int],
    access_events: list[dict[str, Any]],
    policy: dict[str, Any],
    profile_obs: list[dict[str, Any]],
    prefill_allowed: bool,
    adaptation_mode: str,
) -> dict[str, Any]:
    """Run deterministic placement + access replay + optional bounded adaptation."""
    decay = policy["decay"]
    adapt_every = policy["adapt_every"]
    adapt_swaps = policy["adapt_swaps"]
    max_pinned_share = policy["max_pinned_share"]

    hot_budget = tier_budgets["hot"]
    pinned_budget_cap = math.floor(hot_budget * max_pinned_share)

    residents: dict[str, list[str]] = {"hot": [], "warm": [], "cold": []}
    unplaced: list[str] = []
    item_tier: dict[str, str | None] = {iid: None for iid in items_by_id}
    item_hits: dict[str, int] = {iid: 0 for iid in items_by_id}
    item_misses: dict[str, int] = {iid: 0 for iid in items_by_id}
    item_last_use: dict[str, int | None] = {iid: None for iid in items_by_id}
    item_score: dict[str, float] = {iid: 0.0 for iid in items_by_id}
    item_evictions: dict[str, int] = {iid: 0 for iid in items_by_id}
    granted_pins: set[str] = set()
    pin_denied_ids: set[str] = set()
    evictions: list[dict[str, Any]] = []
    contradictions: list[str] = []

    def tier_used(tier: str) -> int:
        return sum(items_by_id[iid]["size"] for iid in residents[tier])

    def place_fallback(iid: str, prefer: tuple[str, ...]) -> str | None:
        sz = items_by_id[iid]["size"]
        for t in prefer:
            if tier_used(t) + sz <= tier_budgets[t]:
                residents[t].append(iid)
                item_tier[iid] = t
                return t
        unplaced.append(iid)
        item_tier[iid] = None
        return None

    # Profile rank map (used only if prefill_allowed is True).
    obs_by_id: dict[str, dict[str, Any]] = {}
    if prefill_allowed:
        for o in profile_obs:
            if o["item_id"] in items_by_id:
                obs_by_id[o["item_id"]] = o

    # Deterministic initial admission order:
    # 1. Pinned items (sorted by item_id) subject to pinned_budget_cap & hot_budget.
    # 2. Profile-ranked items if prefill_allowed (highest observed_hits, last_use_step, item_id).
    # 3. Remaining declared_tier="hot" items (sorted by item_id).
    # 4. Declared warm items (sorted by item_id).
    # 5. Declared cold items (sorted by item_id).
    pinned_ids = sorted(iid for iid, it in items_by_id.items() if it["pinned"])
    pinned_used = 0

    for iid in pinned_ids:
        it = items_by_id[iid]
        sz = it["size"]
        if it["declared_tier"] != "hot":
            dest = place_fallback(iid, (it["declared_tier"], "warm", "cold"))
            evictions.append(
                _make_eviction_receipt(
                    step=-1,
                    item=it,
                    from_tier=it["declared_tier"],
                    to_tier=dest,
                    reason="pinned_non_hot_tier_placed_by_declared_tier",
                    last_use_step=None,
                    hit_count=0,
                    decay_score=0.0,
                    pinned_at_eviction=True,
                )
            )
            item_evictions[iid] += 1
            pin_denied_ids.add(iid)
            contradictions.append(f"item:{iid}:pinned_on_non_hot_tier")
            continue

        if sz > hot_budget:
            dest = place_fallback(iid, ("warm", "cold"))
            evictions.append(
                _make_eviction_receipt(
                    step=-1,
                    item=it,
                    from_tier="hot",
                    to_tier=dest,
                    reason="exceeds_tier_budget_by_size",
                    last_use_step=None,
                    hit_count=0,
                    decay_score=0.0,
                    pinned_at_eviction=True,
                )
            )
            item_evictions[iid] += 1
            pin_denied_ids.add(iid)
            contradictions.append(f"item:{iid}:pinned_exceeds_hot_budget_by_size")
            continue

        if pinned_used + sz > pinned_budget_cap:
            dest = place_fallback(iid, ("warm", "cold"))
            evictions.append(
                _make_eviction_receipt(
                    step=-1,
                    item=it,
                    from_tier="hot",
                    to_tier=dest,
                    reason="pinned_share_floor_exceeded",
                    last_use_step=None,
                    hit_count=0,
                    decay_score=0.0,
                    pinned_at_eviction=True,
                )
            )
            item_evictions[iid] += 1
            pin_denied_ids.add(iid)
            contradictions.append(f"item:{iid}:pinned_share_floor_exceeded")
            continue

        residents["hot"].append(iid)
        item_tier[iid] = "hot"
        granted_pins.add(iid)
        pinned_used += sz

    remaining_ids = [iid for iid in items_by_id if iid not in item_tier or item_tier[iid] is None]
    remaining_ids = [iid for iid in remaining_ids if iid not in unplaced]

    # Seed profile-observed items into hot in ranked order first (if prefill_allowed).
    prefilled_ids: list[str] = []
    if prefill_allowed and obs_by_id:
        ranked_profile = sorted(
            (iid for iid in remaining_ids if iid in obs_by_id),
            key=lambda iid: (-obs_by_id[iid]["observed_hits"], -obs_by_id[iid]["last_use_step"], iid),
        )
        max_obs_hits = max((obs_by_id[iid]["observed_hits"] for iid in obs_by_id), default=0)
        for iid in ranked_profile:
            it = items_by_id[iid]
            sz = it["size"]
            # Normalize and cap seeded decay_score to [0.0, PROFILE_SEED_SCORE_CAP]
            # so a profile cannot seed an effectively unevictable score.
            if max_obs_hits > 0:
                item_score[iid] = (obs_by_id[iid]["observed_hits"] / max_obs_hits) * PROFILE_SEED_SCORE_CAP
            else:
                item_score[iid] = 0.0
            if sz <= hot_budget and tier_used("hot") + sz <= hot_budget:
                residents["hot"].append(iid)
                item_tier[iid] = "hot"
                prefilled_ids.append(iid)
            else:
                dest = place_fallback(iid, ("warm", "cold"))
                reason = "exceeds_tier_budget_by_size" if sz > hot_budget else "hot_budget_overflow_on_prefill"
                evictions.append(
                    _make_eviction_receipt(
                        step=-1,
                        item=it,
                        from_tier="hot",
                        to_tier=dest,
                        reason=reason,
                        last_use_step=None,
                        hit_count=0,
                        decay_score=item_score[iid],
                        pinned_at_eviction=False,
                    )
                )
                item_evictions[iid] += 1
                if it["declared_label"] in FAVOURABLE_LABELS or it["declared_tier"] == "hot":
                    contradictions.append(f"item:{iid}:{reason}")

    # Place all remaining unplaced-yet items deterministically by declared_tier then item_id.
    placed_so_far = set(residents["hot"]) | set(residents["warm"]) | set(residents["cold"]) | set(unplaced)
    for tier in TIERS:
        tier_candidates = sorted(
            iid for iid, it in items_by_id.items() if it["declared_tier"] == tier and iid not in placed_so_far
        )
        for iid in tier_candidates:
            it = items_by_id[iid]
            sz = it["size"]
            if tier_used(tier) + sz <= tier_budgets[tier]:
                residents[tier].append(iid)
                item_tier[iid] = tier
            else:
                fallback_order = tuple(t for t in ("warm", "cold") if t != tier)
                dest = place_fallback(iid, fallback_order)
                reason = "exceeds_tier_budget_by_size" if sz > tier_budgets[tier] else f"{tier}_budget_overflow_initial"
                evictions.append(
                    _make_eviction_receipt(
                        step=-1,
                        item=it,
                        from_tier=tier,
                        to_tier=dest,
                        reason=reason,
                        last_use_step=None,
                        hit_count=0,
                        decay_score=item_score[iid],
                        pinned_at_eviction=False,
                    )
                )
                item_evictions[iid] += 1
                if it["declared_label"] in FAVOURABLE_LABELS or tier == "hot":
                    contradictions.append(f"item:{iid}:{reason}")
            placed_so_far.add(iid)

    # Replay access events in order.
    hot_hits = 0
    hot_misses = 0
    warm_hits = 0
    cold_hits = 0
    unresident_misses = 0
    swaps_executed = 0
    unknown_item_misses: list[str] = []
    access_log: list[dict[str, Any]] = []

    def _evict_from_hot(ev_id: str, step_num: int, reason: str) -> None:
        residents["hot"].remove(ev_id)
        ev_it = items_by_id[ev_id]
        dest = place_fallback(ev_id, ("warm", "cold"))
        evictions.append(
            _make_eviction_receipt(
                step=step_num,
                item=ev_it,
                from_tier="hot",
                to_tier=dest,
                reason=reason,
                last_use_step=item_last_use[ev_id],
                hit_count=item_hits[ev_id],
                decay_score=item_score[ev_id],
                pinned_at_eviction=False,
            )
        )
        item_evictions[ev_id] += 1

    def _remove_from_tier(iid: str, tier: str) -> None:
        residents[tier].remove(iid)

    def _run_adaptive_swaps(step_num: int) -> None:
        nonlocal swaps_executed
        for _ in range(adapt_swaps):
            non_hot = [
                iid
                for iid in (residents["warm"] + residents["cold"])
                if item_last_use[iid] is not None and items_by_id[iid]["size"] <= hot_budget - pinned_used
            ]
            if not non_hot:
                break
            non_hot.sort(
                key=lambda iid: (
                    -item_score[iid],
                    -(item_last_use[iid] if item_last_use[iid] is not None else -1),
                    -(item_hits[iid] + item_misses[iid]),
                    iid,
                )
            )
            cand = non_hot[0]
            cand_tier = item_tier[cand]
            if cand_tier not in ("warm", "cold"):
                break
            cand_size = items_by_id[cand]["size"]

            # Select coldest unpinned victim(s) strictly colder than candidate.
            free = hot_budget - tier_used("hot")
            need = cand_size - free
            victims: list[str] = []
            if need > 0:
                unpinned_hot = [iid for iid in residents["hot"] if iid not in granted_pins]
                unpinned_hot.sort(
                    key=lambda iid: (
                        item_score[iid],
                        item_last_use[iid] if item_last_use[iid] is not None else -1,
                        item_hits[iid],
                        iid,
                    )
                )
                freed = 0
                for vid in unpinned_hot:
                    if item_score[vid] >= item_score[cand]:
                        break
                    victims.append(vid)
                    freed += items_by_id[vid]["size"]
                    if freed >= need:
                        break
                if freed < need:
                    # Cannot profitably fit candidate without evicting hotter/pinned items.
                    continue

            # Remove candidate from its lower tier, evict victim(s), admit candidate into hot.
            _remove_from_tier(cand, cand_tier)
            for vid in victims:
                _evict_from_hot(vid, step_num, "adaptive_swap_eviction")
            residents["hot"].append(cand)
            item_tier[cand] = "hot"
            swaps_executed += 1

    # Replay access events in strictly increasing step order with delta decay.
    prev_step: int | None = None
    for idx, ev in enumerate(access_events):
        step_num = ev["step"]
        iid = ev["item_id"]

        if prev_step is None:
            decay_factor = decay
        else:
            step_delta = step_num - prev_step
            if step_delta < 0:
                raise ResidencyPlannerFailure(
                    "out_of_order_access_step",
                    f"access_events[{idx}].step={step_num} precedes previous step={prev_step}",
                )
            if step_delta == 0:
                raise ResidencyPlannerFailure(
                    "duplicate_access_step",
                    f"access_events[{idx}].step={step_num} duplicates previous step={prev_step}",
                )
            if step_delta > MAX_ACCESS_STEP_GAP:
                raise ResidencyPlannerFailure(
                    "excessive_access_step_gap",
                    f"access_events[{idx}] step gap {step_delta} exceeds MAX_ACCESS_STEP_GAP={MAX_ACCESS_STEP_GAP}",
                )
            decay_factor = decay ** step_delta
        prev_step = step_num

        # Decay all scores by step delta prior to recording this step's use.
        for k in item_score:
            item_score[k] *= decay_factor

        if iid not in items_by_id:
            hot_misses += 1
            unresident_misses += 1
            unknown_item_misses.append(iid)
            access_log.append(
                {
                    "step": step_num,
                    "item_id": iid,
                    "outcome": "miss",
                    "resident_tier": None,
                    "miss_status": MISS_STATUS,
                    "absence_claimable": False,
                }
            )
        else:
            cur_tier = item_tier[iid]
            item_last_use[iid] = step_num if item_last_use[iid] is None else max(item_last_use[iid], step_num)
            item_score[iid] += 1.0
            if cur_tier == "hot":
                hot_hits += 1
                item_hits[iid] += 1
                access_log.append(
                    {
                        "step": step_num,
                        "item_id": iid,
                        "outcome": "hit",
                        "resident_tier": "hot",
                        "miss_status": None,
                        "absence_claimable": False,
                    }
                )
            else:
                hot_misses += 1
                item_misses[iid] += 1
                if cur_tier == "warm":
                    warm_hits += 1
                elif cur_tier == "cold":
                    cold_hits += 1
                else:
                    unresident_misses += 1
                access_log.append(
                    {
                        "step": step_num,
                        "item_id": iid,
                        "outcome": "miss",
                        "resident_tier": cur_tier,
                        "miss_status": MISS_STATUS,
                        "absence_claimable": False,
                    }
                )

        if adaptation_mode == "on" and (idx + 1) % adapt_every == 0:
            _run_adaptive_swaps(step_num)

    total_accesses = len(access_events)
    hot_hit_rate = round(hot_hits / total_accesses, 6) if total_accesses > 0 else None

    # Enforce strict invariant: no item is resident in more than one tier.
    seen_res: set[str] = set()
    for t in TIERS:
        for iid in residents[t]:
            if iid in seen_res:
                raise ResidencyPlannerFailure("internal_invariant_violation", f"Duplicate residency for {iid!r}")
            seen_res.add(iid)

    per_item: dict[str, dict[str, Any]] = {}
    for iid in sorted(items_by_id):
        it = items_by_id[iid]
        per_item[iid] = {
            "item_id": iid,
            "declared_tier": it["declared_tier"],
            "resident_tier": item_tier[iid],
            "size": it["size"],
            "cost": it["cost"],
            "pinned_requested": it["pinned"],
            "pinned_granted": iid in granted_pins,
            "declared_label": it["declared_label"],
            "hits": item_hits[iid],
            "misses": item_misses[iid],
            "miss_status": MISS_STATUS if item_misses[iid] > 0 else None,
            "last_use_step": item_last_use[iid],
            "decay_score": round(item_score[iid], 6),
            "eviction_count": item_evictions[iid],
            "absence_claimable": False,
        }

    tier_stats: dict[str, dict[str, Any]] = {}
    for t in TIERS:
        used = tier_used(t)
        budget = tier_budgets[t]
        if t == "hot":
            t_hits = hot_hits
            t_misses = hot_misses
            denom = total_accesses
        elif t == "warm":
            if residents["warm"]:
                t_hits = warm_hits
                t_misses = max(0, hot_misses - warm_hits)
                denom = t_hits + t_misses
            else:
                t_hits = 0
                t_misses = 0
                denom = 0
        else:
            if residents["cold"]:
                t_hits = cold_hits
                t_misses = max(0, hot_misses - warm_hits - cold_hits)
                denom = t_hits + t_misses
            else:
                t_hits = 0
                t_misses = 0
                denom = 0
        tier_stats[t] = {
            "budget": budget,
            "used": used,
            "free": budget - used,
            "resident_count": len(residents[t]),
            "residents": sorted(residents[t]),
            "hits": t_hits,
            "misses": t_misses,
            "miss_status": MISS_STATUS if t_misses > 0 else None,
            "hit_rate": round(t_hits / denom, 6) if denom > 0 else None,
            "absence_claimable": False,
        }

    return {
        "residents": {t: sorted(residents[t]) for t in TIERS},
        "unplaced": sorted(unplaced),
        "prefilled_hot_ids": sorted(prefilled_ids),
        "granted_pins": sorted(granted_pins),
        "pin_denied_ids": sorted(pin_denied_ids),
        "pinned_budget_cap": pinned_budget_cap,
        "pinned_used": pinned_used,
        "tier_stats": tier_stats,
        "per_item": per_item,
        "total_accesses": total_accesses,
        "hot_hits": hot_hits,
        "hot_misses": hot_misses,
        "warm_hits": warm_hits,
        "cold_hits": cold_hits,
        "unresident_misses": unresident_misses,
        "unknown_item_misses": sorted(set(unknown_item_misses)),
        "hot_hit_rate": hot_hit_rate,
        "swaps_executed": swaps_executed,
        "evictions": evictions,
        "eviction_count": len(evictions),
        "contradictions": sorted(set(contradictions)),
        "access_log": access_log,
    }


def plan_residency(
    *,
    case_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-default",
    as_of_utc: str | None = None,
    tier_budgets: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    access_events: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    profile: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Plan working-set residency under hard tier budgets with measured hit/miss & eviction receipts.

    Missing/empty/null inputs return honest ``unknown``/``partial`` records
    (never fabricated pass). Abuse inputs (unknown policy keys, bool-as-int,
    NaN/Inf, duplicate JSON/item ids, forged seals, cross-surface/cross-fleet
    replay, out-of-bounds budgets/decay/swaps) raise ``ResidencyPlannerFailure``.
    """
    eff_policy = validate_policy(policy)
    eff_label = _check_label_opt(declared_label, "declared_label")
    eff_scope = _check_label_opt(declared_scope, "declared_scope")

    if surface is None or not isinstance(surface, str) or surface not in VALID_SURFACES:
        if surface is None:
            eff_surface = "unknown"
        else:
            raise ResidencyPlannerFailure("invalid_surface", f"surface must be one of {VALID_SURFACES!r}")
    else:
        eff_surface = surface

    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else "unknown"
    eff_case = _check_clean_id(case_id, "case_id") if case_id is not None else "unnamed-case"
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    reasons: list[str] = []
    contradictions: list[str] = []

    if eff_surface == "unknown":
        reasons.append("missing_surface")
    if eff_fleet == "unknown":
        reasons.append("missing_fleet_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    # Validate items, access_events, and profile shape before any early return.
    if items is None:
        items_list: list[dict[str, Any]] = []
        reasons.append("missing_items")
    elif not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        raise ResidencyPlannerFailure("type_error", "items must be a list or null")
    else:
        items_list = [
            _validate_item(raw, idx, eff_surface if eff_surface in VALID_SURFACES else "generic_fixture")
            for idx, raw in enumerate(items)
        ]
        if not items_list:
            reasons.append("empty_items")

    items_by_id: dict[str, dict[str, Any]] = {}
    digest_owners: dict[str, list[str]] = {}
    for it in items_list:
        iid = it["item_id"]
        if iid in items_by_id:
            raise ResidencyPlannerFailure("duplicate_item_id", f"Duplicate item_id: {iid!r}")
        items_by_id[iid] = it
        dig = it.get("content_digest")
        if dig is not None:
            digest_owners.setdefault(dig, []).append(iid)
        if eff_surface != "unknown" and it["source_surface"] != eff_surface:
            contradictions.append(f"item:{iid}:cross_surface_source:{it['source_surface']}")
    for dig, owners in sorted(digest_owners.items()):
        if len(owners) > 1:
            contradictions.append(f"duplicate_content_digest:{dig}:{','.join(sorted(owners))}")

    if access_events is None:
        events_list: list[dict[str, Any]] = []
        reasons.append("missing_access_events")
    elif not isinstance(access_events, Sequence) or isinstance(access_events, (str, bytes)):
        raise ResidencyPlannerFailure("type_error", "access_events must be a list or null")
    else:
        events_list = [_validate_access_event(raw, idx) for idx, raw in enumerate(access_events)]
        if not events_list:
            reasons.append("empty_access_events")
        prev_ev_step: int | None = None
        for idx, ev in enumerate(events_list):
            if prev_ev_step is not None:
                delta = ev["step"] - prev_ev_step
                if delta < 0:
                    raise ResidencyPlannerFailure(
                        "out_of_order_access_step",
                        f"access_events[{idx}].step={ev['step']} precedes previous step={prev_ev_step}",
                    )
                if delta == 0:
                    raise ResidencyPlannerFailure(
                        "duplicate_access_step",
                        f"access_events[{idx}].step={ev['step']} duplicates previous step={prev_ev_step}",
                    )
                if delta > MAX_ACCESS_STEP_GAP:
                    raise ResidencyPlannerFailure(
                        "excessive_access_step_gap",
                        f"access_events[{idx}] step gap {delta} exceeds MAX_ACCESS_STEP_GAP={MAX_ACCESS_STEP_GAP}",
                    )
            prev_ev_step = ev["step"]

    profile_meta: dict[str, Any] | None = None
    profile_obs: list[dict[str, Any]] = []
    prefill_allowed = False
    profile_status = "none"
    profile_stale = False
    if profile is not None:
        if eff_surface == "unknown" or eff_fleet == "unknown":
            raise ResidencyPlannerFailure(
                "missing_replay_binding",
                "Cannot validate profile without declared surface and fleet_id",
            )
        profile_meta, profile_obs, p_contra = _validate_profile(
            profile,
            expected_surface=eff_surface,
            expected_fleet_id=eff_fleet,
            as_of_dt=as_of_dt,
            max_age_seconds=eff_policy["profile_max_age_seconds"],
            items_by_id=items_by_id,
        )
        profile_status = profile_meta["status"]
        profile_stale = profile_meta["stale"]
        prefill_allowed = profile_status in ("fresh", "partial")
        contradictions.extend(p_contra)
        if profile_status in ("stale", "future_skew", "unknown"):
            reasons.append(f"profile_{profile_status}")
        elif profile_status == "partial":
            reasons.append("profile_ghost_items")

    # Missing/null tier_budgets => honest unknown (never fabricated pass), after shape validation.
    if tier_budgets is None or (isinstance(tier_budgets, Mapping) and len(tier_budgets) == 0):
        reasons.append("missing_tier_budgets")
        if eff_label in FAVOURABLE_LABELS:
            contradictions.append(f"declared_label_{eff_label}_contradicts_unknown_verdict")
        plan: dict[str, Any] = {
            "schema": PLAN_SCHEMA,
            "case_id": eff_case,
            "surface": eff_surface,
            "fleet_id": eff_fleet,
            "as_of_utc": as_of_utc,
            "verdict": "unknown",
            "reasons": sorted(set(reasons)),
            "policy": eff_policy,
            "adaptation_mode": eff_policy["adaptation_mode"],
            "adaptation_regressed": False,
            "recommended_action": "none",
            "active_hot_hit_rate": None,
            "static_baseline_hot_hit_rate": None,
            "hit_rate_delta": None,
            "swaps_executed": 0,
            "tier_budgets": None,
            "tier_stats": None,
            "per_item": {},
            "residents": {t: [] for t in TIERS},
            "unplaced": [],
            "prefilled_hot_ids": [],
            "granted_pins": [],
            "pin_denied_ids": [],
            "pinned_budget_cap": None,
            "pinned_used": 0,
            "total_accesses": 0,
            "hot_hits": 0,
            "hot_misses": 0,
            "warm_hits": 0,
            "cold_hits": 0,
            "unresident_misses": 0,
            "unknown_item_misses": [],
            "denominator_policy": "all_access_events_including_misses_and_unknown",
            "decay_rule": "per_step_delta",
            "profile_seed_score_cap": PROFILE_SEED_SCORE_CAP,
            "cost_accounting": "unbudgeted_item_cost_metadata_only",
            "evictions": [],
            "eviction_count": 0,
            "profile_status": "none" if profile is None else profile_status,
            "profile_stale": profile_stale,
            "profile_is_claim_not_truth": True,
            "profile_meta": profile_meta,
            "declared_label": eff_label,
            "declared_scope": eff_scope,
            "label_contradicts_shape": bool(contradictions),
            "contradictions": sorted(set(contradictions)),
            "wired_surfaces": ["context_economizer", "knowledge_image_mount"],
            "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
            "limitations": list(RESIDENCY_LIMITATIONS),
            "absence_claimable": False,
        }
        plan["plan_seal"] = compute_plan_seal(plan)
        return plan

    eff_budgets = _validate_budgets(tier_budgets)

    active = _simulate_regime(
        items_by_id=items_by_id,
        tier_budgets=eff_budgets,
        access_events=events_list,
        policy=eff_policy,
        profile_obs=profile_obs,
        prefill_allowed=prefill_allowed,
        adaptation_mode=eff_policy["adaptation_mode"],
    )
    contradictions.extend(active["contradictions"])

    if eff_policy["adaptation_mode"] == "on":
        baseline = _simulate_regime(
            items_by_id=items_by_id,
            tier_budgets=eff_budgets,
            access_events=events_list,
            policy=eff_policy,
            profile_obs=profile_obs,
            prefill_allowed=prefill_allowed,
            adaptation_mode="off",
        )
        base_rate = baseline["hot_hit_rate"]
        act_rate = active["hot_hit_rate"]
        if act_rate is not None and base_rate is not None:
            delta = round(act_rate - base_rate, 6)
            regressed = act_rate < base_rate
        else:
            delta = None
            regressed = False
    else:
        base_rate = active["hot_hit_rate"]
        act_rate = active["hot_hit_rate"]
        delta = 0.0 if act_rate is not None else None
        regressed = False

    if regressed:
        reasons.append("adaptation_lowered_hit_rate_vs_static_baseline")
        recommended_action = "disable_adaptation"
    else:
        recommended_action = "none"

    if eff_policy["adaptation_mode"] == "on" and eff_policy["adapt_swaps"] == 0:
        reasons.append("adaptation_no_op_swaps_zero")

    if active["unknown_item_misses"]:
        reasons.append("unknown_item_miss_recorded")

    # Determine honest verdict.
    if not items_by_id:
        verdict = "unknown"
    elif regressed:
        verdict = "degraded_regressed"
    elif (
        not events_list
        or profile_status in ("stale", "future_skew", "unknown", "partial")
        or eff_surface == "unknown"
        or eff_fleet == "unknown"
        or as_of_dt is None
        or bool(active["unknown_item_misses"])
        or bool(active["unplaced"])
        or (eff_policy["adaptation_mode"] == "on" and eff_policy["adapt_swaps"] == 0)
    ):
        verdict = "partial"
    else:
        verdict = "planned"

    if eff_label in FAVOURABLE_LABELS and verdict != "planned":
        contradictions.append(f"declared_label_{eff_label}_contradicts_verdict_{verdict}")
    if eff_scope == "fleet" and eff_surface == "generic_fixture":
        contradictions.append("declared_scope_fleet_on_single_fixture_subset")

    plan = {
        "schema": PLAN_SCHEMA,
        "case_id": eff_case,
        "surface": eff_surface,
        "fleet_id": eff_fleet,
        "as_of_utc": as_of_utc,
        "verdict": verdict,
        "reasons": sorted(set(reasons)),
        "policy": eff_policy,
        "adaptation_mode": eff_policy["adaptation_mode"],
        "adaptation_regressed": regressed,
        "recommended_action": recommended_action,
        "active_hot_hit_rate": act_rate,
        "static_baseline_hot_hit_rate": base_rate,
        "hit_rate_delta": delta,
        "swaps_executed": active["swaps_executed"],
        "tier_budgets": eff_budgets,
        "tier_stats": active["tier_stats"],
        "per_item": active["per_item"],
        "residents": active["residents"],
        "unplaced": active["unplaced"],
        "prefilled_hot_ids": active["prefilled_hot_ids"],
        "granted_pins": active["granted_pins"],
        "pin_denied_ids": active["pin_denied_ids"],
        "pinned_budget_cap": active["pinned_budget_cap"],
        "pinned_used": active["pinned_used"],
        "total_accesses": active["total_accesses"],
        "hot_hits": active["hot_hits"],
        "hot_misses": active["hot_misses"],
        "warm_hits": active["warm_hits"],
        "cold_hits": active["cold_hits"],
        "unresident_misses": active["unresident_misses"],
        "unknown_item_misses": active["unknown_item_misses"],
        "denominator_policy": "all_access_events_including_misses_and_unknown",
        "decay_rule": "per_step_delta",
        "profile_seed_score_cap": PROFILE_SEED_SCORE_CAP,
        "cost_accounting": "unbudgeted_item_cost_metadata_only",
        "evictions": active["evictions"],
        "eviction_count": active["eviction_count"],
        "profile_status": profile_status,
        "profile_stale": profile_stale,
        "profile_is_claim_not_truth": True,
        "profile_meta": profile_meta,
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "label_contradicts_shape": bool(contradictions),
        "contradictions": sorted(set(contradictions)),
        "wired_surfaces": ["context_economizer", "knowledge_image_mount"],
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "limitations": list(RESIDENCY_LIMITATIONS),
        "absence_claimable": False,
    }
    plan["plan_seal"] = compute_plan_seal(plan)
    return plan


def verify_plan_receipt(
    plan: Mapping[str, Any],
    *,
    case_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-default",
    as_of_utc: str | None = None,
    tier_budgets: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    access_events: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    profile: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal and re-derive every verdict, hit/miss count, and eviction from source records."""
    if not isinstance(plan, Mapping):
        raise ResidencyPlannerFailure("type_error", "plan must be an object")
    if plan.get("schema") != PLAN_SCHEMA:
        raise ResidencyPlannerFailure("invalid_schema", f"plan.schema must be {PLAN_SCHEMA!r}")
    if plan.get("absence_claimable") is not False:
        raise ResidencyPlannerFailure("absence_claim_violation", "plan.absence_claimable must be strictly false")
    if plan.get("profile_is_claim_not_truth") is not True:
        raise ResidencyPlannerFailure("profile_claim_violation", "plan.profile_is_claim_not_truth must be strictly true")

    seal = plan.get("plan_seal")
    if not isinstance(seal, str) or not _PLAN_SEAL_RX.match(seal):
        raise ResidencyPlannerFailure("invalid_plan_seal", "plan_seal missing or malformed")
    if compute_plan_seal(plan) != seal:
        raise ResidencyPlannerFailure("forged_plan_seal", "plan_seal mismatch against canonical plan body")

    recomputed = plan_residency(
        case_id=case_id,
        surface=surface,
        fleet_id=fleet_id,
        as_of_utc=as_of_utc,
        tier_budgets=tier_budgets,
        items=items,
        access_events=access_events,
        policy=policy,
        profile=profile,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if recomputed["plan_seal"] != seal or canonical_json(dict(plan)) != canonical_json(recomputed):
        raise ResidencyPlannerFailure(
            "rederivation_mismatch",
            "Supplied (or re-sealed) plan disagrees with re-derived residency verdict/counts",
        )
    return {
        "verified": True,
        "plan_seal": seal,
        "verdict": recomputed["verdict"],
        "absence_claimable": False,
        "seal_kind": "unkeyed_sha256_tamper_evident",
    }


def build_items_from_knowledge_mount(
    mounted_view: Mapping[str, Any],
    *,
    default_tier: str = "warm",
    claim_tier: str = "hot",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Derive residency planner items strictly from a verified ``knowledge_image`` mounted view.

    Preserves ``claim_proven: False`` and ``absence_claimable: False``. Refuses
    unmounted, tampered, or invalid views.
    """
    from _compose.knowledge_image import verify_mounted_view

    if default_tier not in TIERS or claim_tier not in TIERS:
        raise ResidencyPlannerFailure("invalid_tier", "default_tier and claim_tier must be hot/warm/cold")
    ok, errs = verify_mounted_view(mounted_view)
    if not ok:
        raise ResidencyPlannerFailure("invalid_knowledge_mount", f"Mounted view failed verification: {errs}")
    if mounted_view.get("knowledge_status") != "mounted" or mounted_view.get("mounted") is not True:
        raise ResidencyPlannerFailure(
            "knowledge_mount_not_mounted",
            f"knowledge_status={mounted_view.get('knowledge_status')!r}, mounted={mounted_view.get('mounted')!r}",
        )
    if mounted_view.get("read_only") is not True:
        raise ResidencyPlannerFailure("knowledge_mount_not_readonly", "knowledge_image mount must be read_only=True")
    if mounted_view.get("claim_proven") is not False or mounted_view.get("absence_claimable") is not False:
        raise ResidencyPlannerFailure(
            "knowledge_invariant_violation",
            "knowledge_image mount must keep claim_proven=False and absence_claimable=False",
        )

    entries = mounted_view.get("entries") or []
    items: list[dict[str, Any]] = []
    for entry in entries:
        sz = max(1, len(canonical_json(entry).encode("utf-8")))
        kind = entry.get("kind")
        tier = claim_tier if kind == "claim" else default_tier
        items.append(
            {
                "schema": ITEM_SCHEMA,
                "item_id": entry["entry_id"],
                "declared_tier": tier,
                "size": sz,
                "cost": float(sz),
                "pinned": False,
                "declared_label": entry.get("authority_label"),
                "source_surface": "knowledge_image_mount",
                "content_digest": entry.get("entry_digest"),
            }
        )
    mount_meta = {
        "image_id": mounted_view.get("image_id"),
        "state_root": mounted_view.get("state_root"),
        "mount_seal": mounted_view.get("mount_seal"),
        "entry_count": len(items),
        "claim_proven": False,
        "absence_claimable": False,
    }
    return items, mount_meta


_REQUIRED_PLAN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "case_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "verdict",
        "policy",
        "adaptation_mode",
        "adaptation_regressed",
        "recommended_action",
        "active_hot_hit_rate",
        "static_baseline_hot_hit_rate",
        "hit_rate_delta",
        "swaps_executed",
        "tier_budgets",
        "tier_stats",
        "per_item",
        "residents",
        "unplaced",
        "total_accesses",
        "hot_hits",
        "hot_misses",
        "warm_hits",
        "cold_hits",
        "unresident_misses",
        "unknown_item_misses",
        "evictions",
        "eviction_count",
        "profile_status",
        "profile_is_claim_not_truth",
        "absence_claimable",
        "plan_seal",
    }
)


def _verify_plan_internal_consistency(plan: Mapping[str, Any]) -> None:
    """Verify seal and internal count/tier/resident/verdict invariants before KG projection."""
    missing = sorted(_REQUIRED_PLAN_KEYS - set(plan.keys()))
    if missing:
        raise ResidencyPlannerFailure("missing_plan_field", f"Plan missing required field(s): {missing}")
    if plan.get("schema") != PLAN_SCHEMA:
        raise ResidencyPlannerFailure("invalid_schema", f"Expected {PLAN_SCHEMA!r}")
    if plan.get("absence_claimable") is not False:
        raise ResidencyPlannerFailure("absence_claim_violation", "plan.absence_claimable must be strictly false")
    if plan.get("profile_is_claim_not_truth") is not True:
        raise ResidencyPlannerFailure("profile_claim_violation", "plan.profile_is_claim_not_truth must be strictly true")

    seal = plan.get("plan_seal")
    if not isinstance(seal, str) or not _PLAN_SEAL_RX.match(seal):
        raise ResidencyPlannerFailure("invalid_plan_seal", "plan_seal missing or malformed")
    if compute_plan_seal(plan) != seal:
        raise ResidencyPlannerFailure("forged_plan_seal", "plan_seal mismatch against canonical plan body")

    verdict = plan.get("verdict")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise ResidencyPlannerFailure("invalid_verdict", f"plan.verdict invalid: {verdict!r}")
    if not isinstance(plan.get("adaptation_regressed"), bool):
        raise ResidencyPlannerFailure("type_error", "plan.adaptation_regressed must be a strict bool")

    total = plan["total_accesses"]
    hot_hits = plan["hot_hits"]
    hot_misses = plan["hot_misses"]
    warm_hits = plan["warm_hits"]
    cold_hits = plan["cold_hits"]
    unres = plan["unresident_misses"]
    swaps = plan["swaps_executed"]
    ev_count = plan["eviction_count"]
    for name, val in (
        ("total_accesses", total),
        ("hot_hits", hot_hits),
        ("hot_misses", hot_misses),
        ("warm_hits", warm_hits),
        ("cold_hits", cold_hits),
        ("unresident_misses", unres),
        ("swaps_executed", swaps),
        ("eviction_count", ev_count),
    ):
        if not _is_strict_int(val) or val < 0:
            raise ResidencyPlannerFailure("type_error", f"plan.{name} must be a non-negative strict int")

    if hot_hits + hot_misses != total:
        raise ResidencyPlannerFailure("rederivation_mismatch", "hot_hits + hot_misses != total_accesses")
    if warm_hits + cold_hits + unres != hot_misses:
        raise ResidencyPlannerFailure("rederivation_mismatch", "warm_hits + cold_hits + unresident_misses != hot_misses")

    evictions = plan["evictions"]
    if not isinstance(evictions, list) or len(evictions) != ev_count:
        raise ResidencyPlannerFailure("rederivation_mismatch", "eviction_count != len(evictions)")

    act_rate = plan["active_hot_hit_rate"]
    expected_rate = round(hot_hits / total, 6) if total > 0 else None
    if expected_rate is None:
        if act_rate is not None:
            raise ResidencyPlannerFailure("rederivation_mismatch", "active_hot_hit_rate must be null when total_accesses=0")
    else:
        if not _is_strict_finite_number(act_rate) or round(float(act_rate), 6) != expected_rate:
            raise ResidencyPlannerFailure("rederivation_mismatch", "active_hot_hit_rate disagrees with hot_hits / total_accesses")

    per_item = plan["per_item"]
    if not isinstance(per_item, Mapping):
        raise ResidencyPlannerFailure("type_error", "plan.per_item must be an object")
    item_hits_sum = sum(info.get("hits", -1) for info in per_item.values() if isinstance(info, Mapping))
    if any(not isinstance(info, Mapping) or not _is_strict_int(info.get("hits")) or not _is_strict_int(info.get("misses")) for info in per_item.values()):
        raise ResidencyPlannerFailure("type_error", "plan.per_item entries must carry strict int hits/misses")
    if item_hits_sum != hot_hits:
        raise ResidencyPlannerFailure("rederivation_mismatch", "sum(per_item.hits) != hot_hits")
    item_misses_sum = sum(info["misses"] for info in per_item.values())
    if item_misses_sum > hot_misses:
        raise ResidencyPlannerFailure("rederivation_mismatch", "sum(per_item.misses) > hot_misses")

    residents = plan["residents"]
    if not isinstance(residents, Mapping) or set(residents.keys()) != set(TIERS):
        raise ResidencyPlannerFailure("type_error", "plan.residents must contain hot/warm/cold keys")
    seen_res: set[str] = set()
    for t in TIERS:
        t_list = residents[t]
        if not isinstance(t_list, list):
            raise ResidencyPlannerFailure("type_error", f"plan.residents.{t} must be a list")
        for iid in t_list:
            if iid in seen_res:
                raise ResidencyPlannerFailure("rederivation_mismatch", f"Duplicate resident {iid!r} across tiers")
            seen_res.add(iid)
            if iid not in per_item or per_item[iid].get("resident_tier") != t:
                raise ResidencyPlannerFailure("rederivation_mismatch", f"Resident {iid!r} disagrees with per_item")

    tier_stats = plan["tier_stats"]
    if tier_stats is not None:
        if not isinstance(tier_stats, Mapping):
            raise ResidencyPlannerFailure("type_error", "plan.tier_stats must be an object or null")
        for t in TIERS:
            ts = tier_stats.get(t)
            if not isinstance(ts, Mapping):
                raise ResidencyPlannerFailure("rederivation_mismatch", f"Missing tier_stats.{t}")
            if ts.get("resident_count") != len(residents[t]):
                raise ResidencyPlannerFailure("rederivation_mismatch", f"tier_stats.{t}.resident_count mismatch")
            used_sum = sum(per_item[iid]["size"] for iid in residents[t])
            if ts.get("used") != used_sum or used_sum > ts.get("budget", -1):
                raise ResidencyPlannerFailure("rederivation_mismatch", f"tier_stats.{t}.used/budget mismatch")
            if t == "hot" and (ts.get("hits") != hot_hits or ts.get("misses") != hot_misses):
                raise ResidencyPlannerFailure("rederivation_mismatch", "tier_stats.hot hits/misses mismatch")

    policy = plan.get("policy")
    pol_mode = policy.get("adaptation_mode") if isinstance(policy, Mapping) else None
    pol_swaps = policy.get("adapt_swaps") if isinstance(policy, Mapping) else None
    if plan["tier_budgets"] is None or len(per_item) == 0:
        if verdict != "unknown":
            raise ResidencyPlannerFailure("rederivation_mismatch", "Empty items or null tier_budgets cannot read non-unknown")
    elif plan["adaptation_regressed"]:
        if verdict != "degraded_regressed":
            raise ResidencyPlannerFailure("rederivation_mismatch", "adaptation_regressed=True requires verdict='degraded_regressed'")
    elif (
        total == 0
        or plan["profile_status"] in ("stale", "future_skew", "unknown", "partial")
        or plan["surface"] == "unknown"
        or plan["fleet_id"] == "unknown"
        or plan["as_of_utc"] is None
        or bool(plan["unknown_item_misses"])
        or bool(plan["unplaced"])
        or (pol_mode == "on" and pol_swaps == 0)
    ):
        if verdict == "planned":
            raise ResidencyPlannerFailure("rederivation_mismatch", "Incomplete/stale/unknown/regressed plan cannot read verdict='planned'")


def export_residency_kg_triples(
    plan: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal (and source re-derivation when supplied) before exporting residency KG triples."""
    if not isinstance(plan, Mapping):
        raise ResidencyPlannerFailure("type_error", "plan must be an object")
    _verify_plan_internal_consistency(plan)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise ResidencyPlannerFailure("type_error", "verify_source must be a mapping or null")
        verify_plan_receipt(plan, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(plan["plan_seal"])
    prov = f"residency_planner:{plan['case_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append(
            {
                "subject": subject,
                "predicate": predicate,
                "object": obj,
                "provenance": prov,
                "inferred": False,
            }
        )

    _add(subj, "residency_case_id", str(plan["case_id"]))
    _add(subj, "residency_surface", str(plan["surface"]))
    _add(subj, "residency_verdict", str(plan["verdict"]))
    _add(subj, "residency_export_verification", export_verification)
    _add(subj, "residency_adaptation_mode", str(plan["adaptation_mode"]))
    _add(subj, "residency_adaptation_regressed", str(bool(plan["adaptation_regressed"])).lower())
    _add(subj, "residency_recommended_action", str(plan["recommended_action"]))
    _add(subj, "residency_profile_status", str(plan["profile_status"]))
    _add(subj, "residency_profile_is_claim_not_truth", "true")
    _add(subj, "residency_total_accesses", str(plan["total_accesses"]))
    _add(subj, "residency_hot_hits", str(plan["hot_hits"]))
    _add(subj, "residency_hot_misses", str(plan["hot_misses"]))
    _add(subj, "residency_warm_hits", str(plan["warm_hits"]))
    _add(subj, "residency_cold_hits", str(plan["cold_hits"]))
    _add(subj, "residency_unresident_misses", str(plan["unresident_misses"]))
    _add(subj, "residency_eviction_count", str(plan["eviction_count"]))
    _add(subj, "residency_swaps_executed", str(plan["swaps_executed"]))
    _add(subj, "residency_active_hot_hit_rate", "unknown" if plan["active_hot_hit_rate"] is None else str(plan["active_hot_hit_rate"]))
    _add(subj, "residency_static_baseline_hot_hit_rate", "unknown" if plan["static_baseline_hot_hit_rate"] is None else str(plan["static_baseline_hot_hit_rate"]))
    _add(subj, "residency_absence_claimable", "false")

    tier_stats = plan.get("tier_stats") or {}
    for tier in TIERS:
        ts = tier_stats.get(tier)
        if not ts:
            continue
        _add(f"{subj}:tier:{tier}", "residency_tier_budget", str(ts["budget"]))
        _add(f"{subj}:tier:{tier}", "residency_tier_used", str(ts["used"]))
        _add(f"{subj}:tier:{tier}", "residency_tier_hits", str(ts["hits"]))
        _add(f"{subj}:tier:{tier}", "residency_tier_misses", str(ts["misses"]))

    for iid, info in sorted((plan.get("per_item") or {}).items()):
        item_subj = f"{subj}:item:{iid}"
        _add(item_subj, "residency_item_tier", info["resident_tier"] if info["resident_tier"] is not None else "unplaced")
        _add(item_subj, "residency_item_hits", str(info["hits"]))
        _add(item_subj, "residency_item_misses", str(info["misses"]))
        _add(item_subj, "residency_item_eviction_count", str(info["eviction_count"]))
        if info["miss_status"] is not None:
            _add(item_subj, "residency_item_miss_status", str(info["miss_status"]))

    for idx, ev in enumerate(plan.get("evictions") or []):
        ev_subj = f"{subj}:eviction:{idx}"
        _add(ev_subj, "residency_eviction_item", str(ev["item_id"]))
        _add(ev_subj, "residency_eviction_reason", str(ev["reason"]))
        _add(ev_subj, "residency_eviction_to_tier", ev["to_tier"] if ev["to_tier"] is not None else "unplaced")
        _add(ev_subj, "residency_eviction_hit_count", str(ev["measured_hit_count"]))
        _add(ev_subj, "residency_eviction_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }
