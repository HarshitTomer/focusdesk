#!/usr/bin/env bash
# Optional for Debian/Ubuntu/Pop!_OS. Run after install.sh as the desktop user.
set -euo pipefail
target=http://127.0.0.1:48271
unit=focusdesk-api.service
die() { echo "$*" >&2; exit 1; }
[[ $EUID != 0 ]] || die "Run as your desktop user, without sudo."

enable_local() {
    [[ -f /usr/local/lib/focusdesk/planner_api.py ]] || die "Update Focusdesk with bash install.sh first."
    if ! /usr/bin/python3 -c 'import aiohttp' 2>/dev/null; then
        sudo apt-get update
        sudo apt-get install -y python3-aiohttp
    fi
    systemctl --user enable --now "$unit"
    for attempt in {1..15}; do
        if systemctl --user is-active --quiet "$unit" &&
            /usr/bin/python3 - <<'PY'
import http.client
try:
    c = http.client.HTTPConnection('127.0.0.1', 48271, timeout=2)
    c.request('GET', '/v1/context')
    r = c.getresponse()
    if r.status != 401 or r.read() != b'{"ok": false, "error": "Access denied."}':
        raise SystemExit(1)
except (OSError, http.client.HTTPException):
    raise SystemExit(1)
PY
        then
            echo "Loopback API rejected anonymous access as expected."
            return
        fi
        sleep 1
    done
    die "Check journalctl --user -u $unit and port 48271. No Funnel created."
}

install_tailscale() {
    if ! command -v tailscale >/dev/null; then
        . /etc/os-release
        case "$ID" in
            pop|ubuntu) dist=ubuntu; release=${UBUNTU_CODENAME:-$VERSION_CODENAME} ;;
            debian) dist=debian; release=$VERSION_CODENAME ;;
            *) die "Install Tailscale from https://tailscale.com/download/linux then rerun." ;;
        esac
        [[ $release =~ ^[a-z]+$ ]] || die "Unknown distribution release."
        base="https://pkgs.tailscale.com/stable/$dist/$release"
        sudo apt-get install -y curl ca-certificates
        tmpdir=$(mktemp -d)
        trap 'rm -rf -- "$tmpdir"' EXIT
        curl -fsS "$base.noarmor.gpg" -o "$tmpdir/key"
        curl -fsS "$base.tailscale-keyring.list" -o "$tmpdir/repo"
        for file in /usr/share/keyrings/tailscale-archive-keyring.gpg /etc/apt/sources.list.d/tailscale.list; do
            [[ ! -e $file ]] || die "Existing Tailscale repository files. Install tailscale with apt and rerun."
        done
        sudo install -m 644 "$tmpdir/key" /usr/share/keyrings/tailscale-archive-keyring.gpg
        sudo install -m 644 "$tmpdir/repo" /etc/apt/sources.list.d/tailscale.list
        sudo apt-get update
        sudo apt-get install -y tailscale
    fi
    sudo systemctl enable --now tailscaled
    if ! sudo tailscale status >/dev/null 2>&1; then
        sudo tailscale up
    fi
}

# Never reset another service or change a pre-existing shared HTTPS listener.
route_state() {
    sudo tailscale serve status --json | /usr/bin/python3 -c '
import json,sys
cfg=json.load(sys.stdin) or {}
if not any(cfg.values()):
    print("empty")
else:
    web=cfg.get("Web") or {}
    host=next(iter(web), "")
    routes=web.get(host, {}).get("Handlers", {})
    own=(len(web)==1 and host.endswith(":443") and cfg.get("AllowFunnel",{}).get(host)
         and list(routes)==["/"] and routes["/"].get("Proxy","").rstrip("/")==sys.argv[1])
    print("ours" if own else "other")
' "$target"
}

case "${1:-}" in
    local) enable_local ;;
    funnel)
        echo "This publishes the authenticated planner API on the public internet until turned off."
        echo "Reserve port 48271 for Focusdesk even when logged out. Use only on a trusted single-user machine."
        read -r -p 'Type publish to continue: ' answer
        [[ $answer == publish ]] || exit 1
        enable_local
        install_tailscale
        state=$(route_state)
        case "$state" in
            empty) sudo tailscale funnel --bg --https=443 "$target" ;;
            ours) echo "Focusdesk Funnel already configured." ;;
            *) die "Check tailscale serve status. No routes changed." ;;
        esac
        sudo tailscale funnel status
        ;;
    off)
        if command -v tailscale >/dev/null; then
            state=$(route_state)
            case "$state" in
                ours) sudo tailscale funnel --bg --https=443 "$target" off ;;
                empty) ;;
                *) if sudo tailscale serve status --json | grep -q '48271'; then
                       die "Inspect tailscale serve status and remove only the Focusdesk route first."
                   fi ;;

            esac
        fi
        systemctl --user disable --now "$unit"
        echo "Revoke the REST key in Focusdesk Settings too."
        ;;
    *) die "Usage: bash setup-planner.sh local|funnel|off" ;;
esac
