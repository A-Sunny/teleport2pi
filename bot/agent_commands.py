"""
TelePort2PI — Agent Command Handlers
New /commands added by the agent architecture:
  /agent   — enable agent mode
  /normal  — disable agent mode (return to plain chat)
  /tools   — list available tools
  /skills  — list available skills
  /skill   — inspect a specific skill
  /cancel  — cancel a running agent operation

These handlers follow the same pattern as commands.py.
They read AGENT_ENABLED from config and do nothing harmful if it's False.
"""

from __future__ import annotations

import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from auth import authorized_only

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# /agent — enable agent mode
# ---------------------------------------------------------------------------

@authorized_only
async def cmd_agent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Enable agent mode for the current user session."""
    registry = context.bot_data.get("tool_registry")
    if registry is None:
        await update.message.reply_text(
            "⚙️ Agent mode is not available. "
            "Set `AGENT_ENABLED = True` in config/config.py and restart the bot.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    context.user_data["agent_mode"] = True
    # Clear any previous cancel event
    context.user_data.pop("agent_cancel_event", None)

    enabled_tools = registry.list_enabled()
    tool_count = len(enabled_tools)

    text = (
        "🤖 *Agent mode enabled*\n\n"
        f"I can now use {tool_count} tool(s) to help you.\n"
        "Send me a task and I'll use tools when needed.\n\n"
        "_Use /tools to see available tools._\n"
        "_Use /normal to return to simple chat._\n"
        "_Use /cancel to stop a running operation._"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
    logger.info("Agent mode enabled for user %d", update.effective_user.id)


# ---------------------------------------------------------------------------
# /normal — disable agent mode
# ---------------------------------------------------------------------------

@authorized_only
async def cmd_normal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Disable agent mode and return to plain chat."""
    was_agent = context.user_data.get("agent_mode", False)
    context.user_data["agent_mode"] = False

    if was_agent:
        await update.message.reply_text(
            "💬 Switched to *normal chat mode*.\n"
            "Tool calling is disabled. Just send messages to chat directly.\n\n"
            "_Use /agent to re-enable agent mode._",
            parse_mode=ParseMode.MARKDOWN,
        )
    else:
        await update.message.reply_text(
            "💬 Already in *normal chat mode*.",
            parse_mode=ParseMode.MARKDOWN,
        )
    logger.info("Agent mode disabled for user %d", update.effective_user.id)


# ---------------------------------------------------------------------------
# /tools — show available tools
# ---------------------------------------------------------------------------

@authorized_only
async def cmd_tools(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show all available and enabled tools."""
    registry = context.bot_data.get("tool_registry")
    if registry is None:
        await update.message.reply_text(
            "⚙️ Tool system not available. Agent mode is disabled."
        )
        return

    by_category = registry.list_by_category()
    if not by_category:
        await update.message.reply_text(
            "🛠 No tools are currently enabled.\n\n"
            "Check your `config.py` settings for tool-enabling flags.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    _CATEGORY_ICONS = {
        "Files": "📁",
        "System": "💻",
        "Python": "🐍",
        "Git": "🔀",
        "Web": "🌐",
        "Weather": "🌤️",
        "General": "🔧",
    }

    lines = ["🛠 *Available Tools*\n"]
    for category, tools in sorted(by_category.items()):
        icon = _CATEGORY_ICONS.get(category, "🔧")
        lines.append(f"{icon} *{category}*")
        for tool in tools:
            from tools.registry import PermissionLevel
            lock = " 🔒" if tool.permission == PermissionLevel.CONFIRM else ""
            lines.append(f"  • `{tool.name}`{lock}")
        lines.append("")

    lines.append("_🔒 = requires confirmation_")
    agent_on = context.user_data.get(
        "agent_mode", context.bot_data.get("agent_enabled", False)
    )
    if not agent_on:
        lines.append("\n_Use /agent to enable agent mode._")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


# ---------------------------------------------------------------------------
# /skills — list available skills
# ---------------------------------------------------------------------------

@authorized_only
async def cmd_skills(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List all available skills."""
    skill_manager = context.bot_data.get("skill_manager")
    if skill_manager is None:
        await update.message.reply_text("⚙️ Skill system not available.")
        return

    skills = skill_manager.list_skills()
    if not skills:
        await update.message.reply_text(
            "📚 No skills found.\n\n"
            "Add skills by placing a `SKILL.md` in `skills/<name>/SKILL.md`.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    lines = ["📚 *Available Skills*\n"]
    active_skills = context.user_data.get("active_skills", [])
    for skill in sorted(skills, key=lambda s: s.name):
        active_marker = " ✅" if skill.name in active_skills else ""
        tags_str = f" _{', '.join(skill.tags)}_" if skill.tags else ""
        lines.append(f"• *{skill.name}*{active_marker} — {skill.description}{tags_str}")

    lines.append("\n_Use `/skill <name>` to inspect a skill._")
    lines.append("_Load a skill in agent mode by asking: \"load the coding skill\"._")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


# ---------------------------------------------------------------------------
# /skill <name> — inspect a skill
# ---------------------------------------------------------------------------

@authorized_only
async def cmd_skill(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the description and metadata of a specific skill."""
    skill_manager = context.bot_data.get("skill_manager")
    if skill_manager is None:
        await update.message.reply_text("⚙️ Skill system not available.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: `/skill <name>`\n\nExample: `/skill coding`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    name = context.args[0].strip().lower()
    meta = skill_manager.get_meta(name)
    if meta is None:
        await update.message.reply_text(
            f"❓ Skill `{name}` not found.\n\nUse /skills to see available skills.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    tags_str = ", ".join(f"`{t}`" for t in meta.tags) if meta.tags else "—"
    body = skill_manager.load_skill(name) or "(empty)"

    # Show first 800 chars of body to avoid flooding
    preview = body[:800] + ("..." if len(body) > 800 else "")

    text = (
        f"📖 *Skill: {meta.name}*\n\n"
        f"**Description:** {meta.description}\n"
        f"**Tags:** {tags_str}\n\n"
        f"```\n{preview}\n```"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


# ---------------------------------------------------------------------------
# /cancel — cancel running agent operation
# ---------------------------------------------------------------------------

@authorized_only
async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cancel any running agent operation for this user."""
    cancel_event = context.user_data.get("agent_cancel_event")
    if cancel_event is None:
        await update.message.reply_text(
            "❓ No agent operation is currently running.",
        )
        return

    cancel_event.set()
    context.user_data.pop("agent_cancel_event", None)
    await update.message.reply_text(
        "🛑 Cancellation requested. The agent will stop after the current tool completes."
    )
    logger.info("Agent cancelled by user %d", update.effective_user.id)


# ---------------------------------------------------------------------------
# Confirmation callback handler
# ---------------------------------------------------------------------------

@authorized_only
async def handle_confirmation_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """
    Handle inline keyboard button presses for tool confirmations.
    callback_data format: "confirm:<op_id>:<approved>"
    Example: "confirm:a3f2b1c9:1"
    """
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    data = query.data or ""

    if not data.startswith("confirm:"):
        return

    parts = data.split(":", 2)
    if len(parts) != 3:
        return

    _, op_id, approved_str = parts
    approved = approved_str == "1"

    agent = context.bot_data.get("agent")
    if agent is None:
        await query.edit_message_text("⚙️ Agent not available.")
        return

    resolved = agent.confirmation_manager.resolve(user_id, op_id, approved)

    if resolved:
        status = "✅ Approved" if approved else "❌ Denied"
        try:
            await query.edit_message_text(f"{status} — continuing...")
        except Exception:
            pass
    else:
        try:
            await query.edit_message_text(
                "⏰ This confirmation has already been resolved or expired."
            )
        except Exception:
            pass


def make_confirmation_keyboard(op_id: str) -> InlineKeyboardMarkup:
    """Build the Allow/Deny inline keyboard for a confirmation request."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Allow", callback_data=f"confirm:{op_id}:1"),
            InlineKeyboardButton("❌ Deny", callback_data=f"confirm:{op_id}:0"),
        ]
    ])
