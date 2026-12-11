#!/usr/bin/env bash
# ============================================================
# TelePort2PI — One-Line Installer
# Usage:
#   bash <(curl -fsSL https://raw.githubusercontent.com/a-sunny/teleport2pi/main/install.sh)
# ============================================================

set -e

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
# break out. Usage: set_config KEY "value" | set_config_bool KEY true
set_config() {
    local key="$1" value="$2"
    CONFIG_KEY="$key" CONFIG_VALUE="$value" CONFIG_FILE="$CONFIG_FILE" python3 -c '
import os, re
path, key, value = os.environ["CONFIG_FILE"], os.environ["CONFIG_KEY"], os.environ["CONFIG_VALUE"]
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
}

set_config_bool() {
    local key="$1" value="$2"
    CONFIG_KEY="$key" CONFIG_VALUE="$value" CONFIG_FILE="$CONFIG_FILE" python3 -c '
import os, re
path, key = os.environ["CONFIG_FILE"], os.environ["CONFIG_KEY"]
value = os.environ["CONFIG_VALUE"].lower() == "true"
with open(path) as f:
    content = f.read()
pattern = rf"(?m)^{re.escape(key)}\s*=.*$"
replacement = f"{key} = {value}"
if re.search(pattern, content):
    content = re.sub(pattern, replacement, content, count=1)
else:
    content += f"\n{replacement}\n"
with open(path, "w") as f:
    f.write(content)
'
    success "$key = $value"
}

set_config_int() {
    local key="$1" value="$2"
    CONFIG_KEY="$key" CONFIG_VALUE="$value" CONFIG_FILE="$CONFIG_FILE" python3 -c '
import os, re
path, key = os.environ["CONFIG_FILE"], os.environ["CONFIG_KEY"]
value = int(os.environ["CONFIG_VALUE"])
with open(path) as f:
    content = f.read()
pattern = rf"(?m)^{re.escape(key)}\s*=.*$"
replacement = f"{key} = {value}"
if re.search(pattern, content):
    content = re.sub(pattern, replacement, content, count=1)
else:
    content += f"\n{replacement}\n"
with open(path, "w") as f:
    f.write(content)
'
    success "$key = $value"
}

# Ask a yes/no question. $1=prompt, $2=default (Y or N). Echoes true/false.
ask_yn() {
    local prompt="$1" default="${2:-Y}" answer=""
    while true; do
        if [ "$default" = "Y" ]; then
            read -p "  $prompt [Y/n]: " answer
            answer=${answer:-Y}
        else
            read -p "  $prompt [y/N]: " answer
            answer=${answer:-N}
        fi
        case "$answer" in
            [Yy]*) echo "true"; return 0 ;;
            [Nn]*) echo "false"; return 0 ;;
            *) warn "Please answer Y or N." ;;
        esac
    done
}

# Ask for a value with a default. $1=prompt, $2=default. Echoes the answer.
ask_value() {
    local prompt="$1" default="$2" answer=""
    read -p "  $prompt [$default]: " answer
    echo "${answer:-$default}"
}

# ── Step 1: System check ──────────────────────────────────────
header "Step 1/6 — Checking system requirements"

command -v python3 >/dev/null 2>&1 || error "Python 3 not found. Run: sudo apt install python3"
command -v pip3    >/dev/null 2>&1 || error "pip3 not found. Run: sudo apt install python3-pip"
command -v git     >/dev/null 2>&1 || error "git not found. Run: sudo apt install git"

PY_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
info "Python version: $PY_VERSION"

if ! python3 -m venv --help >/dev/null 2>&1; then
    warn "python3-venv not found. Installing..."
    sudo apt-get install -y python3-venv || error "Failed to install python3-venv"
fi

success "System requirements met"

# ── Step 2: Clone or update repo ──────────────────────────────
header "Step 2/6 — Downloading TelePort2PI"

if [ -d "$INSTALL_DIR/.git" ]; then
    warn "Existing installation found — updating..."

    # Preserve memory data across updates
    MEMORY_FILE="$INSTALL_DIR/data/memory.json"
    MEMORY_BACKUP="/tmp/teleport2pi_memory_backup.json"
    if [ -f "$MEMORY_FILE" ]; then
        cp "$MEMORY_FILE" "$MEMORY_BACKUP"
        info "Memory backed up before update"
    fi

    git -C "$INSTALL_DIR" pull || error "Git pull failed"

    # Restore memory after pull
    if [ -f "$MEMORY_BACKUP" ]; then
        mkdir -p "$INSTALL_DIR/data"
        cp "$MEMORY_BACKUP" "$MEMORY_FILE"
        rm -f "$MEMORY_BACKUP"
        success "Memory restored after update"
    fi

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
pip install --upgrade pip --quiet
success "pip upgraded"

# ── Step 4: Install dependencies ──────────────────────────────
header "Step 4/6 — Installing dependencies"

pip install -r requirements.txt --quiet || error "Failed to install requirements"
success "All dependencies installed"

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
c = re.sub(r"TELEGRAM_BOT_TOKEN\s*=\s*\".*?\"", "TELEGRAM_BOT_TOKEN = " + repr(token), c)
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
c = re.sub(r"ALLOWED_USER_IDS\s*=\s*\[.*?\]", f"ALLOWED_USER_IDS = [{user_id}]", c)
with open(path, "w") as f:
    f.write(c)
'
success "User ID saved"

# ── Agent mode & defaults ─────────────────────────────────────
echo ""
echo -e "${BOLD}Agent mode & defaults:${RESET}"
echo ""

AGENT_ENABLED_VAL=$(ask_yn "Enable agent mode (tool calling)?" Y)
set_config_bool AGENT_ENABLED "$AGENT_ENABLED_VAL"

if [ "$AGENT_ENABLED_VAL" = "true" ]; then
    echo ""
    info "Agent options (press Enter to keep the recommended default):"
    echo ""

    # Workspace: empty = project root, the common case
    read -p "  Workspace directory for file tools (empty = $INSTALL_DIR): " WORKSPACE_VAL
    set_config WORKSPACE_DIR "${WORKSPACE_VAL:-}"

    CONTEXT_VAL=$(ask_value "Ollama context size in tokens" "131072")
    set_config_int OLLAMA_CONTEXT_SIZE "$CONTEXT_VAL"

    TIMEOUT_VAL=$(ask_value "Ollama request timeout in seconds" "600")
    set_config_int OLLAMA_REQUEST_TIMEOUT_SECONDS "$TIMEOUT_VAL"

    ITER_VAL=$(ask_value "Max tool iterations per request" "10")
    set_config_int MAX_TOOL_ITERATIONS "$ITER_VAL"

    RATE_VAL=$(ask_value "Rate limit (messages per minute)" "10")
    set_config_int RATE_LIMIT_PER_MINUTE "$RATE_VAL"

    HISTORY_VAL=$(ask_value "Conversation history turns to keep" "10")
    set_config_int MAX_HISTORY_TURNS "$HISTORY_VAL"

    CONFIRM_VAL=$(ask_value "Confirmation timeout in seconds" "120")
    set_config_int CONFIRMATION_TIMEOUT_SECONDS "$CONFIRM_VAL"

    WEB_ENABLED_VAL=$(ask_yn "Enable web search & URL fetch tools?" N)
    set_config_bool WEB_SEARCH_ENABLED "$WEB_ENABLED_VAL"

    GIT_ENABLED_VAL=$(ask_yn "Enable git tools (status/diff/log/commit)?" Y)
    set_config_bool GIT_TOOLS_ENABLED "$GIT_ENABLED_VAL"

    echo ""
    warn "Shell and Python execution tools are HIGH RISK (arbitrary code execution)."
    warn "They stay disabled by default — enable later in config/config.py if needed:"
    warn "  SHELL_TOOL_ENABLED / PYTHON_TOOL_ENABLED"
fi
fi  # end: fresh-install configuration prompts

# ── Step 6: Ollama & Model ──────────────────────────────────── (fresh installs only)
if [ "$CONFIGURED" -eq 0 ]; then
header "Step 6/6 — Ollama & Model Setup"

if command -v ollama >/dev/null 2>&1; then
    success "Ollama is already installed"

    PULLED_MODELS=$(ollama list 2>/dev/null | tail -n +2 | awk '{print $1}' | grep -v '^$' || true)

    if [ -n "$PULLED_MODELS" ]; then
        echo ""
        echo -e "  ${BOLD}Models already on your system:${RESET}"
        i=1
        declare -a MODEL_ARRAY
        while IFS= read -r m; do
            echo "    [$i] $m"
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
            read -p "  Enter model name (e.g. qwen2.5:1.5b): " MODEL
            MODEL=${MODEL:-qwen2.5:1.5b}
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
        read -p "  Enter a model to pull [qwen2.5:1.5b]: " MODEL
        MODEL=${MODEL:-qwen2.5:1.5b}
        info "Pulling '$MODEL'... this may take a while."
        ollama pull "$MODEL" || warn "Pull failed — run: ollama pull $MODEL"
    fi

else
    warn "Ollama is not installed."
    read -p "  Install Ollama now? [Y/n]: " INSTALL_OLLAMA
    INSTALL_OLLAMA=${INSTALL_OLLAMA:-Y}
    if [[ "$INSTALL_OLLAMA" =~ ^[Yy]$ ]]; then
        curl -fsSL https://ollama.com/install.sh | sh
        success "Ollama installed"
        read -p "  Enter a model to pull [qwen2.5:1.5b]: " MODEL
        MODEL=${MODEL:-qwen2.5:1.5b}
        info "Pulling '$MODEL'... this may take a while."
        ollama pull "$MODEL" || warn "Pull failed — run: ollama pull $MODEL"
    else
        MODEL="qwen2.5:1.5b"
        warn "Skipping Ollama. Make sure it's running before starting TelePort2PI."
    fi
fi

# Save chosen model to config using Python (safe for colons in names like qwen2.5:1.5b)
MODEL="$MODEL" CONFIG_FILE="$CONFIG_FILE" python3 -c '
import os, re
path = os.environ["CONFIG_FILE"]
model = os.environ["MODEL"]
with open(path) as f:
    c = f.read()
c = re.sub(r"DEFAULT_MODEL\s*=\s*\".*?\"", "DEFAULT_MODEL = " + repr(model), c)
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
    sudo tee "$SERVICE_FILE" > /dev/null << SERVICE
[Unit]
Description=TelePort2PI Telegram AI Bot
After=network.target

[Service]
User=$USER
WorkingDirectory=$INSTALL_DIR
ExecStart=$VENV_DIR/bin/python bot/bot.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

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