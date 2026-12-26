# CLI Reference: `harness-memory-graph`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `eval-decay <MEMORIES_JSON>` | Compute Ebbinghaus retention curves and 8-state epistemic lifecycle transitions. |
| `dedup-entities <ENTITIES_JSON>` | Gate low-entropy noise and cluster near-duplicates via 32-perm MinHash/LSH. |
| `rank-okf <CORPUS_JSON> --query ...` | Rank Git-native OKF documents using Okapi BM25. |
| `curate-traps <TRAPS_JSON>` | Consolidate killed levers into a capped mechanism-level dead-end traps ledger. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `mem_core.bundle/2` checksums and emit `mem_core.kg_triples/1`. |
| `propose-promotion <PROPOSAL_JSON>` | Build a fail-closed promotion proposal for `skill`/`wiki`/`kg` checking provenance, expiry, and contradiction. |
| `gate-promotion <GATE_JSON>` | Evaluate a proposal against unseen held-out paired A/B scores via Student-t CI lower bound. |
| `demote-promotion <STATE_JSON>` | Non-destructively demote or roll back a promoted asset to its immutable prior snapshot. |
| `promotion-pipeline <MANIFEST>` | Run governed memory promotion proposal, grove A/B CI gate, optional rollback, and bundling pipeline. |
| `session-recall <MANIFEST>` | Run raw session recall (zero summarization at ingest), fail-closed secret-scan export gating, stale-index check, and ref-only KG export. |
| `run-pipeline <MANIFEST>` | Run end-to-end retention, MinHash dedup, BM25, and bundling pipeline. |
