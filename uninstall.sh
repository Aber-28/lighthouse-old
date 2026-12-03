#!/usr/bin/env bash
# Removes Lighthouse completely, so you can install it again from scratch.
#   curl -fsSL https://raw.githubusercontent.com/Aber-28/Lighthouse/main/uninstall.sh | bash
# It also removes Claude Code and Codex if Lighthouse installed them for you (and signs out of any it signed in).
# Tools you installed yourself are left alone.
# Options (after `bash -s --`):
#   --keep-ai   leave Claude Code and Codex exactly as they are
#   --all       also remove Claude Code and Codex even if you installed them yourself, and sign them out
#   --yes       don't ask before deleting
set -uo pipefail
ALL=0; YES=0; KEEP=0
for a in "$@"; do case "$a" in --all) ALL=1 ;; --keep-ai) KEEP=1 ;; --yes|-y) YES=1 ;; esac; done
PORT="${LIGHTHOUSE_PORT:-7788}"
DATA="${LIGHTHOUSE_HOME:-$HOME/.lighthouse}"
UNIT="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/lighthouse.service"

# What did Lighthouse set up? (read before the data folder is deleted)
lh_did() {  # lh_did claude installed
  [ -f "$DATA/installed.json" ] && python3 -c "import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get(sys.argv[2],{}).get(sys.argv[3]) else 1)" "$DATA/installed.json" "$1" "$2" 2>/dev/null
}
REMOVE=""; SIGNOUT=""
if [ "$KEEP" = 0 ]; then
  for c in claude codex; do
    if [ "$ALL" = 1 ] || lh_did "$c" installed; then REMOVE="$REMOVE $c"
    elif lh_did "$c" signed_in; then SIGNOUT="$SIGNOUT $c"; fi
  done
fi
name() { [ "$1" = claude ] && echo "Claude Code" || echo "Codex"; }

echo "This removes:"
echo "  - the Lighthouse service and the app in ~/.local/share/lighthouse"
echo "  - the 'lighthouse' command in ~/.local/bin"
echo "  - ALL Lighthouse data in ~/.lighthouse (agents, tasks, skills, account)"
for c in $REMOVE; do echo "  - $(name $c), and its sign-in"; done
for c in $SIGNOUT; do echo "  - the sign-in of $(name $c) (the program itself stays, you had it before)"; done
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

# Sign out first, while the programs are still there.
for c in $SIGNOUT; do
  exe="$(command -v $c || echo "$HOME/.local/bin/$c")"
  if [ "$c" = claude ]; then "$exe" auth logout >/dev/null 2>&1; else "$exe" logout >/dev/null 2>&1; fi
  echo "Signed out of $(name $c)."
done
for c in $REMOVE; do
  if [ "$c" = claude ]; then
    rm -rf "$HOME/.local/bin/claude" "$HOME/.local/share/claude" "$HOME/.claude" "$HOME/.claude.json" "$HOME/.cache/claude"
    command -v npm >/dev/null 2>&1 && npm uninstall -g @anthropic-ai/claude-code >/dev/null 2>&1
  else
    rm -rf "$HOME/.local/bin/codex" "$HOME/.codex"
    command -v npm >/dev/null 2>&1 && { npm uninstall -g @openai/codex >/dev/null 2>&1; npm uninstall -g --prefix "$HOME/.local" @openai/codex >/dev/null 2>&1; }
  fi
  if command -v "$c" >/dev/null 2>&1; then
    echo "Note: $(name $c) is still at $(command -v $c) (installed for all users). Remove it with sudo if you want."
  else
    echo "Removed $(name $c)."
  fi
done

rm -rf "$HOME/.local/share/lighthouse" "$DATA" "$HOME/.lighthouse-run.log"
[ -L "$HOME/.local/bin/lighthouse" ] && rm -f "$HOME/.local/bin/lighthouse"

# Close the firewall port the installer opened, if ufw allows it without a password.
if command -v ufw >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
  sudo ufw delete allow "$PORT/tcp" >/dev/null 2>&1 && echo "Closed port $PORT in the firewall."
fi

echo "Lighthouse is removed. Install it again with:"
echo "  curl -fsSL https://raw.githubusercontent.com/Aber-28/Lighthouse/main/install.sh | bash"
