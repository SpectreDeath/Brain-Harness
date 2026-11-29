# ADR: Direct Knowledge Vault Metadata Reads in `src/harness/services/skill_graph/joint_query.py`

- **Date**: `2026-11-29`
- **Status**: Accepted
- **Scope**: `src/harness/services/skill_graph/joint_query.py`

## Context

`src/harness/services/skill_graph/joint_query.py` powers `harness knowledge joint-query` and `harness skills joint-query`. Rather than booting the full SQLite-backed `KnowledgeService` and IoC container, `query_knowledge_and_skills` reads each Knowledge Item's canonical Rule 40 metadata JSON file directly from `.harness/knowledge`.

## Decision

Keep direct canonical dual-file metadata JSON reads as the default implementation in `src/harness/services/skill_graph/joint_query.py`:
1. **Cold-Start Performance**: Direct JSON scanning meets the sub-5ms CLI cold-start budget without SQLite synchronization or plugin container initialization overhead.
2. **Lifecycle & Rank Parity**: `query_knowledge_and_skills` reads the canonical `status` and `isnad.status` fields directly from each Knowledge Item's metadata file and applies the `1.15x` ranking boost for `PROMOTED` items.
3. **Future Seam**: If an in-memory or non-filesystem Knowledge Vault backend is added later, an optional `items` or `KnowledgeService` parameter can be added to `query_knowledge_and_skills` without changing the default CLI fast path.
