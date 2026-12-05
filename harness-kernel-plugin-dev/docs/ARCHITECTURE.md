# Architecture & Invariants: `harness-kernel-plugin-dev`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-kernel-plugin-dev` separates **ICM system-map governance & kernel skills** from **pure-stdlib IoC DAG checks, AST mirroring, Rule 12 dataclass auditing, shift-left gates, and kernel-driver policy bridges** through `_tools/kpd_core/`:

1. **Skill CLI Adapter (`.agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Kernel & Plugin Seam (`_tools/kpd_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`kpd_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Static Seam & Architecture Audits):** `seam_dag.py` (Kahn topological sort, cycle & dangling dependency detection, AST-to-manifest mirror check), `dataclass_audit.py` (Rule 12 `slots=True, frozen=True` + Rule 57 wildcard-import checks), `shift_left_gate.py` (secrets, blank suppression comments, SAST sinks).
   - **Layer 2 (Cross-Harness Driver Bridge):** `kernel_driver_bridge.py` (consumes `re_core` `.ko` `__ksymtab_gpl`/`modinfo` and `.sys` WDM/WDF/NDIS driver facets).
   - **Layer 3–4 (Bundles & Pipeline):** `kpd_bundle.py` (`kpd_core.bundle/2`, `kpd_core.kg_triples/1`), `pipeline.py` (`run_kpd_pipeline`).
