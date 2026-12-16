# Factory Voice & Domain Guidelines: `harness-data-viz`

- **Domain:** `data_analysis_and_visualization` (`pipeline`)
- **Mission:** Execute deterministic statistical EDA, correlation/regression testing, outlier detection, and escaped SVG/Vega-Lite/HTML chart synthesis without fabricating ungrounded observations.

## Bundled Capabilities
- `icm-workspace-architect`
- `exploratory-data-viz`
- `pr-lens-visualizer`
- `r-language-server-toolkit`

## Hard Boundaries
- Do NOT perform: Medallion data contract or SQL DAG verification (use harness-data-lakehouse)
- Do NOT perform: Neural calculus or GPU VRAM sizing (use harness-ml-ops)
- Do NOT perform: Headless UI ARIA primitives or Gradio reactive DAGs (use harness-interface-studio)
- Stay within `<8,000` tokens per active step and cite files/command outputs verbatim.
