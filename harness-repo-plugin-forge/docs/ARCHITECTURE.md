# Architecture — `rpf_core`

`_tools/rpf_core` provides a pure-stdlib external repository audit and sandboxed plugin forge seam for `harness-repo-plugin-forge` with zero third-party runtime dependencies and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `rpf_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `four_axis_audit.py`: 4-axis repository scoring (`structure`, `dependencies`, `docs_tests`, `security_hygiene`) with noise directory pruning.
   - `plugin_validator.py`: typed `ServiceKey`, zero-fork config, `Brain Harness` write boundary, and Diataxis doc checks.
   - `bridge_pruning.py`: BrainBridge directory pruner (`test_ingested_plugins`, `external`) and architecture commit filter.
3. **Bundles & Pipeline (`rpf_bundle.py`, `pipeline.py`)**: tamper-evident `rpf_core.bundle/2` (`rpfb:<sha256>`) packing and `rpf_core.kg_triples/1` export.
