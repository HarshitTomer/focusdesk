# Focusdesk for Pop!_OS COSMIC

A local focus timer with a COSMIC panel countdown, timed hostname blocks, app minimization, recurring sessions, and a private activity timeline. The desktop account controls it. No internet connection is needed after installation.

## Set up on your laptop

1. Clone or extract the repository, open a terminal in the folder, and run `bash install.sh` as your regular user inside COSMIC. Review the scripts first if desired. The installer asks for sudo for Ubuntu packages, root-owned program files, and one system service. Suitable for a single-user laptop with systemd, COSMIC Wayland, and a normal writable `/etc/hosts`. The dashboard starts on login. The initial schedule is weekdays at **09:30 in your laptop's timezone**, in Research mode. Edit or remove it in the **Rules & Schedule** tab or in `~/.config/focusdesk/settings.json`.
2. Press **Super+Shift+F**. If you already had custom shortcuts, the installer preserves them. Open **COSMIC Settings → Input Devices → Keyboard → Keyboard Shortcuts → Custom**, choose an unused combination, and set the command to `/usr/local/bin/focusdesk start`. In a terminal, `focusdesk status`, `focusdesk start`, `focusdesk starter` (10m quick start), `focusdesk park "thought"`, `focusdesk stop`, `focusdesk pause`, `focusdesk resume`, and `focusdesk dashboard` are also available (`focusdesk --help` for full usage).
3. Connect the browser you use. For a native `.deb` installation of Chromium, Chrome, or Brave, open its Extensions page, enable Developer mode, choose **Load unpacked**, and select `/usr/local/lib/focusdesk/extension`. Install it in every profile you plan to use. For native Firefox, open `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on**, and select `/usr/local/lib/focusdesk/firefox/manifest.json`. Firefox requires reloading this unsigned development extension after each browser restart. Sandboxed Flatpak and Snap browser native messaging has not been validated.
4. Open **Focusdesk** from the app launcher. Check the **Setup & Health** tab with your browser open to verify COSMIC Wayland protocols, the guard socket, and browser connections. Add **Status Area** to the COSMIC top panel if you normally hide it. During sessions, the panel icon shows minutes on top and seconds below (green for focus, blue for break).
5. Try a one-minute session before starting your normal schedule. Set duration to `1` in the **Focus** tab and start a session with a YouTube tab open. Confirm the tab switches to the focus block page showing your current goal and live timer, ordinary research tabs stay usable, and the hostname resolves normally after expiry.

## Profiles, rules, and scheduling

Use the **Focus** tab to track today's momentum goal, break your task into **Tiny next steps** (also shown on blocked browser tabs), capture sudden distractions in the **Thought Parking Lot** (from the dashboard, `focusdesk park "..."`, or directly inside a blocked browser tab), pick quick presets (`10m Starter`, `25m`, `45m`, `50m`, `90m`, or custom `1–120m`), and choose **Research** or **Closed work** before starting. During focus, you can extend by `+5 min`, jot down a next-step note, mark **Finish & Log**, or trigger **Emergency Stop** (protected by a configurable cool-down breath check). Optional halfway, 5-minute wind-down, post-break restart, and rapid context-switching drift nudges help counter time blindness without locking you out.

Use **Rules & Schedule** to manage lists directly in the UI without editing JSON (though `~/.config/focusdesk/settings.json` remains supported and hot-reloads):
- **Research** applies the root-owned system hostnames in `/etc/focusdesk/domains` (initially YouTube-related names; edit with `sudoedit /etc/focusdesk/domains`), browser-level `blocked_sites` (immediate tab redirection in connected browsers), and minimizes foreground windows matching `blocked_apps`.
- **Closed work** restricts HTTP(S) sites in connected browsers to `allowed_sites` (with clickable quick links on the focus block page), and minimizes foreground windows outside `allowed_apps`. You can add the currently observed foreground app with one click in **Rules & Schedule** or directly from top apps/sites in **Insights**.

Recurring slots support per-weekday toggles, 24-hour `HH:MM` start times, profile, task, and enable/disable state. Scheduled starts give a 45-second toast two minutes ahead with **Start now**, **Snooze 10m**, and **Skip today**. Every fourth completed session that day offers a 3× longer break.

## Insights, timeline, and coaching

Everything stays local on your laptop in `~/.local/share/focusdesk/history.sqlite`.
- **Insights** displays Today / 7-day / 30-day summaries (focus time, completed vs total sessions, active desktop time, paper/idle time), horizontal breakdowns for top apps and websites with 1-click rule toggles, coaching hints, JSON export, and editable session logs (outcome, energy, and next-step note).
- **Timeline** supports Today/Yesterday views, toggles between **Grouped blocks** (merging micro-switches) and **Detailed stream**, and previews the latest idle stretch before relabeling it via **Mark as Paper / Whiteboard**.

## Recovery, verification, and removal

- **Release now:** use **Emergency Stop** in the dashboard/panel or run `focusdesk release`. The root guard service independently releases its owned `/etc/hosts` entries at expiry or when stopped.
- **Admin recovery:** `sudo systemctl stop focusdesk-guard.service`. Its cleanup removes only Focusdesk-tagged hosts lines. If needed, run `sudo /usr/bin/python3 -I /usr/local/lib/focusdesk/guard.py clean` and restart with `sudo systemctl start focusdesk-guard.service`.
- **Diagnostics:** check the **Setup & Health** tab, or run `focusdesk status`, `systemctl --user status focusdesk`, `systemctl status focusdesk-guard`, and `journalctl --user -u focusdesk -b`.
- **Tests:** run `python3 -m unittest discover -s tests -v`.
- **Uninstall:** run `bash uninstall.sh` from the repository folder. Remove the browser extension and keyboard shortcut in their settings. Personal history and settings are retained until deleted.
