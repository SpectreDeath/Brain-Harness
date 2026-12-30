"""Single canonical derived-count parity check across registries, docs, cards, and landscape.

Adding or removing a recipe, connection, or catalog edge must fail loudly on
every stale surface (headers, cross-checks, hashes, docs, cards).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import counts_parity as cp  # noqa: E402


def test_all_doc_count_surfaces_match_derived() -> None:
    issues = cp.check_all_count_surfaces(_REPO_ROOT)
    assert not issues, "Stale or mismatched count/hash surface(s) detected:\n" + "\n".join(issues)


def test_stale_count_scanner_catches_synthetic_second_count() -> None:
    derived = cp.derive_fleet_counts(_REPO_ROOT)
    wrong = derived["recipes"] - 1
    sample = (
        f"Line 1 has `{derived['recipes']}` multi-harness recipes.\n"
        f"Line 2 has stale text across all `{wrong}` recipes.\n"
    )
    stale = cp.scan_text_for_stale_counts("synthetic/ARCHITECTURE.md", sample, derived)
    assert len(stale) == 1
    assert "synthetic/ARCHITECTURE.md:2:" in stale[0]
    assert f"found={wrong}" in stale[0]
    assert f"expected={derived['recipes']}" in stale[0]


def test_stale_headers_cross_checks_and_hashes_caught() -> None:
    # connections.json stale connection_count & root_count (incl. bool-as-int coercion)
    conns_doc = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    bad_conn = copy.deepcopy(conns_doc)
    bad_conn["connection_count"] = len(bad_conn["connections"]) - 1
    bad_conn["root_count"] = True  # bool is subclass of int — must fail strict check
    errs_c = cp.verify_connections_header_parity(bad_conn)
    assert any("connection_count=" in e for e in errs_c)
    assert any("root_count=" in e for e in errs_c)

    # catalog.json stale header counts & digest
    cat_doc = json.loads((_REPO_ROOT / "catalog.json").read_text(encoding="utf-8"))
    bad_cat = copy.deepcopy(cat_doc)
    bad_cat["connection_count"] = len(bad_cat["connections"]) - 2
    bad_cat["harness_count"] = len(bad_cat["harnesses"]) + 1
    bad_cat["catalog_sha256"] = "0" * 64
    errs_cat = cp.verify_catalog_header_parity(bad_cat)
    assert any("connection_count=" in e for e in errs_cat)
    assert any("harness_count=" in e for e in errs_cat)
    assert any("catalog_sha256=" in e for e in errs_cat)

    # cards/landscape_graph.json stale declared counts, cross-checks, and hash
    lg_doc = json.loads((_REPO_ROOT / "cards" / "landscape_graph.json").read_text(encoding="utf-8"))
    bad_lg = copy.deepcopy(lg_doc)
    bad_lg["triple_count"] = len(bad_lg["triples"]) - 1
    bad_lg["declared_capability_count"] = bad_lg["declared_capability_count"] + 1
    bad_lg["unique_declared_capability_count"] = bad_lg["unique_declared_capability_count"] - 1
    bad_lg["ontology_capability_count"] = bad_lg["ontology_capability_count"] + 1
    bad_lg["delegation_count"] = len(bad_lg["delegations"]) - 1
    bad_lg["landscape_sha256"] = "f" * 64
    errs_lg = cp.verify_landscape_header_and_hash_parity(
        bad_lg,
        expected_recipe_count=len(lg_doc["recipes"]) + 1,
        expected_catalog_edge_count=len(lg_doc["snap_edges"]) + 1,
        expected_harness_count=len(lg_doc["harnesses"]) + 1,
    )
    for needle in (
        "triple_count=",
        "declared_capability_count=",
        "unique_declared_capability_count=",
        "ontology_capability_count=",
        "delegation_count=",
        "len(recipes)=",
        "len(snap_edges)=",
        "len(harnesses)=",
        "landscape_sha256=",
    ):
        assert any(needle in e for e in errs_lg), (needle, errs_lg)

    # AGENTS breakdown sub-counts & root_count
    derived = cp.derive_fleet_counts(_REPO_ROOT)
    bad_agents = (
        f"`connections.json` holds `{derived['connections']}` entries (`root_count: 1`, portable): "
        f"`{derived['connections_hash_verified'] - 1}` hash-verified local bindings, "
        f"`{derived['connections_existence_only'] + 1}` existence-only, "
        f"and `{derived['connections_external'] + 1}` external in-place gateways."
    )
    errs_a = cp.scan_agents_breakdown_counts(bad_agents, derived)
    assert len(errs_a) == 4


def test_loaders_fail_loudly_on_stale_connections_header(tmp_path: Path) -> None:
    import pytest

    from _compose.io_guard import ComposeFailure
    from _compose.dag_runner import _load_connections_map

    portal_tools = _REPO_ROOT / "harness-portal-hub" / "_tools"
    if str(portal_tools) not in sys.path:
        sys.path.insert(0, str(portal_tools))
    from portal_core.connections import load_connections
    from portal_core.io_guard import TargetFailure

    stale_file = tmp_path / "connections.json"
    stale_file.write_text(
        json.dumps(
            {
                "schema": "portal_core.connections/1",
                "root_count": 0,
                "connection_count": 0,
                "roots": [],
                "connections": [{"name": "sample", "ref": "conn:sample", "kind": "json", "path": "a.json"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ComposeFailure, match="connection_count"):
        _load_connections_map(tmp_path, connections_path=stale_file)
    with pytest.raises(TargetFailure, match="connection_count"):
        load_connections(tmp_path, registry_path=stale_file)
