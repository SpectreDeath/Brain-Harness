# Architecture & Invariants: `harness-security-forensics`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-security-forensics` separates **ICM finding-record governance & forensic skills** from **pure-stdlib SARIF ingestion, AST taint scanning, commit diff triage, passive network fault isolation, and containment auditing** through `_tools/sec_core/`:

1. **Skill CLI Adapter (`.agents/skills/mantis-security-review/scripts/sec_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Security Seam (`_tools/sec_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` (bounded reads, path sanitization, secret/token redaction), `envelope.py` (`sec_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Interchange & Static Triage):** `sarif_ingest.py` (SARIF 2.1.0 consumer compatible with `harness-reverse-engineering` `export_sarif_security_findings`), `ast_taint.py` (zero-execution `ast.NodeVisitor` sink & SQL/secret scanner), `commit_triage.py` (unified-diff secret/boundary/flag analyzer).
   - **Layer 2 (Network & Red-Team Audits):** `net_fault_audit.py` (offline TCP flag decoder, CIDR geometry, 7-layer fault isolation), `redteam_audit.py` (offline tool-boundary & write-deny containment evaluator).
   - **Layer 3–4 (Bundles & Pipeline):** `finding_bundle.py` (`sec_core.bundle/2`, merged SARIF 2.1.0 export, `sec_core.kg_triples/1` export for `harness-knowledge-graph`, ICM `records/` cards), `pipeline.py` (`run_sec_pipeline`).

## 2. Hard Safety & Epistemic Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **Passive / Zero Execution** | Target `.py` files, patches, SARIF logs, and network captures are never executed, imported, or actively probed over the network. |
| **Mandatory Secret Redaction** | Bearer tokens, API keys, GitHub PATs, AWS keys, and PEM private keys are redacted before serialization. |
| **Tamper-Evident Records** | Every envelope carries `ev:<sha256>` and every bundle carries `secb:<sha256>`, verified on `inspect-bundle`. |
