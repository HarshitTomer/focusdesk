"""GTK UI tests for Focus dashboard (Ticket E)."""
import datetime as dt
import tempfile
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
import planning
import ui
import worklog
from test_ui_smoke import FakeDesktop, _find_widgets


def _drain():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)


def _labels(container):
    return [w.get_text() for w in _find_widgets(container, Gtk.Label) if w.get_visible()]


def _buttons(container):
    return {w.get_label(): w for w in _find_widgets(container, Gtk.Button) if w.get_label() and w.get_visible()}


def _fixed_now(target):
    class FixedNow(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(target.year, target.month, target.day, target.hour, target.minute,
                       target.second, target.microsecond, tzinfo=tz)
    return FixedNow


class FocusDashboardUiTests(unittest.TestCase):
    def setUp(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'conf').mkdir(mode=0o700)
        core.write(root / 'conf/settings.json', core.BASE | {
            'schedule': [],
            'routine': {},
            'minutes': 15,
            'break_minutes': 5,
            'daily_goal_minutes': 120,
            'hide_on_focus_start': False,
            'quiet_popups': True,
        })
        self.guard_end = [0]
        self.wall = [dt.datetime.combine(dt.date.today(), dt.time(9, 40)).timestamp()]

        def fake_guard(op='status', minutes=0):
            now = int(self.wall[0])
            if op == 'start':
                self.guard_end[0] = now + int(minutes or 0) * 60
            elif op == 'resume':
                self.guard_end[0] = now + int(minutes or 0)
            elif op == 'extend':
                self.guard_end[0] = max(self.guard_end[0], now) + int(minutes or 0) * 60
            elif op == 'stop':
                self.guard_end[0] = 0
            return {'end': self.guard_end[0], 'domains': ['blocked.invalid'] if self.guard_end[0] else []}

        p_time = patch('time.time', lambda: self.wall[0])
        p_lock = patch.object(desk, 'locked', lambda: False)
        p_ov = patch.object(desk, 'overlay', lambda *_a, **_k: None)
        p_ui_ov = patch.object(ui, 'overlay', lambda *_a, **_k: None)
        for p in (p_time, p_lock, p_ov, p_ui_ov):
            p.start()
            self.addCleanup(p.stop)

        self.app = desk.App(
            conf_dir=root / 'conf',
            data_dir=root / 'data',
            run_dir=root / 'run',
            guard_fn=fake_guard,
            enable_tray=False,
            enable_desktop=False,
            enable_timer=False,
        )
        self.addCleanup(self.app.db.close)
        self.addCleanup(self.app.lock.close)
        self.addCleanup(self.app.cmd.close)
        self.addCleanup(ui.dismiss_popup)
        self.app.desktop = FakeDesktop()
        self.app.clients = lambda: [{'family': 'chromium'}]
        self.now = dt.datetime.combine(dt.date.today(), dt.time(9, 40))

    def _window(self):
        self.app.dashboard()
        win = self.app.window
        self.addCleanup(win.destroy)
        _drain()
        return win

    def _set_empty_routine(self):
        tpl = {'wake': '00:00', 'bed': '23:59', 'breaks': {}}
        self.app.cfg['routine'] = {'usual': tpl, 'weekend': tpl, 'weekend_days': [5, 6], 'overrides': {}}

    def test_due_reminder_starts_exact_booking_and_links_open_today_views(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(self.app.db, 'Define the research deliverable', 'closed',
                             action='Write the success metric', now=ts - 3600)
        worklog.update(self.app.db, wid, result='Scope agreed')
        key = worklog.book(self.app.db, wid, ts, False, minutes=90)
        dup = worklog.create(self.app.db, 'Define the research deliverable', 'research', now=ts - 3000)
        dup_key = worklog.book(self.app.db, dup, int(self.now.replace(hour=14, minute=0).timestamp()), False, minutes=30)
        agenda.save_block(self.app.db, self.now.date(), 'Lunch', '12:30', 45, 'break')
        extra = worklog.create(self.app.db, 'Evening summary', 'research', now=ts - 2000)
        worklog.book(self.app.db, extra, int(self.now.replace(hour=18, minute=0).timestamp()), True, minutes=20)

        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn), patch.object(desk.dt, 'datetime', fn), \
                patch.object(planning, 'build_plan', side_effect=AssertionError('must not call 7-day plan')):
            win = self._window()
            win._refresh_today_card()
            _drain()

            self.assertTrue(win.focus_dashboard_box.get_visible())
            primary_text = '\n'.join(_labels(win.focus_primary_box))
            self.assertIn('REMINDER NOW', primary_text)
            self.assertIn('09:40–11:10 · 1 h 30 min', primary_text)
            self.assertIn('Define the research deliverable', primary_text)
            self.assertIn('Next · Write the success metric', primary_text)
            self.assertIn('Checkpoint · Scope agreed', primary_text)
            self.assertIn('Closed work', primary_text)

            later_text = '\n'.join(_labels(win.focus_later_box))
            self.assertIn('Lunch', later_text)
            self.assertIn('Define the research deliverable · Reminder', later_text)
            self.assertIn('2 more', later_text)
            self.assertNotIn('09:40–11:10', later_text)
            self.assertTrue(any(r['id'] == dup_key for r in win._focus_dashboard['later_rows']))

            # Full day navigates to page 9 on today even when Day was on a future date.
            win.day_page.navigate(3)
            _buttons(win.focus_later_box)['Full day'].clicked()
            _drain()
            self.assertEqual(win.notebook.get_current_page(), 9)
            self.assertEqual(win.day_page.day, self.now.date())

            # All today's tasks opens page 8 on Today view.
            win.tasks_page._set_status('open')
            win.notebook.set_current_page(0)
            _buttons(win.focus_later_box)["All today's tasks"].clicked()
            _drain()
            self.assertEqual(win.notebook.get_current_page(), 8)
            self.assertEqual(win.tasks_page.filter_status, 'today')

            # Back on Focus, starting the due booking uses the safe API with booked 90 min (not 15).
            win.notebook.set_current_page(0)
            win._refresh_today_card()
            _drain()
            _buttons(win.focus_primary_box)['Start 90 min'].clicked()
            _drain()

        self.assertEqual(self.app.state.get('phase'), 'focus')
        self.assertEqual(self.app.state.get('work_id'), wid)
        self.assertEqual(self.app.state.get('profile'), 'closed')
        self.assertGreater(self.app.remaining_seconds(), 89 * 60)
        self.assertEqual(worklog.appointment(self.app.db, key)['decision'], 'protected')
        self.assertEqual(win.selected_minutes, 15)
        self.assertFalse(win.focus_dashboard_box.get_visible())

    def test_draft_preserved_across_tabs_planner_move_and_due_alert(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(self.app.db, 'Planner task', 'research', now=ts - 3600)
        key = worklog.book(self.app.db, wid, int(self.now.replace(hour=13, minute=0).timestamp()), False, minutes=45)

        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn), patch.object(desk.dt, 'datetime', fn):
            win = self._window()
            win._refresh_today_card()
            win.goal_entry.set_text('My unsaved research goal')
            win.first_entry.set_text('Draft first step')
            win.goal_entry.select_region(3, 10)
            _drain()

            # Switch tab while planner moves the reminder to NOW.
            win.notebook.set_current_page(8)
            _drain()
            worklog.decide(self.app.db, key, 'snoozed', ts)
            win._last_mode = 'hidden'
            win.notebook.set_current_page(0)
            win._refresh_hero_static()
            win._refresh_today_card()
            _drain()

            # Draft and selection remain intact; clearly named alert appears without overwriting input.
            self.assertEqual(win.goal_entry.get_text(), 'My unsaved research goal')
            self.assertEqual(win.first_entry.get_text(), 'Draft first step')
            self.assertEqual(win.goal_entry.get_selection_bounds(), (3, 10))
            alert_text = '\n'.join(_labels(win.focus_alert_box))
            self.assertIn('Planner task', alert_text)
            self.assertIn('draft kept', alert_text)
            self.assertEqual(self.app.state, {})

    def test_simultaneous_reminders_protected_time_and_empty_day(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        # Empty day has no fabricated default research title.
        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn):
            win = self._window()
            win._refresh_today_card()
            _drain()
            empty_text = '\n'.join(_labels(win.focus_primary_box))
            self.assertIn('Nothing scheduled today', empty_text)
            self.assertNotIn('Advance my current research task', empty_text)

        # Simultaneous reminders show View all; ongoing class names commitment & end.
        cid = academics.save_course(self.app.db, 'Networks', code='CS 224')
        academics.save_slot(self.app.db, cid, self.now.weekday(), '09:00', '10:30', room='LH 101')
        w1 = worklog.create(self.app.db, 'Task A', 'research', now=ts - 600)
        w2 = worklog.create(self.app.db, 'Task B', 'research', now=ts - 500)
        worklog.book(self.app.db, w1, ts, False, minutes=30)
        worklog.book(self.app.db, w2, ts, False, minutes=30)
        with patch.object(ui.dt, 'datetime', fn):
            win._refresh_today_card()
            _drain()
            alert_text = '\n'.join(_labels(win.focus_alert_box))
            self.assertIn('2 reminders due now', alert_text)
            self.assertIn('View all', _buttons(win.focus_alert_box))
            self.assertIn('CS 224', alert_text)
            self.assertIn('until 10:30', alert_text)

    def test_active_checkpoint_pause_break_and_steady_countdown_zero_sql(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(self.app.db, 'Proof draft', 'research', action='Check lemma 2', now=ts - 600)
        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn), patch.object(desk.dt, 'datetime', fn):
            win = self._window()
            win._select_work(worklog.get(self.app.db, wid))
            win._on_start_clicked(25)
            _drain()
            self.assertEqual(self.app.state.get('phase'), 'focus')
            self.assertFalse(win.focus_dashboard_box.get_visible())
            self.assertTrue(win.active_box.get_visible())
            self.assertTrue(win.focus_pause_btn.get_visible())
            self.assertTrue(win.finish_btn.get_visible())
            self.assertTrue(win.checkpoint_btn.get_visible())

            # Steady active countdown performs zero SQL and skips _refresh_today_card.
            win._tick_clients = self.app.clients()
            win._display_minute = int(self.wall[0] // 60)
            win._clients_due = float('inf')
            sql = []
            self.app.db.set_trace_callback(sql.append)
            try:
                with patch.object(win, '_refresh_today_card', wraps=win._refresh_today_card) as today_spy:
                    self.wall[0] += 1
                    win.tick_update()
            finally:
                self.app.db.set_trace_callback(None)
            self.assertEqual(sql, [])
            today_spy.assert_not_called()

            # Saving checkpoint updates inline feedback without ending the attempt.
            orig_start = self.app.state['start']

            class TrackDialog(Gtk.Dialog):
                def run(self):
                    for e in _find_widgets(self.get_content_area(), Gtk.Entry):
                        if e.get_placeholder_text() == 'Result or blocker':
                            e.set_text('Lemma 2 holds for n >= 3')
                    return Gtk.ResponseType.OK

            with patch.object(ui.Gtk, 'Dialog', TrackDialog):
                win._save_checkpoint()
            _drain()
            self.assertEqual(self.app.state['start'], orig_start)
            self.assertEqual(worklog.get(self.app.db, wid)['result'], 'Lemma 2 holds for n >= 3')
            self.assertIn('Checkpoint saved', win.active_checkpoint_feedback.get_text())
            self.assertTrue(win.active_checkpoint_feedback.get_visible())

            # Pause explains frozen clock; break (after >= 10 active min) exposes Continue & End break.
            self.app.toggle_focus_pause()
            _drain()
            self.assertEqual(self.app.state['phase'], 'paused')
            self.assertIn('Timer frozen', win.active_rules_label.get_text())
            self.app.toggle_focus_pause()
            self.wall[0] += 11 * 60
            self.app.finish_early()
            _drain()
            self.assertEqual(self.app.state.get('phase'), 'break')
            self.assertTrue(win.break_box.get_visible())
            self.assertTrue(win.end_break_btn.get_visible())
            self.assertTrue(win.continue_btn.get_visible())

    def test_small_window_680x720_and_keyboard_focus_retention(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(
            self.app.db,
            'Long deliverable title that wraps cleanly on narrow virtual screens without overflow',
            'research',
            action='Write the concise verification summary',
            now=ts - 3600,
        )
        worklog.book(self.app.db, wid, ts, False, minutes=60)
        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn):
            win = self._window()
            win.resize(680, 720)
            win._refresh_today_card()
            for _ in range(5):
                _drain()

            start_btn = win._focus_controls[('primary_start', worklog.pending_for(self.app.db, wid)['key'])]
            start_btn.grab_focus()
            _drain()
            # Refreshing on an idle minute preserves keyboard focus on the Start action.
            win._refresh_today_card()
            _drain()
            focused = win.get_focus()
            self.assertIsInstance(focused, Gtk.Button)
            self.assertEqual(focused.get_label(), 'Start 60 min')

            # Small window requires no horizontal scrolling on Focus tab.
            win_min_w, _ = win.get_preferred_width()
            dash_min_w, dash_nat_w = win.focus_dashboard_box.get_preferred_width()
            prim_min_w, prim_nat_w = win.focus_primary_box.get_preferred_width()
            self.assertLessEqual(win_min_w, 680)
            self.assertLessEqual(dash_min_w, 644)
            self.assertLessEqual(dash_nat_w, 644)
            self.assertLessEqual(prim_min_w, 644)
            self.assertLessEqual(prim_nat_w, 644)


if __name__ == '__main__':
    unittest.main()
