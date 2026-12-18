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
    assert checked == 28


def test_six_bundle_verifiers_reject_outer_and_inner_tampering(tmp_path: Path) -> None:
    import subprocess

    cat = build_catalog(REPO_ROOT)
    cli_by_h = {h["harness"]: h["cli"] for h in cat["harnesses"]}
    specs = [
        ("harness-interface-studio", "fixtures/default_manifest.json"),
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
