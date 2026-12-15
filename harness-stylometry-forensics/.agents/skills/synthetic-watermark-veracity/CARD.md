# Skill Summary Card: `synthetic-watermark-veracity`

```
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL:       synthetic-watermark-veracity                            │
│ Category:    linguistic_and_stylometric_forensics                    │
│ Invocation:  python ../stylometric-authorship-forensics/scripts/stylo_cli.py │
│ Triggers:    "watermark", "zero-width", "unicode", "entropy",        │
│              "burstiness", "trust score", "synthetic", "sda"         │
│ Version:     1.0.0                                                   │
│ Requires:    "stylometric-authorship-forensics"                      │
│ Provides:    "watermarks", "veracity"                                │
├──────────────────────────────────────────────────────────────────────┤
│ Target:      Detect invisible Unicode markers, token Z-score skew,   │
│              entropy/burstiness Normalized Trust Score (NTS), and    │
│              SDA model-family cosine similarity.                     │
└──────────────────────────────────────────────────────────────────────┘
```

## Audit Pipeline Matrix

| Stage | Metric / Signal | Primary Artifact | Completion Gate |
|---|---|---|---|
| **1. Invisible Scan** | 18 zero-width & bidi Unicode codepoints | `detected_markers` | Offsets and codepoints reported |
| **2. Statistical Skew** | Function-word Z-scores & letter deviations | `z_score_analysis` | Heuristic status classified |
| **3. NTS Veracity** | Shannon entropy + burstiness + trigram vault | `trust_score` | NTS `0..100` & penalties emitted |
| **4. SDA Origin** | Feature-word cosine similarity (`>=80%` gate) | `model_origin` | `Unknown` when below threshold |

## Mandatory Invariants Checklist

- [ ] **Separate Deterministic vs Heuristic**: Distinguish exact Unicode marker hits from statistical Z-score guesses.
- [ ] **Explicit Limitations**: Record missing vault or signature inputs in `envelope.limitations`.
