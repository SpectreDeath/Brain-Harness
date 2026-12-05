"""Service module with two separate cohesive clusters for decomposition testing."""

from sample_pkg.core import helper_a


def _cluster_one_step(v: int) -> int:
    return helper_a(v) * 2


def cluster_one_api(v: int) -> int:
    return _cluster_one_step(v)


def _cluster_two_step(name: str) -> str:
    return name.strip().upper()


def cluster_two_api(name: str) -> str:
    return _cluster_two_step(name)
