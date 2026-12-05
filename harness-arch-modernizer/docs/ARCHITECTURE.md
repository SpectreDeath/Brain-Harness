# Architecture & Invariants: `harness-arch-modernizer`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-arch-modernizer` separates **ICM system-map governance & modernization skills** from **pure-stdlib Rule 11 hotspot scanning, causal import DAG mapping, and cohesive decomposition planning** through `_tools/arch_core/`:

1. **Skill CLI Adapter (`.agents/skills/architecture-deepening-workflow/scripts/arch_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Architecture Seam (`_tools/arch_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`arch_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Static Metrics & Causal Graph):** `monolith_scanner.py` (Rule 11 line threshold, AST nesting depth, shallow-module detection), `causal_dag.py` (import DAG, DFS cycle detection, instability, reverse-BFS blast radius).
   - **Layer 2 (Decomposition Planning):** `seam_planner.py` (cohesive internal symbol cluster planner, facade re-export preservation, characterization-test gate).
   - **Layer 3–4 (Bundles & Pipeline):** `arch_bundle.py` (`arch_core.bundle/2`, Mermaid DAG, `arch_core.kg_triples/1`), `pipeline.py` (`run_arch_pipeline`).
