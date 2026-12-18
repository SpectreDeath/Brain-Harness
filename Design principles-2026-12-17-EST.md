# Design principles — 2026-12-17 EST

These are the design preferences stated by the project's author across
its development, codified after the 2026-12-17 claim audits found them
mentioned but not followed. Each principle carries a mechanical check:
a principle without a check is a wish. Work that violates a principle
does not merge until the violation is fixed or the principle is amended
here, deliberately, by the author.

## 1. Simplicity unless a real limitation is hit

Keep it simple; complexity must be earned by a demonstrated limitation,
not anticipated. No capability is declared before it is needed and
built. Deferred items stay deferred until their trigger fires.

Check: every declared capability maps to runnable code and a test.
Declared-but-absent capabilities fail audit. Counts are derived from
code, never hand-maintained literals.

## 2. Real tools, real code, documentation from real output

A tool exists only when real code does the thing. Documentation is
written after the tool runs, from its actual output. No claim without
code; no "verified" without a round-trip against the real thing
(fixture server, temp store, loopback endpoint, real data).

Check: audit mechanically cross-checks documented commands and claims
against code and test contact. A documented command that does not
exist, or claims contact it does not make, fails.

## 3. Data lives where it lives; connect, don't copy

Data is edited in place by its owning tool, under custody. The hub
connects data, tools, agents, and devices through bound connections
(probe, discover, bind, adapt, verify, serve, health); consumers
reference connections, never raw paths, never copies. See the hub
connection tools instructions.

Check: recipes and harnesses run on real data with zero copied
evidence; receipts cite connection name + content hashes.

## 4. Manifest data is parsed, never executed

Declarations, manifests, cards, and dock files are data. Trust is never
self-declared: code does not gain privilege by asserting it in its own
metadata. Execution surfaces are explicit, bounded, and gated.

Check: no in-process execution based on self-declared trust; shell
execution off by default and only through approved manifests; string
"false" never parses as true anywhere.

## 5. No new third-party dependencies without approval

Stdlib first. A dependency is an explicit decision, pinned, isolated
behind an interface. Claimed runtimes (WASM, drivers, engines) must be
present in the dependency set or the claim is removed.

Check: dependency diffs require approval; CI installs from the lockfile
only; no unpinned git dependencies; claimed components verified
importable in CI.

## 6. Quiet Prime; growth in the minis

Prime (main) changes little. Its purpose is spawning mini harnesses
that connect together. Templates Prime exports must embody these
principles, because the fleet inherits whatever the template does —
including its failure modes.

Check: spawner template gates pass the same claim audit as the fleet;
a template that certifies without contact is a Prime bug, fixed in
Prime first.

## 7. Confidence intervals; gate on bounds

Uncertainty is represented as subjective-logic opinions and intervals,
never point scores floored to flatter. VERIFIED is earned by evidence,
never a schema default. Gates route on interval width: wide intervals
go to a human.

Check: no default verified/confidence=1.0 in schemas; no floored
positive metrics; empty input fails closed, never scores perfect.

## 8. Certification must be able to fail

Every gate, audit, lint, and receipt must demonstrably fail on bad
input. Agreement among descriptions is not evidence; only contact
with the real thing is. Independent check means independent: the
executor never ticks its own verification box.

Check: each gate has a negative test (bad input in, failure out).
Empty manifests, empty docs, empty suites, missing vaults fail.
Receipts state what was actually verified, in those words.

## 9. Fail closed

Unknown, empty, drifted, expired, or undeclared means stop with a
reason — never succeed with a demo ID, a default, or a silent zero.
Heuristics are labeled heuristics, with wide intervals.

Check: fail-open paths found in audit are defects with the same
severity as wrong results.

## 10. Investigation material never enters the repository

Case material, corpora, captures, subject names with findings, and
derived investigation artifacts live outside GitHub. Only generic
engineering crosses: plans, gap analyses, and code written so they
stand without naming subjects.

Check: pre-push scan for subject names and case identifiers in docs,
fixtures, and tests; generic labels (Subject-1, Case-A) in examples.

## How this document is used

- New work cites the principles it touches; reviewers (human or model)
  check the mechanical tests, not the prose.
- The claim audits re-run against these principles; a principle whose
  check cannot be mechanized gets a check designed or is amended.
- Amendments are deliberate and dated. Silence is not amendment.
