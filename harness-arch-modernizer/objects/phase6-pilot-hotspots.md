---
title: Prime Monolith Hotspot Scan (>200 Lines)
status: mapped
owner: architecture
---

# Prime Monolith Hotspot Scan (>200 Lines)

## Responsibilities
Read-only `deepen_cycle.py scan` (`threshold=200`) identified **234** files exceeding 200 lines across `src/` and `plugins/`.

## Dependencies
Top 5 relative hotspots:
- `src/harness/services/rea_toolkit.py` (1948 lines, +1748)
- `plugins/memory_and_epistemics/ontology_spider/repo_adapter.py` (1243 lines, +1043)
- `src/harness/ingestion/fetcher.py` (724 lines, +524)
- `src/harness/services/graphiti_zep_memory.py` (704 lines, +504)
- `src/harness/services/ontology_spider.py` (697 lines, +497)

## Check
Rebuild index and verify links cleanly.
