"""Branch-scoped invariant and receipt tests for recipe/fleet-self-audit."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.cards import verify_card_parity  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import validate_recipe  # noqa: E402

EXPECTED_HARNESSES = frozenset({
    "harness-portal-hub",
    "harness-data-viz",
    "harness-repo-distiller",
    "harness-arch-modernizer",
    "harness-docs-architect",
    "harness-knowledge-graph",
    "harness-ontology-spider",
})


def test_branch_slice_layout_pin_and_scope_honesty() -> None:
    present = {p.name for p in REPO_ROOT.glob("harness-*") if p.is_dir()}
    assert present == EXPECTED_HARNESSES

    recipes = sorted(p.name for p in (REPO_ROOT / "recipes").glob("*.json"))
    assert recipes == ["fleet_self_audit_mission.json"]

    cat = build_catalog(REPO_ROOT)
    cat_names = {h.get("id") or h.get("harness") for h in cat["harnesses"]}
    assert cat_names == EXPECTED_HARNESSES

    parity = verify_card_parity(REPO_ROOT)
    assert parity["verified_count"] == 7

    pin = json.loads((REPO_ROOT / "pinned_core.json").read_text(encoding="utf-8"))
    assert pin["branch"] == "recipe/fleet-self-audit"
    assert pin["core_source_branch"] == "spawned-harnesses"
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert pin["pinned_core_commit"] in readme
    assert "branch-scoped audit" in readme.lower()

    conns = json.loads((REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["root_count"] == 0
    for c in conns["connections"]:
        path = str(c.get("path", ""))
        if path.startswith("harness-"):
            assert path.split("/", 1)[0] in EXPECTED_HARNESSES

    mem = json.loads((REPO_ROOT / "cards" / "snap_memory.json").read_text(encoding="utf-8"))
    assert mem["episode_count"] == len(mem["episodes"])
    for ep in mem["episodes"]:
        assert set(ep.get("harness_chain") or []) <= EXPECTED_HARNESSES

    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "cloud_security_kg_chain.json" not in agents
    assert "branch-scoped audit" in agents.lower()
    assert pin["pinned_core_commit"] in agents


def test_branch_recipe_runs_with_verified_receipt(tmp_path: Path) -> None:
    recipe_path = REPO_ROOT / "recipes" / "fleet_self_audit_mission.json"
    recipe_dict = json.loads(recipe_path.read_text(encoding="utf-8"))
    catalog_dict = build_catalog(REPO_ROOT)
    validation = validate_recipe(recipe_dict, catalog_dict)
    assert validation["valid"] is True
    assert validation["step_count"] == 9

    run_dir = tmp_path / "run"
    receipt_path = tmp_path / "receipt.json"
    runner = CliRunner()
    res_run = runner.invoke(
        compose_cli.cli,
        ["run", str(recipe_path), "--run-dir", str(run_dir), "-o", str(receipt_path), "--detail", "summary"],
    )
    assert res_run.exit_code == 0, res_run.output
    res_chk = runner.invoke(compose_cli.cli, ["inspect-receipt", str(receipt_path), "--run-dir", str(run_dir)])
    assert res_chk.exit_code == 0, res_chk.output
    checked = json.loads(res_chk.output)
    assert checked["verified"] is True
    assert checked["artifacts_verified"] is True
    assert checked["recipe_id"] == "fleet_self_audit_mission"
    assert checked["receipt_id"].startswith("compb:")
    for req_conn in (
        "conn:catalog-json",
        "conn:cards-snap-memory-json",
        "conn:repo-distiller-distill-manifest-json",
        "conn:arch-modernizer-arch-manifest-json",
        "conn:docs-architect-doc-manifest-json",
    ):
        assert req_conn in checked["connections_used"]
