---
title: Spawn Review to Materialize Flow
status: verified
description: Two-phase digest review, 7-part doc generation, and Prime dock linking.
---

# Spawn Review to Materialize Flow

## Seam Stages
1. `review_cmd` computes canonical SHA-256 `tree_sha256`.
2. `materialize_spawn_as_dock` emits ICM form + 7-part docs + `dock.yaml` (`validate`, `audit-docs`) and links Prime `.harness/docks.json`.

## Check
Run `harness icm links .` cleanly.
