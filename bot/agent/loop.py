"""
TelePort2PI — Agent Loop
The core agentic iteration: sends messages to Ollama, handles tool calls,
enforces limits, supports cancellation.

Design principles:
  - The loop is a pure async function; it has no Telegram dependencies.
  - Status updates are emitted via an async callback so the Telegram layer
    can edit messages, send typing indicators, etc.
  - Confirmation requests are delegated to ConfirmationManager.
  - Tool errors are returned to the model as structured messages, not crashes.
  - MAX_TOOL_ITERATIONS caps the loop unconditionally.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

# Import OllamaToolError at module level so tests can patch it.
# Gracefully absent when requests is not installed (e.g., bare test env).
try:
    from ollama_client import OllamaToolError
except ImportError:
    class OllamaToolError(Exception):  # type: ignore[no-redef]
        """Fallback when ollama_client is not importable."""



# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class MaxIterationsError(Exception):
    """Raised when the agent exceeds MAX_TOOL_ITERATIONS."""


class AgentCancelledError(Exception):
    """Raised when the user cancels the agent operation."""


# ---------------------------------------------------------------------------
# Agent result
# ---------------------------------------------------------------------------

@dataclass
class LoopResult:
    """Result from one complete agent loop run."""
    content: str
    tool_calls_made: list[dict] = field(default_factory=list)
    iterations: int = 0
    duration: float = 0.0
    cancelled: bool = False
    hit_iteration_limit: bool = False


# ---------------------------------------------------------------------------
# Status callback type
# ---------------------------------------------------------------------------
# StatusCallback receives a short string status update.
# The Telegram layer can use this to edit a "Working..." message.
StatusCallback = Callable[[str], Awaitable[None]]


# ---------------------------------------------------------------------------
# Agent Loop
# ---------------------------------------------------------------------------

class AgentLoop:
    """
    The main agentic reasoning loop.

    Usage:
        loop = AgentLoop(
            ollama=ollama_client,
            registry=tool_registry,
            confirmation_manager=confirm_mgr,
            max_iterations=10,
        )
        result = await loop.run(
            messages=messages,
            model=model,
            user_id=user_id,
            cancel_event=cancel_event,
            status_callback=status_cb,
        )
    """

    def __init__(
        self,
        ollama,  # OllamaClient
        registry,  # ToolRegistry
        confirmation_manager,  # ConfirmationManager
        max_iterations: int = 10,
        tool_timeout: int = 30,
        skill_manager=None,  # Optional SkillManager
    ) -> None:
        self._ollama = ollama
        self._registry = registry
        self._confirm = confirmation_manager
        self._max_iterations = max_iterations
        self._tool_timeout = tool_timeout
        self._skill_manager = skill_manager

    async def run(
        self,
        messages: list[dict],
        model: str,
        user_id: int,
        cancel_event: Optional[asyncio.Event] = None,
        status_callback: Optional[StatusCallback] = None,
        confirmation_callback: Optional[Callable[[str, str], Awaitable[None]]] = None,
    ) -> LoopResult:
        """
        Execute the agent loop.

        Args:
            messages:        Conversation history (will be mutated — pass a copy if needed).
            model:           Ollama model name.
            user_id:         Telegram user ID (for permissions/logging).
            cancel_event:    asyncio.Event set by /cancel to stop the loop.
            status_callback: Async callable for progress updates.
            confirmation_callback: Async callable ``(op_id, description)``
                invoked when a CONFIRM-level tool needs approval.

        Returns:
            LoopResult with the final assistant content.
        """
        start = time.monotonic()
        tool_calls_made: list[dict] = []
        iterations = 0

        tools_schema = self._registry.to_ollama_schema()

        async def _status(msg: str) -> None:
            if status_callback:
                try:
                    await status_callback(msg)
                except Exception:
                    pass  # status updates are best-effort

        # Whether this model has been confirmed to support tool calling
        # We probe on first call and cache the result.
        tools_available = bool(tools_schema)
        tool_names = [t.get("function", {}).get("name", "?") for t in tools_schema]
        tools_unsupported_by_model = False
        _nudged_for_tool = False
        logger.info(
            "Agent tools available for user %s: %s",
            user_id, ", ".join(tool_names) if tool_names else "(none — plain chat only)",
        )

        while True:
            # ── Cancellation check ────────────────────────────────────────
            if cancel_event and cancel_event.is_set():
                logger.info("Agent cancelled by user %d at iteration %d", user_id, iterations)
                return LoopResult(
                    content="⚠️ Operation cancelled.",
                    tool_calls_made=tool_calls_made,
                    iterations=iterations,
                    duration=time.monotonic() - start,
                    cancelled=True,
                )

            # ── Iteration limit ───────────────────────────────────────────
            if iterations >= self._max_iterations:
                logger.warning(
                    "Agent hit max iterations (%d) for user %d",
                    self._max_iterations, user_id,
                )
                return LoopResult(
                    content=(
                        f"⚠️ Reached the maximum of {self._max_iterations} tool calls. "
                        "Stopping to avoid an infinite loop. "
                        "Please review the results so far or refine your request."
                    ),
                    tool_calls_made=tool_calls_made,
                    iterations=iterations,
                    duration=time.monotonic() - start,
                    hit_iteration_limit=True,
                )

            # ── Call Ollama ───────────────────────────────────────────────
            await _status("🧠 Thinking...")
            logger.debug(
                "Agent Ollama call | user=%d | model=%s | messages=%d | tools=%d | iter=%d",
                user_id, model, len(messages), len(tools_schema), iterations,
            )

            try:
                if tools_available:
                    content, tool_calls = await asyncio.to_thread(
                        self._ollama.chat_with_tools,
                        messages=messages,
                        model=model,
                        tools=tools_schema,
                    )
                else:
                    content = await asyncio.to_thread(
                        self._ollama.chat,
                        messages=messages,
                        model=model,
                    )
                    tool_calls = []

            except Exception as e:
                if isinstance(e, OllamaToolError):
                    # Model doesn't support tool calling — fall back to
                    # plain chat once, and tell the user why instead of
                    # silently answering without tools.
                    logger.warning(
                        "Tool calling not supported by model %s — falling back to plain chat: %s",
                        model, e,
                    )
                    tools_available = False
                    tools_unsupported_by_model = True
                    continue  # retry without tools

                # Propagate other Ollama errors
                raise

            # ── Plain response (no tool calls) ────────────────────────────
            if not tool_calls:
                # Guardrail: user explicitly named an available tool
                # (e.g. sent just "device_status") but the model answered
                # from memory. Re-ask once with a hard instruction instead
                # of returning fabricated facts.
                if (
                    iterations == 0
                    and tools_schema
                    and not tools_unsupported_by_model
                    and not _nudged_for_tool
                ):
                    named = _explicitly_named_tool(messages, tool_names)
                    if named:
                        _nudged_for_tool = True
                        logger.info(
                            "Model answered directly despite user naming tool '%s' — nudging once",
                            named,
                        )
                        await _status(f"🔧 {named}...")
                        messages.append({
                            "role": "system",
                            "content": (
                                f"You must call the {named} tool now to answer this. "
                                "Do not invent values — use the tool result."
                            ),
                        })
                        continue
                if tools_unsupported_by_model:
                    note = (
                        "\n\n_⚠️ Tool calling isn't supported by this model, "
                        "so I answered without tools. Switch to a "
                        "tool-capable model (e.g. `qwen2.5`, `llama3.1`) "
                        "with `/setmodel` to enable web/file tools._"
                    )
                    content = (content + note).strip()
                if not tools_schema and iterations == 0:
                    logger.info(
                        "Agent loop ran with no tools registered — plain chat only. "
                        "Check AGENT_ENABLED and the tool switches in config/config.py."
                    )
                logger.info(
                    "Agent finished | user=%d | iterations=%d | duration=%.2fs",
                    user_id, iterations, time.monotonic() - start,
                )
                # Append final assistant message to history
                messages.append({"role": "assistant", "content": content})
                return LoopResult(
                    content=content,
                    tool_calls_made=tool_calls_made,
                    iterations=iterations,
                    duration=time.monotonic() - start,
                )

            # ── Tool call(s) ──────────────────────────────────────────────
            # Append the assistant's "want to call tools" message
            messages.append({
                "role": "assistant",
                "content": content or "",
            })

            # The iteration budget counts individual tool CALLS, not
            # rounds — otherwise one round of N parallel calls spends
            # the whole budget on a single "iteration". Slice an
            # oversized batch to what is left; surplus calls are
            # reported to the model as stopped-by-limit.
            remaining = self._max_iterations - iterations
            if remaining <= 0:
                continue  # the limit check at the top of the loop exits
            batch = list(tool_calls)[:remaining]
            skipped = len(tool_calls) - len(batch)

            for tc in batch:
                if cancel_event and cancel_event.is_set():
                    break

                iterations += 1
                tool_name = tc.get("name", "unknown")
                arguments = _normalize_tool_arguments(tc.get("arguments", {}))

                await _status(f"🔧 {tool_name}({_fmt_args(arguments)})")
                logger.info(
                    "Agent tool call | user=%d | tool=%s | args=%s",
                    user_id, tool_name, _safe_args_summary(arguments),
                )

                # Check if the tool requires confirmation
                tool = self._registry.get(tool_name)
                if tool is None:
                    result_dict = {"success": False, "error": f"Unknown tool: {tool_name}"}
                else:
                    from tools.registry import PermissionLevel
                    needs_confirm = tool.permission == PermissionLevel.CONFIRM

                    if needs_confirm:
                        confirm_desc = _build_confirm_description(tool_name, arguments, tool)
                        await _status(f"⏳ Awaiting confirmation for {tool_name}...")
                        approved, op_id = await self._confirm.request(
                            user_id,
                            confirm_desc,
                            on_pending=confirmation_callback,
                        )
                        if not approved:
                            result_dict = {
                                "success": False,
                                "error": f"Operation '{tool_name}' was denied by the user.",
                            }
                            logger.info("Tool denied by user | tool=%s | user=%d", tool_name, user_id)
                        else:
                            result = await self._registry.execute(tool_name, arguments, user_id)
                            result_dict = result.to_dict()
                    else:
                        result = await self._registry.execute(tool_name, arguments, user_id)
                        result_dict = result.to_dict()

                tool_calls_made.append({
                    "tool": tool_name,
                    "arguments": arguments,
                    "result": result_dict,
                })

                # Append tool result to messages
                messages.append({
                    "role": "tool",
                    "content": json.dumps(result_dict, ensure_ascii=False, default=str),
                })

                if not result_dict.get("success"):
                    logger.warning(
                        "Tool failed | tool=%s | error=%s",
                        tool_name, result_dict.get("error"),
                    )
                    # Continue — let the model recover

            if skipped:
                logger.warning(
                    "Agent tool batch truncated | executed=%d skipped=%d | user=%d",
                    len(batch), skipped, user_id,
                )
                messages.append({
                    "role": "tool",
                    "content": json.dumps({
                        "success": False,
                        "error": (
                            f"{skipped} further tool call(s) in this batch were "
                            "not executed: the tool-call limit was reached."
                        ),
                    }, ensure_ascii=False),
                })


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _explicitly_named_tool(messages: list[dict], tool_names: list[str]) -> Optional[str]:
    """Return the tool name the user explicitly invoked, if any.

    Matches a whole-word tool name (e.g. "device_status") at the start of
    the newest user message, so "device_status" or "weather tokyo" trigger
    the nudge while normal questions ("what's the weather?") don't.
    """
    if not tool_names:
        return None
    user_text = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            user_text = (msg.get("content") or "").strip().lower()
            break
    if not user_text:
        return None
    first_token = user_text.split()[0].strip("`'\".,:;()[]{}") if user_text.split() else ""
    for name in tool_names:
        lname = name.lower()
        if first_token == lname or user_text == lname or user_text.startswith(lname + " "):
            return name
    return None


def _normalize_tool_arguments(raw) -> dict:
    """Coerce model-supplied tool arguments to a dict.

    Some Ollama versions/models deliver arguments as a JSON string
    instead of an object; handlers (and the status formatter) assume a
    dict. Parse strings, and degrade anything unusable to {} so the
    registry returns a structured error rather than crashing the loop.
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _fmt_args(args, max_len: int = 60) -> str:
    """Format arguments for a status message (tolerates non-dict input)."""
    if not isinstance(args, dict) or not _normalize_tool_arguments(args):
        return ""
    parts = []
    for k, v in args.items():
        v_str = str(v)
        if len(v_str) > 30:
            v_str = v_str[:27] + "..."
        parts.append(f"{k}={v_str!r}")
    result = ", ".join(parts)
    return result[:max_len] + ("..." if len(result) > max_len else "")


def _safe_args_summary(args) -> str:
    """Summarize args for log, omitting large values."""
    if not isinstance(args, dict):
        return str(args)[:200]
    summary = {}
    for k, v in args.items():
        v_str = str(v)
        summary[k] = v_str[:100] if len(v_str) > 100 else v_str
    return str(summary)


def _build_confirm_description(tool_name: str, arguments: dict, tool) -> str:
    """Build a human-readable confirmation description."""
    if tool.confirm_message:
        try:
            # Allow simple {args[key]} substitution
            class _ArgProxy:
                def __init__(self, d):
                    self._d = d
                def __getitem__(self, k):
                    v = self._d.get(k, "")
                    if k == "content_len":
                        return str(len(self._d.get("content", "")))
                    # Code/command previews must stay readable enough
                    # for an informed approval — keep more than 80
                    # chars, and mark truncation explicitly.
                    limit = 1200 if k in ("code", "command") else 300
                    text = str(v)
                    return text[:limit] + ("…" if len(text) > limit else "")
            return tool.confirm_message.format(args=_ArgProxy(arguments))
        except Exception:
            pass

    # Default: show tool name + first argument
    if arguments:
        first_key, first_val = next(iter(arguments.items()))
        val_str = str(first_val)
        if len(val_str) > 100:
            val_str = val_str[:97] + "..."
        return f"`{tool_name}({first_key}={val_str!r})`"
    return f"`{tool_name}()`"
