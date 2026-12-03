"""Verified Python behavioral reconstruction of the minimal WASM `add` export."""


def add() -> int:
    """Return the constant integer 42 matching `sample_minimal.wasm` export `add`."""
    return 42
