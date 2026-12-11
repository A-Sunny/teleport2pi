"""
TelePort2PI — Process-wide service state.

Holds the live singletons (Ollama client, memory manager, agent, tool
registry, skill manager) and the loaded config.

These MUST NOT live in ``Application.bot_data`` when persistence is
enabled: PTB replaces ``bot_data`` wholesale with the loaded pickle at
``initialize()`` (wiping anything set beforehand) and deepcopies+pickles
it every cycle (service objects with locks/connections are unpicklable).
Module-level state is immune to both.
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
