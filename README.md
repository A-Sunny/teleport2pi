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

The updater preserves: `config/config.py`, `data/memory.json`, `skills/`, and `logs/`.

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
| Python | 3.10+ |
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
       🔧 run_command('python -m py_compile bot/bot.py')
       ✅ Fixed and verified.
```

Enable it with `/agent`. Return to normal chat with `/normal`.

### Confirmation Dialogs

Dangerous operations show an inline keyboard:

```
⚠️ Confirmation required

Edit `bot/bot.py`

[ ✅ Allow ] [ ❌ Deny ]
```

Only you (the authorized user) can approve. Requests expire after 60 seconds.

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
AGENT_ENABLED = True          # Enable agent mode (default: False)
MAX_TOOL_ITERATIONS = 10      # Max tool calls per request
WORKSPACE_DIR = ""            # Write workspace (default: ~/Documents/Teleport2PI); reads are unrestricted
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

- Access restricted to `ALLOWED_USER_IDS` — enforced at the application level
- Rate limiting prevents abuse
- Long-polling — **no inbound ports required**
- Write workspace: the agent can read anywhere on the host, but writes/edits are confined to `WORKSPACE_DIR` (default `~/Documents/Teleport2PI`)
- Path traversal blocked via `os.path.realpath()` + workspace boundary check
- Shell tool: sanitized environment, no secrets passed to subprocess
- Dangerous operations require inline keyboard confirmation
- Only the requesting authorized user can approve confirmations
- Confirmation requests expire after `CONFIRMATION_TIMEOUT_SECONDS`
- Agent loop capped at `MAX_TOOL_ITERATIONS`
- Skills cannot grant permissions — only config flags do
- All AI computation stays local

---

## Running Without Agent Features

Set `AGENT_ENABLED = False` in your `config.py` (the default). The bot behaves exactly as before. No tools, no agent loop, no skill system is activated.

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
| Path traversal blocked | Writes/edits are confined to `WORKSPACE_DIR` by design (reads are unrestricted) |

---

## Project Structure

```
teleport2pi/
├── bot/
│   ├── bot.py               # Entry point, auth, rate limiting, chat + agent loop
│   ├── commands.py          # All /command handlers
│   ├── agent_commands.py    # /agent /normal /tools /skills /skill /cancel
│   ├── ollama_client.py     # Ollama REST API client (with tool calling)
│   ├── memory.py            # Long-term memory with semantic retrieval
│   ├── memory_commands.py   # /memory /remember /forget /clear_memory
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
│   │   └── web_tool.py      # web_search, fetch_url
│   └── skills/
│       └── manager.py       # SkillManager
├── skills/
│   ├── coding/SKILL.md
│   ├── debugging/SKILL.md
│   ├── python/SKILL.md
│   └── raspberry-pi/SKILL.md
├── config/
│   └── config.example.py    # Configuration template
├── data/
│   └── memory.json          # User memory store
├── tests/
│   ├── test_tool_registry.py
│   ├── test_filesystem_tools.py
│   ├── test_agent_loop.py
│   ├── test_skills.py
│   └── test_confirmation.py
├── docs/
│   └── architecture.md
├── install.sh
├── uninstall.sh
├── update.sh
└── requirements.txt
```

---

## License

MIT