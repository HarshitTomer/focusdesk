#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
desktop_name=${XDG_CURRENT_DESKTOP:-}
if [[ $(id -u) == 0 || ${desktop_name,,} != *cosmic* || -z ${WAYLAND_DISPLAY:-} ]]; then
    echo 'Run this as your ordinary user from a terminal inside your COSMIC desktop.' >&2
    exit 1
fi
if [[ -L /etc/hosts || ! -f /etc/hosts ]]; then
    echo 'This installer needs a writable regular /etc/hosts file.' >&2
    exit 1
fi
uid=$(id -u)
target=/usr/local/lib/focusdesk
configdir="${XDG_CONFIG_HOME:-$HOME/.config}"
datadir="${XDG_DATA_HOME:-$HOME/.local/share}"
tmpdir=$(mktemp -d)
trap 'rm -rf -- "$tmpdir"' EXIT
echo 'Installing the Focusdesk guard for this account. New installs get a weekday reminder at 09:30 local time. Automatic protection is opt-in. Edit settings from the dashboard.'
sudo apt-get install -y python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1 gir1.2-ayatanaappindicator3-0.1
sudo install -d -m 755 "$target" "$target/extension" "$target/firefox" /etc/focusdesk /usr/local/bin
sudo install -m 644 PLANNER.md academics.py academics_ui.py agenda.py agenda_ui.py routines.py routine_ui.py core.py cosmic.py date_time_ui.py guard.py goal_ui.py goals.py launcher.py launcher_data.py overlays.py planner.py planner_api.py planner_records.py planning.py planning_ui.py ui.py worklog.py study.py version.py "$target/"
sudo install -m 755 native.py desk.py "$target/"
sudo install -m 644 extension/* "$target/extension/"
sudo install -m 644 extension/background.js extension/blocked.html extension/blocked.js extension/draft.html extension/draft.js extension/icon-*.png "$target/firefox/"
sudo install -m 644 firefox-manifest.json "$target/firefox/manifest.json"
if ! sudo test -e /etc/focusdesk/domains; then sudo install -m 644 domains /etc/focusdesk/domains; fi
# Preserve existing launchers belonging to other applications.
if [[ -e /usr/local/bin/focusdesk && $(readlink /usr/local/bin/focusdesk || true) != "$target/desk.py" ]]; then
    echo 'Existing /usr/local/bin/focusdesk is owned by another installation.' >&2
    exit 1
fi
sudo ln -sfn "$target/desk.py" /usr/local/bin/focusdesk
sed "s/@UID@/$uid/g" focusdesk-guard.service.in > "$tmpdir/service"
sudo install -m 644 "$tmpdir/service" /etc/systemd/system/focusdesk-guard.service
sudo systemctl daemon-reload
sudo systemctl enable --now focusdesk-guard.service
sudo systemctl restart focusdesk-guard.service
for b in google-chrome chromium BraveSoftware/Brave-Browser vivaldi microsoft-edge; do
    install -d "$configdir/$b/NativeMessagingHosts"
    install -m 644 chromium-host.json "$configdir/$b/NativeMessagingHosts/org.focusdesk.local.json"
done
install -d "$HOME/.mozilla/native-messaging-hosts" "$configdir/systemd/user" "$datadir/applications"
install -m 644 firefox-host.json "$HOME/.mozilla/native-messaging-hosts/org.focusdesk.local.json"
install -m 644 focusdesk-user.service "$configdir/systemd/user/focusdesk.service"
install -m 644 focusdesk-api.service "$configdir/systemd/user/focusdesk-api.service"
if command -v flatpak >/dev/null && flatpak info com.google.Chrome >/dev/null 2>&1; then
    bash setup-flatpak-chrome.sh
else
    systemctl --user try-restart 'focusdesk-chrome@*.service'
fi
cat > "$datadir/applications/org.focusdesk.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Focusdesk
Exec=/usr/local/bin/focusdesk dashboard
Icon=/usr/local/lib/focusdesk/extension/icon-256.png
Categories=Utility;
EOF
shortcut_dir="$configdir/cosmic/com.system76.CosmicSettings.Shortcuts/v1"
install -d "$shortcut_dir"
if [[ ! -e "$shortcut_dir/custom" ]]; then
    # noclobber also protects against a concurrent COSMIC Settings write.
    (set -C; echo '{(modifiers: [Super, Shift], key: "f"): Spawn("/usr/local/bin/focusdesk start"),}' > "$shortcut_dir/custom") || true
else
    echo 'Existing shortcuts preserved. Add the Focusdesk shortcut in COSMIC Settings (README step 2).'
fi
systemctl --user import-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP
if [[ -n ${XDG_SESSION_ID:-} ]]; then systemctl --user import-environment XDG_SESSION_ID; fi
systemctl --user daemon-reload
systemctl --user enable --now focusdesk.service
systemctl --user restart focusdesk.service
systemctl --user try-restart focusdesk-api.service
/usr/local/bin/focusdesk --version
echo 'Open the dashboard from the app launcher. Finish the browser and keyboard setup in README.md.'
