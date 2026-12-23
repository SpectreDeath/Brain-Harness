"""Negative tests for all compose gates, receipts, bundles, and Portal-Hub 7-verb connections."""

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
PORTAL_TOOLS = REPO_ROOT / "harness-portal-hub" / "_tools"
if str(PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(PORTAL_TOOLS))

from _compose import compose_cli  # noqa: E402
from _compose.catalog import build_catalog  # noqa: E402
from _compose.dag_runner import inspect_receipt  # noqa: E402
from _compose.fts_catalog import build_fts_catalog, verify_fts_catalog_parity  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402
from portal_core.connections import (  # noqa: E402
    adapt_connection,
    bind_connection,
    bind_root,
    connections_health,
    discover_connections,
    probe_connection,
    serve_connection,
    verify_connection,
)
from portal_core.io_guard import TargetFailure  # noqa: E402


def test_microkernel_check_empty_workspace_fails_closed(tmp_path: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(compose_cli.cli, ["microkernel-check", "--workspace", str(tmp_path)])
    assert res.exit_code != 0


def test_fts_parity_and_receipt_tamper_fail_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.sqlite"
    build_fts_catalog(REPO_ROOT, db_path=db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute("DELETE FROM harnesses WHERE harness = 'harness-osint'")
    finally:
        conn.close()
    with pytest.raises(ComposeFailure):
        verify_fts_catalog_parity(REPO_ROOT, db_path=db_path)

    fake_receipt = {
        "schema": "compose_core.receipt/1",
        "recipe_id": "tampered",
        "catalog_sha256": "0" * 64,
        "created_at_utc": "2026-12-18T00:00:00Z",
        "step_count": 0,
        "edges": [],
        "steps": [],
        "receipt_id": "compb:" + ("0" * 64),
    }
    with pytest.raises(ComposeFailure) as exc:
        inspect_receipt(fake_receipt, verify=True)
    assert exc.value.failure_kind == "integrity"


def test_portal_7_verbs_roundtrip_and_negative_gates(tmp_path: Path) -> None:
    sample_json = tmp_path / "data" / "items.json"
    sample_json.parent.mkdir(parents=True)
    sample_json.write_text(json.dumps({"records": [{"id": 1, "name": "alpha"}]}), encoding="utf-8")

    probed = probe_connection(tmp_path, "data/items.json")
    assert probed["kind"] == "json"

    disc = discover_connections(tmp_path, scan_dir="data")
    assert disc["discovered_count"] == 1

    bound = bind_connection(tmp_path, name="sample-items", target_path="data/items.json")
    assert bound["connection"]["ref"] == "conn:sample-items"

    ver = verify_connection(tmp_path, "conn:sample-items")
    assert ver["verified"] is True

    adapted = adapt_connection(tmp_path, "conn:sample-items", output_port="records/1")
    assert adapted["record_count"] == 1

    served = serve_connection(tmp_path, "conn:sample-items")
    assert served["row_count"] == 1

    hlth = connections_health(tmp_path)
    assert hlth["healthy"] is True

    # Tamper bound file -> verify_connection and connections_health must fail closed
    sample_json.write_text(json.dumps({"records": [{"id": 2, "name": "tampered"}]}), encoding="utf-8")
    with pytest.raises(TargetFailure) as exc:
        verify_connection(tmp_path, "conn:sample-items")
    assert exc.value.failure_kind == "integrity"
    assert connections_health(tmp_path)["healthy"] is False

    # Path escape outside workspace -> TargetFailure("access")
    with pytest.raises(TargetFailure) as exc2:
        probe_connection(tmp_path, "../outside.json")
    assert exc2.value.failure_kind == "access"


def test_all_28_pipelines_reject_empty_manifest(tmp_path: Path) -> None:
    import subprocess

    empty_manifest = tmp_path / "empty_manifest.json"
    empty_manifest.write_text("{}", encoding="utf-8")
    cat = build_catalog(REPO_ROOT)
    checked = 0
    for entry in cat["harnesses"]:
        hname = entry["harness"]
        cli_rel = entry.get("cli")
        if not cli_rel:
            continue
        subcmd = "run-case" if hname == "harness-osint" else ("triage" if hname == "harness-reverse-engineering" else "run-pipeline")
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / hname / cli_rel), subcmd, str(empty_manifest)],
            cwd=str(REPO_ROOT / hname),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        checked += 1
        assert proc.returncode != 0, f"{hname} accepted empty manifest {{}}"
    assert checked == 29


def test_six_bundle_verifiers_reject_outer_and_inner_tampering(tmp_path: Path) -> None:
    import subprocess

    cat = build_catalog(REPO_ROOT)
    cli_by_h = {h["harness"]: h["cli"] for h in cat["harnesses"]}
    specs = [
        ("harness-interface-studio", "fixtures/default_manifest.json"),
        ("harness-ui-ux", "fixtures/default_manifest.json"),
        ("harness-ml-ops", "fixtures/default_manifest.json"),
        ("harness-portal-hub", "fixtures/default_manifest.json"),
        ("harness-data-viz", "fixtures/default_manifest.json"),
        ("harness-electronics-lab", "fixtures/elec_manifest.json"),
        ("harness-stylometry-forensics", "fixtures/stylo_manifest.json"),
    ]
    for hname, manifest_rel in specs:
        hdir = REPO_ROOT / hname
        cli_path = hdir / cli_by_h[hname]
        run_proc = subprocess.run(
            [sys.executable, str(cli_path), "run-pipeline", manifest_rel, "--detail", "complete"],
            cwd=str(hdir),
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        bundle = json.loads(run_proc.stdout)["bundle"]

        ok_file = tmp_path / f"{hname}_ok.json"
        ok_file.write_text(json.dumps(bundle), encoding="utf-8")
        ok_proc = subprocess.run(
            [sys.executable, str(cli_path), "inspect-bundle", str(ok_file)],
            cwd=str(hdir),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert ok_proc.returncode == 0, f"{hname} inspect-bundle failed: {ok_proc.stderr}"

        tampered_outer = dict(bundle, bundle_id=bundle["bundle_id"][:-4] + "0000")
        outer_file = tmp_path / f"{hname}_tamper_outer.json"
        outer_file.write_text(json.dumps(tampered_outer), encoding="utf-8")
        outer_proc = subprocess.run(
            [sys.executable, str(cli_path), "inspect-bundle", str(outer_file)],
            cwd=str(hdir),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert outer_proc.returncode != 0, f"{hname} accepted tampered outer bundle_id"

        tampered_inner = json.loads(json.dumps(bundle))
        tampered_inner["envelopes"][0]["evidence_id"] = "ev:" + ("0" * 64)
        inner_file = tmp_path / f"{hname}_tamper_inner.json"
        inner_file.write_text(json.dumps(tampered_inner), encoding="utf-8")
        inner_proc = subprocess.run(
            [sys.executable, str(cli_path), "inspect-bundle", str(inner_file)],
            cwd=str(hdir),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert inner_proc.returncode != 0, f"{hname} accepted tampered inner evidence_id"


def test_governor_sandbox_and_dashboard_csrf_hardening(tmp_path: Path) -> None:
    import threading
    import urllib.error
    import urllib.request

    gov_tools = str(REPO_ROOT / "harness-runtime-governor" / "_tools")
    if gov_tools not in sys.path:
        sys.path.insert(0, gov_tools)
    from gov_core.permission_sandbox import evaluate_4tier_permissions  # noqa: E402

    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = ws / "escape_link.txt"
    symlink_created = False
    try:
        link.symlink_to(outside)
        symlink_created = True
    except OSError:
        symlink_created = False

    reqs = [
        {"tool": "t_win", "tier": "WORKSPACE_WRITE", "path": r"C:\Windows\System32\cmd.exe"},
        {"tool": "t_unc", "tier": "WORKSPACE_WRITE", "path": r"\\server\share\secret.txt"},
        {"tool": "t_rel", "tier": "WORKSPACE_WRITE", "path": "../../etc/passwd"},
        {"tool": "t_pref", "tier": "WORKSPACE_WRITE", "path": "/workspace2/secret"},
    ]
    if symlink_created:
        reqs.append({"tool": "t_sym", "tier": "WORKSPACE_WRITE", "path": "escape_link.txt"})

    perm_env = evaluate_4tier_permissions(reqs, workspace_root=str(ws))
    decisions = {d["tool"]: d for d in perm_env["facets"]["permission_sandbox"]["data"]["decisions"]}
    assert all(not d["allowed"] for d in decisions.values()), decisions

    # Electronics & OSInt dashboards reject cross-origin 403 and non-JSON Content-Type 415
    elec_tools = str(REPO_ROOT / "harness-electronics-lab" / "_tools")
    osint_tools = str(REPO_ROOT / "harness-osint" / "_tools")
    for p in (elec_tools, osint_tools):
        if p not in sys.path:
            sys.path.insert(0, p)
    from elec_core.dashboard import create_dashboard_server  # noqa: E402
    from osint_core.case_dashboard import create_case_dashboard_server  # noqa: E402

    elec_srv = create_dashboard_server(REPO_ROOT / "harness-electronics-lab", host="127.0.0.1", port=0)
    osint_srv = create_case_dashboard_server(REPO_ROOT / "harness-osint", cases_dir=tmp_path / "cases", allow_in_repo=False, host="127.0.0.1", port=0)
    for srv, route, body in (
        (elec_srv, "/api/pipeline", b"{}"),
        (osint_srv, "/api/sources", b"{}"),
    ):
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            req_csrf = urllib.request.Request(
                f"http://127.0.0.1:{port}{route}",
                data=body,
                headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as exc_403:
                urllib.request.urlopen(req_csrf, timeout=5)
            assert exc_403.value.code == 403

            req_ct = urllib.request.Request(
                f"http://127.0.0.1:{port}{route}",
                data=b"x=1",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as exc_415:
                urllib.request.urlopen(req_ct, timeout=5)
            assert exc_415.value.code == 415
        finally:
            srv.shutdown()
            srv.server_close()


def test_hub_external_root_directory_content_and_zero_copy_receipt(tmp_path: Path) -> None:
    from _compose.dag_runner import run_recipe

    ws = tmp_path / "ws"
    ws.mkdir()
    ext_root = tmp_path / "external_vault"
    ext_root.mkdir()
    case_dir = ext_root / "case_alpha"
    case_dir.mkdir()
    note_file = case_dir / "capture_note.txt"
    note_file.write_text("domain maritime-relay.example.org\nip 198.51.100.42\n", encoding="utf-8")

    # Undeclared external root fails closed
    with pytest.raises(TargetFailure) as exc_undecl:
        probe_connection(ws, str(case_dir))
    assert exc_undecl.value.failure_kind == "access"

    # Declare external root + bind directory -> adapt returns real content + sha256
    bind_root(ws, root_id="vault", root_path=ext_root, read_only=True)
    bound_dir = bind_connection(ws, name="ext-case-alpha", target_path="case_alpha", root_id="vault")
    assert bound_dir["connection"]["kind"] == "directory"
    assert bound_dir["connection"]["root_id"] == "vault"

    adapted = adapt_connection(ws, "conn:ext-case-alpha", output_port="records/1")
    assert adapted["record_count"] == 1
    assert adapted["records"][0]["root"] == "vault"
    assert "maritime-relay.example.org" in adapted["records"][0]["content"]
    hash_before = adapted["records"][0]["sha256"]

    # Recipe consumes conn:ext-case-alpha in place via real OSINT CLI & records root + file hash
    recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "ext_inplace_test",
        "steps": [
            {
                "id": "osint_ext",
                "harness": "harness-osint",
                "args": ["run-case", "conn:ext-case-alpha", "--case-id", "EXT-CASE-1", "--detail", "full"],
                "stdout_port": "json/any",
            }
        ],
    }
    r1 = run_recipe(recipe, workspace_root=REPO_ROOT, connections_path=ws / "connections.json", run_dir=tmp_path / "run1")
    assert r1["roots_used"] == ["vault"]
    assert r1["connections_used"] == ["conn:ext-case-alpha"]
    h1 = r1["steps"][0]["connections_used"][0]["file_hashes"]["capture_note.txt"]
    assert h1 == hash_before

    # Edit external source in place -> fails integrity check until re-bound; re-binding updates receipt hash
    note_file.write_text("domain updated-relay.example.org\nip 198.51.100.43\n", encoding="utf-8")
    from _compose.io_guard import ComposeFailure
    with pytest.raises(ComposeFailure) as exc_tamper:
        run_recipe(recipe, workspace_root=REPO_ROOT, connections_path=ws / "connections.json", run_dir=tmp_path / "run_tamper")
    assert exc_tamper.value.failure_kind == "integrity"
    bind_connection(ws, name="ext-case-alpha", target_path="case_alpha", root_id="vault")
    r2 = run_recipe(recipe, workspace_root=REPO_ROOT, connections_path=ws / "connections.json", run_dir=tmp_path / "run2")
    h2 = r2["steps"][0]["connections_used"][0]["file_hashes"]["capture_note.txt"]
    assert h2 != h1


def test_hub_root_bounds_max_files_and_max_bytes_enforced(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    ext = tmp_path / "bounded_root"
    ext.mkdir()
    (ext / "a.txt").write_text("alpha", encoding="utf-8")
    (ext / "b.txt").write_text("bravo", encoding="utf-8")

    bind_root(ws, root_id="tiny_files", root_path=ext, max_files=1, max_bytes=1024)
    bind_connection(ws, name="tiny-dir", target_path=".", root_id="tiny_files")
    ad = adapt_connection(ws, "conn:tiny-dir", output_port="records/1", limit=10)
    assert ad["record_count"] == 1
    assert ad["root_bounds"]["truncated"] is True

    big = ext / "big.txt"
    big.write_text("x" * 200, encoding="utf-8")
    bind_root(ws, root_id="tiny_bytes", root_path=ext, max_files=10, max_bytes=50)
    bind_connection(ws, name="big-file", target_path="big.txt", root_id="tiny_bytes")
    with pytest.raises(TargetFailure) as exc_bytes:
        adapt_connection(ws, "conn:big-file", output_port="records/1")
    assert exc_bytes.value.failure_kind == "selection"


def test_audit_docs_rejects_invented_port_and_cli_command(tmp_path: Path) -> None:
    import shutil
    import subprocess

    src_h = REPO_ROOT / "harness-knowledge-graph"
    dst_h = tmp_path / "fake-harness"
    shutil.copytree(src_h, dst_h, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))

    # Overclaim an invented port in provides_ports
    card_path = dst_h / "CARD.md"
    orig_card = card_path.read_text(encoding="utf-8")
    card_path.write_text(
        orig_card.replace('provides_ports: ["pipeline_report/1",', 'provides_ports: ["sarif/2.1.0", "pipeline_report/1",'),
        encoding="utf-8",
    )
    p1 = subprocess.run([sys.executable, str(dst_h / "_tools" / "audit_docs.py")], capture_output=True, text=True)
    assert p1.returncode != 0
    assert "undeclared port" in p1.stderr

    # Overclaim an invented CLI subcommand in Agent CLI table
    card_path.write_text(
        orig_card.replace("| `ingest-triples` |", "| `totally-fake-cmd` |"),
        encoding="utf-8",
    )
    p2 = subprocess.run([sys.executable, str(dst_h / "_tools" / "audit_docs.py")], capture_output=True, text=True)
    assert p2.returncode != 0
    assert "unknown command" in p2.stderr

    # Omit a real CLI subcommand from Agent CLI table -> fails completeness check
    lines = [ln for ln in orig_card.splitlines() if not ln.strip().startswith("| `ingest-triples` |")]
    card_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    p3 = subprocess.run([sys.executable, str(dst_h / "_tools" / "audit_docs.py")], capture_output=True, text=True)
    assert p3.returncode != 0
    assert "omits CLI command" in p3.stderr

    # Rename a documented command in docs/CLI_REFERENCE.md -> fails bidirectional CLI_REFERENCE check
    card_path.write_text(orig_card, encoding="utf-8")
    cr_path = dst_h / "docs" / "CLI_REFERENCE.md"
    orig_cr = cr_path.read_text(encoding="utf-8")
    mutated_cr = orig_cr.replace("`ingest-triples ", "`renamed-bogus-cmd ")
    assert mutated_cr != orig_cr
    cr_path.write_text(mutated_cr, encoding="utf-8")
    p4 = subprocess.run([sys.executable, str(dst_h / "_tools" / "audit_docs.py")], capture_output=True, text=True)
    assert p4.returncode != 0
    assert "CLI_REFERENCE.md" in p4.stderr

    # Unknown script section in multi-script CLI_REFERENCE.md -> MUST fail
    cr_path.write_text(orig_cr + "\n## 9. Fake (`nonexistent_cli.py`)\n\n| Command | Purpose |\n|---|---|\n| `bogus` | nope |\n", encoding="utf-8")
    p5 = subprocess.run([sys.executable, str(dst_h / "_tools" / "audit_docs.py")], capture_output=True, text=True)
    assert p5.returncode != 0
    assert "unknown script" in p5.stderr

    # Dynamic command registration -> MUST report unchecked:dynamic_registration, never silent checked
    cr_path.write_text(orig_cr, encoding="utf-8")
    cli_path = dst_h / ".agents" / "skills" / "knowledge-graph-pipeline" / "scripts" / "kg_cli.py"
    cli_path.write_text(cli_path.read_text(encoding="utf-8") + "\n# dynamic\ncli.add_command(object())\n", encoding="utf-8")
    p6 = subprocess.run([sys.executable, str(dst_h / "_tools" / "audit_docs.py")], capture_output=True, text=True)
    assert p6.returncode == 0
    assert "unchecked:dynamic_registration" in p6.stdout


def test_mind_artifact_miner_empty_dir_no_fake_candidate(tmp_path: Path) -> None:
    mind_tools = str(REPO_ROOT / "harness-mind-artifact-miner" / "_tools")
    if mind_tools not in sys.path:
        sys.path.insert(0, mind_tools)
    from mind_core.conversations_miner import mine_conversations_store  # noqa: E402

    empty = tmp_path / "empty_convs"
    empty.mkdir()
    report = mine_conversations_store(empty)
    ev = report["eval_report"]
    assert ev["measured"] is False
    assert ev["candidates"] == []
