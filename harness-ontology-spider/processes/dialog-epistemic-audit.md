---
title: Formal Dialog Reasoning & SHACL-AF Policy Process
status: verified
description: Verified .dialog count/negation queries plus SHACL-AF PolicyFilter & PROV-O named-graph trace.
---

# Formal Dialog Reasoning & SHACL-AF Policy Process

## Executions
- `.dialog` count query summary: `Count: 2`
- Closed-world negation summary: `Query not: true`
- SHACL-AF PolicyFilter: allowed=`1`, dropped=`1`
- PROV-O Dual Graphs: `urn:graph:source` / `urn:graph:retrieval` (`total_tokens=165`)

## Check
Run `harness icm audit .` and `harness icm links .`.
