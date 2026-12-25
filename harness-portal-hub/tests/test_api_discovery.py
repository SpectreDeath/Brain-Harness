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
    m_html = _sealed_manifest({"surface_id": "s5", "html_forms": [html]})
    hd = discover_api_surface(m_html)["facets"]["api_surface"]["data"]
    assert hd["endpoints"][0]["params"][0]["required"] is True
    assert hd["surface_complete"] is False
    assert hd["absence_claimable"] is False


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


# --- Queue #4 Closure: Full Negative-Test Matrix ---


def test_matrix_empty_surface_and_summary_only_path_items() -> None:
    # Summary-only path item yields 0 endpoints -> coverage unknown, never complete/absence_claimable.
    oa_empty_path = {
        "openapi": "3.1.0",
        "security": [{"bearerAuth": []}],
        "components": {"securitySchemes": {"bearerAuth": {"type": "http"}}},
        "x-bounds": {"max_bytes": 1024, "rate_limit": 10, "timeout_ms": 1000},
        "paths": {"/summary-only": {"summary": "No operations declared"}},
    }
    m = _sealed_manifest({"surface_id": "surf-summary-only", "openapi_specs": [oa_empty_path]})
    d = discover_api_surface(m)["facets"]["api_surface"]["data"]
    assert d["endpoint_count"] == 0
    assert d["surface_complete"] is False
    assert d["absence_claimable"] is False
    assert d["coverage_status"] == "unknown"
    assert any(r["reason"] == "path_item_no_operations" for r in d["unknown_surface_reasons"])

    # Sibling summary-only path item alongside a valid bounded GET still blocks completeness.
    oa_sibling = {
        "openapi": "3.1.0",
        "security": [{"bearerAuth": []}],
        "components": {"securitySchemes": {"bearerAuth": {"type": "http"}}},
        "x-bounds": {"max_bytes": 1024, "rate_limit": 10, "timeout_ms": 1000},
        "paths": {
            "/items": {"get": {"operationId": "getItems"}},
            "/placeholder": {"description": "TODO"},
        },
    }
    d2 = discover_api_surface(_sealed_manifest({"surface_id": "surf-sibling", "openapi_specs": [oa_sibling]}))["facets"]["api_surface"]["data"]
    assert d2["endpoint_count"] == 1
    assert d2["surface_complete"] is False
    assert d2["absence_claimable"] is False
    assert d2["coverage_status"] == "partial"

    # Distinct missing vs null vs empty on spec, paths, parameters, security, x-bounds.
    for bad in [
        {"surface_id": "s-null-spec", "openapi_specs": [None]},
        {"surface_id": "s-null-paths", "openapi_specs": [{"openapi": "3.1.0", "paths": None}]},
        {"surface_id": "s-null-params", "openapi_specs": [{"openapi": "3.1.0", "paths": {"/a": {"get": {"parameters": None}}}}]},
        {"surface_id": "s-null-path-params", "openapi_specs": [{"openapi": "3.1.0", "paths": {"/a": {"parameters": None, "get": {}}}}]},
    ]:
        with pytest.raises(TargetFailure) as exc:
            discover_api_surface(bad)
        assert exc.value.failure_kind == "malformed", bad


def test_matrix_webhooks_and_callbacks_never_invisible() -> None:
    oa_wh = _minimal_openapi(
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000},
    )
    oa_wh["webhooks"] = {"itemCreated": {"post": {"operationId": "onItemCreated"}}}
    d = discover_api_surface(_sealed_manifest({"surface_id": "surf-wh", "openapi_specs": [oa_wh]}))["facets"]["api_surface"]["data"]
    wh_eps = [e for e in d["endpoints"] if e["source_kind"] == "openapi_webhook"]
    assert len(wh_eps) == 1
    assert wh_eps[0]["method"] == "POST"
    assert wh_eps[0]["path"] == "/webhooks/itemCreated"
    assert wh_eps[0]["mutating"] is True
    assert wh_eps[0]["safety_status"] == "mutating"

    # Empty webhooks blocks completeness.
    oa_wh_empty = _minimal_openapi(
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000},
    )
    oa_wh_empty["webhooks"] = {}
    d_empty = discover_api_surface(_sealed_manifest({"surface_id": "surf-wh-e", "openapi_specs": [oa_wh_empty]}))["facets"]["api_surface"]["data"]
    assert d_empty["surface_complete"] is False
    assert d_empty["absence_claimable"] is False
    assert any(r["reason"] == "empty_webhooks" for r in d_empty["unknown_surface_reasons"])

    # Webhook with no operations blocks completeness.
    oa_wh_noops = _minimal_openapi(
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000},
    )
    oa_wh_noops["webhooks"] = {"emptyHook": {"summary": "No ops"}}
    d_noops = discover_api_surface(_sealed_manifest({"surface_id": "surf-wh-n", "openapi_specs": [oa_wh_noops]}))["facets"]["api_surface"]["data"]
    assert d_noops["surface_complete"] is False
    assert any(r["reason"] == "webhook_no_operations" for r in d_noops["unknown_surface_reasons"])

    # Operation callback POST is parsed as mutating endpoint and keeps surface incomplete/unknown.
    oa_cb = _minimal_openapi(
        paths={
            "/subscribe": {
                "post": {
                    "operationId": "subscribe",
                    "callbacks": {
                        "onEvent": {
                            "{$request.body#/callbackUrl}": {
                                "post": {"operationId": "eventCallback"}
                            }
                        }
                    },
                }
            }
        },
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000},
    )
    d_cb = discover_api_surface(_sealed_manifest({"surface_id": "surf-cb", "openapi_specs": [oa_cb]}))["facets"]["api_surface"]["data"]
    cb_eps = [e for e in d_cb["endpoints"] if e["source_kind"] == "openapi_callback"]
    assert len(cb_eps) == 1
    assert cb_eps[0]["method"] == "POST"
    assert cb_eps[0]["mutating"] is True
    assert cb_eps[0]["path"] is None
    assert d_cb["surface_complete"] is False
    assert d_cb["absence_claimable"] is False


@pytest.mark.parametrize(
    "bad_schema",
    [
        {"type": "integer", "minimum": float("nan")},
        {"type": "integer", "maximum": float("inf")},
        {"type": "integer", "minimum": float("-inf")},
        {"type": "integer", "minimum": 10, "maximum": 1},
        {"type": "integer", "minimum": "10"},
        {"type": "integer", "minimum": True},
        {"type": "string", "minLength": -1},
        {"type": "string", "maxLength": 1.5},
        {"type": "string", "maxLength": True},
        {"type": "string", "minLength": 10, "maxLength": 2},
        {"type": "string", "maxLength": "10"},
        {"type": "string", "pattern": "[unclosed"},
        {"type": "string", "enum": []},
    ],
)
def test_matrix_invalid_param_bounds_rejected(bad_schema: dict) -> None:
    oa = _minimal_openapi(paths={"/items": {"get": {"parameters": [{"name": "x", "in": "query", "required": False, "schema": bad_schema}]}}})
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface({"surface_id": "bad-bound", "openapi_specs": [oa]})
    assert exc.value.failure_kind == "malformed", bad_schema


@pytest.mark.parametrize("bad_xbound", [0, -5, 1.5, True, "10", float("nan"), float("inf"), None])
def test_matrix_invalid_x_bounds_rejected(bad_xbound: object) -> None:
    oa = _minimal_openapi(bounds={"max_bytes": bad_xbound, "rate_limit": 10, "timeout_ms": 1000})
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface({"surface_id": "bad-xb", "openapi_specs": [oa]})
    assert exc.value.failure_kind == "malformed", bad_xbound


def test_matrix_x_mutating_escalation_only_and_verbs() -> None:
    # TRACE, CONNECT, and custom verb with x-mutating: false MUST stay unknown-mutating, never read_only_bounded.
    for verb in ("trace", "Trace", "CONNECT", "FoO"):
        oa = _minimal_openapi(
            paths={"/probe": {verb: {"operationId": f"op_{verb}", "x-mutating": False}}},
            security=[{"bearerAuth": []}],
            bounds={"max_bytes": 1024, "rate_limit": 10, "timeout_ms": 1000},
        )
        d = discover_api_surface(_sealed_manifest({"surface_id": f"surf-{verb}", "openapi_specs": [oa]}))["facets"]["api_surface"]["data"]
        ep = d["endpoints"][0]
        assert ep["mutating"] is None, verb
        assert ep["safety_status"] == "unknown", verb
        assert d["surface_complete"] is False, verb
        assert d["absence_claimable"] is False, verb
        assert any(r["reason"] == "x_mutating_cannot_deescalate_unknown_method" for r in ep["unknown_reasons"])

    # Lowercase/mixed-case verbs normalize and obey escalation-only rule.
    oa_esc = _minimal_openapi(
        paths={
            "/a": {"FoO": {"operationId": "fooEsc", "x-mutating": True}},
            "/b": {"Get": {"operationId": "getEsc", "x-mutating": True}},
            "/c": {"pAtCh": {"operationId": "patchOk"}},
        },
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 1024, "rate_limit": 10, "timeout_ms": 1000},
    )
    de = discover_api_surface(_sealed_manifest({"surface_id": "surf-esc", "openapi_specs": [oa_esc]}))["facets"]["api_surface"]["data"]
    by_id = {e["operation_id"]: e for e in de["endpoints"]}
    assert by_id["fooEsc"]["mutating"] is True
    assert by_id["fooEsc"]["safety_status"] == "mutating"
    assert by_id["getEsc"]["mutating"] is True
    assert by_id["getEsc"]["safety_status"] == "mutating"
    assert by_id["patchOk"]["method"] == "PATCH"
    assert by_id["patchOk"]["mutating"] is True

    # POST with x-mutating: false conflicts and rejects.
    oa_conf = _minimal_openapi(paths={"/a": {"Post": {"x-mutating": False}}})
    with pytest.raises(TargetFailure) as exc_c:
        discover_api_surface({"surface_id": "surf-conf", "openapi_specs": [oa_conf]})
    assert exc_c.value.failure_kind == "conflict"

    # Non-bool x-mutating rejects.
    for bad_xm in ("false", "true", 0, 1, None):
        oa_bad = _minimal_openapi(paths={"/a": {"FOO": {"x-mutating": bad_xm}}})
        with pytest.raises(TargetFailure) as exc_b:
            discover_api_surface({"surface_id": "surf-xm-bad", "openapi_specs": [oa_bad]})
        assert exc_b.value.failure_kind == "malformed", bad_xm


def test_matrix_auth_states_empty_absent_null_unknown_and_explicit_none() -> None:
    bounds = {"max_bytes": 1024, "rate_limit": 10, "timeout_ms": 1000}

    # Absent security -> unknown (absent)
    d_abs = discover_api_surface(_sealed_manifest({"surface_id": "a1", "openapi_specs": [_minimal_openapi(bounds=bounds)]}))["facets"]["api_surface"]["data"]
    assert d_abs["endpoints"][0]["auth"]["status"] == "unknown"
    assert d_abs["endpoints"][0]["auth"]["auth_state"] == "absent"
    assert d_abs["surface_complete"] is False

    # security: null -> unknown (null)
    oa_null = _minimal_openapi(bounds=bounds)
    oa_null["security"] = None
    d_null = discover_api_surface(_sealed_manifest({"surface_id": "a2", "openapi_specs": [oa_null]}))["facets"]["api_surface"]["data"]
    assert d_null["endpoints"][0]["auth"]["status"] == "unknown"
    assert d_null["endpoints"][0]["auth"]["auth_state"] == "null"
    assert d_null["surface_complete"] is False

    # security: [] -> unknown (empty_security), NEVER read_only_bounded + complete.
    d_emp = discover_api_surface(_sealed_manifest({"surface_id": "a3", "openapi_specs": [_minimal_openapi(security=[], bounds=bounds)]}))["facets"]["api_surface"]["data"]
    assert d_emp["endpoints"][0]["auth"]["status"] == "unknown"
    assert d_emp["endpoints"][0]["auth"]["auth_state"] == "empty_security"
    assert d_emp["endpoints"][0]["safety_status"] == "unknown"
    assert d_emp["surface_complete"] is False
    assert d_emp["absence_claimable"] is False

    # Unknown security scheme name -> partial, never complete.
    d_unk = discover_api_surface(_sealed_manifest({"surface_id": "a4", "openapi_specs": [_minimal_openapi(security=[{"missingScheme": []}], bounds=bounds)]}))["facets"]["api_surface"]["data"]
    assert d_unk["endpoints"][0]["auth"]["status"] == "partial"
    assert d_unk["endpoints"][0]["auth"]["auth_state"] == "unknown_scheme"
    assert d_unk["surface_complete"] is False

    # security: [{}] -> partial optional auth, never complete.
    d_opt = discover_api_surface(_sealed_manifest({"surface_id": "a5", "openapi_specs": [_minimal_openapi(security=[{}], bounds=bounds)]}))["facets"]["api_surface"]["data"]
    assert d_opt["endpoints"][0]["auth"]["status"] == "partial"
    assert d_opt["endpoints"][0]["auth"]["auth_state"] == "optional_or_unknown_scheme"
    assert d_opt["surface_complete"] is False

    # Explicit x-auth-none: true -> distinct none_explicit state.
    oa_none = _minimal_openapi(bounds=bounds)
    oa_none["x-auth-none"] = True
    d_none = discover_api_surface(_sealed_manifest({"surface_id": "a6", "openapi_specs": [oa_none]}))["facets"]["api_surface"]["data"]
    assert d_none["endpoints"][0]["auth"]["status"] == "none_explicit"
    assert d_none["endpoints"][0]["auth"]["auth_state"] == "none_explicit"
    assert d_none["endpoints"][0]["auth"]["unauthenticated"] is True


def test_matrix_duplicate_params_opids_and_spec_json_keys(tmp_path: Path) -> None:
    # Duplicate params (same name & location)
    oa_dp = _minimal_openapi(
        paths={"/items": {"get": {"parameters": [{"name": "limit", "in": "query"}, {"name": "limit", "in": "query"}]}}}
    )
    with pytest.raises(TargetFailure) as exc1:
        discover_api_surface({"surface_id": "dup-param", "openapi_specs": [oa_dp]})
    assert exc1.value.failure_kind == "conflict"

    # Duplicate explicit operationId
    oa_do = _minimal_openapi(
        paths={
            "/a": {"get": {"operationId": "sameOp"}},
            "/b": {"get": {"operationId": "sameOp"}},
        }
    )
    with pytest.raises(TargetFailure) as exc2:
        discover_api_surface({"surface_id": "dup-opid", "openapi_specs": [oa_do]})
    assert exc2.value.failure_kind == "conflict"

    # Duplicate JSON keys in on-disk OpenAPI spec
    spec_file = tmp_path / "dup_oa.json"
    spec_file.write_text('{"openapi":"3.1.0","paths":{"/a":{"get":{}},"/a":{"post":{}}}}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc3:
        discover_api_surface({"surface_id": "dup-spec-key", "openapi_files": ["dup_oa.json"]}, base_dir=tmp_path)
    assert exc3.value.failure_kind == "conflict"


def test_matrix_refs_external_circular_dangling_and_valid_local() -> None:
    bounds = {"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000}

    # Valid local $ref in requestBody resolves properties cleanly.
    oa_valid = _minimal_openapi(
        paths={
            "/items": {
                "post": {
                    "operationId": "createViaRef",
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}},
                    },
                }
            }
        },
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    oa_valid["components"]["schemas"] = {
        "Item": {"type": "object", "required": ["title"], "properties": {"title": {"type": "string", "minLength": 1, "maxLength": 40}}}
    }
    dv = discover_api_surface(_sealed_manifest({"surface_id": "ref-ok", "openapi_specs": [oa_valid]}))["facets"]["api_surface"]["data"]
    assert dv["endpoints"][0]["params"][0]["name"] == "title"
    assert dv["surface_complete"] is True

    # External $ref never fetched -> unresolved/unknown, blocks completeness.
    for ext_ref in ("https://example.invalid/schema.json", "./other.json#/A"):
        oa_ext = _minimal_openapi(
            paths={"/items": {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": ext_ref}}}}}}},
            security=[{"bearerAuth": []}],
            bounds=bounds,
        )
        de = discover_api_surface(_sealed_manifest({"surface_id": "ref-ext", "openapi_specs": [oa_ext]}))["facets"]["api_surface"]["data"]
        assert de["live_network"] is False
        assert de["surface_complete"] is False
        assert de["absence_claimable"] is False
        assert any(r["reason"] == "external_ref_unresolved" for r in de["endpoints"][0]["unknown_reasons"])

    # Circular local $ref A -> B -> A terminates cleanly and blocks completeness.
    oa_cyc = _minimal_openapi(
        paths={"/items": {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/A"}}}}}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    oa_cyc["components"]["schemas"] = {
        "A": {"$ref": "#/components/schemas/B"},
        "B": {"$ref": "#/components/schemas/A"},
    }
    dc = discover_api_surface(_sealed_manifest({"surface_id": "ref-cyc", "openapi_specs": [oa_cyc]}))["facets"]["api_surface"]["data"]
    assert dc["surface_complete"] is False
    assert any(r["reason"] == "circular_ref_unresolved" for r in dc["endpoints"][0]["unknown_reasons"])

    # Dangling local $ref in requestBody, parameters, responses, and paths.
    oa_dang_rb = _minimal_openapi(
        paths={"/items": {"post": {"requestBody": {"$ref": "#/components/requestBodies/Missing"}}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    dd1 = discover_api_surface(_sealed_manifest({"surface_id": "ref-d1", "openapi_specs": [oa_dang_rb]}))["facets"]["api_surface"]["data"]
    assert dd1["surface_complete"] is False
    assert any(r["reason"] == "dangling_ref_unresolved" for r in dd1["endpoints"][0]["unknown_reasons"])

    oa_dang_p = _minimal_openapi(
        paths={"/items": {"get": {"parameters": [{"$ref": "#/components/parameters/Missing"}]}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    dd2 = discover_api_surface(_sealed_manifest({"surface_id": "ref-d2", "openapi_specs": [oa_dang_p]}))["facets"]["api_surface"]["data"]
    assert dd2["surface_complete"] is False
    assert any(r["reason"] == "dangling_ref_unresolved" for r in dd2["endpoints"][0]["unknown_reasons"])

    oa_dang_r = _minimal_openapi(
        paths={"/items": {"get": {"responses": {"200": {"$ref": "#/components/responses/Missing"}}}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    dd3 = discover_api_surface(_sealed_manifest({"surface_id": "ref-d3", "openapi_specs": [oa_dang_r]}))["facets"]["api_surface"]["data"]
    assert dd3["surface_complete"] is False
    assert any(r["reason"] == "dangling_ref_unresolved" for r in dd3["endpoints"][0]["unknown_reasons"])

    oa_dang_path = _minimal_openapi(
        paths={"/broken": {"$ref": "#/components/pathItems/Missing"}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    dd4 = discover_api_surface(_sealed_manifest({"surface_id": "ref-d4", "openapi_specs": [oa_dang_path]}))["facets"]["api_surface"]["data"]
    assert dd4["surface_complete"] is False
    assert any(r["reason"] == "dangling_ref_unresolved" for r in dd4["unknown_surface_reasons"])


@pytest.mark.parametrize(
    "bad_path",
    [
        "/api/..;/admin",
        "/api/%2e%2e%3b/admin",
        "/api/.;/admin",
        "/api/%2e%2e/admin",
        "/api/%252e%252e/admin",
        "/api\\admin",
    ],
)
def test_matrix_traversal_in_observed_and_declared_paths(bad_path: str) -> None:
    oa = _minimal_openapi(security=[{"bearerAuth": []}], bounds={"max_bytes": 1024, "rate_limit": 10, "timeout_ms": 1000})
    with pytest.raises(TargetFailure) as exc1:
        discover_api_surface({"surface_id": "t-obs", "openapi_specs": [oa], "observed_endpoints": [{"method": "GET", "path": bad_path}]})
    assert exc1.value.failure_kind == "access", bad_path

    oa_decl = _minimal_openapi(paths={bad_path: {"get": {}}})
    with pytest.raises(TargetFailure) as exc2:
        discover_api_surface({"surface_id": "t-decl", "openapi_specs": [oa_decl]})
    assert exc2.value.failure_kind == "access", bad_path


def test_matrix_typo_unknown_keys_at_every_openapi_level_block_completeness() -> None:
    bounds = {"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000}

    # Top-level typo
    oa_top = _minimal_openapi(security=[{"bearerAuth": []}], bounds=bounds)
    oa_top["securty"] = []
    d_top = discover_api_surface(_sealed_manifest({"surface_id": "tk-top", "openapi_specs": [oa_top]}))["facets"]["api_surface"]["data"]
    assert d_top["surface_complete"] is False
    assert d_top["unknown_field_count"] > 0
    assert any("unknown_key:securty" == r["reason"] for r in d_top["unknown_surface_reasons"])

    # Operation-level typo
    oa_op = _minimal_openapi(paths={"/items": {"get": {"paramters": []}}}, security=[{"bearerAuth": []}], bounds=bounds)
    d_op = discover_api_surface(_sealed_manifest({"surface_id": "tk-op", "openapi_specs": [oa_op]}))["facets"]["api_surface"]["data"]
    assert d_op["endpoints"][0]["safety_status"] == "unknown"
    assert "op:paramters" in d_op["endpoints"][0]["unknown_keys"]
    assert d_op["surface_complete"] is False

    # Param-level typo
    oa_p = _minimal_openapi(
        paths={"/items": {"get": {"parameters": [{"name": "limit", "in": "query", "required": False, "requried": True, "schema": {"type": "integer", "minimum": 1}}]}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    d_p = discover_api_surface(_sealed_manifest({"surface_id": "tk-p", "openapi_specs": [oa_p]}))["facets"]["api_surface"]["data"]
    assert d_p["endpoints"][0]["safety_status"] == "unknown"
    assert "param:requried" in d_p["endpoints"][0]["unknown_keys"]
    assert d_p["surface_complete"] is False

    # Schema-level typo
    oa_s = _minimal_openapi(
        paths={"/items": {"get": {"parameters": [{"name": "limit", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1, "maxLen": 9}}]}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    d_s = discover_api_surface(_sealed_manifest({"surface_id": "tk-s", "openapi_specs": [oa_s]}))["facets"]["api_surface"]["data"]
    assert d_s["endpoints"][0]["safety_status"] == "unknown"
    assert any("schema:maxLen" in k for k in d_s["endpoints"][0]["unknown_keys"])

    # requestBody-level typo
    oa_rb = _minimal_openapi(
        paths={"/items": {"post": {"requestBody": {"required": True, "contnet": {}, "content": {"application/json": {"schema": {"type": "object", "required": ["x"], "properties": {"x": {"type": "string", "minLength": 1}}}}}}}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    d_rb = discover_api_surface(_sealed_manifest({"surface_id": "tk-rb", "openapi_specs": [oa_rb]}))["facets"]["api_surface"]["data"]
    assert "requestBody:contnet" in d_rb["endpoints"][0]["unknown_keys"]
    assert d_rb["surface_complete"] is False


def test_matrix_html_required_false_overrides_and_nested_forms() -> None:
    # required="false" stays True (HTML boolean attribute), button formaction/formmethod override parsed.
    html = (
        '<form id="main" action="/save" method="get">'
        '<input type="text" name="title" required="false" maxlength="20" />'
        '<button type="submit" formaction="/admin/delete" formmethod="post">Delete</button>'
        '</form>'
    )
    d = discover_api_surface(_sealed_manifest({"surface_id": "html-ov", "html_forms": [html]}))["facets"]["api_surface"]["data"]
    assert d["endpoint_count"] == 2
    by_kind = {e["source_kind"]: e for e in d["endpoints"]}
    assert by_kind["html_form"]["params"][0]["required"] is True
    assert any(f["action"] == "treated_as_required_html_bool" for f in d["flagged_inert_patterns"])
    ov = by_kind["html_form_override"]
    assert ov["method"] == "POST"
    assert ov["path"] == "/admin/delete"
    assert ov["mutating"] is True
    assert d["surface_complete"] is False
    assert d["absence_claimable"] is False

    # Traversal inside formaction rejected.
    bad_ov = '<form action="/ok" method="get"><button formaction="/api/..;/evil">Go</button></form>'
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface({"surface_id": "html-ov-trav", "html_forms": [bad_ov]})
    assert exc.value.failure_kind == "access"

    # Nested forms both preserved and mark surface incomplete/unknown.
    nested = '<form id="outer" action="/outer" method="post"><form id="inner" action="/inner" method="post"><input name="x" /></form></form>'
    dn = discover_api_surface(_sealed_manifest({"surface_id": "html-nested", "html_forms": [nested]}))["facets"]["api_surface"]["data"]
    assert dn["endpoint_count"] == 2
    assert dn["surface_complete"] is False
    assert dn["absence_claimable"] is False
    assert any(r["reason"] == "nested_form_detected" for r in dn["unknown_surface_reasons"])


def test_matrix_seal_policy_flip_and_resealed_inconsistency_rejected() -> None:
    oa = _minimal_openapi(security=[{"bearerAuth": []}], bounds={"max_bytes": 1024, "rate_limit": 10, "timeout_ms": 1000})
    manifest = _sealed_manifest({
        "surface_id": "surf-pol",
        "openapi_specs": [oa],
        "observed_endpoints": [{"method": "DELETE", "path": "/secret"}],
        "require_surface_seal": True,
        "fail_on_undeclared_mutating": True,
    })

    # Flipping fail_on_undeclared_mutating true -> false MUST fail seal check (never silently suppress gate).
    flipped1 = copy.deepcopy(manifest)
    flipped1["fail_on_undeclared_mutating"] = False
    with pytest.raises(TargetFailure) as exc1:
        discover_api_surface(flipped1)
    assert exc1.value.failure_kind == "integrity"
    assert "seal mismatch" in str(exc1.value).lower()

    # Flipping require_surface_seal true -> false MUST fail seal check.
    flipped2 = copy.deepcopy(manifest)
    flipped2["require_surface_seal"] = False
    with pytest.raises(TargetFailure) as exc2:
        discover_api_surface(flipped2)
    assert exc2.value.failure_kind == "integrity"
    assert "seal mismatch" in str(exc2.value).lower()

    # Re-sealed inconsistent declared endpoint_count rejected.
    with pytest.raises(TargetFailure) as exc3:
        discover_api_surface({"surface_id": "bad-cnt", "openapi_specs": [oa], "endpoint_count": 99})
    assert exc3.value.failure_kind == "integrity"

    # Non-int / bool endpoint_count rejected.
    for bad_cnt in (True, 1.0, "1", -1):
        with pytest.raises(TargetFailure) as exc_cnt:
            discover_api_surface({"surface_id": "bad-cnt-t", "openapi_specs": [oa], "endpoint_count": bad_cnt})
        assert exc_cnt.value.failure_kind == "malformed"

    # Path param with required=false rejected even if re-sealed.
    oa_pp = _minimal_openapi(
        paths={"/items/{id}": {"get": {"parameters": [{"name": "id", "in": "path", "required": False, "schema": {"type": "string"}}]}}}
    )
    with pytest.raises(TargetFailure) as exc4:
        discover_api_surface({"surface_id": "bad-pp", "openapi_specs": [oa_pp]})
    assert exc4.value.failure_kind == "conflict"


def test_matrix_kg_triples_mark_unknown_vs_fully_typed() -> None:
    report = run_api_surface_manifest(FIXTURES_DIR / "api_surface_manifest.json")
    kg = export_kg_triples(report["bundle"])
    triples = kg["triples"]

    # Fixture has listItems (fully typed), createItem (fully typed), deleteItem/patchItemNote/feedback-form (unknown).
    typed_ports = {t["object"] for t in triples if t["predicate"] == "exposes_typed_port"}
    unknown_ports = {t["object"] for t in triples if t["predicate"] == "exposes_unknown_port"}
    assert len(typed_ports) == 2
    assert len(unknown_ports) == 3
    assert typed_ports.isdisjoint(unknown_ports)

    typing_by_ep = {t["subject"]: t["object"] for t in triples if t["predicate"] == "has_typing_status"}
    for ep in typed_ports:
        assert typing_by_ep[ep] == "fully_typed"
    for ep in unknown_ports:
        assert typing_by_ep[ep] == "unknown"
    undecl = {t["object"] for t in triples if t["predicate"] == "has_undeclared_endpoint"}
    assert len(undecl) == 1
    for u in undecl:
        assert typing_by_ep[u] == "unknown"
    assert any(t["predicate"] == "has_surface_complete" and t["object"] == "false" for t in triples)
    assert any(t["predicate"] == "has_absence_claimable" and t["object"] == "false" for t in triples)


def test_matrix_observed_vs_declared_template_matching() -> None:
    oa = _minimal_openapi(
        paths={
            "/items/{id}": {
                "delete": {
                    "operationId": "deleteItemById",
                    "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer", "minimum": 1}}],
                },
                "get": {
                    "operationId": "getItemById",
                    "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer", "minimum": 1}}],
                },
            }
        },
        security=[{"bearerAuth": []}],
        bounds={"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000},
    )
    manifest = _sealed_manifest({
        "surface_id": "surf-tpl",
        "openapi_specs": [oa],
        "observed_endpoints": [
            {"method": "DELETE", "path": "/items/123", "source": "capture"},        # Matches template
            {"method": "DELETE", "path": "/items/123/extra", "source": "capture"},  # Segment mismatch -> undeclared
            {"method": "POST", "path": "/items/123", "source": "capture"},          # Method mismatch -> undeclared
            {"method": "GET", "path": "/items/abc", "source": "capture"},           # Integer type mismatch -> undeclared
        ],
    })
    d = discover_api_surface(manifest)["facets"]["api_surface"]["data"]
    assert len(d["matched_observed_endpoints"]) == 1
    assert d["matched_observed_endpoints"][0]["path"] == "/items/123"
    undecl_pairs = {(u["method"], u["path"]) for u in d["undeclared_endpoints"]}
    assert undecl_pairs == {
        ("DELETE", "/items/123/extra"),
        ("POST", "/items/123"),
        ("GET", "/items/abc"),
    }
    assert d["undeclared_mutating_count"] == 2
    assert d["surface_complete"] is False


def test_matrix_card_and_limitations_declare_residuals() -> None:
    report = run_api_surface_manifest(FIXTURES_DIR / "api_surface_manifest.json")
    joined_lim = "\n".join(report["limitations"])
    card = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    for token in ("unkeyed SHA-256", "external $ref", "GraphQL", "live network", "absence_claimable"):
        assert token.lower() in joined_lim.lower(), f"Missing {token!r} in report limitations"
    for token in ("unkeyed SHA-256", "$ref", "GraphQL", "live network", "absence_claimable"):
        assert token.lower() in card.lower(), f"Missing {token!r} in CARD.md"


# --- Closure Round: servers, openapi/info metadata, webhook-only OpenAPI 3.1 ---


def test_matrix_servers_binding_seal_kg_and_override() -> None:
    bounds = {"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000}
    oa = _minimal_openapi(security=[{"bearerAuth": []}], bounds=bounds)
    oa["servers"] = [{"url": "https://api.example.com/v1"}]
    manifest = _sealed_manifest({"surface_id": "surf-srv", "openapi_specs": [oa]})
    env = discover_api_surface(manifest)
    data = env["facets"]["api_surface"]["data"]
    assert data["surface_complete"] is True
    assert data["absence_claimable"] is True
    assert data["typed_ports"][0]["server_hosts"] == ["api.example.com"]
    assert data["endpoints"][0]["servers"][0]["base_path"] == "/v1"

    # Tampering server host post-seal fails seal verification.
    tampered = copy.deepcopy(manifest)
    tampered["openapi_specs"][0]["servers"][0]["url"] = "https://evil.example.com/v1"
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface(tampered)
    assert exc.value.failure_kind == "integrity"
    assert "seal mismatch" in str(exc.value).lower()

    # KG export carries has_server_host triple.
    report_bundle = {
        "schema": "portal_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-portal-hub",
        "case_id": "surf-srv",
        "envelope_count": 1,
        "envelopes": [env],
        "bundle_id": "portalb:test",
    }
    kg = export_kg_triples(report_bundle)
    ep_id = data["endpoints"][0]["endpoint_id"]
    assert any(
        t["subject"] == ep_id and t["predicate"] == "has_server_host" and t["object"] == "api.example.com"
        for t in kg["triples"]
    )

    # Operation-level servers override top-level servers.
    oa_ov = _minimal_openapi(
        paths={"/items": {"get": {"operationId": "getItems", "servers": [{"url": "https://ops.example.com"}]}}},
        security=[{"bearerAuth": []}],
        bounds=bounds,
    )
    oa_ov["servers"] = [{"url": "https://api.example.com"}]
    d_ov = discover_api_surface(_sealed_manifest({"surface_id": "surf-srv-ov", "openapi_specs": [oa_ov]}))["facets"]["api_surface"]["data"]
    assert d_ov["typed_ports"][0]["server_hosts"] == ["ops.example.com"]


@pytest.mark.parametrize(
    ("servers", "expected_reason"),
    [
        ([{"url": "https://{host}.example.com"}], "templated_server_url"),
        ([{"url": "/v1"}], "relative_server_url_unbound_host"),
        ([], "empty_servers"),
    ],
)
def test_matrix_unbound_servers_block_completeness(servers: list, expected_reason: str) -> None:
    bounds = {"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000}
    oa = _minimal_openapi(security=[{"bearerAuth": []}], bounds=bounds)
    oa["servers"] = servers
    data = discover_api_surface(_sealed_manifest({"surface_id": "surf-srv-unk", "openapi_specs": [oa]}))["facets"]["api_surface"]["data"]
    assert data["surface_complete"] is False
    assert data["absence_claimable"] is False
    assert any(r["reason"] == expected_reason for r in data["unknown_surface_reasons"])


@pytest.mark.parametrize(
    "bad_servers",
    [
        [{"url": "javascript:alert(1)"}],
        [{"url": "file:///etc/passwd"}],
        [{"url": "https://api.example.com/..;/admin"}],
        [{"url": "https://user:pass@api.example.com"}],
        "https://api.example.com",
    ],
)
def test_matrix_unsafe_or_malformed_servers_rejected(bad_servers: object) -> None:
    bounds = {"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000}
    oa = _minimal_openapi(security=[{"bearerAuth": []}], bounds=bounds)
    oa["servers"] = bad_servers
    with pytest.raises(TargetFailure) as exc:
        discover_api_surface({"surface_id": "surf-srv-bad", "openapi_specs": [oa]})
    assert exc.value.failure_kind in {"access", "malformed"}


def test_matrix_openapi_version_and_info_block_completeness() -> None:
    bounds = {"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000}

    # Missing openapi version
    oa_nover = _minimal_openapi(security=[{"bearerAuth": []}], bounds=bounds)
    oa_nover.pop("openapi")
    d1 = discover_api_surface(_sealed_manifest({"surface_id": "meta-1", "openapi_specs": [oa_nover]}))["facets"]["api_surface"]["data"]
    assert d1["surface_complete"] is False
    assert d1["absence_claimable"] is False
    assert any(r["reason"] == "missing_or_unsupported_openapi_version" for r in d1["unknown_surface_reasons"])

    # openapi 2.0 / swagger 2.0
    for bad_spec_mut in (
        lambda s: s.__setitem__("openapi", "2.0"),
        lambda s: (s.pop("openapi"), s.__setitem__("swagger", "2.0")),
    ):
        oa_v2 = _minimal_openapi(security=[{"bearerAuth": []}], bounds=bounds)
        bad_spec_mut(oa_v2)
        d2 = discover_api_surface(_sealed_manifest({"surface_id": "meta-2", "openapi_specs": [oa_v2]}))["facets"]["api_surface"]["data"]
        assert d2["surface_complete"] is False
        assert any(r["reason"] == "missing_or_unsupported_openapi_version" for r in d2["unknown_surface_reasons"])

    # Missing info, empty info, missing info.version
    for bad_info in (None, {}, {"title": "Only Title"}):
        oa_info = _minimal_openapi(security=[{"bearerAuth": []}], bounds=bounds)
        if bad_info is None:
            oa_info.pop("info")
        else:
            oa_info["info"] = bad_info
        d3 = discover_api_surface(_sealed_manifest({"surface_id": "meta-3", "openapi_specs": [oa_info]}))["facets"]["api_surface"]["data"]
        assert d3["surface_complete"] is False
        assert d3["absence_claimable"] is False
        assert any(r["reason"] == "missing_or_incomplete_info" for r in d3["unknown_surface_reasons"])


def test_matrix_webhook_only_openapi31_spec_parsed() -> None:
    bounds = {"max_bytes": 4096, "rate_limit": 30, "timeout_ms": 2000}
    for paths_val in ("OMIT", {}):
        oa: dict = {
            "openapi": "3.1.0",
            "info": {"title": "Webhook API", "version": "1.0.0"},
            "security": [{"bearerAuth": []}],
            "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
            "x-bounds": bounds,
            "servers": [{"url": "https://hooks.example.com"}],
            "webhooks": {"orderCreated": {"post": {"operationId": "onOrderCreated"}}},
        }
        if paths_val != "OMIT":
            oa["paths"] = paths_val
        data = discover_api_surface(_sealed_manifest({"surface_id": "surf-wh-only", "openapi_specs": [oa]}))["facets"]["api_surface"]["data"]
        assert data["endpoint_count"] == 1
        assert data["endpoints"][0]["source_kind"] == "openapi_webhook"
        assert data["endpoints"][0]["mutating"] is True
        assert data["endpoints"][0]["path"] == "/webhooks/orderCreated"
        assert data["typed_ports"][0]["server_hosts"] == ["hooks.example.com"]


def test_descoped_openapi_residuals_declared_in_card_and_limitations() -> None:
    card_path = HARNESS_ROOT / "CARD.md"
    mirror_path = HARNESS_ROOT.parent / "cards" / "harness-portal-hub.md"
    card_bytes = card_path.read_bytes()
    assert card_bytes == mirror_path.read_bytes()
    card_text = card_bytes.decode("utf-8")
    section = card_text.split("## Declared Limitations & De-Scopes", 1)[1]
    for token in ("servers: null", ":99999", "3.999"):
        assert token in section, f"Missing {token!r} in CARD.md Declared Limitations & De-Scopes"

    report = run_api_surface_manifest(FIXTURES_DIR / "api_surface_manifest.json")
    joined_lim = "\n".join(report["limitations"])
    for token in ("servers: null", "99999", "3.999"):
        assert token in joined_lim, f"Missing {token!r} in report limitations"


