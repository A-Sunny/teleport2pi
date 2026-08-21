"""
TelePort2PI — Skill Manager
Discovers, validates, and loads skills from the skills/ directory.

Skill format:
  skills/<name>/SKILL.md

Each SKILL.md must contain YAML front-matter between --- delimiters:

  ---
  name: coding
  description: General software development guidance.
  tags:
    - programming
    - software
  ---

  # Skill body content follows...

Skills are cached in memory after first load. Call reload() to refresh.

IMPORTANT: Skills are text instructions only. They cannot grant tool
permissions. Permission enforcement happens in ToolRegistry, never here.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Skill metadata
# ---------------------------------------------------------------------------

@dataclass
class SkillMeta:
    """Parsed metadata from a skill's YAML front-matter."""
    name: str
    description: str
    tags: list[str] = field(default_factory=list)
    path: str = ""   # absolute path to the SKILL.md file

    def __str__(self) -> str:
        tags_str = ", ".join(self.tags) if self.tags else "—"
        return f"**{self.name}** — {self.description} (tags: {tags_str})"


# ---------------------------------------------------------------------------
# Skill Manager
# ---------------------------------------------------------------------------

class SkillManager:
    """
    Discovers and serves skills from the configured skills directory.

    Usage:
        manager = SkillManager(skills_dir="/path/to/skills")
        skills = manager.list_skills()
        content = manager.load_skill("coding")
    """

    def __init__(self, skills_dir: str) -> None:
        self._skills_dir = Path(skills_dir)
        self._cache: dict[str, str] = {}           # name → full markdown content
        self._meta_cache: dict[str, SkillMeta] = {} # name → metadata
        self._scanned = False

    # ── Public API ────────────────────────────────────────────────────

    def list_skills(self) -> list[SkillMeta]:
        """Return metadata for all discovered valid skills."""
        self._scan_if_needed()
        return list(self._meta_cache.values())

    def get_meta(self, name: str) -> Optional[SkillMeta]:
        """Return metadata for a specific skill, or None."""
        self._scan_if_needed()
        return self._meta_cache.get(name)

    def load_skill(self, name: str) -> Optional[str]:
        """
        Load the full content of a skill by name.
        Returns the Markdown content (including front-matter stripped),
        or None if not found.
        """
        self._scan_if_needed()
        if name not in self._meta_cache:
            return None
        if name in self._cache:
            return self._cache[name]

        meta = self._meta_cache[name]
        try:
            raw = Path(meta.path).read_text(encoding="utf-8", errors="replace")
            body = _strip_frontmatter(raw)
            self._cache[name] = body
            return body
        except OSError as e:
            logger.warning("Failed to load skill '%s': %s", name, e)
            return None

    def reload(self) -> None:
        """Force a rescan of the skills directory, clearing all caches."""
        self._cache.clear()
        self._meta_cache.clear()
        self._scanned = False
        self._scan_if_needed()
        logger.info("Skills reloaded: %d skills found", len(self._meta_cache))

    def skill_exists(self, name: str) -> bool:
        """Return True if the skill is known and valid."""
        self._scan_if_needed()
        return name in self._meta_cache

    # ── Private ───────────────────────────────────────────────────────

    def _scan_if_needed(self) -> None:
        if not self._scanned:
            self._scan()
            self._scanned = True

    def _scan(self) -> None:
        """Walk skills directory and load metadata from SKILL.md files."""
        if not self._skills_dir.is_dir():
            logger.info("Skills directory does not exist: %s", self._skills_dir)
            return

        for entry in sorted(self._skills_dir.iterdir()):
            if not entry.is_dir():
                continue
            skill_file = entry / "SKILL.md"
            if not skill_file.is_file():
                continue

            try:
                raw = skill_file.read_text(encoding="utf-8", errors="replace")
                meta = _parse_frontmatter(raw, skill_file=str(skill_file))
                if meta:
                    if not meta.name:
                        meta.name = entry.name
                    self._meta_cache[meta.name] = meta
                    logger.debug("Loaded skill: %s (%s)", meta.name, skill_file)
                else:
                    logger.warning("Skill has no valid front-matter: %s", skill_file)
            except OSError as e:
                logger.warning("Cannot read skill file %s: %s", skill_file, e)

        logger.info("Skills scan complete: %d valid skills", len(self._meta_cache))


# ---------------------------------------------------------------------------
# YAML front-matter parsing (stdlib only — no PyYAML dependency)
# ---------------------------------------------------------------------------

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _parse_frontmatter(text: str, skill_file: str = "") -> Optional[SkillMeta]:
    """
    Parse YAML front-matter from a Markdown string.
    Uses simple line-by-line parsing (no PyYAML) to avoid dependencies.
    Supports: name, description, tags (as YAML list).
    """
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return None

    fm = m.group(1)
    data: dict = {}
    current_key: Optional[str] = None
    list_buffer: list[str] = []

    for line in fm.splitlines():
        # List item under current key
        if line.startswith("  - ") or line.startswith("- "):
            item = line.lstrip().lstrip("- ").strip()
            if current_key:
                list_buffer.append(item)
            continue

        # Key: value
        if ":" in line:
            # Flush previous list if any
            if current_key and list_buffer:
                data[current_key] = list_buffer[:]
                list_buffer = []

            key, _, value = line.partition(":")
            current_key = key.strip()
            value = value.strip().strip('"').strip("'")
            if value:
                data[current_key] = value
            else:
                data[current_key] = None  # Will be filled by list items

    # Flush trailing list
    if current_key and list_buffer:
        data[current_key] = list_buffer

    name = str(data.get("name", "")).strip()
    description = str(data.get("description", "")).strip()
    raw_tags = data.get("tags", [])
    if isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags]
    elif isinstance(raw_tags, str):
        tags = [raw_tags]
    else:
        tags = []

    if not description:
        return None  # description is mandatory

    return SkillMeta(
        name=name,
        description=description,
        tags=tags,
        path=skill_file,
    )


def _strip_frontmatter(text: str) -> str:
    """Remove YAML front-matter block, returning only the body."""
    m = _FRONTMATTER_RE.match(text)
    if m:
        return text[m.end():]
    return text
