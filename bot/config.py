"""
TelePort2PI — Config loader.

Single source of truth for configuration. Loads ``config/config.py``
(executed once via importlib — the user's file is plain Python) and
exposes typed attributes with safe fallbacks for anything missing, so
older configs keep working when new settings appear.

Usage:
    from config import get_config
    cfg = get_config()
    cfg.DEFAULT_MODEL, cfg.AGENT_ENABLED, ...

The underlying module is cached (loaded once per process); call
``load_config()`` again only in tests that need a fresh read.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from dataclasses import dataclass, field
from typing import Optional

# Defaults for anything the user's config doesn't define. Mirrors
# config/config.example.py — keep in sync when adding settings.
_DEFAULTS: dict = {
    "TELEGRAM_BOT_TOKEN": "",
    "ALLOWED_USER_IDS": [],
    "OLLAMA_BASE_URL": "http://localhost:11434",
    "DEFAULT_MODEL": "openbmb/minicpm5:latest",
    "OLLAMA_CONTEXT_SIZE": 131072,
    "OLLAMA_REQUEST_TIMEOUT_SECONDS": 600,
    "AVAILABLE_MODELS": ["openbmb/minicpm5:latest", "qwen2.5:7b", "qwen2.5:1.5b", "llama3.1:8b"],
    "RATE_LIMIT_PER_MINUTE": 10,
    "MAX_HISTORY_TURNS": 10,
    "SESSION_TIMEOUT_SECONDS": 3600,
    "LOG_LEVEL": "INFO",
    "LOG_FILE": "logs/teleport2pi.log",
    "SYSTEM_PROMPT": "You are a helpful, concise AI assistant.",
    "AGENT_ENABLED": True,
    "MAX_TOOL_ITERATIONS": 10,
    "WORKSPACE_DIR": "",
    "TOOL_TIMEOUT": 30,
    "MAX_TOOL_OUTPUT": 20000,
    "CONFIRMATION_TIMEOUT_SECONDS": 120,
    "SHELL_TOOL_ENABLED": False,
    "PYTHON_TOOL_ENABLED": False,
    "GIT_TOOLS_ENABLED": True,
    "WEB_SEARCH_ENABLED": False,
    "SKILLS_DIR": "skills",
}


@dataclass
class TelePortConfig:
    """Typed view over config/config.py with defaults applied."""

    TELEGRAM_BOT_TOKEN: str = _DEFAULTS["TELEGRAM_BOT_TOKEN"]
    ALLOWED_USER_IDS: list = field(default_factory=lambda: list(_DEFAULTS["ALLOWED_USER_IDS"]))
    OLLAMA_BASE_URL: str = _DEFAULTS["OLLAMA_BASE_URL"]
    DEFAULT_MODEL: str = _DEFAULTS["DEFAULT_MODEL"]
    OLLAMA_CONTEXT_SIZE: Optional[int] = _DEFAULTS["OLLAMA_CONTEXT_SIZE"]
    OLLAMA_REQUEST_TIMEOUT_SECONDS: int = _DEFAULTS["OLLAMA_REQUEST_TIMEOUT_SECONDS"]
    AVAILABLE_MODELS: list = field(default_factory=lambda: list(_DEFAULTS["AVAILABLE_MODELS"]))
    RATE_LIMIT_PER_MINUTE: int = _DEFAULTS["RATE_LIMIT_PER_MINUTE"]
    MAX_HISTORY_TURNS: int = _DEFAULTS["MAX_HISTORY_TURNS"]
    SESSION_TIMEOUT_SECONDS: int = _DEFAULTS["SESSION_TIMEOUT_SECONDS"]
    LOG_LEVEL: str = _DEFAULTS["LOG_LEVEL"]
    LOG_FILE: str = _DEFAULTS["LOG_FILE"]
    SYSTEM_PROMPT: str = _DEFAULTS["SYSTEM_PROMPT"]
    AGENT_ENABLED: bool = _DEFAULTS["AGENT_ENABLED"]
    MAX_TOOL_ITERATIONS: int = _DEFAULTS["MAX_TOOL_ITERATIONS"]
    WORKSPACE_DIR: str = _DEFAULTS["WORKSPACE_DIR"]
    TOOL_TIMEOUT: int = _DEFAULTS["TOOL_TIMEOUT"]
    MAX_TOOL_OUTPUT: int = _DEFAULTS["MAX_TOOL_OUTPUT"]
    CONFIRMATION_TIMEOUT_SECONDS: int = _DEFAULTS["CONFIRMATION_TIMEOUT_SECONDS"]
    SHELL_TOOL_ENABLED: bool = _DEFAULTS["SHELL_TOOL_ENABLED"]
    PYTHON_TOOL_ENABLED: bool = _DEFAULTS["PYTHON_TOOL_ENABLED"]
    GIT_TOOLS_ENABLED: bool = _DEFAULTS["GIT_TOOLS_ENABLED"]
    WEB_SEARCH_ENABLED: bool = _DEFAULTS["WEB_SEARCH_ENABLED"]
    SKILLS_DIR: str = _DEFAULTS["SKILLS_DIR"]

    @classmethod
    def _coerce(cls, key: str, value):
        """Light type coercion so a hand-edited config can't crash the bot."""
        if value is None:
            return _DEFAULTS.get(key)
        # Booleans must stay booleans (bool is a subclass of int — check first)
        if isinstance(_DEFAULTS.get(key), bool):
            return bool(value)
        if isinstance(_DEFAULTS.get(key), int) and key != "OLLAMA_CONTEXT_SIZE":
            try:
                return int(value)
            except (TypeError, ValueError):
                return _DEFAULTS.get(key)
        if key == "OLLAMA_CONTEXT_SIZE":
            if value in (None, "", 0):
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                return _DEFAULTS.get(key)
        return value

    @classmethod
    def from_module(cls, module) -> "TelePortConfig":
        cfg = cls()
        for key in _DEFAULTS:
            if module is not None and hasattr(module, key):
                setattr(cfg, key, cls._coerce(key, getattr(module, key)))
        # Normalize paths that may be relative to the project
        cfg.OLLAMA_BASE_URL = str(cfg.OLLAMA_BASE_URL).rstrip("/") or _DEFAULTS["OLLAMA_BASE_URL"]
        try:
            cfg.ALLOWED_USER_IDS = [int(u) for u in (cfg.ALLOWED_USER_IDS or [])]
        except (TypeError, ValueError):
            cfg.ALLOWED_USER_IDS = []
        return cfg


_cached: Optional[TelePortConfig] = None


def default_config_path() -> str:
    """Absolute path to config/config.py (project root = parent of bot/)."""
    bot_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(bot_dir, "..", "config", "config.py"))


def load_config(path: Optional[str] = None, *, refresh: bool = False) -> TelePortConfig:
    """Load (or return the cached) TelePortConfig.

    Executes config/config.py once via importlib. Raises FileNotFoundError
    with a helpful message when the file is missing.
    """
    global _cached
    if _cached is not None and not refresh:
        return _cached

    config_path = path or default_config_path()
    if not os.path.exists(config_path):
        raise FileNotFoundError(
            f"config/config.py not found at {config_path}.\n"
            "Copy config/config.example.py to config/config.py and fill in your values."
        )

    spec = importlib.util.spec_from_file_location("teleport2pi_user_config", config_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load config from {config_path}")
    module = importlib.util.module_from_spec(spec)
    # Register under a unique name so `from config import ...` in the user
    # file (rare) doesn't clash with this loader module.
    sys.modules.setdefault("teleport2pi_user_config", module)
    spec.loader.exec_module(module)

    _cached = TelePortConfig.from_module(module)
    return _cached


def get_config() -> TelePortConfig:
    """Return the process-wide config (loading it on first use)."""
    return load_config()
