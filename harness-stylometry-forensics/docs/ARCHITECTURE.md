# Architecture — `stylo_core`

`_tools/stylo_core` provides a pure-stdlib stylometry, watermark, epistemic veracity, and rhetorical-contradiction seam for `harness-stylometry-forensics` with zero third-party runtime dependencies and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `stylo_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `fingerprint.py`: syntactic sentence/word metrics, Type-Token Ratio, voice ratios, clause complexity, punctuation profile per 1k chars, and Mendenhall's Breadth.
   - `stylometry.py`: Kilgariff symmetric Chi-squared distance, Craig's Zeta contrastive lexicon, sliding-window Rolling Delta shift detection, and deterministic seeded Impostors Method verification over real corpora.
   - `watermarks.py`: 18 invisible Unicode codepoint scanner, common function-token Z-scores, and English letter-frequency deviation checks.
   - `veracity.py`: Shannon entropy, sentence-length burstiness, trigram vault containment, Normalized Trust Score (NTS), and SDA model-family cosine similarity.
   - `rhetoric_logic.py`: emphatic qualifiers, non-contracted denials, risk/distancing lexicons, and bounded round-robin claim contradiction detection.
3. **Bundles & Pipeline (`stylo_bundle.py`, `pipeline.py`)**: `records/1` ingestion, tamper-evident `stylo_core.bundle/2` (`stylob:<sha256>`) packing, and `stylo_core.kg_triples/1` export.
