# Focusdesk for Pop!_OS COSMIC

A local focus timer with a COSMIC panel countdown, timed hostname blocks, app minimization, recurring sessions and a private activity timeline. The desktop account controls it. No internet connection is needed after installation.

## Set up on your laptop

1. Extract the archive, open a terminal in the extracted folder and run `bash install.sh` as your regular user inside COSMIC. Review the scripts first if desired. The installer asks for sudo for Ubuntu packages, root-owned program files and one system service. Suitable for a single-user laptop with systemd, COSMIC Wayland and a normal writable /etc/hosts. The system hostname block applies to all users. The dashboard starts on login. The initial schedule is weekdays at **09:30 in your laptop's timezone**, in Research mode. Change it or set `"schedule": []` in settings.
2. Press **Super+Shift+F**. If you already had custom shortcuts, the installer preserves them. Open **COSMIC Settings → Input Devices → Keyboard → Keyboard Shortcuts → Custom**, choose an unused combination, and set the command to `/usr/local/bin/focusdesk start`. In a terminal, `focusdesk start` does the same thing.
3. Connect the browser you use. For a native .deb installation of Chromium, Chrome or Brave, open its Extensions page, enable Developer mode, choose **Load unpacked**, and select `/usr/local/lib/focusdesk/extension`. Install it in every profile you plan to use. For native Firefox, open `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on** and select `/usr/local/lib/focusdesk/firefox/manifest.json`. Firefox requires reloading this unsigned development extension after each browser restart. Sandboxed Flatpak and Snap browser native messaging has not been validated. Use a native browser for this version.
4. Open **Focusdesk** from the app launcher. Check that it lists a browser connection with your browser open. Add **Status Area** to the COSMIC top panel if you normally hide it. During sessions the icon shows minutes on the top row and seconds on the bottom row. Green means focus, blue means break.
5. Try a one-minute session before starting your normal schedule. In **Focus and schedule settings**, change **Focus minutes** to 1 and save. Start a session with a YouTube tab open. Confirm the tab switches to the focus page, an ordinary research tab remains usable, the panel counts down and the hostname resolves normally after expiry. Test with disposable browser tabs and your normal apps before relying on Closed work. Restore your preferred duration.

## Profiles and scheduling

Use **Focus and schedule settings** for your goal, preset and weekday start. For advanced lists and multiple schedules, edit `~/.config/focusdesk/settings.json` from the dashboard. Valid edits reload automatically. Set `task`, `minutes`, `break_minutes`, `profile`, and lists of app IDs or domains. The starter is 25/5. Set 50/10 if that better fits your task. Every fourth session that day offers a longer break. A break prompt offers a single five-minute extension. Subsequent manual focus rounds start from the shortcut or the break-complete overlay.

**Research** applies the root-owned list of exact system hostnames in `/etc/focusdesk/domains`, initially YouTube-related names. Use `sudoedit /etc/focusdesk/domains` to add names, one per line. The native companion also blocks subdomains and redirects matching visible or audible tabs and checks other tabs when activated. A hostname block alone cannot stop buffered playback, cover every subdomain, or enforce every alternative DNS path. A browser needs its companion for URL-based rules and immediate tab interruption.

**Closed work** additionally restricts HTTP(S) sites in connected browsers to `allowed_sites`, and minimizes foreground user windows outside `allowed_apps`. Research minimizes foreground windows matching `blocked_apps`. Learn app IDs from the timeline. Keep the browser and necessary terminal/editor IDs in the allowlist. Window rules request minimization when the compositor exposes the capability. Processes, SSH sessions, and calculations can continue in the background. Closed work is a desktop focus aid. Browser profiles without the extension, internal browser pages, command-line clients and background network traffic have different coverage. A system administrator can always change or remove the rules.

A recurring slot looks like:
```json
{"days":[0,1,2,3,4],"time":"09:30","profile":"research","task":"Check the baseline experiment and explain the largest residual"}
```
Days are Monday=0 through Sunday=6. Keep the time in 24-hour HH:MM format. Scheduled starts give a two-minute notice with **Skip today**. A slot is consumed once. Overlaps, sleep, locked or idle desktops, and missed slots do not start a catch-up session. Scheduled starts need an identifiable unlocked logind session and a working compositor connection.

## Records and coaching

Everything is stored on this laptop. The timeline records foreground app ID, active browser hostname when available, local timestamp and seconds. Website totals are a subset of app totals. The desktop discards window titles. The browser companion sends only the hostname for an active, focused, non-private web tab. `excluded_sites` omits selected hostnames from tracking. Pausing tracking leaves the timer and blocker available. SQLite history is in `~/.local/share/focusdesk/history.sqlite`. The dashboard can delete activity and session records.

Use the dashboard to mark progress, energy and the next step. The next session with the same task can show the saved step. The weekly report uses local totals and repeated completed targets to suggest a focus window. Outside focus, an hour of observed activity triggers a stretch reminder. COSMIC reports idle after three minutes without input. Quiet reading or paper work can appear as idle. Use **Mark latest idle stretch as paper work** after a whiteboard session. Changes in fatigue or burnout cannot be inferred from desktop time alone.

## Recovery, verification and removal

- **Release now:** use **Emergency stop** in the panel or run `focusdesk release`. The root service independently releases its owned hosts entries at expiry. If the desktop crashes the system hostname lease still expires. A hard reboot clears the stale entries when the service starts again.
- **Admin recovery:** `sudo systemctl stop focusdesk-guard.service`. Its cleanup removes only Focusdesk-tagged hosts lines. If systemd failed to run cleanup, run `sudo /usr/bin/python3 -I /usr/local/lib/focusdesk/guard.py clean` after stopping the service. Restart it with `sudo systemctl start focusdesk-guard.service`.
- **Diagnostics:** `systemctl --user status focusdesk`, `systemctl status focusdesk-guard` and `journalctl --user -u focusdesk -b`. Dashboard shows app ID and browser connection count. If the desktop reports missing app access or a browser disconnects, hostname rules remain a limited fallback.
- **Uninstall:** run `bash uninstall.sh` from the extracted folder. Remove the shortcut and browser companion in their settings. Personal history and settings are retained until you delete them.
- **Implementation:** GTK layer-shell overlay, StatusNotifierItem via Ayatana, COSMIC toplevel v1, Wayland idle-notify, native browser messaging, SQLite and a root-owned Unix socket service. This build uses COSMIC protocol events directly so app time and minimization share the same window ID. It does not require a separate ActivityWatch installation. Protocol reference: https://github.com/pop-os/cosmic-protocols
