---
name: rhetorical-contradiction-audit
description: Audit text for deceptive rhetorical synthesis markers (emphatic qualifiers, non-contracted denials, low lexical diversity, synthetic repetitiveness, risk/distancing lexicons) and round-robin claim contradictions. Do not use for formal SWI-Prolog ontology closures.
---

# Rhetorical & Claim Contradiction Audit

`rhetorical-contradiction-audit` detects behavioral rhetoric anomalies and internal self-contradictions across claims in prose, briefings, and agent transcripts using bounded pure-stdlib lexical and structural rules.

```
[1. Lexical & Repetition Metrics] ──► [2. Qualifier & Denial Scan] ──► [3. Risk Lexicon Screening] ──► [4. Round-Robin Claim Contradictions]
```

See [CARD.md](CARD.md) for the summary card and verification checklist.

---

## 1. Rhetorical & Logical Consistency Audit

Evaluate Type-Token Ratio, synthetic repetitiveness, 25 emphatic qualifiers, 15 non-contracted denials, dehumanizing/distancing risk lexicons, and round-robin pairwise claim contradictions (direct negation, opposite-term pairs, and completion-state conflicts):

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py audit-rhetoric fixtures/sample_watermarked.txt
```

> **Completion gate**: Sealed `stylo_core.envelope/1` (`facet="rhetoric_logic"`) with bounded `claims_analyzed` coverage and explicit contradiction evidence strings.

## Anti-Patterns

- **Unbounded Pairwise Claim Loops** — Comparing all sentence pairs on huge documents without enforcing `Budgets.max_claims` and setting `truncated=true` when capped.
- **Confusing Rhetoric Signals with Formal Proofs** — Treating rhetorical qualifiers or lexical antonyms as formal logical unsatisfiability (delegate formal `.dialog` / SHACL reasoning to `harness-ontology-spider`).
