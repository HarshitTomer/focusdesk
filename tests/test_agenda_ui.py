"""GTK tests for C1–C6 Day rendering, invalidation and shared start validation."""
import datetime as dt
import unittest
from unittest.mock import patch

import gi
gi.require_version('Gtk', '3.0')

import academics
import agenda
import agenda_ui
import desk
import goals
import test_app
import worklog
from test_ui_smoke import _find_widgets


def _labels(widget):
    return [w.get_text() for w in _find_widgets(widget, desk.Gtk.Label)]


def _buttons(widget):
    return [w.get_label() for w in _find_widgets(widget, desk.Gtk.Button) if w.get_label()]


class AgendaUiTests(unittest.TestCase):
    def setUp(self):
        self.case = test_app.AppIntegrationTests()
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.app = self.case.app
        self.db = self.app.db
        self.app.cfg.update(schedule=[], hide_on_focus_start=False)
        self.now = dt.datetime.combine(dt.date.today(), dt.time(9, 0))
        self.stamp = int(self.now.timestamp())
        self.clock = self.enterContext(patch('desk.time.time', return_value=self.stamp))
        self.enterContext(patch('desk.overlay'))
        self.enterContext(patch('desk.locked', return_value=False))
        now = self.now

        class FixedDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.combine(now.date(), now.time())

        self.enterContext(patch.object(agenda_ui.dt, 'datetime', FixedDateTime))
        self.enterContext(patch.object(agenda.dt, 'datetime', FixedDateTime))

    def task(self, title='Lab', **kw):
        return worklog.create(self.db, title, 'research', source='course', **kw)

    def window(self):
        if not desk.Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        self.app.dashboard()
        self.addCleanup(self.app.window.destroy)
        return self.app.window

    def test_day_page_renders_explicit_meanings_totals_and_long_title(self):
        day = self.now.date()
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218')
        academics.save_slot(self.db, cid, day.weekday(), '10:30', '11:30')
        agenda.save_block(self.db, day, 'Faculty sync', '11:00', 30, 'fixed')
        agenda.save_block(self.db, day, 'Tea break', '14:00', 15, 'break')
        agenda.save_block(self.db, day, 'CP routine', '15:00', 35, 'focus', [day.weekday()])
        long_title = 'Very long seminar preparation title that must keep start and end times clearly visible'
        w_auto = self.task(long_title)
        worklog.book(self.db, w_auto, int(dt.datetime.combine(day, dt.time(16, 0)).timestamp()), True, minutes=45)
        w_held = self.task('Missed lab')
        k_held = worklog.book(self.db, w_held, int(dt.datetime.combine(day, dt.time(17, 0)).timestamp()), False, minutes=30)
        worklog.decide(self.db, k_held, 'held')
        w_late = self.task('Late night proof')
        worklog.book(self.db, w_late, int(dt.datetime.combine(day, dt.time(23, 40)).timestamp()), False, minutes=50)
        # Eligible manual work (15 min).
        w_manual = self.task('Offline notes')
        worklog.update(self.db, w_manual, manual_minutes=15, manual_day=day.isoformat(), outcome='Progress')

        win = self.window()
        win.nav_buttons[9].clicked()
        page = win.day_page
        page.refresh()

        summary = page.summary.get_text()
        self.assertIn('Logged today 15m', summary)
        # Remaining: 35m (15:00) + 45m (16:00) + 20m (23:40–24:00) = 1h 40m.
        self.assertIn('Remaining 1h 40m', summary)
        self.assertIn('Open ', summary)
        self.assertIn('Target ', summary)
        self.assertIn('Overlaps', summary)

        all_text = ' | '.join(_labels(page.flow))
        self.assertIn('Class', all_text)
        self.assertIn('Leave by 10:20', all_text)
        self.assertIn('Busy', all_text)
        self.assertIn('Break', all_text)
        self.assertIn('Routine · Reminder · 35 min', all_text)
        self.assertIn('Auto-start · 45 min', all_text)
        self.assertIn('Needs review · In log · 30 min', all_text)
        self.assertIn('Until 00:30 tomorrow', all_text)
        self.assertIn('23:40', all_text)
        self.assertIn('24:00', all_text)
        self.assertIn('16:00', all_text)
        self.assertIn('16:45', all_text)

        btns = _buttons(page.flow)
        self.assertIn('Review', btns)
        self.assertIn('Start 35 min', btns)
        self.assertIn('Start 45 min', btns)
        self.assertNotIn('Start 30 min', btns)

        # Next day shows continuation with From yesterday and no second Start button.
        page.navigate(1)
        cont_text = ' | '.join(_labels(page.flow))
        self.assertIn('From yesterday', cont_text)
        self.assertIn('Previous day', _buttons(page.flow))
        self.assertNotIn('Start 50 min', _buttons(page.flow))

    def test_day_page_preview_to_appointment_keeps_key_and_avoids_per_row_goal_sql(self):
        day = self.now.date()
        for i in range(5):
            gid = goals.save(self.db, f'Goal {i}', 'daily', 'minutes', 15)
            agenda.save_block(self.db, day, f'Focus {i}', f'{10 + i:02d}:00', 25, 'focus',
                              [day.weekday()], goal_id=gid)

        win = self.window()
        page = win.day_page
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            page.refresh()
        finally:
            self.db.set_trace_callback(None)
        goal_selects = [q for q in queries if 'FROM goals WHERE id IN' in q]
        self.assertEqual(len(goal_selects), 1)

        preview_rows = [r for r in page.flow.get_children()
                        if hasattr(r, '_day_snapshot') and r._day_snapshot[0].get('title') == 'Focus 0']
        self.assertEqual(len(preview_rows), 1)
        preview_key = preview_rows[0]._day_key
        event = preview_rows[0]._day_snapshot[0]['event']
        slot_key = agenda.event_key(event)

        # Materialize the preview into an appointment with the same key.
        wid = worklog.create(self.db, 'Focus 0', 'research', 'schedule', now=self.stamp)
        due = int(dt.datetime.combine(day, dt.time(10, 0)).timestamp())
        worklog.book(self.db, wid, due, False, key=slot_key, minutes=25)
        page.refresh()

        after_rows = [r for r in page.flow.get_children()
                      if hasattr(r, '_day_snapshot') and r._day_snapshot[0].get('title') == 'Focus 0']
        self.assertEqual(len(after_rows), 1)
        self.assertEqual(after_rows[0]._day_key, preview_key)
        self.assertEqual(after_rows[0]._day_snapshot[0]['label'], 'Reminder')

    def test_day_page_shared_start_validation_double_click_and_hidden_next_week(self):
        day = self.now.date()
        wid = self.task('Write section')
        due = int(dt.datetime.combine(day, dt.time(10, 0)).timestamp())
        key = worklog.book(self.db, wid, due, False, minutes=40)
        event, = [e for e in agenda.day_events(self.db, day, self.app.cfg, self.now, {})
                  if agenda.event_key(e) == key]

        win = self.window()
        page = win.day_page
        page.refresh()

        # Double-click guard refuses when key is already in _acting_keys.
        self.app._acting_keys.add(key)
        try:
            with patch.object(self.app, 'schedule_action') as sched:
                ok = page.act(event, 'requested', day=day)
                self.assertFalse(ok)
                sched.assert_not_called()
        finally:
            self.app._acting_keys.discard(key)

        # Stale edit (minutes changed) refuses and triggers refresh.
        with self.db:
            self.db.execute('UPDATE appointments SET minutes=60 WHERE key=?', (key,))
        with patch.object(self.app, 'schedule_action') as sched, patch.object(win, 'feedback') as feedback:
            ok = page.act(event, 'requested', day=day)
            self.assertFalse(ok)
            sched.assert_not_called()
            feedback.assert_called_with('Plan changed', 'Check the updated times before continuing.')

        # Reset to match and verify busy/starting refusal.
        with self.db:
            self.db.execute('UPDATE appointments SET minutes=40 WHERE key=?', (key,))
        self.app.starting = True
        try:
            with patch.object(self.app, 'schedule_action') as sched, patch.object(win, 'feedback') as feedback:
                ok = page.act(event, 'requested', day=day)
                self.assertFalse(ok)
                sched.assert_not_called()
                feedback.assert_called_with('Finish or pause first', 'A timer or queued start is already active.')
        finally:
            self.app.starting = False

        # In-memory cfg change marks Day stale with zero SQL.
        page.refresh()
        self.assertFalse(page.is_stale(self.now))
        self.app.cfg['daily_goal_minutes'] += 30
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            self.assertTrue(page.is_stale(self.now))
        finally:
            self.db.set_trace_callback(None)
        self.assertEqual(queries, [])

        # Hidden Day tab pointing to next week navigates to today before moving today's event.
        page.navigate(7)
        self.assertEqual(page.day, day + dt.timedelta(days=7))
        with patch.object(desk.Gtk.Dialog, 'run', return_value=desk.Gtk.ResponseType.CANCEL):
            page.move(event, day=day)
        self.assertEqual(page.day, day)


if __name__ == '__main__':
    unittest.main()
