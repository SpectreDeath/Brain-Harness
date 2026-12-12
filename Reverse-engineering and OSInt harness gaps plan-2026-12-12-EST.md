# Reverse-engineering and OSInt harness gaps — status refresh, 2026-12-12 EST

Supersedes [Reverse-engineering and OSInt harness gaps plan-2026-12-04-EST.md](Reverse-engineering%20and%20OSInt%20harness%20gaps%20plan-2026-12-04-EST.md),
which is left unchanged. That plan was written against the Prime staging trees (21 trees, Wave 1
not yet pushed). This repo now holds 26 harnesses on `spawned-harnesses`, so most items have moved.

How this was checked: files in `d:\GitHub\harnesses` were read directly and the strict doc audit was
run per tree. Claims about Prime (`Brain Harness`) come from the 2026-12-04 plan and are **not**
verifiable from this workspace; they are marked as such.

## 1. Closed — verified in this repo

| Old item | What the repo shows now |
|---|---|
| A: CARD gate fails 17 of 21 trees | Strict `_tools/audit_docs.py` passes in all 26 trees (CI job "Doc Bundle Audit" runs it with no warn-only list). |
| B.1: bundle missing skills | `harness-reverse-engineering` bundles `crafting-skills`; the ledger skill's CARD now requires only `epistemic-isnad-audit`, which is bundled. |
| B.2: `dock.yaml` pinned to a venv path | Both RE and OSInt `dock.yaml` files call bare `python`. |
| B.3: stage contracts were boilerplate | All three RE `stages/*/CONTEXT.md` name real REA / ROL / facet / Isnad commands, inputs, outputs, and a pass/fail check. |
| B.4: use cases do not exercise the core skill | `docs/USE_CASES.md` Scenarios 1–2 run `rea_toolkit_engine.py inspect`, `rol_engine.py verify --check-owners --strict`, `facet_engine.py verify`, and `isnad_audit.py verify`. |
| B.6: empty `_templates/` | No `_templates/` directory exists in RE. |
| C: OSInt tree not materialized | `harness-osint` exists with all six blueprint skills, and its CARDs declare "none (self-contained)" for the old `agent_reach` / `service.skill_knowledge_graph` dependencies. |
| A.3: audit script lacks dependency check | All 26 copies of `_tools/audit_docs.py` contain `_check_card_requires`, including RE's. |

Correction to my 2026-12-12 chat assessment: I first reported B.3 and B.4 as only partly done. That
came from a keyword count that searched for the wrong terms. Reading the files shows them done.

## 2. Closed in this pass

1. **OSInt passive vs. CloakBrowser scope line (C.3).** Added `## Scope Notes` to [harness-osint/README.md](harness-osint/README.md) defining Tier 1 public web APIs and offline parsers as the default and Tier 2 CloakBrowser (`agent-reach-browser-bridge`) as an explicit, read-only opt-in for rendering public JS pages (no logins, CAPTCHA solving, or access-control bypasses).
2. **RE ↔ OSInt manual handoff (C.5).** Added `## Reverse-Engineering Handoff` to [harness-osint/README.md](harness-osint/README.md) and `## OSInt Handoff` to [harness-reverse-engineering/README.md](harness-reverse-engineering/README.md). Testing `osint_triage.py run-case` (`case_bundle.json`, `case:59ce20ca6881d63...`) against `rol_engine.py ingest` confirmed there is no automated cross-ingest (`rol_engine.py` requires `harness.services.reconstruction_obligation` from Prime, and the catalog defines no typed edge between the two harnesses), so the handoff is documented explicitly as a manual SHA-256 + `ev:<sha256>` / `case:` citation bridge.
3. **Prime CARD-gate & RE service backport spec (A.1 / A.3).** Added Sections 5 and 6 to [cards/benchmarks/prime_backport_spec.md](cards/benchmarks/prime_backport_spec.md) covering CARD `Requires:` scoping (from the 2026-12-04 plan), the 22/3/1 `_tools/audit_docs.py` hash split in this repo, and the newly observed RE skill-script Prime import gap.
4. **Verified invariance & doc parity.** Strict `_tools/audit_docs.py` passes across all `26/26` harnesses (`0` failures), `build-cards --verify` passes (`26/26`), and `build-landscape` confirms [catalog.json](catalog.json) and [cards/landscape_graph.json](cards/landscape_graph.json) are unchanged.

## 3. Still open

1. **Prime's CARD gate scoping (A.1).** The gate lives in `Brain Harness` and cannot be edited from
   here. The proposed fix is written up in
   [cards/benchmarks/prime_backport_spec.md](cards/benchmarks/prime_backport_spec.md) (section 5).
2. **OSInt seeded KIs are not vetted.** The OSInt README lists six KIs with no role column; two sit in
   `agent_orchestration` / `data_structures`. Re-running the domain query needs Prime. RE's README
   already labels its two data-engineering items as graph bridges.
3. **`audit_docs.py` has three variants in this repo.** 22 trees share one hash. `harness-ml-ops`,
   `harness-portal-hub`, and `harness-interface-studio` share a second (they carry the extended
   `VALID_PORTS`). `harness-electronics-lab` has a third. All three variants still run the dependency
   check, so this is not a correctness gap today, but a future port change has to touch more than one
   script.
4. **No typed handoff edge between OSInt and RE.** The catalog has no `harness-osint` ↔
   `harness-reverse-engineering` connection, and neither microkernel delegates to the other. The
   README paragraphs added in section 2 document a manual handoff only. Adding delegation routes is
   the fleet-map item B1; it was not done because microkernel edits can move the 34-scenario
   benchmark.
5. **Reverse-engineering skill scripts rely on missing Prime services.** Testing `rol_engine.py ingest`,
   `facet_engine.py --help`, and `rea_toolkit_engine.py inspect` showed `rol_engine.py` and
   `facet_engine.py` import `harness.services.reconstruction_obligation` / `harness.services.differential_facet`
   (absent from the local `Brain Harness` checkout on `spawned-harnesses`), causing 10/120 tests in
   `harness-reverse-engineering/tests` to fail (while `binary_forensics.py inspect` and `test_re_core.py`
   pass cleanly). Recorded in [cards/benchmarks/prime_backport_spec.md](cards/benchmarks/prime_backport_spec.md) (section 6).
