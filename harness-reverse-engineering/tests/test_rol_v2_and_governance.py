"""Tests for ROL v2 proof-applicability, authority gating, owner drift, and v1 compatibility."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"
STAGES_DIR = HARNESS_ROOT / "stages"


def _load_cli(skill: str, name: str) -> ModuleType:
    script = SKILLS_DIR / skill / "scripts" / name
    spec = importlib.util.spec_from_file_location(script.stem, script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[script.stem] = mod
    spec.loader.exec_module(mod)
    return mod


def test_rol_v2_owner_hash_drift_invalidates_closure(tmp_path: Path) -> None:
    rol_mod = _load_cli("reconstruction-obligation-ledger", "rol_engine.py")
    runner = CliRunner()
    ledger = tmp_path / "rol_v2.json"

    owner = tmp_path / "owner_impl.py"
    owner.write_text("def add() -> int:\n    return 42\n", encoding="utf-8")

    ev_file = STAGES_DIR / "01_research" / "output" / "rea_inspect.json"
    ev_id = runner.invoke(rol_mod.cli, ["ingest", str(ev_file), "--provider", "rea", "--format", "wasm", "--ledger", str(ledger)]).output.strip()

    assert runner.invoke(rol_mod.cli, ["obligation", "add", "WASM add", "--id", "ob_1", "--layer", "runtime", "--ledger", str(ledger)]).exit_code == 0
    assert runner.invoke(rol_mod.cli, ["obligation", "transition", "ob_1", "--to", "characterized", "--evidence", ev_id, "--ledger", str(ledger)]).exit_code == 0
    assert runner.invoke(rol_mod.cli, ["obligation", "transition", "ob_1", "--to", "implemented", "--owner-path", str(owner), "--ledger", str(ledger)]).exit_code == 0
    assert runner.invoke(rol_mod.cli, ["obligation", "transition", "ob_1", "--to", "verified", "--ledger", str(ledger)]).exit_code == 0

    # Passes --check-owners initially
    ok = runner.invoke(rol_mod.cli, ["verify", str(ledger), "--check-owners", "--strict", "--json-output"])
    assert ok.exit_code == 0, ok.output
    assert json.loads(ok.output)["is_closed"] is True

    # Mutate owner file -> drift invalidates closure!
    owner.write_text("def add() -> int:\n    return 99\n", encoding="utf-8")
    drifted = runner.invoke(rol_mod.cli, ["verify", str(ledger), "--check-owners", "--strict", "--json-output"])
    assert drifted.exit_code != 0
    drift_json = json.loads(drifted.output)
    assert drift_json["is_closed"] is False
    assert drift_json["owner_drifts"][0]["reason"] == "owner_sha256_mismatch"

    # Attempting to re-bind same version 1 with new SHA is refused as conflict until version is bumped
    conflict = runner.invoke(
        rol_mod.cli,
        ["obligation", "transition", "ob_1", "--to", "contradicted", "--owner-path", str(owner), "--ledger", str(ledger)],
    )
    assert conflict.exit_code != 0


def test_rol_v2_dependencies_residual_unknowns_and_authority_tiers(tmp_path: Path) -> None:
    rol_mod = _load_cli("reconstruction-obligation-ledger", "rol_engine.py")
    runner = CliRunner()
    ledger = tmp_path / "gov.json"
    owner = tmp_path / "impl.py"
    owner.write_text("x = 1\n", encoding="utf-8")

    ev_static_file = STAGES_DIR / "01_research" / "output" / "rea_inspect.json"
    ev_static = runner.invoke(
        rol_mod.cli,
        ["ingest", str(ev_static_file), "--provider", "rea", "--format", "wasm", "--authority", "static", "--ledger", str(ledger)],
    ).output.strip()

    # Obligation requiring process authority + dependency + residual unknown
    assert runner.invoke(
        rol_mod.cli,
        [
            "obligation", "add", "Base contract",
            "--id", "ob_base", "--layer", "cli", "--ledger", str(ledger),
        ],
    ).exit_code == 0

    assert runner.invoke(
        rol_mod.cli,
        [
            "obligation", "add", "Runtime contract",
            "--id", "ob_proc", "--layer", "process",
            "--authority", "process",
            "--depends-on", "ob_base",
            "--residual-unknown", "unk_1",
            "--ledger", str(ledger),
        ],
    ).exit_code == 0

    # Verify ob_proc with static evidence -> blocked by authority, dependency, and unknown!
    for tgt, extra in (
        ("characterized", ["--evidence", ev_static]),
        ("implemented", ["--owner-path", str(owner)]),
        ("verified", []),
    ):
        assert runner.invoke(rol_mod.cli, ["obligation", "transition", "ob_proc", "--to", tgt, *extra, "--ledger", str(ledger)]).exit_code == 0

    # Complete ob_base cleanly too
    for tgt, extra in (
        ("characterized", ["--evidence", ev_static]),
        ("implemented", ["--owner-path", str(owner)]),
        ("verified", []),
    ):
        assert runner.invoke(rol_mod.cli, ["obligation", "transition", "ob_base", "--to", tgt, *extra, "--ledger", str(ledger)]).exit_code == 0

    res = runner.invoke(rol_mod.cli, ["verify", str(ledger), "--strict", "--json-output"])
    assert res.exit_code != 0
    rep = json.loads(res.output)
    assert rep["residual_unknowns"]
    assert rep["authority_violations"][0]["required_authority"] == "process"


def test_v1_ledger_backward_compatible_and_facet_cross_tool(tmp_path: Path) -> None:
    rol_mod = _load_cli("reconstruction-obligation-ledger", "rol_engine.py")
    facet_mod = _load_cli("differential-facet-verifier", "facet_engine.py")
    bf_mod = _load_cli("rea-reverse-engineering", "binary_forensics.py")
    runner = CliRunner()

    # Existing Stage 02 v1 ledger passes --check-owners --strict cleanly
    v1_ledger = STAGES_DIR / "02_draft" / "output" / "rol_ledger.json"
    res = runner.invoke(rol_mod.cli, ["verify", str(v1_ledger), "--check-owners", "--root", str(HARNESS_ROOT), "--strict", "--json-output"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["is_closed"] is True

    # binary_forensics envelope feeds cleanly into facet_engine compare & verify
    wasm = HARNESS_ROOT / "fixtures" / "sample_minimal.wasm"
    env_out = tmp_path / "bf_wasm.json"
    assert runner.invoke(bf_mod.cli, ["inspect", str(wasm), "--output", str(env_out)]).exit_code == 0
    diff_out = tmp_path / "bf_diff.json"
    cmp_res = runner.invoke(facet_mod.cli, ["compare", str(env_out), str(env_out), "--format", "json", "--output", str(diff_out)])
    assert cmp_res.exit_code == 0, cmp_res.output
    assert runner.invoke(facet_mod.cli, ["verify", str(diff_out), "--json-output"]).exit_code == 0
