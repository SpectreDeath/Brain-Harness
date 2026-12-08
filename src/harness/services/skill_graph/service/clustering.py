"""Clustering and emergent capability delegation for BuiltinSkillRegistryService."""

from __future__ import annotations

from typing import Protocol

from harness.services.skill_clustering import (
    CrossClusterBridge,
    EmergentCapability,
    SkillCluster,
    SkillClusteringEngine,
    SkillSelectionPlan,
)
from harness.services.skill_graph.models import SkillCardDefinition


class _RegistryClusteringHost(Protocol):
    """Members of BuiltinSkillRegistryService that RegistryClusteringMixin relies on.

    The mixin inherits this protocol so ``self: _RegistryClusteringHost`` is a
    supertype of the mixin class (which a concrete-service self-type is not).
    """

    _default_root: str
    _skills_cache: dict[str, SkillCardDefinition]
    _clustering_engine: SkillClusteringEngine | None

    def _ensure_scanned(self, root_dir: str) -> None: ...
    def _get_clustering_engine(self) -> SkillClusteringEngine: ...


class RegistryClusteringMixin(_RegistryClusteringHost):
    """Clustering, bridges, emergent capabilities, and task skill selection."""

    def _get_clustering_engine(self: _RegistryClusteringHost) -> SkillClusteringEngine:
        self._ensure_scanned(self._default_root)
        engine = self._clustering_engine
        if engine is None:
            engine = SkillClusteringEngine(self._skills_cache, registry=self)
            self._clustering_engine = engine
        return engine

    def cluster_skills(self: _RegistryClusteringHost, min_cluster_size: int = 2) -> list[SkillCluster]:
        return self._get_clustering_engine().cluster_skills(min_cluster_size=min_cluster_size)

    def discover_emergent_capabilities(
        self: _RegistryClusteringHost, query: str | None = None
    ) -> list[EmergentCapability]:
        return self._get_clustering_engine().discover_emergent_capabilities(query=query)

    def get_cross_cluster_bridges(self: _RegistryClusteringHost) -> list[CrossClusterBridge]:
        return self._get_clustering_engine().get_cross_cluster_bridges()

    def select_skills_for_task(
        self: _RegistryClusteringHost,
        task: str,
        max_skills: int = 5,
        include_verifier: bool = True,
    ) -> SkillSelectionPlan:
        return self._get_clustering_engine().select_skills_for_task(
            task=task, max_skills=max_skills, include_verifier=include_verifier
        )
