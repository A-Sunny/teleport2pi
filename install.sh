#!/usr/bin/env bash
# ============================================================
# TelePort2PI — One-Line Installer
# Usage:
#   bash <(curl -fsSL https://raw.githubusercontent.com/a-sunny/teleport2pi/main/install.sh)
# ============================================================

set -euo pipefail

# ── Colors ───────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

# ── Helpers ──────────────────────────────────────────────────
info()    { echo -e "${CYAN}[•]${RESET} $1"; }
success() { echo -e "${GREEN}[✓]${RESET} $1"; }
warn()    { echo -e "${YELLOW}[!]${RESET} $1"; }
error()   { echo -e "${RED}[✗]${RESET} $1"; exit 1; }
header()  { echo -e "\n${BOLD}${CYAN}$1${RESET}\n"; }

# ── Banner ───────────────────────────────────────────────────
echo -e "${BOLD}${CYAN}"
cat << 'EOF'

  _______   _      _____           _   ___  _____ _____ 
 |__   __| | |    |  __ \         | | |__ \|  __ \_   _|
    | | ___| | ___| |__) |__  _ __| |_   ) | |__) || |  
    | |/ _ \ |/ _ \  ___/ _ \| '__| __| / /|  ___/ | |  
    | |  __/ |  __/ |  | (_) | |  | |_ / /_| |    _| |_ 
    |_|\___|_|\___|_|   \___/|_|   \__|____|_|   |_____|
                                                        
                                                        

  Self-Hosted AI Gateway: Telegram → Raspberry Pi
EOF
echo -e "${RESET}"

# ── Paths ─────────────────────────────────────────────────────
INSTALL_DIR="$HOME/teleport2pi"
REPO_URL="https://github.com/a-sunny/teleport2pi.git"
VENV_DIR="$INSTALL_DIR/.venv"

# ── Config writer ─────────────────────────────────────────────
# Safely set `NAME = <value>` in config/config.py. Values are passed via
# the environment and rendered with repr(), never interpolated into the
# python -c string — so quotes/colons/backslashes in user input can't
# break out. All three helpers share ONE snippet (mode from
# CONFIG_MODE): str | bool | int. Usage:
#   set_config KEY "value" | set_config_bool KEY true | set_config_int KEY 42
_CONFIG_WRITER='import os, re
path, key = os.environ["CONFIG_FILE"], os.environ["CONFIG_KEY"]
mode = os.environ.get("CONFIG_MODE", "str")
if mode == "bool":
    value = os.environ["CONFIG_VALUE"].lower() == "true"
elif mode == "int":
    value = int(os.environ["CONFIG_VALUE"])
else:
    value = os.environ["CONFIG_VALUE"]
with open(path) as f:
    content = f.read()
pattern = rf"(?m)^{re.escape(key)}\s*=.*$"
replacement = f"{key} = {value!r}"
if re.search(pattern, content):
    content = re.sub(pattern, replacement, content, count=1)
else:
    content += f"\n{replacement}\n"
with open(path, "w") as f:
    f.write(content)
'

set_config() {
    local key="$1" value="$2"
    CONFIG_KEY="$key" CONFIG_VALUE="$value" CONFIG_MODE=str CONFIG_FILE="$CONFIG_FILE" \
        python3 -c "$_CONFIG_WRITER"
}

set_config_bool() {
    local key="$1" value="$2"
    CONFIG_KEY="$key" CONFIG_VALUE="$value" CONFIG_MODE=bool CONFIG_FILE="$CONFIG_FILE" \
        python3 -c "$_CONFIG_WRITER"
    success "$key = $value"
}

set_config_int() {
    local key="$1" value="$2"
    CONFIG_KEY="$key" CONFIG_VALUE="$value" CONFIG_MODE=int CONFIG_FILE="$CONFIG_FILE" \
        python3 -c "$_CONFIG_WRITER"
    success "$key = $value"
}

# Ask a yes/no question. $1=prompt, $2=default (Y or N). Echoes true/false
# on stdout — so ALL diagnostics must go to stderr, or they corrupt the
# captured value when used as VAR=$(ask_yn ...).
ask_yn() {
    local prompt="$1" default="${2:-Y}" answer=""
    while true; do
        if [ "$default" = "Y" ]; then
            read -p "  $prompt [Y/n]: " answer < /dev/tty
            answer=${answer:-Y}
        else
            read -p "  $prompt [y/N]: " answer < /dev/tty
            answer=${answer:-N}
        fi
        case "$answer" in
            [Yy]*) echo "true"; return 0 ;;
            [Nn]*) echo "false"; return 0 ;;
            *) echo -e "${YELLOW}[!]${RESET} Please answer Y or N." >&2 ;;
        esac
    done
}

# ── Step 1: System check ──────────────────────────────────────
header "Step 1/6 — Checking system requirements"

command -v python3 >/dev/null 2>&1 || error "Python 3 not found. Run: sudo apt install python3"
command -v pip3    >/dev/null 2>&1 || error "pip3 not found. Run: sudo apt install python3-pip"
command -v git     >/dev/null 2>&1 || error "git not found. Run: sudo apt install git"

PY_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
info "Python version: $PY_VERSION"
# Fail fast on EOL/unsupported interpreters instead of half-installing.
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
    || error "Python >= 3.11 is required (found $PY_VERSION). Install a newer Python and re-run."

if ! python3 -m venv --help >/dev/null 2>&1; then
    warn "python3-venv not found. Installing..."
    sudo apt-get install -y python3-venv || error "Failed to install python3-venv"
fi

success "System requirements met"

# ── Step 2: Clone or update repo ──────────────────────────────
header "Step 2/6 — Downloading TelePort2PI"

if [ -d "$INSTALL_DIR/.git" ]; then
    warn "Existing installation found — updating..."

    # A dirty tree makes `git pull` abort mid-upgrade (or tangle with
    # local edits). Refuse early with a clear message instead.
    if ! git -C "$INSTALL_DIR" diff --quiet || ! git -C "$INSTALL_DIR" diff --cached --quiet; then
        error "Local uncommitted changes in $INSTALL_DIR — commit or stash them, then re-run the installer."
    fi

    # Preserve ALL bot data across updates (memory store + session
    # state). These files carry the user's memories/sessions, so keep
    # the backup in a private temp dir — never a predictable /tmp path.
    DATA_BACKUP="$(mktemp -d)"
    chmod 700 "$DATA_BACKUP"
    # Clean the temp backup up on ANY exit path (incl. Ctrl-C / errors)
    # so a failed pull can't strand user data in /tmp.
    trap 'rm -rf "${DATA_BACKUP:-}"' EXIT
    for f in memory.db memory.db-wal memory.db-shm memory.json \
             memory.json.migrated bot_state.json bot_state.pkl; do
        if [ -f "$INSTALL_DIR/data/$f" ]; then
            cp "$INSTALL_DIR/data/$f" "$DATA_BACKUP/"
        fi
    done
    info "Bot data backed up before update"

    git -C "$INSTALL_DIR" pull || error "Git pull failed"

    # Restore bot data after pull
    mkdir -p "$INSTALL_DIR/data"
    for f in memory.db memory.db-wal memory.db-shm memory.json \
             memory.json.migrated bot_state.json bot_state.pkl; do
        if [ -f "$DATA_BACKUP/$f" ]; then
            cp "$DATA_BACKUP/$f" "$INSTALL_DIR/data/$f"
        fi
    done
    rm -rf "$DATA_BACKUP"
    trap - EXIT
    success "Bot data restored after update"

    success "Updated to latest version"
else
    git clone "$REPO_URL" "$INSTALL_DIR" || error "Git clone failed. Check your internet connection."
    success "Downloaded to $INSTALL_DIR"
fi

cd "$INSTALL_DIR"

# ── Step 3: Virtual environment ───────────────────────────────
header "Step 3/6 — Setting up Python virtual environment"

if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv "$VENV_DIR"
    success "Virtual environment created"
else
    success "Virtual environment already exists — skipping"
fi

source "$VENV_DIR/bin/activate"
# Pinned pip upgrade (never float on "latest" inside an installer):
# the lockfile hashes below assume this pip's resolver behavior.
pip install --quiet "pip==25.3" || error "Failed to pin pip"
success "pip pinned (25.3)"

# ── Step 4: Install dependencies ──────────────────────────────
header "Step 4/6 — Installing dependencies"

# Install from the hash-pinned lockfile when present so every install
# gets bit-identical, tamper-evident packages; fall back to the loose
# constraints only if the lockfile is missing (older checkout).
if [ -f "$INSTALL_DIR/requirements.lock" ]; then
    pip install --require-hashes -r requirements.lock --quiet \
        || error "Failed to install requirements.lock (see pip output above)"
    success "All dependencies installed (hash-verified from requirements.lock)"
else
    warn "requirements.lock not found — installing requirements.txt (unpinned)"
    pip install -r requirements.txt --quiet || error "Failed to install requirements"
    success "All dependencies installed"
fi

# ── Step 5: Configuration ─────────────────────────────────────
header "Step 5/6 — Configuration"

CONFIG_FILE="$INSTALL_DIR/config/config.py"

# Preserve an existing config across re-runs/updates (like update.sh does).
# Only seed from the example template on a truly fresh install.
if [ -f "$CONFIG_FILE" ]; then
    success "Existing config/config.py preserved — skipping configuration prompts"
    CONFIGURED=1
else
    cp "$INSTALL_DIR/config/config.example.py" "$CONFIG_FILE"
    success "Created config/config.py from template"
    CONFIGURED=0
fi

if [ "$CONFIGURED" -eq 0 ]; then
echo ""
echo -e "${BOLD}Let's configure TelePort2PI:${RESET}"
echo ""

# ── Bot Token ─────────────────────────────────────────────────
while true; do
    read -p "  Telegram Bot Token (from @BotFather): " BOT_TOKEN
    if [ -n "$BOT_TOKEN" ]; then break; fi
    warn "Bot token is required. Get it from @BotFather on Telegram."
done

BOT_TOKEN="$BOT_TOKEN" CONFIG_FILE="$CONFIG_FILE" python3 -c '
import os, re
path = os.environ["CONFIG_FILE"]
token = os.environ["BOT_TOKEN"]
with open(path) as f:
    c = f.read()
c, n = re.subn(r"(?m)^TELEGRAM_BOT_TOKEN\s*=.*$", "TELEGRAM_BOT_TOKEN = " + repr(token), c, count=1)
assert n, "TELEGRAM_BOT_TOKEN not found in config"
with open(path, "w") as f:
    f.write(c)
'
success "Bot token saved"

# ── User ID ───────────────────────────────────────────────────
while true; do
    read -p "  Your Telegram User ID (from @userinfobot): " USER_ID
    if [[ "$USER_ID" =~ ^[0-9]+$ ]]; then break; fi
    warn "User ID must be a number. Message @userinfobot on Telegram to find yours."
done

USER_ID="$USER_ID" CONFIG_FILE="$CONFIG_FILE" python3 -c '
import os, re
path = os.environ["CONFIG_FILE"]
user_id = int(os.environ["USER_ID"])
with open(path) as f:
    c = f.read()
c, n = re.subn(r"(?m)^ALLOWED_USER_IDS\s*=.*$", f"ALLOWED_USER_IDS = [{user_id}]", c, count=1)
assert n, "ALLOWED_USER_IDS not found in config"
with open(path, "w") as f:
    f.write(c)
'
success "User ID saved"

# ── Agent mode & tools ────────────────────────────────────────
echo ""
echo -e "${BOLD}Agent mode & tools:${RESET}"
echo ""

AGENT_ENABLED_VAL=$(ask_yn "Enable agent mode (tool calling)?" Y)
set_config_bool AGENT_ENABLED "$AGENT_ENABLED_VAL"

if [ "$AGENT_ENABLED_VAL" = "true" ]; then
    # ── High-risk tools (explicit opt-in, default off) ──────────
    echo ""
    warn "SHELL TOOL — HIGH RISK: lets the model run arbitrary shell commands"
    warn "in the workspace (still asks you to confirm each one). Keep off unless"
    warn "you understand the implications."
    SHELL_ENABLED_VAL=$(ask_yn "Enable shell tool?" N)
    set_config_bool SHELL_TOOL_ENABLED "$SHELL_ENABLED_VAL"

    echo ""
    warn "PYTHON TOOL — HIGH RISK: lets the model execute arbitrary Python code."
    PYTHON_ENABLED_VAL=$(ask_yn "Enable python execution tool?" N)
    set_config_bool PYTHON_TOOL_ENABLED "$PYTHON_ENABLED_VAL"

    GIT_ENABLED_VAL=$(ask_yn "Enable git tools (status/diff/log/commit)?" Y)
    set_config_bool GIT_TOOLS_ENABLED "$GIT_ENABLED_VAL"

    WEB_ENABLED_VAL=$(ask_yn "Enable web search & URL fetch tools?" Y)
    set_config_bool WEB_SEARCH_ENABLED "$WEB_ENABLED_VAL"

    # Workspace (write sandbox): agent may read anywhere, writes only here
    WORKSPACE_DIR="$HOME/Documents/Teleport2PI"
    mkdir -p "$WORKSPACE_DIR"
    set_config WORKSPACE_DIR "$WORKSPACE_DIR"
    success "Write workspace: $WORKSPACE_DIR (agent reads anywhere except credential files; writes only here)"
fi
fi  # end: fresh-install configuration prompts

# ── Step 6: Ollama & Model ──────────────────────────────────── (fresh installs only)
if [ "$CONFIGURED" -eq 0 ]; then
header "Step 6/6 — Ollama & Model Setup"

# ── Detect RAM → recommended model + context size ─────────────
RAM_GB=0
if [ -r /proc/meminfo ]; then
    RAM_KB=$(awk '/MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)
    RAM_GB=$(( RAM_KB / 1024 / 1024 ))
elif command -v sysctl >/dev/null 2>&1; then
    RAM_BYTES=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
    RAM_GB=$(( RAM_BYTES / 1024 / 1024 / 1024 ))
fi

# Recommended: MiniCPM5. 8GB boards get the higher-quality q8_0 quant
# (1.2GB, 128K context); smaller boards get :latest (688MB) with 32K context.
if [ "$RAM_GB" -ge 7 ]; then
    RECOMMENDED_MODEL="openbmb/minicpm5:q8_0"
    RECOMMENDED_CONTEXT=131072
else
    RECOMMENDED_MODEL="openbmb/minicpm5:latest"
    RECOMMENDED_CONTEXT=32768
fi
info "Detected RAM: ~${RAM_GB} GB → recommended model: $RECOMMENDED_MODEL (context ${RECOMMENDED_CONTEXT})"

# Apply the RAM-based context size without asking (131k on 8GB Pi, 32k otherwise)
set_config_int OLLAMA_CONTEXT_SIZE "$RECOMMENDED_CONTEXT"

if command -v ollama >/dev/null 2>&1; then
    success "Ollama is already installed"

    PULLED_MODELS=$(ollama list 2>/dev/null | tail -n +2 | awk '{print $1}' | grep -v '^$' || true)

    if [ -n "$PULLED_MODELS" ]; then
        echo ""
        echo -e "  ${BOLD}Models already on your system:${RESET}"
        info "Recommended for this device: $RECOMMENDED_MODEL"
        i=1
        declare -a MODEL_ARRAY
        while IFS= read -r m; do
            if [ "$m" = "$RECOMMENDED_MODEL" ]; then
                echo "    [$i] $m  ← recommended"
            else
                echo "    [$i] $m"
            fi
            MODEL_ARRAY+=("$m")
            ((i++))
        done <<< "$PULLED_MODELS"
        echo "    [$i] Enter a different model name"
        echo ""

        read -p "  Pick a model number [1]: " MODEL_CHOICE
        MODEL_CHOICE=${MODEL_CHOICE:-1}

        if [[ "$MODEL_CHOICE" =~ ^[0-9]+$ ]] && [ "$MODEL_CHOICE" -le "${#MODEL_ARRAY[@]}" ]; then
            MODEL="${MODEL_ARRAY[$((MODEL_CHOICE-1))]}"
            success "Using existing model: $MODEL"
        else
            read -p "  Enter model name (recommended: $RECOMMENDED_MODEL): " MODEL
            MODEL=${MODEL:-$RECOMMENDED_MODEL}
            if ! ollama list 2>/dev/null | grep -q "$MODEL"; then
                warn "Model '$MODEL' not found locally."
                read -p "  Pull it now? [Y/n]: " PULL
                PULL=${PULL:-Y}
                if [[ "$PULL" =~ ^[Yy]$ ]]; then
                    ollama pull "$MODEL" || warn "Pull failed — run: ollama pull $MODEL"
                fi
            fi
        fi
    else
        warn "Ollama is installed but no models are pulled yet."
        read -p "  Enter a model to pull [recommended: $RECOMMENDED_MODEL]: " MODEL
        MODEL=${MODEL:-$RECOMMENDED_MODEL}
        info "Pulling '$MODEL'... this may take a while."
        ollama pull "$MODEL" || warn "Pull failed — run: ollama pull $MODEL"
    fi

else
    warn "Ollama is not installed."
    read -p "  Install Ollama now? [Y/n]: " INSTALL_OLLAMA
    INSTALL_OLLAMA=${INSTALL_OLLAMA:-Y}
    if [[ "$INSTALL_OLLAMA" =~ ^[Yy]$ ]]; then
        # Download-then-run (never `curl | sh`): the script lands in a
        # private temp file first, so a truncated/redirected download
        # can't execute half-fetched or tampered code sight-unseen.
        OLLAMA_INSTALLER="$(mktemp)"
        curl -fsSL https://ollama.com/install.sh -o "$OLLAMA_INSTALLER" \
            || error "Failed to download the Ollama installer"
        [ -s "$OLLAMA_INSTALLER" ] || error "Ollama installer download was empty — refusing to run it"
        info "Downloaded Ollama installer to $OLLAMA_INSTALLER — running it now"
        sh "$OLLAMA_INSTALLER"
        rm -f "$OLLAMA_INSTALLER"
        success "Ollama installed"
        read -p "  Enter a model to pull [recommended: $RECOMMENDED_MODEL]: " MODEL
        MODEL=${MODEL:-$RECOMMENDED_MODEL}
        info "Pulling '$MODEL'... this may take a while."
        ollama pull "$MODEL" || warn "Pull failed — run: ollama pull $MODEL"
    else
        MODEL="$RECOMMENDED_MODEL"
        warn "Skipping Ollama. Make sure it's running before starting TelePort2PI."
    fi
fi

# Best-effort: the memory system embeds with nomic-embed-text. Pull it
# now so semantic memory works out of the box; if Ollama isn't running
# yet, warn (with the exact command) instead of failing the install.
if command -v ollama >/dev/null 2>&1; then
    if ollama list 2>/dev/null | grep -q '^nomic-embed-text'; then
        success "Embedding model nomic-embed-text already pulled"
    elif ollama pull nomic-embed-text >/dev/null 2>&1; then
        success "Embedding model pulled: nomic-embed-text (used for long-term memory)"
    else
        warn "Could not pull nomic-embed-text now — memory will use recency fallback until you run:"
        warn "  ollama pull nomic-embed-text"
    fi
fi

# Save chosen model to config using Python (safe for colons in names like qwen2.5:1.5b)
MODEL="$MODEL" CONFIG_FILE="$CONFIG_FILE" python3 -c '
import os, re
path = os.environ["CONFIG_FILE"]
model = os.environ["MODEL"]
with open(path) as f:
    c = f.read()
c, n = re.subn(r"(?m)^DEFAULT_MODEL\s*=.*$", "DEFAULT_MODEL = " + repr(model), c, count=1)
assert n, "DEFAULT_MODEL not found in config"
with open(path, "w") as f:
    f.write(c)
'
success "Default model set to: $MODEL"
fi  # end: fresh-install Ollama & model setup

# ── Create logs dir, skills dir, and launcher script ─────────────
mkdir -p "$INSTALL_DIR/logs"
mkdir -p "$INSTALL_DIR/skills"

cat > "$INSTALL_DIR/start.sh" << LAUNCHER
#!/usr/bin/env bash
cd "$INSTALL_DIR"
source "$VENV_DIR/bin/activate"
python bot/bot.py
LAUNCHER
chmod +x "$INSTALL_DIR/start.sh"
success "Created start.sh launcher"

# ── Systemd service (auto-start on boot) ──────────────────────
echo ""
read -p "  Auto-start TelePort2PI on boot? (recommended) [Y/n]: " INSTALL_SERVICE
INSTALL_SERVICE=${INSTALL_SERVICE:-Y}

if [[ "$INSTALL_SERVICE" =~ ^[Yy]$ ]]; then
    SERVICE_FILE="/etc/systemd/system/teleport2pi.service"
    # The service user is whoever invoked us — use SUDO_USER when run
    # via sudo, since $USER becomes "root" in that case.
    SERVICE_USER="${SUDO_USER:-$USER}"
    # ProtectSystem=strict makes the whole FS read-only except
    # ReadWritePaths — the agent write workspace MUST be listed or
    # every write_file/edit_file fails under the service. Resolve it
    # the same way bot.py does (config WORKSPACE_DIR, else default).
    SERVICE_WORKSPACE_DIR="$(python3 -c '
import os, re
cfg = os.path.join(os.path.expanduser("~"), "teleport2pi", "config", "config.py")
ws = ""
if os.path.exists(cfg):
    m = re.search(r"(?m)^WORKSPACE_DIR\s*=\s*[\"\x27](.*?)[\"\x27]", open(cfg).read())
    if m:
        ws = m.group(1)
print(os.path.expanduser(ws) if ws else os.path.join(os.path.expanduser("~"), "Documents", "Teleport2PI"))
')"
    mkdir -p "$SERVICE_WORKSPACE_DIR"
    sudo tee "$SERVICE_FILE" > /dev/null << SERVICE
[Unit]
Description=TelePort2PI Telegram AI Bot
After=network.target

[Service]
User=$SERVICE_USER
WorkingDirectory=$INSTALL_DIR
ExecStart=$VENV_DIR/bin/python bot/bot.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1
# Least-privilege hardening: the bot needs network + its own dirs only.
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=$INSTALL_DIR $SERVICE_WORKSPACE_DIR

[Install]
WantedBy=multi-user.target
SERVICE

    sudo systemctl daemon-reload
    sudo systemctl enable teleport2pi
    sudo systemctl start teleport2pi
    success "Service installed, enabled, and started!"
    info "Useful commands:"
    info "  sudo systemctl stop teleport2pi"
    info "  sudo systemctl restart teleport2pi"
    info "  sudo systemctl status teleport2pi"
    info "  sudo journalctl -u teleport2pi -f"
else
    warn "Auto-start skipped. Start manually with: bash $INSTALL_DIR/start.sh"
fi

# ── Done ──────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo -e "${GREEN}  TelePort2PI is ready!${RESET}"
echo -e "${BOLD}${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo ""
echo -e "  ${BOLD}Start manually:${RESET}    bash $INSTALL_DIR/start.sh"
if [[ "$INSTALL_SERVICE" =~ ^[Yy]$ ]]; then
echo -e "  ${BOLD}Service control:${RESET}   sudo systemctl start|stop|restart teleport2pi"
echo -e "  ${BOLD}View logs:${RESET}         sudo journalctl -u teleport2pi -f"
fi
echo -e "  ${BOLD}Edit config:${RESET}       nano $INSTALL_DIR/config/config.py"
echo ""
echo -e "  ${CYAN}Open Telegram and send /start to your bot!${RESET}"
echo ""