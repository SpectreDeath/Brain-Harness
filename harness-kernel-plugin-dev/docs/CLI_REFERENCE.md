# CLI Reference: `harness-kernel-plugin-dev`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `audit-dag <REGISTRY_JSON>` | Check ServiceKey `provides`/`requires` DAG for cycles, duplicates, and dangling requirements. |
| `audit-mirror <PY_FILE> <MANIFEST_JSON>` | Compare Python AST public functions against declared manifest entrypoints. |
| `audit-dataclass <PY_FILE>` | Verify Rule 12 (`slots=True, frozen=True`) dataclasses and Rule 57 qualified imports. |
| `audit-types <PY_FILE> [--include-private]` | Audit Python boundary type annotations, `Any` leaks, `typing.cast()`, and blind `# type: ignore`. |
| `scan-shift-left <TARGET_FILE>` | Scan staged code for secrets, blank `# noqa`/`# nosec` suppressions, and SAST sinks. |
| `audit-driver <DRIVER_FACET_JSON>` | Evaluate `re_core` `.ko` / `.sys` driver facets for GPL-symbol & high-privilege API policies. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `kpd_core.bundle/2` checksums and emit `kpd_core.kg_triples/1`. |
| `run-pipeline <MANIFEST>` | Run end-to-end IoC DAG, mirror, dataclass, shift-left, driver, and bundle pipeline. |
