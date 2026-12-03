#!/usr/bin/env bash
# Removes Lighthouse completely, so you can install it again from scratch.
#   curl -fsSL https://raw.githubusercontent.com/Aber-28/Lighthouse/main/uninstall.sh | bash
# Options (after `bash -s --`):
#   --all    also remove Claude Code and Codex, and sign them out (their login folders ~/.claude and ~/.codex)
#   --yes    don't ask before deleting
set -uo pipefail
ALL=0; YES=0
for a in "$@"; do case "$a" in --all) ALL=1 ;; --yes|-y) YES=1 ;; esac; done
PORT="${LIGHTHOUSE_PORT:-7788}"
UNIT="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/lighthouse.service"

echo "This removes:"
echo "  - the Lighthouse service and the app in ~/.local/share/lighthouse"
echo "  - the 'lighthouse' command in ~/.local/bin"
echo "  - ALL Lighthouse data in ~/.lighthouse (roles, tasks, skills, access code)"
[ "$ALL" = 1 ] && echo "  - Claude Code and Codex, plus their sign-ins (~/.claude, ~/.claude.json, ~/.codex)"
if [ "$YES" != 1 ] && { : </dev/tty; } 2>/dev/null; then
  printf 'Continue? [y/N] ' >/dev/tty; read -r ok </dev/tty || ok=""
  case "$ok" in y|Y|yes|YES) ;; *) echo "Nothing was removed."; exit 0 ;; esac
fi

# Stop it, whether it runs as a service or in the background.
if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now lighthouse >/dev/null 2>&1
  rm -f "$UNIT"
  systemctl --user daemon-reload >/dev/null 2>&1
fi
pkill -f "lighthouse start" 2>/dev/null
pkill -f "\.local/share/lighthouse" 2>/dev/null

rm -rf "$HOME/.local/share/lighthouse" "$HOME/.lighthouse" "$HOME/.lighthouse-run.log"
[ -L "$HOME/.local/bin/lighthouse" ] && rm -f "$HOME/.local/bin/lighthouse"

# Close the firewall port the installer opened, if ufw allows it without a password.
if command -v ufw >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
  sudo ufw delete allow "$PORT/tcp" >/dev/null 2>&1 && echo "Closed port $PORT in the firewall."
fi

if [ "$ALL" = 1 ]; then
  pkill -x claude 2>/dev/null; pkill -x codex 2>/dev/null
  rm -f "$HOME/.local/bin/claude" "$HOME/.local/bin/codex"
  rm -rf "$HOME/.local/share/claude" "$HOME/.claude" "$HOME/.claude.json" "$HOME/.codex"
  if command -v npm >/dev/null 2>&1; then
    npm uninstall -g @anthropic-ai/claude-code @openai/codex >/dev/null 2>&1
    npm uninstall -g --prefix "$HOME/.local" @openai/codex >/dev/null 2>&1
  fi
  for c in claude codex; do
    if command -v "$c" >/dev/null 2>&1; then echo "Note: $c is still installed at $(command -v $c) (installed system-wide). Remove it with sudo if you want."; fi
  done
fi

echo "Lighthouse is removed. Install it again with:"
echo "  curl -fsSL https://raw.githubusercontent.com/Aber-28/Lighthouse/main/install.sh | bash"
