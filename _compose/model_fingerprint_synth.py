"""Deterministic SYNTHETIC generic-label fixtures for the model-fingerprint core.

Generic labels only (Subject-N); no real model names, scores, or endpoints.
Used by tests and to (re)generate the checked-in fixture manifest.
"""

from __future__ import annotations

import random
from typing import Any

from .model_fingerprint import (
    BANK_SCHEMA,
    INT_MAX,
    INT_MIN,
    RECORD_SCHEMA,
    compute_bank_digest,
)

SYNTH_AS_OF = "2026-12-26T12:00:00Z"
SYNTH_CAPTURED_AT = "2026-12-26T11:30:00Z"
SUBJECTS = ("Subject-1", "Subject-2", "Subject-3")
TOKENIZER = {
    "Subject-1": {"tok-a": 10, "tok-b": 12, "tok-c": 9},
    "Subject-2": {"tok-a": 11, "tok-b": 12, "tok-c": 14},
    "Subject-3": {"tok-a": 7, "tok-b": 8, "tok-c": 9},
}
LANGUAGES = ("lang-a", "lang-b", "lang-c", "lang-d")


def _weights(seed: int) -> list[float]:
    rng = random.Random(seed)
    w = [1.0] * (INT_MAX - INT_MIN + 1)
    for v in rng.sample(range(INT_MIN, INT_MAX + 1), 14):
        w[v - INT_MIN] += 30.0
    return w


def _draw(weights: list[float], n: int, seed: int) -> list[int]:
    rng = random.Random(seed)
    return rng.choices(range(INT_MIN, INT_MAX + 1), weights=weights, k=n)


def _hist(weights: list[float], seed: int, n: int = 6000) -> dict[str, int]:
    out: dict[int, int] = {}
    for v in _draw(weights, n, seed):
        out[v] = out.get(v, 0) + 1
    return {str(k): out[k] for k in sorted(out)}


SEEDS = {"Subject-1": 101, "Subject-2": 202, "Subject-3": 303}


def make_bank(*, subjects: tuple[str, ...] = SUBJECTS, version: str = "synthetic-bank-v1") -> dict[str, Any]:
    models = []
    for name in subjects:
        models.append(
            {
                "model": name,
                "histogram": _hist(_weights(SEEDS[name]), SEEDS[name] + 1),
                "tokenizer_counts": dict(TOKENIZER[name]),
            }
        )
    return {"schema": BANK_SCHEMA, "version": version, "provenance": "synthetic-generated", "models": models}


def make_tie_bank() -> dict[str, Any]:
    """Two bank entries with identical reference histograms => near-tie, no winner."""
    base = make_bank(subjects=("Subject-1",))
    twin = {"model": "Subject-1b", "histogram": dict(base["models"][0]["histogram"]), "tokenizer_counts": dict(TOKENIZER["Subject-1"])}
    base["models"].append(twin)
    return base


def make_record(
    source: str = "Subject-1",
    *,
    claimed: str = "Subject-1",
    endpoint: str = "endpoint-A",
    rounds: int = 4,
    per_round: int = 75,
    seed: int = 7,
    tokenizer_from: str | None = None,
    captured_at: str = SYNTH_CAPTURED_AT,
) -> dict[str, Any]:
    w = _weights(SEEDS[source])
    rds = [{"language": LANGUAGES[i % len(LANGUAGES)], "responses": _draw(w, per_round, seed * 1000 + i)} for i in range(rounds)]
    tok_src = tokenizer_from or source
    return {
        "schema": RECORD_SCHEMA,
        "endpoint_label": endpoint,
        "claimed_model": claimed,
        "provider_label": "provider-X",
        "probe": {"rounds": rounds, "languages": list(LANGUAGES[:rounds]), "int_min": INT_MIN, "int_max": INT_MAX, "samples_per_round": per_round},
        "captured_at": captured_at,
        "rounds": rds,
        "tokenizer_usage": dict(TOKENIZER[tok_src]),
    }


def bank_and_digest(bank: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    b = bank if bank is not None else make_bank()
    return b, compute_bank_digest(b)
