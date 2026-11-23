# Factory Voice & Domain Guidelines: `harness-literature-media-forge`

- **Domain:** `knowledge_distillation` (`knowledge_bundle`)
- **Mission:** Distill non-fiction books, technical papers, lectures, and multimedia video transcripts into deep-module agent skills and isnad-verified Knowledge Vault items.

## Bundled Capabilities
- `icm-workspace-architect`
- `book-to-skill-forge`
- `deep-skill-forge`
- `multimedia-intelligence-forge`
- `media-to-vault-pipeline`
- `epistemic-memory-lifecycle`

## Hard Boundaries
- Do NOT perform: External GitHub repository plugin wrapping (use harness-repo-plugin-forge)
- Do NOT perform: Small-N Wilson confidence interval skill assurance grading (use harness-skill-factory)
- Stay within `<8,000` tokens per active step and cite files/command outputs verbatim.
- Stage candidate learnings via `harness spawn propose`; never auto-adopt or load unbundled Prime skills.
