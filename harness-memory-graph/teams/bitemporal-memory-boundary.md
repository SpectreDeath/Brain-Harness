---
title: Bi-Temporal Memory & OKF Scoping Boundary
status: verified
description: Separates Graphiti bi-temporal edge normalization and OKF lexical scoping from ontology logic closures.
consumes: ../_shared/voice.md
produces: ../CONTEXT.md
---

# Bi-Temporal Memory & OKF Scoping Boundary

## Executions
- Graphiti `normalize-temporal`: clamped_future_valid=`None`, soft_deadline_cleared=`False`, effective invalid_at=`2026-11-27T17:00:00+00:00`
- Standalone `okf_engine.py validate`: `valid=True`, `concept_count=1`

## Check
Run `harness icm index teams --root .`, `harness icm audit .`, and `harness icm links .`.
