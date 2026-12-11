"""
TelePort2PI — Python Execution Tool
Provides: python_exec

Security:
  - Runs in a subprocess, NOT in the main bot process.
  - No access to the bot's environment (secrets stripped).
  - Hard timeout enforced.
  - stdout/stderr truncated.
  - Disabled by default (PYTHON_TOOL_ENABLED = False).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile

logger = logging.getLogger(__name__)


def make_python_tool(workspace_dir: str, timeout: int = 30, max_output: int = 10000) -> dict:
    """Return python_exec handler."""

    def python_exec(code: str) -> dict:
        """
        Execute Python code in an isolated subprocess.
        Returns stdout, stderr, and the exit code.
        """
        # Write code to a temp file to avoid shell injection via -c
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".py",
                prefix="teleport2pi_exec_",
                delete=False,
                encoding="utf-8",
            ) as f:
                f.write(code)
                tmpfile = f.name
        except OSError as e:
            return {"success": False, "error": f"Failed to create temp file: {e}"}

        # Build a clean env — no secrets
        safe_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "LANG": os.environ.get("LANG", "en_US.UTF-8"),
            "PYTHONUNBUFFERED": "1",
        }
        venv = os.environ.get("VIRTUAL_ENV")
        if venv:
            safe_env["VIRTUAL_ENV"] = venv
            safe_env["PATH"] = f"{venv}/bin:{safe_env['PATH']}"

        try:
            proc = subprocess.run(
                [sys.executable, tmpfile],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=workspace_dir,
                env=safe_env,
            )
        except subprocess.TimeoutExpired:
            return {"success": False, "error": f"Python execution timed out after {timeout}s."}
        except OSError as e:
            return {"success": False, "error": f"Failed to run Python: {e}"}
        finally:
            try:
                os.unlink(tmpfile)
            except OSError:
                pass

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        output_parts = []
        if stdout:
            output_parts.append(stdout)
        if stderr:
            output_parts.append(f"[stderr]\n{stderr}")
        output = "\n".join(output_parts)

        if len(output) > max_output:
            output = output[:max_output] + f"\n... (truncated at {max_output} chars)"

        success = proc.returncode == 0
        result: dict = {
            "success": success,
            "output": output,
            "returncode": proc.returncode,
        }
        if not success:
            result["error"] = f"Python script exited with code {proc.returncode}"
        return result

    return {"python_exec": python_exec}


def register_python_tool(
    registry,
    workspace_dir: str,
    timeout: int = 30,
    max_output: int = 10000,
) -> None:
    """Register python_exec into the given ToolRegistry."""
    from .registry import Tool, PermissionLevel

    handlers = make_python_tool(
        workspace_dir=workspace_dir,
        timeout=timeout,
        max_output=max_output,
    )

    registry.register(Tool(
        name="python_exec",
        description=(
            "Execute Python code in an isolated subprocess. "
            "Use for calculations, data processing, or testing code snippets. "
            "The code runs in the workspace directory. stdout and stderr are captured."
        ),
        parameters={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python code to execute",
                },
            },
            "required": ["code"],
        },
        handler=handlers["python_exec"],
        permission=PermissionLevel.CONFIRM,
        timeout=timeout,
        category="Python",
        # Show the code being approved (the loop caps the preview);
        # a bare "Execute Python code" would be a blind approval.
        confirm_message="Execute Python code:\n```python\n{args[code]}\n```",
    ))
