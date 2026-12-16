# CLI Reference: `harness-stylometry-forensics`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `fingerprint <TEXT_FILE>` | Extract syntactic, lexical, punctuation & Mendenhall linguistic fingerprint (`envelope/1`). |
| `compare-authors <TARGET_FILE> --candidates-json <JSON>` | Rank candidate authors via Kilgariff Chi-squared, fingerprint cosine & Craig Zeta contrast. |
| `rolling-delta <TARGET_FILE> --candidates-json <JSON>` | Track mid-document authorship shifts & stylistic volatility via sliding windows. |
| `zeta-contrast <CORPUS_A_JSON> <CORPUS_B_JSON>` | Compute Craig's Zeta preferred/avoided lexical markers across two author text lists. |
| `verify-impostors <TARGET_FILE> --suspect <ID> --candidates-json <JSON> --impostors-json <JSON>` | Run deterministic seeded Impostors Method authorship verification. |
| `scan-watermarks <TEXT_FILE>` | Detect invisible Unicode markers and statistical token Z-score watermark signals. |
| `audit-veracity <TEXT_FILE>` | Compute Normalized Trust Score (entropy/burstiness/vault) & SDA model-family match. |
| `audit-rhetoric <TEXT_FILE>` | Audit emphatic qualifiers, non-contracted denials, risk lexicons & claim contradictions. |
| `ingest-records <RECORDS_JSON>` | Ingest a typed `records/1` payload and audit veracity (or `--full-report` for full `pipeline_report/1`). |
| `analyze-json <SPEC_JSON>` | Execute single-pass `AnalysisRequest` from a JSON file or `-` stdin. |
| `inspect-bundle <BUNDLE_JSON>` | Verify `bundle_id` and per-envelope `evidence_id` integrity on `stylo_core.bundle/2`. |
| `kg-export <BUNDLE_JSON>` | Export `stylo_core.kg_triples/1` triples for `harness-knowledge-graph`. |
| `run-pipeline <MANIFEST_JSON>` | Execute full end-to-end stylometry, watermark, veracity & rhetoric pipeline. |
