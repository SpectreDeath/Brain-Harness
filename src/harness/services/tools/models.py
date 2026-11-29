"""Tool data models, execution context, and schema reflection representations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from harness.kernel.tool_contracts import ToolExecutor, ToolSpec

if TYPE_CHECKING:
    from harness.events.bus import EventBus


@dataclass
class ToolExecutionContext:
    """Execution context passed through the tool interceptor pipeline."""

    name: str
    """Name of the tool being executed."""

    spec: ToolSpec
    """The registered ToolSpec."""

    params: dict[str, Any] = field(default_factory=dict)
    """Parameters passed to the executor."""

    timeout: float = 30.0
    """Maximum execution duration in seconds."""

    event_bus: EventBus | None = None
    """Optional event bus for telemetry emission."""

    metadata: dict[str, Any] = field(default_factory=dict)
    """Extensible context dictionary for custom middleware."""


__all__ = [
    "ToolExecutionContext",
    "ToolExecutor",
    "ToolSpec",
]
