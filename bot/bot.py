"""
TelePort2PI — Main Bot
Entry point: initializes the Telegram bot and wires up all handlers.

Usage:
    python bot/bot.py
"""

import asyncio
import json
import logging
import os
import sys
import tempfile
import time
from collections import defaultdict

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    DictPersistence,
    MessageHandler,
    PersistenceInput,
    filters,
)

# Add the bot/ directory itself to path so sibling modules resolve correctly
sys.path.insert(0, os.path.dirname(__file__))
# Add project root so config/ is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from config import load_config


class JsonFilePersistence(DictPersistence):
    """File-backed :class:`DictPersistence` storing only ``user_data`` as JSON.

    Replaces the old ``PicklePersistence``: a pickle state file is
    arbitrary-code-execution on restart for anyone who can write
    ``data/bot_state.pkl`` (and the agent's CONFIRM-level tools can write
    files). JSON can only ever become plain dicts/lists/strings/numbers,
    so loading it is safe no matter how it got there.

    Writes are atomic (temp file in the same directory + ``os.replace``)
    and restricted to owner-only permissions, so a power cut mid-write
    can't corrupt the session store on the Pi's SD card.
    """

    def __init__(self, filepath: str) -> None:
        self._filepath = filepath
        user_data_json = ""
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                user_data_json = f.read()
        except FileNotFoundError:
            pass
        except OSError as e:
            logging.getLogger(__name__).warning(
                "Could not read persistence file %s (%s) — starting with empty sessions",
                filepath, e,
            )
        try:
            super().__init__(
                store_data=PersistenceInput(
                    bot_data=False, chat_data=False, user_data=True, callback_data=False
                ),
                user_data_json=user_data_json,
            )
        except TypeError as e:
            # Corrupt/hand-edited state file: never crash-loop the bot
            # on startup — log loudly and start with empty sessions.
            logging.getLogger(__name__).warning(
                "Persistence file %s is unreadable (%s) — "
                "starting with empty sessions (history will be rebuilt)",
                filepath, e,
            )
            super().__init__(
                store_data=PersistenceInput(
                    bot_data=False, chat_data=False, user_data=True, callback_data=False
                ),
                user_data_json="",
            )

    async def update_user_data(self, user_id: int, data: dict) -> None:
        await super().update_user_data(user_id, data)
        self._write_user_data()

    async def drop_user_data(self, user_id: int) -> None:
        await super().drop_user_data(user_id)
        self._write_user_data()

    def _write_user_data(self) -> None:
        raw = self._user_data or {}
        # PTB keys user_data by int; JSON needs strings. DictPersistence
        # already re-encodes on load, keys just need to survive the trip.
        payload = {str(uid): value for uid, value in raw.items()}
        directory = os.path.dirname(os.path.abspath(self._filepath))
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            dir=directory, prefix=".bot_state_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self._filepath)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

try:
    config = load_config()
except FileNotFoundError as e:
    print(f"ERROR: {e}")
    sys.exit(1)

from markdown import send_model_text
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
# Logging Setup (rotating file — an SD card fills up otherwise)
# ------------------------------------------------------------------
import logging.handlers

_log_dir = os.path.dirname(os.path.abspath(config.LOG_FILE))
os.makedirs(_log_dir, exist_ok=True)

_file_handler = logging.handlers.RotatingFileHandler(
    config.LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
)
logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        _file_handler,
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
from auth import is_authorized


def _is_authorized(user_id: int) -> bool:
    # Fail closed: an empty/missing whitelist authorizes nobody.
    return is_authorized(user_id, config.ALLOWED_USER_IDS)


def _maybe_expire_session(context) -> None:
    """Reset a session idle longer than SESSION_TIMEOUT_SECONDS (0 = never).

    History/model/agent-mode reset to defaults — the same effect as the
    user sending /reset and starting fresh. Persisted user_data makes this
    survive restarts too (a bot restarted after a long idle starts clean).
    """
    timeout = config.SESSION_TIMEOUT_SECONDS
    if not timeout or timeout <= 0:
        return
    last = context.user_data.get("last_active")
    if last is None:
        return
    if time.time() - float(last) > timeout:
        for key in ("history", "model", "agent_mode", "active_skills"):
            context.user_data.pop(key, None)
        context.user_data["last_active"] = time.time()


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

    # Initialize user session (with idle expiry — a stale session resets)
    _maybe_expire_session(context)
    if "history" not in context.user_data:
        context.user_data["history"] = []
    if "model" not in context.user_data:
        context.user_data["model"] = config.DEFAULT_MODEL
    if "agent_mode" not in context.user_data:
        # Agent mode is ON by default for every session when enabled in
        # config — no need to send /agent first. (/normal opts out.)
        context.user_data["agent_mode"] = bool(config.AGENT_ENABLED)
    context.user_data["last_active"] = time.time()

    model = context.user_data["model"]
    history: list[dict] = context.user_data["history"]

    # ── Memory: detect explicit save intent ──────────────────
    # (sync disk/HTTP work offloaded so the event loop never blocks)
    import state

    memory: MemoryManager = state.get_memory()
    if memory:
        memory_text = memory.detect_memory_intent(user_text)
        if memory_text:
            saved = await asyncio.to_thread(memory.add_memory, user_id, memory_text)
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
        memory_context = await asyncio.to_thread(
            memory.build_memory_context, user_id, user_text
        )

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

    ollama: OllamaClient = state.get_ollama()

    # ── Agent mode ──────────────────────────────────────────
    agent_enabled = config.AGENT_ENABLED
    agent_mode_on = context.user_data.get("agent_mode", False)

    if agent_enabled and agent_mode_on:
        await _handle_agent_message(update, context, messages, model, user_id, history)
        return

    # ── Normal chat (sync Ollama call offloaded to a thread) ──
    try:
        response = await asyncio.to_thread(ollama.chat, messages=messages, model=model)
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
        await send_model_text(update.message, chunk)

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

    import state

    agent: Agent = state.get_agent()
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

    # Confirmation callback: the agent loop calls this with the real op_id
    # so the keyboard's callback_data can resolve the pending future.
    # Each request gets its own callback bound to *this* update/chat —
    # no monkey-patching of the shared ConfirmationManager.
    async def send_confirmation(op_id: str, description: str) -> None:
        keyboard = make_confirmation_keyboard(op_id)
        timeout = getattr(config, "CONFIRMATION_TIMEOUT_SECONDS", 120)
        try:
            await update.message.reply_text(
                f"⚠️ *Confirmation required*\n\n{description}\n\n"
                f"_This will expire in {timeout}s._",
                parse_mode="Markdown",
                reply_markup=keyboard,
            )
        except Exception as e:
            # The description embeds model-controlled text (file paths,
            # code previews) — stray Markdown metacharacters can make
            # Telegram reject it. Fall back to plain text so the user
            # can still approve/deny instead of the request timing out.
            logger.warning(
                "Confirmation message (Markdown) failed (%s) — retrying as plain text", e
            )
            try:
                await update.message.reply_text(
                    f"⚠️ Confirmation required\n\n{description}\n\n"
                    f"This will expire in {timeout}s.",
                    reply_markup=keyboard,
                )
            except Exception as e2:
                logger.warning("Failed to send confirmation message: %s", e2)

    # Set up cancellation. The event is an asyncio object and user_data
    # is JSON-persisted, so it lives in state.py — never in user_data.
    cancel_event = asyncio.Event()
    state.set_agent_cancel_event(user_id, cancel_event)

    active_skills = context.user_data.get("active_skills", [])

    try:
        result = await agent.run(
            messages=messages,
            model=model,
            user_id=user_id,
            cancel_event=cancel_event,
            status_callback=update_status,
            confirmation_callback=send_confirmation,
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
        state.clear_agent_cancel_event(user_id, cancel_event)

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
        await send_model_text(update.message, chunk)

    logger.info(
        "Agent responded | user=%d | model=%s | iterations=%d | tools=%d | duration=%.1fs",
        user_id, model, result.iterations, len(result.tool_calls_made), result.duration,
    )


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

    if not config.ALLOWED_USER_IDS:
        logger.warning(
            "⚠️  ALLOWED_USER_IDS is empty in config/config.py — "
            "nobody is authorized and the bot will refuse all requests. "
            'Add your Telegram user ID (e.g. ALLOWED_USER_IDS = [123456789]).'
        )

    ollama = OllamaClient(
        base_url=config.OLLAMA_BASE_URL,
        default_model=config.DEFAULT_MODEL,
        request_timeout=config.OLLAMA_REQUEST_TIMEOUT_SECONDS,
        context_size=config.OLLAMA_CONTEXT_SIZE,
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

    # Services live in module state, NOT bot_data: with persistence on,
    # PTB replaces bot_data with the loaded pickle at initialize() and
    # deepcopies+pickles it every cycle (wiping/unpicklable objects).
    import state

    state.config = config
    state.ollama = ollama
    state.memory = memory
    state.agent_enabled = bool(config.AGENT_ENABLED)

    # Persist per-user state only (history/model/agent-mode/last_active)
    # as JSON — never pickle: loading a pickle executes arbitrary code,
    # and the agent's own CONFIRM-level tools can write files.
    # bot_data/chat_data/callback_data are explicitly NOT stored.
    # (An old data/bot_state.pkl from pre-JSON installs is deliberately
    # ignored/unread — sessions simply start fresh once.)
    _project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    _persistence_path = os.path.join(_project_root, "data", "bot_state.json")
    os.makedirs(os.path.dirname(_persistence_path), exist_ok=True)
    persistence = JsonFilePersistence(filepath=_persistence_path)

    app = (
        Application.builder()
        .token(config.TELEGRAM_BOT_TOKEN)
        .persistence(persistence)
        .build()
    )

    # ── Agent setup (only if AGENT_ENABLED = True) ──────────
    if config.AGENT_ENABLED:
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

    # Workspace = write sandbox. Reads are unrestricted; writes/edits are
    # confined here. Default: ~/Documents/Teleport2PI (created if missing).
    workspace_raw = config.WORKSPACE_DIR or ""
    if workspace_raw:
        workspace_dir = _os.path.abspath(workspace_raw)
    else:
        workspace_dir = _os.path.join(_os.path.expanduser("~"), "Documents", "Teleport2PI")
    _os.makedirs(workspace_dir, exist_ok=True)
    logger.info(
        "🗂  Write workspace: %s (reads unrestricted; writes confined here)",
        workspace_dir,
    )

    # The bot's own secret-bearing files are never readable/searchable
    # through the agent tools (a prompt injection must not be able to
    # exfiltrate the Telegram token or session/memory stores).
    sensitive_paths = (
        _os.path.join(project_root, "config", "config.py"),
        _os.path.join(project_root, "data", "bot_state.json"),
        _os.path.join(project_root, "data", "bot_state.pkl"),
        _os.path.join(project_root, "data", "memory.db"),
        _os.path.join(project_root, "data", "memory.db-wal"),
        _os.path.join(project_root, "data", "memory.db-shm"),
        _os.path.join(project_root, "data", "memory.json"),
        _os.path.join(project_root, "data", "memory.json.migrated"),
    )

    # Config values (typed TelePortConfig with safe defaults)
    max_iterations = config.MAX_TOOL_ITERATIONS
    tool_timeout = config.TOOL_TIMEOUT
    max_tool_output = config.MAX_TOOL_OUTPUT
    confirm_timeout = config.CONFIRMATION_TIMEOUT_SECONDS
    shell_enabled = config.SHELL_TOOL_ENABLED
    python_enabled = config.PYTHON_TOOL_ENABLED
    git_enabled = config.GIT_TOOLS_ENABLED
    web_enabled = config.WEB_SEARCH_ENABLED
    skills_dir_raw = config.SKILLS_DIR

    from tools.registry import ToolRegistry
    from tools.filesystem import register_filesystem_tools
    from tools.shell import register_shell_tool
    from tools.python_tool import register_python_tool
    from tools.git_tool import register_git_tools
    from tools.web_tool import register_web_tools
    from tools.weather_tool import register_weather_tools
    from tools.device_tool import register_device_tools
    from agent import Agent
    from skills import SkillManager

    registry = ToolRegistry()

    # Always register filesystem tools
    register_filesystem_tools(
        registry,
        workspace_dir=workspace_dir,
        max_output=max_tool_output,
        sensitive_paths=sensitive_paths,
    )
    logger.info("✅ Filesystem tools registered")

    # Device status and weather are read-only — always available in agent
    # mode (no config flag, no installer prompt).
    register_device_tools(registry)
    logger.info("✅ Device status tool registered")
    register_weather_tools(registry, timeout=tool_timeout)
    logger.info("✅ Weather tool registered")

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

    # Store in process state (NOT bot_data — persistence wipes/pickles it)
    import state

    state.agent = agent
    state.tool_registry = registry
    state.skill_manager = skill_manager

    enabled_count = len(registry.list_enabled())
    skill_count = len(skill_manager.list_skills())
    logger.info(
        "🤖 Agent initialized | tools=%d | skills=%d | max_iter=%d | workspace=%s",
        enabled_count, skill_count, max_iterations, workspace_dir,
    )


if __name__ == "__main__":
    main()