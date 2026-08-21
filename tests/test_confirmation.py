"""
Tests for ConfirmationManager: approval, denial, expiry, unauthorized access.
"""
import asyncio
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bot"))

from agent.confirmation import ConfirmationManager


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


class TestConfirmationManager(unittest.TestCase):

    def test_approve(self):
        mgr = ConfirmationManager(timeout=5)

        async def _test():
            # Start request in background
            request_task = asyncio.create_task(mgr.request(user_id=1, description="Do something?"))
            # Let the task start and create the pending entry
            await asyncio.sleep(0)
            # Find the op_id
            self.assertEqual(len(mgr._pending), 1)
            op_id = list(mgr._pending.keys())[0]
            # Approve
            ok = mgr.resolve(user_id=1, op_id=op_id, approved=True)
            self.assertTrue(ok)
            approved, _ = await request_task
            return approved

        result = _run(_test())
        self.assertTrue(result)

    def test_deny(self):
        mgr = ConfirmationManager(timeout=5)

        async def _test():
            task = asyncio.create_task(mgr.request(user_id=2, description="Dangerous?"))
            await asyncio.sleep(0)
            op_id = list(mgr._pending.keys())[0]
            mgr.resolve(user_id=2, op_id=op_id, approved=False)
            approved, _ = await task
            return approved

        result = _run(_test())
        self.assertFalse(result)

    def test_expiry(self):
        mgr = ConfirmationManager(timeout=1)

        async def _test():
            approved, _ = await mgr.request(user_id=3, description="Wait for it...")
            return approved

        result = _run(_test())
        self.assertFalse(result)  # timed out → denied

    def test_unauthorized_resolve_rejected(self):
        mgr = ConfirmationManager(timeout=5)

        async def _test():
            task = asyncio.create_task(mgr.request(user_id=10, description="Only user 10 can approve"))
            await asyncio.sleep(0)
            op_id = list(mgr._pending.keys())[0]
            # Wrong user tries to resolve
            ok = mgr.resolve(user_id=99, op_id=op_id, approved=True)
            self.assertFalse(ok)
            # Cancel the task so we don't wait for timeout
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

        _run(_test())

    def test_nonexistent_op_id(self):
        mgr = ConfirmationManager(timeout=5)
        ok = mgr.resolve(user_id=1, op_id="deadbeef", approved=True)
        self.assertFalse(ok)

    def test_has_pending(self):
        mgr = ConfirmationManager(timeout=5)

        async def _test():
            task = asyncio.create_task(mgr.request(user_id=7, description="pending?"))
            await asyncio.sleep(0)
            has = mgr.has_pending(7)
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
            return has

        self.assertTrue(_run(_test()))

    def test_double_resolve_ignored(self):
        mgr = ConfirmationManager(timeout=5)

        async def _test():
            task = asyncio.create_task(mgr.request(user_id=5, description="double?"))
            await asyncio.sleep(0)
            op_id = list(mgr._pending.keys())[0]
            ok1 = mgr.resolve(user_id=5, op_id=op_id, approved=True)
            ok2 = mgr.resolve(user_id=5, op_id=op_id, approved=False)
            approved, _ = await task
            return ok1, ok2, approved

        ok1, ok2, approved = _run(_test())
        self.assertTrue(ok1)
        self.assertFalse(ok2)  # already resolved
        self.assertTrue(approved)


if __name__ == "__main__":
    unittest.main()
