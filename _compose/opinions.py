"""Pure-stdlib Subjective Logic binomial opinion algebra ``opinion/1``.

Models epistemic state as a four-tuple ``(b, d, u, a)`` with ``b + d + u == 1.0``
where ``b`` is belief, ``d`` is disbelief, ``u`` is uncertainty, and ``a`` is
the base rate, yielding a confidence interval ``[b, b + u]`` and projected
probability ``P = b + a * u``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import math
from typing import Any

OPINION_SCHEMA = "opinion/1"
_EPS = 1e-12


def _clamp01(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Expected finite float, got {value!r}")
    return max(0.0, min(1.0, float(value)))


def _round_simplex(b: float, d: float, u: float, digits: int = 6) -> tuple[float, float, float]:
    """Round (b, d, u) while preserving exact simplex sum ``b + d + u == 1.0``."""
    rb = round(_clamp01(b), digits)
    rd = round(_clamp01(d), digits)
    if rb + rd > 1.0:
        excess = rb + rd - 1.0
        if rd >= excess:
            rd = round(max(0.0, rd - excess), digits)
        else:
            rb = round(max(0.0, rb - excess), digits)
    ru = round(max(0.0, 1.0 - rb - rd), digits)
    return rb, rd, ru


@dataclass(frozen=True, slots=True)
class Opinion:
    """Subjective Logic binomial opinion ``(b, d, u, a)`` with prior weight ``W``."""

    b: float
    d: float
    u: float
    a: float = 0.5
    W: float = 2.0
    r: float | None = None
    s: float | None = None
    claim_type: str = "generic"
    independence_mode: str = "single"

    def __post_init__(self) -> None:
        if any(not math.isfinite(v) for v in (self.b, self.d, self.u, self.a, self.W)):
            raise ValueError("Opinion parameters must be finite numbers")
        if self.b < -1e-9 or self.d < -1e-9 or self.u < -1e-9:
            raise ValueError(f"Negative simplex mass in {(self.b, self.d, self.u)}")
        b_val = 0.0 if self.b < 0.0 else float(self.b)
        d_val = 0.0 if self.d < 0.0 else float(self.d)
        u_val = 0.0 if self.u < 0.0 else float(self.u)
        total = b_val + d_val + u_val
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Opinion simplex b+d+u must equal 1.0, got {total}")
        if b_val != self.b or d_val != self.d or u_val != self.u:
            if total > 0.0:
                b_val, d_val, u_val = b_val / total, d_val / total, u_val / total
            object.__setattr__(self, "b", b_val)
            object.__setattr__(self, "d", d_val)
            object.__setattr__(self, "u", u_val)
        if not (0.0 <= self.a <= 1.0):
            raise ValueError(f"Base rate a must be in [0, 1], got {self.a}")
        if self.W <= 0.0:
            raise ValueError(f"Prior weight W must be > 0, got {self.W}")
        for name, val in (("r", self.r), ("s", self.s)):
            if val is not None:
                vf = float(val)
                if not math.isfinite(vf) or vf < 0.0:
                    raise ValueError(f"Evidence count {name} must be finite and >= 0, got {val!r}")

    @property
    def projected_p(self) -> float:
        return self.b + self.a * self.u

    @property
    def upper(self) -> float:
        return min(1.0, self.b + self.u)

    @property
    def interval(self) -> tuple[float, float]:
        return (self.b, self.upper)

    @property
    def effective_n(self) -> float:
        if self.r is not None and self.s is not None:
            return max(0.0, self.r + self.s)
        if self.u <= _EPS:
            return float("inf")
        return max(0.0, self.W * (1.0 - self.u) / self.u)

    def with_meta(
        self,
        *,
        claim_type: str | None = None,
        independence_mode: str | None = None,
    ) -> Opinion:
        return Opinion(
            b=self.b,
            d=self.d,
            u=self.u,
            a=self.a,
            W=self.W,
            r=self.r,
            s=self.s,
            claim_type=claim_type if claim_type is not None else self.claim_type,
            independence_mode=independence_mode if independence_mode is not None else self.independence_mode,
        )

    def to_dict(self, *, digits: int = 6) -> dict[str, Any]:
        rb, rd, ru = _round_simplex(self.b, self.d, self.u, digits=digits)
        ra = round(self.a, digits)
        upper = round(min(1.0, rb + ru), digits)
        proj = round(_clamp01(rb + ra * ru), digits)
        return {
            "schema": OPINION_SCHEMA,
            "b": rb,
            "d": rd,
            "u": ru,
            "a": ra,
            "W": round(self.W, digits),
            "r": round(self.r, digits) if self.r is not None else None,
            "s": round(self.s, digits) if self.s is not None else None,
            "projected_p": proj,
            "interval": [rb, upper],
            "claim_type": self.claim_type,
            "independence_mode": self.independence_mode,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Opinion:
        raw_vals: list[float] = []
        for key in ("b", "d", "u"):
            val = float(raw[key])
            if not math.isfinite(val):
                raise ValueError(f"Opinion {key} must be finite, got {val!r}")
            if val < -1e-9 or val > 1.0 + 1e-9:
                raise ValueError(f"Opinion {key} out of [0, 1] simplex range: {val!r}")
            raw_vals.append(max(0.0, min(1.0, val)))
        b, d, u = raw_vals
        total = b + d + u
        if total <= 0.0 or abs(total - 1.0) > 1e-3:
            raise ValueError(f"Opinion simplex b+d+u must sum to 1.0, got {total}")
        if abs(total - 1.0) > 1e-6:
            b, d, u = b / total, d / total, u / total
        r_raw = raw.get("r")
        s_raw = raw.get("s")
        return cls(
            b=b,
            d=d,
            u=u,
            a=float(raw.get("a", 0.5)),
            W=float(raw.get("W", 2.0)),
            r=float(r_raw) if r_raw is not None else None,
            s=float(s_raw) if s_raw is not None else None,
            claim_type=str(raw.get("claim_type") or "generic"),
            independence_mode=str(raw.get("independence_mode") or "single"),
        )


def _derive_counts(b: float, d: float, u: float, W: float) -> tuple[float | None, float | None]:
    if u <= _EPS:
        return (None, None)
    denom = W / u
    return (max(0.0, b * denom), max(0.0, d * denom))


def vacuous(
    *,
    a: float = 0.5,
    W: float = 2.0,
    claim_type: str = "generic",
    independence_mode: str = "vacuous",
) -> Opinion:
    """Return total ignorance ``(0, 0, 1, a)``."""
    return Opinion(b=0.0, d=0.0, u=1.0, a=_clamp01(a), W=float(W), r=0.0, s=0.0, claim_type=claim_type, independence_mode=independence_mode)


def from_evidence(
    r: float,
    s: float,
    *,
    a: float = 0.5,
    W: float = 2.0,
    claim_type: str = "generic",
    independence_mode: str = "direct_evidence",
) -> Opinion:
    """Construct a binomial opinion from positive evidence ``r`` and disconfirmation ``s``."""
    rf = float(r)
    sf = float(s)
    wf = float(W)
    af = float(a)
    if rf < 0.0 or sf < 0.0:
        raise ValueError(f"Evidence counts r, s must be >= 0, got {(rf, sf)}")
    if wf <= 0.0:
        raise ValueError(f"Prior weight W must be > 0, got {wf}")
    if not (0.0 <= af <= 1.0):
        raise ValueError(f"Base rate a must be in [0, 1], got {af}")
    denom = rf + sf + wf
    return Opinion(
        b=rf / denom,
        d=sf / denom,
        u=wf / denom,
        a=af,
        W=wf,
        r=rf,
        s=sf,
        claim_type=claim_type,
        independence_mode=independence_mode,
    )


def from_point_unknown_depth(
    p: float,
    *,
    a: float = 0.5,
    u_default: float = 0.5,
    W: float = 2.0,
    claim_type: str = "legacy_point",
    independence_mode: str = "unknown_depth",
) -> Opinion:
    """Convert a legacy point probability/confidence into an opinion without fake certainty."""
    pf = _clamp01(float(p))
    af = _clamp01(float(a))
    wf = float(W)
    if wf <= 0.0:
        raise ValueError(f"Prior weight W must be > 0, got {wf}")
    uf = float(u_default)
    if not math.isfinite(uf) or uf <= 0.0 or uf > 1.0:
        raise ValueError(f"u_default must be in (0, 1], got {u_default!r}")
    if uf >= 1.0 - _EPS:
        return vacuous(a=af, W=wf, claim_type=claim_type, independence_mode=independence_mode)
    n_equiv = wf * (1.0 - uf) / uf
    r = pf * n_equiv
    s = (1.0 - pf) * n_equiv
    return from_evidence(r, s, a=af, W=wf, claim_type=claim_type, independence_mode=independence_mode)


def discount(
    trust: Opinion,
    source: Opinion,
    *,
    claim_type: str | None = None,
    independence_mode: str = "trust_discounted",
) -> Opinion:
    """Transitive trust / Isnad discounting ``trust ⊗ source``."""
    b = _clamp01(trust.b * source.b)
    d = _clamp01(trust.b * source.d)
    u = max(0.0, 1.0 - b - d)
    r, s = _derive_counts(b, d, u, source.W)
    return Opinion(
        b=b,
        d=d,
        u=u,
        a=source.a,
        W=source.W,
        r=r,
        s=s,
        claim_type=claim_type if claim_type is not None else source.claim_type,
        independence_mode=independence_mode,
    )


def vacuous_discount(
    opinion: Opinion,
    retention: float,
    *,
    claim_type: str | None = None,
    independence_mode: str = "vacuous_decay",
) -> Opinion:
    """Decay opinion mass monotonically toward vacuous ignorance (``u -> 1`` as retention drops)."""
    lam = _clamp01(float(retention))
    b = _clamp01(lam * opinion.b)
    d = _clamp01(lam * opinion.d)
    u = max(0.0, 1.0 - b - d)
    r, s = _derive_counts(b, d, u, opinion.W)
    return Opinion(
        b=b,
        d=d,
        u=u,
        a=opinion.a,
        W=opinion.W,
        r=r,
        s=s,
        claim_type=claim_type if claim_type is not None else opinion.claim_type,
        independence_mode=independence_mode,
    )


def _merge_base_rate(opinions: list[Opinion], override: float | None) -> float:
    if override is not None:
        return _clamp01(float(override))
    first = opinions[0].a
    if all(abs(op.a - first) <= 1e-9 for op in opinions):
        return first
    weights = [max(1e-6, 1.0 - op.u) for op in opinions]
    return _clamp01(sum(op.a * w for op, w in zip(opinions, weights, strict=True)) / sum(weights))


def cumulative_fuse(
    opinions: Iterable[Opinion],
    *,
    base_rate: float | None = None,
    claim_type: str | None = None,
    independence_mode: str = "cumulative",
) -> Opinion:
    """Aleatory cumulative fusion (``⊕``) across independent sources; reduces uncertainty."""
    items = list(opinions)
    if not items:
        return vacuous(a=0.5 if base_rate is None else base_rate, claim_type=claim_type or "generic", independence_mode=independence_mode)
    if len(items) == 1:
        return items[0].with_meta(claim_type=claim_type, independence_mode=independence_mode)

    ctype = claim_type if claim_type is not None else items[0].claim_type
    dogmatic = [op for op in items if op.u <= _EPS]
    if dogmatic:
        k = float(len(dogmatic))
        b = max(0.0, sum(op.b for op in dogmatic) / k)
        d = max(0.0, sum(op.d for op in dogmatic) / k)
        bd = b + d
        if bd > 0.0:
            b, d = b / bd, d / bd
        else:
            b, d = 0.5, 0.5
        a_out = _merge_base_rate(dogmatic, base_rate)
        return Opinion(
            b=b,
            d=d,
            u=0.0,
            a=a_out,
            W=items[0].W,
            r=None,
            s=None,
            claim_type=ctype,
            independence_mode=independence_mode,
        )

    acc = items[0]
    for nxt in items[1:]:
        a_out = _merge_base_rate([acc, nxt], base_rate)
        if acc.u <= _EPS and nxt.u <= _EPS:
            b = 0.5 * (acc.b + nxt.b)
            d = 0.5 * (acc.d + nxt.d)
            u = 0.0
        else:
            kappa = acc.u + nxt.u - (acc.u * nxt.u)
            b = (acc.b * nxt.u + nxt.b * acc.u) / kappa
            d = (acc.d * nxt.u + nxt.d * acc.u) / kappa
            u = (acc.u * nxt.u) / kappa
        total = b + d + u
        if total > 0.0:
            b, d, u = b / total, d / total, u / total
        if acc.r is not None and acc.s is not None and nxt.r is not None and nxt.s is not None and abs(acc.W - nxt.W) <= 1e-9:
            r: float | None = acc.r + nxt.r
            s: float | None = acc.s + nxt.s
        else:
            r, s = _derive_counts(b, d, u, acc.W)
        acc = Opinion(b=b, d=d, u=u, a=a_out, W=acc.W, r=r, s=s, claim_type=ctype, independence_mode=independence_mode)
    return acc


def averaging_fuse(
    opinions: Iterable[Opinion],
    *,
    base_rate: float | None = None,
    claim_type: str | None = None,
    independence_mode: str = "averaging",
) -> Opinion:
    """Epistemic averaging fusion (``⊻``) across dependent / repeated sources; avoids double-counting."""
    items = list(opinions)
    if not items:
        return vacuous(a=0.5 if base_rate is None else base_rate, claim_type=claim_type or "generic", independence_mode=independence_mode)
    if len(items) == 1:
        return items[0].with_meta(claim_type=claim_type, independence_mode=independence_mode)

    a_out = _merge_base_rate(items, base_rate)
    ctype = claim_type if claim_type is not None else items[0].claim_type
    W_ref = items[0].W

    dogmatic = [op for op in items if op.u <= _EPS]
    if dogmatic:
        k = float(len(dogmatic))
        b = sum(op.b for op in dogmatic) / k
        d = sum(op.d for op in dogmatic) / k
        u = max(0.0, 1.0 - b - d)
        return Opinion(b=b, d=d, u=u, a=a_out, W=W_ref, r=None, s=None, claim_type=ctype, independence_mode=independence_mode)

    k = float(len(items))
    r_avg = sum(op.b / op.u for op in items) / k
    s_avg = sum(op.d / op.u for op in items) / k
    denom = r_avg + s_avg + 1.0
    b = r_avg / denom
    d = s_avg / denom
    u = 1.0 / denom
    r, s = _derive_counts(b, d, u, W_ref)
    return Opinion(b=b, d=d, u=u, a=a_out, W=W_ref, r=r, s=s, claim_type=ctype, independence_mode=independence_mode)


def conjoin(
    opinions: Iterable[Opinion],
    *,
    claim_type: str = "path_conjunction",
    independence_mode: str = "conjunction",
) -> Opinion:
    """Binomial opinion multiplication (``x ∧ y``) for multi-step DAG path conjunction."""
    items = list(opinions)
    if not items:
        return vacuous(a=0.5, claim_type=claim_type, independence_mode=independence_mode)
    if len(items) == 1:
        return items[0].with_meta(claim_type=claim_type, independence_mode=independence_mode)

    acc = items[0]
    for nxt in items[1:]:
        b = _clamp01(acc.b * nxt.b)
        d = _clamp01(acc.d + nxt.d - (acc.d * nxt.d))
        u = _clamp01(acc.b * nxt.u + nxt.b * acc.u + acc.u * nxt.u)
        total = b + d + u
        if total > 0.0:
            b, d, u = b / total, d / total, u / total
        if u > _EPS:
            a = _clamp01((acc.b * nxt.a * nxt.u + nxt.b * acc.a * acc.u + acc.a * nxt.a * acc.u * nxt.u) / u)
        else:
            a = _clamp01(acc.a * nxt.a)
        r, s = _derive_counts(b, d, u, acc.W)
        acc = Opinion(b=b, d=d, u=u, a=a, W=acc.W, r=r, s=s, claim_type=claim_type, independence_mode=independence_mode)
    return acc


def gate_opinion(
    opinion: Opinion,
    *,
    b_min: float = 0.65,
    u_max: float = 0.35,
    p_max: float = 0.35,
    n_min: float | None = None,
) -> dict[str, Any]:
    """Three-part interval gate: ``ALLOW`` on high lower bound + narrow width; ``REFUSE`` on low upper bound; else ``UNCERTAIN``.

    Explicitly prevents ``s == 0`` thin-evidence claims (where ``b + u == 1.0``)
    from passing ``ALLOW`` (because ``u`` exceeds ``u_max`` / ``b < b_min``) or
    wrongly triggering ``REFUSE``; they route cleanly to ``UNCERTAIN``.
    """
    b = opinion.b
    u = opinion.u
    upper = opinion.upper
    n_eff = opinion.effective_n
    reasons: list[str] = []

    depth_ok = n_min is None or n_eff >= float(n_min)
    if b >= b_min and u <= u_max and depth_ok:
        decision = "ALLOW"
        reasons.append(f"Lower bound b={b:.3f} >= {b_min:.3f} and uncertainty u={u:.3f} <= {u_max:.3f}")
    elif upper <= p_max:
        decision = "REFUSE"
        reasons.append(f"Upper bound b+u={upper:.3f} <= {p_max:.3f}")
    else:
        decision = "UNCERTAIN"
        if b < b_min:
            reasons.append(f"Lower bound b={b:.3f} < b_min={b_min:.3f}")
        if u > u_max:
            reasons.append(f"Uncertainty u={u:.3f} > u_max={u_max:.3f}")
        if not depth_ok and n_min is not None:
            reasons.append(f"Effective evidence depth n_eff={n_eff:.2f} < n_min={float(n_min):.2f}")

    return {
        "decision": decision,
        "b": round(b, 6),
        "d": round(opinion.d, 6),
        "u": round(u, 6),
        "upper": round(upper, 6),
        "projected_p": round(opinion.projected_p, 6),
        "interval": [round(b, 6), round(upper, 6)],
        "effective_n": None if math.isinf(n_eff) else round(n_eff, 4),
        "thresholds": {
            "b_min": b_min,
            "u_max": u_max,
            "p_max": p_max,
            "n_min": n_min,
        },
        "reasons": reasons,
    }


__all__ = [
    "OPINION_SCHEMA",
    "Opinion",
    "averaging_fuse",
    "conjoin",
    "cumulative_fuse",
    "discount",
    "from_evidence",
    "from_point_unknown_depth",
    "gate_opinion",
    "vacuous",
    "vacuous_discount",
]
