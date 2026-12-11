"""
TelePort2PI — Shell Tool
Provides: run_command

Security model:
  - Commands run in the configured workspace directory.
  - Environment is sanitized: secrets are never exposed.
  - Hard timeout enforced via subprocess.
  - stdout+stderr truncated to max_output.
  - Every command runs only after explicit Telegram confirmation
    (enforced by the agent loop via PermissionLevel.CONFIRM). The
    read-only allowlist below classifies commands for display/audit;
    it never bypasses confirmation.
  - Disabled by default (SHELL_TOOL_ENABLED = False).
"""

from __future__ import annotations

import logging
import os
import shlex
import subprocess
from typing import Optional

logger = logging.getLogger(__name__)

# Read-only commands allowed to run without confirmation. Deliberately
# excludes interpreters (python*), package managers that can install
# (pip install), and anything that writes. Subcommand allowlists below
# further restrict git/pip/systemctl/ollama.
_SAFE_COMMAND_PREFIXES = {
    "pwd", "ls", "find", "grep", "cat", "head", "tail", "wc",
    "diff", "stat", "file", "which", "whereis",
    "git",        # read-only subcommands checked separately
    "pip", "pip3",  # only --version / show / list / freeze
    "uname", "hostname", "whoami", "id", "uptime", "df", "du", "free",
    "ollama",     # only list / ps / show checked separately
    "systemctl",  # status only — checked separately
}

# git sub-commands that are safe without confirmation
_SAFE_GIT_SUBCMDS = {"status", "diff", "log", "show", "branch", "remote", "fetch", "--version", "describe", "rev-parse"}

# pip sub-commands that are safe without confirmation
_SAFE_PIP_SUBCMDS = {"--version", "show", "list", "freeze"}

# systemctl sub-commands that are safe without confirmation
_SAFE_SYSTEMCTL_SUBCMDS = {"status", "is-active", "is-enabled", "list-units"}

# ollama sub-commands that are safe without confirmation (read-only)
_SAFE_OLLAMA_SUBCMDS = {"list", "ps", "show"}


def _is_safe_command(cmd_parts: list[str]) -> bool:
    """Return True if the command is read-only and may skip confirmation.

    Note: this is advisory — the tool is registered CONFIRM-level, so the
    agent loop always asks first. The verdict is recorded in the tool
    result so the confirmation dialog can show it.
    """
    if not cmd_parts:
        return False
    binary = os.path.basename(cmd_parts[0]).lower()
    if binary not in _SAFE_COMMAND_PREFIXES:
        return False

    # Shell metacharacters would let a "safe" first token chain into a
    # second, unsafe command — only reached when a raw string is split,
    # but cheap insurance if this predicate is ever reused on raw text.
    if any(metachar in " ".join(cmd_parts) for metachar in (";", "&&", "||", "|", ">", "<", "`")):
        return False

    if binary == "git":
        if len(cmd_parts) < 2:
            return False
        return cmd_parts[1] in _SAFE_GIT_SUBCMDS

    if binary in ("pip", "pip3"):
        if len(cmd_parts) < 2:
            return False
        return cmd_parts[1] in _SAFE_PIP_SUBCMDS

    if binary == "systemctl":
        if len(cmd_parts) < 2:
            return False
        return cmd_parts[1] in _SAFE_SYSTEMCTL_SUBCMDS

    if binary == "ollama":
        if len(cmd_parts) < 2:
            return False
        return cmd_parts[1] in _SAFE_OLLAMA_SUBCMDS

    return True


def _build_safe_env(extra: Optional[dict] = None) -> dict:
    """
    Build a sanitized environment dict for subprocess execution.
    Strips secrets from the environment. Never passes the Telegram token,
    API keys, passwords, or private key material.
    """
    # Start with a minimal safe baseline
    safe_env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": os.environ.get("LANG", "en_US.UTF-8"),
        "USER": os.environ.get("USER", ""),
        "LOGNAME": os.environ.get("LOGNAME", ""),
        "SHELL": os.environ.get("SHELL", "/bin/sh"),
        "TERM": "xterm",
        "PYTHONUNBUFFERED": "1",
        "GIT_TERMINAL_PROMPT": "0",  # prevent git from asking for credentials
    }

    # Add virtual environment if active
    virtual_env = os.environ.get("VIRTUAL_ENV")
    if virtual_env:
        safe_env["VIRTUAL_ENV"] = virtual_env
        safe_env["PATH"] = f"{virtual_env}/bin:{safe_env['PATH']}"

    if extra:
        safe_env.update(extra)

    return safe_env


def make_shell_tool(workspace_dir: str, timeout: int = 30, max_output: int = 20000) -> dict:
    """
    Return a dict of shell tool handlers.
    workspace_dir: absolute path used as working directory and sandbox.
    """

    def run_command(command: str) -> dict:
        """Execute a shell command in the workspace directory."""
        try:
            parts = shlex.split(command)
        except ValueError as e:
            return {"success": False, "error": f"Invalid command syntax: {e}"}

        if not parts:
            return {"success": False, "error": "Empty command."}

        safe = _is_safe_command(parts)
        logger.info(
            "Shell | safe=%s | cmd=%s", safe, command[:200]
        )

        env = _build_safe_env()

        try:
            proc = subprocess.run(
                parts,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=workspace_dir,
                env=env,
            )
        except FileNotFoundError:
            return {"success": False, "error": f"Command not found: {parts[0]}"}
        except subprocess.TimeoutExpired:
            return {"success": False, "error": f"Command timed out after {timeout}s: {command}"}
        except OSError as e:
            return {"success": False, "error": f"OS error running command: {e}"}

        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        combined = ""

        if stdout:
            combined += stdout
        if stderr:
            combined += ("\n" if combined else "") + f"[stderr]\n{stderr}"

        if len(combined) > max_output:
            combined = combined[:max_output] + f"\n... (truncated at {max_output} chars)"

        success = proc.returncode == 0
        result: dict = {
            "success": success,
            "output": combined,
            "returncode": proc.returncode,
            "read_only": safe,
        }
        if not success:
            result["error"] = f"Command exited with code {proc.returncode}"

        return result

    return {"run_command": run_command}


def register_shell_tool(
    registry,
    workspace_dir: str,
    timeout: int = 30,
    max_output: int = 20000,
) -> None:
    """Register run_command into the given ToolRegistry."""
    from .registry import Tool, PermissionLevel

    handlers = make_shell_tool(
        workspace_dir=workspace_dir,
        timeout=timeout,
        max_output=max_output,
    )

    registry.register(Tool(
        name="run_command",
        description=(
            "Run a shell command in the workspace directory. "
            "Every command requires the user's explicit confirmation before it runs. "
            "Working directory is always the configured workspace."
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command to execute",
                },
            },
            "required": ["command"],
        },
        handler=handlers["run_command"],
        permission=PermissionLevel.CONFIRM,
        timeout=timeout,
        category="System",
        confirm_message="Run shell command: `{args[command]}`",
    ))
