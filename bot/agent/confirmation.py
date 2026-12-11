"""
TelePort2PI — Confirmation Manager
Handles Telegram inline keyboard confirmation for dangerous tool operations.

Design:
  - Each confirmation request is keyed by (user_id, op_id).
  - Only the user who triggered the request can approve or deny.
  - Requests expire after CONFIRMATION_TIMEOUT_SECONDS.
  - The agent loop awaits a Future; Telegram callback resolves it.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

logger = logging.getLogger(__name__)


@dataclass
class PendingConfirmation:
    user_id: int
    op_id: str
    description: str
    future: asyncio.Future
    expires_at: float


class ConfirmationManager:
    """
    Manages pending tool-call confirmation dialogs.

    Usage:
        manager = ConfirmationManager(timeout=60)

        # In agent loop:
        approved = await manager.request(user_id, "Run `rm -rf /tmp/test`")

        # In Telegram callback handler:
        manager.resolve(user_id, op_id, approved=True)
    """

    def __init__(self, timeout: int = 60) -> None:
        self.timeout = timeout
        self._pending: dict[str, PendingConfirmation] = {}

    async def request(
        self,
        user_id: int,
        description: str,
        on_pending: Optional[Callable[[str, str], Awaitable[None]]] = None,
    ) -> tuple[bool, str]:
        """
        Create a confirmation request and wait for the user to resolve it.

        Args:
            user_id:     The only user allowed to approve/deny.
            description: Human-readable description of the operation.
            on_pending:  Optional async callback ``(op_id, description)``
                invoked after the pending entry exists (and before waiting),
                so the caller can render a confirmation UI embedding the
                op_id in its callback_data.

        Returns:
            (approved: bool, op_id: str)
        """
        self._cleanup_expired()

        # Full UUID: an 8-hex-char id has only 32 bits — two near-
        # simultaneous requests could collide and silently overwrite
        # each other's pending entry, resolving the wrong operation.
        # (32 hex chars still fits Telegram's 64-byte callback_data.)
        op_id = uuid.uuid4().hex
        while op_id in self._pending:
            op_id = uuid.uuid4().hex
        future: asyncio.Future = asyncio.get_running_loop().create_future()

        self._pending[op_id] = PendingConfirmation(
            user_id=user_id,
            op_id=op_id,
            description=description,
            future=future,
            expires_at=time.time() + self.timeout,
        )

        logger.info("Confirmation requested | user=%d | op=%s | %s", user_id, op_id, description[:80])

        if on_pending is not None:
            try:
                await on_pending(op_id, description)
            except Exception as e:
                logger.warning("Confirmation UI callback failed: %s", e)

        try:
            approved = await asyncio.wait_for(future, timeout=self.timeout)
        except asyncio.TimeoutError:
            logger.info("Confirmation timed out | user=%d | op=%s", user_id, op_id)
            self._pending.pop(op_id, None)
            return False, op_id
        finally:
            self._pending.pop(op_id, None)

        return approved, op_id

    def resolve(self, user_id: int, op_id: str, approved: bool) -> bool:
        """
        Resolve a pending confirmation from a Telegram callback.

        Returns True if the confirmation was found and resolved.
        Returns False if it was already resolved, expired, or from wrong user.
        """
        pending = self._pending.get(op_id)
        if pending is None:
            logger.warning("Confirmation not found or already resolved: op=%s", op_id)
            return False

        if pending.user_id != user_id:
            logger.warning(
                "Unauthorized confirmation attempt | expected_user=%d | actual_user=%d | op=%s",
                pending.user_id, user_id, op_id,
            )
            return False

        if time.time() > pending.expires_at:
            logger.info("Confirmation expired | op=%s", op_id)
            self._pending.pop(op_id, None)
            return False

        if not pending.future.done():
            pending.future.set_result(approved)
            logger.info(
                "Confirmation resolved | user=%d | op=%s | approved=%s",
                user_id, op_id, approved,
            )
            return True

        return False

    def has_pending(self, user_id: int) -> bool:
        """Check if a user has any pending confirmations."""
        self._cleanup_expired()
        return any(p.user_id == user_id for p in self._pending.values())

    def _cleanup_expired(self) -> None:
        """Remove expired confirmations."""
        now = time.time()
        expired = [op_id for op_id, p in self._pending.items() if now > p.expires_at]
        for op_id in expired:
            p = self._pending.pop(op_id, None)
            if p and not p.future.done():
                p.future.cancel()
            logger.debug("Expired confirmation removed: op=%s", op_id)
