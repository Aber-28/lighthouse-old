#!/usr/bin/env bash
# Lighthouse installer: installs Lighthouse, sets it up as a service that starts by itself, and tells you where to open it.
#   curl -fsSL https://raw.githubusercontent.com/Aber-28/Lighthouse/main/install.sh | bash
# By default you can open it from any browser on your network; other devices sign in once with an access code.
# Options (after `bash -s --`):  --local        only this computer can open it
#                                --lan          any device on your network (the default)
#                                --no-service   do not set it up as a service
set -euo pipefail
REPO="${LIGHTHOUSE_REPO:-https://github.com/Aber-28/Lighthouse.git}"
DIR="${LIGHTHOUSE_DIR:-$HOME/.local/share/lighthouse}"
BIN="${LIGHTHOUSE_BIN:-$HOME/.local/bin}"
PORT="${LIGHTHOUSE_PORT:-7788}"
LAN=""; SERVICE=1
for a in "$@"; do case "$a" in --lan) LAN=1 ;; --local) LAN=0 ;; --no-service) SERVICE=0 ;; esac; done
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
if [ -z "$LAN" ]; then   # keep the choice from an earlier install, else open to the network
  if [ -f "$UNIT_DIR/lighthouse.service" ] && grep -q -- '--local-only' "$UNIT_DIR/lighthouse.service"; then LAN=0; else LAN=1; fi
fi
say() { printf '\033[1m%s\033[0m\n' "$*"; }

# 1. Python 3.10+ and git. On Debian/Ubuntu the installer can add them (it asks first).
pyok() { command -v python3 >/dev/null 2>&1 && python3 -c 'import sys, sqlite3; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; }
missing=""
command -v git >/dev/null 2>&1 || missing="$missing git"
pyok || missing="$missing python3"
if [ -n "$missing" ]; then
  echo "Lighthouse needs:$missing"
  command -v apt-get >/dev/null 2>&1 || { echo "Install them yourself (Python 3.10 or newer, and git), then run this again." >&2; exit 1; }
  SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO="sudo"
  go=y
  if [ "${LIGHTHOUSE_YES:-}" != 1 ] && { : </dev/tty; } 2>/dev/null; then
    printf 'Install them now with apt (this may ask for your password)? [Y/n] ' >/dev/tty; read -r go </dev/tty || go=y; [ -z "$go" ] && go=y
  fi
  case "$go" in y|Y|yes|YES) ;; *) echo "Run: sudo apt install -y git python3   and then this installer again." >&2; exit 1 ;; esac
  $SUDO apt-get update -y && $SUDO apt-get install -y git python3
  pyok || { echo "Python 3.10 or newer is still missing." >&2; exit 1; }
fi

# 2. Get the code (or update it).
if [ -d "$DIR/.git" ]; then
  say "Updating Lighthouse in $DIR"; git -C "$DIR" pull --ff-only --quiet
else
  say "Installing Lighthouse into $DIR"; mkdir -p "$(dirname "$DIR")"; git clone --quiet --depth 1 "$REPO" "$DIR"
fi
mkdir -p "$BIN"; chmod +x "$DIR/bin/lighthouse"; ln -sf "$DIR/bin/lighthouse" "$BIN/lighthouse"
LH="$BIN/lighthouse"

# 3. Start it as a systemd user service, so it starts with the computer and restarts if it stops.
FLAGS="--port $PORT"; if [ "$LAN" = 1 ]; then FLAGS="$FLAGS --lan"; else FLAGS="$FLAGS --local-only"; fi
started=0
if [ "$SERVICE" = 1 ] && command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  mkdir -p "$UNIT_DIR"
  # The service gets the PATH you have now, so it finds Claude Code and Codex where you installed them.
  cat > "$UNIT_DIR/lighthouse.service" <<EOF
[Unit]
Description=Lighthouse (AI agent team)
After=network-online.target

[Service]
ExecStart=$LH start $FLAGS
Restart=on-failure
RestartSec=3
Environment=PATH=$BIN:$PATH
Environment=LIGHTHOUSE_PORT=$PORT

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now lighthouse >/dev/null 2>&1 && started=1
  systemctl --user restart lighthouse || true   # pick up a new version when re-run as an update
  # Keep it running after you log out and start it at boot, not only at login.
  loginctl enable-linger "$USER" >/dev/null 2>&1 || echo "Note: it starts when you log in. To start it at boot too, run: sudo loginctl enable-linger $USER"
elif [ "$SERVICE" = 1 ]; then
  echo "No systemd user session here, so Lighthouse runs in the background until the next reboot."
  nohup "$LH" start $FLAGS >"$HOME/.lighthouse-run.log" 2>&1 &
  started=1
fi

# 4. Check it answers, then say what to do next.
if [ "$started" = 1 ]; then
  for _ in $(seq 1 20); do "$LH" status >/dev/null 2>&1 && break; sleep 0.5; done
fi
echo
if "$LH" status >/dev/null 2>&1; then say "Lighthouse is running."
elif [ "$SERVICE" = 0 ]; then say "Installed. Start it with: lighthouse start"
else echo "Installed, but it did not answer yet. Check with: lighthouse logs" >&2; fi
if [ "$LAN" = 1 ]; then
  "$LH" token
  # A firewall would block other devices, so open the port if ufw is on (asks for your password).
  if command -v ufw >/dev/null 2>&1 && { sudo -n ufw status 2>/dev/null || true; } | grep -q "Status: active"; then
    sudo ufw allow "$PORT/tcp" >/dev/null && echo "Opened port $PORT in the firewall (ufw)."
  elif command -v ufw >/dev/null 2>&1; then
    echo "If ufw is on, let other devices in with:  sudo ufw allow $PORT/tcp"
  fi
else
  echo "Open it on this computer: http://127.0.0.1:$PORT   (only this computer can reach it; re-run with --lan to change that)"
fi
case ":$PATH:" in *":$BIN:"*) ;; *) echo "To use the 'lighthouse' command, add it to your PATH:  echo 'export PATH=\"$BIN:\$PATH\"' >> ~/.bashrc" ;; esac

for cli in claude codex; do
  if ! command -v "$cli" >/dev/null 2>&1; then
    [ "$cli" = claude ] && echo "Claude Code is not installed. To add it:  npm install -g @anthropic-ai/claude-code   then run 'claude' and use /login with your Claude subscription (not an API key)."
    [ "$cli" = codex ] && echo "Codex is not installed. To add it:  npm install -g @openai/codex   then run 'codex login' and sign in with ChatGPT (not an API key)."
  fi
done
echo "If you install Claude Code or Codex later, run this installer again so the service can find them."
