"""
Tests for filesystem tools: path traversal, workspace enforcement, read, write, search.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bot"))

from tools.filesystem import make_filesystem_tools


class TestFilesystemSafety(unittest.TestCase):

    def setUp(self):
        # Create a real temp directory as the workspace
        self.workspace = tempfile.mkdtemp(prefix="teleport2pi_test_")
        self.handlers = make_filesystem_tools(self.workspace, max_output=50000)

        # Create test files
        self._write("hello.txt", "Hello, world!\nSecond line.\n")
        self._write("sub/nested.py", "def foo():\n    return 42\n")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.workspace, ignore_errors=True)

    def _write(self, rel_path: str, content: str) -> None:
        full = os.path.join(self.workspace, rel_path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(content)

    # ── list_files ────────────────────────────────────────────────

    def test_list_files_root(self):
        result = self.handlers["list_files"](path=".")
        self.assertTrue(result["success"])
        self.assertIn("hello.txt", result["output"])

    def test_list_files_recursive(self):
        result = self.handlers["list_files"](path=".", recursive=True)
        self.assertTrue(result["success"])
        self.assertIn("nested.py", result["output"])

    def test_list_files_nonexistent_dir(self):
        result = self.handlers["list_files"](path="ghost_dir")
        self.assertFalse(result["success"])
        self.assertIn("not exist", result["error"].lower())

    # ── read_file ────────────────────────────────────────────────

    def test_read_file_basic(self):
        result = self.handlers["read_file"](path="hello.txt")
        self.assertTrue(result["success"])
        self.assertIn("Hello, world!", result["output"])

    def test_read_file_line_range(self):
        result = self.handlers["read_file"](path="hello.txt", start_line=2, end_line=2)
        self.assertTrue(result["success"])
        self.assertIn("Second line.", result["output"])
        self.assertNotIn("Hello, world!", result["output"])

    def test_read_file_not_found(self):
        result = self.handlers["read_file"](path="missing.txt")
        self.assertFalse(result["success"])
        self.assertIn("not found", result["error"].lower())

    # ── Path traversal rejection ──────────────────────────────────

    def test_traversal_dotdot(self):
        result = self.handlers["read_file"](path="../../etc/passwd")
        self.assertFalse(result["success"])
        self.assertIn("outside", result["error"].lower())

    def test_traversal_absolute_path(self):
        result = self.handlers["read_file"](path="/etc/passwd")
        self.assertFalse(result["success"])
        self.assertIn("outside", result["error"].lower())

    def test_traversal_encoded(self):
        result = self.handlers["read_file"](path="..%2F..%2Fetc%2Fpasswd")
        # Should fail (file not found or outside workspace)
        self.assertFalse(result["success"])

    def test_symlink_escape(self):
        """Symlink pointing outside workspace must be blocked."""
        link_path = os.path.join(self.workspace, "evil_link")
        try:
            os.symlink("/etc", link_path)
        except OSError:
            self.skipTest("Cannot create symlinks in this environment")
        result = self.handlers["read_file"](path="evil_link/passwd")
        self.assertFalse(result["success"])

    # ── search_files ─────────────────────────────────────────────

    def test_search_basic(self):
        result = self.handlers["search_files"](query="Hello")
        self.assertTrue(result["success"])
        self.assertIn("hello.txt", result["output"])

    def test_search_no_results(self):
        result = self.handlers["search_files"](query="XXXXXXXXX_NOT_THERE")
        self.assertTrue(result["success"])
        self.assertIn("No matches", result["output"])

    def test_search_file_pattern(self):
        result = self.handlers["search_files"](query="def", file_pattern="*.py")
        self.assertTrue(result["success"])
        self.assertIn("nested.py", result["output"])

    def test_search_traversal_rejected(self):
        result = self.handlers["search_files"](query="root", path="../../")
        self.assertFalse(result["success"])
        self.assertIn("outside", result["error"].lower())

    # ── write_file ────────────────────────────────────────────────

    def test_write_file(self):
        result = self.handlers["write_file"](path="new_file.txt", content="test content")
        self.assertTrue(result["success"])
        full = os.path.join(self.workspace, "new_file.txt")
        self.assertTrue(os.path.exists(full))
        with open(full) as f:
            self.assertEqual(f.read(), "test content")

    def test_write_file_traversal(self):
        result = self.handlers["write_file"](path="../../evil.txt", content="x")
        self.assertFalse(result["success"])

    # ── edit_file ────────────────────────────────────────────────

    def test_edit_file(self):
        result = self.handlers["edit_file"](
            path="hello.txt",
            old_content="Hello, world!",
            new_content="Hello, TelePort2PI!",
        )
        self.assertTrue(result["success"])
        full = os.path.join(self.workspace, "hello.txt")
        with open(full) as f:
            content = f.read()
        self.assertIn("TelePort2PI", content)
        self.assertNotIn("Hello, world!", content)

    def test_edit_file_not_found(self):
        result = self.handlers["edit_file"](
            path="ghost.txt",
            old_content="x",
            new_content="y",
        )
        self.assertFalse(result["success"])

    def test_edit_file_old_not_found(self):
        result = self.handlers["edit_file"](
            path="hello.txt",
            old_content="THIS TEXT DOES NOT EXIST",
            new_content="replacement",
        )
        self.assertFalse(result["success"])
        self.assertIn("not found", result["error"].lower())

    def test_edit_file_ambiguous(self):
        self._write("repeat.txt", "abc\nabc\nabc\n")
        result = self.handlers["edit_file"](
            path="repeat.txt",
            old_content="abc",
            new_content="xyz",
        )
        self.assertFalse(result["success"])
        self.assertIn("3 times", result["error"])


if __name__ == "__main__":
    unittest.main()
