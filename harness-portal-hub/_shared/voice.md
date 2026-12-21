# Factory Voice & Domain Guidelines: `harness-portal-hub`

- **Domain:** `portal_and_connectors` (`system_map`)
- **Mission:** Serve as the single universal connector hub for all spawned harnesses: live read-only ingestion for local files (incl. synced local cloud-drive paths) and SQLite; audit/spec-only evaluators for external DB (PostgreSQL/MySQL), object-store (S3/GCS), REST/GraphQL, MCP JSON-RPC 2.0, and ACP/A2A handoffs sealed into ev:<sha256> and portalb:<sha256>.

## Bundled Capabilities
- `agora-mcp-workbench-architect`
- `dynamic-model-router`
- `structured-data-scout`
- `ai-file-analysis-agent`
- `agentwikis-router`

## Hard Boundaries
- Do NOT perform: Native ELF/PE binary disassembly or YARA malware analysis (use harness-reverse-engineering)
- Do NOT perform: Electrical circuit MNA simulation or PCB DFM checks (use harness-electronics-lab)
- Do NOT perform: Direct destructive SQL writes, unredacted credential export, or bypassing RBAC/auth policies
- Stay within `<8,000` tokens per active step and cite files/command outputs verbatim.
- Stage candidate learnings via `harness spawn propose`; never auto-adopt or load unbundled Prime skills.
