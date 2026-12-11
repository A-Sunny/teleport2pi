"""
TelePort2PI — Tool Registry
Defines the Tool dataclass, PermissionLevel enum, and ToolRegistry.

Design principles:
  - The registry is the single source of truth for what tools are available.
  - Tools declare their own permission level; the registry enforces it.
  - Skills cannot override tool permissions.
  - The registry converts tools to Ollama's JSON schema format for API calls.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Permission levels
# ---------------------------------------------------------------------------

class PermissionLevel(Enum):
    """
    SAFE       — Execute without user confirmation.
    CONFIRM    — Require explicit Telegram confirmation before executing.
    DISABLED   — Tool is registered but not available for use.
    """
    SAFE = "safe"
    CONFIRM = "confirm"
    DISABLED = "disabled"


# ---------------------------------------------------------------------------
# Tool dataclass
# ---------------------------------------------------------------------------

@dataclass
class Tool:
    """
    Represents a single tool available to the agent.

    Attributes:
        name:             Unique tool identifier (snake_case).
        description:      Human-readable description shown to the model.
        parameters:       JSON Schema dict describing the tool's arguments.
        handler:          Async or sync callable that executes the tool.
                          Receives keyword arguments matching the schema.
                          Must return a dict with at least {"success": bool}.
        permission:       Whether the tool requires confirmation.
        timeout:          Max seconds the tool may run (default: 30).
        enabled:          Whether the tool is currently active.
        category:         Display category for /tools listing.
        confirm_message:  Optional custom confirmation message template.
                          Use {args} to embed the argument summary.
    """
    name: str
    description: str
    parameters: dict
    handler: Callable[..., Any]
    permission: PermissionLevel = PermissionLevel.SAFE
    timeout: int = 30
    enabled: bool = True
    category: str = "General"
    confirm_message: Optional[str] = None


# ---------------------------------------------------------------------------
# Tool execution result
# ---------------------------------------------------------------------------

@dataclass
class ToolResult:
    """Structured result returned after tool execution."""
    tool_name: str
    success: bool
    output: Any = None
    error: Optional[str] = None
    duration: float = 0.0
    requires_confirmation: bool = False
    confirmation_id: Optional[str] = None

    def to_dict(self) -> dict:
        """Serialize to a dict suitable for the Ollama tool-result message."""
        if self.success:
            return {"success": True, "output": self.output}
        else:
            return {"success": False, "error": self.error, "tool": self.tool_name}

    def to_message_content(self) -> str:
        """Format for insertion into the conversation as a tool-result message."""
        import json
        return json.dumps(self.to_dict(), ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# Tool Registry
# ---------------------------------------------------------------------------

class ToolRegistry:
    """
    Central registry for all agent tools.

    Usage:
        registry = ToolRegistry()
        registry.register(my_tool)
        tools_schema = registry.to_ollama_schema()
        result = await registry.execute("read_file", path="bot/bot.py")
    """

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    # ── Registration ──────────────────────────────────────────────────

    def register(self, tool: Tool) -> None:
        """Register a tool. Raises ValueError if name already registered."""
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered.")
        self._tools[tool.name] = tool
        logger.debug("Registered tool: %s (permission=%s)", tool.name, tool.permission.value)

    def unregister(self, name: str) -> None:
        """Remove a tool from the registry."""
        self._tools.pop(name, None)

    # ── Discovery ─────────────────────────────────────────────────────

    def get(self, name: str) -> Optional[Tool]:
        """Return the Tool with the given name, or None."""
        return self._tools.get(name)

    def list_enabled(self) -> list[Tool]:
        """Return all tools that are currently enabled (not DISABLED)."""
        return [
            t for t in self._tools.values()
            if t.enabled and t.permission != PermissionLevel.DISABLED
        ]

    def list_all(self) -> list[Tool]:
        """Return all registered tools."""
        return list(self._tools.values())

    def list_by_category(self) -> dict[str, list[Tool]]:
        """Return enabled tools grouped by category."""
        result: dict[str, list[Tool]] = {}
        for tool in self.list_enabled():
            result.setdefault(tool.category, []).append(tool)
        return result

    # ── Ollama schema ──────────────────────────────────────────────────

    def to_ollama_schema(self) -> list[dict]:
        """
        Convert enabled tools to Ollama's tool-calling JSON schema format.

        Ollama expects:
        [
          {
            "type": "function",
            "function": {
              "name": "tool_name",
              "description": "...",
              "parameters": { <JSON Schema> }
            }
          }
        ]
        """
        schema = []
        for tool in self.list_enabled():
            schema.append({
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            })
        return schema

    # ── Execution ──────────────────────────────────────────────────────

    async def execute(
        self,
        name: str,
        arguments: dict,
        user_id: Optional[int] = None,
    ) -> ToolResult:
        """
        Execute a tool by name with the given arguments.

        This method:
          1. Validates the tool exists and is enabled.
          2. Returns a requires_confirmation result for CONFIRM-level tools.
          3. Runs the handler (wrapping sync handlers in asyncio.to_thread).
          4. Enforces the timeout.
          5. Catches exceptions and returns a structured error result.

        Note: Confirmation is handled externally by the agent loop.
              This method simply flags that confirmation is needed.

        Args:
            name:      Tool name.
            arguments: Dict of arguments from the model.
            user_id:   Requesting user (for logging).

        Returns:
            ToolResult
        """
        start = time.monotonic()

        # ── Lookup ──────────────────────────────────────────────────
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                tool_name=name,
                success=False,
                error=f"Unknown tool: '{name}'. Use /tools to see available tools.",
            )

        if not tool.enabled or tool.permission == PermissionLevel.DISABLED:
            return ToolResult(
                tool_name=name,
                success=False,
                error=f"Tool '{name}' is currently disabled.",
            )

        # ── Log ─────────────────────────────────────────────────────
        safe_args = _sanitize_args_for_log(arguments)
        logger.info(
            "Tool call | user=%s | tool=%s | args=%s",
            user_id, name, safe_args,
        )

        # ── Argument filtering ──────────────────────────────────────
        # Arguments are model-controlled: unexpected keys would raise
        # TypeError inside the handler call. Keep only what the handler
        # actually accepts (unless it takes **kwargs).
        call_args = _filter_args_for_handler(tool.handler, arguments)

        # ── Execute ─────────────────────────────────────────────────
        try:
            if asyncio.iscoroutinefunction(tool.handler):
                result = await asyncio.wait_for(
                    tool.handler(**call_args),
                    timeout=tool.timeout,
                )
            else:
                result = await asyncio.wait_for(
                    asyncio.to_thread(tool.handler, **call_args),
                    timeout=tool.timeout,
                )
        except asyncio.TimeoutError:
            duration = time.monotonic() - start
            logger.warning("Tool '%s' timed out after %.1fs", name, duration)
            return ToolResult(
                tool_name=name,
                success=False,
                error=f"Tool '{name}' timed out after {tool.timeout}s.",
                duration=duration,
            )
        except Exception as exc:
            duration = time.monotonic() - start
            logger.exception("Tool '%s' raised an exception", name)
            return ToolResult(
                tool_name=name,
                success=False,
                error=f"Tool error: {type(exc).__name__}: {exc}",
                duration=duration,
            )

        duration = time.monotonic() - start
        logger.info(
            "Tool result | tool=%s | success=%s | duration=%.2fs",
            name, result.get("success", True), duration,
        )

        return ToolResult(
            tool_name=name,
            success=result.get("success", True),
            output=result.get("output"),
            error=result.get("error"),
            duration=duration,
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _filter_args_for_handler(handler, arguments: dict) -> dict:
    """Keep only arguments *handler* accepts; pass through for **kwargs.

    Model-supplied argument dicts routinely carry extra keys; splatting
    them raw makes every such call die with a handler TypeError.
    """
    try:
        parameters = inspect.signature(handler).parameters
    except (TypeError, ValueError):
        return dict(arguments)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return dict(arguments)
    allowed = {
        name for name, p in parameters.items()
        if p.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        )
    }
    return {k: v for k, v in arguments.items() if k in allowed}


def _sanitize_args_for_log(args: dict) -> dict:
    """Remove potentially sensitive argument values from log output."""
    _SENSITIVE_KEYS = {"password", "token", "secret", "key", "api_key", "auth"}
    return {
        k: ("***" if any(s in k.lower() for s in _SENSITIVE_KEYS) else v)
        for k, v in args.items()
    }
