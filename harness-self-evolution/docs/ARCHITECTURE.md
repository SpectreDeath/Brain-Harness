# Architecture & Invariants: `harness-self-evolution`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-self-evolution` separates **ICM pipeline governance & evolution skills** from **pure-stdlib 5-part/4-gate diagnostics, HarnessCompass + R3 scoring, and non-auto-adopting endogenous reflection** through `_tools/evo_core/`:

1. **Skill CLI Adapter (`.agents/skills/harness-compass/scripts/evo_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Evolution Seam (`_tools/evo_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`evo_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Diagnostics & Evolution):** `harness_diagnostics.py` (5-part structural & 4-gate behavioral maturity scorer), `compass_r3.py` (HarnessCompass generalization/overhead/blast-radius scoring + monotonic regression veto).
   - **Layer 2 (Reflection):** `endogenous_reflector.py` (extracts recurring error motifs and emits staged proposal drafts with `auto_adopted: false`).
   - **Layer 3–4 (Bundles & Pipeline):** `evo_bundle.py` (`evo_core.bundle/2`, `evo_core.kg_triples/1`), `pipeline.py` (`run_evo_pipeline`).
