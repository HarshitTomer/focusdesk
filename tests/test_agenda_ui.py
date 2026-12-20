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
import planner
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
        w_now = self.task('Current draft')
        worklog.book(self.db, w_now, int(dt.datetime.combine(day, dt.time(8, 45)).timestamp()), False, minutes=60)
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
        # Remaining: 45m (09:00–09:45) + 35m (15:00) + 45m (16:00) + 20m (23:40–24:00) + 30m held = 2h 55m.
        self.assertIn('Remaining 2h 55m', summary)
        self.assertIn('Open ', summary)
        self.assertIn('Target ', summary)
        self.assertIn('Overlaps', summary)

        all_text = ' | '.join(_labels(page.flow))
        self.assertIn('Class', all_text)
        self.assertIn('Travel 10:20–10:30', all_text)
        self.assertIn('Leave by 10:20', all_text)
        self.assertIn('Overlaps Faculty sync 11:00–11:30', all_text)
        self.assertIn('Busy', all_text)
        self.assertIn('Break', all_text)
        self.assertIn('Routine · Reminder · 35 min', all_text)
        self.assertIn('Auto-start · 45 min', all_text)
        self.assertIn('Needs review · Reminder held · 30 min', all_text)
        self.assertIn('Until 00:30 tomorrow', all_text)
        self.assertIn('23:40', all_text)
        self.assertIn('24:00', all_text)
        self.assertIn('16:00', all_text)
        self.assertIn('16:45', all_text)
        self.assertIn('Now', all_text)

        btns = _buttons(page.flow)
        self.assertIn('Review', btns)
        # Current eligible reminder gets Start N min; future movable ones get Move….
        self.assertIn('Start 45 min', btns)
        self.assertIn('Move…', btns)
        self.assertNotIn('Start 35 min', btns)
        self.assertEqual(btns.count('Start 45 min'), 1)
        self.assertNotIn('Start 30 min', btns)

        # Next day shows continuation with From yesterday and no second Start button.
        page.navigate(1)
        cont_text = ' | '.join(_labels(page.flow))
        self.assertIn('From yesterday', cont_text)
        self.assertIn('Open original day', _buttons(page.flow))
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

    def test_ticket_f_day_gap_move_stale_conflict_provenance_and_palette_navigation(self):
        import launcher_data
        from date_time_ui import TimePicker

        day = self.now.date()
        # Same-named tasks and a task whose source='planner' (not provenance by itself).
        w_a = worklog.create(self.db, 'Paper', 'research', source='planner', now=self.stamp - 3600)
        w_b = worklog.create(self.db, 'Paper', 'research', source='manual', now=self.stamp - 3500)
        k_a = worklog.book(self.db, w_a, int(dt.datetime.combine(day, dt.time(10, 0)).timestamp()), False, minutes=30)
        k_b = worklog.book(self.db, w_b, int(dt.datetime.combine(day, dt.time(14, 0)).timestamp()), False, minutes=30)
        # Planner-owned fixed block (real provenance) plus repeating focus block.
        agenda.save_block(self.db, day, 'Mentor sync', '12:00', 30, 'fixed', planner_owned=True)
        agenda.save_block(self.db, day, 'Daily drill', '16:00', 30, 'focus', [day.weekday()])
        # Routine proposal card using planner's real schema (fresh copy per call).
        proposal = dict(
            id=1, status='pending',
            revision=planner.routine_revision(self.app.cfg),
            profile='meals',
            changes={'breaks': {'Lunch': ['13:00', '13:45']}},
            reason='Match lab hours',
        )
        with patch.object(planner, 'routine_proposal', side_effect=lambda *_a: dict(proposal)):
            win = self.window()
            # Start in Day on a future date, then use Ctrl+K commands.
            win.notebook.set_current_page(9)
            win.day_page.navigate(3)
            self.assertEqual(win.day_page.day, day + dt.timedelta(days=3))

            today_tasks_cmd = next(
                i for i in launcher_data.palette_items(self.db, cfg=self.app.cfg, now=self.now)
                if i.get('command') == 'today_tasks'
            )
            win._execute_palette_item(today_tasks_cmd)
            self.assertEqual(win.notebook.get_current_page(), 8)
            self.assertEqual(win.tasks_page.filter_status, 'today')

            open_day_cmd = next(
                i for i in launcher_data.palette_items(self.db, cfg=self.app.cfg, now=self.now)
                if i.get('command') == 'open_today_day'
            )
            win._execute_palette_item(open_day_cmd)
            self.assertEqual(win.notebook.get_current_page(), 9)
            self.assertEqual(win.day_page.day, day)

            # Provenance: Mentor sync shows Connected planner; Muse-sourced Paper does NOT.
            suggestion_text = ' | '.join(_labels(win.day_page.suggestion))
            self.assertIn('Connected planner reason', suggestion_text)
            self.assertIn('Approve', _buttons(win.day_page.suggestion))
            self.assertIn('Reject', _buttons(win.day_page.suggestion))
            mentor_row, = [r for r in win.day_page.flow.get_children()
                           if hasattr(r, '_day_snapshot') and r._day_snapshot[0].get('title') == 'Mentor sync']
            self.assertIn('Connected planner', ' | '.join(_labels(mentor_row)))
            paper_a_row, = [r for r in win.day_page.flow.get_children()
                            if hasattr(r, '_day_snapshot') and r._day_snapshot[0].get('id') == k_a]
            self.assertNotIn('Connected planner', ' | '.join(_labels(paper_a_row)))

            # Repeating block More menu uses F3 explicit labels.
            drill_row, = [r for r in win.day_page.flow.get_children()
                          if hasattr(r, '_day_snapshot') and r._day_snapshot[0].get('title') == 'Daily drill']
            menu_btn, = _find_widgets(drill_row, desk.Gtk.MenuButton)
            menu_labels = _buttons(menu_btn.get_popover())
            self.assertIn('Edit future repeats', menu_labels)
            self.assertIn('Skip this occurrence', menu_labels)
            self.assertIn('Start early · 30 min', menu_labels)

            # Move a booking via + Plan gap editor: Existing task default, shows original time,
            # offers Move existing reminder, moves SAME work ID without creating duplicates.
            def move_paper_a(dialog):
                combos = _find_widgets(dialog, desk.Gtk.ComboBoxText)
                self.assertEqual(combos[0].get_active_id(), 'existing')
                combos[1].set_active_id(str(w_a))
                self.assertIn('Currently booked', ' | '.join(_labels(dialog)))
                self.assertIn('Move existing reminder', _buttons(dialog))
                _find_widgets(dialog, TimePicker)[0].set_text('11:00')
                return desk.Gtk.ResponseType.OK

            with patch.object(desk.Gtk.Dialog, 'run', move_paper_a):
                win.day_page.edit(start=dt.datetime.combine(day, dt.time(11, 0)), size=45)
            # Paper A moved; Paper B untouched; still exactly two Paper tasks.
            moved_a = worklog.pending_for(self.db, w_a)
            self.assertEqual(dt.datetime.fromtimestamp(moved_a['due']).time(), dt.time(11, 0))
            self.assertEqual(worklog.pending_for(self.db, w_b)['key'], k_b)
            self.assertEqual(len([w for w in worklog.list_work(self.db) if w['task'] == 'Paper']), 2)
            self.assertTrue(win.inline_action.get_visible())
            self.assertEqual(win.inline_action.get_label(), 'View day')

            # Cancel a second move -> unchanged.
            with patch.object(desk.Gtk.Dialog, 'run', return_value=desk.Gtk.ResponseType.CANCEL):
                win.day_page.edit(start=dt.datetime.combine(day, dt.time(15, 0)), size=45)
            self.assertEqual(worklog.pending_for(self.db, w_a)['key'], moved_a['key'])

            # External planner changes the booking while the edit dialog is open -> stale message,
            # newer time preserved!
            new_due = int(dt.datetime.combine(day, dt.time(15, 30)).timestamp())
            calls = []

            def concurrent_edit(dialog):
                combos = _find_widgets(dialog, desk.Gtk.ComboBoxText)
                combos[1].set_active_id(str(w_a))
                if not calls:
                    calls.append(1)
                    worklog.book(self.db, w_a, new_due, False, minutes=30)
                    _find_widgets(dialog, TimePicker)[0].set_text('11:30')
                    return desk.Gtk.ResponseType.OK
                self.assertIn('This booking changed. Review the new time.', ' | '.join(_labels(dialog)))
                return desk.Gtk.ResponseType.CANCEL

            with patch.object(desk.Gtk.Dialog, 'run', concurrent_edit):
                win.day_page.edit(start=dt.datetime.combine(day, dt.time(11, 30)), size=45)
            self.assertEqual(dt.datetime.fromtimestamp(worklog.pending_for(self.db, w_a)['due']).time(), dt.time(15, 30))

            # Overlap inside gap editor shows conflicting name/time and suggested openings.
            overlap_calls = []

            def check_overlap(dialog):
                combos = _find_widgets(dialog, desk.Gtk.ComboBoxText)
                combos[0].set_active_id('focus')
                _find_widgets(dialog, desk.Gtk.Entry)[0].set_text('Overlap check')
                _find_widgets(dialog, TimePicker)[0].set_text('12:00')
                if not overlap_calls:
                    overlap_calls.append(1)
                    return desk.Gtk.ResponseType.OK
                dlg_text = ' | '.join(_labels(dialog))
                self.assertIn('Overlaps Mentor sync', dlg_text)
                self.assertIn('12:00–12:30', dlg_text)
                self.assertIn('Suggested openings:', dlg_text)
                return desk.Gtk.ResponseType.CANCEL

            with patch.object(desk.Gtk.Dialog, 'run', check_overlap):
                win.day_page.edit(start=dt.datetime.combine(day, dt.time(12, 0)), size=30)

            # Launcher booked start routes through C's validated act_on_event; stale booking refuses.
            stale_item = next(
                i for i in launcher_data.palette_items(self.db, cfg=self.app.cfg, now=self.now)
                if i.get('work_id') == w_a
            )
            with patch.object(self.app, 'act_on_event', return_value=(True, None)) as act_spy:
                win._execute_palette_item(stale_item)
                act_spy.assert_called_once()
            # Mutate booking after catalog snapshot -> stale message, no manual start!
            worklog.book(self.db, w_a, int(dt.datetime.combine(day, dt.time(17, 0)).timestamp()), False, minutes=30)
            with patch.object(win, '_start_next_up') as manual_spy, patch.object(win, 'feedback') as fb:
                win._execute_palette_item(stale_item)
                manual_spy.assert_not_called()
                fb.assert_called_with('Booking changed', 'This booking changed. Review the new time.')


if __name__ == '__main__':
    unittest.main()
