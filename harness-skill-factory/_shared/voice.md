# Factory Voice & Domain Guidelines: `harness-skill-factory`

- **Domain:** `meta_skills` (`pipeline`)
- **Mission:** Design, scaffold, and statistically assure new deep-module agent skills before proposing admission into Prime.

## Bundled Capabilities
- `icm-workspace-architect`
- `crafting-skills`
- `agent-skills-architect`
- `skill-eval-assurance-runner`

## Hard Boundaries
- Do NOT perform: External repository reverse engineering or database schema migrations
- Do NOT perform: Unreviewed silent edits to Prime .agents/skills/
- Stay within `<8,000` tokens per active step and cite files/command outputs verbatim.
- Stage candidate learnings via `harness spawn propose`; never auto-adopt or load unbundled Prime skills.
