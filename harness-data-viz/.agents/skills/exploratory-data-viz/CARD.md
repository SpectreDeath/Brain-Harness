```ascii
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL: exploratory-data-viz                                          │
│ Category: data_analysis_and_visualization                            │
│ Version: 1.0.0                                                       │
│ Invocation: /exploratory-data-viz                                    │
│ Triggers: "eda", "exploratory analysis", "correlation matrix",       │
│           "histogram", "scatter plot", "vega-lite", "svg chart"      │
│ Requires: none (self-contained)                                      │
│ Target: Bounded EDA statistics & SVG/Vega-Lite/HTML chart artifacts  │
└──────────────────────────────────────────────────────────────────────┘
```

# Exploratory Data Analysis & Visualization — Companion Card

## Stage Progression Table

| Stage | Objective | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Load & Type** | Ingest CSV/TSV/JSONL/records/1 within budgets | Typed `Table` | Rows/columns within bounds; logical types inferred |
| **Stage 2: Univariate & Outlier EDA** | Compute moments, quantiles, histograms, IQR fences | `viz_eda_summary` | All non-null counts and outlier fences verified |
| **Stage 3: Bivariate & Tests** | Compute Pearson/Spearman matrices, OLS fits, chi-square | `viz_correlations` | Effect sizes and 95% CIs bounded cleanly |
| **Stage 4: Chart & Report Render** | Render escaped SVGs, Vega-Lite v5 specs & HTML report | `viz_charts` | Zero unescaped labels; CSP-safe offline report sealed |

## Mandatory Invariants Checklist

- [ ] **Bounded Computation**: Respect `Budgets` limits (`max_bytes`, `max_rows`, `max_scatter_points`, `max_charts`).
- [ ] **HTML/XML Escaping**: Escape all dataset column names and labels with `html.escape(..., quote=True)` inside SVG/HTML.
- [ ] **Pure-Stdlib Core**: Keep `_tools/viz_core` free of `numpy`/`pandas`/`matplotlib`/`harness.*` imports.
- [ ] **SHA-256 Content-Digest Provenance**: Seal all outputs into `ev:<sha256>` and `vizb:<sha256>`.
