"""Tests for pure-stdlib portal_core.api_discovery typed API surface discovery & negative matrix."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_SCRIPT = HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts" / "portal_cli.py"
FIXTURES_DIR = HARNESS_ROOT / "fixtures"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from portal_core import (
    API_SURFACE_REPORT_SCHEMA,
    API_SURFACE_SCHEMA,
    TargetFailure,
    compute_surface_seal,
    discover_api_surface,
    export_kg_triples,
    run_api_surface_manifest,
    verify_bundle,
)


def _minimal_openapi(*, paths: dict | None = None, security: list | None = None, bounds: dict | None = None) -> dict:
    spec: dict = {
        "openapi": "3.1.0",
        "info": {"title": "Generic API", "version": "1.0.0"},
        "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
        "paths": paths
        if paths is not None
        else {
            "/items": {
                "get": {
                    "operationId": "getItems",
                    "parameters": [
                        {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1, "maximum": 50}}
                    ],
                }
            }
        },
    }
    if security is not None:
        spec["security"] = security
    if bounds is not None:
        spec["x-bounds"] = bounds
    return spec


def _sealed_manifest(spec: dict) -> dict:
    m = copy.deepcopy(spec)
    m["surface_seal"] = compute_surface_seal(m)
    return m


def test_fixture_discovery_bundle_and_kg_export() -> None:
    report = run_api_surface_manifest(FIXTURES_DIR / "api_surface_manifest.json")
    assert report["schema"] == API_SURFACE_REPORT_SCHEMA
    assert report["seal_verified"] is True
    assert report["data_only"] is True
    assert report["executable"] is False
    assert report["live_network"] is False
    assert report["endpoint_count"] == 5
    assert report["mutating_count"] == 4
    assert report["undeclared_endpoint_count"] == 1
    assert report["undeclared_mutating_count"] == 1
    assert report["coverage_status"] == "unknown"
    assert report["surface_complete"] is False
    assert report["absence_claimable"] is False
    assert report["flagged_inert_patterns"]

    assert verify_bundle(report["bundle"])["valid"] is True
    kg = export_kg_triples(report["bundle"])
    preds = {t["predicate"] for t in kg["triples"]}
    assert {
        "has_api_surface",
        "has_surface_seal",
        "exposes_endpoint",
        "has_http_method",
        "has_mutating_flag",
        "has_safety_status",
        "has_auth_status",
        "has_bounds_status",
        "has_undeclared_endpoint",
    } <= preds


def test_fully_declared_readonly_endpoint_is_complete_and_bounded() -> None:
    oa = _minimal_openapi(
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000},
    )
    manifest = _sealed_manifest({"surface_id": "surf-ok", "openapi_specs": [oa]})
    env = discover_api_surface(manifest)
    data = env["facets"]["api_surface"]["data"]
    assert data["schema"] == API_SURFACE_SCHEMA
    assert data["seal_verified"] is True
    assert data["surface_complete"] is True
    assert data["absence_claimable"] is True
    assert data["coverage_status"] == "complete"
    ep = data["endpoints"][0]
    assert ep["mutating"] is False
    assert ep["safety_status"] == "read_only_bounded"
    assert ep["auth"]["status"] == "declared"
    assert ep["bounds"]["status"] == "complete"


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_mutating_methods_flagged(method: str) -> None:
    oa = _minimal_openapi(
        paths={"/items": {method: {"operationId": f"{method}Items"}}},
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 4096, "rate_limit": 10, "timeout_ms": 2000},
    )
    manifest = _sealed_manifest({"surface_id": f"surf-{method}", "openapi_specs": [oa]})
    ep = discover_api_surface(manifest)["facets"]["api_surface"]["data"]["endpoints"][0]
    assert ep["mutating"] is True
    assert ep["safety_status"] == "mutating"


def test_unknown_and_missing_fields_never_assumed_safe() -> None:
    # Missing security, missing bounds, unknown HTTP method, missing param type/required.
    oa = {
        "openapi": "3.1.0",
        "paths": {
            "/probe": {
                "get": {
                    "operationId": "probeGet",
                    "parameters": [{"name": "q", "in": "query"}],
                },
                "customverb": {
                    "operationId": "probeCustom",
                },
            }
        },
    }
    manifest = _sealed_manifest({"surface_id": "surf-unk", "openapi_specs": [oa]})
    data = discover_api_surface(manifest)["facets"]["api_surface"]["data"]
    assert data["surface_complete"] is False
    assert data["absence_claimable"] is False
    by_method = {e["method"]: e for e in data["endpoints"]}
    assert by_method["GET"]["auth"]["status"] == "unknown"
    assert by_method["GET"]["bounds"]["status"] == "unknown"
    assert by_method["GET"]["safety_status"] == "unknown"
    assert by_method["GET"]["params"][0]["data_type"] == "unknown"
    assert by_method["GET"]["params"][0]["required"] is None
    assert by_method["CUSTOMVERB"]["mutating"] is None
    assert by_method["CUSTOMVERB"]["safety_status"] == "unknown"

    # HTML form missing method & action -> explicitly unknown, never defaulted to GET / "/".
    html = '<form><input type="text" name="note" /><script>alert(1)</script></form>'
    m_html = _sealed_manifest({"surface_id": "surf-html", "html_forms": [html]})
    hd = discover_api_surface(m_html)["facets"]["api_surface"]["data"]
    hep = hd["endpoints"][0]
    assert hep["method"] == "UNKNOWN"
    assert hep["mutating"] is None
    assert hep["path"] is None
    assert hep["auth"]["status"] == "unknown"
    assert hep["bounds"]["status"] == "unknown"
    assert hep["safety_status"] == "unknown"
    assert hd["absence_claimable"] is False
    assert hd["flagged_inert_patterns"]


# --- Negative-test matrix ---


@pytest.mark.parametrize(
    "bad_manifest",
    [
        {},
        {"surface_id": "empty-sources"},
        {"surface_id": "empty-lists", "openapi_files": [], "html_files": [], "openapi_specs": [], "html_forms": []},
        {"surface_id": "empty-oa", "openapi_specs": [{}]},
        {"surface_id": "missing-paths", "openapi_specs": [{"openapi": "3.1.0"}]},
        {"surface_id": "empty-paths", "openapi_specs": [{"openapi": "3.1.0", "paths": {}}]},
        {"surface_id": "empty-html", "html_forms": [""]},
        {"surface_id": "no-form-html", "html_forms": ["<html><body><p>no form</p></body></html>"]},
    ],
)
def test_matrix_missing_or_empty_spec_rejected(bad_manifest: dict) -> None:
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface(bad_manifest)
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize("bad_bool", ["true", "false", "yes", "no", 0, 1])
def test_matrix_string_bool_flags_rejected(bad_bool: object) -> None:
    oa = _minimal_openapi()
    with pytest.raises(TargetFailure) as exc1:
        discover_api_surface({"surface_id": "s1", "require_surface_seal": bad_bool, "openapi_specs": [oa]})
    assert exc1.value.failure_kind == "malformed"

    with pytest.raises(TargetFailure) as exc2:
        discover_api_surface({"surface_id": "s2", "fail_on_undeclared_mutating": bad_bool, "openapi_specs": [oa]})
    assert exc2.value.failure_kind == "malformed"

    oa_param = _minimal_openapi(paths={"/items": {"get": {"parameters": [{"name": "x", "in": "query", "required": bad_bool}]}}})
    with pytest.raises(TargetFailure) as exc3:
        discover_api_surface({"surface_id": "s3", "openapi_specs": [oa_param]})
    assert exc3.value.failure_kind == "malformed"

    oa_dep = _minimal_openapi(paths={"/items": {"get": {"deprecated": bad_bool}}})
    with pytest.raises(TargetFailure) as exc4:
        discover_api_surface({"surface_id": "s4", "openapi_specs": [oa_dep]})
    assert exc4.value.failure_kind == "malformed"

    html = f'<form action="/x" method="post"><input name="a" required="{bad_bool}" /></form>'
    with pytest.raises(TargetFailure) as exc5:
        discover_api_surface({"surface_id": "s5", "html_forms": [html]})
    assert exc5.value.failure_kind == "malformed"


def test_matrix_duplicate_endpoints_rejected() -> None:
    dup_specs = [
        # Trailing-slash duplicate
        {"openapi_specs": [_minimal_openapi(paths={"/items": {"get": {}}, "/items/": {"get": {}}})]},
        # Case-variant method duplicate
        {"openapi_specs": [_minimal_openapi(paths={"/items": {"get": {}, "GET": {}}})]},
        # Parameter alias duplicate
        {"openapi_specs": [_minimal_openapi(paths={"/items/{id}": {"get": {}}, "/items/{itemId}": {"get": {}}})]},
        # Cross-spec duplicate (OpenAPI + OpenAPI)
        {"openapi_specs": [_minimal_openapi(paths={"/items": {"get": {}}}), _minimal_openapi(paths={"/items": {"get": {}}})]},
        # Cross-source duplicate (OpenAPI + HTML form)
        {
            "openapi_specs": [_minimal_openapi(paths={"/submit": {"post": {}}})],
            "html_forms": ['<form action="/submit" method="post"><input name="x" /></form>'],
        },
    ]
    for idx, body in enumerate(dup_specs):
        with pytest.raises(TargetFailure) as exc:
            discover_api_surface({"surface_id": f"dup-{idx}", **body})
        assert exc.value.failure_kind == "conflict", body


@pytest.mark.parametrize(
    "bad_path",
    [
        "/api/../secret",
        "/api/%2e%2e/secret",
        "/api/%252e%252e/secret",
        "/api\\secret",
        "/api/\x00secret",
        "relative/no-leading-slash",
    ],
)
def test_matrix_endpoint_path_traversal_rejected(bad_path: str) -> None:
    oa = _minimal_openapi(paths={bad_path: {"get": {}}})
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface({"surface_id": "trav", "openapi_specs": [oa]})
    assert exc.value.failure_kind in {"access", "malformed"}


def test_matrix_html_and_manifest_path_traversal_rejected(tmp_path: Path) -> None:
    for bad_action in ["../evil", "javascript:alert(1)", "data:text/html,hi", "https://example.invalid/../../admin"]:
        html = f'<form action="{bad_action}" method="post"><input name="a" /></form>'
        with pytest.raises(TargetFailure) as exc:
            discover_api_surface({"surface_id": "html-trav", "html_forms": [html]})
        assert exc.value.failure_kind == "access", bad_action

    for bad_file in ["../escape.json", "/etc/passwd", "C:\\tmp\\x.json"]:  # hygiene: allow-synthetic-path
        with pytest.raises(TargetFailure) as exc2:
            discover_api_surface({"surface_id": "file-trav", "openapi_files": [bad_file]}, base_dir=tmp_path)
        assert exc2.value.failure_kind == "access", bad_file


def test_matrix_forged_and_missing_seal_rejected(tmp_path: Path) -> None:
    oa = _minimal_openapi(security=[{"bearerAuth": []}], bounds={"max_bytes": 100, "rate_limit": 10, "timeout_ms": 1000})
    manifest = _sealed_manifest({"surface_id": "surf-seal", "openapi_specs": [oa]})

    # Missing seal
    unsealed = copy.deepcopy(manifest)
    unsealed.pop("surface_seal")
    with pytest.raises(TargetFailure) as exc1:
        discover_api_surface(unsealed)
    assert exc1.value.failure_kind == "integrity"

    # Tampered content with stale seal
    tampered = copy.deepcopy(manifest)
    tampered["openapi_specs"][0]["paths"]["/items"]["get"]["operationId"] = "editedOp"
    with pytest.raises(TargetFailure) as exc2:
        discover_api_surface(tampered)
    assert exc2.value.failure_kind == "integrity"

    # Malformed / wrong prefix / empty seal
    for bad_seal in ["", "sha256:" + "0" * 64, "apis:abcd", "garbage"]:
        b = copy.deepcopy(manifest)
        b["surface_seal"] = bad_seal
        with pytest.raises(TargetFailure) as exc3:
            discover_api_surface(b)
        assert exc3.value.failure_kind == "malformed", bad_seal

    # Tampered underlying fixture file on disk
    spec_file = tmp_path / "oa.json"
    spec_file.write_text(json.dumps(oa), encoding="utf-8")
    mf = {"surface_id": "surf-file", "openapi_files": ["oa.json"]}
    mf["surface_seal"] = compute_surface_seal(mf, base_dir=tmp_path)
    oa_edited = copy.deepcopy(oa)
    oa_edited["paths"]["/extra"] = {"delete": {}}
    spec_file.write_text(json.dumps(oa_edited), encoding="utf-8")
    with pytest.raises(TargetFailure) as exc4:
        discover_api_surface(mf, base_dir=tmp_path)
    assert exc4.value.failure_kind == "integrity"


def test_matrix_undeclared_mutating_endpoint_reads_unknown() -> None:
    oa = _minimal_openapi(security=[{"bearerAuth": []}], bounds={"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000})
    manifest = _sealed_manifest({
        "surface_id": "surf-undecl",
        "openapi_specs": [oa],
        "observed_endpoints": [{"method": "DELETE", "path": "/items/admin", "source": "capture"}],
    })
    data = discover_api_surface(manifest)["facets"]["api_surface"]["data"]
    assert data["undeclared_endpoint_count"] == 1
    assert data["undeclared_mutating_count"] == 1
    assert data["coverage_status"] == "unknown"
    assert data["surface_complete"] is False
    assert data["absence_claimable"] is False
    u = data["undeclared_endpoints"][0]
    assert u["declared"] is False
    assert u["safety_status"] == "unknown"
    assert u["auth_status"] == "unknown"
    assert u["bounds_status"] == "unknown"

    strict = _sealed_manifest({
        "surface_id": "surf-undecl-strict",
        "fail_on_undeclared_mutating": True,
        "openapi_specs": [oa],
        "observed_endpoints": [{"method": "DELETE", "path": "/items/admin", "source": "capture"}],
    })
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface(strict)
    assert exc.value.failure_kind == "integrity"


def test_matrix_strict_json_unknown_keys_and_secret_redaction(tmp_path: Path) -> None:
    with pytest.raises(TargetFailure) as exc1:
        discover_api_surface({"surface_id": "typo", "openapi_spces": []})
    assert exc1.value.failure_kind == "malformed"

    nan_file = tmp_path / "nan.json"
    nan_file.write_text('{"surface_id": "s", "x": NaN}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc2:
        run_api_surface_manifest(nan_file)
    assert exc2.value.failure_kind == "malformed"

    dup_file = tmp_path / "dup.json"
    dup_file.write_text('{"surface_id": "a", "surface_id": "b"}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc3:
        run_api_surface_manifest(dup_file)
    assert exc3.value.failure_kind == "conflict"

    oa = _minimal_openapi(
        paths={
            "/auth": {
                "post": {
                    "summary": "Login C:\\Users\\alice\\cfg.txt eval('x')",  # hygiene: allow-synthetic-path
                    "parameters": [
                        {"name": "api_key", "in": "header", "required": True, "schema": {"type": "string", "default": "demo-placeholder"}}
                    ],
                }
            }
        }
    )
    m = _sealed_manifest({"surface_id": "surf-redact", "openapi_specs": [oa]})
    data = discover_api_surface(m)["facets"]["api_surface"]["data"]
    assert "alice" not in data["endpoints"][0]["label"]
    assert "<path>" in data["endpoints"][0]["label"]
    assert any(f["action"] == "redacted" for f in data["flagged_inert_patterns"])


def test_cli_discover_api_valid_and_forged(tmp_path: Path) -> None:
    ok = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "discover-api", str(FIXTURES_DIR / "api_surface_manifest.json"), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    payload = json.loads(ok.stdout)
    assert payload["coverage_status"] == "unknown"
    assert payload["undeclared_mutating_count"] == 1

    forged = json.loads((FIXTURES_DIR / "api_surface_manifest.json").read_text(encoding="utf-8"))
    forged["surface_seal"] = "apis:" + "f" * 64
    forged_path = tmp_path / "forged.json"
    forged_path.write_text(json.dumps(forged), encoding="utf-8")
    bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "discover-api", str(forged_path), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0
