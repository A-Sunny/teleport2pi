# TelePort2PI — Architecture (v2)

## Overview

TelePort2PI v2 is a four-layer system: a Telegram interface, a Python bot service with an optional agent layer, a local Ollama AI runtime, and an optional tool execution layer.

```
┌─────────────────────────────────────────────────────────────┐
│                       User Device                            │
│                   Telegram App                               │
└────────────────────────┬────────────────────────────────────┘
                         │  HTTPS (Telegram API)
                         ▼
┌─────────────────────────────────────────────────────────────┐
│                  Telegram Bot API                            │
│            (Cloud relay — no AI here)                        │
└────────────────────────┬────────────────────────────────────┘
                         │  Long-polling
                         ▼
┌─────────────────────────────────────────────────────────────┐
│                 Raspberry Pi 5 (8GB)                         │
│                                                              │
│  ┌───────────────────────────────────────────────────────┐   │
│  │          bot/bot.py  (Entry Point)                    │   │
│  │  • Auth guard (ALLOWED_USER_IDS)                      │   │
│  │  • Rate limiter                                       │   │
│  │  • Per-user conversation history                      │   │
│  │  • Memory injection                                   │   │
│  │  • Mode routing (normal / agent)                      │   │
│  └──────────┬──────────────────────┬─────────────────────┘   │
│             │                      │                          │
│     (normal mode)           (agent mode)                     │
│             │                      │                          │
│             ▼                      ▼                          │
│  ┌──────────────────┐  ┌──────────────────────────────────┐  │
│  │  commands.py     │  │  agent/agent.py                  │  │
│  │  memory_commands │  │  agent/loop.py                   │  │
│  │  agent_commands  │  │  agent/confirmation.py           │  │
│  └──────────┬───────┘  └──────────────────────────────────┘  │
│             │                      │                          │
│             ▼                      ▼                          │
│  ┌──────────────────────────────────────────────────────────┐ │
│  │           bot/ollama_client.py  (AI Layer)               │ │
│  │  REST → http://localhost:11434                           │ │
│  │  Supports: chat, generate, chat_with_tools               │ │
│  └──────────────────────────────────────────────────────────┘ │
│             │                      │                          │
│     (plain response)      (tool_calls returned)              │
│             │                      │                          │
│             ▼                      ▼                          │
│  ┌──────────────────────────────────────────────────────────┐ │
│  │              Ollama Runtime                              │ │
│  │        LLaMA / Mistral / Phi / Qwen / etc.              │ │
│  └──────────────────────────────────────────────────────────┘ │
│                           │                                   │
│                    (tool calls)                               │
│                           ▼                                   │
│  ┌──────────────────────────────────────────────────────────┐ │
│  │              bot/tools/ (Tool Registry)                  │ │
│  │  • ToolRegistry — validates, dispatches, enforces        │ │
│  │  • filesystem.py — list/read/search/write/edit files     │ │
│  │  • shell.py — run_command (timeout, env sanitized)       │ │
│  │  • python_tool.py — python_exec (subprocess isolated)    │ │
│  │  • git_tool.py — status/diff/log/commit                  │ │
│  │  • web_tool.py — search (ddgs) / fetch (SSRF-guarded)    │ │
│  └──────────────────────────────────────────────────────────┘ │
│                                                               │
└───────────────────────────────────────────────────────────────┘
```

---

## Data Flow — Normal Chat

1. User types a message in Telegram
2. Telegram Bot API delivers it via long-polling
3. `bot.py` checks auth + rate limit
4. Memory system retrieves relevant context
5. Conversation history + message → Ollama `/api/chat`
6. Ollama returns a plain text response
7. Response sent back to user via Telegram

## Data Flow — Agent Mode

1. User sends a task message; agent mode is enabled
2. `bot.py` routes to `_handle_agent_message()`
3. A status message ("🧠 Working...") is sent immediately
4. `Agent.run()` calls `AgentLoop.run()`
5. Loop calls `ollama.chat_with_tools(messages, tools=schema)`
6. **If Ollama returns tool_calls:**
   - For each tool call:
     - `ToolRegistry.execute()` is called
     - CONFIRM-level tools pause: Telegram sends inline keyboard
     - User clicks Allow/Deny; `ConfirmationManager` resolves the Future
     - Tool result appended to `messages` as `{"role": "tool", ...}`
   - Loop repeats (up to `MAX_TOOL_ITERATIONS`)
7. **If Ollama returns plain text:** loop exits, final response sent
8. History updated; tool summary appended to response

---

## Key Design Decisions

### MODEL DECIDES — APPLICATION ENFORCES

The model may request any tool call. The Python application decides whether:
- The tool is registered and enabled
- The permission level allows execution without confirmation
- The path is inside the workspace sandbox
- The operation is within timeout limits

Skills, memory, and conversation history cannot override these controls.

### No external AI calls

All inference happens on-device. No OpenAI, Anthropic, or any cloud API.

### Long-polling vs Webhooks

No inbound ports required. The Pi only makes outbound connections.

### Backward compatibility

`AGENT_ENABLED = False` makes v2 behave identically to v1 (plain chat, no tools). Note the shipped default is `True` — agent mode is on for new sessions unless you opt out. Existing `config.py` files work without modification: `bot/config.py` loads the user file once and exposes a typed `TelePortConfig`, filling anything missing from safe defaults (older configs simply get the defaults for new keys).

### Async architecture

python-telegram-bot 22.x is fully async. The OllamaClient uses synchronous `requests`, which is called via `asyncio.to_thread()` in the agent loop to avoid blocking the event loop.

### Workspace sandbox

Writes/edits resolve paths with `os.path.realpath()` and check the result against `WORKSPACE_DIR`. This blocks `../` traversal, absolute escapes, and symlinks that escape the workspace. Reads may go anywhere **except** a secret denylist (SSH/GPG stores, key/cert files, `.env*`, `/etc/shadow`, cloud credential stores, and the bot's own config/state/memory files) — the same denylist also blocks writes, so the agent can never overwrite a credential file. This is the prompt-injection containment boundary.

### Memory integration

The memory system (introduced in v1) is fully preserved. In agent mode, memory context is still injected into the system message before the agent loop runs. Future versions may expose memory as explicit tools (`search_memory`, `remember`).

---

## File Reference

| File | Purpose |
|------|---------|
| `bot/bot.py` | Entry point, auth, rate limiting, chat + agent routing |
| `bot/commands.py` | All `/command` handlers |
| `bot/agent_commands.py` | `/agent` `/normal` `/tools` `/skills` `/skill` `/cancel` |
| `bot/ollama_client.py` | Ollama REST client (chat, generate, chat_with_tools) |
| `bot/memory.py` | Per-user memory (SQLite `data/memory.db`, WAL) with embedding retrieval (`nomic-embed-text`; recency fallback) |
| `bot/config.py` | Typed config loader with safe defaults |
| `bot/state.py` | Process-wide service singletons (never persisted/serialized) |
| `bot/auth.py` | Fail-closed whitelist guard (`authorized_only`) |
| `bot/markdown.py` | Model-text → Telegram MarkdownV2 conversion |
| `bot/memory_commands.py` | Memory command handlers |
| `bot/agent/agent.py` | Agent facade — wires all agent components |
| `bot/agent/loop.py` | Agentic iteration loop with tool execution |
| `bot/agent/confirmation.py` | asyncio.Future-based confirmation with expiry |
| `bot/tools/registry.py` | Tool dataclass, PermissionLevel, ToolRegistry |
| `bot/tools/filesystem.py` | Sandboxed filesystem tools |
| `bot/tools/shell.py` | run_command with env sanitization |
| `bot/tools/python_tool.py` | python_exec via subprocess |
| `bot/tools/git_tool.py` | Git read/write tools |
| `bot/tools/web_tool.py` | Web search (`ddgs` metasearch) + SSRF-guarded URL fetch |
| `bot/tools/weather_tool.py` | Weather via Open-Meteo (no API key; IP-geolocation over HTTPS) |
| `bot/tools/device_tool.py` | Device status (CPU/mem/disk/temp/uptime) |
| `bot/skills/manager.py` | Skill discovery, YAML parsing, caching |
| `skills/*/SKILL.md` | Skill instruction files |
| `config/config.example.py` | Configuration template |
| `data/memory.db` | Persistent memory store (SQLite; legacy `memory.json` auto-migrates) |
| `data/bot_state.json` | Persisted per-user sessions (JSON, `0600` — never pickle) |

---

## Security Model

| Layer | Control |
|-------|---------|
| Telegram auth | `ALLOWED_USER_IDS` whitelist, checked in `bot.py` (**fail-closed**: empty whitelist = nobody authorized) |
| Rate limiting | Per-user in-memory counter |
| Tool permissions | `PermissionLevel.SAFE / CONFIRM / DISABLED` |
| Workspace sandbox | `realpath()` + boundary check against `WORKSPACE_DIR` (writes/edits) |
| Secret denylist | Reads/searches/writes blocked for credential paths (`.ssh`, `.gnupg`, keys/certs, `.env*`, `/etc/shadow`, cloud credential stores, bot's own config/state) — prompt-injection containment |
| Persistence | JSON state (`bot_state.json`, `0600`, atomic writes) — never pickle; SQLite memory (WAL) |
| Supply chain | Bounded ranges in `requirements.txt` (per-Python/platform resolution; no lockfile) |
| Shell secrets | Sanitized env: no `TELEGRAM_BOT_TOKEN`, API keys, etc. |
| Tool timeout | `subprocess.run(timeout=TOOL_TIMEOUT)` |
| Output limit | All tool output truncated to `MAX_TOOL_OUTPUT` |
| Iteration cap | `MAX_TOOL_ITERATIONS` hard limit |
| Confirmation auth | Only the requesting user's `user_id` can approve |
| Confirmation expiry | `CONFIRMATION_TIMEOUT_SECONDS` (asyncio.wait_for) |
| Skills | Read-only text — cannot grant permissions |

---

## Scaling Notes

- Raspberry Pi 5 (8GB) runs 7B quantized models comfortably
- Use Q4_K_M or Q5_K_M quantized models for best performance
- Keep `MAX_HISTORY_TURNS` low (5–10) to limit context window
- Tool calling works best with models explicitly trained for it (Qwen2.5, LLaMA 3.1+)
- Models without tool-calling support fall back to plain chat automatically