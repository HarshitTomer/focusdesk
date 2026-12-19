#!/usr/bin/env bash
set -euo pipefail
if [[ $(id -u) == 0 ]]; then echo 'Run as the desktop user.'; exit 1; fi
configdir="${XDG_CONFIG_HOME:-$HOME/.config}"
datadir="${XDG_DATA_HOME:-$HOME/.local/share}"
if systemctl --user is-enabled --quiet focusdesk-api.service 2>/dev/null && command -v tailscale >/dev/null; then
    echo "Check for a Serve or Funnel route first. Run bash setup-planner.sh off before uninstalling." >&2
    exit 1
fi
systemctl --user disable --now focusdesk-api.service || true
rm -f "$configdir/systemd/user/focusdesk-api.service"
systemctl --user disable --now focusdesk.service || true
if [[ -f "$configdir/systemd/user/focusdesk-chrome.socket" ]]; then
    systemctl --user disable --now focusdesk-chrome.socket || true
    systemctl --user stop 'focusdesk-chrome@*.service' || true
    rm -f "$configdir/systemd/user/focusdesk-chrome.socket" "$configdir/systemd/user/focusdesk-chrome@.service"
    rm -f "$HOME/.var/app/com.google.Chrome/config/google-chrome/NativeMessagingHosts/org.focusdesk.local.json"
    rm -f "$HOME/.var/app/com.google.Chrome/data/focusdesk/chrome_bridge.py"
fi
sudo systemctl disable --now focusdesk-guard.service || true
# Check cleanup before removing the recovery tool.
if [[ -f /usr/local/lib/focusdesk/guard.py ]]; then
    sudo /usr/bin/python3 -I /usr/local/lib/focusdesk/guard.py clean
fi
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
