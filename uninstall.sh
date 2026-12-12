#!/usr/bin/env bash
set -euo pipefail
if [[ $(id -u) == 0 ]]; then echo 'Run as the desktop user.'; exit 1; fi
configdir="${XDG_CONFIG_HOME:-$HOME/.config}"
datadir="${XDG_DATA_HOME:-$HOME/.local/share}"
systemctl --user disable --now focusdesk.service || true
sudo systemctl disable --now focusdesk-guard.service || true
# Check cleanup before removing the recovery tool.
sudo /usr/bin/python3 -I /usr/local/lib/focusdesk/guard.py clean
sudo rm -f /etc/systemd/system/focusdesk-guard.service
if [[ $(readlink /usr/local/bin/focusdesk || true) == /usr/local/lib/focusdesk/desk.py ]]; then sudo rm /usr/local/bin/focusdesk; fi
sudo rm -rf /usr/local/lib/focusdesk
sudo systemctl daemon-reload
rm -f "$configdir/systemd/user/focusdesk.service" "$datadir/applications/org.focusdesk.desktop"
for b in google-chrome chromium BraveSoftware/Brave-Browser vivaldi microsoft-edge; do
    rm -f "$configdir/$b/NativeMessagingHosts/org.focusdesk.local.json"
done
rm -f "$HOME/.mozilla/native-messaging-hosts/org.focusdesk.local.json"
systemctl --user daemon-reload
echo 'Remove the Focusdesk browser extension and shortcut in their respective settings. Your history and settings are retained.'
