"""
TelePort2PI — Agent
Top-level Agent class that wires together OllamaClient, ToolRegistry,
SkillManager, ConfirmationManager, and the AgentLoop.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from .loop import AgentLoop, LoopResult
from .confirmation import ConfirmationManager

logger = logging.getLogger(__name__)

# Always-on guidance appended to the system prompt in agent mode so the
# model uses tools sensibly even when it has no skill loaded.
AGENT_GUIDANCE = """

## Tool use guidelines
- When you call web_search, summarize the findings in your own words for the user — do NOT paste the raw result list. Mention the key points, then list at most 3 of the most relevant source links.
- When listing files or reading them, a bare name (e.g. "test.txt" or just "list_files") means "look in the workspace" — try the default workspace path first; only ask the user for a full path if the tool reports it wasn't found.
- For weather: if the user didn't name a place (e.g. just "what's the weather?" or "weather today"), call the weather tool with an EMPTY location — it auto-detects this device's location. Never ask the user for a location in that case.
- NEVER invent device facts. CPU model/cores, temperature, load, RAM, swap, disk space, uptime, hostname and IPs change constantly and you cannot know them — ALWAYS call the device_status tool for any device/system question, and base your answer only on its output.
- If the user names a tool directly (e.g. sends just "device_status", "weather", "web_search qwen"), CALL that tool immediately — do not answer from memory and do not ask clarifying questions first.
- For current/factual information (weather, system state, web results), use the matching tool instead of guessing. If a tool is needed, call it BEFORE replying.
- Keep answers concise and useful; cite links when summarizing web results.
"""


@dataclass
class AgentResult:
    """Public result from Agent.run()."""
    content: str
    tool_calls_made: list[dict] = field(default_factory=list)
    iterations: int = 0
    duration: float = 0.0
    cancelled: bool = False
    hit_iteration_limit: bool = False


class Agent:
    """
    High-level agent facade used by bot.py.

    Responsibilities:
      - Building the system prompt (base + memory + active skills).
      - Running the AgentLoop.
      - Providing a confirmation_manager for Telegram callback handlers.

    It does NOT know about Telegram message objects — that's bot.py's job.
    """

    def __init__(
        self,
        ollama,              # OllamaClient
        registry,            # ToolRegistry
        skill_manager=None,  # SkillManager (optional)
        max_iterations: int = 10,
        confirmation_timeout: int = 60,
        tool_timeout: int = 30,
    ) -> None:
        self._ollama = ollama
        self._registry = registry
        self._skill_manager = skill_manager
        self.confirmation_manager = ConfirmationManager(timeout=confirmation_timeout)
        self._loop = AgentLoop(
            ollama=ollama,
            registry=registry,
            confirmation_manager=self.confirmation_manager,
            max_iterations=max_iterations,
            tool_timeout=tool_timeout,
            skill_manager=skill_manager,
        )

    async def run(
        self,
        messages: list[dict],
        model: str,
        user_id: int,
        cancel_event: Optional[asyncio.Event] = None,
        status_callback: Optional[Callable[[str], Awaitable[None]]] = None,
        confirmation_callback: Optional[Callable[[str, str], Awaitable[None]]] = None,
        active_skills: Optional[list[str]] = None,
    ) -> AgentResult:
        """
        Run the agent loop for one user request.

        Args:
            messages:        Full conversation history including system prompt and new user message.
                             The agent may append to this list.
            model:           Ollama model name.
            user_id:         Telegram user ID.
            cancel_event:    asyncio.Event that /cancel sets.
            status_callback: Called with short progress strings.
            confirmation_callback: Async callable ``(op_id, description)``
                invoked when a CONFIRM tool needs approval, so the caller
                can render a confirmation UI bound to the right chat.
            active_skills:   List of skill names to inject into system prompt.

        Returns:
            AgentResult with final content and metadata.
        """
        # Always append tool-use guidance so search results get summarized
        # and bare filenames resolve against the workspace.
        messages = self._append_guidance(messages)

        # Inject skill content into system message if skills are requested
        if active_skills and self._skill_manager:
            messages = self._inject_skills(messages, active_skills)

        result: LoopResult = await self._loop.run(
            messages=messages,
            model=model,
            user_id=user_id,
            cancel_event=cancel_event,
            status_callback=status_callback,
            confirmation_callback=confirmation_callback,
        )

        return AgentResult(
            content=result.content,
            tool_calls_made=result.tool_calls_made,
            iterations=result.iterations,
            duration=result.duration,
            cancelled=result.cancelled,
            hit_iteration_limit=result.hit_iteration_limit,
        )

    def _append_guidance(self, messages: list[dict]) -> list[dict]:
        """Append AGENT_GUIDANCE to the system message (create one if absent)."""
        out = [dict(m) for m in messages]
        for i, msg in enumerate(out):
            if msg.get("role") == "system":
                out[i] = {"role": "system", "content": (msg.get("content") or "") + AGENT_GUIDANCE}
                return out
        out.insert(0, {"role": "system", "content": AGENT_GUIDANCE.strip()})
        return out

    def _inject_skills(self, messages: list[dict], skill_names: list[str]) -> list[dict]:
        """Inject active skill content into the system message."""
        if not self._skill_manager:
            return messages

        skill_texts = []
        for name in skill_names:
            try:
                content = self._skill_manager.load_skill(name)
                if content:
                    skill_texts.append(f"## Skill: {name}\n\n{content}")
            except Exception as e:
                logger.warning("Failed to load skill '%s': %s", name, e)

        if not skill_texts:
            return messages

        skill_block = "\n\n---\n\n".join(skill_texts)
        injected = messages[:]

        # Find existing system message and append, or prepend a new one
        for i, msg in enumerate(injected):
            if msg.get("role") == "system":
                injected[i] = {
                    "role": "system",
                    "content": msg["content"] + f"\n\n{skill_block}",
                }
                return injected

        # No system message — prepend one
        injected.insert(0, {"role": "system", "content": skill_block})
        return injected
