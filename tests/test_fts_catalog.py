"""Tests for pure-stdlib SQLite FTS5 catalog compilation, parity verification, and capability count reconciliation."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys

from click.testing import CliRunner
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.fts_catalog import build_fts_catalog, get_fts_meta, query_fts_catalog, verify_fts_catalog_parity  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.landscape_kg import compile_landscape_graph  # noqa: E402


def test_capability_count_reconciliation_and_fts_parity(tmp_path: Path) -> None:
    graph = compile_landscape_graph(REPO_ROOT)
    assert graph["harness_count"] == 29
    assert graph["declared_capability_count"] == 192
    assert graph["unique_declared_capability_count"] == 191
    assert graph["ontology_capability_count"] == graph["capability_count"] == 232

    db_path = tmp_path / "catalog.sqlite"
    built = build_fts_catalog(REPO_ROOT, db_path=db_path)
    assert built["harness_count"] == 29
    assert built["declared_capability_count"] == 192
    assert db_path.is_file()

    parity = verify_fts_catalog_parity(REPO_ROOT, db_path=db_path)
    assert parity["verified"] is True
    assert parity["mismatches"] == []

    # Tamper a row in the compiled SQLite DB and verify parity guard catches drift
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute("UPDATE harnesses SET card_sha256 = 'deadbeef' WHERE harness = 'harness-osint'")
    finally:
        conn.close()

    with pytest.raises(ComposeFailure) as exc:
        verify_fts_catalog_parity(REPO_ROOT, db_path=db_path)
    assert exc.value.failure_kind == "integrity"


def test_fts_search_match_modes_facets_meta_and_cli(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.sqlite"
    build_fts_catalog(REPO_ROOT, db_path=db_path)

    meta = get_fts_meta(db_path, include_cards=False)
    assert meta["harness_count"] == 29
    assert meta["declared_capability_count"] == 192
    assert "harnesses" not in meta
    assert "sarif/2.1.0" in meta["ports"]

    # Strict 'all' match in auto mode
    res_all = query_fts_catalog(db_path, "kubernetes rbac", match="auto")
    assert res_all["match_mode_used"] == "all"
    assert any(it["harness"] == "harness-cloud-k8s" for it in res_all["items"])

    # Auto fallback from 'all' to 'any' when combined terms don't co-occur
    res_fb = query_fts_catalog(db_path, "ebbinghaus nonexistentxyztoken", match="auto")
    assert res_fb["match_mode_used"] == "any"
    assert any(it["harness"] == "harness-memory-graph" for it in res_fb["items"])

    # Facet filter by port
    res_port = query_fts_catalog(db_path, "", port="eval_report/1")
    names = {it["harness"] for it in res_port["items"]}
    assert "harness-agent-reliability" in names
    assert "harness-self-evolution" in names

    # CLI smoke for build-fts-index, verify-fts-parity, and search-fts
    runner = CliRunner()
    r1 = runner.invoke(compose_cli.cli, ["build-fts-index", "--db", str(db_path)])
    assert r1.exit_code == 0, r1.output
    assert json.loads(r1.output)["harness_count"] == 29

    r2 = runner.invoke(compose_cli.cli, ["verify-fts-parity", "--db", str(db_path)])
    assert r2.exit_code == 0, r2.output
    assert json.loads(r2.output)["verified"] is True

    r3 = runner.invoke(compose_cli.cli, ["search-fts", "--db", str(db_path), "--meta-only"])
    assert r3.exit_code == 0, r3.output
    assert json.loads(r3.output)["declared_capability_count"] == 192
