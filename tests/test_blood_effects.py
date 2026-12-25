"""Positive & full negative-test matrix for pure-stdlib `_compose.blood_effects`."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
from typing import Any

from click.testing import CliRunner
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose import blood_effects as be  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import inspect_receipt, run_recipe, validate_recipe  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402

STRING_AND_NON_BOOLS: tuple[Any, ...] = ("true", "false", "True", "False", "1", "0", "yes", "no", 1, 0)


def _sample_manifest(*, surface: str = "test") -> dict[str, Any]:
    return {
        "schema": be.BLOOD_EFFECTS_MANIFEST_SCHEMA,
        "case_id": "Case-Test-BE-1",
        "surface": surface,
        "strict_effects": True,
        "fail_on_unknown_fails": False,
        "steps": [
            {
                "id": "load",
                "needs": {"services": ["kv.store", "clock.utc"]},
                "fails": {"errors": ["io", "not_found"]},
                "performed_effects": ["kv.store", "clock.utc"],
            },
            {
                "id": "compute",
                "needs": {"services": ["kv.store"]},
                "performed_effects": ["kv.store"],
            },
        ],
        "boundary_handlers": {
            "kv.store": {
                "service": "kv.store",
                "handler_kind": "fake",
                "is_fake": True,
                "responses": {"get": {"v": 7}},
                "error_map": {"missing": "not_found"},
            },
            "clock.utc": {
                "service": "clock.utc",
                "handler_kind": "fake",
                "is_fake": True,
                "responses": {"now": "2026-12-25T17:00:00Z"},
            },
        },
        "boundary_calls": [
            {"step_id": "load", "service": "kv.store", "operation": "get", "payload": {"k": "a"}},
            {"step_id": "load", "service": "clock.utc", "operation": "now", "payload": {}},
        ],
        "property_gate": {
            "require_all_pass": False,
            "properties": [
                {
                    "property_id": "bounded_list",
                    "seed": 42,
                    "trials": 40,
                    "max_shrink_steps": 120,
                    "allow_property_failure": True,
                    "generator": {
                        "type": "list",
                        "element": {"type": "int", "min": 0, "max": 20},
                        "min_len": 1,
                        "max_len": 6,
                    },
                    "invariant": {"kind": "list_sum_lte", "limit": 10},
                }
            ],
        },
    }


def _reseal_blood_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    doc = copy.deepcopy(receipt)
    core = {k: v for k, v in doc.items() if k != "receipt_id"}
    doc["receipt_id"] = be._compute_blood_receipt_id(core)
    return doc


# ---------------------------------------------------------------------------
# Negative 1: Undeclared effect & undeclared failure
# ---------------------------------------------------------------------------


def test_negative_undeclared_effect_in_recipe_and_boundary() -> None:
    cat = build_catalog(REPO_ROOT)

    # Recipe step uses conn: without conn.read in needs.services -> refused
    bad_recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "bad_undeclared_conn",
        "effects_strict": True,
        "steps": [
            {
                "id": "s1",
                "harness": "harness-runtime-governor",
                "needs": {"services": ["subprocess.exec"]},
                "fails": {"errors": ["io"]},
                "args": ["blood-effects", "conn:runtime-governor-blood-effects-manifest-json"],
                "stdout_port": "pipeline_report/1",
            }
        ],
    }
    with pytest.raises(be.BloodEffectsFailure) as exc_be:
        be.check_recipe_effects(bad_recipe, strict=True)
    assert exc_be.value.failure_kind == "undeclared_effect"
    assert "conn.read" in exc_be.value.reason

    with pytest.raises(ComposeFailure) as exc_dag:
        validate_recipe(bad_recipe, cat, strict_effects=True)
    assert exc_dag.value.failure_kind == "access"

    # Step omitting needs entirely under strict_effects=True -> refused
    omit_recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "omit_needs",
        "steps": [
            {
                "id": "s1",
                "harness": "harness-knowledge-graph",
                "args": ["export-triples", "fixtures/sample.json"],
                "stdout_port": "kg_triples/1",
            }
        ],
    }
    with pytest.raises(ComposeFailure) as exc_omit:
        validate_recipe(omit_recipe, cat, strict_effects=True)
    assert exc_omit.value.failure_kind == "access"

    # Boundary perform refuses undeclared service BEFORE invoking handler
    invoked = {"count": 0}

    def _spy(op: str, payload: dict[str, Any]) -> dict[str, Any]:
        invoked["count"] += 1
        return {"op": op, "payload": payload}

    boundary = be.EffectBoundary(
        declared_needs=["kv.store"],
        declared_fails=["io"],
        handlers={
            "kv.store": be.make_fake_handler("kv.store", responses={"get": "ok"}),
            "http.client": be.make_fake_handler("http.client", impl=_spy),
        },
        surface="test",
        step_id="s_guard",
    )
    with pytest.raises(be.BloodEffectsFailure) as exc_perf:
        boundary.perform("http.client", "get", {"url": "https://example.invalid"})
    assert exc_perf.value.failure_kind == "undeclared_effect"
    assert invoked["count"] == 0

    # Undeclared EffectError raised when fails declaration excludes it -> refused
    def _timeout(_op: str, _payload: dict[str, Any]) -> Any:
        raise be.EffectError("timeout", "simulated timeout")

    boundary_fail = be.EffectBoundary(
        declared_needs=["kv.store"],
        declared_fails=["io"],
        handlers={"kv.store": be.make_fake_handler("kv.store", impl=_timeout)},
        surface="test",
        step_id="s_fail",
    )
    with pytest.raises(be.BloodEffectsFailure) as exc_uf:
        boundary_fail.perform("kv.store", "get", {})
    assert exc_uf.value.failure_kind == "undeclared_failure"


# ---------------------------------------------------------------------------
# Negative 2: String-bool (and non-bool ints) rejected everywhere
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_bool", STRING_AND_NON_BOOLS)
def test_negative_string_bool_rejected(bad_bool: Any) -> None:
    cat = build_catalog(REPO_ROOT)

    # 1. Manifest strict_effects
    m1 = _sample_manifest()
    m1["strict_effects"] = bad_bool
    with pytest.raises(be.BloodEffectsFailure) as e1:
        be.evaluate_blood_effects_manifest(m1)
    assert e1.value.failure_kind == "malformed"

    # 2. Manifest fail_on_unknown_fails
    m2 = _sample_manifest()
    m2["fail_on_unknown_fails"] = bad_bool
    with pytest.raises(be.BloodEffectsFailure) as e2:
        be.evaluate_blood_effects_manifest(m2)
    assert e2.value.failure_kind == "malformed"

    # 3. Handler dict is_fake (even on prod surface!)
    m3 = _sample_manifest(surface="prod")
    m3["boundary_handlers"] = {
        "kv.store": {"service": "kv.store", "handler_kind": "real", "is_fake": bad_bool}
    }
    with pytest.raises(be.BloodEffectsFailure) as e3:
        be.evaluate_blood_effects_manifest(m3)
    assert e3.value.failure_kind == "malformed"

    # 4. Property gate require_all_pass & allow_property_failure
    m4 = _sample_manifest()
    m4["property_gate"]["require_all_pass"] = bad_bool
    with pytest.raises(be.BloodEffectsFailure) as e4:
        be.evaluate_blood_effects_manifest(m4)
    assert e4.value.failure_kind == "malformed"

    m5 = _sample_manifest()
    m5["property_gate"]["properties"][0]["allow_property_failure"] = bad_bool
    with pytest.raises(be.BloodEffectsFailure) as e5:
        be.evaluate_blood_effects_manifest(m5)
    assert e5.value.failure_kind == "malformed"

    # 5. Recipe effects_strict & validate_recipe strict_effects
    bad_rec = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "bad_bool_rec",
        "effects_strict": bad_bool,
        "steps": [
            {
                "id": "s1",
                "harness": "harness-runtime-governor",
                "args": ["blood-effects", "conn:runtime-governor-blood-effects-manifest-json"],
            }
        ],
    }
    with pytest.raises(be.BloodEffectsFailure):
        be.check_recipe_effects(bad_rec)
    with pytest.raises(ComposeFailure) as e6:
        validate_recipe(
            {"schema": "compose_core.recipe/1", "recipe_id": "ok", "steps": bad_rec["steps"]},
            cat,
            strict_effects=bad_bool,
        )
    assert e6.value.failure_kind == "malformed"

    # 6. ServiceHandler is_fake
    with pytest.raises(be.BloodEffectsFailure):
        be.ServiceHandler(service="kv.store", handler_kind="fake", is_fake=bad_bool)


# ---------------------------------------------------------------------------
# Negative 3: Forged replay tokens
# ---------------------------------------------------------------------------


def test_negative_forged_replay_tokens() -> None:
    report = be.evaluate_blood_effects_manifest(_sample_manifest())
    receipt = report["receipt"]
    tok = report["replay_tokens"][0]

    # Baseline valid token verifies
    assert be.verify_replay_token(tok, receipt=receipt, require_receipt=True)["verified"] is True

    # 1. Tampered token_id
    t_id = copy.deepcopy(tok)
    t_id["token_id"] = "rpl:" + ("0" * 64)
    with pytest.raises(be.BloodEffectsFailure) as e1:
        be.verify_replay_token(t_id, receipt=receipt)
    assert e1.value.failure_kind == "forged_replay"

    # 2. Tampered shrunk_counterexample
    t_ce = copy.deepcopy(tok)
    t_ce["shrunk_counterexample"] = [999]
    with pytest.raises(be.BloodEffectsFailure) as e2:
        be.verify_replay_token(t_ce, receipt=receipt)
    assert e2.value.failure_kind == "forged_replay"

    # 3. Tampered seed
    t_seed = copy.deepcopy(tok)
    t_seed["seed"] = tok["seed"] + 1
    with pytest.raises(be.BloodEffectsFailure) as e3:
        be.verify_replay_token(t_seed, receipt=receipt)
    assert e3.value.failure_kind == "forged_replay"

    # 4. Re-sealed valid token NOT recorded in receipt
    forged_tok = be.mint_replay_token(
        property_id="bounded_list",
        seed=42,
        case_index=0,
        generator_spec=_sample_manifest()["property_gate"]["properties"][0]["generator"],
        shrunk_counterexample=[11],
        shrink_steps=0,
        receipt_id=receipt["receipt_id"],
    )
    with pytest.raises(be.BloodEffectsFailure) as e4:
        be.verify_replay_token(forged_tok, receipt=receipt)
    assert e4.value.failure_kind == "forged_replay"

    # 5. Tampered receipt_binding_sha256
    t_bind = copy.deepcopy(tok)
    t_bind["receipt_binding_sha256"] = "rplb:" + ("a" * 64)
    with pytest.raises(be.BloodEffectsFailure) as e5:
        be.verify_replay_token(t_bind, receipt=receipt)
    assert e5.value.failure_kind == "forged_replay"

    # 6. Receipt checksum broken
    bad_receipt = copy.deepcopy(receipt)
    bad_receipt["surface"] = "prod"
    with pytest.raises(be.BloodEffectsFailure) as e6:
        be.verify_replay_token(tok, receipt=bad_receipt)
    assert e6.value.failure_kind in ("integrity", "forged_replay")

    # 7. Token bound to a DIFFERENT valid re-sealed receipt
    other_receipt = _reseal_blood_receipt({**receipt, "case_id": "Case-Other"})
    t_other = be.bind_replay_token_to_receipt(
        {k: v for k, v in tok.items() if k not in ("receipt_id", "receipt_binding_sha256")},
        other_receipt["receipt_id"],
    )
    with pytest.raises(be.BloodEffectsFailure) as e7:
        be.verify_replay_token(t_other, receipt=receipt)
    assert e7.value.failure_kind == "forged_replay"

    # 8. Extra unknown key -> malformed
    t_extra = copy.deepcopy(tok)
    t_extra["extra"] = "sneaky"
    with pytest.raises(be.BloodEffectsFailure) as e8:
        be.verify_replay_token(t_extra, receipt=receipt)
    assert e8.value.failure_kind == "malformed"

    # 9. Missing receipt when require_receipt=True -> forged_replay
    with pytest.raises(be.BloodEffectsFailure) as e9:
        be.verify_replay_token(tok, receipt=None, require_receipt=True)
    assert e9.value.failure_kind == "forged_replay"


# ---------------------------------------------------------------------------
# Negative 4: Fake leaking to prod surface
# ---------------------------------------------------------------------------


def test_negative_fake_leaking_to_prod_surface(tmp_path: Path) -> None:
    # 1. EffectBoundary refuses fake on surface="prod"
    with pytest.raises(be.BloodEffectsFailure) as e1:
        be.EffectBoundary(
            declared_needs=["kv.store"],
            declared_fails=["io"],
            handlers={"kv.store": be.make_fake_handler("kv.store", responses={"get": "x"})},
            surface="prod",
        )
    assert e1.value.failure_kind == "fake_leak_to_prod"

    # 2. Manifest refuses fake handlers when surface="prod"
    with pytest.raises(be.BloodEffectsFailure) as e2:
        be.evaluate_blood_effects_manifest(_sample_manifest(surface="prod"))
    assert e2.value.failure_kind == "fake_leak_to_prod"

    # 3. Marked fake callable executor rejected by dag_runner on surface="prod"
    @be.mark_fake_handler
    def _fake_exec(*_args: Any) -> tuple[int, str, str]:
        return 0, "{}", ""

    recipe_path = REPO_ROOT / "recipes" / "blood_effects_kg_chain.json"
    with pytest.raises(ComposeFailure) as e3:
        run_recipe(
            recipe_path,
            workspace_root=REPO_ROOT,
            run_dir=tmp_path / "prod_leak",
            executor=_fake_exec,
            surface="prod",
        )
    assert e3.value.failure_kind == "access"

    # 4. provide_handlers with fake rejected on surface="prod"
    with pytest.raises(ComposeFailure) as e4:
        run_recipe(
            recipe_path,
            workspace_root=REPO_ROOT,
            run_dir=tmp_path / "prod_provide_leak",
            provide_handlers={"kv.store": be.make_fake_handler("kv.store", responses={"get": "x"})},
            surface="prod",
        )
    assert e4.value.failure_kind == "access"

    # 5. verify_prod_surface_report refuses test/fake report
    test_rep = be.evaluate_blood_effects_manifest(_sample_manifest(surface="test"))
    assert test_rep["used_fakes"] is True
    assert test_rep["prod_eligible"] is False
    with pytest.raises(be.BloodEffectsFailure) as e5:
        be.verify_prod_surface_report(test_rep)
    assert e5.value.failure_kind == "fake_leak_to_prod"

    # 6. Scoped provide_boundary restores cleanly even after exception
    assert be.current_boundary() is None
    with pytest.raises(RuntimeError, match="boom"):
        with be.provide_boundary(
            {"kv.store": be.make_fake_handler("kv.store", responses={"get": "swap"})},
            declared_needs=["kv.store"],
            declared_fails=["io"],
            surface="test",
        ) as b:
            assert b.perform("kv.store", "get", {}) == "swap"
            assert be.current_boundary() is b
            raise RuntimeError("boom")
    assert be.current_boundary() is None

    # Subsequent prod boundary with a genuine real handler (no canned responses) succeeds cleanly
    real_b = be.EffectBoundary(
        declared_needs=["kv.store"],
        declared_fails=["io"],
        handlers={"kv.store": be.make_real_handler("kv.store", impl=lambda _op, _p: "real")},
        surface="prod",
    )
    assert real_b.perform("kv.store", "get", {}) == "real"
    assert real_b.summary()["prod_eligible"] is True


# ---------------------------------------------------------------------------
# Negative 5: Missing fails reads unknown
# ---------------------------------------------------------------------------


def test_negative_missing_fails_reads_unknown() -> None:
    s_missing = be.parse_step_fails(None, step_id="s1")
    assert s_missing["status"] == "unknown"
    assert s_missing["errors"] is None
    assert s_missing["absence_claimable"] is False

    rep_all_missing = be.check_recipe_effects(
        {
            "recipe_id": "all_missing_fails",
            "steps": [
                {"id": "a", "harness": "harness-knowledge-graph", "needs": {"services": ["subprocess.exec"]}},
                {"id": "b", "harness": "harness-knowledge-graph", "needs": {"services": ["subprocess.exec"]}},
            ],
        },
        strict=True,
    )
    assert rep_all_missing["fails_coverage_status"] == "unknown"
    assert rep_all_missing["unknown_fails_steps"] == ["a", "b"]
    assert rep_all_missing["absence_claimable"] is False

    rep_mixed = be.check_recipe_effects(
        {
            "recipe_id": "mixed_fails",
            "steps": [
                {"id": "a", "harness": "harness-knowledge-graph", "needs": {"services": ["subprocess.exec"]}, "fails": {"errors": ["io"]}},
                {"id": "b", "harness": "harness-knowledge-graph", "needs": {"services": ["subprocess.exec"]}},
            ],
        },
        strict=True,
    )
    assert rep_mixed["fails_coverage_status"] == "partial"
    assert rep_mixed["unknown_fails_steps"] == ["b"]
    assert rep_mixed["absence_claimable"] is False

    # fail_on_unknown_fails blocks manifest cleanly
    m = _sample_manifest()
    m["fail_on_unknown_fails"] = True
    with pytest.raises(be.BloodEffectsFailure) as exc:
        be.evaluate_blood_effects_manifest(m)
    assert exc.value.failure_kind == "selection"

    # Existing recipe without fails declarations reads unknown via compose_cli check-effects --no-strict
    runner = CliRunner()
    res = runner.invoke(
        compose_cli.cli,
        ["check-effects", str(REPO_ROOT / "recipes" / "injection_shield_kg_chain.json"), "--no-strict"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["fails_coverage_status"] == "unknown"
    assert data["absence_claimable"] is False


# ---------------------------------------------------------------------------
# Positive: shrinking, replay reproduction, compb: binding & live recipe
# ---------------------------------------------------------------------------


def test_positive_shrinking_replay_and_compb_recipe_binding(tmp_path: Path) -> None:
    # Deterministic shrinking on list, int, text, and dict
    list_spec = {"type": "list", "element": {"type": "int", "min": 0, "max": 20}, "min_len": 1, "max_len": 6}
    list_res = be.run_property_test(
        property_id="list_sum_cap",
        generator_spec=list_spec,
        predicate=lambda xs: sum(xs) <= 10,
        seed=42,
        trials=40,
        allow_property_failure=True,
    )
    assert list_res["status"] == "failed"
    assert sum(list_res["shrunk_counterexample"]) == 11
    assert len(list_res["shrunk_counterexample"]) <= len(list_res["initial_counterexample"])
    assert sum(list_res["shrunk_counterexample"]) < sum(list_res["initial_counterexample"])
    assert list_res["shrink_steps"] > 0
    assert list_res["absence_claimable"] is False

    int_res = be.run_property_test(
        property_id="int_cap",
        generator_spec={"type": "int", "min": 0, "max": 200},
        predicate=lambda x: x < 50,
        seed=7,
        trials=40,
        allow_property_failure=True,
    )
    assert int_res["status"] == "failed"
    assert int_res["shrunk_counterexample"] == 50

    txt_res = be.run_property_test(
        property_id="no_x",
        generator_spec={"type": "text", "min_len": 0, "max_len": 12, "alphabet": "abx"},
        predicate=lambda s: "x" not in s,
        seed=11,
        trials=40,
        allow_property_failure=True,
    )
    assert txt_res["status"] == "failed"
    assert txt_res["shrunk_counterexample"] == "x"

    # Bind a replay token to a real compb: recipe receipt and replay deterministically
    recipe_path = REPO_ROOT / "recipes" / "blood_effects_kg_chain.json"
    pg_spec = {
        "require_all_pass": False,
        "properties": [
            {
                "property_id": "list_sum_cap",
                "seed": 42,
                "trials": 40,
                "max_shrink_steps": 120,
                "allow_property_failure": True,
                "generator": list_spec,
                "invariant": {"kind": "list_sum_lte", "limit": 10},
            }
        ],
    }
    receipt = run_recipe(
        recipe_path,
        workspace_root=REPO_ROOT,
        run_dir=tmp_path / "compb_run",
        strict_effects=True,
        surface="prod",
        property_gate=pg_spec,
    )
    assert inspect_receipt(receipt, verify=True, run_dir=tmp_path / "compb_run")["verified"] is True
    assert receipt["receipt_id"].startswith("compb:")
    assert receipt["effects_audit"]["fails_coverage_status"] == "declared"

    bound_tok = be.bind_replay_token_to_receipt(list_res["replay_token"], receipt["receipt_id"])
    replayed = be.replay_property_failure(bound_tok, lambda xs: sum(xs) <= 10, receipt=receipt)
    assert replayed["reproduced"] is True
    assert replayed["shrunk_counterexample"] == list_res["shrunk_counterexample"]

    # compose_cli check-effects --strict passes on blood_effects_kg_chain.json
    runner = CliRunner()
    res = runner.invoke(compose_cli.cli, ["check-effects", str(recipe_path), "--strict"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["fails_coverage_status"] == "declared"


# ---------------------------------------------------------------------------
# Item 1: Relabelled fake (canned responses/error_map) must not read prod-eligible
# ---------------------------------------------------------------------------


def test_negative_relabelled_fake_canned_responses_refused_on_prod(tmp_path: Path) -> None:
    """Policy verdict: any declared `responses` or `error_map` mapping (including empty `{}`)
    is structurally a canned stub and therefore classified as fake regardless of `handler_kind`
    or `is_fake` label. Only handlers with no canned tables are prod-eligible.
    """
    recipe_path = REPO_ROOT / "recipes" / "blood_effects_kg_chain.json"

    def _base_manifest(handler_spec: dict[str, Any], *, surface: str = "prod") -> dict[str, Any]:
        return {
            "schema": be.BLOOD_EFFECTS_MANIFEST_SCHEMA,
            "case_id": "Case-Relabelled-Fake",
            "surface": surface,
            "strict_effects": True,
            "fail_on_unknown_fails": False,
            "steps": [
                {
                    "id": "fetch",
                    "needs": {"services": ["kv.store"]},
                    "fails": {"errors": ["io"]},
                    "performed_effects": ["kv.store"],
                }
            ],
            "boundary_handlers": {"kv.store": handler_spec},
            "boundary_calls": [],
        }

    # 1. handler_kind="real" + non-empty responses on prod -> refused
    relabelled_non_empty = {
        "service": "kv.store",
        "handler_kind": "real",
        "is_fake": False,
        "responses": {"get": {"v": 1}},
    }
    with pytest.raises(be.BloodEffectsFailure) as e1:
        be.evaluate_blood_effects_manifest(_base_manifest(relabelled_non_empty, surface="prod"))
    assert e1.value.failure_kind == "fake_leak_to_prod"

    with pytest.raises(be.BloodEffectsFailure) as e1_b:
        be.EffectBoundary(
            declared_needs=["kv.store"],
            declared_fails=["io"],
            handlers={"kv.store": relabelled_non_empty},
            surface="prod",
        )
    assert e1_b.value.failure_kind == "fake_leak_to_prod"

    with pytest.raises(ComposeFailure) as e1_dag:
        run_recipe(
            recipe_path,
            workspace_root=REPO_ROOT,
            run_dir=tmp_path / "relabelled_prod",
            provide_handlers={"kv.store": relabelled_non_empty},
            surface="prod",
        )
    assert e1_dag.value.failure_kind == "access"

    # 2. handler_kind="real" + empty responses={} -> still classified as canned fake (verdict explicit)
    relabelled_empty = {
        "service": "kv.store",
        "handler_kind": "real",
        "is_fake": False,
        "responses": {},
    }
    with pytest.raises(be.BloodEffectsFailure) as e2_prod:
        be.evaluate_blood_effects_manifest(_base_manifest(relabelled_empty, surface="prod"))
    assert e2_prod.value.failure_kind == "fake_leak_to_prod"

    rep_empty_test = be.evaluate_blood_effects_manifest(_base_manifest(relabelled_empty, surface="test"))
    assert rep_empty_test["used_fakes"] is True
    assert rep_empty_test["fake_services"] == ["kv.store"]
    assert rep_empty_test["prod_eligible"] is False
    with pytest.raises(be.BloodEffectsFailure) as e2_ver:
        be.verify_prod_surface_report(rep_empty_test)
    assert e2_ver.value.failure_kind == "fake_leak_to_prod"

    # 3. real + responses with explicit is_fake=False on test still reports fake & not prod-eligible
    rep_relabelled_test = be.evaluate_blood_effects_manifest(_base_manifest(relabelled_non_empty, surface="test"))
    assert rep_relabelled_test["used_fakes"] is True
    assert rep_relabelled_test["fake_services"] == ["kv.store"]
    assert rep_relabelled_test["prod_eligible"] is False
    assert rep_relabelled_test["receipt"]["prod_eligible"] is False
    with pytest.raises(be.BloodEffectsFailure) as e3_ver:
        be.verify_prod_surface_report(rep_relabelled_test)
    assert e3_ver.value.failure_kind == "fake_leak_to_prod"

    # 4. error_map (non-empty and empty {}) also marks handler fake and make_real_handler rejects both
    for err_map in ({"get": "io"}, {}):
        with pytest.raises(be.BloodEffectsFailure) as e_em:
            be.evaluate_blood_effects_manifest(
                _base_manifest(
                    {"service": "kv.store", "handler_kind": "real", "is_fake": False, "error_map": err_map},
                    surface="prod",
                )
            )
        assert e_em.value.failure_kind == "fake_leak_to_prod"
        with pytest.raises(be.BloodEffectsFailure) as e_mk_em:
            be.make_real_handler("kv.store", error_map=err_map)
        assert e_mk_em.value.failure_kind == "fake_leak_to_prod"

    with pytest.raises(be.BloodEffectsFailure) as e_mk_r:
        be.make_real_handler("kv.store", responses={"get": 1})
    assert e_mk_r.value.failure_kind == "fake_leak_to_prod"

    # 5. Case-variant handler_kind with responses -> malformed on both prod and test
    for bad_kind in ("Real", "REAL", "Fake", "FAKE"):
        for surf in ("prod", "test"):
            with pytest.raises(be.BloodEffectsFailure) as e_kind:
                be.evaluate_blood_effects_manifest(
                    _base_manifest(
                        {"service": "kv.store", "handler_kind": bad_kind, "is_fake": False, "responses": {"get": 1}},
                        surface=surf,
                    )
                )
            assert e_kind.value.failure_kind == "malformed"

    # 6. Wrong-type responses (string, list, int, bool, explicit null) with real label -> malformed
    for bad_resp in ("canned", ["canned"], 123, True, None):
        with pytest.raises(be.BloodEffectsFailure) as e_rt:
            be.evaluate_blood_effects_manifest(
                _base_manifest(
                    {"service": "kv.store", "handler_kind": "real", "is_fake": False, "responses": bad_resp},
                    surface="prod",
                )
            )
        assert e_rt.value.failure_kind == "malformed"

    # 7. String-bool __blood_fake__ on callable rejected (not silently treated as real)
    def _str_fake_fn(*_args: Any) -> Any:
        return "ok"

    _str_fake_fn.__blood_fake__ = "true"  # type: ignore[attr-defined]
    with pytest.raises(be.BloodEffectsFailure) as e_sf:
        be.assert_no_fake_on_prod({"kv.store": _str_fake_fn}, surface="prod")
    assert e_sf.value.failure_kind == "malformed"

    with pytest.raises(ComposeFailure) as e_sf_dag:
        run_recipe(
            recipe_path,
            workspace_root=REPO_ROOT,
            run_dir=tmp_path / "str_fake_exec",
            executor=_str_fake_fn,
            surface="prod",
        )
    assert e_sf_dag.value.failure_kind == "malformed"

    # 8. Declared fake on prod still refused
    with pytest.raises(be.BloodEffectsFailure) as e_df:
        be.evaluate_blood_effects_manifest(
            _base_manifest(
                {"service": "kv.store", "handler_kind": "fake", "is_fake": True, "responses": {"get": 1}},
                surface="prod",
            )
        )
    assert e_df.value.failure_kind == "fake_leak_to_prod"

    # 9. Genuine real handler with no canned responses still prod-eligible
    genuine_real = {"service": "kv.store", "handler_kind": "real", "is_fake": False}
    rep_real = be.evaluate_blood_effects_manifest(_base_manifest(genuine_real, surface="prod"))
    assert rep_real["used_fakes"] is False
    assert rep_real["fake_services"] == []
    assert rep_real["prod_eligible"] is True
    assert be.verify_prod_surface_report(rep_real)["prod_eligible"] is True

    real_b = be.EffectBoundary(
        declared_needs=["kv.store"],
        declared_fails=["io"],
        handlers={"kv.store": be.make_real_handler("kv.store", impl=lambda _op, _p: "live")},
        surface="prod",
    )
    assert real_b.perform("kv.store", "get", {}) == "live"
    assert real_b.summary()["prod_eligible"] is True

    # 10. Fake off-prod (surface="test") still allowed
    rep_test = be.evaluate_blood_effects_manifest(
        _base_manifest(
            {"service": "kv.store", "handler_kind": "fake", "is_fake": True, "responses": {"get": 1}},
            surface="test",
        )
    )
    assert rep_test["used_fakes"] is True
    assert rep_test["prod_eligible"] is False


# ---------------------------------------------------------------------------
# Item 2: Duplicate and near-duplicate step IDs rejected outright
# ---------------------------------------------------------------------------


def test_negative_duplicate_and_near_duplicate_step_ids_rejected() -> None:
    """Policy verdict: exact duplicates and case/internal-whitespace near-duplicates raise
    `duplicate_step_id` (mapped to `conflict`); leading/trailing whitespace raises `malformed`.
    Zero last-wins, zero merge.
    """
    cat = build_catalog(REPO_ROOT)

    def _manifest_with_steps(steps: list[dict[str, Any]], *, surface: str = "test") -> dict[str, Any]:
        return {
            "schema": be.BLOOD_EFFECTS_MANIFEST_SCHEMA,
            "case_id": "Case-Dup-Steps",
            "surface": surface,
            "strict_effects": True,
            "fail_on_unknown_fails": False,
            "steps": steps,
            "boundary_handlers": {},
            "boundary_calls": [],
        }

    # 1. Exact duplicate step ID
    exact_dup_steps = [
        {"id": "load", "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
        {"id": "load", "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
    ]
    with pytest.raises(be.BloodEffectsFailure) as e1:
        be.evaluate_blood_effects_manifest(_manifest_with_steps(exact_dup_steps))
    assert e1.value.failure_kind == "duplicate_step_id"

    dup_recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "dup_step_recipe",
        "effects_strict": True,
        "steps": [
            {"id": "s1", "harness": "harness-knowledge-graph", "args": ["export-triples", "fixtures/sample.json"], "stdout_port": "kg_triples/1", "needs": {"services": ["subprocess.exec", "fs.read"]}, "fails": {"errors": ["io"]}},
            {"id": "s1", "harness": "harness-knowledge-graph", "args": ["export-triples", "fixtures/sample.json"], "stdout_port": "kg_triples/1", "needs": {"services": ["subprocess.exec", "fs.read"]}, "fails": {"errors": ["io"]}},
        ],
    }
    with pytest.raises(be.BloodEffectsFailure) as e1_chk:
        be.check_recipe_effects(dup_recipe, strict=True)
    assert e1_chk.value.failure_kind == "duplicate_step_id"

    with pytest.raises(ComposeFailure) as e1_val:
        validate_recipe(dup_recipe, cat, strict_effects=True)
    assert e1_val.value.failure_kind == "conflict"

    # 2. Duplicate with different needs/fails -> rejected outright (no last-wins, no merge)
    diff_nf_steps = [
        {"id": "load", "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
        {"id": "load", "needs": {"services": ["kv.store", "clock.utc"]}, "fails": {"errors": ["timeout"]}, "performed_effects": ["kv.store", "clock.utc"]},
    ]
    with pytest.raises(be.BloodEffectsFailure) as e2:
        be.evaluate_blood_effects_manifest(_manifest_with_steps(diff_nf_steps))
    assert e2.value.failure_kind == "duplicate_step_id"

    # 3. Duplicate where the second step carries an inline fake/provide override
    dup_with_fake = [
        {"id": "load", "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
        {
            "id": "load",
            "needs": {"services": ["kv.store"]},
            "fails": {"errors": ["io"]},
            "performed_effects": ["kv.store"],
            "provide": {"kv.store": {"service": "kv.store", "handler_kind": "fake", "is_fake": True}},
        },
    ]
    with pytest.raises(be.BloodEffectsFailure) as e3_test:
        be.evaluate_blood_effects_manifest(_manifest_with_steps(dup_with_fake, surface="test"))
    assert e3_test.value.failure_kind == "duplicate_step_id"
    with pytest.raises(be.BloodEffectsFailure) as e3_prod:
        be.evaluate_blood_effects_manifest(_manifest_with_steps(dup_with_fake, surface="prod"))
    assert e3_prod.value.failure_kind in ("duplicate_step_id", "fake_leak_to_prod")

    # 4. Near-duplicates differing only by case or internal whitespace -> duplicate_step_id;
    #    leading/trailing whitespace -> malformed.
    for id_a, id_b, expected_kind in (
        ("load", "Load", "duplicate_step_id"),
        ("load", "LOAD", "duplicate_step_id"),
        ("load step", "load  step", "duplicate_step_id"),
        ("load", " load ", "malformed"),
        ("load", "load ", "malformed"),
    ):
        with pytest.raises(be.BloodEffectsFailure) as e_nd:
            be.evaluate_blood_effects_manifest(
                _manifest_with_steps(
                    [
                        {"id": id_a, "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
                        {"id": id_b, "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
                    ]
                )
            )
        assert e_nd.value.failure_kind == expected_kind, f"{id_a!r} vs {id_b!r}: got {e_nd.value.failure_kind}"

    # 5. Unique step IDs still pass
    unique_rep = be.evaluate_blood_effects_manifest(
        _manifest_with_steps(
            [
                {"id": "load", "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
                {"id": "compute", "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
                {"id": "emit", "needs": {"services": ["kv.store"]}, "fails": {"errors": ["io"]}, "performed_effects": ["kv.store"]},
            ],
            surface="prod",
        )
    )
    assert unique_rep["effects_audit"]["step_count"] == 3
    assert unique_rep["prod_eligible"] is True


# ---------------------------------------------------------------------------
# Empty steps list: fixed to prod_eligible=False and declared in CARDs
# ---------------------------------------------------------------------------


def test_empty_steps_not_prod_eligible_and_refused_by_prod_verifier() -> None:
    empty_manifest = {
        "schema": be.BLOOD_EFFECTS_MANIFEST_SCHEMA,
        "case_id": "Case-Empty-Steps",
        "surface": "prod",
        "strict_effects": True,
        "fail_on_unknown_fails": False,
        "steps": [],
        "boundary_handlers": {},
        "boundary_calls": [],
    }
    rep = be.evaluate_blood_effects_manifest(empty_manifest)
    assert rep["effects_audit"]["step_count"] == 0
    assert rep["effects_audit"]["fails_coverage_status"] == "unknown"
    assert rep["status"] == "partial_unknown_fails"
    assert rep["absence_claimable"] is False
    assert rep["prod_eligible"] is False
    assert rep["receipt"]["prod_eligible"] is False
    assert rep["boundary_summary"]["prod_eligible"] is False

    with pytest.raises(be.BloodEffectsFailure) as exc:
        be.verify_prod_surface_report(rep)
    assert exc.value.failure_kind == "selection"

    # Stripping prod_eligible now fails closed as malformed (required field)
    stripped = {k: v for k, v in rep.items() if k != "prod_eligible"}
    with pytest.raises(be.BloodEffectsFailure) as exc2:
        be.verify_prod_surface_report(stripped)
    assert exc2.value.failure_kind == "malformed"

    # Forging prod_eligible=True with step_count=0 still fails as selection
    forged_empty = copy.deepcopy(rep)
    forged_empty["prod_eligible"] = True
    forged_empty.pop("receipt", None)
    forged_empty.pop("boundary_summary", None)
    with pytest.raises(be.BloodEffectsFailure) as exc3:
        be.verify_prod_surface_report(forged_empty)
    assert exc3.value.failure_kind == "selection"


# ---------------------------------------------------------------------------
# Item 0 fold-in: hardened verify_prod_surface_report negative & positive tests
# ---------------------------------------------------------------------------


def _genuine_prod_report() -> dict[str, Any]:
    return be.evaluate_blood_effects_manifest(
        {
            "schema": be.BLOOD_EFFECTS_MANIFEST_SCHEMA,
            "case_id": "Case-Genuine-Prod",
            "surface": "prod",
            "strict_effects": True,
            "fail_on_unknown_fails": False,
            "steps": [
                {
                    "id": "run_step",
                    "needs": {"services": ["kv.store"]},
                    "fails": {"errors": ["io"]},
                    "performed_effects": ["kv.store"],
                }
            ],
            "boundary_handlers": {
                "kv.store": {"service": "kv.store", "handler_kind": "real", "is_fake": False}
            },
            "boundary_calls": [],
        }
    )


def test_verify_prod_surface_report_rejects_forged_and_malformed() -> None:
    # 1. Forged minimal report (no prod_eligible, no effects_audit)
    with pytest.raises(be.BloodEffectsFailure) as e_min:
        be.verify_prod_surface_report({"surface": "prod", "used_fakes": False})
    assert e_min.value.failure_kind == "malformed"

    # 2. Missing / null / string-bool prod_eligible and used_fakes
    base_minimal = {
        "surface": "prod",
        "used_fakes": False,
        "prod_eligible": True,
        "effects_audit": {"step_count": 1},
    }
    assert be.verify_prod_surface_report(base_minimal)["verified"] is True

    for field in ("prod_eligible", "used_fakes"):
        missing = {k: v for k, v in base_minimal.items() if k != field}
        with pytest.raises(be.BloodEffectsFailure) as e_miss:
            be.verify_prod_surface_report(missing)
        assert e_miss.value.failure_kind == "malformed"
        for bad_val in (None, "true", "false", "1", "0", 1, 0):
            bad = {**base_minimal, field: bad_val}
            with pytest.raises(be.BloodEffectsFailure) as e_bad:
                be.verify_prod_surface_report(bad)
            assert e_bad.value.failure_kind == "malformed", f"{field}={bad_val!r}"

    # 3. Missing / null / non-dict effects_audit
    with pytest.raises(be.BloodEffectsFailure) as e_no_audit:
        be.verify_prod_surface_report({k: v for k, v in base_minimal.items() if k != "effects_audit"})
    assert e_no_audit.value.failure_kind == "malformed"
    for bad_audit in (None, [], "ok", 42, True):
        with pytest.raises(be.BloodEffectsFailure) as e_ba:
            be.verify_prod_surface_report({**base_minimal, "effects_audit": bad_audit})
        assert e_ba.value.failure_kind == "malformed"

    # 4. Missing / null / string / bool / 0 / negative / huge step_count
    with pytest.raises(be.BloodEffectsFailure) as e_no_sc:
        be.verify_prod_surface_report({**base_minimal, "effects_audit": {}})
    assert e_no_sc.value.failure_kind == "malformed"
    for bad_sc in (None, "1", "0", True, False, -1, 1.5, be.MAX_AUDITED_STEPS + 1, 10**12):
        with pytest.raises(be.BloodEffectsFailure) as e_sc:
            be.verify_prod_surface_report({**base_minimal, "effects_audit": {"step_count": bad_sc}})
        assert e_sc.value.failure_kind == "malformed", f"step_count={bad_sc!r}"
    with pytest.raises(be.BloodEffectsFailure) as e_zero:
        be.verify_prod_surface_report({**base_minimal, "effects_audit": {"step_count": 0}})
    assert e_zero.value.failure_kind == "selection"

    # 5. step_count vs len(steps) mismatch
    with pytest.raises(be.BloodEffectsFailure) as e_len:
        be.verify_prod_surface_report({**base_minimal, "effects_audit": {"step_count": 1, "steps": []}})
    assert e_len.value.failure_kind == "integrity"

    # 6. Surface case-variants and test surface claiming prod_eligible=True
    for bad_surf in ("PROD", "Prod", " prod", "prod ", "", None):
        with pytest.raises(be.BloodEffectsFailure) as e_s:
            be.verify_prod_surface_report({**base_minimal, "surface": bad_surf})
        assert e_s.value.failure_kind == "malformed"
    with pytest.raises(be.BloodEffectsFailure) as e_test:
        be.verify_prod_surface_report({**base_minimal, "surface": "test"})
    assert e_test.value.failure_kind == "fake_leak_to_prod"

    # 7. Unknown keys in report or effects_audit block prod-eligible
    with pytest.raises(be.BloodEffectsFailure) as e_uk_rep:
        be.verify_prod_surface_report({**base_minimal, "unexpected_key": True})
    assert e_uk_rep.value.failure_kind == "malformed"
    with pytest.raises(be.BloodEffectsFailure) as e_uk_aud:
        be.verify_prod_surface_report({**base_minimal, "effects_audit": {"step_count": 1, "extra_audit": 1}})
    assert e_uk_aud.value.failure_kind == "malformed"

    # 8. absence_claimable=True rejected
    with pytest.raises(be.BloodEffectsFailure) as e_abs:
        be.verify_prod_surface_report({**base_minimal, "absence_claimable": True})
    assert e_abs.value.failure_kind == "integrity"

    # 9. Re-sealed reports with flipped prod_eligible flag
    genuine = _genuine_prod_report()
    ver = be.verify_prod_surface_report(genuine)
    assert ver == {
        "verified": True,
        "surface": "prod",
        "used_fakes": False,
        "prod_eligible": True,
        "step_count": 1,
    }

    flipped_false = copy.deepcopy(genuine)
    flipped_false["prod_eligible"] = False
    with pytest.raises(be.BloodEffectsFailure) as e_ff:
        be.verify_prod_surface_report(flipped_false)
    assert e_ff.value.failure_kind == "selection"

    test_rep = be.evaluate_blood_effects_manifest(_sample_manifest(surface="test"))
    flipped_true_test = copy.deepcopy(test_rep)
    flipped_true_test["prod_eligible"] = True
    flipped_true_test["receipt"] = _reseal_blood_receipt({**test_rep["receipt"], "prod_eligible": True})
    with pytest.raises(be.BloodEffectsFailure) as e_ft:
        be.verify_prod_surface_report(flipped_true_test)
    assert e_ft.value.failure_kind == "fake_leak_to_prod"

    tampered_audit = copy.deepcopy(genuine)
    tampered_audit["effects_audit"]["step_count"] = 2
    tampered_audit["effects_audit"]["steps"].append(copy.deepcopy(tampered_audit["effects_audit"]["steps"][0]))
    with pytest.raises(be.BloodEffectsFailure) as e_ta:
        be.verify_prod_surface_report(tampered_audit)
    assert e_ta.value.failure_kind == "integrity"

    # 10. Fake-on-prod producer report still refused
    with pytest.raises(be.BloodEffectsFailure) as e_fop:
        be.evaluate_blood_effects_manifest(_sample_manifest(surface="prod"))
    assert e_fop.value.failure_kind == "fake_leak_to_prod"
