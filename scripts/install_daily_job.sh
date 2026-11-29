#!/bin/zsh
# Install (or reinstall) the daily job as a launchd agent for this user.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/Library/LaunchAgents/com.marketdata.daily.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$REPO/logs"
sed "s#__REPO__#$REPO#g" "$REPO/ops/launchd/com.marketdata.daily.plist" > "$DEST"
plutil -lint "$DEST"
launchctl bootout "gui/$(id -u)" "$DEST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$DEST"
echo "Installed $DEST"
launchctl print "gui/$(id -u)/com.marketdata.daily" | grep -E "state|path" | head -3
