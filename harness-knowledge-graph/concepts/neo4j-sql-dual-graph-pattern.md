---
title: Bounded Neo4j UNWIND & Cycle-Safe Recursive SQL CTE Dual Graph Pattern
status: verified
description: Gruber-grounded dual-engine graph pattern pairing CypherLinter bounds with PostgreSQL path cycle guards.
---

# Bounded Neo4j UNWIND & Cycle-Safe Recursive SQL CTE Dual Graph Pattern

## Verbatim Gruber Grounding
- "Definitions and axioms must be logically consistent; inferences must never lead to contradictions." (kg_gruber_rules)
- "Conceptualization should be specified at the knowledge level without depending on a specific representation syntax or encoding scheme." (kg_gruber_rules)

## Dual-Engine Verification
- Safe parameterized Cypher (`*1..4`, `UNWIND $batch`) linted clean (`valid=True`); unbounded `-[*]->` rejected (`error_count=1`).
- Generated cycle-guarded recursive SQL CTE with `ARRAY` path tracking and `gw.depth < 8` ceiling.

## Check
Run `harness icm quotes .`, `harness icm audit .`, and `harness icm links .`.
