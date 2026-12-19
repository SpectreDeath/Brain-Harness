# CLI Reference: `harness-agent-reliability`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/agentic-reliability-harness/scripts/rel_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `calibrate <CAL_JSON>` | Compute ECE, Brier decomposition, selectivity curve & ASPEST confidence band. |
| `audit-uncertainty <UNC_JSON>` | Run 3-layer logit margin, rollout agreement, and overconfidence claim interception. |
| `paired-ttest <REG_JSON>` | Compute paired t-test statistic and `UPLIFT`/`NEUTRAL`/`REGRESSION` verdict. |
| `classify-retry <SPEC_JSON>` | Classify failure retry eligibility (`RETRY_BACKOFF`, `HALT_NON_RETRYABLE`, `HALT_SAFETY_REFUSAL`) and audit fail-closed traces. |
| `aa-keep-gate <KEEP_JSON>` | Gate candidate promotion using an A/A-calibrated noise floor, unanimity, and fresh confirmation. |
| `audit-independence <AUDIT_JSON>` | Audit verifier independence classes, provider correlation, artifact digests & result confirmation status. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `rel_core.bundle/2` checksums and emit `rel_core.kg_triples/1`. |
| `run-pipeline <MANIFEST>` | Run end-to-end calibration, uncertainty, paired regression, and release-gate pipeline. |
