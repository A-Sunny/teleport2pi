"""
TelePort2PI — Process-wide service state.

Holds the live singletons (Ollama client, memory manager, agent, tool
registry, skill manager) and the loaded config.

These MUST NOT live in ``Application.bot_data`` when persistence is
enabled: PTB replaces ``bot_data`` wholesale with the loaded
persistence state at ``initialize()`` (wiping anything set beforehand).
Module-level state is immune to that. Live per-user agent cancel events
also live here (not in ``user_data``): they are asyncio objects that
must never be serialized by the (JSON) persistence layer.
"""

from __future__ import annotations

from typing import Optional

# Populated once in bot.main() before polling starts.
config = None            # TelePortConfig
ollama = None            # OllamaClient
memory = None            # MemoryManager
agent = None             # Agent | None
tool_registry = None     # ToolRegistry | None
skill_manager = None     # SkillManager | None
agent_enabled: bool = False

# Live per-user agent cancel events (asyncio.Event objects). Kept OUT of
# context.user_data on purpose: user_data is JSON-persisted (see the
# JsonFilePersistence in bot/bot.py) and asyncio events are not
# serializable — storing one there would break every persistence cycle.
_agent_cancel_events: dict[int, object] = {}


def get_ollama():
    return ollama


def get_memory():
    return memory


def get_agent():
    return agent


def get_tool_registry():
    return tool_registry


def get_skill_manager():
    return skill_manager


def set_agent_cancel_event(user_id: int, event) -> None:
    _agent_cancel_events[int(user_id)] = event


def get_agent_cancel_event(user_id: int):
    return _agent_cancel_events.get(int(user_id))


def clear_agent_cancel_event(user_id: int, event=None) -> None:
    """Remove a user's cancel event (only if it is still *event*, when given)."""
    key = int(user_id)
    if event is None or _agent_cancel_events.get(key) is event:
        _agent_cancel_events.pop(key, None)


def get_config():
    return config


def allowed_user_ids() -> Optional[list]:
    if config is None:
        return None
    return list(config.ALLOWED_USER_IDS or [])


def default_model() -> str:
    if config is None:
        return ""
    return config.DEFAULT_MODEL


def system_prompt() -> str:
    if config is None:
        return ""
    return config.SYSTEM_PROMPT or ""
