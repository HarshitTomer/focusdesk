"""GTK UI tests for Ticket D (Tasks by time) and isolated A-D UI reproduction."""
import datetime as dt
import unittest
from unittest.mock import patch

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import GLib, Gtk

import academics
import academics_ui
import agenda
import agenda_ui
import core
import desk
import planner
import planning
import test_app
import worklog
from test_ui_smoke import _find_widgets


def _labels(widget):
    return [w.get_text() for w in _find_widgets(widget, Gtk.Label) if w.get_text()]


def _buttons(widget):
    return [w.get_label() for w in _find_widgets(widget, Gtk.Button) if w.get_label()]


def _flush():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)


class TasksTodayUiTests(unittest.TestCase):
    def setUp(self):
        self.case = test_app.AppIntegrationTests()
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.app = self.case.app
        self.db = self.app.db
        self.app.cfg.update(schedule=[], hide_on_focus_start=False, minutes=10, break_minutes=5, daily_goal_minutes=120)
        self.now = dt.datetime(2024, 4, 1, 9, 40)
        self.day = self.now.date()
        self.stamp = int(self.now.timestamp())
        self.clock = self.enterContext(patch('desk.time.time', return_value=self.stamp))
        self.enterContext(patch('academics_ui.time.time', side_effect=lambda: self.clock.return_value))
        self.enterContext(patch('desk.overlay'))
        self.enterContext(patch('desk.locked', return_value=False))
        self._set_fixed_now(self.now)

    def _set_fixed_now(self, when):
        self.clock.return_value = int(when.timestamp())

        class FixedDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.combine(when.date(), when.time())

        orig_date = dt.date

        class FixedDate(orig_date):
            @classmethod
            def today(cls):
                return when.date()

            @classmethod
            def fromtimestamp(cls, ts):
                return orig_date.fromtimestamp(ts)

        if hasattr(self, '_dt_patches'):
            for p in self._dt_patches:
                p.stop()
        self._dt_patches = [
            patch.object(agenda.dt, 'datetime', FixedDateTime),
            patch.object(agenda_ui.dt, 'datetime', FixedDateTime),
            patch.object(academics_ui.dt, 'datetime', FixedDateTime),
            patch.object(academics_ui.dt, 'date', FixedDate),
        ]
        for p in self._dt_patches:
            p.start()
        self.addCleanup(self._stop_dt_patches)

    def _stop_dt_patches(self):
        for p in getattr(self, '_dt_patches', ()):
            try:
                p.stop()
            except RuntimeError:
                pass
        self._dt_patches = []

    def window(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        self.app.dashboard()
        self.addCleanup(self.app.window.destroy)
        return self.app.window

    def task(self, title='Lab', **kw):
        return worklog.create(self.db, title, 'research', source='course', now=self.stamp - 3600, **kw)

    def test_d1_default_today_more_views_preservation_and_reveal_back_route(self):
        win = self.window()
        win.notebook.set_current_page(8)
        page = win.tasks_page
        page.refresh()

        self.assertEqual(page.filter_status, 'today')
        # Blank Today state offers Browse open tasks and New task.
        texts = _labels(page.box)
        self.assertIn('Nothing scheduled or due today', texts)
        btns = _buttons(page.box)
        self.assertIn('Browse open tasks', btns)
        self.assertIn('New task', btns)

        # More views names active Archived / Trash state.
        page._set_status('archived')
        self.assertIn('Archived', page.more_views_btn.get_label())
        page._set_status('trash')
        self.assertIn('Trash', page.more_views_btn.get_label())

        # Explicit view preserved across tab switch and refresh.
        page._set_status('open')
        win.notebook.set_current_page(0)
        win.notebook.set_current_page(8)
        self.assertEqual(page.filter_status, 'open')

        # reveal_task switches view and keeps Back route to previous query.
        w_done = self.task('Completed proof')
        worklog.update(self.db, w_done, outcome='Done')
        page.search.set_text('alpha')
        self.assertTrue(page.reveal_task(w_done))
        self.assertEqual(page.filter_status, 'done')
        self.assertEqual(page.search.get_text(), f'#{w_done}')
        self.assertTrue(page.back_bar.get_visible())
        self.assertIn('Open', page.back_btn.get_label())
        self.assertIn('alpha', page.back_label.get_text())
        page.back_btn.clicked()
        self.assertEqual(page.filter_status, 'open')
        self.assertEqual(page.search.get_text(), 'alpha')
        self.assertFalse(page.back_bar.get_visible())

    def test_d2_d3_d4_80_backlog_no_deadline_booking_same_name_assessment_and_filters(self):
        cs218 = academics.save_course(self.db, 'Algorithms', code='CS 218')
        cs310 = academics.save_course(self.db, 'Systems', code='CS 310')

        # 80 open tasks with earlier deadlines.
        early_due = int(dt.datetime(2024, 3, 25, 10, 0).timestamp())
        for i in range(80):
            self.task(f'Backlog {i:02d}', due_at=early_due + i * 3600)

        # Booked task with no deadline MUST appear on page 1 of Today without typing.
        booked = self.task('No-deadline appointment', course_id=cs218)
        k_booked = worklog.book(self.db, booked, self.stamp, False, minutes=90)

        # Same-name task in another course due today.
        dup_218 = self.task('Report', course_id=cs218, due_at=int(dt.datetime(2024, 4, 1, 17, 0).timestamp()))
        dup_310 = self.task('Report', course_id=cs310, due_at=int(dt.datetime(2024, 4, 1, 18, 0).timestamp()))
        k_dup = worklog.book(self.db, dup_218, int(dt.datetime(2024, 4, 1, 14, 0).timestamp()), False, minutes=30)

        # Linked assessment with two deadlines.
        aid = academics.save_assessment(self.db, cs218, 'Lab exam', kind='Exam', due_day='2024-04-01', due_time='16:00')
        w_assess = academics.create_prep_task(self.db, aid, profile='closed')
        worklog.update(self.db, w_assess, due_at=int(dt.datetime(2024, 4, 2, 20, 0).timestamp()))

        # Task due today booked for tomorrow.
        w_tom = self.task('Slide deck', course_id=cs310, due_at=int(dt.datetime(2024, 4, 1, 19, 0).timestamp()))
        worklog.book(self.db, w_tom, int(dt.datetime(2024, 4, 2, 10, 0).timestamp()), False, minutes=30)

        # Routine preview (distinct key space).
        agenda.save_block(self.db, self.day, 'CP routine', '15:00', 30, 'focus', [self.day.weekday()])

        win = self.window()
        win.notebook.set_current_page(8)
        page = win.tasks_page
        page.refresh()

        self.assertIn(f'event:{k_booked}', page._today_rows)
        self.assertIn(f'event:{k_dup}', page._today_rows)
        self.assertIn(f'task:{dup_310}', page._today_rows)
        self.assertIn(f'task:{w_assess}', page._today_rows)
        self.assertIn(f'task:{w_tom}', page._today_rows)
        preview_keys = [k for k in page._today_rows if 'day-' in k]
        self.assertEqual(len(preview_keys), 1)
        self.assertTrue(preview_keys[0].startswith('event:'))

        # Booking also due today shows both booking range and due time on its single row.
        dup_row_text = ' | '.join(_labels(page._today_rows[f'event:{k_dup}'][1]))
        self.assertIn('14:00–14:30', dup_row_text)
        self.assertIn('Due today 17:00', dup_row_text)
        self.assertNotIn(f'task:{dup_218}', page._today_rows)

        # Other-day booking labeled on due_today row.
        tom_row_text = ' | '.join(_labels(page._today_rows[f'task:{w_tom}'][1]))
        self.assertIn('Booked Tomorrow 10:00', tom_row_text)
        self.assertIn('Move…', _buttons(page._today_rows[f'task:{w_tom}'][1]))

        # Linked assessment displays Assessment note and effective deadline.
        assess_text = ' | '.join(_labels(page._today_rows[f'task:{w_assess}'][1]))
        self.assertIn('Due today 16:00', assess_text)
        self.assertIn('Assessment', assess_text)

        # Overdue count link shown cleanly.
        self.assertTrue(page.overdue_btn.get_visible())
        self.assertEqual(page.overdue_btn.get_label(), 'Overdue (80)')

        # Course filter excludes undetermined courses (routine preview disappears).
        page._set_course(cs218)
        self.assertIn(f'event:{k_booked}', page._today_rows)
        self.assertNotIn(f'task:{dup_310}', page._today_rows)
        self.assertEqual([k for k in page._today_rows if 'day-' in k], [])

        # Filtered empty state offers Clear filters.
        page.search.set_text('nonexistent-xyz')
        page.refresh()
        self.assertIn('No matching tasks today', _labels(page.box))
        self.assertIn('Clear filters', _buttons(page.box))
        page._clear_filters()
        self.assertIsNone(page.filter_course)
        self.assertEqual(page.search.get_text(), '')

        # Search beyond row 40 in Open works.
        page._set_status('open')
        self.assertEqual(len(page._task_rows), 40)
        page.search.set_text('Backlog 79')
        page.refresh()
        self.assertEqual(len(page._task_rows), 1)

    def test_d5_scheduled_start_keeps_90_min_and_manual_10_min_separate(self):
        wid = self.task('Paper', estimate_minutes=120, action='Write intro')
        key = worklog.book(self.db, wid, self.stamp, False, minutes=90)
        future_id = self.task('Future task')
        future_key = worklog.book(self.db, future_id, int(dt.datetime(2024, 4, 1, 14, 0).timestamp()), False, minutes=45)
        unsched_id = self.task('Unscheduled task')

        # Log 35 min on Paper for D6 lifetime effort verification.
        with self.db:
            self.db.execute(
                'INSERT INTO sessions(start,finish,task,profile,status,work_id,outcome) VALUES(?,?,?,?,?,?,?)',
                (self.stamp - 7200, self.stamp - 7200 + 35 * 60, 'Paper', 'research', 'completed', wid, 'Progress'),
            )

        win = self.window()
        win._set_duration(10)
        win.notebook.set_current_page(8)
        page = win.tasks_page
        page.refresh()

        # Future booking exposes Start early · 45 min with consequence tooltip.
        future_row = page._today_rows[f'event:{future_key}'][1]
        future_start = next(b for b in _find_widgets(future_row, Gtk.Button) if b.get_label() == 'Start early · 45 min')
        self.assertIn('closes the 14:00 booking', future_start.get_tooltip_text() or '')

        # Verify D6 lifetime effort text in Details dialog.
        details_item = next(i for i in academics.list_tasks(self.db) if i['id'] == wid)
        self.assertEqual(academics_ui.lifetime_effort_text(details_item), 'Logged 35 min of 2 h estimated')
        unsched_item = next(i for i in academics.list_tasks(self.db) if i['id'] == unsched_id)
        self.assertEqual(academics_ui.lifetime_effort_text(unsched_item), '')

        # Verify Details dialog renders cleanly and closes programmatically.
        def close_details():
            dlg = next(d for d in Gtk.Window.list_toplevels()
                       if isinstance(d, Gtk.Dialog) and d.get_title() == 'Details · Paper')
            self.assertIn('Logged 35 min of 2 h estimated', _labels(dlg))
            dlg.response(Gtk.ResponseType.CLOSE)
            return False

        GLib.idle_add(close_details)
        page._details_dialog(details_item)

        # Start the 90-minute booking while manual selector is 10.
        paper_row = page._today_rows[f'event:{key}'][1]
        start_btn = next(b for b in _find_widgets(paper_row, Gtk.Button) if b.get_label() == 'Start 90 min')
        start_btn.clicked()
        _flush()

        self.assertEqual(self.app.state['phase'], 'focus')
        self.assertEqual(self.app.state['work_id'], wid)
        self.assertEqual(self.app.state['profile'], 'research')
        self.assertEqual(self.app.state['end'] - self.app.state['start'], 90 * 60)
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'protected')
        self.assertEqual(
            self.db.execute('SELECT count(*) FROM appointments WHERE work_id=?', (wid,)).fetchone()[0],
            1,
        )
        # Manual selection stays 10.
        self.assertEqual(win.selected_minutes, 10)

        # Stop and verify unscheduled task exposes Quick start · 10 min on Open view.
        self.app.stop()
        _flush()
        page._set_status('open')
        unsched_row = page._task_rows[unsched_id][1]
        self.assertIn('Quick start · 10 min', _buttons(unsched_row))

        # Move future booking to tomorrow and verify Today updates cleanly.
        page._set_status('today')
        tomorrow_dt = dt.datetime(2024, 4, 2, 10, 0)
        future_row = page._today_rows[f'event:{future_key}'][1]
        menu_btn = next(b for b in _find_widgets(future_row, Gtk.MenuButton))
        move_btn = next(b for b in _find_widgets(menu_btn.get_popover(), Gtk.Button) if b.get_label() == 'Move…')
        with patch.object(win.day_page, 'move', side_effect=lambda ev, day=None: worklog.book(
            self.db, future_id, int(tomorrow_dt.timestamp()), False, minutes=45
        )):
            move_btn.clicked()
        page.refresh()
        self.assertNotIn(f'event:{future_key}', page._today_rows)
        self.assertEqual(
            dt.datetime.fromtimestamp(worklog.pending_for(self.db, future_id)['due']),
            tomorrow_dt,
        )

    def test_d5_manual_quick_start_under_more_preserves_restore_reminder(self):
        wid = self.task('Booked task')
        key = worklog.book(self.db, wid, int(dt.datetime(2024, 4, 1, 14, 0).timestamp()), False, minutes=90)
        win = self.window()
        win._set_duration(10)
        win.notebook.set_current_page(8)
        page = win.tasks_page
        page.refresh()

        row = page._today_rows[f'event:{key}'][1]
        menu_btn = next(b for b in _find_widgets(row, Gtk.MenuButton))
        pop = menu_btn.get_popover()
        quick = next(b for b in _find_widgets(pop, Gtk.Button) if b.get_label() == 'Quick start · 10 min')
        quick.clicked()
        _flush()

        self.assertEqual(self.app.state['work_id'], wid)
        self.assertEqual(self.app.state['end'] - self.app.state['start'], 10 * 60)
        self.assertEqual(win.undo_button.get_label(), 'Restore reminder')
        win.undo_button.clicked()
        self.assertEqual(worklog.pending_for(self.db, wid)['key'], key)

    def test_ad_reproduction_ui_exact_keys_times_and_actions(self):
        """End-to-end UI verification for A-D reproduction across all 4 times."""
        t = dt.datetime(2024, 4, 1, 9, 40)
        ts = int(t.timestamp())
        paper = worklog.create(self.db, 'Paper', 'research', estimate_minutes=40, due_at=ts + 150 * 60, now=ts - 3600)
        paper_key = worklog.book(self.db, paper, ts, False, minutes=90)
        worklog.create(self.db, 'Other', 'research', now=ts - 3000)

        no_dl = worklog.create(self.db, 'NoDeadline', 'research', source='course', due_at=None, now=ts - 2800)
        no_dl_key = worklog.book(self.db, no_dl, int(dt.datetime(2024, 4, 1, 13, 0).timestamp()), False, minutes=45)

        auto_slot = dict(days=[0], time='14:00', minutes=30, automatic=True, task='AutoSlot', profile='research', enabled=True)
        self.app.cfg['schedule'] = [auto_slot]

        moved_id = worklog.create(self.db, 'MovedByPlanner', 'research', source='course', due_at=None, now=ts - 2500)
        worklog.book(self.db, moved_id, int(dt.datetime(2024, 4, 1, 15, 0).timestamp()), False, minutes=30)

        planner_key = 'ad-ui-repro-secret'
        with self.db:
            self.db.execute(
                '''INSERT INTO planner_clients(origin,key_hash,allow_purge,day_access,goal_access,academic_access,routine_access,daily_access)
                   VALUES(?,?,0,1,0,0,0,0)''',
                (planner.REST_WRITE, planner._digest(planner_key)),
            )
        pending_before = worklog.pending_for(self.db, moved_id)
        item_before = worklog.get(self.db, moved_id)
        rev = planner._revision(item_before, pending_before, planner._steps(self.db, moved_id))

        class FixedPlannerDT(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2024, 4, 1, 9, 0)

        with patch.object(planner.dt, 'datetime', FixedPlannerDT):
            reply, _ = planner.handle(self.app, planner.REST_WRITE, dict(
                version=planner.VERSION,
                key=planner_key,
                request_id='ad-ui-move-1',
                op='move',
                args=dict(
                    id=moved_id,
                    revision=rev,
                    booking=dict(start=int(dt.datetime(2024, 4, 1, 16, 0).timestamp()), minutes=30),
                ),
            ))
        self.assertTrue(reply['ok'], reply)
        moved_key = reply['reminder_key']
        slot_key = '2024-04-01/' + core.slot_identifier(auto_slot)

        win = self.window()
        win.notebook.set_current_page(8)
        page = win.tasks_page
        page._earlier_expanded = True

        for check_dt in (
            dt.datetime(2024, 4, 1, 9, 39),
            dt.datetime(2024, 4, 1, 9, 40),
            dt.datetime(2024, 4, 1, 9, 41),
            dt.datetime(2024, 4, 1, 11, 11),
        ):
            self._set_fixed_now(check_dt)
            before = self.db.total_changes
            page.refresh()
            self.assertEqual(self.db.total_changes, before)

            if check_dt == dt.datetime(2024, 4, 1, 9, 39):
                self.assertIn('Start early · 90 min', _buttons(page._today_rows[f'event:{paper_key}'][1]))
                self.assertIn('Start early · 45 min', _buttons(page._today_rows[f'event:{no_dl_key}'][1]))
                self.assertIn('Start early · 30 min', _buttons(page._today_rows[f'event:{slot_key}'][1]))
                self.assertIn('Start early · 30 min', _buttons(page._today_rows[f'event:{moved_key}'][1]))
            elif check_dt in (dt.datetime(2024, 4, 1, 9, 40), dt.datetime(2024, 4, 1, 9, 41)):
                self.assertIn('Start 90 min', _buttons(page._today_rows[f'event:{paper_key}'][1]))
                self.assertIn('Start early · 45 min', _buttons(page._today_rows[f'event:{no_dl_key}'][1]))
                self.assertIn('Start early · 30 min', _buttons(page._today_rows[f'event:{slot_key}'][1]))
                self.assertIn('Start early · 30 min', _buttons(page._today_rows[f'event:{moved_key}'][1]))
            else:
                paper_row = page._today_rows[f'event:{paper_key}'][1]
                self.assertIs(paper_row.get_parent(), page.earlier_box)
                self.assertNotIn('Start 90 min', _buttons(paper_row))
                self.assertIn('Start early · 45 min', _buttons(page._today_rows[f'event:{no_dl_key}'][1]))
                self.assertIn('Start early · 30 min', _buttons(page._today_rows[f'event:{slot_key}'][1]))
                self.assertIn('Start early · 30 min', _buttons(page._today_rows[f'event:{moved_key}'][1]))

            # Auto-start slot is never materialized.
            self.assertIsNone(worklog.appointment(self.db, slot_key))

            # Day page agrees on Paper once at 09:40-11:10.
            day_focus = [r for r in agenda.day_view(self.db, self.day, self.app.cfg, check_dt, {})['rows']
                         if r['kind'] == 'focus']
            self.assertEqual([r['id'] for r in day_focus], [paper_key, no_dl_key, slot_key, moved_key])


if __name__ == '__main__':
    unittest.main()
