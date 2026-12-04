"""Wave 3 tests: GitHub/PyPI/npm attribution, SEC/GLEIF/OpenSanctions records, Reach/Discovery bridges, temporal diff."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from osint_core import (  # noqa: E402
    case_bundle,
    dev_attrib,
    entity_pivots,
    infra_recon,
    osint_bridges,
    public_records,
    triage,
)


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_github_pypi_npm_and_corporate_filings(tmp_path: Path) -> None:
    gh_p = tmp_path / "gh.json"
    gh_p.write_text(json.dumps({
        "login": "alice-sec",
        "name": "Alice Analyst",
        "blog": "https://example.org",
        "public_repos": 12,
        "events": [{"type": "PushEvent", "repo": {"name": "alice-sec/tool"}, "payload": {"commits": [{"author": {"name": "Alice", "email": "alice@example.org"}}]}}],
    }), encoding="utf-8")
    env_gh = dev_attrib.inspect_github_profile(gh_p)
    assert env_gh["facets"]["github_profile"]["data"]["blog_domain"] == "example.org"
    assert env_gh["facets"]["github_profile"]["data"]["commit_author_pivots"][0]["inferred"] is True
    assert triage.triage_target(gh_p)["artifact"]["detected_kind"] == "osint_github_profile"

    pypi_p = tmp_path / "pypi.json"
    pypi_p.write_text(json.dumps({"info": {"name": "demo-osint", "version": "1.0", "author_email": "alice@example.org"}, "releases": {"1.0": []}}), encoding="utf-8")
    env_py = dev_attrib.inspect_package_registry(pypi_p)
    assert env_py["facets"]["package_registry"]["data"]["emails"] == ["alice@example.org"]

    sec_p = tmp_path / "sec.json"
    sec_p.write_text(json.dumps({"cik": "0000320193", "name": "Acme Corp", "tickers": ["ACME"], "filings": {"recent": {"form": ["10-K"], "filingDate": ["2026-02-01"]}}}), encoding="utf-8")
    env_sec = public_records.inspect_corporate_filing(sec_p)
    assert env_sec["artifact"]["detected_kind"] == "osint_corp_sec_edgar"
    assert env_sec["facets"]["corporate_filing"]["data"]["legal_name"] == "Acme Corp"

    lei_p = tmp_path / "lei.json"
    lei_p.write_text(json.dumps({"data": {"attributes": {"lei": "5493001KJTIIGC8Y1R12", "entity": {"legalName": {"name": "Acme Corp"}, "status": "ACTIVE", "jurisdiction": "US-DE"}}}}), encoding="utf-8")
    env_lei = public_records.inspect_corporate_filing(lei_p)
    assert env_lei["facets"]["corporate_filing"]["data"]["records"][0]["lei"] == "5493001KJTIIGC8Y1R12"

    ftm_p = tmp_path / "ftm.jsonl"
    ftm_p.write_text(json.dumps({"id": "nk-1", "schema": "Company", "caption": "Demo Shell LLC", "datasets": ["opensanctions"], "properties": {"country": ["pa"], "topics": ["sanction"]}}) + "\n", encoding="utf-8")
    env_ftm = public_records.inspect_corporate_filing(ftm_p)
    assert env_ftm["facets"]["corporate_filing"]["data"]["entities"][0]["topics"] == ["sanction"]

    # Cross-envelope entity pivot correlation across GitHub + PyPI + SEC/LEI
    corr = entity_pivots.correlate_entity_pivots([env_gh, env_py, env_sec, env_lei])
    pivots = corr["facets"]["entity_pivots"]["data"]["pivots"]
    assert any(p["pivot_type"] == "shared_email" and p["value"] == "alice@example.org" and p["inferred"] is True for p in pivots)
    assert any(p["pivot_type"] == "shared_author" and p["value"] == "Acme Corp" and p["inferred"] is True for p in pivots)


def test_reach_discovery_bridges_temporal_diff_and_cli(tmp_path: Path) -> None:
    reach_p = tmp_path / "reach.json"
    reach_p.write_text(json.dumps({
        "schema_version": 1,
        "ok": True,
        "channel": "github",
        "action": "read",
        "backend": "gh_cli",
        "items": [{"title": "Repo", "url": "https://github.com/octocat", "note": "Authorization: Bearer supersecret99"}],
        "meta": {"url": "https://github.com/octocat"},
    }), encoding="utf-8")
    env_reach = osint_bridges.adapt_reach_envelope(reach_p)
    assert env_reach["artifact"]["detected_kind"] == "osint_reach_github"
    assert "supersecret99" not in json.dumps(env_reach)
    assert env_reach["facets"]["osint_indicators"]["data"]["social_handles"][0]["handle"] == "octocat"

    reach_fail_p = tmp_path / "reach_fail.json"
    reach_fail_p.write_text(json.dumps({"schema_version": 1, "ok": False, "channel": "twitter", "action": "read", "backend": "xreach", "error": {"code": "RATE_LIMITED", "message": "429"}}), encoding="utf-8")
    env_fail = osint_bridges.adapt_reach_envelope(reach_fail_p)
    assert env_fail["facets"]["reach_items"]["availability"]["available"] is False

    disc_p = tmp_path / "disc.json"
    disc_p.write_text(json.dumps({"results": [{"score": 0.9, "source": {"name": "SEC EDGAR", "category": "public_records", "url": "https://www.sec.gov/edgar", "access_method": "REST API", "provenance_tier": "Primary Official"}}]}), encoding="utf-8")
    env_disc = osint_bridges.adapt_discovery_catalog(disc_p)
    assert env_disc["facets"]["discovery_sources"]["data"]["source_count"] == 1
    assert triage.triage_target(disc_p)["artifact"]["detected_kind"] == "osint_discovery_catalog"

    # Temporal diff (including partial-coverage removal uncertainty warning)
    ct1_p = tmp_path / "ct1.json"
    ct2_p = tmp_path / "ct2.json"
    ct1_p.write_text(json.dumps([{"id": 1, "common_name": "a.example.org", "name_value": "a.example.org"}, {"id": 2, "common_name": "old.example.org", "name_value": "old.example.org"}]), encoding="utf-8")
    ct2_p.write_text(json.dumps([{"id": 1, "common_name": "a.example.org", "name_value": "a.example.org"}, {"id": 3, "common_name": "new.example.org", "name_value": "new.example.org"}]), encoding="utf-8")
    e_left = infra_recon.inspect_ct_logs(ct1_p)
    e_right = infra_recon.inspect_ct_logs(ct2_p)
    diff = osint_bridges.diff_osint_snapshots(e_left, e_right)
    sub_delta = diff["facets"]["temporal_diff"]["data"]["deltas"]["subdomains"]
    assert sub_delta["added"] == ["new.example.org"]
    assert sub_delta["removed"] == ["old.example.org"]
    assert sub_delta["removals_uncertain"] is False

    cli_ent = _load_cli("osint_entities.py", "osint_ent_w3")
    runner = CliRunner()
    assert runner.invoke(cli_ent.cli, ["bridge-reach", str(reach_p)]).exit_code == 0
    assert runner.invoke(cli_ent.cli, ["bridge-discovery", str(disc_p)]).exit_code == 0
    e1_p = tmp_path / "e_l.json"
    e2_p = tmp_path / "e_r.json"
    e1_p.write_text(json.dumps(e_left), encoding="utf-8")
    e2_p.write_text(json.dumps(e_right), encoding="utf-8")
    dres = runner.invoke(cli_ent.cli, ["osint-diff", str(e1_p), str(e2_p)])
    assert dres.exit_code == 0 and json.loads(dres.output)["facets"]["temporal_diff"]["data"]["total_changes"] == 2
