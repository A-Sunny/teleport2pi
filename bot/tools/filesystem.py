"""
TelePort2PI — Filesystem Tools
Provides: list_files, read_file, search_files, write_file, edit_file

Security model (read anywhere, write only in workspace):
  - Reads (list/read/search) may touch any path on the host — the user
    explicitly wants the agent to inspect the whole device.
  - Writes (write/edit) are confined to WORKSPACE_DIR (default
    ~/Documents/Teleport2PI): resolved with os.path.realpath(), then
    boundary-checked to block ../ traversal, absolute escapes, and
    symlinks pointing outside.
  - Max file size is enforced on reads.
  - Dangerous directories (.git, __pycache__, venv, node_modules) are
    excluded from search by default.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Directories excluded from search by default
_SEARCH_EXCLUDE_DIRS = {".git", "__pycache__", "venv", ".venv", "node_modules", ".tox", "dist", "build"}


def make_filesystem_tools(workspace_dir: str, max_output: int = 20000) -> list[dict]:
    """
    Return a list of tool-handler dicts for filesystem operations.
    workspace_dir: absolute path to the permitted root.
    max_output:    max characters to return from file reads/searches.

    Returns a list of dicts: {"tool": Tool, "handler": callable}
    Importers should use register_filesystem_tools() instead.
    """
    workspace = Path(os.path.realpath(workspace_dir))

    def _resolve_safe(rel_path: str) -> Path:
        """Resolve *rel_path* for WRITES: must stay inside the workspace.

        Relative paths resolve against the workspace; absolute paths are
        allowed only if they land inside it. Raises PermissionError
        otherwise. (Reads use _resolve_read instead — unrestricted.)
        """
        # Strip leading slashes / dots that could escape
        # Join with workspace to produce an absolute candidate
        if os.path.isabs(rel_path):
            candidate = Path(os.path.realpath(rel_path))
        else:
            candidate = Path(os.path.realpath(workspace / rel_path))
        # Must be workspace itself or a sub-path of it
        try:
            candidate.relative_to(workspace)
        except ValueError:
            raise PermissionError(
                f"Path '{rel_path}' is outside the permitted workspace. "
                f"Writes are confined to: {workspace}"
            )
        return candidate

    def _resolve_read(rel_path: str) -> tuple[Path, Path]:
        """Resolve *rel_path* for READS: anywhere on the host.

        Relative paths resolve against the workspace (so bare filenames
        land in Teleport2PI/), absolute paths are taken as-is. Returns
        (target, display_root) where display_root is the workspace for
        relative listings and "/" for absolute ones.
        """
        if os.path.isabs(rel_path):
            target = Path(os.path.realpath(rel_path))
            return target, Path("/")
        target = Path(os.path.realpath(workspace / rel_path))
        return target, workspace

    # ----------------------------------------------------------------
    # list_files
    # ----------------------------------------------------------------
    def _find_in_workspace(name: str) -> list[str]:
        """Find files/dirs whose basename is *name* under the workspace.

        Skips junk dirs (.git, venv, ...). Returns workspace-relative paths,
        capped at 10. Used when the user gives a bare name like "test.txt"
        and it doesn't exist at the workspace root.
        """
        found: list[str] = []
        if not workspace.exists():
            return found
        for root, dirs, files in os.walk(workspace):
            dirs[:] = [d for d in dirs if d not in _SEARCH_EXCLUDE_DIRS]
            root_path = Path(root)
            for entry in sorted(dirs) + sorted(files):
                if entry == name:
                    try:
                        found.append(str((root_path / entry).relative_to(workspace)))
                    except ValueError:
                        pass
                    if len(found) >= 10:
                        return found
        return found

    # ----------------------------------------------------------------
    # list_files
    # ----------------------------------------------------------------
    def list_files(path: str = ".", recursive: bool = False) -> dict:
        """List files and directories (anywhere; relative = workspace)."""
        if not path or path.strip() in (".", "./"):
            # Bare "list_files" with no path → the workspace is the intent
            path = "."
        target, display_root = _resolve_read(path)

        if not target.exists():
            candidates = _find_in_workspace(os.path.basename(path.rstrip("/"))) if path.strip("/") else []
            if candidates:
                return {
                    "success": False,
                    "error": (
                        f"'{path}' was not found at the workspace root, but similar "
                        f"entries exist in the workspace: {', '.join(candidates)}. "
                        "Retry list_files with one of those paths (or ask the user)."
                    ),
                }
            return {"success": False, "error": f"Path does not exist: {path}"}
        if not target.is_dir():
            return {"success": False, "error": f"Not a directory: {path}"}

        def _disp(p: Path) -> str:
            try:
                return str(p.relative_to(display_root))
            except ValueError:
                return str(p)

        try:
            entries = []
            if recursive:
                for root, dirs, files in os.walk(target):
                    # Filter hidden/excluded dirs in-place
                    dirs[:] = [d for d in sorted(dirs) if d not in _SEARCH_EXCLUDE_DIRS]
                    root_path = Path(root)
                    for d in sorted(dirs):
                        entries.append(f"📁 {_disp(root_path / d)}/")
                    for f in sorted(files):
                        entries.append(f"📄 {_disp(root_path / f)}")
            else:
                for item in sorted(target.iterdir()):
                    rel = _disp(item)
                    if item.is_dir():
                        entries.append(f"📁 {rel}/")
                    else:
                        size = item.stat().st_size
                        entries.append(f"📄 {rel} ({_fmt_size(size)})")

            if not entries:
                return {"success": True, "output": f"(empty directory: {path})"}

            output = "\n".join(entries)
            if len(output) > max_output:
                output = output[:max_output] + "\n... (truncated)"
            return {"success": True, "output": output}

        except OSError as e:
            return {"success": False, "error": f"OS error listing {path}: {e}"}

    # ----------------------------------------------------------------
    # read_file
    # ----------------------------------------------------------------
    def read_file(path: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> dict:
        """Read a text file (anywhere on the host), with optional line range."""
        target, _root = _resolve_read(path)

        if not target.exists():
            # Bare name ("test.txt") with no directory: look it up in the
            # workspace before giving up — find it, or ask the user.
            name = os.path.basename(path)
            if name and "/" not in path.strip("/"):
                candidates = _find_in_workspace(name)
                if len(candidates) == 1:
                    target = workspace / candidates[0]
                else:
                    hint = ""
                    if candidates:
                        hint = f" Similar files in the workspace: {', '.join(candidates)}."
                    return {
                        "success": False,
                        "error": (
                            f"File not found: '{path}'. Searched the workspace "
                            f"({workspace}).{hint} Ask the user for the full path."
                        ),
                    }
            else:
                return {"success": False, "error": f"File not found: {path}"}
        if not target.is_file():
            return {"success": False, "error": f"Not a file: {path}"}

        # Guard against huge binary files
        size = target.stat().st_size
        if size > 10 * 1024 * 1024:  # 10 MB hard cap
            return {
                "success": False,
                "error": f"File too large ({_fmt_size(size)}). Max readable size is 10 MB.",
            }

        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return {"success": False, "error": f"Cannot read file: {e}"}

        lines = text.splitlines(keepends=True)
        total_lines = len(lines)

        if start_line is not None or end_line is not None:
            s = (int(start_line) - 1) if start_line else 0
            e = int(end_line) if end_line else total_lines
            s = max(0, s)
            e = min(total_lines, e)
            selected = lines[s:e]
            text = "".join(selected)
            header = f"[{path}] lines {s+1}–{e} of {total_lines}\n"
        else:
            header = f"[{path}] ({total_lines} lines)\n"

        output = header + text
        if len(output) > max_output:
            output = output[:max_output] + f"\n... (truncated at {max_output} chars)"

        return {"success": True, "output": output}

    # ----------------------------------------------------------------
    # search_files
    # ----------------------------------------------------------------
    def search_files(
        query: str,
        path: str = ".",
        file_pattern: Optional[str] = None,
        max_results: int = 50,
        include_hidden: bool = False,
    ) -> dict:
        """Search for text or regex patterns inside files (anywhere)."""
        target, display_root = _resolve_read(path)

        if not target.exists():
            return {"success": False, "error": f"Path does not exist: {path}"}

        try:
            pattern = re.compile(query, re.IGNORECASE)
        except re.error as e:
            # Fall back to literal search if invalid regex
            pattern = re.compile(re.escape(query), re.IGNORECASE)

        matches = []

        for root, dirs, files in os.walk(target):
            # Exclude junk dirs
            dirs[:] = sorted([
                d for d in dirs
                if (include_hidden or not d.startswith(".")) and d not in _SEARCH_EXCLUDE_DIRS
            ])

            for filename in sorted(files):
                if include_hidden is False and filename.startswith("."):
                    continue
                if file_pattern and not fnmatch.fnmatch(filename, file_pattern):
                    continue

                filepath = Path(root) / filename

                # Skip binary / very large files
                try:
                    size = filepath.stat().st_size
                    if size > 5 * 1024 * 1024:
                        continue
                except OSError:
                    continue

                try:
                    text = filepath.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue

                rel = filepath.relative_to(display_root) if filepath.is_relative_to(display_root) else filepath
                for lineno, line in enumerate(text.splitlines(), 1):
                    if pattern.search(line):
                        matches.append(f"{rel}:{lineno}: {line.rstrip()}")
                        if len(matches) >= max_results:
                            break
                if len(matches) >= max_results:
                    break

        if not matches:
            return {"success": True, "output": f"No matches found for: {query}"}

        header = f"Found {len(matches)} match(es) for '{query}':\n"
        output = header + "\n".join(matches)
        if len(output) > max_output:
            output = output[:max_output] + "\n... (truncated)"
        truncated_note = "\n(results truncated — increase max_results or narrow search)" if len(matches) >= max_results else ""
        return {"success": True, "output": output + truncated_note}

    # ----------------------------------------------------------------
    # write_file
    # ----------------------------------------------------------------
    def write_file(path: str, content: str) -> dict:
        """Create or overwrite a file in the workspace."""
        try:
            target = _resolve_safe(path)
        except PermissionError as e:
            return {"success": False, "error": str(e)}

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return {
                "success": True,
                "output": f"Written {len(content)} chars to {path}",
            }
        except OSError as e:
            return {"success": False, "error": f"Cannot write file: {e}"}

    # ----------------------------------------------------------------
    # edit_file
    # ----------------------------------------------------------------
    def edit_file(path: str, old_content: str, new_content: str) -> dict:
        """
        Replace an exact string in a file with new content.
        Prefers targeted edits over replacing the entire file.
        Returns an error if old_content is not found exactly once.
        """
        try:
            target = _resolve_safe(path)
        except PermissionError as e:
            return {"success": False, "error": str(e)}

        if not target.exists():
            return {"success": False, "error": f"File not found: {path}"}

        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return {"success": False, "error": f"Cannot read file: {e}"}

        occurrences = text.count(old_content)
        if occurrences == 0:
            return {
                "success": False,
                "error": (
                    f"edit_file: old_content not found in {path}. "
                    "Read the file first to confirm the exact text."
                ),
            }
        if occurrences > 1:
            return {
                "success": False,
                "error": (
                    f"edit_file: old_content appears {occurrences} times in {path}. "
                    "Provide more context to make the match unique."
                ),
            }

        new_text = text.replace(old_content, new_content, 1)

        try:
            target.write_text(new_text, encoding="utf-8")
        except OSError as e:
            return {"success": False, "error": f"Cannot write file: {e}"}

        return {
            "success": True,
            "output": f"Edited {path}: replaced {len(old_content)} chars with {len(new_content)} chars.",
        }

    return {
        "list_files": list_files,
        "read_file": read_file,
        "search_files": search_files,
        "write_file": write_file,
        "edit_file": edit_file,
    }


def register_filesystem_tools(registry, workspace_dir: str, max_output: int = 20000) -> None:
    """
    Create and register all filesystem tools into the given ToolRegistry.
    Called from bot.py during startup.
    """
    from .registry import Tool, PermissionLevel

    handlers = make_filesystem_tools(workspace_dir=workspace_dir, max_output=max_output)

    registry.register(Tool(
        name="list_files",
        description=(
            "List files and directories anywhere on the host. "
            "A relative path (or '.') lists the write workspace; pass an "
            "absolute path (e.g. '/home/user') to list elsewhere. "
            "Set recursive=true for a full tree."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Directory path relative to workspace root (default: '.')",
                },
                "recursive": {
                    "type": "boolean",
                    "description": "If true, list all subdirectories recursively (default: false)",
                },
            },
            "required": [],
        },
        handler=handlers["list_files"],
        permission=PermissionLevel.SAFE,
        category="Files",
    ))

    registry.register(Tool(
        name="read_file",
        description=(
            "Read a text file from anywhere on the host (relative = write workspace). "
            "Optionally specify start_line and end_line to read only a portion (1-indexed)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path relative to workspace root",
                },
                "start_line": {
                    "type": "integer",
                    "description": "First line to read (1-indexed, optional)",
                },
                "end_line": {
                    "type": "integer",
                    "description": "Last line to read inclusive (optional)",
                },
            },
            "required": ["path"],
        },
        handler=handlers["read_file"],
        permission=PermissionLevel.SAFE,
        category="Files",
    ))

    registry.register(Tool(
        name="search_files",
        description=(
            "Search for text or regex patterns inside files anywhere on the host "
            "(relative path = write workspace). "
            "Returns matching lines with file names and line numbers."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Text or regex pattern to search for",
                },
                "path": {
                    "type": "string",
                    "description": "Directory or file to search in (default: '.')",
                },
                "file_pattern": {
                    "type": "string",
                    "description": "Glob pattern to filter filenames, e.g. '*.py' (optional)",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of matching lines to return (default: 50)",
                },
            },
            "required": ["query"],
        },
        handler=handlers["search_files"],
        permission=PermissionLevel.SAFE,
        category="Files",
    ))

    registry.register(Tool(
        name="write_file",
        description=(
            "Create or overwrite a file inside the write workspace with the given content. "
            "Writes outside the workspace are rejected. "
            "Prefer edit_file for targeted changes to existing files."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path relative to workspace root",
                },
                "content": {
                    "type": "string",
                    "description": "Full content to write to the file",
                },
            },
            "required": ["path", "content"],
        },
        handler=handlers["write_file"],
        permission=PermissionLevel.CONFIRM,
        category="Files",
        confirm_message="Write {args[content_len]} chars to `{args[path]}`",
    ))

    registry.register(Tool(
        name="edit_file",
        description=(
            "Make a targeted edit to an existing file inside the write workspace by replacing "
            "an exact string. Read the file first to confirm the exact text. "
            "The old_content must match exactly once. Edits outside the workspace are rejected."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path relative to workspace root",
                },
                "old_content": {
                    "type": "string",
                    "description": "Exact string to find and replace (must be unique in the file)",
                },
                "new_content": {
                    "type": "string",
                    "description": "Replacement string",
                },
            },
            "required": ["path", "old_content", "new_content"],
        },
        handler=handlers["edit_file"],
        permission=PermissionLevel.CONFIRM,
        category="Files",
        confirm_message="Edit `{args[path]}`",
    ))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fmt_size(n: int) -> str:
    """Format byte count as a human-readable string."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"
