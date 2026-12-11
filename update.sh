#!/usr/bin/env bash

# TelePort2PI Updater Script
# Updates the app without removing user data (config.py, data/memory.json, etc.)
# Run as regular user: ./update.sh or bash update.sh
# Pulls the branch currently checked out in INSTALL_DIR (falls back to main).

set -euo pipefail

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Variables
INSTALL_DIR="$HOME/teleport2pi"
# PID suffix: a second-resolution timestamp collides on rapid reruns.
BACKUP_DIR="$HOME/teleport2pi_backup_$(date +%Y%m%d_%H%M%S)_$$"
LOG_FILE="$INSTALL_DIR/update.log"
SERVICE_NAME="teleport2pi"
DRY_RUN=false
PULLED=false            # did `git pull` actually run? (rollback gate)
PRE_UPDATE_COMMIT=""    # git HEAD before the pull (rollback target)

# Functions
# (log() is defined once, further below — after the install checks —
# so it can safely tee to LOG_FILE only when the install exists.)
error_exit() {
    echo -e "${RED}Error: $1${NC}"
    if [ -d "$INSTALL_DIR" ]; then
        echo "$(date '+%Y-%m-%d %H:%M:%S') - Error: $1" >> "$LOG_FILE" 2>/dev/null || true
    fi
    if [ -d "$BACKUP_DIR" ]; then
        echo -e "${YELLOW}Attempting rollback from backup...${NC}"
        rollback
    fi
    exit 1
}

rollback() {
    if [ ! -d "$BACKUP_DIR" ]; then
        return 0
    fi
    log "Rolling back from backup..."
    # Code first: if the pull happened, reset tracked files to the
    # pre-update commit so code/config/deps match again. Data-only
    # restore left half-updated code paired with old data — the most
    # likely failure mode. (Untracked files are left alone.)
    if [ "$PULLED" = "true" ] && [ -n "$PRE_UPDATE_COMMIT" ]; then
        if git -C "$INSTALL_DIR" reset --hard "$PRE_UPDATE_COMMIT" >/dev/null 2>&1; then
            log "Code reset to pre-update commit ($PRE_UPDATE_COMMIT)."
        else
            log "WARNING: code reset failed — check $INSTALL_DIR manually."
        fi
    fi
    # Then user data
    if [ -f "$BACKUP_DIR/config/config.py" ]; then
        mkdir -p "$INSTALL_DIR/config"
        cp "$BACKUP_DIR/config/config.py" "$INSTALL_DIR/config/"
    fi
    if [ -d "$BACKUP_DIR/data" ]; then
        cp -r "$BACKUP_DIR/data/." "$INSTALL_DIR/data/" 2>/dev/null || true
    fi
    # Reinstall the (now-restored) dependencies so the venv matches the
    # rolled-back code — best-effort, never fatal.
    if [ -f "$INSTALL_DIR/.venv/bin/activate" ]; then
        # shellcheck disable=SC1091
        source "$INSTALL_DIR/.venv/bin/activate"
        if [ -f "$INSTALL_DIR/requirements.lock" ]; then
            pip install -q --require-hashes -r "$INSTALL_DIR/requirements.lock" >/dev/null 2>&1 || true
        elif [ -f "$INSTALL_DIR/requirements.txt" ]; then
            pip install -q -r "$INSTALL_DIR/requirements.txt" >/dev/null 2>&1 || true
        fi
        deactivate 2>/dev/null || true
    fi
    log "Rollback complete. Backup kept at $BACKUP_DIR"
}

check_dependencies() {
    if ! command -v git &> /dev/null; then
        error_exit "Git is not installed. Please install git and try again."
    fi
    if ! command -v python3 &> /dev/null; then
        error_exit "Python3 is not installed. Please install Python 3.11+ and try again."
    fi
    if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
        error_exit "Python >= 3.11 is required (found $(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'))."
    fi
}

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            echo "Usage: $0 [--dry-run]"
            exit 1
            ;;
    esac
done

# Start logging. Do NOT create INSTALL_DIR here (that would defeat the
# "not installed" check below), and don't fail on touch when it's
# missing either — just log to the terminal until the install exists.
if [ -d "$INSTALL_DIR" ]; then
    touch "$LOG_FILE" 2>/dev/null || true
fi
log() {
    local msg="$(date '+%Y-%m-%d %H:%M:%S') - $1"
    echo "$msg"
    if [ -d "$INSTALL_DIR" ]; then
        echo "$msg" >> "$LOG_FILE" 2>/dev/null || true
    fi
}
log "Starting TelePort2PI update (Dry run: $DRY_RUN)"

# Pre-update checks
if [ "$EUID" -eq 0 ]; then
    error_exit "Do not run as root. Run as regular user."
fi

if [ ! -d "$INSTALL_DIR" ]; then
    error_exit "TelePort2PI not found in $INSTALL_DIR. Please run the installer first."
fi

if [ ! -d "$INSTALL_DIR/.git" ]; then
    error_exit "Installation directory is not a git repository. Manual update required."
fi

if [ ! -d "$INSTALL_DIR/.venv" ]; then
    error_exit "Virtual environment not found. Please reinstall."
fi

check_dependencies

# Check systemd service status
SERVICE_ACTIVE=false
if systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
    SERVICE_ACTIVE=true
    log "Systemd service '$SERVICE_NAME' is active and will be restarted after update."
fi

# Backup user data
log "Creating backup of user data..."
mkdir -p "$BACKUP_DIR"
if [ -f "$INSTALL_DIR/config/config.py" ]; then
    mkdir -p "$BACKUP_DIR/config"
    cp "$INSTALL_DIR/config/config.py" "$BACKUP_DIR/config/"
else
    log "Warning: config.py not found. Skipping backup."
fi
if [ -d "$INSTALL_DIR/data" ]; then
    cp -r "$INSTALL_DIR/data" "$BACKUP_DIR/"
else
    log "Warning: data directory not found. Skipping backup."
fi
if [ -d "$INSTALL_DIR/skills" ]; then
    cp -r "$INSTALL_DIR/skills" "$BACKUP_DIR/"
    log "Skills directory backed up."
fi
log "Backup created at $BACKUP_DIR"

if [ "$DRY_RUN" = true ]; then
    log "Dry run complete. No changes made."
    echo -e "${GREEN}Dry run successful. Backup at $BACKUP_DIR${NC}"
    exit 0
fi

# Update code
log "Updating code from repository..."
cd "$INSTALL_DIR"
UPDATE_BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"
if [ -z "$UPDATE_BRANCH" ] || [ "$UPDATE_BRANCH" = "HEAD" ]; then
    UPDATE_BRANCH="main"
fi
# Refuse dirty trees BEFORE pulling (a conflict mid-update leaves a
# half-merged tree that rollback's reset can't cleanly reason about).
if ! git diff --quiet || ! git diff --cached --quiet; then
    error_exit "Local uncommitted changes in $INSTALL_DIR — commit or stash them, then re-run update.sh."
fi
# Record rollback target, then pull.
PRE_UPDATE_COMMIT="$(git rev-parse HEAD 2>/dev/null || true)"
log "Pulling branch: $UPDATE_BRANCH"
if ! git pull origin "$UPDATE_BRANCH"; then
    error_exit "Git pull failed. Check for conflicts or network issues."
fi
PULLED=true
log "Code updated successfully."

# Restore user data
log "Restoring user data..."
if [ -f "$BACKUP_DIR/config/config.py" ]; then
    cp "$BACKUP_DIR/config/config.py" "$INSTALL_DIR/config/"
fi
if [ -d "$BACKUP_DIR/data" ]; then
    cp -r "$BACKUP_DIR/data" "$INSTALL_DIR/"
fi
if [ -d "$BACKUP_DIR/skills" ]; then
    # Merge: copy backed-up skills without overwriting new built-in ones
    cp -rn "$BACKUP_DIR/skills/." "$INSTALL_DIR/skills/" 2>/dev/null || true
    log "User skills restored."
fi
log "User data restored."

# Update dependencies (hash-verified lockfile when present)
log "Updating Python dependencies..."
source "$INSTALL_DIR/.venv/bin/activate"
if [ -f "$INSTALL_DIR/requirements.lock" ]; then
    if ! pip install --require-hashes -r "$INSTALL_DIR/requirements.lock"; then
        error_exit "Failed to update dependencies from requirements.lock."
    fi
else
    log "Warning: requirements.lock not found — installing requirements.txt (unpinned)."
    if ! pip install -r "$INSTALL_DIR/requirements.txt"; then
        error_exit "Failed to update dependencies."
    fi
fi
deactivate
log "Dependencies updated."

# Restart the service if it was active — or if it is enabled but
# currently crashed/down (a crashed service is often WHY you update;
# leaving it down would silently strand the bot).
if [ "$SERVICE_ACTIVE" = true ] || systemctl is-enabled --quiet "$SERVICE_NAME" 2>/dev/null; then
    log "Restarting systemd service..."
    if ! sudo systemctl restart "$SERVICE_NAME"; then
        log "Warning: Failed to restart service. You may need to restart manually."
    else
        log "Service restarted."
    fi
    SERVICE_RESTARTED=true
else
    SERVICE_RESTARTED=false
fi

# Keep the backup as a rollback window — delete it manually once the
# updated bot is confirmed healthy (it holds config.py with the token).
log "Update complete! Backup kept at $BACKUP_DIR (delete manually when confident)."

echo -e "${GREEN}TelePort2PI updated successfully!${NC}"
echo -e "${YELLOW}Check logs at $LOG_FILE${NC}"
if [ "$SERVICE_RESTARTED" = false ]; then
    echo -e "${YELLOW}Service was not running and is not enabled. Start it with: sudo systemctl start $SERVICE_NAME${NC}"
fi