#!/usr/bin/python3
import datetime as dt
import fcntl
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from core import (
    BASE,
    CONF,
    DATA,
    RUN,
    completed_sessions_today,
    config,
    due,
    friendly_app,
    guard,
    latest_note_for_task,
    matches,
    read,
    setup,
    slot_identifier,
    write,
)
from cosmic import Desktop

Gtk = Gdk = GLib = cairo = None
APP_CSS = DashboardWindow = overlay = None


def _ensure_gui():
    global Gtk, Gdk, GLib, cairo, APP_CSS, DashboardWindow, overlay
    if Gtk is not None:
        return
    import cairo as _cairo
    import gi

    gi.require_version('Gtk', '3.0')
    gi.require_version('Gdk', '3.0')
    from gi.repository import Gtk as _Gtk, Gdk as _Gdk, GLib as _GLib
    from ui import APP_CSS as _APP_CSS, DashboardWindow as _DashboardWindow, overlay as _overlay

    cairo = _cairo
    Gtk, Gdk, GLib = _Gtk, _Gdk, _GLib
    APP_CSS, DashboardWindow, overlay = _APP_CSS, _DashboardWindow, _overlay


class App:
    def __init__(self):
        _ensure_gui()
        self.db = setup()
        self.lock = open(RUN / 'app.lock', 'a')
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self._cleanup_tray_icons()
        try:
            self.cfg = config()
        except (ValueError, KeyError, TypeError, OSError):
            self.cfg = BASE | {'schedule': []}
            overlay(
                'Invalid settings',
                'Fix settings.json. Automatic starts are paused until a valid edit is saved.',
            )
        self.cfgstamp = self._settings_mtime()
        self.state = read(DATA / 'session.json', {})
        self.settings = read(CONF / 'preferences.json', {})
        self.desktop = None
        self.cosmic_error = ''
        self.window = None
        self.unbroken = 0
        self.last_sample = time.time()
        self.last_tick = time.time()
        self.previous_minute = ''
        self.guard_ok = self.state.get('phase') == 'focus'
        self.last_guard = 0
        self.last_icon = None
        self.tray_slot = 0
        self.tray = None
        self.pause_menu_item = None
        self.degraded = False
        self.snoozed = {}
        self._last_minimize_toast = {}
        self._last_ui_sec = 0
        self._last_status_write = 0

        self.cmd = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        (RUN / 'command').unlink(missing_ok=True)
        self.cmd.bind(str(RUN / 'command'))
        self.cmd.setblocking(False)

        self.style()
        self.panel()
        self.publish()
        self.observe()
        GLib.timeout_add(500, self.tick)

    def _settings_mtime(self):
        try:
            return (CONF / 'settings.json').stat().st_mtime_ns
        except OSError:
            return 0

    def _cleanup_tray_icons(self):
        for pattern in ('focus-*.png', 'break-*.png', 'tray-*.png'):
            for path in RUN.glob(pattern):
                path.unlink(missing_ok=True)

    def style(self):
        css = Gtk.CssProvider()
        css.load_from_data(APP_CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def panel(self):
        gi.require_version('AyatanaAppIndicator3', '0.1')
        from gi.repository import AyatanaAppIndicator3 as AI

        self.tray = AI.Indicator.new(
            'focusdesk', 'appointment-soon', AI.IndicatorCategory.APPLICATION_STATUS
        )
        menu = Gtk.Menu()
        items = [
            ('Open Focusdesk', self.dashboard),
            ('Start focus', self.start),
            ('Emergency stop', self.stop),
        ]
        for caption, fn in items:
            item = Gtk.MenuItem(label=caption)
            item.connect('activate', lambda _, fn=fn: fn())
            menu.append(item)
        pause_label = 'Resume tracking' if self.settings.get('paused') else 'Pause tracking'
        self.pause_menu_item = Gtk.MenuItem(label=pause_label)
        self.pause_menu_item.connect('activate', lambda *_: self.toggle_pause())
        menu.append(self.pause_menu_item)
        menu.show_all()
        self.tray.set_menu(menu)
        self.tray.set_status(AI.IndicatorStatus.ACTIVE)

    def icon(self, phase, sec):
        key = (phase, sec)
        if key == self.last_icon:
            return
        self.last_icon = key
        label = f'{sec // 60:02d}:{sec % 60:02d}'
        if phase == 'ready':
            self.tray.set_icon_full('appointment-soon', 'Focusdesk ready')
            self.tray.set_label('', '')
            return
        # Rotate two filenames so Ayatana reloads the icon without leaking PNGs in tmpfs.
        self.tray_slot ^= 1
        path = RUN / f'tray-{self.tray_slot}.png'
        img = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
        c = cairo.Context(img)
        c.set_source_rgb(*((0.18, 0.72, 0.52) if phase == 'focus' else (0.24, 0.51, 0.84)))
        c.paint()
        c.set_source_rgb(0.08, 0.14, 0.12)
        c.rectangle(0, 0, 64, 4)
        c.fill()
        c.set_source_rgb(1, 1, 1)
        c.select_font_face('monospace', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        c.set_font_size(31)
        for y, t in ((30, str(sec // 60).zfill(2)), (58, str(sec % 60).zfill(2))):
            c.move_to((64 - c.text_extents(t).width) / 2, y)
            c.show_text(t)
        img.write_to_png(str(path))
        self.tray.set_icon_full(str(path), phase + ' ' + label)
        self.tray.set_label(label, '00:00')

    def observe(self):
        try:
            idle_ms = self.cfg.get('idle_minutes', 3) * 60000
            self.desktop = Desktop(idle_ms=idle_ms)
            self.cosmic_error = ''

            def pump(*_):
                try:
                    self.desktop.read()
                    return True
                except (ValueError, OSError) as e:
                    self.cosmic_error = str(e)
                    try:
                        self.desktop.sock.close()
                    except OSError:
                        pass
                    self.desktop = None
                    GLib.timeout_add_seconds(5, self.observe)
                    return False

            GLib.io_add_watch(self.desktop.sock.fileno(), GLib.IO_IN | GLib.IO_HUP, pump)
        except (KeyError, OSError) as e:
            self.cosmic_error = f'Missing environment/socket: {e}'
            GLib.timeout_add_seconds(5, self.observe)
        return False

    def reconnect_desktop(self):
        if self.desktop:
            try:
                self.desktop.sock.close()
            except OSError:
                pass
            self.desktop = None
        self.observe()

    def save(self):
        write(DATA / 'session.json', self.state)
        self.publish()
        self.refresh_dashboard()

    def publish(self):
        active = self.state.get('phase') == 'focus'
        snap = {
            'profile': self.state['profile'] if active else 'off',
            'end': self.state['end'] if active else 0,
            'domains': self.state.get('domains', []) if active else [],
            'blocked_sites': self.cfg.get('blocked_sites', []),
            'allowed_sites': self.cfg['allowed_sites'],
            'excluded_sites': self.cfg['excluded_sites'],
            'paused': self.settings.get('paused', False),
            'task': self.state.get('task', '') if active else '',
        }
        write(RUN / 'web.json', snap)
        self._write_status()

    def _write_status(self):
        now = time.time()
        self._last_status_write = now
        phase = self.state.get('phase', 'ready')
        end = self.state.get('end', 0)
        status = {
            'phase': phase,
            'remaining_seconds': max(0, int(end - now)) if phase in ('focus', 'break') else 0,
            'task': self.state.get('task', self.cfg['task']),
            'profile': self.state.get('profile', self.cfg['profile']),
            'paused': self.settings.get('paused', False),
            'browsers': len(self.clients()),
            'cosmic_ready': bool(self.desktop and self.desktop.ready),
            'foreground': self.desktop.app if self.desktop else '',
            'updated_at': int(now),
        }
        write(RUN / 'status.json', status)

    def clients(self):
        now = time.time()
        rows = []
        for f in RUN.glob('browser-*'):
            try:
                b = read(f, {})
                if 0 <= now - b.get('at', 0) < 8:
                    rows.append(b)
            except (ValueError, OSError):
                pass
        return rows

    def start(self, slot=None, overrides=None):
        if getattr(self, 'starting', False):
            return
        if self.state.get('phase') == 'focus':
            overlay('Focus is active', self.state['task'])
            return
        slot = slot or {}
        overrides = overrides or {}
        profile = overrides.get('profile', slot.get('profile', self.cfg['profile']))
        minutes = overrides.get('minutes', slot.get('minutes', self.cfg['minutes']))
        task = overrides.get('task', slot.get('task', self.cfg['task']))
        if profile == 'closed' and not (
            self.desktop and self.desktop.ready and self.desktop.can_minimize and self.clients()
        ):
            overlay(
                'Closed work needs setup',
                'Connect the browser extension and enable COSMIC window access first (see Setup & Health).',
            )
            return
        self.starting = True
        w = overlay('Entering focus', 'Applying the ' + profile + ' profile…', duration=4)

        def apply():
            try:
                reply = guard('start', minutes)
                now = int(time.time())
                carry = latest_note_for_task(self.db, task, before_ts=now)
                self.state = dict(
                    phase='focus',
                    start=now,
                    end=reply['end'],
                    profile=profile,
                    domains=reply['domains'],
                    task=task,
                    extended=False,
                    carry_note=carry,
                )
                self.db.execute(
                    "INSERT OR REPLACE INTO sessions(start, finish, task, profile, planned_minutes, status) VALUES(?,?,?,?,?,'active')",
                    (now, reply['end'], task, profile, minutes),
                )
                self.db.commit()
                self.guard_ok = True
                self.save()
                msg = task + ('\nNext step: ' + carry if carry else '')
                if not self.clients():
                    msg += '\nBrowser extension offline. Only exact system host rules apply.'
                if not self.desktop or not self.desktop.can_minimize:
                    msg += '\nApp minimization unavailable.'
                overlay('Focus started', msg)
            except (OSError, ValueError) as e:
                overlay('Focus could not start', str(e))
            finally:
                self.starting = False
                w.destroy()
            return False

        GLib.idle_add(apply)

    def extend_focus(self, minutes=5):
        if self.state.get('phase') != 'focus':
            return
        try:
            reply = guard('extend', minutes)
        except (OSError, ValueError) as e:
            overlay('Could not extend focus', str(e))
            return
        self.state['end'] = reply['end']
        self.state['domains'] = reply['domains']
        self.db.execute('UPDATE sessions SET finish=? WHERE start=?', (reply['end'], self.state['start']))
        self.db.commit()
        self.save()
        overlay('Focus extended', f'Added {minutes} minutes to your current session.', duration=4)

    def finish_early(self):
        if self.state.get('phase') != 'focus':
            return
        try:
            guard('stop')
        except (OSError, ValueError) as e:
            overlay('Check the blocking service', str(e))
            return
        now = time.time()
        self.db.execute(
            "UPDATE sessions SET finish=?, status='completed' WHERE start=?",
            (int(now), self.state['start']),
        )
        self.db.commit()
        self.rest(now)

    def stop(self):
        try:
            guard('stop')
        except (OSError, ValueError) as e:
            overlay('Check the blocking service', str(e))
            return
        if self.state.get('phase') == 'focus':
            self.db.execute(
                "UPDATE sessions SET finish=?, status='stopped' WHERE start=?",
                (int(time.time()), self.state['start']),
            )
            self.db.commit()
        self.state = {}
        self.save()
        overlay('Session ended', 'Your focus rules have been released.')

    def rest(self, now):
        if self.state.get('start'):
            self.db.execute(
                "UPDATE sessions SET status='completed' WHERE start=? AND status!='stopped'",
                (self.state['start'],),
            )
            self.db.commit()
        n, _ = completed_sessions_today(self.db)
        long_break = bool(n and n % 4 == 0)
        minutes = self.cfg['break_minutes'] * (3 if long_break else 1)
        self.state.update(
            phase='break',
            end=int(now) + minutes * 60,
            break_total=minutes * 60,
            long_break=long_break,
        )
        self.save()
        actions = [('Open dashboard', self.dashboard)]
        if not self.state.get('extended'):
            actions.append(('Finish step · 5 min', self.extend))
        overlay(
            'Time for a break',
            f'Step away for {minutes} minutes. You can record progress in the dashboard.',
            actions,
            18,
        )

    def extend(self):
        if self.state.get('phase') != 'break' or self.state.get('extended'):
            return
        try:
            reply = guard('start', 5)
        except (OSError, ValueError) as e:
            overlay('Extension unavailable', str(e))
            return
        self.state.update(phase='focus', end=reply['end'], extended=True, domains=reply['domains'])
        self.db.execute(
            "UPDATE sessions SET finish=?, status='active' WHERE start=?",
            (reply['end'], self.state['start']),
        )
        self.db.commit()
        self.save()

    def skip_break(self):
        if self.state.get('phase') == 'break':
            self.clear()

    def start_after_break(self):
        if self.state.get('phase') == 'break':
            self.clear()
        self.start()

    def toggle_pause(self, paused=None):
        new_val = (not self.settings.get('paused', False)) if paused is None else bool(paused)
        self.settings['paused'] = new_val
        write(CONF / 'preferences.json', self.settings)
        if self.pause_menu_item:
            self.pause_menu_item.set_label('Resume tracking' if new_val else 'Pause tracking')
        self.publish()
        self.refresh_dashboard()

    def update_session(self, start_ts, outcome=None, note=None, fatigue=None):
        clauses, params = [], []
        if outcome is not None:
            clauses.append('outcome=?')
            params.append(outcome)
        if note is not None:
            clauses.append('note=?')
            params.append(note)
        if fatigue is not None:
            clauses.append('fatigue=?')
            params.append(fatigue)
        if not clauses:
            return
        params.append(start_ts)
        self.db.execute(f"UPDATE sessions SET {', '.join(clauses)} WHERE start=?", params)
        self.db.commit()
        self.refresh_dashboard()

    def update_config(self, updater):
        try:
            data = config()
            updater(data)
            write(CONF / 'settings.json', data)
            self.cfg = config()
            self.cfgstamp = self._settings_mtime()
            self.publish()
            self.refresh_dashboard()
        except (ValueError, KeyError, TypeError, OSError) as e:
            overlay('Settings error', str(e))

    def modify_list_rule(self, key, value, remove=False):
        value = value.strip()
        if not value:
            return

        def apply(data):
            current = list(data.get(key, []))
            if remove:
                data[key] = [x for x in current if x.casefold() != value.casefold()]
            elif not matches(value, current):
                current.append(value)
                data[key] = current

        self.update_config(apply)

    def sample(self, now):
        delta = int(now - self.last_sample)
        if 0 <= delta < 5:
            return
        self.last_sample = now
        if self.settings.get('paused') or not 1 <= delta <= 15 or not self.desktop:
            self.unbroken = 0
            return
        app = self.desktop.app
        if self.desktop.idle:
            app = 'Idle'
            self.unbroken = 0
        elif app:
            self.unbroken += delta
        if not app:
            return
        host = ''
        for b in sorted(self.clients(), key=lambda r: r['at'], reverse=True):
            family = b.get('family')
            names = ('firefox', 'librewolf', 'zen') if family == 'firefox' else ('chrome', 'chromium', 'brave', 'vivaldi', 'edge')
            if b.get('host') and any(n in app.lower() for n in names):
                host = b['host']
                break
        self.db.execute('INSERT INTO activity VALUES(?,?,?,?)', (int(now) - delta, delta, app, host))
        self.db.commit()
        if self.unbroken >= 3600 and not self.state.get('phase'):
            overlay(
                'A moment away',
                'You have been active for about an hour. Stand up or look into the distance.',
            )
            self.unbroken = 0

    def slot_key(self, day, slot):
        ident = slot if isinstance(slot, str) else slot_identifier(slot)
        return day.isoformat() + '/' + ident

    def skip(self, key):
        self.db.execute('INSERT OR IGNORE INTO slots VALUES(?)', (key,))
        self.db.commit()

    def snooze_slot(self, key, slot, minutes=10):
        self.skip(key)
        self.snoozed[key] = (time.time() + minutes * 60, dict(slot))
        overlay('Session snoozed', f'Reminder scheduled again in {minutes} minutes.', duration=4)

    def schedule(self, now, gap):
        # Check snoozed triggers first
        now_ts = now.timestamp()
        for key, (trigger_ts, slot) in list(self.snoozed.items()):
            if now_ts >= trigger_ts:
                del self.snoozed[key]
                if now_ts - trigger_ts < 90 and not self.state.get('phase') and self.desktop and not self.desktop.idle and not locked():
                    self.start(slot)

        minute = now.strftime('%Y-%m-%d %H:%M')
        if minute == self.previous_minute:
            return
        self.previous_minute = minute

        for slot in self.cfg['schedule']:
            for offset in (2, 0):
                if not due(slot, now, offset):
                    continue
                key = self.slot_key((now + dt.timedelta(minutes=offset)).date(), slot)
                if self.db.execute('SELECT 1 FROM slots WHERE key=?', (key,)).fetchone():
                    continue
                if offset:
                    if not self.state.get('phase'):
                        overlay(
                            'Focus in two minutes',
                            slot.get('task', self.cfg['task']),
                            [
                                ('Start now', lambda k=key, s=slot: (self.skip(k), self.start(s))),
                                ('Snooze 10m', lambda k=key, s=slot: self.snooze_slot(k, s, 10)),
                                ('Skip today', lambda k=key: self.skip(k)),
                            ],
                            45,
                        )
                else:
                    self.skip(key)
                    if gap < 15 and not self.state.get('phase') and self.desktop and not self.desktop.idle and not locked():
                        self.start(slot)
                    break

    def _drain_commands(self):
        while True:
            try:
                cmd = self.cmd.recv(128).decode().strip()
            except BlockingIOError:
                break
            if cmd in ('dashboard', 'start', 'stop'):
                getattr(self, cmd)()
            elif cmd == 'pause':
                self.toggle_pause(True)
            elif cmd == 'resume':
                self.toggle_pause(False)
            elif cmd == 'toggle-pause':
                self.toggle_pause()

    def step(self):
        now = time.time()
        gap = now - self.last_tick
        self.last_tick = now

        stamp = self._settings_mtime()
        if stamp and stamp != self.cfgstamp:
            self.cfgstamp = stamp
            try:
                self.cfg = config()
                self.publish()
                self.refresh_dashboard()
            except (TypeError, KeyError, ValueError, OSError) as e:
                overlay('Settings need attention', str(e))

        self._drain_commands()

        phase = self.state.get('phase', 'ready')
        end = self.state.get('end', 0)
        if phase == 'focus' and (now - self.last_guard >= 4 or now >= end):
            self.last_guard = now
            try:
                s = guard()
                self.guard_ok = True
                if not s['end']:
                    if now >= end:
                        self.rest(now) if now - end < 120 else self.clear()
                    else:
                        self.clear()
                        overlay('Focus stopped', 'System rules were released.')
            except (OSError, ValueError):
                if self.guard_ok:
                    overlay(
                        'Blocking service unavailable',
                        'Check Focusdesk in the panel. System rules may still need recovery.',
                    )
                self.guard_ok = False
                if now >= end:
                    self.clear()
        elif phase == 'break' and now >= end:
            self.clear()
            if now - end < 120:
                overlay('Break complete', 'Ready for the next step?', [('Start focus', self.start)], 15)

        if self.state.get('phase') == 'focus' and self.state['profile'] == 'closed':
            missing = not (self.desktop and self.desktop.can_minimize and self.clients())
            if missing and not self.degraded:
                overlay(
                    'Closed work coverage reduced',
                    'Reconnect the browser companion or COSMIC desktop. The system hostname block is still timed.',
                )
            self.degraded = missing
        else:
            self.degraded = False

        if self.state.get('phase') == 'focus' and self.desktop and now < self.state['end']:
            app = self.desktop.app
            denied = matches(app, self.cfg['blocked_apps'])
            if self.state['profile'] == 'closed':
                denied = not matches(app, self.cfg['allowed_apps'])
            if app and denied and not matches(app, ['focusdesk', 'desk.py', 'org.focusdesk.desktop']):
                if self.desktop.minimize():
                    last_toast = self._last_minimize_toast.get(app, 0)
                    if now - last_toast >= 20:
                        self._last_minimize_toast[app] = now
                        overlay(
                            'Window minimized',
                            f'{friendly_app(app)} is restricted during {self.state["profile"]} mode.',
                            duration=4,
                        )

        self.icon(
            self.state.get('phase', 'ready'),
            max(0, int(self.state.get('end', 0) - now + 0.99)) if self.state.get('phase') else 0,
        )
        self.sample(now)
        self.schedule(dt.datetime.fromtimestamp(now), gap)

        if int(now) != self._last_ui_sec:
            self._last_ui_sec = int(now)
            if self.window:
                self.window.tick_update()
            if now - self._last_status_write >= 4:
                self._write_status()

    def clear(self):
        self.unbroken = 0
        self.state = {}
        self.save()

    def tick(self):
        try:
            self.step()
        except Exception as e:
            print('Focusdesk:', e, file=sys.stderr, flush=True)
        return True

    def refresh_dashboard(self):
        if self.window:
            self.window.refresh_all()

    def dashboard(self):
        if self.window:
            self.window.refresh_all()
            self.window.present()
            return
        self.window = DashboardWindow(self)
        self.window.connect('destroy', lambda *_: setattr(self, 'window', None))
        self.window.present()


def locked():
    sid = os.environ.get('XDG_SESSION_ID')
    try:
        if not sid:
            reply = subprocess.run(
                ['loginctl', 'show-user', str(os.getuid()), '-p', 'Display', '--value'],
                capture_output=True,
                text=True,
                timeout=1,
            )
            sid = reply.stdout.strip()
            if not sid:
                return True
        reply = subprocess.run(
            ['loginctl', 'show-session', sid, '-p', 'LockedHint', '--value'],
            capture_output=True,
            text=True,
            timeout=1,
        )
        return reply.returncode != 0 or reply.stdout.strip() != 'no'
    except (OSError, subprocess.TimeoutExpired):
        return True


def _print_status():
    st = read(RUN / 'status.json', {})
    if not st:
        print('Focusdesk daemon is not running (no live status found).')
        return 1
    rem = st.get('remaining_seconds', 0)
    clock = f'{rem // 60:02d}:{rem % 60:02d}'
    print(f"Phase:    {st.get('phase', 'ready')} ({clock})")
    print(f"Profile:  {st.get('profile', 'research')}")
    print(f"Task:     {st.get('task', '')}")
    print(f"Tracking: {'paused' if st.get('paused') else 'active'}")
    print(f"Browsers: {st.get('browsers', 0)}")
    print(f"COSMIC:   {'connected' if st.get('cosmic_ready') else 'unavailable'}")
    return 0


def _send_daemon_cmd(cmd):
    sock_path = RUN / 'command'
    if not sock_path.exists():
        print(
            'Focusdesk daemon is not running. Start it with: systemctl --user start focusdesk.service',
            file=sys.stderr,
        )
        return 1
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(cmd.encode(), str(sock_path))
        return 0
    except OSError as e:
        print(
            f'Could not reach Focusdesk daemon ({e}). Try: systemctl --user restart focusdesk.service',
            file=sys.stderr,
        )
        return 1


def main():
    os.umask(0o077)
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'dashboard'
    if cmd in ('-h', '--help', 'help'):
        print(
            'Usage: focusdesk [dashboard|start|stop|pause|resume|toggle-pause|status|release|daemon]'
        )
        return
    if cmd == 'release':
        print(guard('stop'))
        return
    if cmd == 'status':
        raise SystemExit(_print_status())
    if cmd in ('dashboard', 'start', 'stop', 'pause', 'resume', 'toggle-pause'):
        raise SystemExit(_send_daemon_cmd(cmd))
    if cmd != 'daemon':
        print(f'Unknown command: {cmd}. Run focusdesk --help for usage.', file=sys.stderr)
        raise SystemExit(2)
    _ensure_gui()
    GLib.set_prgname('focusdesk')
    app = App()
    Gtk.main()


if __name__ == '__main__':
    main()
