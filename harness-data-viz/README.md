# Exploratory Data Analysis & Visualization Harness (`harness-data-viz`)

## Mission

Execute bounded statistical EDA, Pearson/Spearman correlations, OLS linear trend fits, categorical chi-square independence tests, outlier detection, and deterministic SVG, Vega-Lite v5, and strict-CSP offline HTML charts cleanly over CSV, TSV, JSONL, and typed `records/1` payloads.

## Use Cases

- **Use Case 1:** Compute descriptive moments, quantiles, Freedman-Diaconis histograms, 1.5*IQR outliers, and correlation/regression envelopes sealed into `ev:<sha256>`.
- **Use Case 2:** Render accessible escaped SVG charts, Vega-Lite v5 JSON specs, and offline HTML visual reports packed into `vizb:<sha256>` and projected into `viz_core.kg_triples/1`.

## Out of Scope

- Do NOT use for Medallion SQL DAGs, Open Data Contract drift, or PII schema contracts (use harness-data-lakehouse)
- Do NOT use for MLP backpropagation, sparse TopK kernels, or GPU VRAM sizing (use harness-ml-ops)
- Do NOT use for Headless WAI-ARIA UI primitives, Gradio reactive DAGs, or SSE/CORS endpoints (use harness-interface-studio)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `main` (`Brain Harness`) |
| Spawn ID | `spawn-harness-data-viz-1` |
| Graph Source | `brain-harness-unspawned-cluster + exploratory-data-viz (skills=4)` |
| ICM Form | `pipeline` |

## Quick Start

Run standalone CLI or doc verification from this harness directory:

```powershell
python .agents/skills/exploratory-data-viz/scripts/viz_cli.py run-pipeline fixtures/default_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `exploratory-data-viz` | [SKILL.md](.agents/skills/exploratory-data-viz/SKILL.md) | [CARD.md](.agents/skills/exploratory-data-viz/CARD.md) |
| `pr-lens-visualizer` | [SKILL.md](.agents/skills/pr-lens-visualizer/SKILL.md) | [CARD.md](.agents/skills/pr-lens-visualizer/CARD.md) |
| `r-language-server-toolkit` | [SKILL.md](.agents/skills/r-language-server-toolkit/SKILL.md) | [CARD.md](.agents/skills/r-language-server-toolkit/CARD.md) |
