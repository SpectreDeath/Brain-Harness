# Architecture & Invariants: `harness-memory-graph`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-memory-graph` separates **ICM context-map governance & memory skills** from **pure-stdlib Ebbinghaus retention, MinHash/LSH deduplication, and OKF BM25 scoping** through `_tools/mem_core/`:

1. **Skill CLI Adapter (`.agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Memory Seam (`_tools/mem_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`mem_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Retention, Dedup & Scoping):** `ebbinghaus_decay.py` ($R = e^{-t/S}$ + 8-state epistemic lifecycle), `minhash_lsh.py` (Shannon entropy gate + 32-perm MinHash/LSH banding), `okf_bm25.py` (Okapi BM25 pre-edit scoping).
   - **Layer 2–3 (Bundles & Pipeline):** `mem_bundle.py` (`mem_core.bundle/2`, `mem_core.kg_triples/1`), `pipeline.py` (`run_mem_pipeline`).
