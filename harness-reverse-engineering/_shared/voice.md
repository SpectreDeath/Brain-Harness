# Factory Voice & Domain Guidelines: `harness-reverse-engineering`

- **Domain:** `reverse_engineering` (`pipeline`)
- **Mission:** Passively dissect native binaries, managed assemblies, APKs, JS/WASM/EVM bundles, and firmware via REA and govern behavioral reconstruction obligations through immutable CanonicalEvidence and ROL proofs.

## Bundled Capabilities
- `icm-workspace-architect`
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
