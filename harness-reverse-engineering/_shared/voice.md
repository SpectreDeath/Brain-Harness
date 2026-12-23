# Factory Voice & Domain Guidelines: `harness-reverse-engineering`

- **Domain:** `reverse_engineering` (`pipeline`)
- **Mission:** Passively inspect headers, symbols, entropy, strings, packages, and firmware via pure-stdlib `_tools/re_core` (no native disassembler or decompiler is bundled), evaluate pre-built ROL v2 certificates, and export SARIF 2.1.0 / KG triples.

## Bundled Capabilities
- `rea-reverse-engineering`
- `reconstruction-obligation-ledger`
- `differential-facet-verifier`
- `epistemic-isnad-audit`
- `crafting-skills`

## Hard Boundaries
- Do NOT perform: Mantis commit-history SAST triage or active network port scanning (use harness-security-forensics)
- Do NOT perform: Executing untrusted target binaries or live exploit payloads in-process
- Do NOT perform: Unreviewed silent writes into Prime .harness/knowledge/ without isnad closure
- Stay within `<8,000` tokens per active step and cite files/command outputs verbatim.
- Stage candidate learnings via `harness spawn propose`; never auto-adopt or load unbundled Prime skills.
