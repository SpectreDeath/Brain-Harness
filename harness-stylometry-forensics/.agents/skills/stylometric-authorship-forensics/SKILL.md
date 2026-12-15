---
name: stylometric-authorship-forensics
description: Extract habitual linguistic fingerprints, rank candidate authors via Kilgariff Chi-squared and Craig Zeta lexicons, track mid-document shifts with Rolling Delta, and verify claimed authorship via the seeded Impostors Method. Do not use for binary disassembly or active network reconnaissance.
---

# Stylometric Authorship Forensics

`stylometric-authorship-forensics` isolates habitual syntactic, punctuation, and lexical frequency patterns that are difficult for writers to counterfeit, providing deterministic, probabilistic authorship comparison and verification without heavy NLP runtime dependencies.

```
[1. Linguistic Fingerprint] ──► [2. Chi-Squared & Zeta Contrast] ──► [3. Rolling Delta Shift Scan] ──► [4. Seeded Impostors Gate] ──► [5. Sealed KG Export]
```

See [CARD.md](CARD.md) for the companion summary card, CLI surface, and verification checklist.

---

## 1. Linguistic Fingerprint Extraction

Extract syntactic cadence, Type-Token Ratio, passive/active voice ratios, clause density, punctuation sparks per 1k characters, and Mendenhall's Breadth (word-length distribution 1..20):

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py fingerprint fixtures/sample_suspect.txt
```

> **Completion gate**: Sealed `stylo_core.envelope/1` emitted with `ev:<sha256>` provenance and sample-size warning if `<150` tokens.

## 2. Candidate Author Ranking & Craig's Zeta Contrast

Compare an unknown sample against candidate author corpora using Kilgariff's symmetric Chi-squared distance on joint Most Frequent Words (MFWs), fingerprint cosine similarity, and Craig's Zeta preferred/avoided lexical markers:

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py compare-authors fixtures/sample_suspect.txt --candidates-json fixtures/candidates.json
```

> **Completion gate**: Ranked candidate list with `chi_squared_distance`, `confidence_margin`, and top Zeta contrastive markers emitted.

## 3. Rolling Delta Mid-Document Shift Detection

Slide a bounded token window across a document to measure stylistic volatility and detect sudden shifts between candidate profiles (ghostwriting or collaborative handoffs):

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py rolling-delta fixtures/sample_suspect.txt --candidates-json fixtures/candidates.json --window-size 45 --step 20
```

> **Completion gate**: Per-window distance series, volatility standard deviation, and `shift_events` emitted with explicit coverage declaration.

## 4. Seeded Impostors Verification

Run deterministic bootstrapped MFW distance comparisons against a real reference pool of impostor corpora (never fabricated dummy vocabularies):

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py verify-impostors fixtures/sample_suspect.txt --suspect author_mercer --candidates-json fixtures/candidates.json --impostors-json fixtures/impostors.json
```

> **Completion gate**: Win-rate confidence and `verified` flag emitted with explicit seed, iteration count, and impostor pool size.

## 5. End-to-End Bundle & Knowledge Graph Export

Run the unified forensic pipeline and emit `stylo_core.bundle/2` (`stylob:<sha256>`) and `stylo_core.kg_triples/1`:

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py run-pipeline fixtures/stylo_manifest.json --detail complete
```

## Anti-Patterns

- **Definitive Attribution Overclaiming** — Presenting Chi-squared or Impostors scores as legal proof of authorship rather than probabilistic evidence bounded by corpus size.
- **Dummy Impostor Placeholders** — Running Impostors verification against synthetic/hardcoded vocabularies instead of real reference corpora.
- **Unbounded Windowing** — Sliding token windows over multi-megabyte corpora without `Budgets.max_windows` truncation guards.
