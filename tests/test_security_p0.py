"""
P0 security regression tests:
  - auth is fail-closed and the decorator gates handlers
  - shell safe-command allowlist excludes interpreters / writers
  - fetch_url refuses non-public (SSRF) targets
"""
import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bot"))

from auth import authorized_only, is_authorized
from tools.shell import _is_safe_command
from tools.web_tool import _is_public_url, make_web_tools


def _run(coro):
    return asyncio.run(coro)


class TestAuthFailClosed(unittest.TestCase):
    def test_empty_whitelist_authorizes_nobody(self):
        self.assertFalse(is_authorized(123, []))
        self.assertFalse(is_authorized(123, None))

    def test_listed_user_authorized_others_not(self):
        self.assertTrue(is_authorized(42, [42, 7]))
        self.assertFalse(is_authorized(43, [42, 7]))

    def test_none_user_never_authorized(self):
        self.assertFalse(is_authorized(None, [42]))


class TestAuthorizedOnlyDecorator(unittest.TestCase):
    def _make_update(self, user_id):
        update = MagicMock()
        update.effective_user.id = user_id
        update.effective_user.username = "someone"
        update.message.reply_text = AsyncMock()
        update.message = MagicMock(reply_text=AsyncMock())
        update.callback_query = None
        return update

    def _make_context(self, allowed):
        ctx = MagicMock()
        ctx.bot_data = {"allowed_user_ids": allowed}
        return ctx

    def test_unauthorized_blocked_before_handler(self):
        called = []

        @authorized_only
        async def handler(update, context):
            called.append(True)

        update = self._make_update(999)
        _run(handler(update, self._make_context([42])))
        self.assertEqual(called, [])
        update.message.reply_text.assert_awaited()

    def test_authorized_runs_handler(self):
        called = []

        @authorized_only
        async def handler(update, context):
            called.append(True)

        update = self._make_update(42)
        _run(handler(update, self._make_context([42])))
        self.assertEqual(called, [True])

    def test_empty_whitelist_blocks_everyone(self):
        called = []

        @authorized_only
        async def handler(update, context):
            called.append(True)

        update = self._make_update(42)
        _run(handler(update, self._make_context([])))
        self.assertEqual(called, [])


class TestShellSafeAllowlist(unittest.TestCase):
    def test_python_never_safe(self):
        self.assertFalse(_is_safe_command(["python3", "-c", "print(1)"]))
        self.assertFalse(_is_safe_command(["python", "--version"]))

    def test_readonly_commands_safe(self):
        self.assertTrue(_is_safe_command(["ls", "-la"]))
        self.assertTrue(_is_safe_command(["git", "status"]))
        self.assertTrue(_is_safe_command(["git", "diff"]))
        self.assertTrue(_is_safe_command(["cat", "README.md"]))

    def test_writers_and_installers_not_safe(self):
        self.assertFalse(_is_safe_command(["pip", "install", "requests"]))
        self.assertFalse(_is_safe_command(["git", "commit", "-m", "x"]))
        self.assertFalse(_is_safe_command(["rm", "-rf", "/"]))

    def test_bare_interpreter_invocation_not_safe(self):
        # Previously fell through to True for missing subcommand checks.
        self.assertFalse(_is_safe_command(["git"]))
        self.assertFalse(_is_safe_command(["pip"]))
        self.assertFalse(_is_safe_command(["ollama", "pull", "llama3"]))

    def test_metachars_not_safe(self):
        self.assertFalse(_is_safe_command(["ls", ";", "rm", "-rf", "/"]))


class TestFetchUrlSSRF(unittest.TestCase):
    def setUp(self):
        self.handlers = make_web_tools(max_output=1000, timeout=5)

    def test_literal_loopback_and_private_blocked(self):
        for url in (
            "http://127.0.0.1:11434/api/tags",
            "http://localhost:11434/",
            "http://192.168.1.1/",
            "http://10.0.0.5/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/",
            "https://user:pass@example.com/",
        ):
            self.assertFalse(_is_public_url(url), url)

    def test_bad_schemes_blocked(self):
        self.assertFalse(_is_public_url("file:///etc/passwd"))
        self.assertFalse(_is_public_url("ftp://example.com/"))
        self.assertFalse(_is_public_url("//example.com/path"))

    def test_fetch_url_refuses_local_targets(self):
        for url in (
            "http://127.0.0.1:11434/api/tags",
            "http://192.168.1.10/camera",
            "gopher://example.com/",
        ):
            result = self.handlers["fetch_url"](url)
            self.assertFalse(result["success"], url)


if __name__ == "__main__":
    unittest.main()
