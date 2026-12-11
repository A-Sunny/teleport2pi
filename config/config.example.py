# ============================================================
# TelePort2PI — Configuration File
# Copy this to config.py and fill in your values.
# NEVER commit config.py to version control.
# ============================================================

# ----------------------------------------------------------
# Telegram Bot Configuration
# Get your token from @BotFather on Telegram
# ----------------------------------------------------------
TELEGRAM_BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN_HERE"

# Allowed Telegram user IDs (whitelist for security)
# Find your user ID by messaging @userinfobot on Telegram
# Example: ALLOWED_USER_IDS = [123456789, 987654321]
ALLOWED_USER_IDS = []

# ----------------------------------------------------------
# Ollama Configuration
# ----------------------------------------------------------
OLLAMA_BASE_URL = "http://localhost:11434"

# Default model to use on startup
# Must be a model you have pulled via: ollama pull <model>
DEFAULT_MODEL = "openbmb/minicpm5:latest"

# Context window size (tokens).
# Raspberry Pi 5 8GB:  use 131072  (128k — MiniCPM5 full context)
# Raspberry Pi 5 4GB:  use 65536   (64k — safer with lower VRAM)
# Adjust down if you see out-of-memory errors.
OLLAMA_CONTEXT_SIZE = 131072

# How long to wait for Ollama to respond (in seconds).
# Set high — deep reasoning and long tool call chains need time.
# The agent will never be killed mid-task due to a timeout.
OLLAMA_REQUEST_TIMEOUT_SECONDS = 600

# Available models users can switch between
AVAILABLE_MODELS = [
    "openbmb/minicpm5:latest",
    "qwen2.5:7b",
    "qwen2.5:1.5b",
    "llama3.1:8b",
    "mistral",
    "phi3",
    "deepseek-r1",
]

# ----------------------------------------------------------
# Rate Limiting
# ----------------------------------------------------------
# Max number of requests per user per minute
RATE_LIMIT_PER_MINUTE = 10

# ----------------------------------------------------------
# Session Management
# ----------------------------------------------------------
# Max conversation history turns to keep per user (pairs of user+assistant)
MAX_HISTORY_TURNS = 10

# Session timeout in seconds (0 = never expire)
SESSION_TIMEOUT_SECONDS = 3600  # 1 hour

# ----------------------------------------------------------
# Logging
# ----------------------------------------------------------
LOG_LEVEL = "INFO"  # DEBUG | INFO | WARNING | ERROR
LOG_FILE = "logs/teleport2pi.log"

# ----------------------------------------------------------
# Optional: System Prompt
# Sets the AI's persona/behavior for all users
# ----------------------------------------------------------
SYSTEM_PROMPT = (
    "You are a helpful, concise AI assistant running locally on a Raspberry Pi. "
    "Answer clearly and directly. If you don't know something, say so."
)

# ----------------------------------------------------------
# Agent / Tool System
# Set AGENT_ENABLED = True to unlock tool calling and the skill system.
# If False, the bot behaves exactly as before (no tools, no agent loop).
# ----------------------------------------------------------
AGENT_ENABLED = True

# Maximum number of tool calls per single user request.
# Prevents infinite loops. Conservative default: 10.
MAX_TOOL_ITERATIONS = 10

# Write workspace for filesystem tools.
# The agent can READ anywhere on the host, but writes/edits are confined
# to this directory. Leave empty to default to ~/Documents/Teleport2PI
# (created automatically on startup).
# Example: WORKSPACE_DIR = "/home/user/myproject"
WORKSPACE_DIR = ""

# Maximum seconds a single tool call may run before timing out.
TOOL_TIMEOUT = 30

# Maximum characters returned by any single tool (file reads, shell output, etc.)
MAX_TOOL_OUTPUT = 20000

# Seconds before a confirmation request expires (user must click Allow/Deny).
CONFIRMATION_TIMEOUT_SECONDS = 120

# ----------------------------------------------------------
# Tool Switches
# ----------------------------------------------------------

# Shell tool (run_command): HIGH RISK — disabled by default.
# Allows the model to run arbitrary shell commands in the workspace.
# Enable only if you understand the security implications.
SHELL_TOOL_ENABLED = False

# Python execution tool: HIGH RISK — disabled by default.
# Executes Python code in a subprocess. Isolated but still powerful.
PYTHON_TOOL_ENABLED = False

# Git tools (git_status, git_diff, git_log, git_commit): safe by default.
# Only available if the workspace is a git repository.
GIT_TOOLS_ENABLED = True

# Web search and URL fetch tools (ddgs metasearch, no API key required).
# Enabled by default; fetched URLs are restricted to public IPs (SSRF protection).
WEB_SEARCH_ENABLED = True

# ----------------------------------------------------------
# Skills
# ----------------------------------------------------------
# Directory containing skill subdirectories (each with a SKILL.md file).
# Relative paths are resolved from the project root.
# Example: SKILLS_DIR = "skills"
SKILLS_DIR = "skills"