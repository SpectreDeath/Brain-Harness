"""Tests for pure-stdlib iface_core and CLI pipeline entrypoints."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from iface_core import (  # noqa: E402
    TargetFailure,
    audit_gradio_blocks,
    audit_streaming_endpoint,
    audit_ui_primitive,
    compile_hyperframes_timeline,
    route_desktop_ax_tree,
    run_pipeline,
    verify_bundle,
)


def test_iface_core_has_zero_forbidden_imports() -> None:
    forbidden = ("harness", "gradio", "fastapi", "uvicorn", "playwright", "yaml", "requests")
    for py_file in (TOOLS_DIR / "iface_core").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden, f"{py_file.name} imports forbidden module {root}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden, f"{py_file.name} imports from forbidden module {root}"


def test_end_to_end_pipeline_and_tamper_detection() -> None:
    report = run_pipeline(HARNESS_ROOT / "fixtures" / "default_manifest.json")
    assert report["schema"] == "iface_core.pipeline_report/1"
    assert report["envelope_count"] == 5
    assert report["bundle_id"].startswith("ifaceb:")
    assert verify_bundle(report["bundle"])["valid"] is True
    assert report["kg_triples"]["schema"] == "iface_core.kg_triples/1"
    assert report["kg_triples"]["triple_count"] >= 10

    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["envelopes"][0]["facets"]["ui_primitive"]["data"]["name"] = "tampered-component"
    with pytest.raises(TargetFailure) as exc:
        verify_bundle(tampered)
    assert exc.value.failure_kind == "integrity"


def test_domain_evaluators_contracts_and_guards() -> None:
    bad_prim = audit_ui_primitive({
        "name": "BadName",
        "controlled": ["open"],
        "default_keys": ["defaultOpen"],
        "live": ["open"],
        "ssr_source": "const x = window.innerWidth;",
    })["facets"]["ui_primitive"]["data"]
    assert bad_prim["valid"] is False
    assert len(bad_prim["violations"]) >= 4

    cyc_gradio = audit_gradio_blocks({
        "app_name": "cyclic-app",
        "shared_mutable_globals": ["GLOBAL_CACHE"],
        "events": [["a", "b"], ["b", "a"]],
    })["facets"]["gradio_audit"]["data"]
    assert cyc_gradio["dag_acyclic"] is False and cyc_gradio["valid"] is False

    bad_stream = audit_streaming_endpoint({
        "cors_origins": ["*"],
        "allow_credentials": True,
        "exposes_api_key_in_client": True,
    })["facets"]["streaming_guard"]["data"]
    assert bad_stream["valid"] is False and bad_stream["server_key_isolated"] is False

    tl = compile_hyperframes_timeline(
        json.loads((HARNESS_ROOT / "fixtures" / "timeline_sample.json").read_text(encoding="utf-8"))
    )["facets"]["hyperframes_timeline"]["data"]
    assert tl["valid"] is True and tl["total_frames"] == 285

    ax = route_desktop_ax_tree(
        json.loads((HARNESS_ROOT / "fixtures" / "desktop_ax_sample.json").read_text(encoding="utf-8"))
    )["facets"]["desktop_ax"]["data"]
    assert ax["allocated_ref_count"] == 2 and ax["redacted_secret_nodes"] == 1


def test_iface_cli_subcommands_and_error_exit() -> None:
    cli = HARNESS_ROOT / ".agents" / "skills" / "ui-behavior-primitive-architect" / "scripts" / "iface_cli.py"
    p_run = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", "fixtures/default_manifest.json", "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_run.returncode == 0, p_run.stderr
    assert json.loads(p_run.stdout)["bundle_id"].startswith("ifaceb:")

    p_bad = subprocess.run(
        [sys.executable, str(cli), "audit-primitive", "fixtures/missing.json"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_bad.returncode == 2
