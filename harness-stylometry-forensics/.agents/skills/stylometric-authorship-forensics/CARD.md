# Skill Summary Card: `stylometric-authorship-forensics`

```
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL:       stylometric-authorship-forensics                        │
│ Category:    linguistic_and_stylometric_forensics                    │
│ Invocation:  python scripts/stylo_cli.py                             │
│ Triggers:    "stylometry", "authorship", "rolling delta",            │
│              "impostors", "zeta", "mendenhall", "fingerprint"        │
│ Version:     1.0.0                                                   │
│ Requires:    "icm-workspace-architect"                               │
│ Provides:    "stylo_core.envelope/1", "stylo_core.bundle/2",         │
│              "stylo_core.kg_triples/1"                               │
├──────────────────────────────────────────────────────────────────────┤
│ Target:      Probabilistic authorship attribution, Rolling Delta     │
│              shift detection, Craig Zeta contrast, and seeded        │
│              Impostors verification using pure stdlib Python.        │
└──────────────────────────────────────────────────────────────────────┘
```

## Task Loop Matrix

| Stage | Objective | Primary Artifact | Completion Gate |
|---|---|---|---|
| **1. Fingerprint** | Extract syntactic, punctuation & Mendenhall metrics | `stylo_core.envelope/1` | Envelope sealed with `ev:<sha256>` |
| **2. Contrast** | Rank candidates via Chi-squared & Zeta lexicon | `stylometry` facet | Margin and contrastive markers reported |
| **3. Rolling Delta** | Detect mid-document authorship shifts | `shift_events` | Window coverage & volatility recorded |
| **4. Impostors** | Bootstrap MFW verification against real pool | `impostors_verification` | Seeded win-rate emitted |
| **5. Seal & Export** | Pack `stylob:<sha256>` bundle & `kg_triples/1` | `stylo_core.kg_triples/1` | Checksums verified cleanly |

## Mandatory Invariants Checklist

- [ ] **Probabilistic Attribution Only**: Report confidence margins and sample token counts; never claim certainty on short `<150`-token texts.
- [ ] **Real Reference Corpora**: Refuse empty or placeholder impostor/candidate pools via `TargetFailure("selection")`.
- [ ] **Zero External Downloads**: Operate 100% offline with pure Python stdlib.
