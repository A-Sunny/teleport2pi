# TelePort2PI 🤖

**A self-hosted AI gateway and agent platform: Telegram → Raspberry Pi**

Chat with local AI models running on your Raspberry Pi — from anywhere in the world, via Telegram. Your data never leaves your home.

Now with a full **agent mode**: the AI can read files, search code, run tools, and act on your behalf — all with your approval, all locally.

---

## Install (one line)

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/a-sunny/teleport2pi/main/install.sh)
```

The installer will:
- Clone the repo & create a Python virtual environment
- Install all dependencies
- Walk you through config (bot token, user ID, model)
- Detect existing Ollama models or install Ollama fresh
- Optionally set up a systemd service (auto-start on boot)

---

## Uninstall

```bash
bash ~/teleport2pi/uninstall.sh
```

If uninstall.sh is already removed

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/a-sunny/teleport2pi/main/uninstall.sh)
```

---

## Update

```bash
bash ~/teleport2pi/update.sh
```

The updater preserves: `config/config.py` (bot token), `data/memory.db` (SQLite memories), `data/bot_state.json` (persisted sessions), `skills/`, and `logs/`. It keeps a timestamped backup at `~/teleport2pi_backup_<timestamp>_<pid>` — delete it manually once the updated bot is confirmed healthy (it contains your `config.py` with the bot token).

---

## Features

- 💬 **Full AI chat** with conversation history
- 🔒 **Private** — all inference runs locally via [Ollama](https://ollama.com)
- 🌍 **Remote access** via Telegram (no VPN or port forwarding needed)
- 🔄 **Multi-model** — switch between LLaMA, Mistral, Phi, Qwen, and more
- 🛡️ **Secure** — user whitelist + rate limiting built in
- 🧠 **Memory** — per-user long-term memory with semantic retrieval
- 🤖 **Agent mode** — tool calling, file access, shell, git, web tools
- 📚 **Skill system** — modular instruction sets for specialized tasks
- ⚡ **Lightweight** — Python stdlib + requests + python-telegram-bot, nothing else

---

## Requirements

| Component | Requirement |
|-----------|-------------|
| Hardware | Raspberry Pi 5 (8GB recommended) |
| OS | Raspberry Pi OS (64-bit) |
| Python | 3.11+ (3.12/3.13 recommended) |
| AI Runtime | [Ollama](https://ollama.com) |
| Interface | Telegram bot token (via [@BotFather](https://t.me/BotFather)) |

---

## Bot Commands

### Basic
| Command | Description |
|---------|-------------|
| `/start` | Welcome message |
| `/help` | Show all commands |
| `/reset` | Clear conversation history |
| `/status` | Show Ollama status, model, and agent mode |

### Model Management
| Command | Description |
|---------|-------------|
| `/model` | Show active model |
| `/models` | List installed models |
| `/setmodel <name>` | Switch to a different model |

### AI Shortcuts
| Command | Description |
|---------|-------------|
| `/summarize <text>` | Summarize text |
| `/translate <lang> <text>` | Translate text |
| `/code <task>` | Generate code |
| `/explain <topic>` | Explain a concept simply |

### Memory
| Command | Description |
|---------|-------------|
| `/memory` | Show stored memories |
| `/remember <text>` | Save a memory |
| `/forget <text>` | Delete memories matching text |
| `/clear_memory` | Wipe all memories |

### Agent Mode 🤖
| Command | Description |
|---------|-------------|
| `/agent` | Enable agent mode (tool calling) |
| `/normal` | Return to simple chat |
| `/tools` | List available tools |
| `/skills` | List available skills |
| `/skill <name>` | Inspect a skill |
| `/cancel` | Cancel a running agent operation |

---

## Agent Mode

In agent mode, the AI can use tools to take real actions:

```
You:   "Read bot.py and explain how authentication works."
AI:    🔧 read_file(path='bot/bot.py')
       ✅ Done. Here's how auth works: ...

You:   "Fix the rate limiting bug."
AI:    🔧 read_file(path='bot/bot.py')
       🔧 edit_file(path='bot/bot.py', ...)
       ⚠️  Confirmation required — Allow / Deny
       🔧 run_command('python -m py_compile bot/bot.py')   # shell tool, if enabled
       ✅ Fixed and verified.
```

Agent mode is **on by default** for new sessions when `AGENT_ENABLED = True` — no need to send `/agent` first. Use `/agent` to re-enable it manually, and `/normal` to return to simple chat.

### Confirmation Dialogs

Dangerous operations show an inline keyboard:

```
⚠️ Confirmation required

Edit `bot/bot.py`

[ ✅ Allow ] [ ❌ Deny ]
```

Only you (the authorized user) can approve. Requests expire after 120 seconds (`CONFIRMATION_TIMEOUT_SECONDS`).

---

## Configuration

Copy the example and fill in your values:

```bash
cp config/config.example.py config/config.py
nano config/config.py
```

### Core settings (existing)

```python
TELEGRAM_BOT_TOKEN = "your-token"
ALLOWED_USER_IDS = [123456789]
OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL = "openbmb/minicpm5:latest"
RATE_LIMIT_PER_MINUTE = 10
MAX_HISTORY_TURNS = 10
```

### Agent settings (new — all optional with safe defaults)

```python
AGENT_ENABLED = True          # Enable agent mode (default: True)
MAX_TOOL_ITERATIONS = 10      # Max tool calls per request
WORKSPACE_DIR = ""            # Write workspace (default: ~/Documents/Teleport2PI);
                              # agent reads anywhere EXCEPT credential files
                              # (.ssh, .env, keys, bot's own config/state)
TOOL_TIMEOUT = 30             # Seconds per tool call
MAX_TOOL_OUTPUT = 20000       # Max chars from any tool

SHELL_TOOL_ENABLED = False    # HIGH RISK — enable manually
PYTHON_TOOL_ENABLED = False   # HIGH RISK — enable manually
GIT_TOOLS_ENABLED = True      # git_status, git_diff, git_log, git_commit
WEB_SEARCH_ENABLED = True     # web_search, fetch_url (enabled by default)

SKILLS_DIR = "skills"         # Skill directory
```

> **Existing `config.py` files work without changes.** All new settings have safe defaults.

---

## Skill System

Skills are Markdown instruction files that teach the model how to approach a category of task.

```
skills/
├── coding/SKILL.md
├── debugging/SKILL.md
├── python/SKILL.md
└── raspberry-pi/SKILL.md
```

### Adding a custom skill

```bash
mkdir skills/my-skill
cat > skills/my-skill/SKILL.md << 'EOF'
---
name: my-skill
description: How to approach my specific task.
tags:
  - custom
---

# My Skill

## Workflow
...
EOF
```

Skills are automatically discovered on startup. They are **text instructions only** — they cannot grant tool permissions.

### Using skills in agent mode

Just ask the model to load a skill:
```
"Load the coding skill and fix the bug in commands.py"
```

Or inspect available skills with `/skills`.

---

## Tool System

Tools are actions the model can request. The Python application enforces all permissions.

| Tool | Category | Permission |
|------|----------|-----------|
| `list_files` | Files | Safe |
| `read_file` | Files | Safe |
| `search_files` | Files | Safe |
| `write_file` | Files | Confirmation |
| `edit_file` | Files | Confirmation |
| `run_command` | System | Confirmation |
| `python_exec` | Python | Confirmation |
| `git_status` | Git | Safe |
| `git_diff` | Git | Safe |
| `git_log` | Git | Safe |
| `git_commit` | Git | Confirmation |
| `web_search` | Web | Safe |
| `fetch_url` | Web | Safe |
| `device_status` | System | Safe |
| `weather` | Weather | Safe |

### Adding a custom tool

Create a function in `bot/tools/` and register it in `_setup_agent()` in `bot/bot.py`:

```python
from tools.registry import Tool, PermissionLevel

def my_handler(query: str) -> dict:
    return {"success": True, "output": f"Result for {query}"}

registry.register(Tool(
    name="my_tool",
    description="Does something useful.",
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Input"}},
        "required": ["query"],
    },
    handler=my_handler,
    permission=PermissionLevel.SAFE,
    category="Custom",
))
```

---

## Security

- Access restricted to `ALLOWED_USER_IDS` — enforced at the application level (**fail-closed**: an empty whitelist authorizes nobody)
- Rate limiting prevents abuse
- Long-polling — **no inbound ports required**
- Write workspace: writes/edits are confined to `WORKSPACE_DIR` (default `~/Documents/Teleport2PI`) via `os.path.realpath()` + boundary check
- **Secret denylist**: the agent's `read_file`/`search_files` can read almost anywhere, but credential-bearing paths are hard-blocked — SSH/GPG stores (`.ssh`, `.gnupg`), private keys & certs (`.pem`, `.key`, `id_*`), all `.env*` files, `/etc/shadow`, cloud credential stores, and TelePort2PI's own `config/config.py` + session/memory stores. The same denylist blocks writes, so the agent can never overwrite a key/env/config file either. This is the prompt-injection containment boundary: a poisoned web page or memory must not be able to exfiltrate your bot token or SSH keys.
- Sessions persist as JSON (`data/bot_state.json`, `0600`, atomic writes) — **never pickle**, so restoring state can't execute code
- Dependencies install from a hash-pinned lockfile (`requirements.lock`, `pip install --require-hashes`) — fresh clones get tamper-evident, reproducible packages instead of "whatever is latest today"
- Path traversal blocked via `os.path.realpath()` + workspace boundary check
- Shell tool: sanitized environment, no secrets passed to subprocess
- Dangerous operations require inline keyboard confirmation (bound to the requesting user, 120s expiry, full-UUID ids)
- Agent loop capped at `MAX_TOOL_ITERATIONS` **tool calls** (not rounds)
- Skills cannot grant permissions — only config flags do
- All AI computation stays local
- See [SECURITY.md](SECURITY.md) for token rotation, backup/restore, and the full threat model

---

## Running Without Agent Features

Set `AGENT_ENABLED = False` in your `config.py`. (The default is `True` — agent mode is on for new sessions in current versions.) With it off, no tools are registered, the agent loop never runs, and the bot behaves exactly like plain chat. Existing v1-era `config.py` files keep working: anything you don't set falls back to the typed defaults in `bot/config.py`.

---

## Managing the Service

```bash
sudo systemctl start teleport2pi
sudo systemctl stop teleport2pi
sudo systemctl restart teleport2pi
sudo systemctl status teleport2pi
sudo journalctl -u teleport2pi -f
```

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Bot doesn't start | Check `logs/teleport2pi.log` |
| Ollama not reachable | Run `ollama serve` on the Pi |
| Tool calling not working | Use a model that supports tool calling (e.g., `qwen2.5`, `llama3.1`) |
| Confirmation dialog not appearing | Check `AGENT_ENABLED = True` in config |
| Skills not found | Check `SKILLS_DIR` path and that `SKILL.md` has valid front-matter |
| Memories always look irrelevant / recency-only | Pull the embedding model: `ollama pull nomic-embed-text` (the installer does this best-effort; without it, memory falls back to recency) |
| Path traversal blocked | Writes/edits are confined to `WORKSPACE_DIR` by design; credential files (`.ssh`, `.env`, keys, bot config/state) are blocked for reads too |
| Corrupt session state | `data/bot_state.json` is JSON — if it's unreadable the bot logs a warning and starts with empty sessions; delete the file to reset |

---

## Project Structure

```
teleport2pi/
├── bot/
│   ├── bot.py               # Entry point, auth, rate limiting, chat + agent loop
│   ├── config.py            # Typed config loader with safe defaults
│   ├── state.py             # Process-wide service singletons (never persisted)
│   ├── auth.py              # Fail-closed whitelist guard
│   ├── commands.py          # All /command handlers
│   ├── agent_commands.py    # /agent /normal /tools /skills /skill /cancel
│   ├── ollama_client.py     # Ollama REST API client (with tool calling)
│   ├── memory.py            # Long-term memory (SQLite) with semantic retrieval
│   ├── memory_commands.py   # /memory /remember /forget /clear_memory
│   ├── markdown.py          # Model-text → Telegram MarkdownV2 conversion
│   ├── agent/
│   │   ├── agent.py         # Agent facade
│   │   ├── loop.py          # Agentic iteration loop
│   │   └── confirmation.py  # Telegram inline confirmation system
│   ├── tools/
│   │   ├── registry.py      # Tool dataclass + ToolRegistry
│   │   ├── filesystem.py    # list_files, read_file, search_files, write_file, edit_file
│   │   ├── shell.py         # run_command
│   │   ├── python_tool.py   # python_exec
│   │   ├── git_tool.py      # git_status, git_diff, git_log, git_commit
│   │   ├── web_tool.py      # web_search (ddgs), fetch_url (SSRF-guarded)
│   │   ├── weather_tool.py  # weather (Open-Meteo, no API key)
│   │   └── device_tool.py   # device_status (CPU/mem/disk/temp/uptime)
│   └── skills/
│       └── manager.py       # SkillManager
├── skills/
│   ├── coding/SKILL.md
│   ├── debugging/SKILL.md
│   ├── python/SKILL.md
│   └── raspberry-pi/SKILL.md
├── config/
│   └── config.example.py    # Configuration template (copy to config.py)
├── docs/
│   └── architecture.md
├── install.sh
├── uninstall.sh
├── update.sh
├── requirements.txt         # Dependency constraints (human-edited)
└── requirements.lock        # Hash-pinned lockfile (pip-compile, committed)
```

---

## License

MIT