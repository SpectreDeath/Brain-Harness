# Confidence intervals in the ontology — subjective-logic proposal

Drafted 2026-12-13. Status: implemented (canonical `_compose/opinions.py`, mirrored in `osint_core`/`kg_core`/`ont_core`/`portal_core`, wired across `_compose/decision_engine.py`, `_compose/snap_memory.py`, `_compose/recipe_registry.py`, and `_compose/dashboard.py`). Origin: a noisy input
channel (autocorrect substituting words) made the general problem visible —
the system constantly interprets, matches, and concludes under uncertainty,
but records only point scores. A point score hides how much evidence stands
behind it. This proposal captures one process for representing uncertainty
as an interval, and embeds it wherever the fleet already scores confidence,
so it replicates instead of being reinvented per harness.

## The problem with point scores

Case entities carry confidences like 0.95 and 0.50. Subject-1 at 0.95 rests on
five independent institutional matches plus co-authorship. A hypothetical
0.95 from a single strong match would display identically. Subject-3's Registry-1
link at 0.50 rests on a company name and an address; the number cannot say
"wide open, dig here." Everywhere the fleet scores — ACH hypotheses, entity
resolution, answerability, recipe promotion, snap episodes — the same
blindness applies: the score does not carry its own evidence depth.

## The mechanism: subjective-logic opinions

An opinion is a tuple **(b, d, u, a)**: belief, disbelief, uncertainty,
base rate, with b + d + u = 1. Uncertainty is uncommitted mass from lack of
evidence. The confidence interval falls out directly:

- **Interval:** [b, b + u] — belief is the floor, belief + uncertainty the ceiling.
- **Projected probability:** p = b + a·u, for places that need one number.
- **Evidence form:** from r supporting and s opposing observations,
  b = r/(r+s+W), d = s/(r+s+W), u = W/(r+s+W), with prior weight W = 2
  unless a domain argues otherwise.
- An opinion maps to a Beta distribution; u is its width. u = 0 is a plain
  probability. u = 1 is complete ignorance, projecting to the base rate.

This is Dempster-Shafer belief/plausibility with a base rate and a usable
operator algebra. It is not fuzzy logic: fuzzy membership is degree of
truth of a vague predicate ("tall to degree 0.7"); an opinion is degree of
belief that a crisp fact holds. Our facts are crisp; our evidence is thin.
That is the second problem, not the first.

## Why it fits this system

- **ACH already produces the inputs.** Consistent captures are r,
  inconsistent captures are s. Subject-1 H1 (5 consistent, 1 inconsistent) becomes
  b = 5/8, d = 1/8, u = 2/8 — interval [0.625, 0.875]. Thin-evidence
  hypotheses stay visibly wide instead of scoring a misleading midpoint.
- **3-valued epistemics already declared.** OSInt's invariant separates
  verified, inferred, and unknown. Opinions are that invariant made numeric:
  belief, disbelief, uncertainty.
- **Isnad lineage becomes discounting.** Subjective logic has a trust
  discounting operator: an opinion from a source is discounted by trust in
  that source. Chain-of-custody and source independence (already computed
  in case bundles as effective sources) plug straight in.
- **Fusion matches the architecture.** Independent sources fuse cumulatively
  (uncertainty shrinks); dependent sources fuse by averaging (it does not).
  Knowledge-graph triple fusion across harnesses is exactly the independent
  case; repeated captures from one source are the dependent case.
- **Chains compose.** Conjunction of step opinions gives a DAG path opinion,
  so a synthesized recipe carries an end-to-end confidence interval, not
  just a valid/invalid stamp.

## Where it embeds — replication surfaces

One shared pure-stdlib module (working name `_compose/opinions.py`, or Prime
equivalent) so every harness computes intervals identically. No new
dependencies; the math is rational arithmetic on four floats.

1. **OSInt cases.** Entity confidence and ACH hypothesis scores become
   opinions with evidence counts stored beside them. Migration: existing
   point scores convert with their known counts where recorded; where counts
   are unknown, u starts wide rather than pretending depth.
2. **Ontology-Spider assertions.** Assertions carry opinions; query answers
   return intervals. The answerability gate thresholds on the interval:
   allow when the lower bound clears, refuse when the upper bound fails,
   and surface the middle as explicitly uncertain instead of forcing a call.
3. **Knowledge-graph fusion.** The same triple arriving from multiple
   harnesses fuses cumulatively; provenance (which harness, which capture)
   is kept so dependence can be detected and averaging used instead.
4. **Recipe governance.** Promotion requires the interval lower bound above
   threshold, not a point score. Freshness decay widens u over time since
   last live verification, so staleness is visible in the number itself.
   Episode promotion inherits the episode's opinion.
5. **Snap memory.** Each chain pattern accumulates success/failure counts
   across episodes; routing prefers narrow, high intervals over wide ones
   with the same midpoint.
6. **Portal-hub kinetic gate.** Action proposals carry opinions; the gate
   allows on lower bound, denies on upper bound, routes the middle to the
   Approval Inbox. Refusal propagation already works this way qualitatively;
   this makes it quantitative.
7. **Noisy input interpretation.** Goal prompts and dashboard input are
   interpreted under uncertainty (autocorrect, typos, ambiguity). When the
   interpretation interval is wide, the system shows its reading and asks;
   when narrow, it proceeds and states the reading. This is the originating
   example and the cheapest surface to trial.

## The process, captured for replication

Any harness adopting confidence intervals follows the same steps:

1. Identify the scored claim (entity identity, assertion, hypothesis,
   recipe, action, interpretation).
2. Count evidence as r/s with source independence assessed first —
   dependent observations are discounted or averaged, never counted twice.
3. Compute the opinion with W = 2 unless the domain documents another prior.
4. Store the full opinion plus evidence counts and provenance. Never store
   only the projected probability; collapsing to a point in storage destroys
   the information the interval exists to carry.
5. Display as an interval [b, b+u] with the projected probability secondary.
6. Gate on bounds, not midpoints: lower bound to allow, upper bound to
   refuse, middle to a human or an explicit uncertain state.
7. On new evidence, fuse — do not overwrite. The opinion's history is the
   audit trail.

Guardrails: pure stdlib; opinions serialize in existing envelope/bundle
shapes as an additive field; every surface ships with tests reproducing
hand-computed opinions from known counts; dashboard shows interval bars,
not bare percentages.

## Suggested sequencing

Pick 1 from each shortlist.

### Shortlist A — first surface

- A1. OSInt ACH + entity opinions (inputs already counted; smallest change).
- A2. Answerability gate intervals (visible behaviour change, contained scope).
- A3. Noisy-input interpretation in the dashboard (cheapest trial, daily payoff).

### Shortlist B — composition

- B1. Knowledge-graph cumulative fusion across harnesses.
- B2. Recipe governance promotion/decay on intervals.
- B3. Snap-memory routing preference by interval width.

## Research references — what to read, what to skip

For the implementing agent: these are reference, not required reading. Read
only the parts named; the rest will fill context without changing the build.

- **Subjective Knowledge Graphs** (Navarrete & Vallecillo) —
  https://congresosnew.lcc.uma.es/projects/res_cosca/2021-navarrete-edoc-c.pdf
  Read: abstract and the opinion definition (b, d, u, a) in the introduction.
  Skip: graph-database implementation and consensus mechanics.
- **Subjective Logic overview** —
  https://en.bayesianstatistics.com/Subjective_Logic
  Read: opinion representation, projected probability, Beta-distribution
  mapping, operator list. Skip: history and application catalogue.
- **Evidence-count form** (b = r/(r+s+W) etc.) — worked example in
  https://educationaldatamining.org/edm2026/proceedings/2026.EDM.full-papers.153/index.html
  Read: section 3.2.2 only. Skip: the learner-model domain material.
- **P-SHIQ(D) probabilistic OWL** —
  http://ftp.informatik.rwth-aachen.de/Publications/CEUR-WS/Vol-432/owled2008eu_submission_32.pdf
  Read: conditional constraints (D|C)[l, u] only, as evidence that interval
  axioms are established in the literature. Skip: reasoning formalism; we
  are not adopting probabilistic description logic.
- **Dempster-Shafer for ABox inconsistencies** —
  https://www.academia.edu/671924/Using_the_Dempster_Shafer_theory_of_evidence_to_resolve_ABox_inconsistencies
  Skim: introduction, for the belief/plausibility interval framing. Skip:
  the fusion-scenario specifics.
- **Uncertainty vs vagueness** (why fuzzy is the wrong tool here) —
  https://iris.cnr.it/retrieve/47e6cb93-1a1c-4bc8-8a46-26b3e4756fa2/prod_160994-doc_129544.pdf
  Read: section 2 basics only. Skip: the language-by-language survey.

Nothing in this proposal is applied. Each shortlist pick becomes its own
plan before implementation.
