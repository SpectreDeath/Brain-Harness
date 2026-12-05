"""Reusable pure-stdlib diagnostic helper salvaged from ephemeral sandbox runs."""


def normalize_score(raw: float, total: float) -> float:
    return round(raw / total, 4) if total > 0 else 0.0
