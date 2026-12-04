# Reverse-engineering and OSInt harness gaps plan — 2026-12-04 EST

Headline first: the biggest gap is systemic, not specific to these two trees.
The CARD dependency gate in current main fails 17 of the 21 staged trees,
including reverse-engineering — and OSInt would fail it on day one. Fix the
gate's scope before materializing anything else, or every new tree ships
failing its own audit.

Verified firsthand on this box, 2026-12-04: the 17/21 count was re-run with
the gate's own parser logic (`_check_card_requires` in
`src/harness/services/harness_spawner/_doc_templates.py`, mirrored in
`doc_bundle.py:259`); the RE and OSInt CARD `Requires:` lines were read
directly; `dock.yaml`, the three stage contracts, and `USE_CASES.md` were
read directly. Counts below are from those reads, not from the earlier
analysis pass.

## How to use this plan

Three shortlists, one pick per shortlist (checkpoint rule: never more than
8 items in a list). Pick one item from each, in order A → B → C: the gate
decision in A changes what B and C have to do. Everything here is laptop
work — no provider key on this box, and the staged trees live here, not on
the laptop, so do not edit `~/workspace/spawned-harnesses-stage/` from the
laptop side; re-materialize or copy the fixed trees after the Wave 1 push
decision.

Caveat carried forward: the Wave 1 push to `spawned-harnesses` still has
not landed (branch still at `c1fa37b`, Dec 3 check), and its docs digests
do not reproduce. Any fix applied to a staged tree changes that tree's
digest — apply B's fixes before retrying the push, or re-materialize after.

## Shortlist A — The systemic CARD gate (pick 1)

1. **Scope the gate: skill deps vs service/bridge/module refs.** The
   parser treats every quoted `Requires:` value as a bundlable skill name,
   but the 17 failing trees include values that can never be bundled:
   `harness.services.paperless_ngx` (data-lakehouse), `brain_bridge` /
   `orca_bridge` (mind-artifact-miner, repo-plugin-forge, swarm),
   `garf_reporting_pipeline` / `bigquery_augmented_analytics`
   (data-lakehouse), `agent_reach` and `service.skill_knowledge_graph`
   (OSInt, see C). Decide: the gate checks only names that exist as skills
   in Prime; anything else must be declared as a service/bridge dependency
   in a separate CARD field the gate ignores. One-line rule, in
   `doc_bundle.py` and `_doc_templates.py`, plus a test.
2. **Bundle the genuinely missing skills instead.** Where the dep is a
   real skill that exists in Prime (`crafting-skills`,
   `adversarial-agent-verifier`, `deep-skill-forge`,
   `epistemic-memory-lifecycle`, `deep-repo-auditor`, …), bundle it into
   the tree. This is the bigger job — it touches most of the 17 trees —
   and it is the alternative to item 1, not an addition: pick scoping or
   bundling as the default, and handle the exceptions the other way.
3. **Fix the audit-script version skew.** Reverse-engineering's
   `_tools/audit_docs.py` is an older version without the dependency
   check, so it prints a pass while the current gate fails the same tree.
   Re-materialize the audit script from current main into all 21 staged
   trees (or record which trees carry which script version) so a local
   pass means the same thing as the gate's pass.
4. **Re-run the gate across all 21 and record the new count.** After the
   item picked above, run `validate_harness_docs` (or the `_tools`
   audit) per tree and record pass/fail per tree. The 17/21 baseline for
   comparison: only cloud-k8s, kernel-plugin-dev, memory-graph, and
   self-evolution pass today; the other 17 fail.

## Shortlist B — Reverse-engineering tree (pick 1)

Evidence: `~/workspace/spawned-harnesses-stage/harness-reverse-engineering/`
— 5 skills present with real scripts, 9-file doc bundle complete, CLI
seams real. Its CARD deps, read directly: `epistemic-isnad-audit`
requires `crafting-skills`; `reconstruction-obligation-ledger` requires
`adversarial-agent-verifier` and `deep-skill-forge`.

1. **Bundle the three missing skills (or apply A's decision).**
   `crafting-skills`, `adversarial-agent-verifier`, `deep-skill-forge`
   are all real Prime skills; bundling closes the tree's own gate failure.
   If A picked scoping instead, confirm these three are skill-class deps
   and bundle them anyway — they are not services.
2. **Unpin `dock.yaml` from this box's venv path.** All four entrypoints
   (`validate`, `audit-docs`, `icm-audit`, `icm-links`) call
   `/home/hatch/workspace/bh-dock-venv/bin/python` — the tree cannot run
   on the laptop or a fresh checkout. Use bare `python` plus the
   scrubbed-env PATH fix already on main (BH `72e6b2f`: unresolved
   `sys.executable` parent).
3. **Rewrite the three stage contracts with real RE content.** All three
   (`stages/01_research`, `02_draft`, `03_delivery` `CONTEXT.md`) are
   identical boilerplate — "transform according to factory voice", no
   mention of `rea inspect`, the obligation ledger, or facet verification.
   Each stage should name its RE step, its inputs, and its check.
4. **Make the use cases exercise the core skill.** `docs/USE_CASES.md`
   mentions `harness rea inspect` once, in a trigger line; every
   scenario's pass/fail check is only `harness icm audit`, `icm links`,
   and `audit-docs`. Add one scenario that runs `harness rea inspect` on
   a sample target and one that drives the obligation ledger, with the
   commands in the pass/fail check.
5. **Re-vet the seeded KIs.** Three of the six seeded knowledge items
   are off-domain (two data-engineering, one infrastructure) — the
   cluster query leaks. Re-run the query for this tree's domain and
   replace the three, or record why they stay.
6. **Small cleanups.** `_templates/` is empty (seed it or drop the dir);
   the tree digest bakes in a `/tmp` path (re-materialize so the digest
   is path-independent).

## Shortlist C — OSInt materialization (pick 1)

Evidence: the blueprint is real and registered on main Dec 3
(`137907c`, `src/harness/services/harness_spawner/_blueprint_catalog.py`,
`CanonicalSpec(name="harness-osint", domain="open_source_intelligence",
tier=2, icm_form="record_library")`, six skills:
`icm-workspace-architect`, `agent-reach-browser-bridge`,
`discovery-index-scout`, `youtube-transcript-fetcher`,
`structured-data-scout`, `epistemic-isnad-audit`). No tree exists — it
was never selected in Waves 1–4 and nothing is materialized. Its
out-of-scope already points at reverse-engineering for binary disassembly.

CARD deps read directly from Prime's `.agents/skills/`:
`agent-reach-browser-bridge` requires `agent_reach` (a service) and
`integration_and_io`; `discovery-index-scout` requires
`service.skill_knowledge_graph` (a service key); `structured-data-scout`
and `epistemic-isnad-audit` require `crafting-skills`;
`icm-workspace-architect` and `youtube-transcript-fetcher` declare none.

1. **Decide the gate question before materializing.** With A's decision
   in hand, rewrite or scope the two unbundlable CARD fields
   (`agent_reach`, `service.skill_knowledge_graph`) so the tree does not
   fail its own docs audit on day one. Do not materialize first and fix
   the gate after.
2. **Materialize the tree.** Nine-file doc bundle, `record_library` ICM
   layout (copy the shape from `harness-security-forensics`), current
   audit script (see A.3), the six skills, and a digest. Present it as
   dock-linked to Prime, not standalone: the transcript fetcher, browser
   bridge, and discovery scout all need Prime services to run.
3. **Settle the scope line.** The mission says "passive" investigations,
   but the browser-bridge skill runs anti-fingerprint CloakBrowser
   sessions. One line in the README: in scope or out.
4. **Seed the KIs, vetted.** Run the query for
   `open_source_intelligence` and vet the list before adopting — the
   reverse-engineering leak (B.5) shows the query over-admits.
5. **Wire the RE ↔ OSInt handoff.** One-way today: OSInt's out-of-scope
   points at reverse-engineering, but reverse-engineering never mentions
   OSInt. One paragraph in each README: an OSInt finding (evidence bundle)
   can feed the obligation ledger; a binary goes the other way. Their
   evidence formats are compatible in principle; nothing wires the
   handoff yet.

## What is fine, no action needed

- Reverse-engineering: all five skills present with real scripts, CLI
  seams real, nine-file doc bundle complete.
- OSInt blueprint: mission, six skills, use cases, and out-of-scope are
  coherent; tier 2 and `record_library` fit the domain.
- The Wave 1 staging itself is intact (21 trees); this plan does not
  change the push decision, only what should be fixed before it.
