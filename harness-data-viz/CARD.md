---
schema: "harness_card/1"
name: "harness-data-viz"
domain: "data_analysis_and_visualization"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/exploratory-data-viz/scripts/viz_cli.py"
capabilities: ["statistical_eda_profiling", "correlation_and_regression", "categorical_chi_square_testing", "svg_chart_rendering", "vega_lite_spec_generation", "offline_html_viz_reporting"]
requires_ports: ["records/1", "json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-data-lakehouse", "harness-interface-studio", "harness-ml-ops"]
invariants: ["Pure-Stdlib Core Seam", "XSS-Safe Visual Rendering", "SHA-256 Content-Digest Provenance"]
---

```ascii
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-data-viz                                                                                                                                                                                                                                         │
│ Category: data_analysis_and_visualization                                                                                                                                                                                                                       │
│ Version: 1.0.0                                                                                                                                                                                                                                                  │
│ Invocation: python .agents/skills/exploratory-data-viz/scripts/viz_cli.py                                                                                                                                                                                       │
│ Triggers: "eda", "statistics", "visualization", "charts", "svg", "vega-lite", "correlation", "regression"                                                                                                                                                       │
│ Requires: "records/1", "json/any"                                                                                                                                                                                                                               │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"                                                                                                                                                                                         │
│ Target: Execute bounded statistical EDA, Pearson/Spearman correlations, OLS linear trend fits, chi-square independence tests, IQR outlier detection, and deterministic SVG/Vega-Lite/HTML chart synthesis across CSV, TSV, JSONL, and typed records/1 datasets. │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Exploratory Data Analysis & Visualization Harness (`harness-data-viz`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Execute bounded statistical EDA, Pearson/Spearman correlations, OLS linear trend fits, chi-square independence tests, IQR outlier detection, and deterministic SVG/Vega-Lite/HTML chart synthesis across CSV, TSV, JSONL, and typed records/1 datasets.
- **Epistemic Stance:** Statistical honesty first: compute exact moments, confidence intervals, and outlier fences over bounded observed rows only, escape every HTML/SVG label, and seal outputs into ev:<sha256> and vizb:<sha256>.
- **ICM Form:** `pipeline` | **Core Package:** `viz_core`

### Use Cases

- **Use Case 1:** Compute descriptive moments, quantiles, Freedman-Diaconis histograms, 1.5*IQR outliers, and correlation/regression envelopes sealed into `ev:<sha256>`.
- **Use Case 2:** Render accessible escaped SVG charts, Vega-Lite v5 JSON specs, and offline HTML visual reports packed into `vizb:<sha256>` and projected into `viz_core.kg_triples/1`.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Ingest & Type Dataset** | Load CSV/TSV/JSONL or typed records/1 payloads under strict byte/row/column budgets and infer logical column types | `typed_table` | Row/column counts bounded and column types deterministically classified |
| **Stage 2: Statistical EDA & Tests** | Compute descriptive moments, Freedman-Diaconis histograms, IQR/z-score outliers, Pearson/Spearman matrices, OLS fits, and chi-square tests | `statistical_envelopes` | All statistics computed over observed values without NaN or infinite values |
| **Stage 3: Render SVG, Vega-Lite & HTML** | Synthesize XML-escaped SVG charts, Vega-Lite v5 specs, and CSP-safe offline HTML reports | `viz_charts` | Charts bounded by max_charts and max_scatter_points with escaped labels |
| **Stage 4: Bundle & KG Projection** | Seal bundle/2 (vizb:<sha256>) and project statistical + entity triples into kg_triples/1 | `kg_triples/1` | Checksum verified and kg_triples/1 emitted with upstream provenance |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/default_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `run-pipeline` | `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py run-pipeline` | Execute end-to-end EDA, correlation analysis & charting and emit vizb:<sha256> bundle and kg_triples/1. |
| `eda-profile` | `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py eda-profile` | Compute column schemas, descriptive moments, quantiles, and 1.5*IQR outlier fences. |
| `correlate` | `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py correlate` | Compute Pearson/Spearman matrices, Fisher 95% CIs, OLS linear fits, and chi-square tests. |
| `render-charts` | `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py render-charts` | Generate SVG charts, Vega-Lite v5 JSON specs & strict-CSP HTML visual report. |
| `inspect-bundle` | `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py inspect-bundle` | Verify vizb:<sha256> bundle integrity across sealed analytical envelopes. |
| `kg-export` | `python .agents/skills/exploratory-data-viz/scripts/viz_cli.py kg-export` | Project verified EDA distributions, correlations, outliers, and charts into viz_core.kg_triples/1. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse `harness-data-viz` statistical findings, correlations, outliers, and entities into Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Reason over `harness-data-viz` metric correlations and entity triples via `.dialog` and SHACL |
| `<-COMPLEMENTS` (`records/1`) | `harness-portal-hub` | Profile distributions, correlations, and SVG/Vega-Lite charts over ingested records |

## Anti-Patterns

- **Do NOT use for `data_contract_sql_dag`** — Open Data Contracts, foreign-key discovery, and Medallion SQL DAGs (use harness-data-lakehouse) (Delegate to `harness-data-lakehouse`)
- **Do NOT use for `ml_backprop_survival`** — Neural calculus, censored survival estimation, or GPU VRAM budgeting (use harness-ml-ops) (Delegate to `harness-ml-ops`)
- **Do NOT use for `ui_interface_primitives`** — UI ARIA primitives, Gradio reactive DAGs, or streaming SSE/CORS specs (use harness-interface-studio) (Delegate to `harness-interface-studio`)

## Mandatory Invariants Checklist

- [ ] **Pure-Stdlib Core Seam**: Keep _tools/viz_core purely Python stdlib with zero third-party or harness.* imports.
- [ ] **XSS-Safe Visual Rendering**: Escape every dataset label, column name, and title via html.escape in SVG and strict-CSP HTML outputs.
- [ ] **SHA-256 Content-Digest Provenance**: Seal every analytical output into ev:<sha256> and vizb:<sha256> digests before export.
