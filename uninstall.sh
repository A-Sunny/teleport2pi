#!/usr/bin/env bash
# ============================================================
# TelePort2PI — Uninstaller
# Usage:
#   bash ~/teleport2pi/uninstall.sh
#   or:
#   bash <(curl -fsSL https://raw.githubusercontent.com/a-sunny/teleport2pi/main/uninstall.sh)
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
echo -e "${BOLD}${RED}"
cat << 'BANNER'

  _______   _      _____           _   ___  _____ _____ 
 |__   __| | |    |  __ \         | | |__ \|  __ \_   _|
    | | ___| | ___| |__) |__  _ __| |_   ) | |__) || |  
    | |/ _ \ |/ _ \  ___/ _ \| '__| __| / /|  ___/ | |  
    | |  __/ |  __/ |  | (_) | |  | |_ / /_| |    _| |_ 
    |_|\___|_|\___|_|   \___/|_|   \__|____|_|   |_____|

  Uninstaller
BANNER
echo -e "${RESET}"

INSTALL_DIR="$HOME/teleport2pi"
SERVICE_FILE="/etc/systemd/system/teleport2pi.service"

# Refuse to recursively delete anything that isn't a plausible,
# non-empty path under HOME (or an explicit system path). Guards
# against HOME being empty/unset turning `rm -rf "$HOME/x"` into
# `rm -rf "/x"`-style disasters. Usage: safe_rm_rf "$path" [sudo]
safe_rm_rf() {
    local target="$1" use_sudo="${2:-}"
    if [ -z "${target:-}" ] || [ "$target" = "/" ] || [ "$target" = "$HOME" ]; then
        warn "Refusing to remove suspicious path: '${target:-}'"
        return 1
    fi
    case "$target" in
        "$HOME"/*|/usr/share/ollama|/usr/local/bin/ollama) ;;
        *) warn "Refusing to remove path outside expected locations: $target"; return 1 ;;
    esac
    if [ "$use_sudo" = "sudo" ]; then
        sudo rm -rf "$target"
    else
        rm -rf "$target"
    fi
}

# ── Confirm ───────────────────────────────────────────────────
echo -e "${BOLD}${RED}WARNING: This will completely remove TelePort2PI.${RESET}"
echo -e "  Installation directory: ${BOLD}$INSTALL_DIR${RESET}"
echo ""
read -p "  Are you sure you want to uninstall? [y/N]: " CONFIRM
CONFIRM=${CONFIRM:-N}
if [[ ! "$CONFIRM" =~ ^[Yy]$ ]]; then
    echo ""
    info "Uninstall cancelled. Nothing was changed."
    exit 0
fi

echo ""

# ── Step 1: Stop and remove systemd service ───────────────────
header "Step 1/3 — Removing system service"

if [ -f "$SERVICE_FILE" ]; then
    info "Stopping teleport2pi service..."
    sudo systemctl stop teleport2pi 2>/dev/null || true

    info "Disabling teleport2pi service..."
    sudo systemctl disable teleport2pi 2>/dev/null || true

    info "Removing service file..."
    sudo rm -f "$SERVICE_FILE"

    sudo systemctl daemon-reload
    success "Service removed"
else
    info "No systemd service found — skipping"
fi

# ── Step 2: Remove installation directory ─────────────────────
header "Step 2/3 — Removing installation files"

KEEP_CONFIG=N
KEEP_MEMORY=N
CONFIG_BACKUP=""
MEMORY_BACKUP=""

if [ -d "$INSTALL_DIR" ]; then
    # Ask about config separately — user might want to keep their token/settings
    echo ""
    read -p "  Keep your config.py (bot token, user ID)? [Y/n]: " KEEP_CONFIG
    KEEP_CONFIG=${KEEP_CONFIG:-Y}

    if [[ "$KEEP_CONFIG" =~ ^[Yy]$ ]] && [ -f "$INSTALL_DIR/config/config.py" ]; then
        CONFIG_BACKUP="$HOME/teleport2pi_config_backup.py"
        cp "$INSTALL_DIR/config/config.py" "$CONFIG_BACKUP"
        # Contains the Telegram bot token — owner-only, like the real config.
        chmod 600 "$CONFIG_BACKUP"
        info "Config backed up to: $CONFIG_BACKUP"
    fi

    # Bot data (memories + sessions) lives in data/: memory.db (SQLite),
    # bot_state.json (persisted sessions; legacy bot_state.pkl ignored),
    # legacy memory.json.
    # Back up ALL of it — the old script only looked for memory.json and
    # would have silently destroyed the SQLite store.
    DATA_DIR="$INSTALL_DIR/data"
    HAVE_DATA=0
    for f in memory.db bot_state.json bot_state.pkl memory.json; do
        [ -f "$DATA_DIR/$f" ] && HAVE_DATA=1
    done
    if [ "$HAVE_DATA" -eq 1 ]; then
        echo ""
        # Ask before backing up; default is YES (Enter = back up).
        read -p "  Back up your bot data (memories + sessions) to ~/teleport2pi_data_backup before removing? [Y/n]: " KEEP_MEMORY
        KEEP_MEMORY=${KEEP_MEMORY:-Y}

        if [[ "$KEEP_MEMORY" =~ ^[Yy]$ ]]; then
            MEMORY_BACKUP="$HOME/teleport2pi_data_backup"
            mkdir -p "$MEMORY_BACKUP"
            chmod 700 "$MEMORY_BACKUP"
            for f in memory.db memory.db-wal memory.db-shm bot_state.json bot_state.pkl memory.json memory.json.migrated; do
                [ -f "$DATA_DIR/$f" ] && cp "$DATA_DIR/$f" "$MEMORY_BACKUP/"
            done
            info "Bot data backed up to: $MEMORY_BACKUP/"
        else
            warn "No backup taken — bot data will be PERMANENTLY deleted with the install dir."
        fi
    fi

    safe_rm_rf "$INSTALL_DIR"
    success "Removed $INSTALL_DIR"
else
    warn "Installation directory not found: $INSTALL_DIR"
fi

# ── Step 2b: Write workspace & update backups ─────────────────
# ~/Documents/Teleport2PI is created outside the install dir (agent
# write sandbox) — the old script never cleaned it up and stranded it.
WORKSPACE_DIR="$HOME/Documents/Teleport2PI"
if [ -d "$WORKSPACE_DIR" ]; then
    echo ""
    read -p "  Remove the agent workspace $WORKSPACE_DIR (files the agent wrote)? [y/N]: " REMOVE_WS
    REMOVE_WS=${REMOVE_WS:-N}
    if [[ "$REMOVE_WS" =~ ^[Yy]$ ]]; then
        safe_rm_rf "$WORKSPACE_DIR"
        success "Removed $WORKSPACE_DIR"
    else
        info "Workspace kept at $WORKSPACE_DIR"
    fi
fi

# update.sh leaves ~/teleport2pi_backup_<timestamp> dirs behind
for d in "$HOME"/teleport2pi_backup_*; do
    [ -d "$d" ] || continue
    echo ""
    read -p "  Remove old update backup $d? [y/N]: " REMOVE_BK
    REMOVE_BK=${REMOVE_BK:-N}
    if [[ "$REMOVE_BK" =~ ^[Yy]$ ]]; then
        safe_rm_rf "$d"
        success "Removed $d"
    else
        info "Kept $d"
    fi
done

# Stale temp backup from install.sh updates
rm -f /tmp/teleport2pi_memory_backup.json

# ── Step 3: Optional — remove Ollama ──────────────────────────
header "Step 3/3 — Ollama (optional)"

if command -v ollama >/dev/null 2>&1; then
    echo ""
    read -p "  Remove Ollama too? (this also deletes all your AI models) [y/N]: " REMOVE_OLLAMA
    REMOVE_OLLAMA=${REMOVE_OLLAMA:-N}

    if [[ "$REMOVE_OLLAMA" =~ ^[Yy]$ ]]; then
        info "Stopping Ollama service..."
        sudo systemctl stop ollama 2>/dev/null || true
        sudo systemctl disable ollama 2>/dev/null || true
        # User-level service (installed via `ollama serve` under
        # systemd --user in some setups) — stop/remove that too.
        systemctl --user stop ollama 2>/dev/null || true
        systemctl --user disable ollama 2>/dev/null || true
        rm -f "$HOME/.config/systemd/user/ollama.service" 2>/dev/null || true

        info "Removing Ollama binary..."
        sudo rm -f /usr/local/bin/ollama

        info "Removing Ollama models and data..."
        # Honor a custom OLLAMA_MODELS location if set. This is an
        # explicit, user-set path — delete it directly (guarded only
        # against empty/root, since it may live outside $HOME).
        if [ -n "${OLLAMA_MODELS:-}" ] && [ "$OLLAMA_MODELS" != "/" ]; then
            rm -rf "$OLLAMA_MODELS"
        fi
        safe_rm_rf "$HOME/.ollama"
        safe_rm_rf "/usr/share/ollama" sudo
        sudo rm -f /etc/systemd/system/ollama.service
        sudo systemctl daemon-reload

        success "Ollama removed"
    else
        info "Ollama kept — your models are safe"
    fi
else
    info "Ollama not found — skipping"
fi

# ── Done ──────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo -e "${GREEN}  TelePort2PI has been uninstalled.${RESET}"
echo -e "${BOLD}${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo ""
if [[ "$KEEP_CONFIG" =~ ^[Yy]$ ]] && [ -n "$CONFIG_BACKUP" ] && [ -f "$CONFIG_BACKUP" ]; then
echo -e "  ${BOLD}Config backup:${RESET}  $CONFIG_BACKUP"
fi
if [[ "$KEEP_MEMORY" =~ ^[Yy]$ ]] && [ -n "$MEMORY_BACKUP" ] && [ -d "$MEMORY_BACKUP" ]; then
echo -e "  ${BOLD}Bot data backup:${RESET}  $MEMORY_BACKUP/ (memory.db, bot_state.json)"
fi
echo -e "  ${CYAN}To reinstall anytime:${RESET}"
echo -e "  bash <(curl -fsSL https://raw.githubusercontent.com/a-sunny/teleport2pi/main/install.sh)"
echo ""