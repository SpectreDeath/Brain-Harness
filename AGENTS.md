# Harness — Agent Coding Standards

> Full rulebook (`Rules 1–59`): read [Agent Coding Invariants](docs/reference/agent-invariants.md) on demand when authoring plugins, skills, CLI commands, subprocess sandboxes, Knowledge Vault items, or Windows runner scripts.

## Core Architecture Rules

1. **Everything is a plugin.** Register models, tools, storage, and agent loops into the IoC container; never hardcode features into the kernel.
2. **Service keys are typed.** Use `ServiceKey[T]` (`context.provide(key, instance)`, `context.require(key)`, `context.optional(key)`), typed `@runtime_checkable` protocols, and non-invasive adapters (`Rule 19`, `Rule 58`).
3. **Plugins declare dependencies & export singletons.** Subclass `HarnessPlugin`, declare `provides` and `requires`, and export `plugin = MyPlugin()` (`Rule 3`, `Rule 45`). Untrusted external plugins stay subprocess-isolated and lazily staged (`Rules 5, 7`).
4. **Events are append-only & ReAct steps are transactional.** Never mutate the event log; execute tool calls inside `async with context.transaction()` with rollback on error (`Rules 4, 8`).
5. **Single-source Click consolidation & clean data models.** Declare each Click group once (`Rule 6`); use `@dataclass(slots=True, frozen=True)` for immutable value types (`Rule 12`).
6. **Lean context files & verify before editing.** Keep root instruction files under 150 lines (`Rule 11`), inspect DAG seams before editing (`Rule 13`), run in-flight lint/tests (`Rule 16`), and drain subprocess pipes inside `finally` (`Rules 14, 53`).

## Quick Start & Developer Loop

- **Install**: `uv pip install -e ".[dev]"`
- **Test (Targeted)**: `.\.venv\Scripts\python.exe -m pytest tests/test_<module>.py -v` (or `-k "<pattern>"` on PowerShell; `Rule 30`)
- **Test (Full unit)**: `.\.venv\Scripts\python.exe -m pytest -m "unit" -q --timeout=60`
- **Lint & Format**: `.\.venv\Scripts\ruff.exe check .` and `.\.venv\Scripts\ruff.exe format --check ...`
- **Context Lint & Sync**: `.\.venv\Scripts\harness.exe context lint --root .` and `.\.venv\Scripts\harness.exe context sync --root .`
- **Knowledge Vault Sync**: `.\.venv\Scripts\harness.exe knowledge sync --strict`

## Negative Boundaries & Windows Guardrails

- **What NOT to Touch**: Never manually edit `.pytest_cache/`, `src/harness/ui/static/`, or persistent SQLite memory stores without transactions.
- **Dependency & Security Guardrails**: Never add `pyproject.toml` dependencies without approval; never push or run `git reset --hard` / `git clean -fd`; never pass tokens via shell interpolation (`Rule 15`).
- **Windows PowerShell Rules**: Set `PYTHONIOENCODING=utf-8` (`Rule 23`), never use bare `>` redirects for machine-parsed logs (`Rule 26`), write multi-line Python to scratch files instead of inline `-c` (`Rule 29`), and use relative links (no workspace file URIs) in docs (`Rule 47`).

## Code Style & Layout

- Python ≥ 3.10 (`|` unions, typed public functions, `structlog`, `pydantic`, `async`/`await`).
- Tests in `tests/` (`test_kernel_*`, `test_service_*`, `test_plugin_*`, `test_command_*`, `test_agent_*`, `test_ingestion_*`) marked with `@pytest.mark.unit`, `@pytest.mark.integration`, or `@pytest.mark.slow`.
- Layout: `src/harness/` (`kernel`, `events`, `plugins`, `ingestion`, `services`, `agent`, `creator`, `commands`, `bridges`, `mcp`, `ui`), `plugins/`, `docs/`, `.agents/skills/`, `.harness/`.

## Operational Honesty Notes (Chunk 6)

- **Plan archive disposition (§C `#39`):** Existing historical docs and `.harness/knowledge/` records are **retained in place (kept)** rather than deleted, because no verified external Drive backup covers all historical files.
- **Macro listing (§D `#43`):** Macro discovery/clustering surfaces (`services/skills.py`, `commands/garf.py`) are **plan/listing-only** — they do not execute multi-step macro pipelines directly; no constant synergy score is claimed as live execution evidence.
- **Reflection epistemic status (§D `#47`):** Heuristic/keyword reflection outputs without attached primary evidence are **unverified** (`confidence=0.0`); `ReflectionScope.min_confidence` remains **`0.80` (fail-closed)** including when `scope=None`, so default-scope distillation intentionally yields `0` heuristics until real evidence-grounded confidence scoring is implemented (de-scoped).
- **Adjacent heuristic confidence residuals (§D `#48` de-scoped):** Remaining canned confidence constants in `vault_backfill`, `paperless` RAG, `KiCandidateData`, `MatchResultData`, `mantis` keyword verdicts, and `agent_supervisor` tally are carried as **de-scoped residuals** — treat them as unverified heuristics, not calibrated probabilities. Core manufactured-verification defects (`media_mind_forge`, `webwright` reflection, `rea_mobile_firmware`, `ontology_spider` empty-vault audit, `isnad_hash` external-hash format, `vault_contradiction` auto-apply `0.95`, `KnowledgeEdge` default `1.0`, `swarm` consensus missing-confidence `1.0`) are fixed fail-closed.
- **Prime spawner scope (§D `#50`):** `harness spawn` scaffolds from a closed template catalog; generated child harnesses are **scaffolds** requiring domain-specific implementation and behavioral testing before claiming production readiness.
