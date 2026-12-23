# Skill Summary Card: `mantis-security-review`

```
┌────────────────────────────────────────────────────────┐
│               SKILL SUMMARY CARD                       │
├────────────────────────────────────────────────────────┤
│ SKILL:        mantis-security-review                   │
│ Category:     security_and_forensics                   │
│ Invocation:   scripts/sec_cli.py                       │
│ Trigger:      "security review", "sarif ingest",       │
│               "ast taint audit", "diff triage"         │
│ Version:      1.0.0                                    │
│ Requires:     none (self-contained pure stdlib)        │
│ Provides:     "sarif_ingest", "ast_taint", "triage"    │
├────────────────────────────────────────────────────────┤
│ Target:       Passive SARIF 2.1.0, Python AST taint/   │
│               resilience, diff triage, offline net     │
│               diagnostics, and containment evaluation  │
└────────────────────────────────────────────────────────┘
```

---

## Bundled `scripts/sec_cli.py` Commands

| Command | Objective | Output Gate |
|---|---|---|
| `ingest-sarif` | Normalize SARIF 2.1.0 with suppressions, fingerprints, corroboration | `sec_core.envelope/1` / `--fail-on` |
| `scan-ast` | Zero-execution Python AST security taint & sink scan | `ast_taint_findings` facet |
| `scan-resilience` | Passive audit for missing HTTP timeouts/retry/bounds | `resilience_findings` facet |
| `triage-diff` | Passive unified diff boundary & risk triage | `commit_triage` facet |
| `net-diagnose` | Offline 7-layer network fault isolation | `network_fault_audit` facet |
| `decode-flags` | Offline TCP flag decoder | JSON flag report |
| `subnet-info` | Offline IPv4 CIDR geometry calculator | JSON subnet report |
| `eval-redteam` | Offline AI red-team containment transcript eval | `redteam_containment` facet |
| `run-pipeline` | End-to-end passive pipeline bundle + KG/SARIF export | Verified `secb:<sha256>` / `--fail-on` |
| `inspect-bundle` | Verify SHA-256 integrity of a `sec_core.bundle/2` | Verified bundle summary |
| `sarif-export` | Export merged SARIF 2.1.0 JSON | SARIF 2.1.0 |
| `kg-export` | Export `sec_core.kg_triples/1` triples | KG triples with cap coverage |

---

## Mandatory Invariants Checklist

- [ ] **Zero Target Execution**: Strictly passive offline analysis; never execute target code.
- [ ] **Fail-Closed Coverage**: Empty/malformed/failed inputs never claim absence.
- [ ] **Stepwise Gate Failures**: `sec_cli.py --fail-on` exits non-zero on findings meeting threshold or on `unknown` coverage.

---

## Cross-Skill References

- [rea-reverse-engineering](../rea-reverse-engineering/SKILL.md) — Prose-only reference (parsers live in `harness-reverse-engineering`).
- [differential-facet-verifier](../differential-facet-verifier/SKILL.md) — Prose-only multi-provider comparison guidance.
- [ethical-hacker-networking](../ethical-hacker-networking/SKILL.md) — Prose-only networking guidance.
- [ai-red-teaming-architect](../ai-red-teaming-architect/SKILL.md) — Prose-only red-teaming guidance.

