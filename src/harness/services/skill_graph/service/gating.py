"""Anti-pattern action gating, execution guidance compilation, and HTML brief generation."""

from __future__ import annotations

from typing import Any, Protocol

from harness.services.skill_clustering import SkillSelectionPlan
from harness.services.skill_graph.guidance import (
    compile_execution_guidance_plan,
    export_html_brief as _export_html_brief,
)
from harness.services.skill_graph.guard import AntiPatternGuard
from harness.services.skill_graph.models import (
    ActionGateResult,
    AntiPatternViolation,
    SkillCardDefinition,
    SkillEdge,
    SkillExecutionGuidance,
)
from harness.services.skill_graph.topology import compute_prerequisite_closure as _compute_prereqs


class _RegistryGatingHost(Protocol):
    """Members of BuiltinSkillRegistryService that RegistryGatingMixin relies on.

    The mixin inherits this protocol so ``self: _RegistryGatingHost`` is a
    supertype of the mixin class (which a concrete-service self-type is not).
    """

    _default_root: str
    _skills_cache: dict[str, SkillCardDefinition]
    _adj_out: dict[str, list[SkillEdge]]
    _adj_in: dict[str, list[SkillEdge]]

    def _ensure_scanned(self, root_dir: str) -> None: ...
    def get_skill(self, name: str) -> SkillCardDefinition | None: ...
    def select_skills_for_task(
        self, task: str, max_skills: int = 5, include_verifier: bool = True
    ) -> SkillSelectionPlan: ...
    def route_intent(self, intent: str, top_k: int = 3) -> dict[str, Any]: ...


class RegistryGatingMixin(_RegistryGatingHost):
    """Anti-pattern guarding, action gating, guidance compilation, and visual brief export."""

    def check_anti_patterns(
        self: _RegistryGatingHost, skill_name: str, proposed_text: str
    ) -> list[AntiPatternViolation]:
        skill = self.get_skill(skill_name)
        return AntiPatternGuard.check_proposal(skill, proposed_text) if skill else []

    def intercept_action(
        self: _RegistryGatingHost,
        action_name: str,
        action_input: dict[str, Any],
        active_skills: list[str] | None = None,
    ) -> list[AntiPatternViolation]:
        self._ensure_scanned(self._default_root)
        return AntiPatternGuard.evaluate_action(
            action_name=action_name,
            action_input=action_input,
            active_skills=active_skills,
            skill_lookup=self.get_skill,
        )

    def evaluate_action_gate(
        self: _RegistryGatingHost,
        action_name: str,
        action_input: dict[str, Any],
        active_skills: list[str] | None = None,
    ) -> ActionGateResult:
        self._ensure_scanned(self._default_root)
        return AntiPatternGuard.evaluate_action_gate(
            action_name=action_name,
            action_input=action_input,
            active_skills=active_skills,
            skill_lookup=self.get_skill,
        )

    def compile_execution_guidance(
        self: _RegistryGatingHost,
        task: str,
        max_skills: int = 4,
        include_verifier: bool = True,
    ) -> SkillExecutionGuidance:
        self._ensure_scanned(self._default_root)
        return compile_execution_guidance_plan(
            task=task,
            skills_cache=self._skills_cache,
            select_skills_fn=self.select_skills_for_task,
            route_intent_fn=self.route_intent,
            get_skill_fn=self.get_skill,
            max_skills=max_skills,
            include_verifier=include_verifier,
        )

    def get_prerequisite_closure(self: _RegistryGatingHost, skill_name: str) -> list[str]:
        self._ensure_scanned(self._default_root)
        return _compute_prereqs(skill_name, self._skills_cache, self._adj_out, self._adj_in)

    def export_html_brief(self: _RegistryGatingHost, output_path: str | None = None) -> str:
        return _export_html_brief(self, output_path=output_path)
