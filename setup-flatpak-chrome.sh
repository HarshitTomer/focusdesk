#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [[ $(id -u) == 0 || ! -x /usr/local/lib/focusdesk/native.py ]]; then
    echo 'Install Focusdesk first, then run this script as the desktop user.' >&2
    exit 1
fi
flatpak info com.google.Chrome >/dev/null
root="$HOME/.var/app/com.google.Chrome"
bridge="$root/data/focusdesk"
hosts="$root/config/google-chrome/NativeMessagingHosts"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
install -d -m 700 "$bridge"
mkdir -p "$hosts" "$units"
install -m 700 chrome_bridge.py "$bridge/chrome_bridge.py"
install -m 644 focusdesk-chrome.socket focusdesk-chrome@.service "$units/"
systemctl --user daemon-reload
systemctl --user enable --now focusdesk-chrome.socket
python3 - "$bridge/chrome_bridge.py" "$hosts" <<'PY'
import json
from pathlib import Path
import sys

manifest = json.loads(Path('chromium-host.json').read_text())
manifest['path'] = sys.argv[1]
target = Path(sys.argv[2]) / 'org.focusdesk.local.json'
target.write_text(json.dumps(manifest, indent=2))
PY
systemctl --user try-restart 'focusdesk-chrome@*.service'
echo 'Configured Focusdesk for Flatpak Chrome. Reload the extension if it was already open.'
