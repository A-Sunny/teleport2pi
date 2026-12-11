"""
TelePort2PI — Authorization helpers.

Centralizes the user whitelist check so every handler (message, command,
callback) enforces it the same way. Fail-closed: an empty whitelist means
nobody is authorized — the bot must refuse to serve until ALLOWED_USER_IDS
is configured in config/config.py.
"""

from __future__ import annotations

import functools
import logging
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)


def is_authorized(user_id: Optional[int], allowed_user_ids: Optional[Iterable[int]]) -> bool:
    """Return True only if ``user_id`` is explicitly whitelisted.

    Fail-closed: ``None``/empty whitelist authorizes nobody.
    """
    if user_id is None:
        return False
    if not allowed_user_ids:
        return False
    try:
        return int(user_id) in {int(uid) for uid in allowed_user_ids}
    except (TypeError, ValueError):
        return False


def _get_allowed_ids(context) -> Optional[list]:
    """Whitelist from bot_data, falling back to the unified config loader."""
    allowed = context.bot_data.get("allowed_user_ids") if context is not None else None
    if allowed is not None:
        return allowed
    # bot_data["config"] holds the TelePortConfig when wired in main()
    cfg = context.bot_data.get("config") if context is not None else None
    if cfg is not None:
        return getattr(cfg, "ALLOWED_USER_IDS", None)
    try:
        from config import get_config

        return get_config().ALLOWED_USER_IDS
    except Exception:
        return None


def authorized_only(handler):
    """Decorator: refuse to run the wrapped handler for unauthorized users.

    Works for both message/command handlers (``update.message``) and
    callback-query handlers (``update.callback_query``). Unauthorized
    attempts are logged and answered with a refusal; the wrapped handler
    is never invoked.
    """

    @functools.wraps(handler)
    async def wrapper(update, context, *args, **kwargs):
        user = getattr(update, "effective_user", None)
        user_id = getattr(user, "id", None) if user is not None else None

        if not is_authorized(user_id, _get_allowed_ids(context)):
            logger.warning(
                "Unauthorized access attempt by user %s (%s) -> %s",
                user_id,
                getattr(user, "username", None),
                getattr(handler, "__name__", "handler"),
            )
            await _refuse(update)
            return None
        return await handler(update, context, *args, **kwargs)

    return wrapper


async def _refuse(update) -> None:
    message = getattr(update, "message", None)
    if message is not None:
        await message.reply_text("⛔ Sorry, you're not authorized to use this bot.")
        return

    query = getattr(update, "callback_query", None)
    if query is not None:
        await query.answer("⛔ Not authorized.", show_alert=True)
