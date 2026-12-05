# Architecture & Invariants: `harness-runtime-governor`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-runtime-governor` separates **ICM context-map governance & runtime skills** from **pure-stdlib JSONL session DAG repair, 4-tier permission sandboxes, and Elephant-Goldfish 5-stage review gates** through `_tools/gov_core/`:

1. **Skill CLI Adapter (`.agents/skills/shim-harness-governor/scripts/gov_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Governor Seam (`_tools/gov_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`gov_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Session & Sandbox):** `session_dag.py` (branchable JSONL DAG validation, orphan/cycle checks, synthetic `tool_result` repair for unpaired `tool_call` entries), `permission_sandbox.py` (4-tier capability caps, lexical path-jail & boundary file protection, 4-layer skill precedence).
   - **Layer 2 (Review & Context Stack):** `antagonistic_review.py` (Elephant vs. Goldfish 5-stage agreement gate + 6-layer context budget verifier).
   - **Layer 3–4 (Bundles & Pipeline):** `gov_bundle.py` (`gov_core.bundle/2`, `gov_core.kg_triples/1`), `pipeline.py` (`run_gov_pipeline`).
