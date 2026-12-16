---
name: exploratory-data-viz
description: Run bounded exploratory data analysis (EDA), outlier detection, Pearson/Spearman correlation matrices, OLS linear fits, chi-square tests, and deterministic SVG, Vega-Lite v5, and offline HTML visualizations over CSV, TSV, JSONL, and typed records/1 payloads.
---

# Exploratory Data Analysis & Visualization (`exploratory-data-viz`)

Provides pure-stdlib statistical profiling and multi-format visualization grounded in exact observed dataset rows with zero hallucinated summary statistics and full `ev:<sha256>` / `vizb:<sha256>` provenance.

See [CARD.md](CARD.md) for the companion summary card, stage progression table, and mandatory invariants.
Consult [config.default.yaml](config.default.yaml) for bounded input, bin, and scatter point limits.

## CLI Workflow (`scripts/viz_cli.py`)

- `eda-profile <dataset>` — Column typing, descriptive moments, quantiles, and 1.5*IQR / z-score outlier fences.
- `correlate <dataset>` — Pearson/Spearman correlation matrices, Fisher 95% CIs, OLS fits, and categorical chi-square tests.
- `render-charts <dataset> [--html-out FILE] [--svg-dir DIR]` — Self-contained SVG charts, Vega-Lite v5 JSON specs, and CSP-safe HTML report.
- `run-pipeline <manifest_or_records> [--detail complete|summary]` — Full pipeline emitting `pipeline_report/1`, `vizb:<sha256>`, and `viz_core.kg_triples/1`.
