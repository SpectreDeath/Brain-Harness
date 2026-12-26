"""Core unit tests & full negative-test matrix for Strata #5 prefetch/lookahead staging."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import prefetch_staging as ps  # noqa: E402

AS_OF = "2026-12-26T12:00:00Z"
FRESH_TS = "2026-12-26T11:45:00Z"
STALE_TS = "2026-12-20T00:00:00Z"
FUTURE_TS = "2026-12-27T12:00:00Z"

DIG_A = "sha256:" + ("a" * 64)
DIG_B = "sha256:" + ("b" * 64)


def _step_next(needs: list[str] | None = None, **overrides) -> dict:
    kw = dict(
        step_id="step-next-1",
        step_index=1,
        is_next_step=True,
        declared_needs=["res-1", "res-2", "res-3", "res-4", "res-5"] if needs is None else needs,
        allowed_export_surface="internal_pipe",
        confinement_scope="workspace_read",
    )
    kw.update(overrides)
    return ps.build_step_spec(**kw)


def _item(idx: int, *, used: bool = True, digest_use: str | None = DIG_A, ref: str | None = None, **overrides) -> dict:
    r = ref or f"res-{idx}"
    kw = dict(
        item_id=f"item-{idx}",
        target_step_id="step-next-1",
        resource_ref=r,
        size_bytes=1024,
        staging_ms=10,
        digest_at_stage=DIG_A,
        digest_at_use=digest_use,
        used=used,
        export_surface="internal_pipe",
        confinement_scope="workspace_read",
        recorded_at_utc=FRESH_TS,
        source_surface="dag_runner_lookahead",
        fleet_id="fleet-gov-1",
        recipe_id="recipe-case-a",
    )
    kw.update(overrides)
    return ps.build_staging_item(**kw)


# ---------------------------------------------------------------------------
# 1. Core paying vs waste/low-payoff vs stale discard vs undeclared vs chunking
# ---------------------------------------------------------------------------


def test_paying_prefetch_vs_low_payoff_disabled_and_stale_discarded() -> None:
    step = _step_next(["res-1", "res-2", "res-3", "res-4", "res-5", "res-6"])
    # 6/6 hits -> Wilson lower bound ~0.61 >= 0.30 -> enabled_paying.
    good_items = [_item(i, used=True) for i in range(1, 7)]
    rep_ok = ps.evaluate_prefetch_staging(
        case_id="case-paying",
        recipe_id="recipe-case-a",
        surface="dag_runner_lookahead",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[step],
        staging_items=good_items,
    )
    assert rep_ok["verdict"] == "enabled_paying"
    assert rep_ok["prefetch_enabled"] is True
    assert rep_ok["staged_count"] == 6
    assert rep_ok["used_count"] == 6
    assert rep_ok["waste_count"] == 0
    assert rep_ok["hit_rate"] == 1.0
    assert rep_ok["hit_rate_interval"]["lower"] >= 0.30
    assert rep_ok["absence_claimable"] is False

    # 1 hit, 3 unused waste, 2 stale discarded (even with used=True claimed!) -> low payoff disabled.
    mixed_items = [
        _item(1, used=True),
        _item(2, used=False),
        _item(3, used=False),
        _item(4, used=False),
        _item(5, used=True, digest_use=DIG_B),  # digest changed -> stale_discarded!
        _item(6, used=True, recorded_at_utc=STALE_TS),  # expired -> stale_discarded!
    ]
    rep_low = ps.evaluate_prefetch_staging(
        case_id="case-low-payoff",
        recipe_id="recipe-case-a",
        surface="dag_runner_lookahead",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[step],
        staging_items=mixed_items,
    )
    assert rep_low["verdict"] == "disabled_low_payoff"
    assert rep_low["prefetch_enabled"] is False
    assert rep_low["staged_count"] == 6
    assert rep_low["used_count"] == 1
    assert rep_low["unused_count"] == 3
    assert rep_low["stale_discarded_count"] == 2
    assert rep_low["waste_count"] == 5
    assert rep_low["used_count"] + rep_low["waste_count"] == rep_low["staged_count"]
    assert any("stale_digest_changed_cannot_be_used" in c for c in rep_low["contradictions"])
    assert any("stale_expired_cannot_be_used" in c for c in rep_low["contradictions"])
    assert rep_low["absence_claimable"] is False


def test_chunked_ingestion_threshold_parity() -> None:
    step = _step_next(["res-1", "res-2", "res-3", "res-4", "res-5"])
    items = [_item(i, used=True) for i in range(1, 6)]

    rep_std = ps.evaluate_prefetch_staging(
        case_id="case-chunk-parity",
        recipe_id="recipe-case-a",
        surface="knowledge_mount_prefetch",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[step],
        staging_items=[_item(i, used=True, source_surface="knowledge_mount_prefetch") for i in range(1, 6)],
        ingestion_bytes=1024,
        policy={"chunk_threshold_bytes": 65_536, "chunk_size_bytes": 16_384},
    )
    rep_fast = ps.evaluate_prefetch_staging(
        case_id="case-chunk-parity",
        recipe_id="recipe-case-a",
        surface="knowledge_mount_prefetch",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=[step],
        staging_items=[_item(i, used=True, source_surface="knowledge_mount_prefetch") for i in range(1, 6)],
        ingestion_bytes=100_000,
        policy={"chunk_threshold_bytes": 65_536, "chunk_size_bytes": 16_384},
    )
    assert rep_std["ingestion_plan"]["path"] == "standard"
    assert rep_std["ingestion_plan"]["fast_path_used"] is False
    assert rep_fast["ingestion_plan"]["path"] == "chunked_fast_path"
    assert rep_fast["ingestion_plan"]["fast_path_used"] is True
    assert rep_fast["ingestion_plan"]["chunk_count"] == 7
    assert rep_std["verdict"] == rep_fast["verdict"] == "enabled_paying"
    assert rep_std["hit_rate"] == rep_fast["hit_rate"]
    assert rep_std["waste_count"] == rep_fast["waste_count"]
    assert len(items) == 5


# ---------------------------------------------------------------------------
# 2. Missing / empty / null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_never_fabricates_pass() -> None:
    rep_empty = ps.evaluate_prefetch_staging()
    assert rep_empty["verdict"] == "incomplete"
    assert rep_empty["prefetch_enabled"] is False
    assert rep_empty["absence_claimable"] is False

    rep_no_needs = ps.evaluate_prefetch_staging(
        case_id="case-no-needs",
        recipe_id="recipe-case-a",
        as_of_utc=AS_OF,
        steps=[_step_next([], declared_label="prefetchable")],
        staging_items=[_item(1, used=True, source_surface=None, fleet_id=None, recipe_id=None)],
    )
    assert rep_no_needs["verdict"] == "no_declared_needs"
    assert rep_no_needs["prefetch_enabled"] is False
    assert rep_no_needs["staged_count"] == 0
    assert rep_no_needs["undeclared_not_staged_count"] == 1
    assert rep_no_needs["label_contradicts_shape"] is True
    assert any("favourable_label_prefetchable_contradicts_no_declared_needs" in c for c in rep_no_needs["contradictions"])

    rep_no_items = ps.evaluate_prefetch_staging(
        case_id="case-no-items",
        recipe_id="recipe-case-a",
        as_of_utc=AS_OF,
        steps=[_step_next()],
        staging_items=[],
    )
    assert rep_no_items["verdict"] == "no_staging"
    assert rep_no_items["prefetch_enabled"] is False


# ---------------------------------------------------------------------------
# 3. Type coercion & extreme bounds
# ---------------------------------------------------------------------------


def test_type_coercion_and_extreme_bounds_blocked() -> None:
    with pytest.raises(ps.PrefetchStagingFailure, match="type_error"):
        ps.validate_policy({"require_declared_needs": "false"})
    with pytest.raises(ps.PrefetchStagingFailure, match="type_error"):
        ps.validate_policy({"allow_execution": "false"})
    with pytest.raises(ps.PrefetchStagingFailure, match="type_error"):
        ps.validate_policy({"max_items": True})
    with pytest.raises(ps.PrefetchStagingFailure, match="type_error"):
        ps.validate_policy({"min_payoff_lower_bound": True})
    with pytest.raises(ps.PrefetchStagingFailure, match="non_finite_number"):
        ps.validate_policy({"min_payoff_lower_bound": float("nan")})
    with pytest.raises(ps.PrefetchStagingFailure, match="non_finite_number"):
        ps.validate_policy({"min_payoff_lower_bound": float("inf")})
    with pytest.raises(ps.PrefetchStagingFailure, match="out_of_bounds"):
        ps.validate_policy({"max_items": 10**400})
    with pytest.raises(ps.PrefetchStagingFailure, match="out_of_bounds"):
        ps.validate_policy({"max_items": 0})
    with pytest.raises(ps.PrefetchStagingFailure, match="out_of_bounds"):
        ps.validate_policy({"min_payoff_lower_bound": 0.0})
    with pytest.raises(ps.PrefetchStagingFailure, match="out_of_bounds"):
        ps.validate_policy({"max_total_bytes": -1})
    with pytest.raises(ps.PrefetchStagingFailure, match="invalid_timestamp"):
        ps.evaluate_prefetch_staging(case_id="c1", recipe_id="r1", as_of_utc=12345)  # type: ignore[arg-type]
    with pytest.raises(ps.PrefetchStagingFailure, match="invalid_identifier"):
        ps.evaluate_prefetch_staging(case_id=99, recipe_id="r1", as_of_utc=AS_OF)  # type: ignore[arg-type]
    with pytest.raises(ps.PrefetchStagingFailure, match="non_finite_json"):
        ps.strict_loads('{"x": NaN}')
    with pytest.raises(ps.PrefetchStagingFailure, match="duplicate_json_key"):
        ps.strict_loads('{"a": 1, "a": 2}')


# ---------------------------------------------------------------------------
# 4. Label trust (shape over label) & fleet-whole claim
# ---------------------------------------------------------------------------


def test_favourable_labels_contradicted_by_shape() -> None:
    for lbl in ("clean", "verified", "full", "latest", "safe", "prefetchable"):
        rep = ps.evaluate_prefetch_staging(
            case_id=f"case-lbl-{lbl}",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[_step_next([], declared_label=lbl)],
            staging_items=[_item(1, used=True, declared_label=lbl, source_surface=None, fleet_id=None, recipe_id=None)],
            declared_label=lbl,
        )
        assert rep["verdict"] == "no_declared_needs"
        assert rep["label_contradicts_shape"] is True
        assert any(f"favourable_label_{lbl}_contradicts_" in c for c in rep["contradictions"])

    rep_sub = ps.evaluate_prefetch_staging(
        case_id="case-subset-fleet",
        recipe_id="recipe-case-a",
        as_of_utc=AS_OF,
        steps=[_step_next()],
        staging_items=[_item(i, used=True, source_surface=None, fleet_id=None, recipe_id=None) for i in range(1, 6)],
        declared_scope="whole_fleet",
    )
    assert rep_sub["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in rep_sub["contradictions"]


# ---------------------------------------------------------------------------
# 5. Forgery, replay, unsealed item (Item 0.1 rule), no-source cross-checks (Item 0.2 rule)
# ---------------------------------------------------------------------------


def test_forgery_replay_unsealed_and_no_source_audit_crosschecks() -> None:
    step = _step_next()
    items = [_item(i, used=True) for i in range(1, 6)]
    src = dict(
        case_id="case-verify-1",
        recipe_id="recipe-case-a",
        surface="dag_runner_lookahead",
        fleet_id="fleet-gov-1",
        capability_id="cap-prefetch",
        as_of_utc=AS_OF,
        steps=[step],
        staging_items=[_item(i, used=True, capability_id="cap-prefetch") for i in range(1, 6)],
    )
    rep = ps.evaluate_prefetch_staging(**src)
    assert rep["verdict"] == "enabled_paying"

    # Full source verification passes.
    v = ps.verify_prefetch_receipt(rep, **src)
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    assert v["absence_claimable"] is False

    # No-source verification returns unknown/unverifiable instead of raising.
    v_nosrc = ps.verify_prefetch_receipt(rep)
    assert v_nosrc["verified"] is False
    assert v_nosrc["verdict"] == "unknown"

    # KG export verifies source & emits verbatim counts.
    kg = ps.export_prefetch_staging_kg_triples(rep, verify_source=src)
    assert kg["absence_claimable"] is False
    assert any(t["predicate"] == "prefetch_export_verification" and t["object"] == "source_rederived" for t in kg["triples"])
    assert any(t["predicate"] == "prefetch_used_count" and t["object"] == "5" for t in kg["triples"])

    # Post-seal edit rejected.
    edited = copy.deepcopy(rep)
    edited["waste_count"] = 0
    edited["used_count"] = 99
    with pytest.raises(ps.PrefetchStagingFailure, match="forged_evaluation_seal"):
        ps.export_prefetch_staging_kg_triples(edited)

    # Re-sealed inflated used_count / hit_rate / waste_count omitted rejected on ALL no-source surfaces!
    for mut in (
        lambda r: r.update({"used_count": 999}),
        lambda r: r.update({"waste_count": 99}),
        lambda r: r.update({"hit_rate": 0.99}),
        lambda r: r.update({"verdict": "disabled_low_payoff", "prefetch_enabled": False}),
        lambda r: r.update({"total_staged_bytes": 999_999}),
    ):
        forged = copy.deepcopy(rep)
        mut(forged)
        forged["evaluation_seal"] = ps.compute_evaluation_seal(forged)
        for fn in (
            ps.verify_prefetch_receipt,
            ps.export_prefetch_staging_kg_triples,
            ps.project_to_dag_runner_prefetch,
            ps.project_to_knowledge_mount_prefetch,
        ):
            with pytest.raises(ps.PrefetchStagingFailure, match="rederivation_mismatch"):
                fn(forged)

    # Missing seal on KG export raises PrefetchStagingFailure, NEVER raw KeyError!
    with pytest.raises(ps.PrefetchStagingFailure, match="missing_report_fields"):
        ps.export_prefetch_staging_kg_triples({"case_id": "minimal", "verdict": "enabled_paying"})

    # Missing/null item_seal is NEVER counted as a hit!
    for mode in ("missing", "null"):
        unsealed = _item(1, used=True, declared_label="verified")
        if mode == "missing":
            del unsealed["item_seal"]
        else:
            unsealed["item_seal"] = None
        rep_u = ps.evaluate_prefetch_staging(
            case_id=f"case-unsealed-{mode}",
            recipe_id="recipe-case-a",
            surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[unsealed] + [_item(i, used=True) for i in range(2, 6)],
        )
        assert rep_u["used_count"] == 4
        assert rep_u["unsealed_count"] == 1
        assert rep_u["waste_count"] == 1
        assert rep_u["item_audits"][0]["status"] == "unsealed_not_used"
        assert rep_u["label_contradicts_shape"] is True

    # Cross-surface / cross-capability / cross-recipe / future timestamp replay rejected!
    with pytest.raises(ps.PrefetchStagingFailure, match="cross_surface_replay"):
        ps.evaluate_prefetch_staging(
            case_id="c-xsurf",
            recipe_id="recipe-case-a",
            surface="knowledge_mount_prefetch",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=items,
        )
    with pytest.raises(ps.PrefetchStagingFailure, match="cross_capability_replay"):
        ps.evaluate_prefetch_staging(
            case_id="c-xcap",
            recipe_id="recipe-case-a",
            surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            capability_id="cap-other",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(1, capability_id="cap-a")],
        )
    with pytest.raises(ps.PrefetchStagingFailure, match="cross_recipe_replay"):
        ps.evaluate_prefetch_staging(
            case_id="c-xrec",
            recipe_id="recipe-other",
            surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(1, recipe_id="recipe-case-a")],
        )
    with pytest.raises(ps.PrefetchStagingFailure, match="future_timestamp"):
        ps.evaluate_prefetch_staging(
            case_id="c-future",
            recipe_id="recipe-case-a",
            surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(1, recorded_at_utc=FUTURE_TS)],
        )


# ---------------------------------------------------------------------------
# 6. Staging abuse, accounting abuse, denominator abuse, policy flip
# ---------------------------------------------------------------------------


def test_staging_accounting_and_denominator_abuse_blocked() -> None:
    step = _step_next()

    # Executable staging blocked.
    with pytest.raises(ps.PrefetchStagingFailure, match="executable_staging_blocked"):
        ps.evaluate_prefetch_staging(
            case_id="c-exec",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(1, is_executable=True, source_surface=None, fleet_id=None, recipe_id=None)],
        )

    # Secret material widening blocked.
    with pytest.raises(ps.PrefetchStagingFailure, match="secret_surface_widening_blocked"):
        ps.evaluate_prefetch_staging(
            case_id="c-sec",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(1, has_secret_material=True, source_surface=None, fleet_id=None, recipe_id=None)],
        )

    # Export surface widening blocked.
    with pytest.raises(ps.PrefetchStagingFailure, match="export_surface_widening_blocked"):
        ps.evaluate_prefetch_staging(
            case_id="c-widen",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(1, export_surface="external_egress", source_surface=None, fleet_id=None, recipe_id=None)],
        )

    # Confinement mismatch blocked.
    with pytest.raises(ps.PrefetchStagingFailure, match="confinement_scope_mismatch"):
        ps.evaluate_prefetch_staging(
            case_id="c-conf",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(1, confinement_scope="host_wide", source_surface=None, fleet_id=None, recipe_id=None)],
        )

    # Unbounded staging budget exceeded blocked.
    with pytest.raises(ps.PrefetchStagingFailure, match="staging_budget_exceeded"):
        ps.evaluate_prefetch_staging(
            case_id="c-bud",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[_item(i, size_bytes=2048, source_surface=None, fleet_id=None, recipe_id=None) for i in range(1, 5)],
            policy={"max_item_bytes": 4096, "max_total_bytes": 4096},
        )

    # Duplicate staging counted multiple hits blocked (exact & case-variant).
    with pytest.raises(ps.PrefetchStagingFailure, match="duplicate_staging_item"):
        ps.evaluate_prefetch_staging(
            case_id="c-dup",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[
                _item(1, ref="res-1", source_surface=None, fleet_id=None, recipe_id=None),
                _item(2, ref="RES-1", source_surface=None, fleet_id=None, recipe_id=None),
            ],
        )

    # Caller-supplied used_count / waste_count / hit_rate blocked as unknown keys.
    bad_item = _item(1, source_surface=None, fleet_id=None, recipe_id=None)
    bad_item["used_count"] = 99
    with pytest.raises(ps.PrefetchStagingFailure, match="unknown_key"):
        ps.evaluate_prefetch_staging(
            case_id="c-supp",
            recipe_id="recipe-case-a",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=[bad_item],
        )

    # Policy flip keys & weakening blocked.
    for bad_key in ("prefetch_all", "ignore_waste", "trust_staged", "execute_staged", "skip_digest"):
        with pytest.raises(ps.PrefetchStagingFailure, match="unknown_policy_key"):
            ps.validate_policy({bad_key: True})
    for field in ("max_items", "max_total_bytes", "min_payoff_lower_bound", "require_declared_needs"):
        with pytest.raises(ps.PrefetchStagingFailure, match="null_policy_field"):
            ps.validate_policy({field: None})
    with pytest.raises(ps.PrefetchStagingFailure, match="policy_floor_violation"):
        ps.validate_policy({"require_declared_needs": False})
    with pytest.raises(ps.PrefetchStagingFailure, match="policy_floor_violation"):
        ps.validate_policy({"allow_execution": True})
    with pytest.raises(ps.PrefetchStagingFailure, match="policy_floor_violation"):
        ps.validate_policy({"allow_stale_use": True})


# ---------------------------------------------------------------------------
# 7. Benign controls: determinism under shuffling & exact floor boundaries
# ---------------------------------------------------------------------------


def test_shuffled_inputs_produce_identical_verdict_and_seal() -> None:
    steps = [_step_next(["res-1", "res-2", "res-3", "res-4", "res-5"])]
    items = [
        _item(1, used=True),
        _item(2, used=True),
        _item(3, used=True),
        _item(4, used=False),
        _item(5, used=True, digest_use=DIG_B),
    ]
    base = ps.evaluate_prefetch_staging(
        case_id="case-det",
        recipe_id="recipe-case-a",
        surface="dag_runner_lookahead",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=steps,
        staging_items=items,
    )
    rng = random.Random(17)
    for _ in range(5):
        shuf = list(items)
        rng.shuffle(shuf)
        cur = ps.evaluate_prefetch_staging(
            case_id="case-det",
            recipe_id="recipe-case-a",
            surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            steps=steps,
            staging_items=shuf,
        )
        assert cur["verdict"] == base["verdict"]
        assert cur["evaluation_seal"] == base["evaluation_seal"]
        assert cur == base


def test_boundary_values_at_exact_floors_accepted() -> None:
    pol = ps.validate_policy(
        {
            "max_items": 5,
            "max_item_bytes": 100,
            "max_total_bytes": 500,
            "max_staging_ms": 50,
            "min_staged_cases": ps.MIN_STAGED_CASES_FLOOR,
            "min_payoff_lower_bound": ps.MIN_PAYOFF_LB_FLOOR,
            "max_record_age_seconds": ps.MAX_RECORD_AGE_FLOOR,
        }
    )
    assert pol["min_staged_cases"] == 5
    assert pol["min_payoff_lower_bound"] == 0.30

    # Weak caller floors (3 / 0.05) are now rejected fail-closed (Strata #6 Item 0.2).
    with pytest.raises(ps.PrefetchStagingFailure, match="out_of_bounds"):
        ps.validate_policy({"min_staged_cases": 3})
    with pytest.raises(ps.PrefetchStagingFailure, match="out_of_bounds"):
        ps.validate_policy({"min_payoff_lower_bound": 0.05})

    step = _step_next(["res-1", "res-2", "res-3", "res-4", "res-5"])
    items = [
        _item(i, size_bytes=100, staging_ms=10, recorded_at_utc="2026-12-26T11:59:00Z", source_surface=None, fleet_id=None, recipe_id=None)
        for i in range(1, 6)
    ]
    rep = ps.evaluate_prefetch_staging(
        case_id="case-floor",
        recipe_id="recipe-case-a",
        as_of_utc="2026-12-26T12:00:00Z",
        steps=[step],
        staging_items=items,
        policy=pol,
    )
    assert rep["verdict"] == "enabled_paying"
    assert rep["total_staged_bytes"] == 500
    assert rep["total_staging_ms"] == 50


def test_item0_missing_or_null_digest_at_use_never_hit_all_surfaces() -> None:
    # Missing/null digest_at_use on claimed-used item(s) must never count as staged_used_hit
    # across core, KG export, and both projections (Strata #6 Item 0.1).
    step = _step_next(["res-1", "res-2", "res-3", "res-4", "res-5"])
    for mode in ("null", "missing"):
        bad_items = []
        for i in range(1, 6):
            it = _item(i, used=True, digest_use=None, declared_label="fresh")
            if mode == "missing":
                del it["digest_at_use"]
                it["item_seal"] = ps.compute_item_seal(it)
            bad_items.append(it)
        rep = ps.evaluate_prefetch_staging(
            case_id=f"case-nodig-{mode}",
            recipe_id="recipe-case-a",
            surface="dag_runner_lookahead",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            steps=[step],
            staging_items=bad_items,
        )
        assert rep["used_count"] == 0
        assert rep["missing_use_digest_count"] == 5
        assert rep["waste_count"] == 5
        assert rep["hit_rate"] == 0.0
        assert rep["verdict"] == "disabled_low_payoff"
        assert rep["prefetch_enabled"] is False
        assert rep["label_contradicts_shape"] is True
        assert any("missing_digest_at_use_cannot_be_hit" in c for c in rep["contradictions"])

        kg = ps.export_prefetch_staging_kg_triples(rep)
        assert any(t["predicate"] == "prefetch_missing_use_digest_count" and t["object"] == "5" for t in kg["triples"])
        assert any(t["predicate"] == "prefetch_used_count" and t["object"] == "0" for t in kg["triples"])
        p_dag = ps.project_to_dag_runner_prefetch(rep)
        p_km = ps.project_to_knowledge_mount_prefetch(rep)
        assert p_dag["used_count"] == 0 and p_dag["lookahead_enabled"] is False
        assert p_km["used_bytes"] == 0 and p_km["mount_prefetch_enabled"] is False

        # Forged re-sealed report claiming staged_used_hit with digest_at_use=None must raise on all surfaces!
        forged = copy.deepcopy(rep)
        for a in forged["item_audits"]:
            a["status"] = "staged_used_hit"
            a["effective_used"] = True
        forged["used_count"] = 5
        forged["missing_use_digest_count"] = 0
        forged["waste_count"] = 0
        forged["used_bytes"] = forged["total_staged_bytes"]
        forged["waste_bytes"] = 0
        forged["hit_rate"] = 1.0
        forged["hit_rate_interval"] = ps.wilson_interval(5, 5)
        forged["verdict"] = "enabled_paying"
        forged["prefetch_enabled"] = True
        forged["evaluation_seal"] = ps.compute_evaluation_seal(forged)
        for fn in (
            ps.verify_prefetch_receipt,
            ps.export_prefetch_staging_kg_triples,
            ps.project_to_dag_runner_prefetch,
            ps.project_to_knowledge_mount_prefetch,
        ):
            with pytest.raises(ps.PrefetchStagingFailure, match="rederivation_mismatch"):
                fn(forged)


def test_item0_cross_step_and_near_duplicate_resource_cannot_flip_verdict() -> None:
    # Replicating the same used resource across 6 extra declared next steps (plus separator/case variants)
    # must collapse to 1 independent hit credit while keeping duplicates in the denominator (Strata #6 Item 0.3).
    steps = [
        ps.build_step_spec(
            step_id=f"step-rep-{i}",
            step_index=i,
            is_next_step=True,
            declared_needs=["res-1", "res_1", "RES-1"] + [f"waste-{i}"],
        )
        for i in range(1, 7)
    ]
    items = []
    for i in range(1, 7):
        ref = "res-1" if i % 3 == 1 else ("res_1" if i % 3 == 2 else "RES-1")
        items.append(
            _item(
                i,
                target_step_id=f"step-rep-{i}",
                ref=ref,
                used=True,
            )
        )
    # Add 4 unused waste items -> 10 total staged; replication would have claimed 6/10 (enabled_paying!)
    for i in range(1, 5):
        items.append(
            _item(
                10 + i,
                target_step_id=f"step-rep-{i}",
                ref=f"waste-{i}",
                used=False,
            )
        )
    rep = ps.evaluate_prefetch_staging(
        case_id="case-dup-rep",
        recipe_id="recipe-case-a",
        surface="dag_runner_lookahead",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        steps=steps,
        staging_items=items,
    )
    assert rep["staged_count"] == 10
    assert rep["used_count"] == 1
    assert rep["duplicate_no_credit_count"] == 5
    assert rep["waste_count"] == 9
    assert rep["verdict"] == "disabled_low_payoff"
    assert rep["prefetch_enabled"] is False
    assert any("cross_step_duplicate_resource_no_hit_credit" in c for c in rep["contradictions"])

    # Forged re-sealed report giving hit credit to duplicate normalized resource fails on all surfaces!
    forged = copy.deepcopy(rep)
    dup_audit = next(a for a in forged["item_audits"] if a["status"] == "duplicate_resource_no_credit")
    dup_audit["status"] = "staged_used_hit"
    dup_audit["effective_used"] = True
    forged["used_count"] = 2
    forged["duplicate_no_credit_count"] = 4
    forged["waste_count"] = 8
    forged["used_bytes"] += dup_audit["size_bytes"]
    forged["waste_bytes"] -= dup_audit["size_bytes"]
    forged["hit_rate"] = round(2 / 10, 6)
    forged["hit_rate_interval"] = ps.wilson_interval(2, 10)
    forged["evaluation_seal"] = ps.compute_evaluation_seal(forged)
    for fn in (
        ps.verify_prefetch_receipt,
        ps.export_prefetch_staging_kg_triples,
        ps.project_to_dag_runner_prefetch,
        ps.project_to_knowledge_mount_prefetch,
    ):
        with pytest.raises(ps.PrefetchStagingFailure, match="rederivation_mismatch"):
            fn(forged)


def test_card_both_copies_identical_and_declare_prefetch_limits() -> None:
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.prefetch_staging",
        "stale_discarded",
        "absence_claimable: false",
        "live_gpu_expert_prefetch",
        "live_network_http_prefetch",
        "live_tool_subprocess_prewarm",
    ):
        assert marker in c1
