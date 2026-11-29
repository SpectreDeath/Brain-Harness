"""Shared tool contracts, specs, and registry key living in the kernel layer."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import inspect
import types
from typing import Any, Protocol, Union, get_type_hints

import structlog

from harness.kernel.context import ServiceKey

logger = structlog.get_logger()

ToolExecutor = Callable[..., Awaitable[Any]]

_PRIMITIVE_TYPE_MAP: dict[type, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    dict: "object",
    list: "array",
}


def _resolve_json_type(hint: Any) -> str:
    """Map a Python type annotation to a JSON Schema primitive type string."""
    if hint is inspect.Parameter.empty or hint is None:
        return "string"
    if hint in _PRIMITIVE_TYPE_MAP:
        return _PRIMITIVE_TYPE_MAP[hint]
    union_type = getattr(types, "UnionType", None)
    if union_type is not None and isinstance(hint, union_type):
        args = [a for a in getattr(hint, "__args__", ()) if a is not type(None)]
        return _resolve_json_type(args[0]) if args else "string"
    origin = getattr(hint, "__origin__", None)
    if origin is not None:
        if origin in (list, set, tuple):
            return "array"
        if origin is dict:
            return "object"
        if origin is Union or (union_type is not None and origin is union_type):
            args = [a for a in getattr(hint, "__args__", ()) if a is not type(None)]
            return _resolve_json_type(args[0]) if args else "string"
    if isinstance(hint, type):
        for py_type, schema_type in (
            ((list, set, tuple), "array"),
            (dict, "object"),
            (bool, "boolean"),
            (int, "integer"),
            (float, "number"),
            (str, "string"),
        ):
            if issubclass(hint, py_type):
                return schema_type
    return "string"


@dataclass
class ToolSpec:
    """Describes a registered tool."""

    name: str
    description: str
    parameters_schema: dict[str, Any] = field(default_factory=dict)
    provider: str = ""
    executor: ToolExecutor | None = None
    returns_schema: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    allowed_realms: list[str] | None = None
    rate_limit_per_minute: float | None = None
    cache_ttl: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert ToolSpec to standard dictionary representation."""
        return {
            "name": self.name,
            "description": self.description,
            "provider": self.provider,
            "enabled": self.enabled,
            "parameters": list(self.parameters_schema.get("properties", {}).keys()) if self.parameters_schema else [],
            "parameters_schema": self.parameters_schema,
            "returns_schema": self.returns_schema,
            "allowed_realms": self.allowed_realms,
            "rate_limit_per_minute": self.rate_limit_per_minute,
            "cache_ttl": self.cache_ttl,
        }

    def to_openai_tool(self) -> dict[str, Any]:
        """Convert ToolSpec to OpenAI/OpenAPI function calling schema."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters_schema or {"type": "object", "properties": {}},
            },
        }

    def to_mcp_tool(self) -> dict[str, Any]:
        """Convert ToolSpec to Model Context Protocol (MCP) tool format."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.parameters_schema or {"type": "object", "properties": {}},
        }

    @classmethod
    def from_callable(
        cls,
        func: Callable[..., Any],
        *,
        name: str | None = None,
        provider: str = "",
        description: str | None = None,
        enabled: bool = True,
        allowed_realms: list[str] | None = None,
        rate_limit_per_minute: float | None = None,
        cache_ttl: float | None = None,
    ) -> ToolSpec:
        """Construct a ToolSpec by introspecting a Python callable."""
        tool_name = str(name or getattr(func, "__name__", "custom_tool"))
        doc = description or inspect.getdoc(func) or f"Execute {tool_name}"
        properties: dict[str, Any] = {}
        required: list[str] = []
        try:
            sig = inspect.signature(func)
            try:
                hints = get_type_hints(func)
            except Exception:
                hints = {}
            for param_name, param in sig.parameters.items():
                if param_name in ("self", "cls"):
                    continue
                if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                    continue
                hint = hints.get(param_name, param.annotation)
                prop_def: dict[str, Any] = {"type": _resolve_json_type(hint)}
                if param.default is not inspect.Parameter.empty:
                    prop_def["default"] = param.default
                else:
                    required.append(param_name)
                properties[param_name] = prop_def
        except Exception as e:
            logger.debug("Failed introspecting function signature for tool schema", tool=tool_name, error=str(e))

        parameters_schema: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            parameters_schema["required"] = required
        return cls(
            name=tool_name,
            description=doc,
            parameters_schema=parameters_schema,
            provider=provider,
            executor=func,
            enabled=enabled,
            allowed_realms=allowed_realms,
            rate_limit_per_minute=rate_limit_per_minute,
            cache_ttl=cache_ttl,
        )


class ToolRegistryProtocol(Protocol):
    """Minimal protocol for tool registry interactions required by plugins."""

    def register(
        self,
        name: str | ToolSpec,
        description: str = "",
        executor: ToolExecutor | None = None,
        *,
        parameters_schema: dict[str, Any] | None = None,
        provider: str = "",
        returns_schema: dict[str, Any] | None = None,
        enabled: bool = True,
    ) -> None: ...

    def unregister_all_from(self, provider: str) -> list[str]: ...


TOOL_REGISTRY_KEY: ServiceKey[Any] = ServiceKey("tools.registry")

__all__ = [
    "TOOL_REGISTRY_KEY",
    "ToolExecutor",
    "ToolRegistryProtocol",
    "ToolSpec",
]
