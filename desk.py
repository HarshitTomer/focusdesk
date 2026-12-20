#!/usr/bin/python3
import datetime as dt
import fcntl
import json
import math
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import worklog
import planning
import planner
import goals
import academics
import agenda
import routines
import version

from core import (
    BASE,
    BROWSER_APPS,
    BREAK_THRESHOLD_MINUTES,
    MAX_FOCUS_MINUTES,
    CONF,
    DATA,
    RUN,
    add_park_item,
    add_subtask,
    clear_done_subtasks,
    config,
    delete_park_item,
    delete_subtask,
    due,
    friendly_app,
    guard,
    is_focusdesk,
    list_subtasks,
    matches,
    read,
    record_event,
    setup,
    slot_identifier,
    toggle_park_item,
    toggle_subtask,
    validate_config,
    write,
)
from cosmic import Desktop

gi = Gtk = Gdk = GLib = cairo = None
install_style = DashboardWindow = overlay = dismiss_popup = None


def _ensure_gui():
    global gi, Gtk, Gdk, GLib, cairo, install_style, DashboardWindow, overlay, dismiss_popup
    if Gtk is not None:
        return
    import cairo as _cairo
    import gi as _gi

    _gi.require_version('Gtk', '3.0')
    _gi.require_version('Gdk', '3.0')
    from gi.repository import Gtk as _Gtk, Gdk as _Gdk, GLib as _GLib
    from ui import install_style as _install_style, DashboardWindow as _DashboardWindow, overlay as _overlay, dismiss_popup as _dismiss_popup

    gi = _gi
    cairo = _cairo
    Gtk, Gdk, GLib = _Gtk, _Gdk, _GLib
    install_style, DashboardWindow, overlay, dismiss_popup = _install_style, _DashboardWindow, _overlay, _dismiss_popup


class App:
    def __init__(
        self,
        conf_dir=None,
        data_dir=None,
        run_dir=None,
        guard_fn=None,
        enable_tray=True,
        enable_desktop=True,
        enable_timer=True,
    ):
        _ensure_gui()
        self.conf_dir = Path(conf_dir) if conf_dir is not None else CONF
        self.data_dir = Path(data_dir) if data_dir is not None else DATA
        self.run_dir = Path(run_dir) if run_dir is not None else RUN
        self._guard = guard_fn or guard
        self.db = setup(data_dir=self.data_dir, conf_dir=self.conf_dir, run_dir=self.run_dir)
        self.lock = open(self.run_dir / 'app.lock', 'a')
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self._cleanup_tray_icons()
        try:
            self.cfg = config(self.conf_dir)
        except (ValueError, KeyError, TypeError, OSError):
            self.cfg = BASE | {'schedule': []}
            self._protection_alert_until = time.time() + 7
            overlay(
                'Invalid settings',
                'Fix settings.json. Automatic starts are paused until a valid edit is saved.',
            )
        else:
            self._protection_alert_until = 0
        self.cfgstamp = self._settings_mtime()
        self.last_config_error = ''
        self.state = {}
        self.settings = read(self.conf_dir / 'preferences.json', {})
        if not isinstance(self.settings, dict):
            self.settings = {}
        self.desktop = None
        self.cosmic_error = ''
        self.window = None
        self.unbroken = 0
        self.last_sample = time.time()
        self.last_tick = time.time()
        self.previous_minute = ''
        self.starting = False
        self._acting_keys = set()
        self._starting_keys = set()
        self.guard_ok = False
        self.last_guard = 0
        self.last_icon = None
        self.timer_menu_item = None
        self.mini_timer = None
        self.intervention = None
        self._swept_app = None
        self.tray = None
        self.pause_menu_item = None
        self.degraded = False
        self.resume_id = None
        self.recovered_id = None
        self._recovery_status_hb = None
        self._needs_guard_reconcile = False
        self._last_missed_check = 0
        self._reminder_until = 0
        self._last_nudge = 0
        self.cue_menu_item = None
        self._last_minimize_toast = {}
        self._last_ui_sec = 0
        self._last_status_write = 0
        self._halfway_sent_for = 0
        self._winddown_sent_for = 0
        self._break_ended_at = 0
        self._switch_log = []
        self._last_ctx = ('', '')
        self._last_drift_toast = 0

        self._queued_start = None
        self.recent_finish = None
        self._recover()

        self.cmd = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        (self.run_dir / 'command').unlink(missing_ok=True)
        self.cmd.bind(str(self.run_dir / 'command'))
        self.cmd.setblocking(False)

        self.style()
        if enable_tray:
            self.panel()
        self.publish()
        if enable_desktop:
            self.observe()
        if enable_timer:
            locked()  # Warm the asynchronous logind cache.
            GLib.timeout_add(500, self.tick)

    def is_starting_key(self, key):
        return key in self._starting_keys

    def _eligible_work(self, work_id):
        if work_id is None or isinstance(work_id, bool) or not isinstance(work_id, int):
            return None
        work = worklog.get(self.db, work_id)
        if not work or work['archived'] or work.get('outcome') == 'Done' or (work.get('waiting_on') or '').strip():
            return None
        if work.get('course_id') and (academics.get_course(self.db, work['course_id']) or {}).get('archived'):
            return None
        if work.get('source') == 'study' or self.db.execute(
            'SELECT 1 FROM study_days WHERE work_id=?', (work_id,)
        ).fetchone():
            return None
        return work

    def _last_heartbeat(self, row, raw_state=None, status_snap=None, now=None):
        now_ts = int(time.time() if now is None else now)
        start = int(row['start'])
        planned_finish = int(row['finish'] or start)
        upper = min(planned_finish, now_ts) if planned_finish >= start else now_ts
        candidates = [start]

        if isinstance(raw_state, dict) and raw_state.get('start') == start:
            hb = raw_state.get('heartbeat')
            if isinstance(hb, (int, float)) and not isinstance(hb, bool) and start <= hb <= now_ts:
                candidates.append(int(hb))

        if isinstance(status_snap, dict) and status_snap.get('guard_ok', True) is not False:
            upd = status_snap.get('updated_at')
            if (
                status_snap.get('phase') == 'focus'
                and isinstance(upd, (int, float))
                and not isinstance(upd, bool)
                and start <= upd <= now_ts
            ):
                st_task = status_snap.get('task', '')
                if not st_task or st_task == row.get('task') or (
                    isinstance(raw_state, dict)
                    and raw_state.get('start') == start
                    and st_task == raw_state.get('task')
                ):
                    candidates.append(int(upd))

        act = self.db.execute(
            'SELECT max(stamp + seconds) FROM activity WHERE stamp >= ? AND stamp <= ?',
            (start, upper),
        ).fetchone()[0]
        if act is not None and start <= int(act):
            candidates.append(min(int(act), upper))

        tb = self.db.execute(
            'SELECT paused, resumed FROM timer_breaks WHERE session = ?',
            (start,),
        ).fetchone()
        if tb:
            for val in tb:
                if val is not None and start <= int(val) <= now_ts:
                    candidates.append(int(val))

        for paused, resumed in self.db.execute(
            'SELECT paused, resumed FROM focus_pauses WHERE session = ?',
            (start,),
        ).fetchall():
            for val in (paused, resumed):
                if val is not None and start <= int(val) <= now_ts:
                    candidates.append(int(val))

        return min(upper, max(candidates))

    def _latest_session_start(self):
        row = self.db.execute('SELECT max(start) FROM sessions').fetchone()
        return row[0] if row else None

    def _set_protection_alert(self, duration=7):
        self._protection_alert_until = max(self._protection_alert_until, time.time() + duration)

    def _finalize_other_active_rows(self, keep_start, now, raw_state=None, status_snap=None):
        others = worklog.rows(
            self.db,
            "SELECT * FROM sessions WHERE status='active' AND start!=? ORDER BY start DESC",
            (keep_start,),
        )
        for row in others:
            self._finalize_active_row(row, self._last_heartbeat(row, raw_state, status_snap, now), now)

    def _finalize_active_row(self, row, finish_cap, now):
        start = int(row['start'])
        planned_finish = int(row['finish'] or start)
        cap = min(int(now), int(finish_cap))
        effective_finish = max(start, min(planned_finish, cap))
        status = 'completed' if planned_finish > start and effective_finish >= planned_finish else 'stopped'
        with self.db:
            self.db.execute(
                "UPDATE sessions SET finish=max(start,?), status=? WHERE start=? AND status='active'",
                (effective_finish, status, start),
            )

    def _build_focus_state(self, row, domains, raw_state, heartbeat):
        work = worklog.get(self.db, row.get('work_id')) if row.get('work_id') else None
        same_start = isinstance(raw_state, dict) and raw_state.get('start') == row['start']
        task = (work['task'] if work else row.get('task')) or self.cfg['task']
        profile = (work['profile'] if work else row.get('profile')) or self.cfg['profile']
        if work:
            carry = work['action']
        elif same_start:
            carry = raw_state.get('carry_note', '')
        else:
            carry = row.get('note', '') or ''
        extension = self.db.execute('SELECT resumed FROM timer_breaks WHERE session=?', (row['start'],)).fetchone()
        origin = extension[0] if extension else row['start']
        held = self.db.execute(
            'SELECT coalesce(sum(resumed-paused),0) FROM focus_pauses WHERE session=? AND paused>=?',
            (row['start'], origin)).fetchone()[0]
        redirects = (
            raw_state.get('redirects', 0)
            if same_start
            and isinstance(raw_state.get('redirects'), int)
            and not isinstance(raw_state.get('redirects'), bool)
            else 0
        )
        return {
            'phase': 'focus',
            'start': row['start'],
            'end': row['finish'],
            'profile': profile,
            'domains': list(domains or []),
            'task': task,
            'work_id': row.get('work_id'),
            'extended': bool(extension),
            'clock_start': origin + held,
            'carry_note': carry,
            'redirects': redirects,
            'heartbeat': heartbeat,
        }

    def _guard_reply(self, op='status', amount=None):
        # A missing lease is an outage. Only an explicit zero means released.
        if op == 'status':
            reply = self._guard()
        elif op == 'stop':
            reply = self._guard('stop')
        else:
            reply = self._guard(op, amount)
        if not isinstance(reply, dict) or type(reply.get('end')) is not int or reply['end'] < 0:
            raise ValueError('Invalid blocking service lease.')
        domains = reply.get('domains')
        if not isinstance(domains, list) or not all(isinstance(d, str) for d in domains):
            raise ValueError('Invalid blocking service rules.')
        if op == 'stop' and reply['end'] > time.time():
            raise ValueError('The blocking service did not release its lease.')
        if op in ('start', 'resume', 'extend') and reply['end'] <= time.time():
            raise ValueError('The guard did not start a new lease.')
        return reply

    def _recover(self):
        """Reconcile durable work IDs with the guard without ever acquiring a lease."""
        now = int(time.time())
        path = self.data_dir / 'session.json'
        raw = read(path, {})
        if not isinstance(raw, dict):
            raw = {}
        snapshot = read(self.run_dir / 'status.json', {})
        active = worklog.rows(self.db, "SELECT * FROM sessions WHERE status='active' ORDER BY start DESC")
        # Check durable evidence before recovery can finalize a session or return early.
        stranded = worklog.rows(self.db, "SELECT * FROM appointments WHERE decision='requested'")
        for appt in stranded:
            end = appt['due'] + 60 * agenda.appointment_minutes(self.db, appt, self.cfg['minutes'])
            if not any(row['work_id'] == appt['work_id'] and appt['due'] <= row['start'] < end
                       for row in active):
                worklog.decide_if(self.db, appt['key'], 'held',
                                  expected_decision='requested', expected_due=appt['due'])
        try:
            guard_state = self._guard_reply()
        except (OSError, ValueError):
            guard_state = None

        self.resume_id = worklog.resume_candidate(self.db)
        # A held attempt deliberately has no lease. Its open interval is
        # durable even if session.json was lost or its original end passed.
        if active:
            row = active[0]
            pause = self.db.execute(
                'SELECT paused FROM focus_pauses WHERE session=? AND resumed IS NULL', (row['start'],)
            ).fetchone()
            if pause:
                for older in active[1:]:
                    self._finalize_active_row(older, self._last_heartbeat(older, raw, snapshot, now), now)
                self.state = self._build_focus_state(row, [], raw, pause[0])
                self.state.update(phase='paused', paused_at=pause[0])
                self.guard_ok = bool(guard_state and not guard_state.get('end'))
                write(path, self.state)
                return
        if active and not isinstance(guard_state, dict):
            # The service may still be starting. Preserve the last evidence of
            # work until its reply, even if the daemon rewrites status.json.
            row = active[0]
            heartbeat = self._last_heartbeat(row, raw, snapshot, now)
            domains = raw.get('domains') if raw.get('start') == row['start'] else None
            self._needs_guard_reconcile = True
            self._recovery_status_hb = heartbeat
            self.state = self._build_focus_state(row, domains if isinstance(domains, list) else [], raw, heartbeat)
            return

        if active:
            end = guard_state['end']
            match = next((r for r in active if r['finish'] == end and end and
                          end > now and r['start'] <= now + 5), None)
            for row in active:
                if row != match:
                    self._finalize_active_row(row, self._last_heartbeat(row, raw, snapshot, now), now)
            if match:
                self.state = self._build_focus_state(match, guard_state.get('domains'), raw, now)
                self.guard_ok = True
            work = self._eligible_work((match or active[0])['work_id'])
            if work:
                self.resume_id = work['id']
                if not match:
                    self.recovered_id = work['id']
        elif raw.get('phase') == 'break':
            # A break is meaningful only for an actual completed attempt.
            end = raw.get('end')
            start = raw.get('start')
            if type(start) is int and type(end) is int and 0 < end - now <= 7200:
                rows = worklog.rows(self.db, "SELECT * FROM sessions WHERE start=? AND status='completed'", (start,))
                if rows:
                    self.state = self._build_focus_state(rows[0], [], raw, start)
                    self.state.update(phase='break', end=end, long_break=bool(raw.get('long_break')),
                                      break_total=max(1, end - (rows[0]['finish'] or start)))
            work = self._eligible_work(self.state.get('work_id', raw.get('work_id')))
            if work:
                self.resume_id = work['id']

        if raw != self.state:
            write(path, self.state)

    def dismiss_recovery(self):
        """Safely clear the quiet recovery prompt without modifying history or guard."""
        self.recovered_id = None
        self.refresh_dashboard()

    def _settings_mtime(self):
        try:
            return (self.conf_dir / 'settings.json').stat().st_mtime_ns
        except OSError:
            return 0

    def _cleanup_tray_icons(self):
        for pattern in ('focus-*.png', 'break-*.png', 'tray-*.png'):
            for path in self.run_dir.glob(pattern):
                path.unlink(missing_ok=True)

    def style(self):
        if Gdk.Screen.get_default() is None:
            return
        Gtk.Window.set_default_icon_from_file(str(version.ICON))
        install_style(self.cfg.get('theme', 'system'))

    def panel(self):
        gi.require_version('AyatanaAppIndicator3', '0.1')
        from gi.repository import AyatanaAppIndicator3 as AI

        self.tray = AI.Indicator.new(
            'focusdesk', str(version.ICON), AI.IndicatorCategory.APPLICATION_STATUS
        )
        menu = Gtk.Menu()
        self.timer_menu_item = Gtk.MenuItem(label='Ready')
        self.timer_menu_item.set_sensitive(False)
        menu.append(self.timer_menu_item)
        self.cue_menu_item = Gtk.MenuItem(label=self.cue()[:65])
        self.cue_menu_item.set_sensitive(False)
        menu.append(self.cue_menu_item)
        items = [
            (f'Open Focusdesk  ·  v{version.VERSION}', self.dashboard, None),
            ('Plan my day', self._show_day, None),
            ('Start focus', self.start, 'ready'),
            ('Start Next Up · Fit available time', self.start_next, 'ready'),
            ('Start 10 min', lambda: self.start(overrides={'minutes': 10}), 'ready'),
            ('Pause focus', self.pause_focus, 'focus'),
            ('Resume focus', self.resume_focus, 'paused'),
            ('Extend focus · 5 min', self.extend_focus, 'focus'),
            ('Finish session', self.finish_early, 'session'),
            ('Finish and take a break', lambda: self.finish_early(take_break=True), 'session'),
            ('End break', self.skip_break, 'break'),
            ('Park a thought…', self._park_from_panel, None),
            ('Emergency stop', self.stop, 'session'),
        ]
        self.panel_actions = []
        for caption, fn, phase in items:
            item = Gtk.MenuItem(label=caption)
            item.connect('activate', lambda _, fn=fn: fn())
            menu.append(item)
            if phase:
                self.panel_actions.append((item, phase))
        self.pill_item = Gtk.CheckMenuItem(label='Floating timer during focus and breaks')
        self.pill_item.set_active(bool(self.settings.get('mini_timer')))
        self.pill_item.connect('toggled', self._toggle_timer)
        menu.append(self.pill_item)
        pause_label = 'Resume tracking' if self.settings.get('paused') else 'Pause tracking'
        self.pause_menu_item = Gtk.MenuItem(label=pause_label)
        self.pause_menu_item.connect('activate', lambda *_: self.toggle_pause())
        menu.append(self.pause_menu_item)
        menu.show_all()
        self.tray.set_menu(menu)
        self.tray.set_status(AI.IndicatorStatus.ACTIVE)
        self._update_timer()

    def _park_from_panel(self):
        self._show_focus()
        self.window._focus_park_entry()

    def _toggle_timer(self, item):
        self.settings['mini_timer'] = item.get_active()
        write(self.conf_dir / 'preferences.json', self.settings)
        self.last_icon = None
        self._update_timer()

    def _update_timer(self):
        self.icon(self.state.get('phase', 'ready'), self.remaining_seconds())

    def remaining_seconds(self):
        now = self.state.get('paused_at', int(time.time()))
        return max(0, int(self.state.get('end', 0) - now))

    def icon(self, phase, sec):
        task = self.state.get('task', '')
        key = (phase, sec, task)
        if not self.tray or self.last_icon == key:
            return
        changed = not self.last_icon or self.last_icon[0] != phase
        self.last_icon = key
        label = f'{sec // 60:02d}:{sec % 60:02d}' if phase != 'ready' else ''
        text = f'{phase.title()}  {label}'.strip()
        self.tray.set_label('Ⅱ ' + label if phase == 'paused' else label, '000:00' if label else '')
        if self.timer_menu_item:
            self.timer_menu_item.set_label(text)
            if changed:
                for item, active_phase in self.panel_actions:
                    item.set_visible(phase == active_phase or
                                     (active_phase == 'session' and phase in ('focus', 'paused')))
                self.cue_menu_item.set_visible(phase != 'ready')
        if label and self.settings.get('mini_timer'):
            if not self.mini_timer:
                from ui import MiniTimer
                self.mini_timer = MiniTimer(self._show_focus, lambda: self.pill_item.set_active(False),
                                            self.toggle_focus_pause, self.skip_break)
            self.mini_timer.update_time(text, task, phase)
        elif self.mini_timer:
            self.mini_timer.destroy()
            self.mini_timer = None
        if not changed:
            return
        if phase == 'ready':
            self.tray.set_icon_full(str(version.ICON), 'Focusdesk ready')
            return
        # Small panel slots scale a whole bitmap down. Keep type in the panel
        # label and menu, and render just one high-contrast dot per phase.
        path = self.run_dir / f'tray-{phase}.png'
        if not path.exists():
            img = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
            c = cairo.Context(img)
            c.arc(32, 32, 21, 0, 2 * math.pi)
            colors = {'focus': (0.12, 0.72, 0.49), 'paused': (0.95, 0.64, 0.19), 'break': (0.24, 0.51, 0.84)}
            c.set_source_rgb(*colors[phase])
            c.fill_preserve()
            c.set_source_rgb(1, 1, 1)
            c.set_line_width(4)
            c.stroke()
            img.write_to_png(str(path))
        self.tray.set_icon_full(str(path), 'Focusdesk · ' + phase.title())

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

    def save(self, *, work_only=False):
        write(self.data_dir / 'session.json', self.state)
        self.publish()
        self._update_timer()
        self.refresh_dashboard(work_only=work_only)

    def cue(self):
        task = self.state.get('task', '')
        if not task:
            return ''
        if self.state.get('carry_note'):
            return self.state['carry_note']
        steps = list_subtasks(self.db, task, only_open=True, work_id=self.state.get('work_id'))
        return steps[0]['title'] if steps else task

    def advance(self):
        if self.state.get('carry_note'):
            if self.state.get('work_id'):
                self.update_work(self.state['work_id'], action='')
            else:
                self.update_session(self.state['start'], note='')
            return
        steps = list_subtasks(self.db, self.state['task'], only_open=True, work_id=self.state.get('work_id'))
        if steps:
            self.toggle_step(steps[0]['id'])

    def publish(self):
        active = self.state.get('phase') == 'focus'
        held = self.state.get('phase') == 'paused'
        active_task = self.state.get('task', '') if active or held else ''
        cue = self.cue()
        if self.cue_menu_item:
            self.cue_menu_item.set_label(cue[:65] or 'Ready')
        next_step = cue if active and cue != active_task else ''
        snap = {
            'profile': self.state.get('profile', self.cfg['profile']) if active else 'off',
            'end': self.state.get('end', 0) if active else 0,
            'domains': self.state.get('domains', []) if active else [],
            'blocked_sites': self.cfg.get('blocked_sites', []),
            'allowed_sites': self.cfg['allowed_sites'],
            'excluded_sites': self.cfg['excluded_sites'],
            'paused': self.settings.get('paused', False),
            'task': active_task,
            'next_step': next_step,
            'carry_note': self.state.get('carry_note', '') if active else '',
            'session': str(self.state.get('start', '')) if active or held else '',
            'focus_paused': held,
            'remaining_seconds': self.remaining_seconds() if held else 0,
        }
        write(self.run_dir / 'web.json', snap)
        self._write_status()

    def _write_status(self):
        now = time.time()
        self._last_status_write = now
        phase = self.state.get('phase', 'ready')
        status = {
            'version': version.VERSION,
            'build': version.BUILD,
            'phase': phase,
            'remaining_seconds': self.remaining_seconds(),
            'task': self.state.get('task', self.cfg['task']),
            'profile': self.state.get('profile', self.cfg['profile']),
            'paused': self.settings.get('paused', False),
            'browsers': len(self.clients()),
            'cosmic_ready': bool(self.desktop and self.desktop.ready),
            'foreground': self.desktop.app if self.desktop else '',
            'guard_ok': self.guard_ok,
            'updated_at': int(now),
        }
        write(self.run_dir / 'status.json', status)

    def clients(self):
        now = time.time()
        rows = []
        for f in self.run_dir.glob('browser-*'):
            try:
                b = read(f, {})
                if 0 <= now - b.get('at', 0) < 8:
                    rows.append(b)
            except (ValueError, OSError):
                pass
        return rows

    @property
    def quiet(self):
        return self.cfg.get('quiet_popups', BASE['quiet_popups'])

    @property
    def focus_overlays(self):
        return self.cfg.get('focus_overlays', BASE['focus_overlays'])

    def _open_setup(self):
        self.dashboard()
        self.window.notebook.set_current_page(4)

    def _restricted(self, app):
        if not app or is_focusdesk(app):
            return False
        if self.state['profile'] == 'closed':
            if self.cfg.get('minimize_browsers_in_closed', False) and matches(app, BROWSER_APPS):
                return True
            return not matches(app, self.cfg['allowed_apps'])
        return matches(app, self.cfg['blocked_apps'])

    def _enter_focus(self, minutes, *, automatic=False, notify=True, launch=False, carried_seconds=None):
        # web.json is already published. A dropped compositor socket must
        # never turn a live guard lease into a reported start failure.
        warnings = []
        self._swept_app = None
        if not self.clients():
            warnings.append('Browser offline. Only exact system host rules apply.')
        if not self.desktop or not self.desktop.ready or not self.desktop.can_minimize:
            warnings.append('App minimization unavailable.')
        elif hasattr(self.desktop, 'sweep'):
            try:
                swept = self.desktop.sweep(self._restricted)
                if self.desktop.app in (swept or ()):
                    self._swept_app = (self.desktop.app, time.monotonic() + 1.0)
            except OSError:
                warnings.append('Could not minimize open apps.')
        if self.cfg.get('hide_on_focus_start', True) and self.window and self.window.get_visible():
            self.window.hide()
        if not notify:
            return
        work = worklog.get(self.db, self.state['work_id'])
        launched = launch and work['open_on_start']
        error = self._launch_workspace(work) if launched else ''
        if not self.focus_overlays and self.quiet and not warnings and not automatic and not error:
            return
        wid = self.state['work_id']
        start = self.state['start']
        task = self.state['task']
        cue = self.cue()
        profile = 'Closed work' if self.state['profile'] == 'closed' else 'Research'
        actions = []

        def same_attempt():
            return (self.state.get('phase') in ('focus', 'paused') and not self.starting
                    and self.state.get('start') == start and self.state.get('work_id') == wid)

        if error:
            actions.append(('Edit workspace', lambda: same_attempt() and self._edit_workspace(wid)))
        elif work['resource'] and not launched:
            actions.append(('Open work', lambda: same_attempt() and self.open_resource(wid)))
        else:
            actions.append(('Start working', None))
        if warnings:
            actions.append(('Open Setup', self._open_setup))
            self._set_protection_alert(8)
        else:
            self._protection_alert_until = 0
        length = f'{minutes} min'
        if carried_seconds is not None:
            mins, secs = divmod(carried_seconds, 60)
            length = f'{mins}:{secs:02d} remaining'
        overlay('Partial protection' if warnings else 'Focus started', task, actions,
                8 if warnings else 4, center=self.focus_overlays, transition=not automatic,
                detail=f'{length}  ·  {profile}', warning=' '.join(filter(None, [*warnings, error])),
                step=cue if cue != task else '')

    def _viewing_focus(self):
        return self.window and self.window.is_active() and self.window.notebook.get_current_page() == 0

    def _show_focus(self):
        self.dashboard()
        self.window.notebook.set_current_page(0)

    def _show_day(self):
        self.dashboard()
        self.window.notebook.set_current_page(9)
        self.window.day_page.navigate(0)

    def _show_classes(self):
        self.dashboard()
        self.window.notebook.set_current_page(6)

    def cancel_class_today(self, occ):
        academics.cancel_occurrence(
            self.db,
            occ['course_id'],
            occ['day'],
            occ['start_time'],
            occ['end_time'],
            kind=occ['kind'],
            slot_id=occ.get('slot_id'),
            override_id=occ.get('override_id'),
        )
        dismiss_popup()
        self.refresh_dashboard()

    def mark_class_attendance(self, occ, status, note=''):
        academics.mark_attendance(
            self.db,
            occ['course_id'],
            occ['day'],
            occ['start_time'],
            occ['end_time'],
            kind=occ['kind'],
            status=status,
            note=note,
            slot_id=occ.get('slot_id'),
            override_id=occ.get('override_id'),
        )
        self.refresh_dashboard()

    def _confirmation(self, title, message):
        if self.window and self.window.is_active():
            self.window.feedback(title, message, duration=4)
        elif not self.quiet:
            overlay(title, message, duration=4)

    def _available(self):
        return bool(self.desktop and not self.desktop.idle and not locked())

    def _can_prompt(self, now):
        return (self._available() and now >= self._reminder_until
                and not academics.in_class_at(self.db, dt.datetime.fromtimestamp(now))
                and not agenda.quiet_at(self.db, dt.datetime.fromtimestamp(now), self.cfg.get('routine')))

    def start_next(self, now=None, *, minutes=None, candidate=None):
        """Explicit shortcut. Leave the regular start/resume path unchanged."""
        if self.state.get('phase') in ('focus', 'paused') or self.starting:
            self._confirmation('Focus paused' if self.state.get('phase') == 'paused' else 'Timer already running',
                               self.cue())
            return
        now = now or dt.datetime.now()
        window, _ = planning.manual_window(self.db, now, self.cfg)
        requested = minutes or self.cfg['minutes']
        if not academics.fit_focus_minutes(window, requested):
            if window.get('in_booking'):
                overlay('Booked now', f"{window['label']} until {window['ends_at']}",
                        [('Open Focusdesk', self._show_focus)])
            elif window.get('in_meal'):
                self._confirmation(window['label'], f"Reserved until {window['ends_at']}")
            elif window['in_class']:
                overlay('In class', f"{window['label']} until {window['ends_at']}", [('Classes', self._show_classes)])
            else:
                action = (('Classes', self._show_classes) if window.get('boundary') == 'class'
                          else ('Open Focusdesk', self._show_focus))
                overlay('Keep this gap free', f"{window['next_label']} at {window['next_time']}", [action])
            return

        items = worklog.next_up(self.db, now=now, limit=None if candidate else 1, ready_only=True,
                                **planning.options_from_config(self.cfg))
        for item in items:
            if candidate and worklog.candidate_key(candidate) != worklog.candidate_key(item):
                continue
            minutes = worklog.suggestion_minutes(item, window, requested, now)
            wid = item['work_id']
            if item['kind'] == 'goal':
                pending = goals.pending_today(self.db, item['goal_id'])
                if pending:
                    wid = pending['work_id']
            if item['kind'] == 'assessment':
                wid = academics.create_prep_task(self.db, item['assessment_id'], profile=item['profile'])
            if wid:
                self.start(overrides={'work_id': wid, 'minutes': minutes})
            else:
                self.start(overrides=dict(task=item['title'], minutes=minutes, action=item['action'],
                                          resource=item['resource'], profile=item['profile'],
                                          goal_id=item['goal_id'], course_id=item['course_id']))
            return
        if candidate:
            self.refresh_dashboard()
            self._confirmation('Next Up refreshed', 'That item is no longer ready.')
            return
        overlay('Nothing ready in Next Up', 'Capture the result you want to work on.',
                [('Open Focusdesk', self._show_focus)])

    def switch_task(self, work_id, expected_start, minutes=None, *, new_task=None, checkpoint=None):
        """Keep the old attempt paused until a replacement lease succeeds.

        Creates `new_task` only after the replacement lease is acquired so a failed
        switch leaves no orphan task. Saves optional `checkpoint` to the outgoing
        task inside the same transition transaction.
        """
        if (self.starting or self.state.get('start') != expected_start
                or self.state.get('phase') not in ('focus', 'paused')):
            return False
        if work_id is not None:
            if self.state.get('work_id') == work_id or not self._eligible_work(work_id):
                return False
        elif not (new_task or '').strip():
            return False
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= MAX_FOCUS_MINUTES):
            return False
        if not self.remaining_seconds():
            return False
        overrides = {'minutes': minutes or self.cfg['minutes']}
        if work_id is not None:
            overrides['work_id'] = work_id
        else:
            overrides['task'] = new_task.strip()
            overrides['profile'] = self.state.get('profile', self.cfg['profile'])
        if checkpoint:
            overrides['switch_checkpoint'] = (self.state.get('work_id'), checkpoint.strip())
        return bool(self.start(overrides=overrides, switching=expected_start, carry=minutes is None))

    def start(self, slot=None, overrides=None, sync=False, *, switching=None, carry=False):
        if self.starting:
            return
        if switching is None and self.state.get('phase') in ('focus', 'paused'):
            self._confirmation('Focus paused' if self.state['phase'] == 'paused' else 'Focus is active', self.cue())
            return
        if self.state.get('phase') == 'break' and self.window:
            self.window.save_pending_break_notes()
        manual = not slot and not sync
        slot = slot or {}
        overrides = overrides or {}
        work_id = overrides.get('work_id', slot.get('work_id'))
        if not slot and 'task' not in overrides and not work_id:
            work_id = self.state.get('work_id') or self.resume_id
        requested = slot.get('appointment')
        request = worklog.appointment(self.db, requested) if requested else None
        if requested and (not request or request['work_id'] != work_id or
                          request['decision'] not in (*worklog.PENDING_DECISIONS, 'requested')):
            return
        work = worklog.get(self.db, work_id)
        if work_id and (not work or work['archived'] or work['outcome'] == 'Done' or work['waiting_on']):
            self.dashboard()
            return
        if requested and work and work['course_id'] and (
                academics.get_course(self.db, work['course_id']) or {}).get('archived'):
            worklog.decide(self.db, requested, 'cancelled')
            self.refresh_dashboard()
            return
        if work:
            slot = dict(slot, task=work['task'], profile=work['profile'])
            pending = worklog.pending_for(self.db, work_id)
        profile = overrides.get('profile', slot.get('profile', self.cfg['profile']))
        minutes = overrides.get('minutes', slot.get('minutes', self.cfg['minutes']))
        task = overrides.get('task', slot.get('task', self.cfg['task']))
        task = task.strip() or 'Focus session'
        if profile == 'closed' and not self._closed_ready():
            self._set_protection_alert()
            overlay(
                'Closed work needs setup',
                'Connect the browser extension and enable COSMIC window access first.',
                [('Open Setup', self._open_setup)],
            )
            return
        token = object()
        self._queued_start = (token, slot.get('appointment'))
        self.starting = True
        self._reminder_until = 0
        self._break_ended_at = 0
        dismiss_popup()

        def apply():
            if not self._queued_start or self._queued_start[0] is not token:
                return False
            lease_acquired = False
            try:
                # GTK may process another action before this idle callback runs.
                if work_id and worklog.get(self.db, work_id) != work:
                    self.refresh_dashboard()
                    return False
                course_id = (work or overrides).get('course_id')
                if course_id and (academics.get_course(self.db, course_id) or {}).get('archived'):
                    self.refresh_dashboard()
                    return False
                if requested and worklog.appointment(self.db, requested) != request:
                    self.refresh_dashboard()
                    return False
                if switching is not None:
                    if (self.state.get('start') != switching or (work_id is not None and not self._eligible_work(work_id))
                            or self.state.get('phase') not in ('focus', 'paused')
                            or not self.remaining_seconds()):
                        return False
                    if self.state['phase'] == 'focus' and not self.pause_focus():
                        return False
                seconds = self.remaining_seconds() if carry else None
                reply = self._guard_reply('resume', seconds) if carry else self._guard_reply('start', minutes)
                lease_acquired = True
                now = int(time.time())
                planned = math.ceil(seconds / 60) if carry else minutes
                # Legacy primary key uses whole seconds. Never replace a prior attempt.
                while self.db.execute('SELECT 1 FROM sessions WHERE start=?', (now,)).fetchone():
                    now += 1
                wid = work_id
                try:
                    with self.db:
                        if not wid:
                            wid = worklog.create(
                                self.db,
                                task,
                                profile,
                                source='course' if overrides.get('course_id') else 'manual',
                                action=overrides.get('action', ''),
                                resource=overrides.get('resource', ''),
                                goal_id=overrides.get('goal_id'),
                                course_id=overrides.get('course_id'),
                                kind=overrides.get('kind', ''),
                                commit=False,
                                due_at=overrides.get('due_at'),
                            )
                        if requested:
                            ok = worklog.decide_if(
                                self.db, requested, 'protected',
                                expected_decision=request['decision'],
                                expected_due=request['due'],
                                commit=False,
                            )
                            if not ok:
                                raise RuntimeError('booking_changed')
                        elif (work and pending and pending['decision'] not in ('held', 'missed')
                              and pending['due'] <= now < pending['due'] + 60 *
                              agenda.appointment_minutes(self.db, pending, self.cfg['minutes'])):
                            # Generic manual starts only consume a currently due reminder;
                            # leave future reservations intact unless explicitly started early.
                            worklog.decide_if(
                                self.db, pending['key'], 'protected',
                                expected_decision=pending['decision'],
                                expected_due=pending['due'],
                                commit=False,
                            )
                        if switching is not None:
                            self._close_pause(now)
                            self.db.execute("UPDATE sessions SET finish=max(start,?), status='stopped' WHERE start=?",
                                            (now, switching))
                            sw_cp = overrides.get('switch_checkpoint')
                            if sw_cp and sw_cp[0] is not None and sw_cp[1]:
                                self.db.execute('UPDATE work_items SET result=?, updated=? WHERE id=? AND archived=0',
                                                (sw_cp[1], now, sw_cp[0]))
                                self.db.execute('UPDATE sessions SET result=? WHERE start=?', (sw_cp[1], switching))
                        if not work_id:
                            self.db.execute('UPDATE subtasks SET work_id=? WHERE task=? AND work_id IS NULL', (wid, task))
                        self.db.execute('UPDATE work_items SET profile=?, updated=? WHERE id=?', (profile, now, wid))
                        self.db.execute(
                            "INSERT INTO sessions(start, finish, task, profile, planned_minutes, work_id, status) VALUES(?,?,?,?,?,?,'active')",
                            (now, reply['end'], task, profile, planned, wid),
                        )
                except RuntimeError as exc:
                    if str(exc) == 'booking_changed':
                        try:
                            self._guard_reply('stop')
                        except (OSError, ValueError):
                            pass
                        lease_acquired = False
                        self.refresh_dashboard()
                        if not sync:
                            overlay('Booking changed', 'This booking changed before starting. Review the new time.')
                        return False
                    raise
                if switching is not None:
                    self._finish_pause(now)
                self.recent_finish = None
                if self.window:
                    self.window.preserve_ready_form(overrides.get('from_form'))
                cue = worklog.get(self.db, wid)['action']
                self.resume_id = wid
                self.recovered_id = None
                self._needs_guard_reconcile = False
                self._recovery_status_hb = None
                self.state = dict(
                    phase='focus',
                    start=now,
                    end=reply['end'],
                    profile=profile,
                    domains=reply['domains'],
                    task=task,
                    work_id=wid,
                    extended=False,
                    carry_note=cue,
                    redirects=0,
                    heartbeat=now,
                )
                self._switch_log.clear()
                self.guard_ok = True
                self.degraded = False
                self._protection_alert_until = 0
                self.save()
                self._enter_focus(planned, automatic=not manual, notify=not sync, launch=manual,
                                  carried_seconds=seconds)
            except (OSError, ValueError, sqlite3.Error) as e:
                if lease_acquired:
                    try:
                        self._guard_reply('stop')
                    except (OSError, ValueError):
                        pass
                # Leave the appointment in its original pending decision on failure.
                if requested:
                    self.refresh_dashboard()
                if not sync:
                    self._set_protection_alert()
                    overlay('Focus could not start', str(e))
                else:
                    raise
            finally:
                if requested:
                    self._starting_keys.discard(requested)
                self._queued_start = None
                self.starting = False
                if requested and self.state.get('phase') != 'focus':
                    self.refresh_dashboard()
            return False

        if sync:
            apply()
        else:
            GLib.idle_add(apply)
        return True

    @staticmethod
    def _launch_workspace(work):
        """A removed document must not interrupt the timer or other launches."""
        from gi.repository import Gio
        failed = 0
        for raw in worklog.workspace_resources(work):
            try:
                uri = worklog.resource_uri(raw)
                if not Gio.AppInfo.launch_default_for_uri(uri, None):
                    failed += 1
            except (GLib.Error, ValueError, OSError):
                failed += 1
        if failed:
            return f'Could not open {failed} workspace item{"s" if failed != 1 else ""}.'
        return ''

    def _edit_workspace(self, work_id):
        self.dashboard()
        work = worklog.get(self.db, work_id)
        if work:
            self.window.tasks_page._task_dialog(work)

    def open_resource(self, work_id):
        warning = self._launch_workspace(worklog.get(self.db, work_id))
        if warning:
            overlay('Could not open work', warning, [('Edit workspace', lambda: self._edit_workspace(work_id))])

    def simplify(self, work_id):
        if work_id and self.state.get('work_id') == work_id and self.state.get('phase') == 'focus':
            self._show_focus()
            self.window.make_smaller()

    def toggle_focus_pause(self):
        return self.resume_focus() if self.state.get('phase') == 'paused' else self.pause_focus()

    def pause_focus(self):
        if self.state.get('phase') != 'focus':
            return False
        if self._needs_guard_reconcile:
            self._set_protection_alert()
            overlay('Checking focus timer', 'Wait for the blocking service to reconnect.')
            return False
        now = int(time.time())
        if now >= self.state['end']:
            return False
        try:
            self._guard_reply('stop')
        except (OSError, ValueError) as e:
            self._set_protection_alert()
            overlay('Could not pause focus', str(e))
            return False
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO focus_pauses(session, paused) VALUES(?, ?)',
                            (self.state['start'], now))
        self.guard_ok = True
        self.state.update(phase='paused', paused_at=now, domains=[])
        self._switch_log.clear()
        dismiss_popup()
        self.save()
        return True

    def _close_pause(self, now):
        paused = self.state.get('paused_at')
        if paused is None:
            return
        self.db.execute('UPDATE focus_pauses SET resumed=? WHERE session=? AND paused=?',
                        (now, self.state['start'], paused))

    def _finish_pause(self, now):
        # Apply UI and clock changes only after the pause record commits.
        paused = self.state.pop('paused_at', None)
        if paused is None:
            return
        self.state['clock_start'] = self.state.get('clock_start', self.state['start']) + now - paused
        if self.intervention:
            self.intervention.destroy()
            self.intervention = None

    def resume_focus(self):
        if self.starting or self.state.get('phase') != 'paused':
            return False
        if self.state['profile'] == 'closed' and not self._closed_ready():
            self._set_protection_alert()
            overlay('Reconnect Closed work', 'Check browser and COSMIC access before resuming.',
                    [('Open Setup', self._open_setup)])
            return False
        seconds = self.remaining_seconds()
        try:
            reply = self._guard_reply('resume', seconds)
        except (OSError, ValueError) as e:
            self._set_protection_alert()
            overlay('Still paused', str(e))
            return False
        now = reply['end'] - seconds
        with self.db:
            self._close_pause(now)
            self.db.execute('UPDATE sessions SET finish=? WHERE start=?', (reply['end'], self.state['start']))
        self._finish_pause(now)
        self.state.update(phase='focus', end=reply['end'], domains=reply['domains'], heartbeat=now)
        self.guard_ok = True
        self._protection_alert_until = 0
        dismiss_popup()
        self.save()
        self._enter_focus(0, notify=False)
        return True

    def _closed_ready(self):
        return bool(self.desktop and self.desktop.ready and self.desktop.can_minimize and self.clients())

    def extend_focus(self, minutes=5):
        if self.starting or self.state.get('phase') != 'focus':
            return
        if self._needs_guard_reconcile:
            self._set_protection_alert()
            overlay('Checking focus timer', 'Wait for the blocking service to reconnect.')
            return
        try:
            reply = self._guard_reply('extend', minutes)
        except (OSError, ValueError) as e:
            self._set_protection_alert()
            overlay('Could not extend focus', str(e))
            return
        self.state['end'] = reply['end']
        self.state['domains'] = reply['domains']
        self.state['heartbeat'] = int(time.time())
        self.db.execute('UPDATE sessions SET finish=? WHERE start=?', (reply['end'], self.state['start']))
        self.db.commit()
        self.save()
        self._confirmation('Focus extended', f'Added {minutes} minutes.')

    def _end_attempt(self, status):
        if self.state.get('phase') != 'paused' or not self.guard_ok:
            try:
                self._guard_reply('stop')
            except (OSError, ValueError) as e:
                self._set_protection_alert()
                overlay('Check the blocking service', str(e))
                return False
        if self.state.get('phase') in ('focus', 'paused'):
            now = int(time.time())
            with self.db:
                self._close_pause(now)
                self.db.execute('UPDATE sessions SET finish=max(start,?), status=? WHERE start=?',
                                (now, status, self.state['start']))
            self._finish_pause(now)
        return True

    def finish_early(self, *, take_break=False):
        if self.state.get('phase') not in ('focus', 'paused') or not self._end_attempt('completed'):
            return
        self._finish_focus(time.time(), take_break=take_break)

    def _finish_focus(self, now, *, take_break=False, expired=False, notify=True):
        start = self.state['start']
        finish = min(int(now), self.state['end']) if expired else int(now)
        if expired:
            with self.db:
                self.db.execute("UPDATE sessions SET finish=?, status='completed' WHERE start=?", (finish, start))
        gap = self.db.execute('SELECT paused, resumed FROM timer_breaks WHERE session=?', (start,)).fetchone()
        elapsed = sum(b - a for a, b in worklog.timer_intervals(
            self.db, start, finish, *(gap or (None, None)), start, finish))
        if take_break or elapsed >= BREAK_THRESHOLD_MINUTES * 60:
            self.rest(now, notify=notify)
            return
        self.recent_finish = dict(self.state, elapsed=elapsed)
        self.state = {}
        self.save()
        dismiss_popup()
        if expired and notify and not self._viewing_focus():
            recent = self.recent_finish
            def optional_break():
                if self.recent_finish is recent:
                    self.take_recent_break()
            overlay('Timer complete', recent['task'], [('Log result', self._show_focus),
                    ('Take a break', optional_break)], 8)

    def take_recent_break(self):
        if self.recent_finish and not self.state and not self.starting:
            self.state, self.recent_finish = self.recent_finish, None
            self.rest(time.time(), notify=False)

    def stop(self):
        if self._queued_start:
            _, key = self._queued_start
            self._queued_start = None
            self.starting = False
            if key:
                self._starting_keys.discard(key)
            if key and (worklog.appointment(self.db, key) or {}).get('decision') == 'requested':
                worklog.decide(self.db, key, 'held')
        if not self._end_attempt('stopped'):
            return
        self.resume_id = None
        self.recovered_id = None
        self._needs_guard_reconcile = False
        self._recovery_status_hb = None
        self._protection_alert_until = 0
        self.state = {}
        self.recent_finish = None
        self._break_ended_at = 0
        self.save()
        dismiss_popup()
        self._confirmation('Session ended', 'Focus rules released.')

    def rest(self, now, *, notify=True):
        if self.state.get('start'):
            self.db.execute(
                "UPDATE sessions SET status='completed' WHERE start=? AND status!='stopped'",
                (self.state['start'],),
            )
            self.db.commit()
        # Only substantial attempts count toward a long break.
        midnight = int(dt.datetime.combine(dt.date.today(), dt.time.min).timestamp())
        attempts = self.db.execute('''SELECT start, finish, paused, resumed FROM sessions
            LEFT JOIN timer_breaks ON session=start WHERE start>=? AND status='completed'
            AND coalesce(outcome,'')!=?''', (midnight, "Didn't start"))
        qualifying = [s for s, f, p, r in attempts if sum(b - a for a, b in
                      worklog.timer_intervals(self.db, s, f, p, r, s, int(now))) >= BREAK_THRESHOLD_MINUTES * 60]
        long_break = self.state.get('start') in qualifying and len(qualifying) % 4 == 0
        minutes = self.cfg['break_minutes'] * (3 if long_break else 1)
        self.state.update(
            phase='break',
            end=int(now) + minutes * 60,
            break_total=minutes * 60,
            long_break=long_break,
        )
        self.save()
        dismiss_popup()
        if not notify or (not self.focus_overlays and self.quiet and self._viewing_focus()):
            return
        start = self.state['start']
        wid = self.state.get('work_id')

        def log(outcome):
            if (self.state.get('phase') == 'break' and not self.starting
                    and self.state.get('start') == start and self.state.get('work_id') == wid):
                if self.window:
                    self.window.record_outcome(start, outcome)
                else:
                    self.update_session(start, outcome=outcome)

        def during_break(action):
            if (self.state.get('phase') == 'break' and not self.starting
                    and self.state.get('start') == start and self.state.get('work_id') == wid):
                action()

        actions = [('Log result', self._show_focus), ('End break', lambda: during_break(self.skip_break))]
        if not self.state.get('extended'):
            actions.append(('Finish step · 5 min', lambda: during_break(self.extend)))
        overlay(
            f'Break · {minutes} min',
            self.state.get('task', 'Time to step away.'),
            actions, 18, center=self.focus_overlays,
            shortcuts=[(name, lambda value=name: log(value)) for name in worklog.OUTCOMES[:3]],
        )

    def extend(self):
        if self.starting or self.state.get('phase') != 'break' or self.state.get('extended'):
            return
        item = worklog.get(self.db, self.state.get('work_id'))
        if item and (item['archived'] or item['outcome'] == 'Done' or item['waiting_on']):
            return
        if self.state.get('profile') == 'closed' and not self._closed_ready():
            self._set_protection_alert()
            overlay('Reconnect Closed work', 'Check browser and COSMIC access before extending.',
                    [('Open Setup', self._open_setup)])
            return
        try:
            reply = self._guard_reply('start', 5)
        except (OSError, ValueError) as e:
            self._set_protection_alert()
            overlay('Extension unavailable', str(e))
            return
        if self.window:
            self.window.save_pending_break_notes()
        dismiss_popup()
        now = int(time.time())
        self.guard_ok = True
        self._protection_alert_until = 0
        self.state.update(phase='focus', end=reply['end'], extended=True, domains=reply['domains'],
                          heartbeat=now, clock_start=now)
        self.db.execute("""INSERT OR REPLACE INTO timer_breaks(session,paused,resumed)
                           SELECT start,finish,? FROM sessions WHERE start=? AND finish IS NOT NULL""",
                        (now, self.state['start']))
        self.db.execute(
            "UPDATE sessions SET finish=?, status='active' WHERE start=?",
            (reply['end'], self.state['start']),
        )
        self.db.commit()
        self.save()
        self._enter_focus(5)

    def skip_break(self):
        if self.state.get('phase') == 'break':
            self._break_ended_at = 0
            self.clear()

    def _break_handoff(self, now, end):
        if self.state or self.starting:
            return
        if not self._available():
            if not self.quiet and self.resume_id:
                self._break_ended_at = end
            return
        if self._viewing_focus() or now < self._reminder_until or now < self._protection_alert_until:
            return
        when = dt.datetime.fromtimestamp(now)
        window = planning.suggestion_window(
            self.db, when, self.cfg['schedule'], self.cfg.get('meals'), self.cfg.get('routine'),
            minutes=self.cfg['minutes'],
        )
        requested = self.cfg['minutes']
        minutes = academics.fit_focus_minutes(window, requested)
        if not minutes:
            return
        item = self._continuable(self.resume_id, now)
        candidates = worklog.next_up(self.db, now=when, limit=1, ready_only=True,
                                     **planning.options_from_config(self.cfg))
        latest = self._latest_session_start()
        item_id = item['id'] if item else None
        cand = dict(candidates[0]) if candidates else None

        def continue_work(expected_wid=item_id, expected_start=latest, dur=minutes):
            if (self.state or self.starting or self.resume_id != expected_wid
                    or self._latest_session_start() != expected_start
                    or not self._continuable(expected_wid, time.time())):
                self._confirmation('Prompt expired', 'Check the current task in Focusdesk.')
                return
            self.start_after_break(work_id=expected_wid, minutes=dur)

        def start_candidate(expected_cand=cand, expected_start=latest, dur=requested):
            if self.state or self.starting or self._latest_session_start() != expected_start:
                self._confirmation('Prompt expired', 'Check the current task in Focusdesk.')
                return
            self.start_next(candidate=expected_cand, minutes=dur)

        actions = []
        if item:
            actions.append((f'Continue · {minutes} min', continue_work))
        if cand and (not item or cand['work_id'] != item['id']):
            next_minutes = worklog.suggestion_minutes(cand, window, requested, when)
            if next_minutes:
                actions.append((f'Start next · {next_minutes} min', start_candidate))
        if actions:
            message = (item['action'] or item['task']) if item else cand['title']
            self._reminder_until = now + 15
            overlay('Break complete', message, actions, 15)

    def _continuable(self, work_id, now):
        item = self._eligible_work(work_id)
        pending = worklog.pending_for(self.db, work_id) if item else None
        if pending and pending['due'] > now:
            return None
        return item

    def start_after_break(self, *, work_id=None, minutes=None):
        work_id = work_id or self.state.get('work_id') or self.resume_id
        if self._continuable(work_id, time.time()):
            window, _ = planning.manual_window(self.db, None, self.cfg)
            minutes = academics.fit_focus_minutes(window, minutes or self.cfg['minutes'])
            if minutes:
                self.start(overrides={'work_id': work_id, 'minutes': minutes})
            elif window and window.get('in_booking'):
                self._show_focus()
            elif window and (window.get('in_class') or window.get('boundary') == 'class'):
                self._show_classes()
            else:
                self._show_focus()
        else:
            self._show_focus()

    def toggle_pause(self, paused=None):
        new_val = (not self.settings.get('paused', False)) if paused is None else bool(paused)
        self.settings['paused'] = new_val
        write(self.conf_dir / 'preferences.json', self.settings)
        if self.pause_menu_item:
            self.pause_menu_item.set_label('Resume tracking' if new_val else 'Pause tracking')
        self.publish()
        self.refresh_dashboard()

    def update_session(self, start_ts, outcome=None, note=None, fatigue=None, result=None):
        values = {k: v for k, v in dict(outcome=outcome, note=note, fatigue=fatigue, result=result).items()
                  if v is not None}
        if not values:
            return
        fields = ', '.join(f'{key}=?' for key in values)
        with self.db:
            self.db.execute(f'UPDATE sessions SET {fields} WHERE start=?', (*values.values(), start_ts))
        row = self.db.execute('SELECT work_id FROM sessions WHERE start=?', (start_ts,)).fetchone()
        if row and row[0] and start_ts == self.db.execute(
                'SELECT max(start) FROM sessions WHERE work_id=?', (row[0],)).fetchone()[0]:
            work = worklog.get(self.db, row[0])
            updates = {}
            if outcome is not None:
                updates['outcome'] = outcome
            if note is not None:
                updates['action'] = note
            if result is not None:
                updates['result'] = result
            if updates and work:
                # An unsuccessful subsequent attempt does not erase earlier progress.
                if outcome == "Didn't start" and work['outcome'] == 'Progress' and self.db.execute(
                        "SELECT 1 FROM sessions WHERE work_id=? AND start<? AND outcome='Progress'",
                        (row[0], start_ts)).fetchone():
                    updates.pop('outcome')
                self.update_work(row[0], **updates)
                return
        if note is not None and self.state.get('start') == start_ts:
            self.state['carry_note'] = note
            self.save()
        self.refresh_dashboard()

    def update_work(self, work_id, **changes):
        worklog.update(self.db, work_id, **changes)
        if changes.get('archived') or changes.get('outcome') == 'Done' or (changes.get('waiting_on') or '').strip():
            if self.resume_id == work_id:
                self.resume_id = None
            if self.recovered_id == work_id:
                self.recovered_id = None
            if changes.get('archived') or changes.get('outcome') == 'Done':
                if self.recent_finish and self.recent_finish['work_id'] == work_id:
                    self.recent_finish = None
                self._break_ended_at = 0
        if self.state.get('phase') and self.state.get('work_id') == work_id:
            item = worklog.get(self.db, work_id)
            if item:
                self.state['task'] = item['task']
                self.state['profile'] = item['profile']
                if 'action' in changes:
                    self.state['carry_note'] = item['action']
        self.save(work_only=True)

    def park_thought(self, text, source='desktop'):
        rid = add_park_item(self.db, text, source=source)
        if rid:
            self.refresh_dashboard()
        return rid

    def toggle_park(self, item_id):
        toggle_park_item(self.db, item_id)
        self.refresh_dashboard()

    def delete_park(self, item_id):
        delete_park_item(self.db, item_id)
        self.refresh_dashboard()

    def add_step(self, task, title, work_id=None):
        if work_id is None and self.state.get('work_id'):
            cleaned_task = (task or '').strip()
            if not cleaned_task or cleaned_task == self.state.get('task'):
                work_id = self.state.get('work_id')
        rid = add_subtask(self.db, task, title, work_id=work_id)
        if rid:
            self.publish()
            self.refresh_dashboard()
        return rid

    def toggle_step(self, step_id):
        toggle_subtask(self.db, step_id)
        self.publish()
        self.refresh_dashboard()

    def delete_step(self, step_id):
        delete_subtask(self.db, step_id)
        self.publish()
        self.refresh_dashboard()

    def clear_done_steps(self, task='', work_id=None):
        clear_done_subtasks(self.db, task=task, work_id=work_id)
        self.publish()
        self.refresh_dashboard()

    def update_config(self, updater):
        try:
            data = config(self.conf_dir)
            updater(data)
            validated = validate_config(data)
            write(self.conf_dir / 'settings.json', data)
            self.last_config_error = ''
            self.cfg = validated
            self.cfgstamp = self._settings_mtime()
            self.style()
            self.publish()
            self.refresh_dashboard()
        except (ValueError, KeyError, TypeError, OSError) as e:
            self.last_config_error = str(e)
            overlay('Settings error', str(e))
            return False
        return True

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

        return self.update_config(apply)

    def drain_inbox(self):
        changed = False
        for path in sorted(self.run_dir.glob('inbox-*.json')):
            try:
                item = read(path, {})
                kind = item.get('kind')
                at = item.get('at')
                if kind == 'park' and item.get('text'):
                    add_park_item(self.db, item['text'], source='browser', now_ts=at)
                    changed = True
                elif kind == 'smaller' and str(self.state.get('start')) == item.get('text'):
                    self.simplify(self.state.get('work_id'))
                    changed = True
                elif kind == 'redirect':
                    record_event(self.db, 'redirect', 'browser', now_ts=at)
                    if self.state.get('phase') == 'focus':
                        self.state['redirects'] = self.state.get('redirects', 0) + 1
                    changed = True
            except (ValueError, OSError):
                pass
            finally:
                path.unlink(missing_ok=True)
        if changed:
            self.refresh_dashboard()

    def _check_nudges(self, now):
        if now < self._protection_alert_until:
            return
        phase = self.state.get('phase', 'ready')
        if phase == 'focus':
            if self.settings.get('paused') or now - self._last_nudge < 60:
                return
            start = self.state.get('start', 0)
            end = self.state.get('end', 0)
            total = end - self.state.get('clock_start', start)
            if start and total >= 1200 and 0 <= now - (end - total / 2) < 60:
                if self.cfg.get('halfway_nudge', BASE['halfway_nudge']) and self._halfway_sent_for != start:
                    if not self._can_prompt(now):
                        return
                    self._halfway_sent_for = start
                    self._last_nudge = now
                    overlay(
                        'Halfway checkpoint',
                        self.cue(),
                        [('Show task', self._show_focus)],
                        6,
                    )
            if start and total >= 900 and 240 < end - now <= 300:
                if self.cfg.get('winddown_nudge', BASE['winddown_nudge']) and self._winddown_sent_for != start:
                    if not self._can_prompt(now):
                        return
                    self._winddown_sent_for = start
                    self._last_nudge = now
                    overlay(
                        '5 minutes left',
                        'Save the next step while it’s fresh.',
                        [('Show task', self._show_focus)],
                        7,
                    )
        elif phase == 'ready' and self._break_ended_at and not self.quiet and not self.starting:
            elapsed = now - self._break_ended_at
            if (120 <= elapsed <= 300 and not self._viewing_focus() and self._can_prompt(now)
                    and self._continuable(self.resume_id, now)
                    and academics.fit_focus_minutes(
                        planning.suggestion_window(self.db, now, self.cfg['schedule'], self.cfg.get('meals'),
                                                   self.cfg.get('routine'), minutes=self.cfg['minutes']), 10)):
                wid = self.resume_id
                latest = self._latest_session_start()
                self._reminder_until = now + 20
                self._break_ended_at = 0

                def continue_ten(expected_wid=wid, expected_start=latest):
                    if (self.state or self.starting or self.resume_id != expected_wid
                            or self._latest_session_start() != expected_start
                            or not self._continuable(expected_wid, time.time())):
                        self._confirmation('Prompt expired', 'Check the current task in Focusdesk.')
                        return
                    self.start_after_break(work_id=expected_wid, minutes=10)

                overlay(
                    'Continue for ten minutes?',
                    (worklog.get(self.db, wid) or {}).get('action') or 'Pick up where you left off.',
                    [
                        ('Start 10 min', continue_ten),
                        ('Open dashboard', self.dashboard),
                    ],
                    20,
                )
            elif elapsed > 300:
                self._break_ended_at = 0

    def _check_drift(self, now, app, host):
        if self.state.get('phase') != 'focus' or not self.cfg.get('drift_alerts', BASE['drift_alerts']):
            self._switch_log.clear()
            return
        if not app or app == 'Idle' or is_focusdesk(app):
            if app == 'Idle':
                self._switch_log.clear()
            return
        ctx = (app.lower(), host.lower())
        if ctx != self._last_ctx:
            self._last_ctx = ctx
            self._switch_log.append(now)
        self._switch_log = [ts for ts in self._switch_log if now - ts <= 120]
        if len(self._switch_log) >= 7 and now - self._last_drift_toast >= 900:
            self._switch_log.clear()
            if now - self._last_nudge < 60 or now < self._protection_alert_until or not self._can_prompt(now):
                return
            self._last_drift_toast = self._last_nudge = now
            overlay(
                'Back to your next step?',
                self.cue(),
                [('Show task', self._show_focus), ('Park a thought', self._park_from_panel)],
                10, center=self.focus_overlays,
            )

    def sample(self, now):
        delta = int(now - self.last_sample)
        if 0 <= delta < 5:
            return
        self.last_sample = now
        if self.settings.get('paused') or not 1 <= delta <= 15 or not self.desktop:
            self._switch_log.clear()
            self.unbroken = 0
            return
        app = self.desktop.app
        if self.desktop.idle or locked():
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
        self._check_drift(now, app, host)
        if (not self.quiet and self.unbroken >= 3600 and not self.state.get('phase')
                and not self.starting and now >= self._protection_alert_until and self._can_prompt(now)):
            self._reminder_until = now + 7
            overlay(
                'A moment away',
                'You have been active for about an hour. Stand up or look into the distance.',
            )
            self.unbroken = 0

    def slot_key(self, day, slot):
        ident = slot if isinstance(slot, str) else slot_identifier(slot)
        return day.isoformat() + '/' + ident

    def prepare_slot(self, key, slot):
        existing = worklog.appointment(self.db, key)
        if existing:
            return existing
        planned = dt.datetime.fromisoformat(key.split('/')[0] + 'T' + slot['time'])
        wid = worklog.create(self.db, slot.get('task') or self.cfg['task'],
                             slot.get('profile', self.cfg['profile']),
                             'goal reminder' if slot.get('goal_id') else 'schedule',
                             slot.get('action', ''), slot.get('resource', ''), goal_id=slot.get('goal_id'))
        worklog.book(self.db, wid, int(planned.timestamp()), slot.get('automatic', True), key,
                     minutes=slot.get('minutes') or (10 if slot.get('goal_id') else None))
        return worklog.appointment(self.db, key)

    def schedule_action(self, key, action, slot=None, *, minutes=None):
        """True means a decision committed or a start was accepted for asynchronous processing."""
        if action == 'requested' and key in self._starting_keys:
            return False
        appt = self.prepare_slot(key, slot) if slot else worklog.appointment(self.db, key)
        if not appt or appt['decision'] not in worklog.PENDING_DECISIONS:
            return False
        if action == 'requested' and (self.state.get('phase') in ('focus', 'paused') or self.starting):
            return False
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= MAX_FOCUS_MINUTES):
            return False
        item = worklog.get(self.db, appt['work_id'])
        if not item or item['archived'] or item['waiting_on'] or item['outcome'] == 'Done':
            return False
        if action == 'requested' and item['course_id'] and (
                academics.get_course(self.db, item['course_id']) or {}).get('archived'):
            worklog.decide_if(self.db, key, 'cancelled',
                              expected_decision=appt['decision'], expected_due=appt['due'])
            self.refresh_dashboard()
            return False
        self._reminder_until = 0
        if action == 'requested':
            # Keep the appointment pending until guard acquisition and DB commit succeed.
            # Track in-memory starting state to prevent double starts or scheduler replay.
            request = {'work_id': appt['work_id'], 'appointment': key}
            if minutes is not None:
                request['minutes'] = minutes
            else:
                request['minutes'] = agenda.appointment_minutes(self.db, appt, self.cfg['minutes'])
            self._starting_keys.add(key)
            started = self.start(request)
            if not started:
                self._starting_keys.discard(key)
            self.refresh_dashboard()
            return bool(started)
        due = int(time.time()) + 600 if action == 'snoozed' else None
        changed = worklog.decide_if(self.db, key, action, expected_decision=appt['decision'],
                                    expected_due=appt['due'], due=due)
        self.refresh_dashboard()
        return changed

    def act_on_event(self, event, day, action, *, require_same_day=False, allow_review=False,
                     replace_break=False, minutes=None):
        """Validate a scheduled event on its intended day before acting, guarding double clicks."""
        key = agenda.event_key(event) if event else None
        if action == 'requested' and key and (key in self._acting_keys or key in self._starting_keys):
            return False, 'busy'
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= MAX_FOCUS_MINUTES):
            return False, 'invalid'
        now = dt.datetime.fromtimestamp(time.time())
        # An explicit launcher start can replace a break. Leave it running
        # until the booking is revalidated and the new guard lease succeeds.
        replacing = replace_break and action == 'requested' and self.state.get('phase') == 'break'
        live, reason = agenda.validate_schedule_action(
            self.db,
            event,
            day,
            action,
            self.cfg,
            now,
            {} if replacing else self.state,
            starting=bool(self.starting or (key and (key in self._acting_keys or key in self._starting_keys))),
            eligible=self._eligible_work,
            require_same_day=require_same_day,
            allow_review=allow_review,
        )
        if not live:
            return False, reason
        if action == 'requested' and minutes is not None:
            view = agenda.day_view(self.db, day, self.cfg, now, {} if replacing else self.state)
            if minutes > agenda.remaining_booking_minutes(live, now, view=view, cfg_minutes=self.cfg['minutes']):
                return False, 'invalid'
        key = agenda.event_key(live)
        self._acting_keys.add(key)
        try:
            accepted = self.schedule_action(key, action, live.get('slot'), minutes=minutes)
        finally:
            self._acting_keys.discard(key)
        if not accepted:
            return False, 'start_failed' if action == 'requested' else 'stale'
        return True, None

    def _offer_is_current(self, shown, item):
        # A popup can outlive an edit, a snooze or a disabled recurring slot.
        key = shown['key']
        if worklog.appointment(self.db, key) != shown or shown['decision'] not in worklog.PENDING_DECISIONS:
            return False
        if self.state or self.starting or worklog.get(self.db, item['id']) != item:
            return False
        if item['archived'] or item['outcome'] == 'Done' or (item.get('waiting_on') or '').strip():
            return False
        if item['course_id'] and (academics.get_course(self.db, item['course_id']) or {}).get('archived'):
            return False
        if '/' not in key:
            return True
        date, ident = key.split('/', 1)
        if '/goal-' in key and date < dt.date.fromtimestamp(time.time()).isoformat():
            return False
        day = dt.date.fromisoformat(date)
        slots = self._slots_on(day, dt.datetime.fromtimestamp(time.time()))
        return any(
            slot.get('enabled', True)
            and day.weekday() in slot.get('days', ())
            and slot_identifier(slot) == ident
            and slot.get('automatic', True) == shown['automatic']
            and (slot.get('minutes') or (10 if slot.get('goal_id') else None)) == shown['minutes']
            for slot in slots
        )

    def _offer(self, appt, title, duration=45, *, group_size=1, preview=False):
        key = appt['key']
        item = worklog.get(self.db, appt['work_id'])
        message = item['task']
        if item['action']:
            message += '\n' + item['action']
        else:
            steps = list_subtasks(self.db, item['task'], True, item['id'])
            if steps:
                message += '\n' + steps[0]['title']
        mode = 'Automatic protection' if appt['automatic'] else 'Reminder only'
        profile = 'Closed work' if item['profile'] == 'closed' else 'Research'
        focus_minutes = appt['minutes'] or (10 if '/goal-' in key else self.cfg['minutes'])
        profile += f'  ·  {focus_minutes} min'
        # The scheduler may have marked the appointment offered since reading it.
        shown = worklog.appointment(self.db, key)
        latest = self._latest_session_start()

        def act(decision, *, open_work=False):
            if (not shown or self._latest_session_start() != latest
                    or not self._offer_is_current(shown, item)):
                self._confirmation('Reminder changed', 'Check the current task in Today’s log.')
                return
            if open_work:
                self.open_resource(item['id'])
            self.schedule_action(key, decision)

        actions = [('Start now', lambda: act('requested'))]
        if group_size > 1:
            def show_group():
                self._show_focus()
                self.window.log_expand.set_expanded(True)
                self.window.log_expand.grab_focus()
            actions.append((f'View all {group_size}', show_group))
            title = f'{group_size} reminders · {title}'
        elif (item.get('resource') or '').strip():
            actions.append(('Open work', lambda: act('requested', open_work=True)))
        actions.extend([
            ('Auto-start in 10 min' if appt['automatic'] else 'Snooze 10 min', lambda: act('snoozed')),
            ('Skip', lambda: act('skipped')),
        ])
        task, _, step = message.partition('\n')
        overlay(title, task, actions, duration, detail=f'{profile}  ·  {mode}',
                center=self.focus_overlays, step=step,
                fullscreen=self.focus_overlays and not preview)

    def _class_occurrence_is_current(self, occ):
        if time.time() >= occ['end_ts']:
            return False
        occ_day = dt.date.fromisoformat(occ['day'])
        matches_now = academics.day_classes(self.db, occ_day, include_cancelled=False)
        return any(
            c['course_id'] == occ['course_id']
            and c['day'] == occ['day']
            and c['start_time'] == occ['start_time']
            and c['end_time'] == occ['end_time']
            and c['kind'] == occ['kind']
            and c.get('slot_id') == occ.get('slot_id')
            and c.get('override_id') == occ.get('override_id')
            and not c.get('attendance_status')
            for c in matches_now
        )

    def _fixed_reminder(self, now):
        # Only announce the start minute. Never replay a backlog on wake or restart.
        due = [b for b in agenda.blocks_on(self.db, now.date())
               if b['kind'] == 'fixed' and b['clock'] == now.strftime('%H:%M')]
        if not due:
            return
        fresh = []
        with self.db:
            for block in due:
                key = f"fixed:{now.date()}:{block['id']}"
                if self.db.execute('INSERT OR IGNORE INTO slots VALUES(?)', (key,)).rowcount:
                    fresh.append(block)
        if not fresh:
            return
        start = agenda.at(now.date(), fresh[0]['clock'])
        end = start + dt.timedelta(minutes=fresh[0]['minutes'])
        detail = (f'{start:%H:%M}–{end:%H:%M}' if len(fresh) == 1
                  else f'{len(fresh)} commitments starting at {start:%H:%M}')
        self._reminder_until = now.timestamp() + 25
        overlay('Fixed time', ' · '.join(b['title'] for b in fresh),
                [('Got it', None), ('Open Day', self._show_day)], 25,
                detail=detail, fullscreen=self.focus_overlays)

    def _class_reminder(self, now):
        block = academics.due_class_reminder(
            self.db, now, lead_minutes=self.cfg.get('class_reminder_minutes', 30)
        )
        if not block:
            return
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO slots VALUES(?)', (block['block_key'],))
        self._reminder_until = now.timestamp() + 25
        classes = block['classes']
        if len(classes) == 1:
            occ = dict(classes[0])
            room = f" · {occ['room']}" if occ['room'] else ''

            def cancel_if_current(o=occ):
                if not self._class_occurrence_is_current(o):
                    self._confirmation('Class changed', 'Check the current schedule in Classes.')
                    return
                self.cancel_class_today(o)

            overlay(
                f"Class in {block['minutes_until']} min",
                f"{occ['label']} {occ['kind']} · {occ['start_time']}–{occ['end_time']}{room}",
                [
                    ('Open Classes', self._show_classes),
                    ('Cancel today', cancel_if_current),
                ],
                25,
                detail='Class timetable', fullscreen=self.focus_overlays,
            )
        else:
            overlay(
                f"{len(classes)} classes starting in {block['minutes_until']} min",
                block['summary'],
                [('Open Classes', self._show_classes)],
                25,
                detail=f"Classes {block['start_time']}–{block['end_time']}", fullscreen=self.focus_overlays,
            )

    def _slots_on(self, day, now):
        # A midnight preview belongs to tomorrow even on subsequent checks today.
        reference = now if now.date() == day else dt.datetime.combine(day, dt.time())
        return (self.cfg['schedule'] + goals.reminder_slots(self.db, reference)
                + agenda.focus_slots(self.db, day, now))

    def schedule(self, now, gap):
        stamp = int(now.timestamp())
        minute = now.strftime('%Y-%m-%d %H:%M')
        first_check = not self.previous_minute
        changed_minute = minute != self.previous_minute
        self.previous_minute = minute
        by_date = {}

        def slots_on(day):
            if day not in by_date:
                by_date[day] = self._slots_on(day, now)
            return by_date[day]

        if changed_minute:
            ahead = (now + dt.timedelta(minutes=2)).date()
            for day in dict.fromkeys((now.date(), ahead)):
                for slot in slots_on(day):
                    if not slot.get('enabled', True) or day.weekday() not in slot['days']:
                        continue
                    planned = dt.datetime.combine(day, dt.time.fromisoformat(slot['time']))
                    preview = day == ahead and due(slot, now, 2)
                    catch_up = day == now.date() and (due(slot, now, 0)
                        or (first_check and planned <= now)
                        or stamp - gap < planned.timestamp() <= stamp)
                    if not (preview or catch_up):
                        continue
                    key = self.slot_key(day, slot)
                    if not self.db.execute('SELECT 1 FROM slots WHERE key=?', (key,)).fetchone():
                        self.prepare_slot(key, slot)

        if not changed_minute and 0 <= stamp - self._last_missed_check < 5:
            return
        self._last_missed_check = stamp
        available = self._available()
        busy = bool(self.state.get('phase') or self.starting)
        pause_classes = self.cfg.get('pause_auto_during_classes', True)
        in_class_now = academics.in_class_at(self.db, now)
        routine = self.cfg.get('routine')
        quiet = routines.quiet_at(routine, now)
        meal = not routine and any(start <= now.time() < end for _, start, end in academics.meal_windows(self.cfg.get('meals')))
        reserved = agenda.quiet_at(self.db, now, routine)
        allow_prompts = stamp >= self._protection_alert_until
        if allow_prompts and (not available or in_class_now or quiet) and stamp < self._reminder_until:
            dismiss_popup()
            self._reminder_until = 0
        if allow_prompts and available and not busy and not in_class_now and not quiet and stamp >= self._reminder_until:
            if reserved:
                self._fixed_reminder(now)
            if stamp >= self._reminder_until:
                self._class_reminder(now)

        pending = worklog.rows(self.db, """SELECT * FROM appointments WHERE
            decision IN ('planned','snoozed','missed') AND due<=?
            ORDER BY due > ?, due DESC, automatic DESC, rowid DESC""", (stamp + 120, stamp))
        if not pending:
            return
        if not changed_minute and all(a['due'] > stamp for a in pending):
            return
        # A snooze may cross midnight. Validate against the original occurrence date.
        changed = False
        heads_up = []
        offers = []
        for appt in pending:
            key = appt['key']
            if key in self._starting_keys:
                continue
            item = worklog.get(self.db, appt['work_id'])
            if not item or item['archived'] or item['waiting_on'] or item['outcome'] == 'Done':
                worklog.decide(self.db, key, 'cancelled')
                changed = True
                continue
            if item['course_id'] and (academics.get_course(self.db, item['course_id']) or {}).get('archived'):
                worklog.decide(self.db, key, 'cancelled')
                changed = True
                continue
            if '/' in key:
                date, ident = key.split('/', 1)
                slot_day = dt.date.fromisoformat(date)
                slot = next((s for s in slots_on(slot_day)
                             if slot_identifier(s) == ident and s.get('enabled', True)
                             and slot_day.weekday() in s.get('days', ())), None)
                if not slot or ('/goal-' in key and key.split('/')[0] < now.date().isoformat()):
                    worklog.decide(self.db, key, 'cancelled')
                    changed = True
                    continue
                if appt['automatic'] != slot.get('automatic', True):
                    appt['automatic'] = slot.get('automatic', True)
                    with self.db:
                        self.db.execute('UPDATE appointments SET automatic=? WHERE key=?', (appt['automatic'], key))
                expected_minutes = slot.get('minutes') or (10 if slot.get('goal_id') else None)
                if appt['minutes'] != expected_minutes:
                    appt['minutes'] = expected_minutes
                    with self.db:
                        self.db.execute('UPDATE appointments SET minutes=? WHERE key=?', (expected_minutes, key))
            delta = appt['due'] - stamp
            due_at = dt.datetime.fromtimestamp(appt['due'])
            avoid_class = pause_classes or not appt['automatic']
            crosses_break = appt['automatic'] and routines.overlaps(
                routine, max(now, due_at), appt['minutes'] or self.cfg['minutes'])
            if delta > 0:
                # Combine adjacent reminder-only prompts. Never advance an automatic start.
                if (allow_prompts and offers and delta <= 45 and not appt['automatic']
                        and dt.date.fromtimestamp(appt['due']) == now.date()
                        and not agenda.quiet_at(self.db, due_at, routine)
                        and not academics.in_class_at(self.db, dt.datetime.fromtimestamp(appt['due']))):
                    offers.append(appt)
                    changed = True
                    continue
                if (
                    allow_prompts
                    and changed_minute
                    and not reserved and not crosses_break
                    and '/day-' not in key
                    and 61 <= delta <= 120
                    and not agenda.quiet_at(self.db, due_at, routine)
                    and available
                    and stamp >= self._reminder_until
                    and not busy
                    and not in_class_now
                    and appt['decision'] == 'planned'
                    and not (avoid_class and academics.in_class_at(
                        self.db, dt.datetime.fromtimestamp(appt['due'])))
                ):
                    heads_up.append(appt)
                continue
            if self.state.get('work_id') == appt['work_id'] and self.state.get('phase') == 'focus':
                worklog.decide(self.db, key, 'protected')
                changed = True
                continue
            # Keep older reminders actionable in the log without replaying a queue
            # after a class, a long sleep or several overlapping start times.
            if (reserved or crosses_break or agenda.quiet_at(self.db, due_at, routine) or delta < -3600 or due_at.date() != now.date()
                    or (meal and (delta < -15 or appt['decision'] in ('snoozed', 'missed')))
                    or (avoid_class and (in_class_now or academics.in_class_at(self.db, due_at)))):
                worklog.decide(self.db, key, 'held')
                changed = True
                continue
            if not available or busy:
                if appt['decision'] != 'missed':
                    worklog.decide(self.db, key, 'missed')
                    changed = True
                continue
            if appt['automatic'] and appt['decision'] != 'missed' and 0 <= gap < 15 and delta > -15:
                if not allow_prompts:
                    worklog.decide(self.db, key, 'missed')
                    changed = True
                else:
                    self.schedule_action(key, 'requested')
                    busy = True
            else:
                if not allow_prompts:
                    continue
                if not in_class_now and stamp >= self._reminder_until:
                    offers.append(appt)
                else:
                    worklog.decide(self.db, key, 'held')
                changed = True

        # Decide the entire batch before showing a popup. Later items stay
        # individually actionable without producing an alert queue on unlock.
        for index, appt in enumerate(offers):
            worklog.decide(self.db, appt['key'], 'held' if busy or index else 'offered')
        if not busy and (offers or heads_up):
            group = offers or heads_up
            first = group[0]
            title = ('Focus in two minutes' if not offers else
                     'Ready to start?' if stamp - first['due'] < 15 else 'Pick up this task?')
            self._reminder_until = stamp + 45
            self._offer(first, title, group_size=len(group), preview=not offers)
        if changed:
            self.refresh_dashboard()

    def _planner_request(self, packet, address):
        # Only reply to ephemeral Linux abstract sockets, never a filesystem path.
        if not isinstance(address, bytes) or not address.startswith(b'\0'):
            return
        try:
            envelope = json.loads(packet)
            if not isinstance(envelope, dict) or not isinstance(envelope.get('call'), str):
                return
            origin = envelope.get('origin')
            result, wid = planner.handle(self, origin, envelope.get('request'))
            response = dict(plannerReply=envelope['call'], result=result)
            data = json.dumps(response, ensure_ascii=False).encode()
            if len(data) > 120000:
                response['result'] = dict(ok=False, error='Reply too large. Request fewer days or a single task.')
                data = json.dumps(response).encode()
        except (ValueError, RecursionError):
            return
        try:
            self.cmd.sendto(data, address)
        except OSError:
            pass  # Client disconnected. Writes have a durable retry receipt.
        if wid is not None and result.get('operation') == 'propose_routine':
            self.refresh_dashboard()
            if self.window:
                self.window.feedback('Routine suggestion', 'Review it in Day.')
        elif wid is not None and result.get('operation') in planner.SCHEDULE_WRITES:
            self.refresh_dashboard()
            if self.window:
                self.window.feedback('Planner · recurring reminder', result['operation'].replace('_', ' ').capitalize())
        elif wid is not None and result.get('operation') in (*planner.BLOCK_WRITES, *planner.records.WRITES):
            self.refresh_dashboard()
            if self.window:
                action = result['operation'].replace('_', ' ').capitalize()
                label = 'Day block' if result['operation'] in planner.BLOCK_WRITES else 'Record'
                self.window.feedback(f'Planner · {origin}', f'{action} · {label} #{wid}')
        elif wid is not None:
            item = worklog.get(self.db, wid)
            if not item or item['archived'] or item['waiting_on'] or item['outcome'] == 'Done':
                if self.resume_id == wid:
                    self.resume_id = None
                if self.recovered_id == wid:
                    self.recovered_id = None
                if self.recent_finish and self.recent_finish['work_id'] == wid:
                    self.recent_finish = None
            self.refresh_dashboard()
            if self.window:
                op = envelope['request']['op']
                self.window.feedback(f'Planner · {origin}', f'{op.capitalize()} · task #{wid}')

    def _drain_commands(self):
        for _ in range(32):
            try:
                packet, address = self.cmd.recvfrom(8192)
            except BlockingIOError:
                break
            if packet.startswith(b'planner:'):
                self._planner_request(packet[8:], address)
                continue
            cmd = packet.decode(errors='replace').strip()
            if cmd in ('dashboard', 'start', 'stop'):
                getattr(self, cmd)()
            elif cmd == 'next':
                self.start_next()
            elif cmd == 'starter':
                self.start(overrides={'minutes': 10})
            elif cmd.startswith('park:'):
                self.park_thought(cmd[5:], source='cli')
            elif cmd == 'pause-focus':
                self.pause_focus()
            elif cmd == 'resume-focus':
                self.resume_focus()
            elif cmd == 'pause':
                self.toggle_pause(True)
            elif cmd == 'resume':
                self.toggle_pause(False)
            elif cmd == 'toggle-pause':
                self.toggle_pause()

    def _recover_expired_focus(self, now, prev_tick, *, trust_prev_tick=True):
        wid = self.state.get('work_id')
        start = self.state.get('start')
        reconciling = self._needs_guard_reconcile
        finish_cap = int(now)
        if start is not None and not isinstance(start, bool):
            found = worklog.rows(self.db, 'SELECT * FROM sessions WHERE start=?', (start,))
            if found:
                hb = self._last_heartbeat(found[0], self.state, None, now)
                if self._recovery_status_hb is not None and self._recovery_status_hb <= now:
                    hb = max(hb, int(self._recovery_status_hb))
                if trust_prev_tick and not reconciling and prev_tick <= now:
                    hb = max(hb, int(prev_tick))
                finish_cap = hb
            self._finalize_other_active_rows(start, now, self.state, None)
        work = self._eligible_work(wid)
        if work:
            self.resume_id = work['id']
            self.recovered_id = work['id']
        else:
            self.resume_id = worklog.resume_candidate(self.db)
            self.recovered_id = None
        self.clear(finish_cap=finish_cap)

    def step(self):
        now = time.time()
        prev_tick = self.last_tick
        gap = now - prev_tick
        self.last_tick = now
        if gap > 60:
            self._switch_log.clear()
            dismiss_popup()
            self._reminder_until = 0
            self._protection_alert_until = 0
        protection_alert = now < self._protection_alert_until

        stamp = self._settings_mtime()
        if stamp and stamp != self.cfgstamp:
            self.cfgstamp = stamp
            try:
                self.cfg = config(self.conf_dir)
                self.last_config_error = ''
                self.style()
                self.publish()
                self.refresh_dashboard()
            except (TypeError, KeyError, ValueError, OSError) as e:
                self.last_config_error = str(e)
                self._set_protection_alert()
                protection_alert = True
                overlay('Settings need attention', str(e))

        self._drain_commands()
        self.drain_inbox()

        phase = self.state.get('phase', 'ready')
        handoff = None
        end = self.state.get('end', 0)
        if phase == 'focus' and (now - self.last_guard >= 4 or now >= end):
            self.last_guard = now
            try:
                s = self._guard_reply()
                guard_end = s['end']
                unrelated = bool(guard_end and guard_end != end)
                if not guard_end or unrelated:
                    reconciling = self._needs_guard_reconcile
                    was_guard_ok = self.guard_ok
                    self.guard_ok = False
                    if now >= end:
                        long_sleep = (now - end >= 120) or (gap >= 120 and prev_tick < end)
                        if not reconciling and not long_sleep and not unrelated:
                            self.guard_ok = True
                            self._finish_focus(now, expired=True, notify=self._can_prompt(now))
                        else:
                            self._recover_expired_focus(now, prev_tick, trust_prev_tick=was_guard_ok)
                            if unrelated and not reconciling:
                                self._set_protection_alert()
                                protection_alert = True
                                overlay('Focus stopped', 'Another blocking lease replaced this session.')
                    elif reconciling or unrelated:
                        self._recover_expired_focus(now, prev_tick, trust_prev_tick=was_guard_ok)
                        if unrelated and not reconciling:
                            self._set_protection_alert()
                            protection_alert = True
                            overlay('Focus stopped', 'Another blocking lease replaced this session.')
                    else:
                        self.guard_ok = True
                        self.clear()
                        self._set_protection_alert()
                        protection_alert = True
                        overlay('Focus stopped', 'System rules were released.')
                else:
                    self.guard_ok = True
                    if self._needs_guard_reconcile:
                        self._needs_guard_reconcile = False
                        self._recovery_status_hb = None
                        self._finalize_other_active_rows(self.state.get('start'), now, self.state, None)
                    if self.state.get('domains') != s['domains']:
                        self.state['domains'] = list(s['domains'])
                        write(self.data_dir / 'session.json', self.state)
                        self.publish()
            except (OSError, ValueError):
                reconciling = self._needs_guard_reconcile
                was_guard_ok = self.guard_ok
                if now >= end and not reconciling:
                    if gap >= 120 or now - end >= 120:
                        self._recover_expired_focus(now, prev_tick, trust_prev_tick=was_guard_ok)
                    else:
                        self.clear()
                if was_guard_ok or (now >= end and not reconciling):
                    self._set_protection_alert()
                    protection_alert = True
                    overlay(
                        'Blocking service unavailable',
                        'Check Focusdesk in the panel. System rules may still need recovery.',
                    )
                self.guard_ok = False
        elif phase == 'break' and now >= end:
            self.clear()
            if now - end < 120 and gap < 120:
                handoff = end

        if self.state.get('phase') == 'focus' and now < self.state.get('end', 0) and self.guard_ok:
            if now - self.state.get('heartbeat', 0) >= 15:
                self.state['heartbeat'] = int(now)
                write(self.data_dir / 'session.json', self.state)

        if self.state.get('phase') == 'focus' and self.state['profile'] == 'closed':
            missing = not (self.desktop and self.desktop.ready and self.desktop.can_minimize and self.clients())
            if missing and not self.degraded and self.guard_ok and not protection_alert:
                self._set_protection_alert()
                protection_alert = True
                overlay(
                    'Closed work coverage reduced',
                    'Reconnect the browser companion or COSMIC desktop. The system hostname block is still timed.',
                    [('Open Setup', self._open_setup)],
                )
                self.degraded = True
            elif not missing:
                self.degraded = False
        else:
            self.degraded = False

        if self.state.get('phase') == 'focus' and self.desktop and now < self.state['end']:
            app = self.desktop.app
            closed = self.state['profile'] == 'closed'
            if self._swept_app and (app != self._swept_app[0] or time.monotonic() >= self._swept_app[1]):
                self._swept_app = None
            if self._restricted(app) and (not closed or (not self._swept_app and self._available())):
                try:
                    minimized = self.desktop.minimize()
                except OSError:
                    minimized = False
                if minimized:
                    record_event(self.db, 'minimize', app, now_ts=now)
                if closed:
                    if self.pause_focus():
                        from ui import distraction_overlay
                        self.intervention = distraction_overlay(self, friendly_app(app))
                elif minimized:
                    last_toast = self._last_minimize_toast.get(app, 0)
                    if not self.quiet and not protection_alert and now - last_toast >= 20 and self._can_prompt(now):
                        self._last_minimize_toast[app] = now
                        overlay(
                            'Window minimized',
                            f'{friendly_app(app)} is restricted during {self.state["profile"]} mode.',
                            duration=4,
                        )

        self._update_timer()
        self.schedule(dt.datetime.fromtimestamp(now), gap)
        if handoff and not protection_alert and not self.starting and not self.state:
            self._break_handoff(now, handoff)
        self._check_nudges(now)
        self.sample(now)

        if int(now) != self._last_ui_sec:
            self._last_ui_sec = int(now)
            if self.window:
                self.window.tick_update()
            if now - self._last_status_write >= 4:
                self._write_status()

    def clear(self, finish_cap=None):
        dismiss_popup()
        self.unbroken = 0
        self.degraded = False
        self._needs_guard_reconcile = False
        self._recovery_status_hb = None
        if self.state.get('phase') == 'focus':
            now = int(time.time())
            cap = now if finish_cap is None else min(now, int(finish_cap))
            start = self.state.get('start')
            if start is not None:
                with self.db:
                    self.db.execute(
                        """UPDATE sessions SET finish=max(start, min(finish, ?)),
                           status=CASE WHEN finish<=? THEN 'completed' ELSE 'stopped' END
                           WHERE start=? AND status='active'""",
                        (cap, cap, start),
                    )
        if self.state.get('phase') == 'break':
            if self.window:
                self.window.save_pending_break_notes()
            item = self._eligible_work(self.state.get('work_id'))
            self.resume_id = item['id'] if item else None
        self.state = {}
        self.save()

    def tick(self):
        try:
            self.step()
        except Exception as e:
            print('Focusdesk:', e, file=sys.stderr, flush=True)
        return True

    def refresh_dashboard(self, *, work_only=False):
        if self.window:
            self.window.refresh_all(work_only=work_only)

    def dashboard(self):
        if self.window:
            self.window.refresh_all()
            self.window.present()
            return
        self.window = DashboardWindow(self)
        self.window.connect('destroy', lambda *_: setattr(self, 'window', None))
        self.window.present()


_lock_sample = (float('-inf'), True)
_lock_probe = None


def locked():
    """Return immediately and treat stale or unavailable logind data as locked."""
    global _lock_probe
    stamp, value = _lock_sample
    age = time.monotonic() - stamp
    if age >= 3 and (_lock_probe is None or not _lock_probe.is_alive()):
        def refresh():
            global _lock_sample
            result = _query_locked()
            _lock_sample = (time.monotonic(), result)

        _lock_probe = threading.Thread(target=refresh, daemon=True)
        _lock_probe.start()
    return age >= 6 or value


def _query_locked():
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
    if 'updated_at' in st and time.time() - st['updated_at'] > 20:
        print('Focusdesk status is stale. Cannot verify the running build.')
        print(f'On disk:  {version.LABEL}')
        return 1
    print(f"Running:  Focusdesk {st.get('version', 'unversioned')} · {st.get('build', 'unknown build')}")
    if st.get('build') != version.BUILD:
        print(f"On disk:  {version.LABEL} (different from running service)")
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
    if not sock_path.exists() and cmd == 'dashboard':
        try:
            subprocess.run(
                ['systemctl', '--user', 'start', 'focusdesk.service'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            deadline = time.time() + 3.0
            while not sock_path.exists() and time.time() < deadline:
                time.sleep(0.1)
        except (OSError, subprocess.TimeoutExpired):
            pass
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


def _park_cli(text):
    cleaned = ' '.join((text or '').split())[:240]
    if not cleaned:
        print('Provide a thought to park: focusdesk park "check arxiv paper"', file=sys.stderr)
        return 2
    sock_path = RUN / 'command'
    if sock_path.exists() and _send_daemon_cmd('park:' + cleaned) == 0:
        print('Parked to Focusdesk:', cleaned)
        return 0
    db = setup()
    try:
        add_park_item(db, cleaned, source='cli')
    finally:
        db.close()
    print('Parked to Focusdesk database:', cleaned)
    return 0


def main():
    os.umask(0o077)
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'dashboard'
    if cmd in ('--version', '-V', 'version'):
        print(version.LABEL)
        return
    if cmd in ('-h', '--help', 'help'):
        print(
            'Usage: focusdesk [--version|dashboard|start|next|starter|stop|pause-focus|resume-focus|'
            'pause|resume|toggle-pause|park <thought>|status|release|daemon]\n'
            'pause and resume control activity tracking only.'
        )
        return
    if cmd == 'release':
        print(guard('stop'))
        return
    if cmd == 'status':
        raise SystemExit(_print_status())
    if cmd == 'park':
        raise SystemExit(_park_cli(' '.join(sys.argv[2:])))
    if cmd in ('dashboard', 'start', 'next', 'starter', 'stop', 'pause-focus', 'resume-focus', 'pause', 'resume', 'toggle-pause'):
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
