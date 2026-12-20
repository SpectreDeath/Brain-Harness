"""Tests for pure-stdlib recipe governance, deduplication, staleness & learning loop."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.recipe_registry import audit_recipes, promote_episode, refresh_recipes  # noqa: E402
from _compose.snap_memory import record_episode  # noqa: E402


def test_all_recipes_have_valid_meta_fresh_and_zero_exact_duplicates() -> None:
    report = audit_recipes(REPO_ROOT)
    assert report["recipe_count"] >= 13
    assert report["meta_coverage"] == 1.0
    assert report["counts_by_freshness"]["BROKEN"] == 0
    assert report["exact_duplicate_count"] == 0
    for rec in report["recipes"]:
        assert rec["meta_issues"] == [], f"{rec['recipe_id']} meta issues: {rec['meta_issues']}"
        assert rec["last_receipt_id"] and rec["last_receipt_id"].startswith("compb:")
        assert rec["freshness_basis"] in {
            "backed_by_snap_memory_episode",
            "unbacked_self_declared_receipt",
        }
        if rec["freshness_basis"] == "unbacked_self_declared_receipt":
            assert rec["freshness"] == "STALE"


def test_duplicate_and_staleness_detection_in_isolated_workspace(tmp_path: Path) -> None:
    rdir = tmp_path / "recipes"
    rdir.mkdir(parents=True)
    mem_path = tmp_path / "snap_memory.json"

    base_recipe = json.loads((REPO_ROOT / "recipes" / "portal_hub_data_kg_pipeline.json").read_text(encoding="utf-8"))
    # Copy 1: fresh canonical (backed by matching snap_memory episode)
    fresh_rid = base_recipe["meta"]["last_receipt_id"]
    (rdir / "a_fresh.json").write_text(json.dumps({**base_recipe, "recipe_id": "a_fresh"}), encoding="utf-8")
    # Copy 2: exact duplicate structure -> must flag exact_duplicate_count == 1
    (rdir / "b_dup.json").write_text(json.dumps({**base_recipe, "recipe_id": "b_dup"}), encoding="utf-8")
    # Copy 3: stale timestamp (> 30 days) with its own backed old episode
    old_rid = "compb:" + ("c" * 64)
    stale_meta = {**base_recipe["meta"], "last_verified_utc": "2026-01-01T00:00:00Z", "last_receipt_id": old_rid}
    (rdir / "c_stale.json").write_text(
        json.dumps({**base_recipe, "recipe_id": "c_stale", "meta": stale_meta}),
        encoding="utf-8",
    )
    # Copy 4: broken missing fixture file
    broken_steps = list(base_recipe["steps"])
    broken_steps[0] = {**broken_steps[0], "args": ["run-pipeline", "fixtures/does_not_exist.json", "--detail", "complete"]}
    (rdir / "d_broken.json").write_text(
        json.dumps({**base_recipe, "recipe_id": "d_broken", "steps": broken_steps}),
        encoding="utf-8",
    )

    from _compose.io_guard import canonical_json, sha256_hex

    fresh_doc = {**base_recipe, "recipe_id": "a_fresh"}
    stale_doc = {**base_recipe, "recipe_id": "c_stale", "meta": stale_meta}
    base_chain = [str(s.get("harness") or "") for s in (base_recipe.get("steps") or []) if s.get("harness")]
    mem_path.write_text(
        json.dumps({
            "schema": "compose_core.snap_memory/1",
            "episodes": [
                {
                    "episode_id": "ep:fresh_demo",
                    "query": "fresh",
                    "harness_chain": base_chain,
                    "ports_used": ["kg_triples/1"],
                    "tags": ["a_fresh"],
                    "outcome": "ok",
                    "receipt_id": fresh_rid,
                    "recipe_id": "a_fresh",
                    "recipe_sha256": sha256_hex(canonical_json(fresh_doc)),
                    "observed_at_utc": "2026-12-18T12:00:00Z",
                },
                {
                    "episode_id": "ep:stale_demo",
                    "query": "stale",
                    "harness_chain": base_chain,
                    "ports_used": ["kg_triples/1"],
                    "tags": ["c_stale"],
                    "outcome": "ok",
                    "receipt_id": old_rid,
                    "recipe_id": "c_stale",
                    "recipe_sha256": sha256_hex(canonical_json(stale_doc)),
                    "observed_at_utc": "2026-01-01T00:00:00Z",
                },
            ],
        }),
        encoding="utf-8",
    )

    rep = audit_recipes(REPO_ROOT, recipes_dir=rdir, memory_path=mem_path, now_utc="2026-12-20T12:00:00Z")
    assert rep["recipe_count"] == 4
    assert rep["exact_duplicate_count"] >= 1
    by_id = {r["recipe_id"]: r for r in rep["recipes"]}
    assert by_id["a_fresh"]["freshness"] == "FRESH"
    assert by_id["c_stale"]["freshness"] == "STALE"
    assert by_id["d_broken"]["freshness"] == "BROKEN"
    assert any("does_not_exist.json" in item for item in by_id["d_broken"]["missing_files"])


def test_refresh_recipes_and_promote_episode_lifecycle(tmp_path: Path) -> None:
    rdir = tmp_path / "recipes"
    rdir.mkdir(parents=True)
    for fname in ("portal_hub_data_kg_pipeline.json", "electronics_hardware_ont_chain.json"):
        shutil.copy2(REPO_ROOT / "recipes" / fname, rdir / fname)

    mem_path = tmp_path / "snap_memory.json"

    ref = refresh_recipes(
        REPO_ROOT,
        recipe_ids=["portal_hub_data_kg_pipeline"],
        write_meta=True,
        record_memory=False,
        recipes_dir=rdir,
        memory_path=mem_path,
    )
    assert ref["refreshed_count"] == 1
    assert ref["results"][0]["verified"] is True
    assert ref["results"][0]["receipt_id"].startswith("compb:")

    # Episode duplicating existing portal->kg->ont chain must be refused unless force=True
    dup_receipt = "compb:" + ("a" * 64)
    dup_doc = record_episode(
        mem_path,
        query="portal hub ingest sqlite into knowledge graph and ontology spider",
        harness_chain=["harness-portal-hub", "harness-knowledge-graph", "harness-ontology-spider"],
        ports_used=["kg_triples/1"],
        receipt_id=dup_receipt,
    )
    dup_ep_id = dup_doc["episodes"][-1]["episode_id"]
    try:
        promote_episode(REPO_ROOT, dup_ep_id, memory_path=mem_path, recipes_dir=rdir)
        raise AssertionError("Expected ComposeFailure conflict on duplicate episode promotion")
    except ComposeFailure as exc:
        assert exc.failure_kind == "conflict"

    # Novel verified chain promotes cleanly to an executable JSON recipe with valid meta
    uniq_receipt = "compb:" + ("b" * 64)
    uniq_doc = record_episode(
        mem_path,
        query="osint recon geojson check in geospatial gis",
        harness_chain=["harness-osint", "harness-geospatial-gis"],
        ports_used=["geojson/1"],
        receipt_id=uniq_receipt,
    )
    uniq_ep_id = uniq_doc["episodes"][-1]["episode_id"]
    prom = promote_episode(
        REPO_ROOT,
        uniq_ep_id,
        recipe_id="osint_gis_promoted",
        tier="experimental",
        memory_path=mem_path,
        recipes_dir=rdir,
    )
    assert prom["recipe_id"] == "osint_gis_promoted"
    assert (rdir / "osint_gis_promoted.json").is_file()
    assert prom["recipe"]["meta"]["last_receipt_id"] is None
    assert prom["recipe"]["meta"]["last_verified_utc"] is None


def test_cli_audit_recipes_command() -> None:
    runner = CliRunner()
    res = runner.invoke(compose_cli.cli, ["audit-recipes", "--fail-on-broken"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["recipe_count"] >= 13
    assert data["counts_by_freshness"]["BROKEN"] == 0
