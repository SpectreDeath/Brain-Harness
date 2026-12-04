"""Phase 5 tests: USAspending, ProPublica IRS 990, CourtListener, FEC/LDA lobbying, tabular scout & CLIs."""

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

from osint_core import entity_pivots, public_power, tabular_scout, triage  # noqa: E402
from osint_core.io_guard import Budgets  # noqa: E402


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_power_records_usaspending_990_courts_and_lobbying(tmp_path: Path) -> None:
    usa_p = tmp_path / "usa.json"
    usa_p.write_text(json.dumps({
        "generated_unique_award_id": "CONT_AWD_001",
        "recipient": {"recipient_name": "Acme Defense LLC", "recipient_uei": "UEI123456789", "parent_recipient_name": "Acme Holdings"},
        "awarding_agency": {"toptier_agency": {"name": "Department of Defense"}},
        "total_obligation": 1500000,
    }), encoding="utf-8")
    env_usa = public_power.inspect_usaspending(usa_p)
    assert env_usa["artifact"]["detected_kind"] == "osint_usaspending"
    assert env_usa["facets"]["federal_awards"]["data"]["awards"][0]["recipient_name"] == "Acme Defense LLC"
    assert triage.triage_target(usa_p)["artifact"]["detected_kind"] == "osint_usaspending"

    p990 = tmp_path / "np990.json"
    p990.write_text(json.dumps({
        "organization": {"ein": "123456789", "name": "Civic Policy Institute", "city": "Washington", "state": "DC", "ntee_code": "Q20"},
        "filings_with_data": [{"tax_prd_yr": 2024, "formtype": 0, "totrevenue": 5000000, "totfuncexpns": 4200000}],
    }), encoding="utf-8")
    env_990 = public_power.inspect_nonprofit990(p990)
    assert env_990["artifact"]["detected_kind"] == "osint_nonprofit_990"
    assert env_990["facets"]["nonprofit_990"]["data"]["name"] == "Civic Policy Institute"

    court_p = tmp_path / "docket.json"
    court_p.write_text(json.dumps({
        "id": 991,
        "case_name": "United States v. Acme Defense LLC",
        "docket_number": "1:26-cv-00420",
        "court_id": "dcd",
        "date_filed": "2026-03-01",
        "parties": [{"name": "Acme Defense LLC"}],
    }), encoding="utf-8")
    env_court = public_power.inspect_court_docket(court_p)
    assert env_court["facets"]["court_dockets"]["data"]["dockets"][0]["docket_number"] == "1:26-cv-00420"

    lda_p = tmp_path / "lda.json"
    lda_p.write_text(json.dumps({"results": [{"filing_uuid": "uuid-1", "filing_year": 2026, "registrant": {"name": "Capitol Advisors"}, "client": {"name": "Acme Defense LLC"}, "expenses": 80000}]}), encoding="utf-8")
    env_lda = public_power.inspect_lobbying_fec(lda_p)
    assert env_lda["artifact"]["detected_kind"] == "osint_senate_lda"

    # Cross-correlate Acme Defense LLC across USAspending + CourtListener + Senate LDA!
    corr = entity_pivots.correlate_entity_pivots([env_usa, env_court, env_lda])
    pivots = corr["facets"]["entity_pivots"]["data"]["pivots"]
    assert any(p["value"] == "Acme Defense LLC" and len(p["evidence_ids"]) == 3 and p["inferred"] is True for p in pivots)


def test_tabular_scout_truncation_redaction_and_clis(tmp_path: Path) -> None:
    csv_p = tmp_path / "entities.csv"
    csv_p.write_text(
        "org,domain,contact_email,lei\n"
        "Alpha,alpha.example.org,ops@alpha.example.org,5493001KJTIIGC8Y1R12\n"
        "Beta,beta.example.org,admin@beta.example.org,5493001KJTIIGC8Y1R99\n"
        "Gamma,gamma.example.org,sec@gamma.example.org,5493001KJTIIGC8Y1R77\n",
        encoding="utf-8",
    )
    env_tab = tabular_scout.inspect_tabular_corpus(csv_p, redact_pii=True, budgets=Budgets(max_records=2))
    tp = env_tab["facets"]["tabular_profile"]
    assert tp["coverage"]["status"] == "partial"
    assert tp["coverage"]["absence_claimable"] is False
    assert tp["data"]["entity_columns"]["domain"] == "domain"
    assert tp["data"]["entity_columns"]["lei"] == "lei"
    assert "ops@alpha.example.org" not in json.dumps(env_tab)

    assert triage.triage_target(csv_p)["artifact"]["detected_kind"] == "osint_tabular_csv"

    cli_rec = _load_cli("osint_records.py", "osint_rec_p5")
    res = CliRunner().invoke(cli_rec.cli, ["tabular-ingest", str(csv_p)])
    assert res.exit_code == 0 and json.loads(res.output)["facets"]["tabular_profile"]["data"]["row_count"] == 3
