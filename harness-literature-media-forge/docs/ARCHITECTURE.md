# Architecture — `lit_core`

`_tools/lit_core` provides a pure-stdlib literature and multimedia distillation seam for `harness-literature-media-forge` with zero third-party runtime dependencies and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `lit_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `dual_lens_distill.py`: dual-lens partitioning from chapters/papers into conceptual anchors and procedural `SKILL.md` + ASCII `CARD.md` drafts.
   - `transcript_vault.py`: WebVTT/SRT cue parser with exact verbatim quote verification and content-addressed `vault:` IDs.
   - `isnad_tfidf.py`: pure-stdlib TF-IDF cosine similarity graph for cross-brain link discovery.
3. **Bundles & Pipeline (`lit_bundle.py`, `pipeline.py`)**: tamper-evident `lit_core.bundle/2` (`litb:<sha256>`) packing and `lit_core.kg_triples/1` export.
