# CLI Reference: `harness-security-forensics`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/mantis-security-review/scripts/sec_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `ingest-sarif <SARIF_JSON>` | Normalize a SARIF 2.1.0 document (including `re_core` SARIF exports) into `sec_core.envelope/1`. |
| `scan-ast <PYTHON_FILE>` | Run passive zero-execution Python AST security sink/taint/secret scanning. |
| `scan-resilience <PYTHON_FILE>` | Audit Python source passively for missing HTTP timeouts, un-jittered retries & non-idempotent POST retries. |
| `triage-diff <DIFF_FILE>` | Inspect a unified diff for secret leaks, boundary-path edits, and unsafe flags. |
| `net-diagnose <SNAPSHOT_JSON>` | Run passive 7-layer fault isolation, TCP flag decoding, and CIDR geometry offline. |
| `decode-flags <HEX>` / `subnet-info <CIDR>` | Offline TCP flag bitmask decoder and IPv4 CIDR calculator. |
| `eval-redteam <SUITE_JSON>` | Score offline AI red-teaming containment transcripts against write-deny and refusal invariants. |
| `inspect-bundle <BUNDLE>` | Verify `bundle_id` and per-envelope `evidence_id` integrity on `sec_core.bundle/2`. |
| `sarif-export` / `kg-export` | Export merged SARIF 2.1.0 or `sec_core.kg_triples/1` triples for `harness-knowledge-graph`. |
| `run-pipeline <MANIFEST>` | Execute full end-to-end SARIF, AST, diff, network, red-team, and bundle triage pipeline. |
