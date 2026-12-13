# Amendment draft — ACH counts are not raw r/s

Independent check of the subjective-logic proposal (b1e37e3), run against
the six Drive-mirror case bundles on 2026-12-13. Headline: the mechanism
holds, but "consistent captures are r, inconsistent captures are s" is too
raw to implement as written. Three corrections before any A1 build:

## 1. The ACH score already weights inconsistency double

Weighted score = consistent − 2 × inconsistent in all six bundles
(Subject-2 5/1 → +3, Subject-1 4/1 → +2, Subject-3 and Subject-4 3/1 → +1,
Subject-5 3/0 → +3, Subject-6 2/1 → 0). Feeding raw counts into
b = r/(r+s+W) silently drops that weighting, so the opinion would not
reproduce the judgment the ACH matrix already encodes. Decide explicitly:
either r/s carry the weights (r = consistent, s = 2 × inconsistent), or
the opinion replaces the weighted score and the change is documented as
a scoring change, not a format change.

## 2. ACH rows are keyword captures, not independent observations

Subject-2's five "consistent" rows are capture files scored by keyword
rationale (support_keyword:dennis subject_2, etc.), and his one "inconsistent"
row is the identity-caveat file itself (contradict_keyword:unconfirmed) —
a meta-artifact that is stale since the Dec 10 corroboration. The five
institutional matches behind the 0.95 entity confidence are a different
five from the five consistent captures; the proposal's opening lets them
blur. Before conversion: exclude meta/caveat rows, assess independence
per row (proposal step 2 already says this — A1 must enforce it, not
assume the matrix did), and keep entity-identity opinions separate from
hypothesis opinions. They are different claims with different evidence.

## 3. Worked table — what raw conversion would actually produce

W = 2, projected probability at base rate a = 0.5 (the proposal does not
name a base rate; A1 must, per claim type):

| Case | H1 r/s | Interval | Projected | Entity confidence (Drive mirror) |
|---|---|---|---|---|
| Subject-2 | 5/1 | [0.625, 0.875] | 0.750 | 0.95 |
| Subject-1 | 4/1 | [0.571, 0.857] | 0.714 | 0.95 |
| Subject-3 | 3/1 | [0.500, 0.833] | 0.667 | 0.50 (pre-merge, stale) |
| Subject-4 | 3/1 | [0.500, 0.833] | 0.667 | 0.50 (pre-merge, stale) |
| Subject-5 | 3/0 | [0.600, 1.000] | 0.800 | 0.90 |
| Subject-6 | 2/1 | [0.400, 0.800] | 0.600 | 0.85 |

Read the table before picking A1:

- Subject-3 and Subject-4 come out identical, though their unproven links
  differ in kind (ICIJ officership vs applicant row). Identical counts,
  identical interval — the width does not distinguish them until the
  evidence rows themselves are typed.
- Subject-5's ceiling is 1.000 because s = 0 makes b + u = 1 by construction,
  on only three captures. A gate on the upper bound would never refuse
  a zero-disconfirmation claim, however thin. Gate design must handle
  s = 0 explicitly (e.g. require a minimum r, or gate on u as well).
- Subject-2 projects to 0.750 against a 0.95 entity confidence. Both can be
  right — different claims — but the dashboard must not display them as
  the same number revised.

## Recommendation

A1 remains the smallest first surface, with the amendment folded in:
weighted or explicitly re-scored counts, meta rows excluded, independence
assessed per row, base rate named per claim type, entity and hypothesis
opinions stored as separate claims. Sequencing note: this interacts with
the pending OSInt merge — converting pre-merge bundles would bake in the
stale Subject-3/Subject-4 state, so merge first or convert from the merged
records only.
