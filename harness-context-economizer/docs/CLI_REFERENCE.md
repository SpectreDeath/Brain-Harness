# CLI Reference: `harness-context-economizer`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/token-economizer/scripts/ctx_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `audit-budgets <HARNESS_DIR>` | Audit `AGENTS.md` line caps, Rule 44 skill description budgets & markdown links. |
| `compress <LOG_FILE>` | Compress repeated/oversized tool observations deterministically via SmartCrusher. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `ctx_core.bundle/2` checksums and emit `ctx_core.kg_triples/1`. |
| `trace-record <REQ_JSON> --trace-dir <DIR>` / `trace-verify <DIR> <N>` | Log content-addressed prefix-delta call traces outside workspace and verify rebuilt request SHA-256. |
| `transcript-edit <SESSION_DIR> --action adopt\|commit\|rollback` | Transactional self-editing of `transcript.json` with `.state/transcript.last_good.json` rollback. |
| `compaction-plan <SPEC_JSON>` | Compute overflow-only compaction boundaries while preserving model self-management below threshold. |
| `filter-output [--cmd LABEL] [--bypass] [--receipt PATH] [--raw-dir DIR] [-- <CMD>...]` | Semantically filter terminal stdout (`pytest`, `ruff`, `git status`/`diff`/`log`, `grep`/`rg`; unknown commands pass through unchanged) with exit-code passthrough and byte-measured `ctx_core.output_filter_receipt/1` receipt. Never pipe machine JSON artifact streams (`dag_runner` step stdout) through this command. |
| `residency-plan <MANIFEST> [--as-of UTC] [--detail summary\|complete] [-o PATH]` | Plan measured working-set residency under hard `hot`/`warm`/`cold` tier budgets across `context_economizer` and verified `knowledge_image_mount` surfaces, emitting sealed plans and verbatim `kg_triples/1`. |
| `slot-protect <MANIFEST> [--as-of UTC] [--detail summary\|complete] [-o PATH]` | Evaluate side-request slot protection and shared-prefix batching across `context_economizer` and `patchbay_session_graph` surfaces, emitting sealed reports and source-rederived verbatim `kg_triples/1`. |
| `run-pipeline <MANIFEST>` | Run end-to-end budget audit, SmartCrusher compression & repomap packing. |

## Context Output Filter Notes

- **Three invariants:** (1) *Never blocks* — exceptions, binary/non-UTF8 bytes, empty input, or huge single lines emit raw bytes unchanged and preserve exit code; (2) *Never worse* — if filtered output (including footer) is not strictly shorter than raw, emit raw bytes unchanged; (3) *Nothing hidden* — every elision reports category counts plus the temp file path holding full raw output (or exact bypass command); `--bypass` emits unfiltered bytes while still writing the receipt.
- **Claim discipline:** `% of command output` reduced (measured from actual bytes; estimated tokens explicitly labelled `estimate_bytes_div_4`) is **not** `% of total session or billing cost`. No hardcoded savings percentages are asserted.
