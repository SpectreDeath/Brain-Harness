# Worked Use Cases: `harness-data-viz`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Runbook](RUNBOOK.md)

## Scenario 1: CSV/Telemetry Exploratory Profiling & Correlation Charting

- **Trigger / Input:** Analyze `fixtures/acme_telemetry.csv` to profile distributions, detect 1.5*IQR outliers, fit OLS regressions, and render SVG + Vega-Lite charts.
- **Command / Stage Sequence:** `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py run-pipeline fixtures/default_manifest.json --detail complete`
- **Expected Artifact:** `viz_core.pipeline_report/1` with sealed `vizb:<sha256>` bundle, Vega-Lite v5 chart specs, and `viz_core.kg_triples/1`.
- **Pass/Fail Check:** `python _tools/audit_docs.py` returns `DOCS_AUDIT_OK` and `viz_cli.py inspect-bundle` validates the checksum.

## Scenario 2: Upstream `records/1` Portal-Hub Cross-Harness Visualization

- **Trigger / Input:** Ingest `records/1` exported by `harness-portal-hub` (`acme_maritime_manifest.json` or `fixtures/acme_experiments.json`) and project statistical + entity triples into `harness-knowledge-graph` and `harness-ontology-spider`.
- **Command / Stage Sequence:** `viz_cli.py run-pipeline <records_1_json> --detail complete` followed by `kg_cli.py fuse` and `ont_cli.py bridge-aliases`.
- **Expected Artifact:** Sealed `viz_core.kg_triples/1` carrying `dataset:...` metrics and bridged `org:` / `actor:` / `pivot:domain:` triples.
- **Pass/Fail Check:** `python -m pytest -q tests` passes 100%.
