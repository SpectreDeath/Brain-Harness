"""Offline golden-path behavioral tests for harness-data-lakehouse engines."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

from click.testing import CliRunner


HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"


def _load_script(skill: str, filename: str) -> ModuleType:
    script = SKILLS_DIR / skill / "scripts" / filename
    if str(script.parent) not in sys.path:
        sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location(script.stem, script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[script.stem] = mod
    spec.loader.exec_module(mod)
    return mod


def test_dama_maturity_assessor_and_data_contract_validator() -> None:
    ma_mod = _load_script("data-management-architect", "maturity_assessor.py")
    report = ma_mod.MaturityAssessor().evaluate_answers({"data_governance": 3, "data_quality": 2}, "Test Org")
    payload = report.to_dict()
    assert payload["organization_name"] == "Test Org"
    assert payload["overall_maturity_level"] > 1.0
    assert "data_governance" in payload["dimensions"]

    dcv_mod = _load_script("data-management-architect", "data_contract_validator.py")
    validator = dcv_mod.DataContractValidator(
        {
            "dataset": "orders",
            "schema": {
                "order_id": {"type": "str", "required": True},
                "amount": {"type": "float", "required": True, "min": 0.0},
            },
        }
    )
    res = validator.validate_dataset(
        [{"order_id": "O-1", "amount": 12.5}, {"order_id": "O-2", "amount": 99.0}]
    )
    assert res.compliance_rate == 100.0
    assert res.quarantine_count == 0


def test_bigquery_sql_compiler_and_garf_cli_offline() -> None:
    bq_mod = _load_script("bigquery-augmented-analytics", "bigquery_augmented_analytics.py")
    engine = bq_mod.BigQueryAugmentedAnalyticsEngine()
    sql = engine.compile_temporal_profile_sql("analytics.daily_kpi", "revenue", "event_date")
    assert "ML.TREND" in sql or "analytics.daily_kpi" in sql
    pipeline_sql = engine.compile_full_investigative_pipeline(
        "analytics.daily_kpi", "revenue", "event_date", ["region", "channel"]
    )
    assert len(pipeline_sql) >= 3

    garf_mod = _load_script("garf-reporting-architect", "garf_cli.py")
    runner = CliRunner()
    parsed = runner.invoke(
        garf_mod.cli,
        ["parse", "--query", "SELECT campaign.id AS id, metrics.clicks AS clicks FROM campaign LIMIT 5", "--json-out"],
    )
    assert parsed.exit_code == 0, parsed.output
    assert '"id"' in parsed.output

    sim = runner.invoke(
        garf_mod.cli,
        ["simulate", "--query", "SELECT campaign.id AS id, metrics.clicks AS clicks FROM campaign LIMIT 3", "--rows", "3", "--seed", "42"],
    )
    assert sim.exit_code == 0, sim.output
