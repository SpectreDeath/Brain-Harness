"""Generic entry module importing module_beta."""

import module_beta as beta_mod


def run_entry(values: list[int]) -> list[str]:
    return beta_mod.process_batch(values)
