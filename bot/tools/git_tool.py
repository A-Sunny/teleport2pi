"""
TelePort2PI — Git Tools
Provides: git_status, git_diff, git_log (SAFE), git_commit (CONFIRM)

Only available when the workspace is a git repository.
All git operations run with GIT_TERMINAL_PROMPT=0 to prevent hanging.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from typing import Optional

logger = logging.getLogger(__name__)

# A commit/ref argument is model-controlled and SAFE tools run without
# confirmation, so it must never be able to act as a git option:
# "--output=<path>" would write the diff anywhere the user can write,
# "--ext-diff"/pager tricks are command execution, etc. Allow only a
# plain ref shape and reject anything option-like outright.
_VALID_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/^{}~@-]*$")
# ".." (range), ":" (rev:path / magic) and "//" are git constructs we
# never need here; also reject a trailing "." / ".lock" (ref locking).
_INVALID_REF_PARTS = ("..", ":", "//", "@{")


def _is_valid_ref(ref: str) -> bool:
    """True if *ref* is a plausible commit/branch/ref-name argument."""
    if not ref or ref.startswith("-"):
        return False
    if any(p in ref for p in _INVALID_REF_PARTS):
        return False
    if ref.endswith((".", ".lock")):
        return False
    return bool(_VALID_REF_RE.match(ref))

_GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "TelePort2PI Agent",
    "GIT_AUTHOR_EMAIL": "agent@localhost",
    "GIT_COMMITTER_NAME": "TelePort2PI Agent",
    "GIT_COMMITTER_EMAIL": "agent@localhost",
    "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
    "HOME": os.environ.get("HOME", "/tmp"),
    # Block protocol handlers (ext::, fd::, ...) so a crafted URL in the
    # repo/config cannot turn git into arbitrary command execution.
    "GIT_ALLOW_PROTOCOL": "https:http:ssh:git",
}


def _git(args: list[str], cwd: str, timeout: int = 30) -> tuple[bool, str]:
    """Run a git command and return (success, output)."""
    try:
        proc = subprocess.run(
            ["git"] + args,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env=_GIT_ENV,
        )
        output = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr.strip() else "")
        return proc.returncode == 0, output.strip()
    except FileNotFoundError:
        return False, "git not found. Install git first."
    except subprocess.TimeoutExpired:
        return False, f"git command timed out after {timeout}s"
    except OSError as e:
        return False, f"OS error: {e}"


def _is_git_repo(workspace_dir: str) -> bool:
    ok, _ = _git(["rev-parse", "--is-inside-work-tree"], cwd=workspace_dir, timeout=5)
    return ok


def make_git_tools(workspace_dir: str, max_output: int = 20000) -> dict:
    """Return git tool handlers."""

    def git_status() -> dict:
        ok, out = _git(["status", "--short", "--branch"], cwd=workspace_dir)
        if not ok and not out:
            out = "Not a git repository or git not available."
        output = out[:max_output] if len(out) > max_output else out
        return {"success": ok, "output": output}

    def git_diff(
        staged: bool = False,
        path: Optional[str] = None,
        commit: Optional[str] = None,
    ) -> dict:
        if commit and not _is_valid_ref(str(commit)):
            logger.warning("Blocked invalid git_diff ref: %r", commit)
            return {
                "success": False,
                "error": (
                    f"Invalid commit/ref {commit!r}. Pass a plain commit hash, "
                    "branch, or tag name (options like '--output=…' are not allowed)."
                ),
            }
        args = ["diff"]
        if staged:
            args.append("--staged")
        if commit:
            args.append(str(commit))
        if path:
            args += ["--", str(path)]
        ok, out = _git(args, cwd=workspace_dir)
        output = out[:max_output] + ("\n... (truncated)" if len(out) > max_output else "")
        return {"success": ok, "output": output or "(no diff)"}

    def git_log(max_count: int = 10, oneline: bool = True) -> dict:
        try:
            count = int(max_count)  # model may send a string
        except (TypeError, ValueError):
            count = 10
        args = ["log", f"--max-count={max(1, min(count, 50))}"]
        if oneline:
            args.append("--oneline")
        ok, out = _git(args, cwd=workspace_dir)
        output = out[:max_output] if len(out) > max_output else out
        return {"success": ok, "output": output or "(no commits)"}

    def git_commit(message: str) -> dict:
        if not message.strip():
            return {"success": False, "error": "Commit message cannot be empty."}
        # Stage all tracked changes before committing
        ok_add, _ = _git(["add", "-u"], cwd=workspace_dir)
        if not ok_add:
            return {"success": False, "error": "git add -u failed — check git status first."}
        ok, out = _git(["commit", "-m", message], cwd=workspace_dir)
        return {"success": ok, "output": out}

    return {
        "git_status": git_status,
        "git_diff": git_diff,
        "git_log": git_log,
        "git_commit": git_commit,
    }


def register_git_tools(
    registry,
    workspace_dir: str,
    max_output: int = 20000,
) -> None:
    """Register git tools into the given ToolRegistry."""
    from .registry import Tool, PermissionLevel

    if not _is_git_repo(workspace_dir):
        logger.info("Workspace is not a git repository — git tools not registered.")
        return

    handlers = make_git_tools(workspace_dir=workspace_dir, max_output=max_output)

    registry.register(Tool(
        name="git_status",
        description="Show the current git status of the workspace (branch, staged/unstaged changes).",
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
        },
        handler=handlers["git_status"],
        permission=PermissionLevel.SAFE,
        category="Git",
    ))

    registry.register(Tool(
        name="git_diff",
        description=(
            "Show git diff for the workspace. "
            "Set staged=true to see staged changes. "
            "Optionally specify a path or commit."
        ),
        parameters={
            "type": "object",
            "properties": {
                "staged": {
                    "type": "boolean",
                    "description": "If true, show staged (--cached) diff (default: false)",
                },
                "path": {
                    "type": "string",
                    "description": "Limit diff to a specific file or directory (optional)",
                },
                "commit": {
                    "type": "string",
                    "description": "Compare against a specific commit hash or ref (optional)",
                },
            },
            "required": [],
        },
        handler=handlers["git_diff"],
        permission=PermissionLevel.SAFE,
        category="Git",
    ))

    registry.register(Tool(
        name="git_log",
        description="Show recent git commit history.",
        parameters={
            "type": "object",
            "properties": {
                "max_count": {
                    "type": "integer",
                    "description": "Maximum number of commits to show (default: 10, max: 50)",
                },
                "oneline": {
                    "type": "boolean",
                    "description": "Use compact one-line format (default: true)",
                },
            },
            "required": [],
        },
        handler=handlers["git_log"],
        permission=PermissionLevel.SAFE,
        category="Git",
    ))

    registry.register(Tool(
        name="git_commit",
        description=(
            "Stage all tracked changes (git add -u) and create a git commit. "
            "Review changes with git_diff first. Requires confirmation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "Commit message",
                },
            },
            "required": ["message"],
        },
        handler=handlers["git_commit"],
        permission=PermissionLevel.CONFIRM,
        category="Git",
        confirm_message="Git commit: \"{args[message]}\"",
    ))
