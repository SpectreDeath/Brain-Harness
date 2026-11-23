---
title: Phase 6 Memory Graph & OKF Validation Audit
consumes: ../_shared/voice.md
produces: ../CONTEXT.md
---

# Phase 6 Memory Graph & OKF Validation Audit

## Executions
- `okf_engine.py validate`: `{`
- `okf_engine.py search 'temporal'`: `{`
- `graphiti_zep_memory_engine.py normalize-temporal`: `{
  "fact": "Domain harness skill links verified post-materialization",
  "reference_time": "2026-11-23T17:00:00Z",
  "normalized_valid_at": "2026-11-23T16:55:00+00:00",
  "normali`

## Check
Verify relative links and upstream contracts with `harness icm links .`.
