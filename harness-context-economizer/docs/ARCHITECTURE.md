# Architecture & Invariants: `harness-context-economizer`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-context-economizer` separates **ICM context-map governance & economy skills** from **pure-stdlib AGENTS.md/skill budget auditing, SmartCrusher log compression, and AST repomap packing** through `_tools/ctx_core/`:

1. **Skill CLI Adapter (`.agents/skills/token-economizer/scripts/ctx_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Context Seam (`_tools/ctx_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`ctx_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Budgeting & Compression):** `prompt_budget_audit.py` (AGENTS.md `<=80` lines, Rule 44 skill description budgets, relative markdown link checks), `headroom_crusher.py` (SmartCrusher deduplication & head+tail elision + AST symbol-reference repomap packing).
   - **Layer 2–3 (Bundles & Pipeline):** `ctx_bundle.py` (`ctx_core.bundle/2`, `ctx_core.kg_triples/1`), `pipeline.py` (`run_ctx_pipeline`).
