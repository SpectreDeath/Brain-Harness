# Architecture — `distill_core`

`_tools/distill_core` provides a pure-stdlib repository and session trajectory distillation seam for `harness-repo-distiller` with zero third-party runtime dependencies and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `distill_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `verbatim_quotes.py`: path-confined verbatim excerpt matcher and line-number isnad verifier against `sources/raw/`.
   - `trajectory_okf.py`: overlapping k-step trajectory action window indexer tracking failure-to-recovery sequences.
   - `dual_ki_stage.py`: staged dual-file Knowledge Item (`.md` + `.meta.json`) generator with explicit `auto_merge_blocked: true`.
3. **Bundles & Pipeline (`distill_bundle.py`, `pipeline.py`)**: tamper-evident `distill_core.bundle/2` (`distillb:<sha256>`) packing and `distill_core.kg_triples/1` export.
