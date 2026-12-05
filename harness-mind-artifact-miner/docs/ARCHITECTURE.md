# Architecture — `mind_core`

`_tools/mind_core` provides a pure-stdlib brain and sandbox artifact mining seam for `harness-mind-artifact-miner` with zero third-party runtime dependencies and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `mind_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `temp_salvage.py`: read-only sandbox scanner excluding ephemeral `.tmp`/`.log`/`.pyc` artifacts and quarantining credential patterns.
   - `brain_timeline.py`: chronological plan-evolution and decision-turn extractor with SHA-256 event hashes.
   - `questio_gate.py`: Aquinas-style `Objections`/`SedContra`/`Respondeo`/`Replies` structural completeness verifier.
3. **Bundles & Pipeline (`mind_bundle.py`, `pipeline.py`)**: tamper-evident `mind_core.bundle/2` (`mindb:<sha256>`) packing and `mind_core.kg_triples/1` export.
