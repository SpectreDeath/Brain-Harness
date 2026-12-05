---
name: sample-guardrail-skill
description: Verify skill card ASCII compliance and negative boundaries deterministically. Do not use for runtime execution.
---

# sample-guardrail-skill

## Scope & Negative Boundaries

- Do not use this skill to modify Prime workspace configuration files.
- Never omit failing assertions or bypass schema checks.

## Steps

1. Validate `SKILL.md` frontmatter and description cap.
2. Emit deterministic evidence envelope.
