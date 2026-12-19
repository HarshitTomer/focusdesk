"""Isolated regression checks for dashboard refresh caching and invalidation."""
import contextlib
import datetime as dt
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk

import academics
import agenda
import core
import desk
import ui
import worklog

_DT, _DATE = dt.datetime, dt.date
BASE = _DT(2026, 10, 14, 10, 15, 0)  # Wed 10:15


class _FakeDesktop:
    ready = True
    can_minimize = True
    idle = False
    app = 'com.system76.CosmicTerm'
    windows = {}


def _drain():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)


def _texts(widget):
    found = []
    if isinstance(widget, Gtk.Label):
        found.append(widget.get_text())
    elif isinstance(widget, Gtk.Button):
        text = widget.get_label()
        if text:
            found.append(text)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found.extend(_texts(child))
    return found


class RefreshTests(unittest.TestCase):
    def setUp(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        desk._ensure_gui()
        self.clock = {'wall': BASE.timestamp(), 'mono': 1000.0}
        self.guard_end = 0
        clock = self.clock

        class _NowDate(_DATE):
            @classmethod
            def today(cls):
                d = _DT.fromtimestamp(clock['wall']).date()
                return cls(d.year, d.month, d.day)

        class _NowDatetime(_DT):
            @classmethod
            def now(cls, tz=None):
                d = _DT.fromtimestamp(clock['wall'], tz=tz)
                return cls(d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond, d.tzinfo)

            @classmethod
            def today(cls):
                return cls.now()

        def fake_guard(op='status', minutes=None):
            now = int(clock['wall'])
            if op == 'start':
                self.guard_end = now + int(minutes or 0) * 60
            elif op == 'resume':
                self.guard_end = now + int(minutes or 0)
            elif op == 'extend':
                self.guard_end = max(self.guard_end, now) + int(minutes or 0) * 60
            elif op == 'stop':
                self.guard_end = 0
            return {'end': self.guard_end, 'domains': ['social.invalid'] if self.guard_end else []}

        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='focusdesk-refresh-')))
        (root / 'conf').mkdir(mode=0o700)
        core.write(root / 'conf/settings.json', core.BASE | {'hide_on_focus_start': False, 'quiet_popups': True})
        for target, attr, val in (
            (dt, 'date', _NowDate),
            (dt, 'datetime', _NowDatetime),
            (desk, 'locked', lambda: False),
            (core, 'system_domains', lambda *_a, **_k: []),
            (ui, 'system_domains', lambda *_a, **_k: []),
            (desk, 'overlay', lambda *_a, **_k: None),
            (ui, 'overlay', lambda *_a, **_k: None),
            (desk, 'dismiss_popup', lambda: None),
            (ui, 'dismiss_popup', lambda: None),
        ):
            stack.enter_context(patch.object(target, attr, val))
        stack.enter_context(patch('time.time', lambda: clock['wall']))
        stack.enter_context(patch('time.monotonic', lambda: clock['mono']))
        self.app = desk.App(
            conf_dir=root / 'conf',
            data_dir=root / 'data',
            run_dir=root / 'run',
            guard_fn=fake_guard,
            enable_tray=False,
            enable_desktop=False,
            enable_timer=False,
        )
        for cb in (self.app.cmd.close, self.app.lock.close, self.app.db.close, ui.dismiss_popup):
            stack.callback(cb)
        self.app.desktop = _FakeDesktop()
        self.app.clients = lambda: [{'family': 'chromium', 'host': 'arxiv.org', 'at': int(clock['wall'])}]
        self.stack = stack

    def _open_dashboard(self):
        self.app.dashboard()
        win = self.app.window
        self.stack.callback(win.destroy)
        _drain()
        win.tick_update()
        _drain()
        return win

    def _trace_sql(self, fn):
        statements = []
        self.app.db.set_trace_callback(statements.append)
        try:
            fn()
        finally:
            self.app.db.set_trace_callback(None)
        return statements

    def test_unmarked_cache_hits_and_invalidates_on_time_data_and_midnight(self):
        today = BASE.date()
        cid = academics.save_course(
            self.app.db,
            name='Algorithms',
            code='CS 201',
            term='Autumn 2026',
            start_day=today.isoformat(),
            end_day=(today + dt.timedelta(days=30)).isoformat(),
            today=today,
        )
        early_sid = academics.save_slot(self.app.db, cid, today.weekday(), '08:00', '09:00')
        academics.save_slot(self.app.db, cid, today.weekday(), '10:00', '10:50')

        with patch('academics.unmarked_classes', wraps=academics.unmarked_classes) as spy:
            win = self._open_dashboard()
            self.assertIn('1 unmarked class', _texts(win.class_banner))
            spy.reset_mock()

            for minute in (16, 49):
                self.clock['wall'] = BASE.replace(minute=minute).timestamp()
                self.clock['mono'] += 60.0
                win.tick_update()
                self.assertEqual(spy.call_count, 0)
                self.assertIn('1 unmarked class', _texts(win.class_banner))

            # Crossing class end (or waking past it) invalidates the cache.
            self.clock['wall'] = BASE.replace(minute=50).timestamp()
            self.clock['mono'] += 60.0
            win.tick_update()
            self.assertEqual(spy.call_count, 1)
            self.assertIn('2 unmarked classes', _texts(win.class_banner))

            # Reversing wall clock invalidates and recalculates the earlier count.
            self.clock['wall'] = BASE.replace(minute=40).timestamp()
            self.clock['mono'] += 60.0
            win.tick_update()
            self.assertEqual(spy.call_count, 2)
            self.assertIn('1 unmarked class', _texts(win.class_banner))

            self.clock['wall'] = BASE.replace(minute=41).timestamp()
            self.clock['mono'] += 60.0
            win.tick_update()
            self.assertEqual(spy.call_count, 2)

            # Same-connection DB write invalidates without refresh_all().
            academics.mark_attendance(
                self.app.db, cid, today.isoformat(), '08:00', '09:00', 'Lecture',
                'Present', slot_id=early_sid, now=int(self.clock['wall']),
            )
            self.clock['wall'] = BASE.replace(minute=42).timestamp()
            self.clock['mono'] += 60.0
            win.tick_update()
            self.assertEqual(spy.call_count, 3)
            self.assertFalse(any('unmarked class' in text for text in _texts(win.class_banner)))

            # Separate-connection DB write invalidates via PRAGMA data_version.
            conn2 = sqlite3.connect(self.app.data_dir / 'history.sqlite')
            try:
                with conn2:
                    conn2.execute('DELETE FROM attendance_log')
            finally:
                conn2.close()
            self.clock['wall'] = BASE.replace(minute=43).timestamp()
            self.clock['mono'] += 60.0
            win.tick_update()
            self.assertEqual(spy.call_count, 4)
            self.assertIn('1 unmarked class', _texts(win.class_banner))

            # Midnight rollover triggers refresh_all() and recomputes for the new date.
            self.clock['wall'] = _DT(2026, 10, 15, 0, 1, 0).timestamp()
            self.clock['mono'] += 60.0
            win.tick_update()
            self.assertEqual(spy.call_count, 5)

    def test_day_clean_switch_skips_rebuild_and_refreshes_when_stale(self):
        win = self._open_dashboard()
        with patch.object(win.day_page, 'refresh', wraps=win.day_page.refresh) as spy:
            win.notebook.set_current_page(9)
            _drain()
            self.assertEqual(spy.call_count, 1)
            self.assertNotIn(9, win._dirty_pages)

            win.notebook.set_current_page(0)
            _drain()
            sql = self._trace_sql(lambda: win.notebook.set_current_page(9))
            _drain()
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(sql, [])

            # Minute rollover while Day is hidden dirties and rebuilds Day on return.
            win.notebook.set_current_page(0)
            _drain()
            self.clock['wall'] = BASE.replace(minute=16).timestamp()
            self.clock['mono'] += 60.0
            win.tick_update()
            self.assertIn(9, win._dirty_pages)
            win.notebook.set_current_page(9)
            _drain()
            self.assertEqual(spy.call_count, 2)
            self.assertIn('10:16', win.day_page.now_line.get_text())

            # App refresh_all() while Day is hidden marks Day dirty and renders new data.
            win.notebook.set_current_page(0)
            _drain()
            agenda.save_block(self.app.db, BASE.date(), 'Block A', '14:00', 30, 'fixed')
            win.refresh_all()
            self.assertIn(9, win._dirty_pages)
            win.notebook.set_current_page(9)
            _drain()
            self.assertEqual(spy.call_count, 3)
            self.assertIn('Block A', _texts(win.day_page.flow))

            # Direct DB write without refresh_all() still invalidates Day via total_changes.
            win.notebook.set_current_page(0)
            _drain()
            agenda.save_block(self.app.db, BASE.date(), 'Block B', '15:00', 30, 'fixed')
            win.notebook.set_current_page(9)
            _drain()
            self.assertEqual(spy.call_count, 4)
            self.assertIn('Block B', _texts(win.day_page.flow))

            # Wake across minutes before tick_update() still refreshes Day.
            win.notebook.set_current_page(0)
            _drain()
            self.clock['wall'] = BASE.replace(minute=46).timestamp()
            self.clock['mono'] += 1800.0
            win.notebook.set_current_page(9)
            _drain()
            self.assertEqual(spy.call_count, 5)
            self.assertIn('10:46', win.day_page.now_line.get_text())

            # Midnight crossing before tick_update() refreshes Day and dirties Focus.
            win.notebook.set_current_page(0)
            _drain()
            self.clock['wall'] = _DT(2026, 10, 15, 0, 5, 0).timestamp()
            self.clock['mono'] += 60.0
            win.notebook.set_current_page(9)
            _drain()
            self.assertEqual(spy.call_count, 6)
            self.assertIn('15 Oct', win.day_page.caption.get_text())
            self.assertIn(0, win._dirty_pages)

    def test_steady_active_countdown_zero_sql_keeps_protection_and_client_status(self):
        wid = worklog.create(self.app.db, 'Write proof', 'research', 'course', 'Draft lemma', now=int(BASE.timestamp()))
        win = self._open_dashboard()
        self.app.start(overrides={'work_id': wid, 'minutes': 25, 'profile': 'research'}, sync=True)
        _drain()
        win.notebook.set_current_page(0)
        win.tick_update()
        _drain()

        with (
            patch.object(win, '_refresh_today_card', wraps=win._refresh_today_card) as today_card,
            patch.object(win.tasks_page, 'refresh', wraps=win.tasks_page.refresh) as tasks_refresh,
            patch.object(win.day_page, 'refresh', wraps=win.day_page.refresh) as day_refresh,
        ):
            self.clock['wall'] = (BASE + dt.timedelta(seconds=5)).timestamp()
            self.clock['mono'] += 1.0
            sql = self._trace_sql(win.tick_update)
            self.assertEqual(sql, [])
            today_card.assert_not_called()
            tasks_refresh.assert_not_called()
            day_refresh.assert_not_called()
            self.assertEqual(win.active_timer.get_text(), '24:55')

            # Protection and client status still refresh when due, with zero SQL.
            self.app.guard_ok = False
            self.app.clients = lambda: []
            self.clock['wall'] = (BASE + dt.timedelta(seconds=6)).timestamp()
            self.clock['mono'] += 4.0
            sql = self._trace_sql(win.tick_update)
            self.assertEqual(sql, [])
            self.assertTrue(win.coverage.get_visible())
            tooltip = win.coverage.get_tooltip_text()
            self.assertIn('Check blocking service', tooltip)
            self.assertIn('Browser offline', tooltip)

    def test_ready_mode_controls_dirty_tasks_only_on_change(self):
        win = self._open_dashboard()
        win._dirty_pages.discard(8)
        win._on_minutes_spin(win.minutes_spin)
        self.assertNotIn(8, win._dirty_pages)
        win._set_profile(win.selected_profile)
        self.assertNotIn(8, win._dirty_pages)

        win._set_duration(win.selected_minutes + 5)
        self.assertIn(8, win._dirty_pages)

        win._dirty_pages.discard(8)
        other = 'closed' if win.selected_profile == 'research' else 'research'
        win._set_profile(other)
        self.assertIn(8, win._dirty_pages)

    def test_update_work_invalidates_only_task_pages(self):
        wid = worklog.create(self.app.db, 'Draft paper', 'research', 'course', 'Outline')
        win = self._open_dashboard()
        win.notebook.set_current_page(6)
        _drain()
        win._dirty_pages = {1}
        with (
            patch.object(win, '_refresh_header', wraps=win._refresh_header) as header,
            patch.object(win.timetable_page, 'refresh', wraps=win.timetable_page.refresh) as timetable,
            patch.object(win, '_refresh_rules', wraps=win._refresh_rules) as rules,
        ):
            self.app.update_work(wid, task='Draft paper v2')
            header.assert_called_once()
            timetable.assert_not_called()
            self.assertEqual(win._dirty_pages, {0, 1, 2, 5, 7, 8, 9})
            win.notebook.set_current_page(1)
            _drain()
            rules.assert_called_once()
            self.app.save()
            self.assertEqual(win._dirty_pages, {0, 2, 3, 4, 5, 6, 7, 8, 9})

    def test_tab_switch_to_day_updates_display_minute_on_rollover(self):
        win = self._open_dashboard()
        win._dirty_pages.clear()
        self.clock['wall'] += 60
        expected_minute = int(self.clock['wall'] // 60)
        win._on_tab_switch(win.notebook, None, 9)
        self.assertEqual(win._display_minute, expected_minute)
        self.assertEqual(win._dirty_pages, {0, 2, 3, 5, 6, 7, 8})
        # Switching back to Day within the same minute must not re-dirty pages before tick.
        win._dirty_pages.clear()
        win._on_tab_switch(win.notebook, None, 9)
        self.assertEqual(win._dirty_pages, set())

    def test_unmarked_count_skips_expired_regular_slots_for_next_end_ts(self):
        win = self._open_dashboard()
        yesterday = (BASE.date() - dt.timedelta(days=1)).isoformat()
        cid = academics.save_course(
            self.app.db, 'Finished Course', code='CS 999',
            start_day=(BASE.date() - dt.timedelta(days=10)).isoformat(),
            end_day=yesterday, today=BASE.date(),
        )
        expired_regular = {
            'course_id': cid,
            'slot_id': 1,
            'override_id': None,
            'attendance_status': '',
            'end_ts': int(BASE.timestamp()) + 3600,
        }
        extra_future_end = int(BASE.timestamp()) + 7200
        extra_override = {
            'course_id': cid,
            'slot_id': None,
            'override_id': 5,
            'attendance_status': '',
            'end_ts': extra_future_end,
        }
        win._unmarked_cache = None
        with (
            patch.object(academics, 'unmarked_classes', return_value=[]),
            patch.object(academics, 'day_classes', return_value=[expired_regular]),
        ):
            self.assertEqual(win._unmarked_count(BASE), 0)
            self.assertIsNone(win._unmarked_cache[2])
        win._unmarked_cache = None
        with (
            patch.object(academics, 'unmarked_classes', return_value=[]),
            patch.object(academics, 'day_classes', return_value=[expired_regular, extra_override]),
        ):
            self.assertEqual(win._unmarked_count(BASE), 0)
            self.assertEqual(win._unmarked_cache[2], extra_future_end)


if __name__ == '__main__':
    unittest.main()
