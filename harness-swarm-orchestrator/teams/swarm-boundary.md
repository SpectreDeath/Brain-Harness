---
title: Multi-Agent Swarm & Hop-Depth Boundary
status: verified
description: Bounded multi-bot hop dispatch, Orca coordinator settlement, and Borda reflection.
consumes: ../_shared/voice.md
produces: ../CONTEXT.md
---

# Multi-Agent Swarm & Hop-Depth Boundary

## Executions
- Standalone `multi_bot_desk_engine.py hop`: depth=1 allowed=`True`, depth=4 blocked=`False`
- Standalone `orca_coordinator.py`: `Coordinator [run-local-init] - SETTLED`
- `SwarmOptimizerDriver`: `passed=True`, winner=`bounded_worktree_lease`

## Check
Run `harness icm index teams --root .`, `harness icm audit .`, and `harness icm links .`.
