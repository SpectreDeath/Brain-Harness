# Architecture — `skf_core`

`_tools/skf_core` provides a pure-stdlib skill engineering and assurance seam for `harness-skill-factory` with zero third-party runtime dependencies and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `skf_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `skill_linter.py`: validates `SKILL.md` YAML frontmatter, `CTX-R44` 240-char description limit, 500-line cap, explicit negative boundaries, and `CARD.md` ASCII pipe formatting.
   - `wilson_assurance.py`: computes exact 95% Wilson binomial confidence intervals and checks baseline-to-candidate uplift assurance gates.
   - `skill_scaffolder.py`: deterministically renders dry-run `SKILL.md` + `CARD.md` drafts in memory without touching Prime.
3. **Bundles & Pipeline (`skf_bundle.py`, `pipeline.py`)**: tamper-evident `skf_core.bundle/2` (`skfb:<sha256>`) packing and `skf_core.kg_triples/1` export.
