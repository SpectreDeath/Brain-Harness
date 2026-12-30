"""Pure-stdlib mechanism-level verdict-vs-shape cross-check guard.

A seal proves a record was not edited after sealing; it NEVER proves the
verdict matches the underlying phase, denominators, or per-item records.

Shared across export and projection surfaces (KG triples, portal_hub,
model_gateway, policy_compile, and any future or unnamed projection surface)
so a resealed verdict flip cannot export verbatim.

Zero third-party dependencies. Never executes input data. Never echoes raw
secret-bearing values in error messages.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

_MAX_COUNT_INT = 10**18


class VerdictShapeViolation(ValueError):
    """Typed failure raised when a report verdict disagrees with its shape."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


@dataclass(frozen=True)
class DenominatorSpec:
    """Declares one reconciled denominator section inside a report."""

    section: str
    total_key: str
    component_keys: tuple[str, ...]
    reconciled_key: str | None = "reconciled"
    require_positive_when_complete: bool = False
    require_zero_keys_when_complete: tuple[str, ...] = ()


def _strict_nonneg_int(val: Any, label: str) -> int:
    if type(val) is not int or val < 0 or val > _MAX_COUNT_INT:
        raise VerdictShapeViolation("malformed_report", f"{label} must be non-negative strict int")
    return val


def check_verdict_shape(
    report: Mapping[str, Any],
    *,
    allowed_verdicts: frozenset[str],
    complete_verdicts: frozenset[str],
    required_count_keys: frozenset[str],
    counts_key: str = "counts",
    phase_key: str = "tx_phase",
    allowed_phases: frozenset[str] | None = None,
    allowed_complete_phases_by_verdict: Mapping[str, frozenset[str]] | None = None,
    summary_bindings: Sequence[tuple[str, str, str]] = (),
    list_count_bindings: Sequence[tuple[str, str]] = (),
    denominator_specs: Sequence[DenominatorSpec] = (),
    required_positive_counts_when_complete: frozenset[str] = frozenset(),
    zero_required_counts_when_complete: frozenset[str] = frozenset(),
    require_empty_lists_when_complete: frozenset[str] = frozenset(),
    require_non_null_when_complete: frozenset[str] = frozenset(),
    complete_predicates: Sequence[tuple[str, bool]] = (),
) -> dict[str, Any]:
    """Cross-check report verdict against phase, denominators, and summary/item counts.

    Raises ``VerdictShapeViolation`` with code:
    - ``malformed_report``: absent/degenerate/wrong-type counts or sections.
    - ``summary_mismatch``: counts disagree with summaries, denominators, or item lists.
    - ``verdict_contradiction``: complete/favourable verdict contradicts phase,
      denominators, non-zero unknown/partial/contradiction counts, or predicates.
    """
    if not isinstance(report, Mapping):
        raise VerdictShapeViolation("malformed_report", "report must be a mapping")

    verdict = report.get("verdict")
    if type(verdict) is not str or verdict not in allowed_verdicts:
        raise VerdictShapeViolation("malformed_report", "report.verdict not in closed verdict set")

    if allowed_phases is not None:
        phase = report.get(phase_key)
        if type(phase) is not str or phase not in allowed_phases:
            raise VerdictShapeViolation("malformed_report", f"report.{phase_key} not in closed phase set")

    counts = report.get(counts_key)
    if not isinstance(counts, Mapping):
        raise VerdictShapeViolation("malformed_report", f"report.{counts_key} must be a mapping")

    missing_keys = sorted(required_count_keys - set(counts.keys()))
    if missing_keys:
        raise VerdictShapeViolation(
            "malformed_report",
            f"report.{counts_key} missing required key(s): {missing_keys}",
        )
    for ck, cv in counts.items():
        if type(ck) is not str:
            raise VerdictShapeViolation("malformed_report", f"report.{counts_key} has non-str key")
        _strict_nonneg_int(cv, f"{counts_key}.{ck}")

    # Validate denominator sections (reconciled component sum == total, strict ints/bool).
    denom_sections: dict[str, Mapping[str, Any]] = {}
    for dspec in denominator_specs:
        sec = report.get(dspec.section)
        if not isinstance(sec, Mapping):
            raise VerdictShapeViolation("malformed_report", f"report.{dspec.section} must be a mapping")
        denom_sections[dspec.section] = sec
        total = _strict_nonneg_int(sec.get(dspec.total_key), f"{dspec.section}.{dspec.total_key}")
        comp_sum = 0
        for comp in dspec.component_keys:
            comp_sum += _strict_nonneg_int(sec.get(comp), f"{dspec.section}.{comp}")
        if comp_sum != total:
            raise VerdictShapeViolation(
                "summary_mismatch",
                f"{dspec.section} components sum to {comp_sum} != {dspec.total_key}={total}",
            )
        if dspec.reconciled_key is not None:
            rec_flag = sec.get(dspec.reconciled_key)
            if type(rec_flag) is not bool:
                raise VerdictShapeViolation(
                    "malformed_report",
                    f"{dspec.section}.{dspec.reconciled_key} must be strict bool",
                )
            if rec_flag is not (comp_sum == total):
                raise VerdictShapeViolation(
                    "summary_mismatch",
                    f"{dspec.section}.{dspec.reconciled_key} disagrees with reconciliation",
                )

    # Bidirectional summary <-> counts bindings.
    for count_field, section_name, section_field in summary_bindings:
        sec = report.get(section_name)
        if not isinstance(sec, Mapping):
            raise VerdictShapeViolation("malformed_report", f"report.{section_name} must be a mapping")
        c_val = _strict_nonneg_int(counts.get(count_field), f"{counts_key}.{count_field}")
        s_val = _strict_nonneg_int(sec.get(section_field), f"{section_name}.{section_field}")
        if c_val != s_val:
            raise VerdictShapeViolation(
                "summary_mismatch",
                f"{counts_key}.{count_field}={c_val} != {section_name}.{section_field}={s_val}",
            )

    # Bidirectional list length <-> counts bindings.
    for count_field, list_field in list_count_bindings:
        raw_list = report.get(list_field)
        if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
            raise VerdictShapeViolation("malformed_report", f"report.{list_field} must be a sequence")
        c_val = _strict_nonneg_int(counts.get(count_field), f"{counts_key}.{count_field}")
        if c_val != len(raw_list):
            raise VerdictShapeViolation(
                "summary_mismatch",
                f"{counts_key}.{count_field}={c_val} != len({list_field})={len(raw_list)}",
            )

    # Complete / favourable verdict shape invariants.
    if verdict in complete_verdicts:
        if allowed_complete_phases_by_verdict is not None:
            ok_phases = allowed_complete_phases_by_verdict.get(verdict, frozenset())
            phase = report.get(phase_key)
            if type(phase) is not str or phase not in ok_phases:
                raise VerdictShapeViolation(
                    "verdict_contradiction",
                    f"complete verdict {verdict!r} incompatible with {phase_key}={phase!r}",
                )

        for req_nn in sorted(require_non_null_when_complete):
            val = report.get(req_nn)
            if val is None or (type(val) is str and not val.strip()):
                raise VerdictShapeViolation(
                    "verdict_contradiction",
                    f"complete verdict {verdict!r} requires non-empty {req_nn}",
                )

        for pos_key in sorted(required_positive_counts_when_complete):
            if counts[pos_key] < 1:
                raise VerdictShapeViolation(
                    "verdict_contradiction",
                    f"complete verdict {verdict!r} requires {counts_key}.{pos_key} >= 1",
                )

        for zero_key in sorted(zero_required_counts_when_complete):
            if counts[zero_key] != 0:
                raise VerdictShapeViolation(
                    "verdict_contradiction",
                    f"complete verdict {verdict!r} requires {counts_key}.{zero_key} == 0",
                )

        for dspec in denominator_specs:
            sec = denom_sections[dspec.section]
            if dspec.require_positive_when_complete and sec[dspec.total_key] < 1:
                raise VerdictShapeViolation(
                    "verdict_contradiction",
                    f"complete verdict {verdict!r} requires {dspec.section}.{dspec.total_key} >= 1",
                )
            for zkey in dspec.require_zero_keys_when_complete:
                if _strict_nonneg_int(sec.get(zkey), f"{dspec.section}.{zkey}") != 0:
                    raise VerdictShapeViolation(
                        "verdict_contradiction",
                        f"complete verdict {verdict!r} requires {dspec.section}.{zkey} == 0",
                    )

        for list_field in sorted(require_empty_lists_when_complete):
            raw_list = report.get(list_field)
            if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
                raise VerdictShapeViolation("malformed_report", f"report.{list_field} must be a sequence")
            if len(raw_list) != 0:
                raise VerdictShapeViolation(
                    "verdict_contradiction",
                    f"complete verdict {verdict!r} requires empty {list_field}",
                )

        for pred_name, pred_ok in complete_predicates:
            if pred_ok is not True:
                raise VerdictShapeViolation(
                    "verdict_contradiction",
                    f"complete verdict {verdict!r} failed shape predicate {pred_name}",
                )

    return {
        "shape_ok": True,
        "verdict": verdict,
        "is_complete": verdict in complete_verdicts,
    }
