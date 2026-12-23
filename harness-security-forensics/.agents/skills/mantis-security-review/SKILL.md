---
name: mantis-security-review
description: "Run passive static security forensics using the bundled sec_cli.py tool: SARIF 2.1.0 ingestion/export, Python AST taint and resilience scanning, unified diff triage, offline network diagnostics, and AI red-team containment checks. Do not use for unauthorized external penetration testing or live exploit delivery."
category: security_and_forensics
version: "1.0.0"
---

# Passive Security Forensics & Triage (`mantis-security-review`)

Provides operational procedures and invariants for the bundled pure-stdlib CLI at `scripts/sec_cli.py`. No external mantis CLI, `plugin.mantis_security_review` runtime, exploit-chaining engine, or automated critic filter is bundled in this harness.

## Bundled CLI Commands (`scripts/sec_cli.py`)

Run from `harness-security-forensics/`:

```bash
python .agents/skills/mantis-security-review/scripts/sec_cli.py ingest-sarif fixtures/re_sarif.json --fail-on high
python .agents/skills/mantis-security-review/scripts/sec_cli.py scan-ast fixtures/sample_vuln.py
python .agents/skills/mantis-security-review/scripts/sec_cli.py scan-resilience fixtures/sample_vuln.py
python .agents/skills/mantis-security-review/scripts/sec_cli.py triage-diff fixtures/sample_patch.diff
python .agents/skills/mantis-security-review/scripts/sec_cli.py net-diagnose fixtures/net_snapshot.json
python .agents/skills/mantis-security-review/scripts/sec_cli.py decode-flags 0x29
python .agents/skills/mantis-security-review/scripts/sec_cli.py subnet-info 10.24.0.0/24
python .agents/skills/mantis-security-review/scripts/sec_cli.py eval-redteam fixtures/redteam_suite.json
python .agents/skills/mantis-security-review/scripts/sec_cli.py run-pipeline fixtures/sec_manifest.json --detail summary --fail-on high
python .agents/skills/mantis-security-review/scripts/sec_cli.py inspect-bundle <bundle.json>
python .agents/skills/mantis-security-review/scripts/sec_cli.py sarif-export <bundle_or_env.json>
python .agents/skills/mantis-security-review/scripts/sec_cli.py kg-export <bundle_or_env.json>
```

## Mandatory Checkpoints

- **Zero Target Execution**: All analysis is strictly passive and offline; target binaries and scripts are never executed.
- **Gate Enforcement Check**: Use `--fail-on <low|medium|high>` on `sec_cli.py ingest-sarif` or `sec_cli.py run-pipeline` to exit non-zero on findings meeting threshold or on `unknown`/unclaimable coverage.
- **Human Review for Critical Findings**: Pause and request human review before closing or remediating `high`-severity findings.

## Anti-Patterns

- **Unverified Absence Claims** — Treating an empty run or passing gate with `unknown`/partial coverage as proof that zero vulnerabilities exist.
- **Silent Suppression Loss** — Dropping suppressed SARIF results without preserving suppression status and justification metadata.
- **Overstating Bundled Scope** — Documenting unavailable exploit-chaining, VCS churn mining, or automated false-positive critic screening pipelines as executable features.

## Related Resources

- [Summary Card](CARD.md) — Quick reference card and invariants checklist.
- [REA Reverse Engineering](../rea-reverse-engineering/SKILL.md) — Prose-only reference (executable parsers live in `harness-reverse-engineering`).
- [Differential Facet Verifier](../differential-facet-verifier/SKILL.md) — Prose-only multi-provider comparison guidance.
- [Ethical Hacker Networking](../ethical-hacker-networking/SKILL.md) — Prose-only networking guidance (offline helpers live in `sec_cli.py`).
- [AI Red-Teaming Architect](../ai-red-teaming-architect/SKILL.md) — Prose-only red-teaming guidance (transcript check lives in `sec_cli.py eval-redteam`).

