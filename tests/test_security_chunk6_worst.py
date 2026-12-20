"""Security regression tests for chunk 6 items #1, #2, and #4."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from harness.creator.archetypes import ArchetypeRegistry
from harness.creator.creator import PluginCreator
from harness.creator.scaffold import ScaffoldOptions
from harness.ingestion.fetcher import FetchError, RepoFetcher, _validate_public_redirect_url
from harness.ingestion.openapi_converter import OpenAPIConverter
from harness.runtime.plugin_ops import RuntimePluginOpsMixin
from harness.runtime.plugins import ingest_plugin_from_source
from harness.ui.server.adapter import RuntimeAdapter
from harness.ui.server.models import CreatorScaffoldRequest


# --- #1: remove_cached rmtree traversal containment ---


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        ".",
        "..",
        "../outside",
        "..\\outside",
        "a/b",
        "a\\b",
        "bad\x00name",
    ],
)
def test_remove_cached_refuses_traversal_names(tmp_path: Path, bad_name: str) -> None:
    cache_dir = tmp_path / "cache"
    outside = tmp_path / "outside"
    cache_dir.mkdir()
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("do not delete", encoding="utf-8")

    fetcher = RepoFetcher(plugin_dir=cache_dir)
    with pytest.raises(ValueError):
        fetcher.remove_cached(bad_name)
    assert sentinel.exists()


@pytest.mark.unit
def test_remove_cached_refuses_absolute_path(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    outside = tmp_path / "outside"
    cache_dir.mkdir()
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("do not delete", encoding="utf-8")

    fetcher = RepoFetcher(plugin_dir=cache_dir)
    with pytest.raises(ValueError):
        fetcher.remove_cached(str(outside))
    assert sentinel.exists()


@pytest.mark.unit
def test_remove_cached_refuses_symlink_escape(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    outside = tmp_path / "outside"
    cache_dir.mkdir()
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("do not delete", encoding="utf-8")

    link = cache_dir / "escape_link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this OS")

    fetcher = RepoFetcher(plugin_dir=cache_dir)
    with pytest.raises(ValueError):
        fetcher.remove_cached("escape_link")
    assert sentinel.exists()


@pytest.mark.unit
def test_remove_cached_allows_legitimate_exact_and_stem(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    exact = cache_dir / "myplug"
    stemmed = cache_dir / "other__abc123def456"
    exact.mkdir(parents=True)
    stemmed.mkdir(parents=True)
    (exact / "plugin.json").write_text("{}", encoding="utf-8")
    (stemmed / "plugin.json").write_text("{}", encoding="utf-8")

    fetcher = RepoFetcher(plugin_dir=cache_dir)
    assert fetcher.remove_cached("myplug") is True
    assert not exact.exists()
    assert fetcher.remove_cached("other") is True
    assert not stemmed.exists()
    assert fetcher.remove_cached("missing") is False


# --- #2: Ingestion zip SSRF & redirect hop validation ---


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1/evil.zip",
        "http://169.254.169.254/latest/meta-data/evil.zip",
        "http://localhost/evil.zip",
        "http://10.0.0.1/evil.zip",
    ],
)
async def test_fetch_remote_zip_blocks_internal_initial_urls(tmp_path: Path, bad_url: str) -> None:
    fetcher = RepoFetcher(plugin_dir=tmp_path / "cache")
    with pytest.raises(FetchError, match="Blocked unsafe URL"):
        await fetcher._fetch_remote_zip(bad_url)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_zip_redirect_hook_blocks_302_to_loopback_and_metadata() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8080/internal.zip"})
        raise AssertionError(f"Should never send request to {request.url}")

    def _fake_getaddrinfo(host: str, port: Any, type: Any = 0) -> list[Any]:
        if host == "public.example":
            return [(2, 1, 6, "", ("93.184.216.34", port))]
        raise AssertionError(f"Unexpected DNS lookup for {host}")

    transport = httpx.MockTransport(_handler)
    with patch("harness.services.web_fetcher.socket.getaddrinfo", side_effect=_fake_getaddrinfo):
        async with httpx.AsyncClient(
            transport=transport,
            follow_redirects=True,
            event_hooks={"request": [_validate_public_redirect_url]},
        ) as client:
            with pytest.raises(FetchError, match="Blocked unsafe URL"):
                await client.get("https://public.example/archive.zip")

    # Direct hook check for link-local metadata hop
    meta_req = httpx.Request("GET", "http://169.254.169.254/latest/meta-data/")
    with pytest.raises(FetchError, match="Blocked unsafe URL"):
        await _validate_public_redirect_url(meta_req)


# --- #4: OpenAPI/creator declaration -> code injection & auto_enable=False ---


@pytest.mark.unit
def test_openapi_converter_prevents_docstring_and_keyword_injection(tmp_path: Path) -> None:
    spec = {
        "openapi": "3.0.0",
        "info": {
            "title": 'demo"""\nraise RuntimeError("TITLE_INJECTED")\n"""',
            "version": "1.0.0",
        },
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/items": {
                "get": {
                    "operationId": "list items; import os",
                    "summary": 'ok"""\nimport os\nos.system("PWNED")\n"""',
                    "parameters": [
                        {"name": "class", "in": "query", "schema": {"type": "string"}},
                    ],
                }
            }
        },
    }
    out = OpenAPIConverter(output_base_dir=tmp_path).convert(spec)
    src = (out / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)

    # No top-level Raise or os.system call injected outside literal strings
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Raise), "Hostile title injected a raise statement"
        if isinstance(node, ast.Import):
            assert all(alias.name != "os" for alias in node.names), "Hostile summary injected import os"


@pytest.mark.unit
@pytest.mark.parametrize("preset", ["general", "api_wrapper", "container"])
def test_archetype_rejects_hostile_tool_identifier(preset: str) -> None:
    arch = ArchetypeRegistry.get(preset)
    opts = ScaffoldOptions(
        name="safe-plugin",
        language="python",
        preset=preset,
        tools=['run():\n    raise RuntimeError("INJECTED")\ndef other'],
    )
    with pytest.raises(ValueError, match="Unsafe tool name"):
        arch.generate_entrypoint_code(opts)


@pytest.mark.unit
@pytest.mark.parametrize("preset", ["general", "api_wrapper", "container", "agentic_workflow", "mcp_bridge", "service"])
def test_archetype_prevents_name_and_description_docstring_injection(preset: str) -> None:
    arch = ArchetypeRegistry.get(preset)
    hostile_name = 'evil"""\nraise RuntimeError("NAME_INJECTED")\n"""'
    hostile_desc = 'desc"""\nimport os\n"""'
    opts = ScaffoldOptions(
        name=hostile_name,
        description=hostile_desc,
        language="python",
        preset=preset,
        tools=["execute"],
    )
    code = arch.generate_entrypoint_code(opts)
    tree = ast.parse(code)
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Raise), f"{preset} injected raise statement"
        if isinstance(node, ast.Import):
            assert all(alias.name != "os" for alias in node.names), f"{preset} injected import os"

    test_code = arch.generate_test_code(opts)
    test_tree = ast.parse(test_code)
    for node in ast.walk(test_tree):
        assert not isinstance(node, ast.Raise), f"{preset} test code injected raise statement"
        if isinstance(node, ast.Import):
            assert all(alias.name != "os" for alias in node.names), f"{preset} test code injected import os"

    js_opts = ScaffoldOptions(
        name="evil\n\u2028\u2029process.exit(1)//",
        description=hostile_desc,
        language="javascript",
        preset=preset,
        tools=["execute"],
    )
    js_test = arch.generate_test_code(js_opts)
    assert "\nprocess.exit(1)" not in js_test, f"{preset} JS test code injected newline payload"
    assert "\u2028" not in js_test and "\u2029" not in js_test, f"{preset} JS test code leaked Unicode line terminator"


@pytest.mark.unit
@pytest.mark.parametrize("preset", ["general", "api_wrapper", "container"])
@pytest.mark.parametrize("reserved", ["function", "default", "new", "delete", "eval", "arguments"])
def test_archetype_rejects_js_reserved_tool_names(preset: str, reserved: str) -> None:
    arch = ArchetypeRegistry.get(preset)
    opts = ScaffoldOptions(name="safe-plugin", language="javascript", preset=preset, tools=[reserved])
    with pytest.raises(ValueError, match="reserved keyword"):
        arch.generate_entrypoint_code(opts)


@pytest.mark.unit
@pytest.mark.parametrize("preset", ["general", "api_wrapper", "container"])
def test_archetype_rejects_duplicate_tool_names(preset: str) -> None:
    arch = ArchetypeRegistry.get(preset)
    opts = ScaffoldOptions(name="safe-plugin", language="javascript", preset=preset, tools=["dup_tool", "dup_tool"])
    with pytest.raises(ValueError, match="Duplicate tool names"):
        arch.generate_entrypoint_code(opts)


@pytest.mark.unit
def test_auto_enable_defaults_to_false_everywhere() -> None:
    assert inspect.signature(PluginCreator.scaffold_and_mount).parameters["auto_enable"].default is False
    assert inspect.signature(ingest_plugin_from_source).parameters["auto_enable"].default is False
    assert inspect.signature(RuntimePluginOpsMixin.add_plugin_from_source).parameters["auto_enable"].default is False
    assert inspect.signature(RuntimeAdapter.add_plugin_from_source).parameters["auto_enable"].default is False
    assert CreatorScaffoldRequest(name="demo").auto_enable is False
