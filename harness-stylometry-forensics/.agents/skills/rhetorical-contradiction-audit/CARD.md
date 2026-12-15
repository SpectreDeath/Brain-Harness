# Skill Summary Card: `rhetorical-contradiction-audit`

```
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL:       rhetorical-contradiction-audit                          │
│ Category:    linguistic_and_stylometric_forensics                    │
│ Invocation:  python ../stylometric-authorship-forensics/scripts/stylo_cli.py │
│ Triggers:    "rhetoric", "deception", "qualifiers", "denials",       │
│              "contradiction", "hallucination", "consistency"         │
│ Version:     1.0.0                                                   │
│ Requires:    "stylometric-authorship-forensics"                      │
│ Provides:    "rhetoric_logic"                                        │
├──────────────────────────────────────────────────────────────────────┤
│ Target:      Detect emphatic qualifiers, non-contracted denials,     │
│              risk lexicons, synthetic repetition & claim conflicts.  │
└──────────────────────────────────────────────────────────────────────┘
```

## Audit Stages Matrix

| Stage | Signal / Check | Primary Artifact | Completion Gate |
|---|---|---|---|
| **1. Diversity & Repetition** | TTR & synthetic repetition score | `rhetoric_logic` | Metrics bounded `[0, 1]` |
| **2. Deception Tells** | Emphatic qualifiers & non-contracted denials | `emphatic_qualifiers` | Matched phrases listed |
| **3. Risk Lexicons** | Dehumanizing & distancing term screening | `risk_lexicon_hits` | Category matches reported |
| **4. Claim Contradictions** | Bounded pairwise negation/antonym/state check | `contradictions` | `CoverageDeclaration` truthful |

## Mandatory Invariants Checklist

- [ ] **Bounded Claim Pairs**: Cap extracted claims at `Budgets.max_claims` and report `truncated=true` if exceeded.
- [ ] **Delegate Formal Logic**: Forward formal symbolic/SHACL consistency to `harness-ontology-spider`.
