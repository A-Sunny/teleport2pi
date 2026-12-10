"""
TelePort2PI — Main Bot
Entry point: initializes the Telegram bot and wires up all handlers.

Usage:
    python -m bot.bot
    or from project root:
    python bot/bot.py
"""

import asyncio
import logging
import os
import sys
import time
from collections import defaultdict

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# Add the bot/ directory itself to path so sibling modules resolve correctly
sys.path.insert(0, os.path.dirname(__file__))
# Add project root so config/ is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ollama_client import OllamaClient, OllamaConnectionError, OllamaTimeoutError
from memory import MemoryManager
from commands import (
    cmd_start,
    cmd_help,
    cmd_reset,
    cmd_status,
    cmd_model,
    cmd_models,
    cmd_setmodel,
    cmd_summarize,
    cmd_translate,
    cmd_code,
    cmd_explain,
    _split_message,
)
from memory_commands import (
    cmd_memory,
    cmd_remember,
    cmd_forget,
    cmd_clear_memory,
)

# ------------------------------------------------------------------
# Load Config
# ------------------------------------------------------------------
import importlib.util as _ilu

_config_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "config", "config.py"))
if not os.path.exists(_config_path):
    print(
        "ERROR: config/config.py not found.\n"
        "Copy config/config.example.py to config/config.py and fill in your values."
    )
    sys.exit(1)

_spec = _ilu.spec_from_file_location("config", _config_path)
config = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(config)

# ------------------------------------------------------------------
# Logging Setup
# ------------------------------------------------------------------
os.makedirs(os.path.dirname(config.LOG_FILE), exist_ok=True)

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(config.LOG_FILE),
    ],
)
logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# Rate Limiter (in-memory, per user)
# ------------------------------------------------------------------
_rate_tracker: dict[int, list[float]] = defaultdict(list)


def _is_rate_limited(user_id: int) -> bool:
    now = time.time()
    window = 60.0
    timestamps = _rate_tracker[user_id]
    _rate_tracker[user_id] = [t for t in timestamps if now - t < window]
    if len(_rate_tracker[user_id]) >= config.RATE_LIMIT_PER_MINUTE:
        return True
    _rate_tracker[user_id].append(now)
    return False


# ------------------------------------------------------------------
# Auth Guard
# ------------------------------------------------------------------
def _is_authorized(user_id: int) -> bool:
    if not config.ALLOWED_USER_IDS:
        return True
    return user_id in config.ALLOWED_USER_IDS


# ------------------------------------------------------------------
# Message Handler — Main Chat Loop
# ------------------------------------------------------------------
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    user_id = user.id
    user_text = update.message.text.strip()

    if not _is_authorized(user_id):
        logger.warning("Unauthorized access attempt by user %d (%s)", user_id, user.username)
        await update.message.reply_text("⛔ Sorry, you're not authorized to use this bot.")
        return

    if _is_rate_limited(user_id):
        await update.message.reply_text(
            f"⏳ Slow down! You can send up to {config.RATE_LIMIT_PER_MINUTE} messages per minute."
        )
        return

    if not user_text:
        return

    logger.info("Message from user %d: %s", user_id, user_text[:80])

    # Initialize user session
    if "history" not in context.user_data:
        context.user_data["history"] = []
    if "model" not in context.user_data:
        context.user_data["model"] = config.DEFAULT_MODEL

    model = context.user_data["model"]
    history: list[dict] = context.user_data["history"]

    # ── Memory: detect explicit save intent ──────────────────
    memory: MemoryManager = context.bot_data.get("memory")
    if memory:
        memory_text = memory.detect_memory_intent(user_text)
        if memory_text:
            saved = memory.add_memory(user_id, memory_text)
            if saved:
                await update.message.reply_text(
                    f"✅ Got it, I'll remember that: _{memory_text}_",
                    parse_mode="Markdown",
                )
            else:
                await update.message.reply_text("ℹ️ Already in memory.")
            return  # don't send memory triggers to the LLM

    # ── Memory: retrieve relevant context ────────────────────
    memory_context = ""
    if memory:
        memory_context = memory.build_memory_context(user_id, user_text)

    # Build messages list
    messages = []
    system_content = config.SYSTEM_PROMPT or ""
    if memory_context:
        system_content = f"{system_content}\n\n{memory_context}".strip()
    if system_content:
        messages.append({"role": "system", "content": system_content})
    messages.extend(history)
    messages.append({"role": "user", "content": user_text})

    await update.message.chat.send_action("typing")

    ollama: OllamaClient = context.bot_data["ollama"]

    # ── Agent mode ──────────────────────────────────────────
    agent_enabled = getattr(config, "AGENT_ENABLED", False)
    agent_mode_on = context.user_data.get("agent_mode", False)

    if agent_enabled and agent_mode_on:
        await _handle_agent_message(update, context, messages, model, user_id, history)
        return

    # ── Normal chat (existing path — unchanged) ───────────────
    try:
        response = ollama.chat(messages=messages, model=model)
    except OllamaConnectionError as e:
        await update.message.reply_text(
            f"❌ *Ollama not reachable.*\n\n{e}\n\nCheck that Ollama is running on your Pi.",
            parse_mode="Markdown",
        )
        return
    except OllamaTimeoutError as e:
        await update.message.reply_text(
            f"⏳ *Ollama timed out.*\n\n{e}\n\nThe model may still be loading — try again in a moment.",
            parse_mode="Markdown",
        )
        return
    except Exception as e:
        logger.exception("Unexpected error handling message from user %d", user_id)
        await update.message.reply_text(f"❌ Unexpected error: {e}")
        return

    # Update conversation history
    history.append({"role": "user", "content": user_text})
    history.append({"role": "assistant", "content": response})

    max_messages = config.MAX_HISTORY_TURNS * 2
    if len(history) > max_messages:
        context.user_data["history"] = history[-max_messages:]

    for chunk in _split_message(response):
        await update.message.reply_text(chunk)

    logger.info(
        "Responded to user %d (model=%s, history=%d msgs)",
        user_id,
        model,
        len(context.user_data["history"]),
    )


# ------------------------------------------------------------------
# Agent message handler (only called when agent mode is active)
# ------------------------------------------------------------------
async def _handle_agent_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    messages: list[dict],
    model: str,
    user_id: int,
    history: list[dict],
) -> None:
    """Run the agent loop for one user message."""
    from agent import Agent
    from agent_commands import make_confirmation_keyboard

    agent: Agent = context.bot_data.get("agent")
    if agent is None:
        await update.message.reply_text("⚙️ Agent not initialized. Restart the bot.")
        return

    user_text = messages[-1]["content"]

    # Status message — will be edited as agent progresses
    status_msg = await update.message.reply_text("🧠 Working...")

    last_status: list[str] = ["🧠 Working..."]

    async def update_status(text: str) -> None:
        """Edit the status message in place."""
        if text == last_status[0]:
            return
        last_status[0] = text
        try:
            await status_msg.edit_text(text)
        except Exception:
            pass  # Ignore edit failures (e.g. message too old, same text)

    # Confirmation callback: sends a new message with inline keyboard
    async def send_confirmation(op_id: str, description: str) -> None:
        keyboard = make_confirmation_keyboard(op_id)
        try:
            await update.message.reply_text(
                f"⚠️ *Confirmation required*\n\n{description}\n\n"
                "_This will expire in "
                f"{getattr(config, 'CONFIRMATION_TIMEOUT_SECONDS', 60)}s._",
                parse_mode="Markdown",
                reply_markup=keyboard,
            )
        except Exception as e:
            logger.warning("Failed to send confirmation message: %s", e)

    # Monkey-patch: intercept confirmation requests to also send Telegram message
    original_request = agent.confirmation_manager.request

    async def patched_request(uid: int, description: str):
        result_holder = []

        async def _inner():
            approved, op_id = await original_request(uid, description)
            result_holder.append((approved, op_id))

        # Send the keyboard message before awaiting confirmation
        import uuid
        op_id_preview = str(uuid.uuid4())[:8]
        # We need the real op_id from the confirmation manager
        # Use a wrapper: start the coroutine, intercept op_id after creation
        coro = original_request(uid, description)
        # We can't easily get op_id before awaiting, so send keyboard speculatively
        # and resolve after. Instead, patch at a lower level.
        approved, op_id = await coro
        # Try to send notification (best-effort, op_id already resolved)
        return approved, op_id

    # Simpler approach: wrap status callback to trigger confirmation UI
    # We patch the loop's confirm manager to emit Telegram messages
    _patch_confirmation_to_send_telegram(agent, update, context, config)

    # Set up cancellation
    cancel_event = asyncio.Event()
    context.user_data["agent_cancel_event"] = cancel_event

    active_skills = context.user_data.get("active_skills", [])

    try:
        result = await agent.run(
            messages=messages,
            model=model,
            user_id=user_id,
            cancel_event=cancel_event,
            status_callback=update_status,
            active_skills=active_skills,
        )
    except OllamaConnectionError as e:
        await status_msg.edit_text(f"❌ Ollama not reachable: {e}")
        return
    except OllamaTimeoutError as e:
        await status_msg.edit_text(f"⏳ Ollama timed out: {e}")
        return
    except Exception as e:
        logger.exception("Agent loop error for user %d", user_id)
        await status_msg.edit_text(f"❌ Agent error: {e}")
        return
    finally:
        context.user_data.pop("agent_cancel_event", None)

    # Remove or clear status message
    try:
        await status_msg.delete()
    except Exception:
        try:
            await status_msg.edit_text("✅ Done.")
        except Exception:
            pass

    # Update conversation history
    history.append({"role": "user", "content": user_text})
    history.append({"role": "assistant", "content": result.content})

    max_messages = config.MAX_HISTORY_TURNS * 2
    if len(history) > max_messages:
        context.user_data["history"] = history[-max_messages:]

    # Send the final response
    response_text = result.content
    if result.tool_calls_made:
        tool_summary = _build_tool_summary(result.tool_calls_made)
        response_text = f"{response_text}\n\n{tool_summary}" if response_text else tool_summary

    for chunk in _split_message(response_text):
        await update.message.reply_text(chunk)

    logger.info(
        "Agent responded | user=%d | model=%s | iterations=%d | tools=%d | duration=%.1fs",
        user_id, model, result.iterations, len(result.tool_calls_made), result.duration,
    )


def _patch_confirmation_to_send_telegram(agent, update, context, config):
    """
    Wrap the ConfirmationManager.request() to automatically send a Telegram
    confirmation keyboard before awaiting approval.
    """
    from agent_commands import make_confirmation_keyboard

    original_request = agent.confirmation_manager.__class__.request
    manager = agent.confirmation_manager

    # Store reference to avoid re-patching
    if getattr(manager, "_telegram_patched", False):
        return
    manager._telegram_patched = True

    original_bound = manager.request

    async def patched(uid: int, description: str):
        import uuid
        import asyncio as _asyncio
        import time as _time

        timeout = getattr(config, "CONFIRMATION_TIMEOUT_SECONDS", 60)
        op_id = str(uuid.uuid4())[:8]

        loop = _asyncio.get_event_loop()
        future = loop.create_future()

        from agent.confirmation import PendingConfirmation
        manager._pending[op_id] = PendingConfirmation(
            user_id=uid,
            op_id=op_id,
            description=description,
            future=future,
            expires_at=_time.time() + timeout,
        )

        keyboard = make_confirmation_keyboard(op_id)
        try:
            await update.message.reply_text(
                f"⚠️ *Confirmation required*\n\n{description}\n\n"
                f"_Expires in {timeout}s._",
                parse_mode="Markdown",
                reply_markup=keyboard,
            )
        except Exception as e:
            logger.warning("Could not send confirmation keyboard: %s", e)

        try:
            approved = await _asyncio.wait_for(future, timeout=timeout)
        except _asyncio.TimeoutError:
            manager._pending.pop(op_id, None)
            return False, op_id
        finally:
            manager._pending.pop(op_id, None)

        return approved, op_id

    manager.request = patched


def _build_tool_summary(tool_calls: list[dict]) -> str:
    """Build a compact summary of tools used."""
    if not tool_calls:
        return ""
    lines = [f"\n_🔧 Tools used ({len(tool_calls)}):_"]
    for tc in tool_calls:
        name = tc.get("tool", "?")
        ok = tc.get("result", {}).get("success", True)
        icon = "✅" if ok else "❌"
        lines.append(f"_{icon} {name}_")
    return "\n".join(lines)


# ------------------------------------------------------------------
# Unknown Command Handler
# ------------------------------------------------------------------
async def handle_unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("❓ Unknown command. Use /help to see what I can do.")


# ------------------------------------------------------------------
# Error Handler
# ------------------------------------------------------------------
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Exception while handling an update:", exc_info=context.error)


# ------------------------------------------------------------------
# Bootstrap
# ------------------------------------------------------------------
def main() -> None:
    logger.info("Starting TelePort2PI...")

    ollama = OllamaClient(
        base_url=config.OLLAMA_BASE_URL,
        default_model=config.DEFAULT_MODEL,
        request_timeout=config.OLLAMA_REQUEST_TIMEOUT_SECONDS,
        context_size=getattr(config, "OLLAMA_CONTEXT_SIZE", None),
    )
    if not ollama.is_available():
        logger.warning(
            "⚠️  Ollama not reachable at %s — starting anyway.", config.OLLAMA_BASE_URL
        )
    else:
        logger.info("✅ Ollama is running at %s", config.OLLAMA_BASE_URL)

    # Initialize memory manager
    memory_path = os.path.join(os.path.dirname(__file__), "..", "data", "memory.json")
    memory = MemoryManager(
        data_path=os.path.abspath(memory_path),
        ollama_base_url=config.OLLAMA_BASE_URL,
    )
    logger.info("🧠 Memory system initialized at %s", os.path.abspath(memory_path))

    app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()

    # Shared objects
    app.bot_data["ollama"] = ollama
    app.bot_data["memory"] = memory
    app.bot_data["default_model"] = config.DEFAULT_MODEL
    app.bot_data["system_prompt"] = config.SYSTEM_PROMPT

    # ── Agent setup (only if AGENT_ENABLED = True) ──────────
    agent_enabled = getattr(config, "AGENT_ENABLED", False)
    if agent_enabled:
        _setup_agent(app, ollama, config)

    # ── Existing command handlers ────────────────────────────
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("model", cmd_model))
    app.add_handler(CommandHandler("models", cmd_models))
    app.add_handler(CommandHandler("setmodel", cmd_setmodel))
    app.add_handler(CommandHandler("summarize", cmd_summarize))
    app.add_handler(CommandHandler("translate", cmd_translate))
    app.add_handler(CommandHandler("code", cmd_code))
    app.add_handler(CommandHandler("explain", cmd_explain))

    # Memory command handlers
    app.add_handler(CommandHandler("memory", cmd_memory))
    app.add_handler(CommandHandler("remember", cmd_remember))
    app.add_handler(CommandHandler("forget", cmd_forget))
    app.add_handler(CommandHandler("clear_memory", cmd_clear_memory))

    # ── Agent command handlers (always registered, guard inside) ─
    from agent_commands import (
        cmd_agent, cmd_normal, cmd_tools, cmd_skills, cmd_skill,
        cmd_cancel, handle_confirmation_callback,
    )
    app.add_handler(CommandHandler("agent", cmd_agent))
    app.add_handler(CommandHandler("normal", cmd_normal))
    app.add_handler(CommandHandler("tools", cmd_tools))
    app.add_handler(CommandHandler("skills", cmd_skills))
    app.add_handler(CommandHandler("skill", cmd_skill))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CallbackQueryHandler(handle_confirmation_callback, pattern=r"^confirm:"))

    # Plain text message handler
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # Unknown commands
    app.add_handler(MessageHandler(filters.COMMAND, handle_unknown))

    app.add_error_handler(error_handler)

    logger.info("TelePort2PI is online. Waiting for messages...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


def _setup_agent(app, ollama, config) -> None:
    """Initialize the tool registry, agent, and skill manager."""
    import os as _os

    project_root = _os.path.abspath(_os.path.join(_os.path.dirname(__file__), ".."))

    # Workspace directory — defaults to project root
    workspace_raw = getattr(config, "WORKSPACE_DIR", "")
    if workspace_raw:
        workspace_dir = _os.path.abspath(workspace_raw)
    else:
        workspace_dir = project_root
    logger.info("🗂  Workspace directory: %s", workspace_dir)

    # Config values with safe defaults
    max_iterations = getattr(config, "MAX_TOOL_ITERATIONS", 10)
    tool_timeout = getattr(config, "TOOL_TIMEOUT", 30)
    max_tool_output = getattr(config, "MAX_TOOL_OUTPUT", 20000)
    confirm_timeout = getattr(config, "CONFIRMATION_TIMEOUT_SECONDS", 60)
    shell_enabled = getattr(config, "SHELL_TOOL_ENABLED", False)
    python_enabled = getattr(config, "PYTHON_TOOL_ENABLED", False)
    git_enabled = getattr(config, "GIT_TOOLS_ENABLED", True)
    web_enabled = getattr(config, "WEB_SEARCH_ENABLED", False)
    skills_dir_raw = getattr(config, "SKILLS_DIR", "skills")

    from tools.registry import ToolRegistry
    from tools.filesystem import register_filesystem_tools
    from tools.shell import register_shell_tool
    from tools.python_tool import register_python_tool
    from tools.git_tool import register_git_tools
    from tools.web_tool import register_web_tools
    from agent import Agent
    from skills import SkillManager

    registry = ToolRegistry()

    # Always register filesystem tools
    register_filesystem_tools(registry, workspace_dir=workspace_dir, max_output=max_tool_output)
    logger.info("✅ Filesystem tools registered")

    if shell_enabled:
        register_shell_tool(registry, workspace_dir=workspace_dir, timeout=tool_timeout, max_output=max_tool_output)
        logger.info("✅ Shell tool registered")
    else:
        logger.info("ℹ️  Shell tool disabled (SHELL_TOOL_ENABLED = False)")

    if python_enabled:
        register_python_tool(registry, workspace_dir=workspace_dir, timeout=tool_timeout)
        logger.info("✅ Python exec tool registered")
    else:
        logger.info("ℹ️  Python exec tool disabled (PYTHON_TOOL_ENABLED = False)")

    if git_enabled:
        register_git_tools(registry, workspace_dir=workspace_dir, max_output=max_tool_output)
        logger.info("✅ Git tools registered (if workspace is a git repo)")

    if web_enabled:
        register_web_tools(registry, max_output=max_tool_output)
        logger.info("✅ Web tools registered")
    else:
        logger.info("ℹ️  Web tools disabled (WEB_SEARCH_ENABLED = False)")

    # Skills directory
    if _os.path.isabs(skills_dir_raw):
        skills_dir = skills_dir_raw
    else:
        skills_dir = _os.path.join(project_root, skills_dir_raw)

    skill_manager = SkillManager(skills_dir=skills_dir)
    skill_manager.reload()

    # Create agent
    agent = Agent(
        ollama=ollama,
        registry=registry,
        skill_manager=skill_manager,
        max_iterations=max_iterations,
        confirmation_timeout=confirm_timeout,
        tool_timeout=tool_timeout,
    )

    # Store in bot_data
    app.bot_data["agent"] = agent
    app.bot_data["tool_registry"] = registry
    app.bot_data["skill_manager"] = skill_manager

    enabled_count = len(registry.list_enabled())
    skill_count = len(skill_manager.list_skills())
    logger.info(
        "🤖 Agent initialized | tools=%d | skills=%d | max_iter=%d | workspace=%s",
        enabled_count, skill_count, max_iterations, workspace_dir,
    )


if __name__ == "__main__":
    main()