# CLI Reference — `skf_cli.py`

Entrypoint: `.agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py`

## Subcommands

- `run-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — lint skill directory, evaluate Wilson 95% uplift, generate dry-run scaffold draft, and pack `skf_core.bundle/2`.
- `compile-corpus <manifest> [--detail auto|summary|complete] [-o FILE]` — compile a declared text corpus into a sealed candidate skill proposal (never active, never self-promoting) and pack `skf_core.bundle/2` + `skf_core.kg_triples/1`.
- `lint-skill <skill_dir>` — validate `SKILL.md` and `CARD.md` structure and budgets.
- `wilson-eval --skill NAME --baseline-passed N --baseline-total N --candidate-passed N --candidate-total N` — compute Wilson 95% CIs and uplift gate pass/fail.
- `scaffold-dryrun <spec_file>` — render deterministic `SKILL.md` and `CARD.md` drafts without disk mutation.
- `inspect-bundle <bundle_file>` — verify `skf_core.bundle/2` and nested `ev:<sha256>` checksums.
- `kg-export <bundle_file>` — emit `skf_core.kg_triples/1` triples for downstream KG fusion.
