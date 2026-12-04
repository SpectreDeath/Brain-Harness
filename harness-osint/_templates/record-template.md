---
title: OSINT Investigation Case Card
status: active
description: Auditable open-source intelligence case card separating verified primary captures from inferred pivot hypotheses.
case_id: OSINT-CASE-001
bundle_id: case:pending
opsec_mode: offline_capture
redaction_verified: true
---

# Investigation Card: Case Title

## Context & Scope
- **Target / Entity:** Describe the domain, organization, handle, or artifact set under investigation.
- **Provenance Window (UTC):** Record collection timestamps and `source_mode` (`offline_capture` | `cached` | `live`).
- **OpSec & Redaction:** Confirm credentials/tokens/vCard PII were scrubbed prior to commit.

## Verified Primary Observations (`VERIFIED`)
| Claim ID | Kind | Artifact / Target | Evidence ID | Notes |
|---|---|---|---|---|
| `OSINT-001` | `osint_rdap` | `rdap.json` | `ev:...` | Registration snapshot |

## Pivot Hypotheses & ACH Matrix (`HYPOTHESIS [UNVERIFIED]`)
| Claim ID | Hypothesis | Corroborating Evidence IDs | Disconfirming / Coverage Notes |
|---|---|---|---|
| `OSINT-002` | Shared infrastructure / handle attribution | `ev:...`, `ev:...` | Marked `inferred: true`; requires independent verification |

## Geospatial & Indicator Summary
- Attach RFC 7946 `geojson-export` coordinates or `osint_core.kg_triples/1` exports where applicable.

## Next Pivots
1. Enumerate next safe passive checks or archive captures without making premature absence claims on truncated feeds.
