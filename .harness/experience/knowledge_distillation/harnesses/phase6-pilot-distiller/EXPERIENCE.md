# phase6-pilot-distiller

- adopted: `harness-repo-distiller`  (run `spawn_harness-repo-distiller_ba7f71b5`)
- components: 6 skills; 1,459 always-on chars

## Why this was chosen
Phase 6 empirical pilot verification on harness-repo-distiller.

## Transferable lesson
- **cue**: when distilling concept notes in a knowledge_bundle harness
- **lesson**: Pair repo-triad-forge inspection with exact parenthesized raw-stem citations and rebuild concepts/_index.md via icm_index.py so IcmVerifier.verify_quotes validates every claim deterministically.
- **evidence**: RepoTriadPipelineEngine.inspect_repository scanned 43 files (compute_tier=Medium, gruber_score=0.7674); IcmVerifier().verify_quotes verified 4 verbatim quotes with 0 broken quotes.
