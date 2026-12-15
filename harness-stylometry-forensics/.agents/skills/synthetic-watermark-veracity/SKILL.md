---
name: synthetic-watermark-veracity
description: Detect invisible Unicode steganographic markers, compute function-word Z-score watermark signals, score epistemic veracity via Shannon entropy, sentence burstiness, and trigram vault containment (NTS), and check model-family signature cosine similarity (SDA). Do not use for binary YARA malware scanning.
---

# Synthetic Watermark & Epistemic Veracity Forensics

`synthetic-watermark-veracity` audits text artifacts for hidden Unicode watermarks, statistical token-frequency skew, low-entropy/low-burstiness synthetic prose signatures, and model-family feature vector proximity.

```
[1. Invisible Unicode Scan] ──► [2. Token Z-Score & Letter Skew] ──► [3. Entropy & Burstiness NTS] ──► [4. SDA Model-Family Cosine]
```

See [CARD.md](CARD.md) for the summary card and verification checklist.

---

## 1. Watermark Pulse Scan

Inspect text for 18 zero-width, directional override, and BOM Unicode markers alongside common function-token Z-scores and English letter-frequency deviations:

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py scan-watermarks fixtures/sample_watermarked.txt
```

> **Completion gate**: Exact byte/character offsets for any invisible markers plus heuristic Z-score confidence sealed into `stylo_core.envelope/1`.

## 2. Epistemic Veracity & SDA Model-Origin Audit

Compute Shannon entropy, sentence-length burstiness, trigram containment against reference synthetic vault texts, Normalized Trust Score (NTS `0..100`), and cosine similarity against `signatures.json` model-family feature vectors:

```bash
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py audit-veracity fixtures/sample_suspect.txt --vault-json fixtures/vault_samples.json --signatures-json fixtures/signatures.json
```

> **Completion gate**: NTS classification (`Grounded Human Content`, `Indeterminate`, or `Synthetic Hazard`) and explicit limitations emitted when vault/signatures are absent.

## Anti-Patterns

- **Treating Z-Score Heuristics as Proof** — Statistical function-word Z-scores are weak heuristics unless paired with deterministic invisible Unicode markers or corroborated stylometric evidence.
- **Silent Missing Vaults** — Failing to record an explicit limitation when `vault_samples.json` or `signatures.json` is omitted.
