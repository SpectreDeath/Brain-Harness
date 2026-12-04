---
title: Acme Maritime Holdings — Synthetic Reference Case
status: active
description: Tamper-verified OSINT investigation record for OSINT-DEMO-001 (11 capture(s)).
case_id: OSINT-DEMO-001
bundle_id: case:2ef8e55444b82acbdbdbca7aa56bdaa67d394f0c8dd1ea4b5e4e4a956f4bed82
opsec_mode: offline_capture
redaction_verified: true
---

# Acme Maritime Holdings — Synthetic Reference Case

## Context & Provenance
- **Case ID:** `OSINT-DEMO-001`
- **Sealed Reference:** `case:2ef8e55444b82acbdbdbca7aa56bdaa67d394f0c8dd1ea4b5e4e4a956f4bed82`
- **Captures:** 11 (`offline_capture`)

## Verified Primary Observations (`VERIFIED`)
| Claim ID | Observation | Provenance |
|---|---|---|
| `OSINT-001` | Observed osint_rdap: RDAP domain: maritime-relay.example.org (fixtures/captures/01_rdap_maritime.json) | `ev:74444e9919052af8e697cf16708b30897c5283d8de559f21a32ac77844d9132b (offline_capture)` |
| `OSINT-002` | Observed osint_corp_sec_edgar: Corporate registry: sec_edgar (fixtures/captures/02_sec_acme.json) | `ev:1bc739f16e8e93871d3ed79d89442efcb463eed141f2fbc60c58b9f218b233d8 (offline_capture)` |
| `OSINT-003` | Observed osint_usaspending: USAspending awards (1) (fixtures/captures/03_usaspending_acme.json) | `ev:1ae5c93b5f4bf6265585288aafe5b18d91a69bc6c87289b6e4b312a4a9cc8d64 (offline_capture)` |
| `OSINT-004` | Observed osint_feed_rss: rss feed (1 items) (fixtures/captures/04_news_wire_a.xml) | `ev:b573e5bc780c63c05e51d092ae9c2ab06fafa010bcfaa0e56a183aef02a3d23d (offline_capture)` |
| `OSINT-005` | Observed osint_feed_rss: rss feed (1 items) (fixtures/captures/05_news_wire_b.xml) | `ev:71297404cb432141f78f568db82d8c870c9c96250d972cbd3931a0f3d9ad1d8b (offline_capture)` |
| `OSINT-006` | Observed osint_transcript: Transcript webvtt (1 cues) (fixtures/captures/06_hearing.vtt) | `ev:e0a0cc9a6281a7f1c7738756c974c28d7ca69626a6d9ad7170700a71450a13e4 (offline_capture)` |
| `OSINT-007` | Observed osint_eml_headers: EML headers (1 hops) (fixtures/captures/07_notice.eml) | `ev:9a17f493bc35e52d4f1f34a809a4bf5e0a75c3fbfca115598a928e2b7df50c19 (offline_capture)` |
| `OSINT-008` | Observed osint_correlation: Entity correlation (7 envelopes, 1 pivots) (<entity_correlation>) | `ev:64616778a4855d704fdb0778e71bafc36a1840ad4365c46db3fb65a681528391 (offline_capture)` |
| `OSINT-010` | Observed osint_entity_resolution: Resolved 1 inferred entity cluster(s) across 7 envelopes (<entity_resolution>) | `ev:78571f4064682cb5618c8fe8fbefd9ae9b972dfd0a4a926de299e436c0552960 (offline_capture)` |
| `OSINT-011` | Observed osint_source_independence: Source independence: 6 effective source(s) from 7 capture(s) (risk=medium) (<source_independence>) | `ev:945d945ee87d9bae1d8624f018903adfc98f0320f90ca8bc76cae0f9f1fc820d (offline_capture)` |
| `OSINT-012` | Observed osint_ach_matrix: ACH matrix: 2 hypotheses vs. 7 evidence items (<ach_matrix>) | `ev:14f7023f7ecde22cba5accc57b8125fc0c27afcc728c3d5c7a23200de44b52d3 (offline_capture)` |

## Pivot Hypotheses (`HYPOTHESIS [UNVERIFIED]`)
| Claim ID | Hypothesis | Corroborating Evidence IDs |
|---|---|---|
| `OSINT-009` | Entity pivot hypothesis (shared_domain=maritime-relay.example.org): Exact string/bin match on domain across 3 distinct evidence envelopes | `ev:1bc739f16e8e93871d3ed79d89442efcb463eed141f2fbc60c58b9f218b233d8, ev:74444e9919052af8e697cf16708b30897c5283d8de559f21a32ac77844d9132b, ev:e0a0cc9a6281a7f1c7738756c974c28d7ca69626a6d9ad7170700a71450a13e4` |

## Geospatial Summary
- No EXIF/metadata GPS coordinates observed.

## Entity Clusters (`HYPOTHESIS [UNVERIFIED]`)
| Cluster ID | Canonical Key | Raw Surface Names | Confidence | Linking Rules |
|---|---|---|---|---|
| `ent:afadf7ee21f2` | `acme maritime holdings` | ACME MARITIME HOLDINGS LLC, Acme Maritime Holdings, Inc., MODERATOR | `0.949` | `normalized_org_name, shared_domain` |

## Source Independence & Circular Reporting
- **Effective Independent Sources:** `6` / `7` capture(s) — **Circular Risk:** `medium`
  - Circular cluster `srcgrp:f109f11b5aae` (2 captures, signals: `shared_syndicated_headline`)

## Analysis of Competing Hypotheses (`ACH`)
| Rank | Hypothesis | Inconsistent (`-2`) | Consistent (`+1`) | Score | Disconfirming Evidence IDs |
|---|---|---:|---:|---:|---|
| #1 | `H1` Acme Maritime Holdings is an active maritime contractor operating maritime-relay.example.org | 0 | 7 | 7 | *(none)* |
| #2 | `H2` Acme Maritime Holdings is unrelated to maritime-relay.example.org infrastructure | 5 | 0 | -10 | `ev:74444e9919052af8e697cf16708b30897c5283d8de559f21a32ac77844d9132b`, `ev:1bc739f16e8e93871d3ed79d89442efcb463eed141f2fbc60c58b9f218b233d8`, `ev:1ae5c93b5f4bf6265585288aafe5b18d91a69bc6c87289b6e4b312a4a9cc8d64`, `ev:e0a0cc9a6281a7f1c7738756c974c28d7ca69626a6d9ad7170700a71450a13e4`, `ev:9a17f493bc35e52d4f1f34a809a4bf5e0a75c3fbfca115598a928e2b7df50c19` |
