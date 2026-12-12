#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
uid=$(id -u)
if [[ "$uid" == 0 ]] || ! grep -Fxq "ExecStart=/usr/bin/python3 -I /usr/local/lib/focusdesk/guard.py $uid" /etc/systemd/system/focusdesk-guard.service; then
    echo 'Run this from the ordinary account that installed Focusdesk.' >&2
    exit 1
fi
unit=$(mktemp)
trap 'rm -f -- "$unit"' EXIT
sed "s/@UID@/$uid/g" focusdesk-guard.service.in > "$unit"
sudo systemctl stop focusdesk-guard.service
sudo install -m 644 guard.py /usr/local/lib/focusdesk/guard.py
sudo install -m 644 "$unit" /etc/systemd/system/focusdesk-guard.service
sudo systemctl daemon-reload
sudo systemctl start focusdesk-guard.service
sudo systemctl is-active focusdesk-guard.service
