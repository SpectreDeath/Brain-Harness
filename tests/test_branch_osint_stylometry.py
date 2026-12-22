"""Branch-scoped invariant and receipt tests for recipe/osint-stylometry."""

from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.cards import verify_card_parity  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import validate_recipe  # noqa: E402

EXPECTED_HARNESSES = frozenset({
    "harness-osint",
    "harness-stylometry-forensics",
    "harness-knowledge-graph",
    "harness-ontology-spider",
})


def test_branch_slice_layout_and_pin() -> None:
    # 1. Only the 4 slice harnesses exist
    present = {p.name for p in REPO_ROOT.glob("harness-*") if p.is_dir()}
    assert present == EXPECTED_HARNESSES

    # 2. Only the branch recipe exists
    recipes = sorted(p.name for p in (REPO_ROOT / "recipes").glob("*.json"))
    assert recipes == ["osint_stylometry_kg_chain.json"]

    # 3. Catalog discovers exactly those 4 harnesses
    cat = build_catalog(REPO_ROOT)
    cat_names = {h.get("id") or h.get("harness") for h in cat["harnesses"]}
    assert cat_names == EXPECTED_HARNESSES

    # 4. Card mirror parity 4/4
    parity = verify_card_parity(REPO_ROOT)
    assert parity["verified_count"] == 4

    # 5. pinned_core.json matches README and never-fork policy
    pin = json.loads((REPO_ROOT / "pinned_core.json").read_text(encoding="utf-8"))
    assert pin["branch"] == "recipe/osint-stylometry"
    assert pin["core_source_branch"] == "spawned-harnesses"
    assert pin["pinned_core_commit"] in (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    # 6. connections.json and snap_memory.json stay slice-scoped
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

    # 7. AGENTS.md is branch-scoped (no stale fleet-wide recipe/count references)
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "cloud_security_kg_chain.json" not in agents
    assert "28 harnesses" not in agents


def test_branch_recipe_runs_with_verified_receipt(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from _compose import compose_cli

    recipe_path = REPO_ROOT / "recipes" / "osint_stylometry_kg_chain.json"
    recipe_dict = json.loads(recipe_path.read_text(encoding="utf-8"))
    catalog_dict = build_catalog(REPO_ROOT)
    validation = validate_recipe(recipe_dict, catalog_dict)
    assert validation["valid"] is True
    assert validation["step_count"] == 6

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
    assert checked["recipe_id"] == "osint_stylometry_kg_chain"
    assert checked["receipt_id"].startswith("compb:")
