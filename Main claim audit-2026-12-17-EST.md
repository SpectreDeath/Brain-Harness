# Main claim-vs-code audit — 2026-12-17

Head: 6c912e7f (main, dependabot merges 2026-12-16). Read-only; detached
worktree ~/workspace/bh-main-audit, clean after. Method: 5 parallel area
groups (architecture/CLI, skills/macros/creator, vault/reflection,
spawner/dock/gates/CI, tests/dead code); README/USER_MANUAL/CONTEXT-MAP
claims vs code, live CLI invocations, unit suite run as CI runs it.
Same standard as the fleet claim audit (spawned-harnesses, same day).

## Headline

**The skeleton is real and the counts are exact; the two headline user
journeys are not.** Kernel, lifecycle, event bus, CLI surface (47 groups
+ 10 commands, 332 Click nodes), control-room routes, MCP stdio,
ingestion fetchers, skill graph, vault structure (393 KIs exact), dock
security core, and the test suite (9 failed / 2273 passed / 90 skipped /
888 deselected — identical to baseline, all 9 environmental) are genuine.
But `harness agent run` always runs a stub LLM that fabricates success,
"sandboxed isolation by default" is self-declared trust plus a same-user
subprocess, reflection is 5 canned keyword heuristics stamped VERIFIED,
macro-capabilities cannot execute, and at least one certifying gate
(`harness gate`) fabricates its metrics outright. Same pattern as the
fleet: understood the idea, built a different thing, labelled it the
right thing — concentrated in the assurance layer, not the calculators.

Per-area verdicts: architecture/CLI **mismatch** (agent, sandbox,
bridges); skills/macros/creator **mismatch** (no macro runner, fail-open
verdicts); vault/reflection **mismatch** (VERIFIED-by-default, canned
reflection; structure sound); spawner/dock/gates **mismatch** (gate
fabrication, decorative probe/budgets; dock core sound); tests **minor
gaps** (real suite, 90 permanently-skipped, gate excludes 27%).

## Ranked mismatches by severity

1. **Fabricated success in headline paths** — `agent run` hard-wires
   `FallbackLLM` returning constant "FINAL ANSWER: Task completed
   successfully…" (`commands/agent.py:10-44`); no CLI option reaches the
   real LiteLLMService. Live: "Analyze open ports" → completed, exit 0,
   nothing scanned. Same stub in control room (`commands/runtime.py:263`).
   Flywheel bridge executor fabricates `{"status":"ok","result":"Executed
   skill…"}` executing nothing (`bridges/flywheel.py:94-100`).
   `harness gate evaluate` reports 100.0% PASS with constant metrics:
   typecheck passes if pyproject.toml exists, coverage 100% if a test
   file exists, live-boot verified if scripts/ exists, MCP security
   all-True inspecting a nonexistent path; exits 0 even on FAIL
   (`.agents/skills/ai-native-harness-engineer/scripts/ai_native_harness.py`).
2. **Sandbox trust is self-declared** — an untrusted plugin file executes
   in-process if its own AST contains `trusted = True`
   (`plugins/loader.py:371-419`); manifest `trusted:true` +
   `isolation:"in_process"` self-grants (141/153 manifests trusted, 90
   in-process). Subprocess = same user, full FS, cooperative socket
   monkeypatch; RLIMIT path dead (env vars never set). WASM/Docker fail
   open to subprocess with a warning; wasmtime in no dependency set, zero
   plugins use wasm/docker. Claim: "guarantees strict isolation"
   (USER_MANUAL:910), "sub-millisecond cold starts" (README:25).
   Credit: ZIP extraction genuinely hardened; container executor properly
   locked down, just never selected.
3. **Reflection mechanizes phantom citations** — 5 extractors map single
   keywords to pre-written heuristics at hardcoded 92–99% confidence,
   stamped VERIFIED unconditionally (`extractors.py`, `distiller.py:47`).
   Observed: a file saying "we discussed the cli briefly" produced a 99%
   VERIFIED KI asserting a claim nowhere in the source. Harvests an
   external IDE's transcripts, not harness sessions. No runtime/schedule
   caller; CI "Continuous Knowledge Distillation" is
   `continue-on-error` + `--no-commit` — writes nothing, failures ignored.
   Daemon overwrites same-day KIs every cycle; worker unpacks lifecycle
   dict as tuple, always logs promoted=8/demoted=7.
4. **VERIFIED is the schema default** — claim confidence defaults 1.0,
   `verified=True`, isnad status `"VERIFIED"` (`models.py:30,34,67`).
   Vault: 246/393 explicit VERIFIED, 147 no status, 122 zero claims,
   26/568 claims with evidence. `verify_isnad_integrity` checks only
   lineage URI existence, invents VERIFIED for claimless items, CLI exits
   0 on failure. Hash audit: 22 local matches of 633 entries; 68
   "VERIFIED_EXTERNAL" (any 64-hex accepted), 303 missing-hash, 234
   unverified; gating test asserts incompleteness (`missing > 0`).
   Citation sample: 1/15 items fully resolvable in-repo; 258/414 lineage
   nodes absent, 73 absolute paths on author's machine. Read-back injects
   KI titles only (first line of summary), keyword substring retrieval
   dressed as "semantic", no relevance floor; success = LLM emitted
   "FINAL ANSWER:", credited to all retrieved KIs. 370/393 never retrieved.
5. **Macro-capabilities cannot run; "discovered" means authored** — no
   runner iterates a macro pipeline; listing/planning only, confirmed.
   23 caps = 11 hardcoded patterns + 12 f-string templates (every cluster
   ≥2 yields a "capability"); some labelled autonomous with
   connectedness 0.0; synergy_score constant 0.85; "zero hallucination
   drift", "Cryptographic isnād hash chain" with no crypto in path.
   Only 3/11 canonical pipelines have drivers for every constituent;
   40/119 skills have no scripts at all. Graph edges: 1003 dependency
   mentions scraped by regex, 721 (72%) dangling prose tokens, reported
   as "Relation Edges". Clustering: label propagation sold as
   "Leiden/Louvain… modularity" (USER_MANUAL:705), cohesion floored at
   10% (11/20 clusters exactly 10%, raw 0.0 included).
6. **Fail-open verdicts everywhere** — `skills check-chain` on two fake
   skills → FEASIBLE; nonsense task → 46.7% confidence plan injected into
   ReAct prompt (confidence floored, empty match defaults to two skills);
   no-op driver (25/79 resolved drivers have no `__main__`) → COMPLETED;
   5-line stub SKILL.md → validate PASS; context lint passes empty dir
   ("0 checks", exit 0; "3 checks" counts budget files present, script
   check inert without root package.json, drift check needs literal
   marker); knowledge sync `--strict` passes missing/empty vault and
   mutates vault metadata on read (30 files, edges 399→509 on a copy);
   spawner probe gate never runs via CLI (probe_fn never passed; live
   spawn trial.passed=true, 0 tokens, nothing running), budgets enforced
   only in a function nothing calls, CLI depth caller-asserted;
   dock manifest quoted `"false"` parses as True for write/push/shell
   (verified live), empty procedure succeeds, permissions.read decorative,
   no subprocess timeout.
7. **Bridges: two of three are fakes** — Memtext never imports Memtext;
   in-memory list, creates ~/.harness/memory and never writes;
   "persistent/immutable ledger" dies with process. Flywheel fabricates
   (see 1). Em-Cubed genuinely binds if sibling repo found. `bridge list`
   "✓ connected" = path exists. Swarm: not in default plugins, no CLI,
   UI returns status ready / coordinator_available false.
8. **Wiring gaps under real components** — default runtime enables
   41/160 plugins; 118 `plugin.*` inert by name-prefix convention;
   30/49 command modules bypass the IoC kernel entirely; event log is a
   10k ring buffer persisted only for `harness run` ("immutable audit
   log" empty for agent/ui/mcp); `harness watch` crashes live
   (TypeError, wrong kwarg) and the comment daemon is orphaned;
   ingestion entrypoints harvested from ≤20 files but sandbox loads one
   guessed file — README's own requests example shape is unreachable;
   `plugin add` downloads + writes manifest, never registers/enables/
   smoke-tests, and mutates local source trees; control room serves
   embedded static HTML (React frontend source-only, dist absent, never
   built), no auth on ingest/enable/agent routes (safe only on
   127.0.0.1); MCP stdio real but HTTP transport unreachable, protocol
   negotiation ignored; creator synthesis has no LLM call ("LLM-driven"
   claim), archetype stubs return status ok, synthesize returns ok even
   when validation invalid; skills create emits non-runnable declaration,
   overwrites existing skill unconditionally.
9. **Test/gate honesty gaps** — 67 AgentWikis tests gated on
   `D:\AgentWikis` (never run in CI); ~23 Ontology-Spider tests skip
   without external engine; unit gate excludes 888 unmarked tests (27%),
   no conftest auto-marking; 8/9 baseline failures non-hermetic (proxy
   env, checkout dirname); magika missing dep degrades silently to
   ok/0; coverage XML produced, no fail-under, never uploaded;
   ruff select E9/F minus unused (line-length unenforced); mypy
   kernel-only (clean, verified; full src 142 errors/62 files — scope
   honest by omission, step name inflates); 25% of tests are
   decomposition/structural checks; tools/registry.py 333 lines vs ≤200
   Rule-11, unguarded. Sound: 3,233 tests, ~4.7 asserts/test, zero
   vacuous asserts, mocks in 37/428 files, headline areas behaviorally
   covered, zero duplicate modules, zero TODO/FIXME, ruff clean.

## Patterns

- **Assurance layer fabricates; calculators are real.** Kernel, graph,
  vault structure, dock core, CLI, counts (152 plugins, 696 entrypoints,
  119 skills/154 nodes, 393 KIs, 47 groups — all exact) hold up. What
  fails is everything that certifies: gate, VERIFIED stamps, reflection,
  probe/budgets, confidence floors, cohesion floors, synergy constants.
- **Floors and defaults point the wrong way.** Confidence, cohesion,
  synergy, verified, trusted, feasible, PASS — every default resolves to
  the flattering value. Empty input succeeds across lint, sync, gate,
  check-chain, validate, dock procedures.
- **Docstrings admit what README denies.** FallbackLLM "stub",
  bridge_runner cooperative-network admission, Em-Cubed "stub mode",
  dock ADR "not a sandbox" — the honest text exists in-tree; the
  headline layer never got reconciled with it.
- **Template vocabulary over hand-grown cores** (same as fleet):
  Leiden/Louvain, semantic, immutable, enterprise-grade, battle-tested,
  blank cognitive canvas, reflection of your brain, high-performance
  (no benchmarks), Python 3.10+ badge vs requires >=3.11, static
  "3130+ tests passed" badge, hardcoded counts that will drift.
- **Prime is not exempt from the fleet pattern** — it is the source of
  it: spawner template gates (audit_docs denylist, identical
  microkernel-check/audit-docs steps, icm-* Prime imports) are generated
  here and inherited fleet-wide.

## Sound, for the record

Kernel IoC/lifecycle/event bus; CLI surface and counts; control-room
routes live-wired to real state; MCP stdio; ingestion fetch breadth;
ZIP hardening; container executor lockdown; skill graph built and used
(routing, prereq closure, anti-pattern gate); single-skill execution
where drivers exist; vault structure/graph derivation/skill lineage
(18/18 targets real); dock approval/drift/shell-default/workdir
confinement; spawner depth caps, materialized core standalone,
verified-KI blueprint filter, proposer real code failing closed
(no production caller — plumbing-level confirmed); test suite depth;
ruff/format/mypy-kernel as far as they go.

## Fix order

1. **Make certification able to fail** — gate runs real checks or is
   deleted; VERIFIED stops being a default; reflection stamps carry
   evidence or UNVERIFIED; empty input fails closed in lint/sync/
   check-chain/validate/dock; exit codes non-zero on failure.
2. **Wire or relabel the headline journeys** — real LLM reachable from
   `agent run` or README says stub; sandbox trust requires user
   allowlist/signature, WASM/docker downgrade is an error not a warning;
   bridges labelled stub where stub; watch fixed or removed.
3. **Reflection honesty** — extractors emit candidates with source
   quotes checked against source text, confidence derived not hardcoded;
   CI distillation either commits and can fail, or is renamed.
4. **Macro execution or macro honesty** — a pipeline runner, or docs say
   plan-only; templated caps labelled templated; floors removed from
   confidence/cohesion/synergy; graph edges counted only when resolved.
5. **Counts derived, badges generated** — README/manual numbers from a
   gate, Python version corrected; hype pass aligning README with the
   docstrings that already tell the truth.
