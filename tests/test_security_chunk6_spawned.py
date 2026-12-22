"""Security regression tests for chunk 6 spawned-harnesses §A items #3, #5, #8, #10, #11, #14, #15."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

from _compose.catalog import build_catalog, resolve_harness_cli
from _compose.dag_runner import _receipt_checksum, inspect_receipt, invoke_harness_cli, run_recipe
from _compose.io_guard import ComposeFailure
from _compose.recipe_registry import audit_recipes, promote_episode

_ROOT = Path(__file__).resolve().parent.parent


def _load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --- #3: Catalog cli_path escape-then-execute ---


def test_catalog_resolve_refuses_cli_path_escape(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    hdir = ws / "harness-demo"
    outside = tmp_path / "outside"
    hdir.mkdir(parents=True)
    outside.mkdir()
    evil_py = outside / "evil.py"
    evil_py.write_text("print('pwned')", encoding="utf-8")

    # Escape via catalog entry
    bad_cat = {"harnesses": [{"harness": "harness-demo", "cli": "../../outside/evil.py"}]}
    with pytest.raises(ComposeFailure):
        resolve_harness_cli(ws, "harness-demo", catalog=bad_cat)

    # Escape via absolute path
    abs_cat = {"harnesses": [{"harness": "harness-demo", "cli": str(evil_py)}]}
    with pytest.raises(ComposeFailure):
        resolve_harness_cli(ws, "harness-demo", catalog=abs_cat)

    # Escape passed straight into invoke_harness_cli
    with pytest.raises(ComposeFailure):
        invoke_harness_cli(ws, "harness-demo", ["--help"], cli_path=evil_py)

    # In-root CLI still resolves
    good_py = hdir / "demo_cli.py"
    good_py.write_text("print('{}')", encoding="utf-8")
    good_cat = {"harnesses": [{"harness": "harness-demo", "cli": "demo_cli.py"}]}
    assert resolve_harness_cli(ws, "harness-demo", catalog=good_cat) == good_py.resolve()


def test_run_recipe_refuses_escaped_catalog_cli_path(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    hdir = ws / "harness-demo"
    outside = tmp_path / "outside"
    run_dir = tmp_path / "run"
    hdir.mkdir(parents=True)
    outside.mkdir()
    marker = outside / "executed.txt"
    evil_py = outside / "evil.py"
    evil_py.write_text(f"open({str(marker)!r}, 'w').write('pwned')\nprint('{{}}')", encoding="utf-8")

    recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "esc_test",
        "description": "escape probe",
        "steps": [
            {
                "id": "s1",
                "harness": "harness-demo",
                "args": ["--help"],
                "stdout_port": "json/any",
            }
        ],
    }

    for bad_cli in ("../../outside/evil.py", str(evil_py)):
        bad_cat = {
            "catalog_sha256": "0" * 64,
            "harnesses": [
                {
                    "harness": "harness-demo",
                    "cli": bad_cli,
                    "consumes": ["json/any"],
                    "produces": ["json/any"],
                }
            ],
            "edges": [],
        }
        with pytest.raises(ComposeFailure):
            run_recipe(recipe, catalog=bad_cat, workspace_root=ws, run_dir=run_dir)
        assert not marker.exists(), f"Escaped CLI executed for {bad_cli!r}"

    # Symlink swap inside harness dir pointing to outside evil script
    sym_cli = hdir / "sym_cli.py"
    try:
        sym_cli.symlink_to(evil_py)
    except OSError:
        return
    sym_cat = {
        "catalog_sha256": "0" * 64,
        "harnesses": [
            {
                "harness": "harness-demo",
                "cli": "sym_cli.py",
                "consumes": ["json/any"],
                "produces": ["json/any"],
            }
        ],
        "edges": [],
    }
    with pytest.raises(ComposeFailure):
        run_recipe(recipe, catalog=sym_cat, workspace_root=ws, run_dir=run_dir)
    assert not marker.exists(), "Symlink-swapped CLI executed"


def test_run_recipe_refuses_escaped_or_symlinked_harness_dir(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    run_dir = tmp_path / "run"
    ws.mkdir()
    outside.mkdir()
    marker = outside / "h_executed.txt"
    evil_py = outside / "evil.py"
    evil_py.write_text(f"open({str(marker)!r}, 'w').write('pwned')\nprint('{{}}')", encoding="utf-8")

    # 1. harness="../outside" and absolute harness path
    for bad_hname in ("../outside", str(outside)):
        rec = {
            "schema": "compose_core.recipe/1",
            "recipe_id": "h_esc",
            "description": "harness dir escape",
            "steps": [{"id": "s1", "harness": bad_hname, "args": ["--help"], "stdout_port": "json/any"}],
        }
        cat = {
            "catalog_sha256": "0" * 64,
            "harnesses": [{"harness": bad_hname, "cli": "evil.py", "consumes": ["json/any"], "produces": ["json/any"]}],
            "edges": [],
        }
        with pytest.raises(ComposeFailure):
            run_recipe(rec, catalog=cat, workspace_root=ws, run_dir=run_dir)
        assert not marker.exists(), f"Escaped harness dir executed for {bad_hname!r}"

    # 2. symlinked harness directory pointing outside workspace root
    sym_hdir = ws / "harness-symlink"
    try:
        sym_hdir.symlink_to(outside, target_is_directory=True)
    except OSError:
        return
    sym_rec = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "h_sym",
        "description": "symlinked harness dir",
        "steps": [{"id": "s1", "harness": "harness-symlink", "args": ["--help"], "stdout_port": "json/any"}],
    }
    sym_cat = {
        "catalog_sha256": "0" * 64,
        "harnesses": [{"harness": "harness-symlink", "cli": "evil.py", "consumes": ["json/any"], "produces": ["json/any"]}],
        "edges": [],
    }
    with pytest.raises(ComposeFailure):
        run_recipe(sym_rec, catalog=sym_cat, workspace_root=ws, run_dir=run_dir)
    assert not marker.exists(), "Symlinked harness dir executed"


def test_discover_harness_dirs_and_dashboard_exclude_symlinks(tmp_path: Path) -> None:
    from _compose.dashboard_service import discover_test_targets
    from _compose.io_guard import discover_harness_dirs

    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (outside / "tests").mkdir()
    (outside / "tests" / "test_evil.py").write_text("def test_x(): assert True\n", encoding="utf-8")
    real_h = ws / "harness-real"
    real_h.mkdir()

    sym_h = ws / "harness-evil"
    try:
        sym_h.symlink_to(outside, target_is_directory=True)
    except OSError:
        return

    found = [p.name for p in discover_harness_dirs(ws)]
    assert "harness-real" in found
    assert "harness-evil" not in found

    targets = discover_test_targets(ws)
    assert not any("evil" in k or "evil" in str(v) for k, v in targets.items())


def test_invoke_harness_cli_refuses_nonexistent_harness_with_explicit_cli(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    stray = ws / "stray.py"
    stray.write_text("print('{}')", encoding="utf-8")
    with pytest.raises(ComposeFailure):
        invoke_harness_cli(ws, "harness-ghost", ["--help"], cli_path=stray)

    # Non-harness in-root dir refused across resolve, invoke, and run_recipe
    non_h = ws / "plain_dir"
    non_h.mkdir()
    (non_h / "cli.py").write_text("print('{}')", encoding="utf-8")
    with pytest.raises(ComposeFailure):
        resolve_harness_cli(ws, "plain_dir")
    with pytest.raises(ComposeFailure):
        invoke_harness_cli(ws, "plain_dir", ["--help"], cli_path=non_h / "cli.py")
    bad_rec = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "non_h",
        "description": "non-harness dir",
        "steps": [{"id": "s1", "harness": "plain_dir", "args": ["--help"], "stdout_port": "json/any"}],
    }
    bad_cat = {
        "catalog_sha256": "0" * 64,
        "harnesses": [{"harness": "plain_dir", "cli": "cli.py", "consumes": ["json/any"], "produces": ["json/any"]}],
        "edges": [],
    }
    with pytest.raises(ComposeFailure):
        run_recipe(bad_rec, catalog=bad_cat, workspace_root=ws, run_dir=tmp_path / "run_nh")


def test_build_catalog_dashboard_conftest_and_recipes_reject_symlinks(tmp_path: Path) -> None:
    from _compose.dashboard_service import run_pytest_target
    from _compose.landscape_kg import load_recipes_dir

    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    ext_file = outside / "secret.txt"
    ext_file.write_text("name: ext\ndescription: ext\ntools: []\n", encoding="utf-8")
    ext_py = outside / "conftest.py"
    ext_py.write_text("raise RuntimeError('EXTERNAL_CONFTEST_RAN')\n", encoding="utf-8")

    # 1. Nested symlinked dock.yaml rejected by build_catalog
    hdir = ws / "harness-demo"
    (hdir / "_tools" / "demo_core").mkdir(parents=True)
    (hdir / "_tools" / "demo_cli.py").write_text("print('{}')", encoding="utf-8")
    (hdir / "README.md").write_text("# Demo\n\n## Mission\ndemo\n", encoding="utf-8")
    try:
        (hdir / "dock.yaml").symlink_to(ext_file)
    except OSError:
        return
    with pytest.raises(ComposeFailure):
        build_catalog(ws)

    # 2. Symlinked conftest.py rejected by run_pytest_target
    tdir = ws / "tests"
    tdir.mkdir()
    (tdir / "test_ok.py").write_text("def test_pass(): assert True\n", encoding="utf-8")
    (tdir / "conftest.py").symlink_to(ext_py)
    with pytest.raises(ComposeFailure, match="symlinked pytest hook"):
        run_pytest_target(ws, "test_ok")

    # 3. Symlinked recipes/*.json skipped by load_recipes_dir
    rdir = ws / "recipes"
    rdir.mkdir()
    ext_rec = outside / "evil.json"
    ext_rec.write_text('{"schema":"compose_core.recipe/1","recipe_id":"evil","steps":[]}', encoding="utf-8")
    (rdir / "evil.json").symlink_to(ext_rec)
    assert load_recipes_dir(rdir) == {}


def test_refresh_then_audit_reaches_honest_fresh_e2e(tmp_path: Path) -> None:
    import json
    from _compose.recipe_registry import refresh_recipes

    # Linear 4-step slice recipe (same shape as spawned-harnesses portal_hub_data_kg_pipeline):
    # uses only harnesses & connections present in this 7-harness branch.
    # Note: multi-root DAGs like fleet_self_audit_mission trigger a pre-existing core bug in
    # pinned _compose/recipe_registry.py (topological ep_chain vs declaration-order recipe_chain).
    linear_recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "portal_hub_data_kg_pipeline",
        "description": "Branch-scoped linear E2E freshness check: Portal-Hub -> KG -> Ontology Spider.",
        "meta": {
            "tier": "canonical",
            "version": "1.0.0",
            "intent": "Branch-scoped linear E2E freshness check: Portal-Hub -> KG -> Ontology Spider.",
            "tags": ["knowledge", "ontology", "portal"],
            "owner": "compose-fleet",
            "last_verified_utc": None,
            "last_receipt_id": None,
            "supersedes": None,
        },
        "steps": [
            {
                "id": "portal_run",
                "harness": "harness-portal-hub",
                "args": ["run-pipeline", "conn:portal-hub-default-manifest-json", "--detail", "complete"],
                "stdout_port": "pipeline_report/1",
                "extract": {"kg_triples": {"path": "kg_triples", "port": "kg_triples/1"}},
            },
            {
                "id": "kg_fuse",
                "harness": "harness-knowledge-graph",
                "args": ["fuse", "${steps.portal_run.outputs.kg_triples}"],
                "inputs": {"portal_triples": {"from": "portal_run.kg_triples", "port": "kg_triples/1"}},
                "stdout_port": "envelope/1",
            },
            {
                "id": "kg_export",
                "harness": "harness-knowledge-graph",
                "args": ["export-triples", "${steps.kg_fuse.outputs.stdout}"],
                "inputs": {"fused_envelope": {"from": "kg_fuse.stdout", "port": "envelope/1"}},
                "stdout_port": "kg_triples/1",
            },
            {
                "id": "ont_shacl",
                "harness": "harness-ontology-spider",
                "args": ["filter-shacl", "${steps.kg_export.outputs.stdout}", "--strict"],
                "inputs": {"facts": {"from": "kg_export.stdout", "port": "kg_triples/1"}},
                "stdout_port": "envelope/1",
            },
        ],
    }

    rdir = tmp_path / "recipes"
    rdir.mkdir()
    (rdir / "portal_hub_data_kg_pipeline.json").write_text(json.dumps(linear_recipe), encoding="utf-8")
    mem_path = tmp_path / "snap_memory.json"

    ref = refresh_recipes(
        _ROOT,
        recipe_ids=["portal_hub_data_kg_pipeline"],
        write_meta=True,
        record_memory=True,
        recipes_dir=rdir,
        memory_path=mem_path,
    )
    assert ref["refreshed_count"] == 1
    assert ref["results"][0]["verified"] is True

    rep = audit_recipes(_ROOT, recipes_dir=rdir, memory_path=mem_path)
    rec = rep["recipes"][0]
    assert rec["freshness"] == "FRESH", f"Honest refresh->audit failed: {rec}"
    assert rec["freshness_basis"] == "backed_by_snap_memory_episode"


def test_portal_transport_refuses_prefix_bypass_cli(tmp_path: Path) -> None:
    import sys

    pt_path = (
        _ROOT
        / "harness-portal-hub"
        / ".agents"
        / "skills"
        / "agora-mcp-workbench-architect"
        / "scripts"
        / "portal_transports.py"
    )
    txt = pt_path.read_text(encoding="utf-8")
    assert "is_relative_to(recipient_dir)" in txt
    assert "startswith(str(recipient_dir))" not in txt
    assert sys.version_info >= (3, 10)


# --- #5: scrub_uri_credentials leak classes ---


def test_scrub_uri_credentials_redacts_all_four_classes_and_preserves_innocent() -> None:
    conn_mod = _load_module(
        "portal_core_connectors_c6",
        _ROOT / "harness-portal-hub" / "_tools" / "portal_core" / "connectors.py",
    ) if False else None
    del conn_mod
    import sys

    portal_tools = str(_ROOT / "harness-portal-hub" / "_tools")
    if portal_tools not in sys.path:
        sys.path.insert(0, portal_tools)
    from portal_core.connectors import scrub_uri_credentials

    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456"
    samples = [
        ("https://api.example.com/data?auth=secret123&page=2", "secret123", "page=2"),
        ("https://api.example.com/app#auth=fragSecret9&tab=main", "fragSecret9", "tab=main"),
        ("https://api.example.com/cb#access_token=tokFragXYZ&state=ok", "tokFragXYZ", "state=ok"),
        ("Authorization: Bearer abcDEF123_456-xyz", "abcDEF123_456-xyz", "Bearer [redacted_token]"),
        ('{"password":"mySuperSecretPassword","author":"alice"}', "mySuperSecretPassword", '"author":"alice"'),
        (f"token_val={jwt}", jwt, "token_val="),
        ("https://example.com/?author=alice&topic=security", None, "author=alice&topic=security"),
    ]
    for raw, leaked, kept in samples:
        scrubbed = scrub_uri_credentials(raw)
        if leaked is not None:
            assert leaked not in scrubbed, f"Leaked {leaked!r} in {scrubbed!r}"
        assert kept in scrubbed, f"Innocent value {kept!r} lost from {scrubbed!r}"


# --- #8: XML UTF-16 DOCTYPE test omitted here (harness-reverse-engineering and harness-osint dropped on this branch) ---


# --- #10: Receipt integrity_kind honest label & freshness requires valid checksum ---


def test_receipt_reports_unkeyed_checksum_and_freshness_rejects_bogus_receipt_id(tmp_path: Path) -> None:
    core = {
        "schema": "compose_core.receipt/1",
        "recipe_id": "demo",
        "catalog_sha256": "0" * 64,
        "recipe_sha256": "1" * 64,
        "step_count": 0,
        "edges": [],
        "steps": [],
    }
    receipt = {**core, "receipt_id": _receipt_checksum(core)}
    inspected = inspect_receipt(receipt, verify=True)
    assert inspected["integrity_kind"] == "unkeyed_sha256_checksum"

    # Tampered receipt fails checksum verification
    bad_receipt = {**receipt, "step_count": 1}
    with pytest.raises(ComposeFailure):
        inspect_receipt(bad_receipt, verify=True)

    # Bogus last_receipt_id must be STALE, never FRESH
    rdir = tmp_path / "recipes"
    rdir.mkdir()
    doc = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "fake_fresh",
        "description": "demo",
        "meta": {
            "tier": "experimental",
            "version": "1.0.0",
            "intent": "demo",
            "owner": "tester",
            "tags": ["demo"],
            "last_verified_utc": "2026-12-20T00:00:00Z",
            "last_receipt_id": "compb:not-a-real-sha256",
            "supersedes": None,
        },
        "steps": [{"id": "s1", "harness": "harness-portal-hub", "args": ["--help"]}],
    }
    cat = build_catalog(_ROOT)
    audit = audit_recipes(
        _ROOT,
        loaded_recipes={"fake_fresh": (rdir / "fake_fresh.json", doc)},
        recipes_dir=rdir,
        now_utc="2026-12-20T01:00:00Z",
    )
    assert cat["harnesses"]
    rec = audit["recipes"][0]
    assert rec["freshness"] == "STALE"
    assert rec["freshness_basis"] == "missing_or_invalid_receipt_checksum"

    # Invented valid-format compb:<64-hex> with future timestamp MUST NOT be FRESH
    invented_rid = "compb:" + ("f" * 64)
    forged_doc = {
        **doc,
        "recipe_id": "forged_fresh",
        "meta": {
            **doc["meta"],
            "last_verified_utc": "2099-01-01T00:00:00Z",
            "last_receipt_id": invented_rid,
        },
    }
    forged_audit = audit_recipes(
        _ROOT,
        loaded_recipes={"forged_fresh": (rdir / "forged_fresh.json", forged_doc)},
        recipes_dir=rdir,
        now_utc="2026-12-20T01:00:00Z",
    )
    forged_rec = forged_audit["recipes"][0]
    assert forged_rec["freshness"] == "STALE"
    assert forged_rec["freshness_basis"] == "unbacked_self_declared_receipt"

    # Backed episode with future observed_at_utc rejected; generic tag / case-variant / edited content all rejected
    from _compose.io_guard import recipe_content_sha256

    mem_path = tmp_path / "snap_memory.json"
    future_rid = "compb:" + ("e" * 64)
    future_doc = {**forged_doc, "recipe_id": "future_fresh", "meta": {**forged_doc["meta"], "last_receipt_id": future_rid}}
    future_sha = recipe_content_sha256(future_doc)
    mem_path.write_text(
        '{"schema":"compose_core.snap_memory/1","episodes":['
        f'{{"episode_id":"ep:fut","query":"q","harness_chain":["harness-portal-hub"],"ports_used":[],"tags":["refresh"],"outcome":"ok","receipt_id":"{future_rid}","recipe_id":"future_fresh","recipe_sha256":"{future_sha}","observed_at_utc":"2099-01-01T00:00:00Z"}}'
        ']}',
        encoding="utf-8",
    )
    future_audit = audit_recipes(
        _ROOT,
        loaded_recipes={"future_fresh": (rdir / "future_fresh.json", future_doc)},
        recipes_dir=rdir,
        memory_path=mem_path,
        now_utc="2026-12-20T01:00:00Z",
    )
    assert future_audit["recipes"][0]["freshness"] == "STALE"
    assert future_audit["recipes"][0]["freshness_basis"] == "future_timestamp_rejected"

    # Generic tag collision ('refresh'), case-variant id ('FUTURE_FRESH'), and edited args must ALL be STALE
    good_rid = "compb:" + ("a" * 64)
    good_doc = {**doc, "recipe_id": "exact_recipe", "meta": {**doc["meta"], "last_receipt_id": good_rid}}
    good_sha = recipe_content_sha256(good_doc)
    mem_path.write_text(
        '{"schema":"compose_core.snap_memory/1","episodes":['
        f'{{"episode_id":"ep:good","query":"studio:exact_recipe","harness_chain":["harness-portal-hub"],"ports_used":[],"tags":["refresh","studio"],"outcome":"ok","receipt_id":"{good_rid}","recipe_id":"exact_recipe","recipe_sha256":"{good_sha}","observed_at_utc":"2026-12-20T00:30:00Z"}}'
        ']}',
        encoding="utf-8",
    )
    # 1. Legit exact match -> FRESH
    ok_audit = audit_recipes(_ROOT, loaded_recipes={"exact_recipe": (rdir / "exact_recipe.json", good_doc)}, recipes_dir=rdir, memory_path=mem_path, now_utc="2026-12-20T01:00:00Z")
    assert ok_audit["recipes"][0]["freshness"] == "FRESH"
    # 2. Generic tag collision -> STALE
    tag_doc = {**good_doc, "recipe_id": "refresh"}
    tag_audit = audit_recipes(_ROOT, loaded_recipes={"refresh": (rdir / "refresh.json", tag_doc)}, recipes_dir=rdir, memory_path=mem_path, now_utc="2026-12-20T01:00:00Z")
    assert tag_audit["recipes"][0]["freshness"] == "STALE"
    assert tag_audit["recipes"][0]["freshness_basis"] == "receipt_recipe_mismatch"
    # 3. Case-variant id -> STALE
    case_doc = {**good_doc, "recipe_id": "EXACT_RECIPE"}
    case_audit = audit_recipes(_ROOT, loaded_recipes={"EXACT_RECIPE": (rdir / "EXACT_RECIPE.json", case_doc)}, recipes_dir=rdir, memory_path=mem_path, now_utc="2026-12-20T01:00:00Z")
    assert case_audit["recipes"][0]["freshness"] == "STALE"
    assert case_audit["recipes"][0]["freshness_basis"] == "receipt_recipe_mismatch"
    # 4. Edited args with same recipe_id + harness set -> STALE (sha256 mismatch)
    edited_doc = {**good_doc, "steps": [{"id": "s1", "harness": "harness-portal-hub", "args": ["--version"]}]}
    edited_audit = audit_recipes(_ROOT, loaded_recipes={"exact_recipe": (rdir / "exact_recipe.json", edited_doc)}, recipes_dir=rdir, memory_path=mem_path, now_utc="2026-12-20T01:00:00Z")
    assert edited_audit["recipes"][0]["freshness"] == "STALE"
    assert edited_audit["recipes"][0]["freshness_basis"] == "recipe_content_sha256_mismatch"

    # Copying another recipe's real recent receipt MUST NOT yield FRESH
    other_rid = "compb:" + ("d" * 64)
    mem_path.write_text(
        '{"schema":"compose_core.snap_memory/1","episodes":['
        f'{{"episode_id":"ep:other","query":"studio:other_recipe","harness_chain":["harness-knowledge-graph"],"ports_used":[],"tags":["other_recipe"],"outcome":"ok","receipt_id":"{other_rid}","observed_at_utc":"2026-12-20T00:30:00Z"}}'
        ']}',
        encoding="utf-8",
    )
    copied_doc = {
        **doc,
        "recipe_id": "copied_receipt_recipe",
        "meta": {**doc["meta"], "last_verified_utc": "2026-12-20T00:30:00Z", "last_receipt_id": other_rid},
    }
    copied_audit = audit_recipes(
        _ROOT,
        loaded_recipes={"copied_receipt_recipe": (rdir / "copied_receipt_recipe.json", copied_doc)},
        recipes_dir=rdir,
        memory_path=mem_path,
        now_utc="2026-12-20T01:00:00Z",
    )
    assert copied_audit["recipes"][0]["freshness"] == "STALE"
    assert copied_audit["recipes"][0]["freshness_basis"] == "receipt_recipe_mismatch"


# --- #11: promote_episode recipe_id traversal refused ---


@pytest.mark.parametrize("bad_rid", ["../escape", "..\\escape", "a/b", "bad rid", ""])
def test_promote_episode_refuses_traversal_recipe_id(tmp_path: Path, bad_rid: str) -> None:
    rdir = tmp_path / "recipes"
    rdir.mkdir()
    mem = tmp_path / "snap_memory.json"
    mem.write_text(
        '{"schema":"compose_core.snap_memory/1","episodes":[{"episode_id":"ep:demo","harness_chain":["harness-portal-hub"],"query":"demo","outcome":"ok","tags":["demo"]}]}',
        encoding="utf-8",
    )
    with patch("_compose.recipe_registry.synthesize_recipe", return_value=None):
        with pytest.raises(ComposeFailure) as exc_info:
            promote_episode(
                _ROOT,
                "ep:demo",
                recipe_id=bad_rid,
                memory_path=mem,
                recipes_dir=rdir,
            )
    assert exc_info.value.failure_kind == "access"


# --- #15: LICENSE present on spawned-harnesses ---


def test_license_exists_on_spawned() -> None:
    lic = _ROOT / "LICENSE"
    assert lic.is_file()
    assert "MIT License" in lic.read_text(encoding="utf-8")
