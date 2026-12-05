# Architecture & Invariants: `harness-swarm-orchestrator`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-swarm-orchestrator` separates **ICM context-map governance & multi-agent skills** from **pure-stdlib Orca turn scheduling, social-choice consensus voting, and ANN textual DAG backpropagation** through `_tools/swarm_core/`:

1. **Skill CLI Adapter (`.agents/skills/orca-orchestrator/scripts/swarm_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Swarm Seam (`_tools/swarm_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`swarm_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Scheduling & Voting):** `turn_scheduler.py` (hop-depth bounds, worktree lease conflict detection, composite `swarm::worker::lane` keys), `consensus_voting.py` (Borda, Condorcet pairwise winner & cycle detection, Plurality).
   - **Layer 2 (Textual Backprop):** `textual_backprop.py` (acyclic topological reverse-pass gradient & critique propagation with momentum smoothing).
   - **Layer 3–4 (Bundles & Pipeline):** `swarm_bundle.py` (`swarm_core.bundle/2`, `swarm_core.kg_triples/1`), `pipeline.py` (`run_swarm_pipeline`).
