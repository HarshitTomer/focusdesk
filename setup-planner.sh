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
    die "Check journalctl --user -u $unit and port 48271. Check existing Tailscale routes separately."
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

# Accept only an empty configuration or our dedicated HTTPS listener. Refuse
# ambiguous configurations, including another public path to the same backend.
route_state() {
    sudo tailscale serve status --json | /usr/bin/python3 -c '
import json, re, sys
cfg = json.load(sys.stdin) or {}
web = cfg.get("Web") or {}
tcp = cfg.get("TCP") or {}
public = cfg.get("AllowFunnel") or {}
host = next(iter(web), "")
routes = web.get(host, {}).get("Handlers", {})
if not any(cfg.values()):
    print("empty")
elif (len(web) == 1 and host.endswith(":443")
      and list(tcp) == ["443"] and tcp["443"].get("HTTPS") is True
      and not cfg.get("Foreground") and not cfg.get("Services")
      and not set(public) - {host}
      and list(routes) == ["/"] and routes["/"].get("Proxy", "").rstrip("/") == sys.argv[1]):
    if public.get(host):
        print("funnel")
    elif sys.argv[2] == "hostname":
        hostname = host.removesuffix(":443")
        if not re.fullmatch(r"[a-z0-9-]+(?:[.][a-z0-9-]+)*[.]ts[.]net", hostname):
            sys.exit("Check the private Tailscale hostname.")
        print(hostname)
    else:
        print("serve")
elif "48271" in json.dumps(cfg):
    print("shared")
else:
    print("other")
' "$target" "${1:-mode}"
}

configure_route() {
    local mode=$1 state
    state=$(route_state)
    case "$state" in
        "$mode") echo "Focusdesk $mode already configured." ;;
        empty|serve|funnel)
            # Tailscale updates the handler and AllowFunnel together. Never
            # reset the tailnet configuration or fall back to public access.
            sudo tailscale "$mode" --bg --https=443 "$target"
            ;;
        *) die "Check sudo tailscale serve status. Existing routes left unchanged." ;;
    esac
    state=$(route_state)
    [[ $state == "$mode" ]] || die "Could not verify $mode. The route may still be public. Check sudo tailscale serve status."
    sudo tailscale serve status
    if [[ $mode == serve ]]; then
        echo "Verified private Serve on HTTPS 443. Funnel is off. REST key unchanged."
        echo "Run bash setup-planner.sh prompt to print your Muse setup message."
    fi
}

case "${1:-}" in
    prompt)
        host=$(route_state hostname)
        [[ $host == *.ts.net ]] || die "Check sudo tailscale serve status. A private Focusdesk route is required."
        guide="$(dirname -- "$0")/PLANNER.md"
        # Read the complete fenced prompt, excluding instructions for the owner.
        prompt=$(awk '
            /^## / { section = ($0 == "## One prompt for Muse") }
            section && /^```text$/ { capture = 1; next }
            capture && /^```$/ { print body; exit }
            capture { body = body $0 "\n" }
        ' "$guide")
        [[ $prompt == *YOUR-HOST* ]] || die "Missing Muse prompt in PLANNER.md."
        printf '%s\n' "${prompt//YOUR-HOST/$host}"
        ;;
    local) enable_local ;;
    serve|funnel)
        if [[ $1 == funnel ]]; then
            echo "This publishes the authenticated planner API on the public internet until turned off."
            read -r -p 'Type publish to continue: ' answer
            [[ $answer == publish ]] || exit 1
        fi
        echo "Reserve port 48271 for Focusdesk even when logged out. Use only on a trusted single-user machine."
        enable_local
        install_tailscale
        configure_route "$1"
        ;;
    off)
        if command -v tailscale >/dev/null; then
            state=$(route_state)
            case "$state" in
                serve|funnel)
                    sudo tailscale "$state" --bg --https=443 "$target" off
                    state=$(route_state)
                    [[ $state == empty ]] || die "Verify removal with sudo tailscale serve status."
                    ;;
                empty|other) ;;
                *) die "Inspect sudo tailscale serve status and remove only the Focusdesk route first." ;;
            esac
        fi
        systemctl --user disable --now "$unit"
        echo "Revoke the REST key in Focusdesk Settings too."
        ;;
    *) die "Usage: bash setup-planner.sh local|serve|prompt|funnel|off" ;;
esac
