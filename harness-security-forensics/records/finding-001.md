---
title: Dock Safety Command Boundary Static Audit
status: triaged
description: Mantis AST taint scan of src/harness/services/dock/safety.py (0 findings).
---

# Dock Safety Command Boundary Static Audit

## Context
Executed `harness mantis audit src/harness/services/dock/safety.py --json`; reported 0 AST findings.

## Check
Rebuild `records/_index.md` via `harness icm index records --root .` and verify links cleanly.
