---
title: REA Providers & Differential Facet Absence Semantics Check
status: verified
description: Offline provider inventory and complete vs truncated coverage absence gating.
---

# REA Providers & Differential Facet Absence Semantics Check

## Context
- `rea_toolkit_engine.py providers` discovered `9` registered dissection providers (`adb, binwalk, ghidra, hopper, ida, jadx`).
- `facet_engine.py claim-absence` complete/non-truncated: `absence_claimable=True`.
- `facet_engine.py claim-absence` partial/truncated: `absence_claimable=False`.

## Check
Rebuild `records/_index.md` via `harness icm index records --root .` and verify links cleanly.
