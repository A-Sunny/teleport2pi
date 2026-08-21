"""
Tests for SkillManager: discovery, metadata parsing, loading, missing/malformed skills.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bot"))

from skills.manager import SkillManager, _parse_frontmatter, _strip_frontmatter


VALID_SKILL = """\
---
name: test_skill
description: A skill for testing.
tags:
  - testing
  - unittest
---

# Test Skill

This is the body.
"""

NO_FRONTMATTER = """\
# No Front Matter

Just a regular markdown file.
"""

MISSING_DESC = """\
---
name: broken
tags:
  - something
---

# Body
"""


class TestFrontmatterParsing(unittest.TestCase):

    def test_valid_frontmatter(self):
        meta = _parse_frontmatter(VALID_SKILL, "test.md")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.name, "test_skill")
        self.assertEqual(meta.description, "A skill for testing.")
        self.assertIn("testing", meta.tags)
        self.assertIn("unittest", meta.tags)

    def test_no_frontmatter_returns_none(self):
        meta = _parse_frontmatter(NO_FRONTMATTER, "test.md")
        self.assertIsNone(meta)

    def test_missing_description_returns_none(self):
        meta = _parse_frontmatter(MISSING_DESC, "test.md")
        self.assertIsNone(meta)

    def test_strip_frontmatter(self):
        body = _strip_frontmatter(VALID_SKILL)
        self.assertNotIn("---", body)
        self.assertIn("Test Skill", body)
        self.assertIn("This is the body.", body)

    def test_strip_no_frontmatter(self):
        body = _strip_frontmatter(NO_FRONTMATTER)
        self.assertIn("No Front Matter", body)


class TestSkillManager(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="teleport2pi_skills_test_")
        self._make_skill("alpha", "Alpha skill.", tags=["a"])
        self._make_skill("beta", "Beta skill.", tags=["b", "c"])

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_skill(self, name: str, desc: str, tags: list[str] = None, body: str = "Body content.") -> None:
        tags = tags or []
        skill_dir = os.path.join(self.tmpdir, name)
        os.makedirs(skill_dir, exist_ok=True)
        tag_lines = "\n".join(f"  - {t}" for t in tags)
        content = f"---\nname: {name}\ndescription: {desc}\ntags:\n{tag_lines}\n---\n\n{body}\n"
        with open(os.path.join(skill_dir, "SKILL.md"), "w") as f:
            f.write(content)

    def test_list_skills(self):
        mgr = SkillManager(self.tmpdir)
        skills = mgr.list_skills()
        names = [s.name for s in skills]
        self.assertIn("alpha", names)
        self.assertIn("beta", names)

    def test_skill_count(self):
        mgr = SkillManager(self.tmpdir)
        self.assertEqual(len(mgr.list_skills()), 2)

    def test_get_meta(self):
        mgr = SkillManager(self.tmpdir)
        meta = mgr.get_meta("alpha")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.description, "Alpha skill.")
        self.assertIn("a", meta.tags)

    def test_load_skill_content(self):
        mgr = SkillManager(self.tmpdir)
        content = mgr.load_skill("alpha")
        self.assertIsNotNone(content)
        self.assertIn("Body content.", content)
        # Front-matter should be stripped
        self.assertNotIn("---", content)

    def test_load_missing_skill(self):
        mgr = SkillManager(self.tmpdir)
        content = mgr.load_skill("doesnotexist")
        self.assertIsNone(content)

    def test_skill_exists(self):
        mgr = SkillManager(self.tmpdir)
        self.assertTrue(mgr.skill_exists("beta"))
        self.assertFalse(mgr.skill_exists("gamma"))

    def test_reload(self):
        mgr = SkillManager(self.tmpdir)
        _ = mgr.list_skills()  # prime cache
        self._make_skill("gamma", "Gamma skill.")
        mgr.reload()
        self.assertTrue(mgr.skill_exists("gamma"))

    def test_empty_skills_dir(self):
        import tempfile
        empty = tempfile.mkdtemp()
        mgr = SkillManager(empty)
        self.assertEqual(mgr.list_skills(), [])
        import shutil
        shutil.rmtree(empty)

    def test_malformed_skill_ignored(self):
        # Add a directory with SKILL.md that has no description
        bad_dir = os.path.join(self.tmpdir, "bad_skill")
        os.makedirs(bad_dir)
        with open(os.path.join(bad_dir, "SKILL.md"), "w") as f:
            f.write("---\nname: bad\n---\n\nno description here")
        mgr = SkillManager(self.tmpdir)
        names = [s.name for s in mgr.list_skills()]
        self.assertNotIn("bad", names)

    def test_nonexistent_skills_dir(self):
        mgr = SkillManager("/path/that/does/not/exist")
        self.assertEqual(mgr.list_skills(), [])


if __name__ == "__main__":
    unittest.main()
