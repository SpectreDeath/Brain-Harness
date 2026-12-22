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
- **De-scoped manufactured-verification residuals (known-open, accepted for Chunk 6 close-out — NOT fixed):**
  - `media_mind_forge` (`plugins/memory_and_epistemics/media_mind_forge/engine/distillation.py`): non-empty `video_id`/`source_url` returns hardcoded KIs with invented timestamps; `distill_epistemic_models` returns hardcoded epistemic models/heuristics without grounding input.
  - `rea_mobile_firmware` (`plugins/security_and_forensics/rea_mobile_firmware/engine/firmware.py`): failing `binwalk` still returns `status: "ok"` with claimed version; parsed lines use `confidence: 1.0`; `extract()` without `unblob` returns fabricated partition and `482` files.
  - `ontology_spider` (`src/harness/services/ontology_spider.py`): empty vault still reports `gruber_coherence: 1.0`; unknown entities are excluded from the verification-rate denominator (verified + unknown can rate `1.0`).
  - External-hash audit aggregate (`src/harness/services/storage/isnad_hash.py`): `UNVERIFIED_EXTERNAL_HASH` is counted in no audit bucket (total counts include it, buckets sum lower).
  - `vault_contradiction` (`src/harness/services/storage/vault_contradiction.py`): antinomy path still emits `confidence: 0.88`; lifecycle apply defaults Yes and writes edges at `1.0`.
  - Swarm consensus / CISC (`src/harness/agent/swarm/consensus.py`): decisions still manufacture `APPROVED` / winners at `0.0` confidence; CISC softmax winner returns `0.5` and CISC linear winner returns `1.0`.
  - `paperless_ngx` RAG (`src/harness/services/paperless_ngx/rag.py:56`): returns `confidence: 0.8` with zero citations and a simulated answer.
  - `codebase_context` governor (`src/harness/services/codebase_context/governor.py`): `verify_partitioning` passes on mere `AGENTS.md` existence; hardcoded `duration_ms` telemetry.
  - **SECURITY-RELEVANT — `creator` `trusted=True` defaults:** `src/harness/creator/dynamic/builder.py:41`, `src/harness/creator/creator.py:180`, and `src/harness/creator/dynamic/plugin.py:34` default `trusted: bool = True` — omitting `trusted` executes raw code in-process.
  - `skill_pipeline` (`src/harness/services/skill_pipeline.py:147`): non-bool stage result coerces to `passed=True`.
  - Model-default class: `McpSecurityCheckData` (all-True/`passed`/`1.0` on `{}`), `MatchResultData` (`calibrated_confident=True`/`0.85` with zero recommendations), `KiCandidateData` (invented claims/confidence `0.9`), and broader `Field(default=True)` / `default="ok"` population.
  - Other heuristic confidence constants carried as known-open: `vault_backfill`, `mantis` keyword verdicts, and `agent_supervisor` tally.
- **Prime spawner scope (§D `#50`):** `harness spawn` scaffolds from a closed template catalog; generated child harnesses are **scaffolds** requiring domain-specific implementation and behavioral testing before claiming production readiness.

## Commit Discipline (Standing Rule, 2026-12-22)

- **One commit per brief item, push once at the end, subject names the item.** Executor commits per item so verification runs commit-by-commit and a bad item reverts cleanly on its own. Single-item briefs are unchanged.
- **Chunk 6 de-scope tests intentionally NOT restored (re-verified 2026-12-22 in `tests/test_ontology_spider_service.py`):**
  - `len(rec_res["answers"]) >= 30` stays `>= 1` because strict local-hash verification (`#48`) rejects bare flags and `UNVERIFIED_EXTERNAL_HASH` entries; live vault query returns **`7`** verified answers.
  - `PluginValidator.validate_sync(..., dry_run=True)` stays `dry_run=False` because under deny-by-default host allowlisting (`#46`), `VenvExecutor` tries to `pip install ontology-spider>=0.2.0` from PyPI and fails (`No matching distribution found`; local-only package).
