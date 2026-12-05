"""Wave 1 hardening tests: SSRF/redirect defense, cache, sealed source_provenance, retained view, indicator hygiene."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import socket
import sys
from types import ModuleType
from typing import Any
import urllib.error
import urllib.request

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from osint_core import case_bundle, entity_pivots, infra_recon, io_guard  # noqa: E402
from osint_core.io_guard import Budgets, TargetFailure  # noqa: E402


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_ssrf_literal_dns_and_redirect_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    for bad_url in (
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.1.2/",
        "http://[::1]/",
        "https://user:pass@example.org/",
        "file:///etc/passwd",
    ):
        with pytest.raises(TargetFailure) as exc:
            io_guard.validate_public_http_url(bad_url)
        assert exc.value.failure_kind in ("access", "selection")

    # DNS resolving to RFC1918 IP blocked
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.42", port))],
    )
    with pytest.raises(TargetFailure) as exc2:
        io_guard.validate_public_http_url("https://internal-rebind.example.org/data")
    assert exc2.value.failure_kind == "access"

    # Redirect handler blocks redirect to loopback and enforces max_redirects
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )
    handler = io_guard._SafeRedirectHandler(max_redirects=1, operation="test")
    req = urllib.request.Request("https://example.org/")
    with pytest.raises(TargetFailure) as red_ssrf:
        handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/secret")
    assert red_ssrf.value.failure_kind == "access"

    handler2 = io_guard._SafeRedirectHandler(max_redirects=1, operation="test")
    handler2.redirect_request(req, None, 302, "Found", {}, "https://example.org/next")
    with pytest.raises(TargetFailure) as red_cap:
        handler2.redirect_request(req, None, 302, "Found", {}, "https://example.org/hop2")
    assert red_cap.value.failure_kind == "access"


def test_http_cache_hit_and_429_retry_class(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )

    class _FakeResp:
        def __init__(self, body: bytes, url: str = "https://rdap.org/domain/example.org") -> None:
            self._body = body
            self._url = url
            self.status = 200
            self.headers = {"Content-Type": "application/rdap+json"}

        def geturl(self) -> str:
            return self._url

        def read(self, n: int = -1) -> bytes:
            return self._body[:n] if n >= 0 else self._body

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    calls = 0

    class _FakeOpener:
        def open(self, req: Any, timeout: float = 15.0) -> _FakeResp:
            nonlocal calls
            calls += 1
            payload = json.dumps({"objectClassName": "domain", "ldhName": "example.org", "nameservers": []}).encode("utf-8")
            return _FakeResp(payload)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: _FakeOpener())

    b = Budgets(cache_dir=str(tmp_path / "cache"), cache_ttl_seconds=3600)
    env1 = infra_recon.inspect_rdap("example.org", live=True, budgets=b)
    assert env1["source_provenance"]["source_mode"] == "live"
    assert calls == 1

    # Second call within TTL hits disk cache without calling opener again
    env2 = infra_recon.inspect_rdap("example.org", live=True, budgets=b)
    assert env2["source_provenance"]["source_mode"] == "cached"
    assert calls == 1

    # Verify HTTP 429 yields transient same_call failure carrying Retry-After
    class _RateLimitOpener:
        def open(self, req: Any, timeout: float = 15.0) -> Any:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "12"}, io.BytesIO(b""))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: _RateLimitOpener())
    with pytest.raises(TargetFailure) as rl_exc:
        io_guard.bounded_http_get("https://crt.sh/?q=example.org&output=json", budgets=Budgets())
    assert rl_exc.value.status_code == 429
    assert rl_exc.value.retry_class == "same_call"
    assert "Retry-After=12" in rl_exc.value.reason


def test_source_provenance_sealed_and_retained_view(tmp_path: Path) -> None:
    ct_p = tmp_path / "ct.json"
    ct_rows = [
        {"id": i, "common_name": f"sub{i}.example.org", "name_value": f"sub{i}.example.org", "issuer_name": "LE"}
        for i in range(60)
    ]
    ct_p.write_text(json.dumps(ct_rows), encoding="utf-8")
    env = infra_recon.inspect_ct_logs(ct_p)

    # Tampering source_provenance breaks integrity check
    tampered = json.loads(json.dumps(env))
    tampered["source_provenance"]["source_mode"] = "live"
    with pytest.raises(TargetFailure) as exc:
        case_bundle.verify_envelope_integrity(tampered)
    assert exc.value.failure_kind == "integrity"

    # Retained view paging + field projection + budget trimming
    page1 = case_bundle.project_retained_view(env, collection="certificates", offset=0, limit=10, fields=["id", "common_name"])
    assert page1["page"]["returned"] == 10
    assert page1["page"]["next_offset"] == 10
    assert set(page1["items"][0].keys()) == {"id", "common_name"}

    trimmed = case_bundle.project_retained_view(env, collection="certificates", offset=0, limit=60, max_response_bytes=4096)
    assert trimmed["page"]["returned"] < 60
    assert trimmed.get("budget_trimmed") is True

    cli_tr = _load_cli("osint_triage.py", "osint_tr_w1")
    ev_p = tmp_path / "ct_env.json"
    ev_p.write_text(json.dumps(env), encoding="utf-8")
    res = CliRunner().invoke(cli_tr.cli, ["view", str(ev_p), "--collection", "unique_subdomains", "--limit", "5"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["page"]["returned"] == 5


def test_indicator_hygiene_and_12_platforms() -> None:
    sample = (
        b"Commit abcdef0123456789abcdef0123456789abcdef01 and ABCDEF0123456789ABCDEF0123456789ABCDEF01\n"
        b"PGP fingerprint: 1234 5678 90AB CDEF 1234 5678 90AB CDEF 1234 5678\n"
        b"Internal host 192.168.10.5 and 127.0.0.1 vs public 8.8.8.8\n"
        b"Asset icon@2x.png vs analyst@example.org\n"
        b"Profiles: https://gitlab.com/devorg https://bsky.app/profile/alice.bsky.social "
        b"https://infosec.exchange/@researcher https://keybase.io/analyst1 https://pypi.org/user/pkgdev "
        b"https://www.npmjs.com/~pkgdev https://www.linkedin.com/in/jane-doe\n"
    )
    env = entity_pivots.extract_indicators_from_bytes(sample)
    ind = env["facets"]["osint_indicators"]["data"]
    assert ind["ipv4_addresses"] == ["8.8.8.8"]
    assert set(ind["non_public_ipv4_addresses"]) == {"127.0.0.1", "192.168.10.5"}
    assert ind["emails"] == ["analyst@example.org"]
    assert ind["pgp_fingerprints"] == ["1234567890ABCDEF1234567890ABCDEF12345678"]
    platforms = {h["platform"] for h in ind["social_handles"]}
    assert {"gitlab", "bluesky", "mastodon", "keybase", "pypi", "npm", "linkedin"}.issubset(platforms)
