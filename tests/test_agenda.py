"""Pure-data tests for C1–C6 shared day projection, totals and action validation."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import academics
import agenda
import core
import goals
import planner
import worklog


class AgendaDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.conf = root / 'conf'
        self.data = root / 'data'
        self.run = root / 'run'
        self.db = core.setup(data_dir=self.data, conf_dir=self.conf, run_dir=self.run)
        self.cfg = core.BASE | {'schedule': [], 'minutes': 25, 'profile': 'research', 'daily_goal_minutes': 120}
        self.day = dt.date(2026, 4, 6)  # Monday
        self.now = dt.datetime.combine(self.day, dt.time(9, 40))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def _task(self, title='Paper', *, profile='research', due_at=None, course_id=None, action=''):
        return worklog.create(
            self.db, title, profile, 'test', action=action,
            due_at=due_at, course_id=course_id, now=int(self.now.timestamp()) - 3600,
        )

    def _trace_sql(self, fn):
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            result = fn()
        finally:
            self.db.set_trace_callback(None)
        return result, queries

    def test_empty_routine_respects_planning_hours(self):
        for hour, minute, outside in [(7, 59, True), (8, 0, False), (21, 59, False), (22, 0, True)]:
            now = self.now.replace(hour=hour, minute=minute)
            view = dict(day=self.day, now=now, rows=[])
            snap = agenda.snapshot_from_view(view, cfg={'routine': {}})
            self.assertEqual(snap['outside_planning_hours'], outside)
            self.assertEqual(snap['open_until'] is None, outside)

    def test_plan_choices_exclude_study_work_and_pairs(self):
        cid = academics.save_course(self.db, 'Algorithms')
        real = self._task(course_id=cid)
        worklog.create(self.db, 'Study', 'research', source='study', course_id=cid)
        pair = self._task('Study pair', course_id=cid)
        self.db.execute('INSERT INTO study_days(work_id,pair,day,routine,planned,deadline) VALUES(?,?,?,?,?,?)',
                        (pair, 'A', self.day.isoformat(), 'Focusdesk', 1, 2))
        self.assertEqual([w['id'] for w in agenda.plan_task_choices(self.db)], [real])

    def test_overview_skips_graded_done_and_undated(self):
        cid = academics.save_course(self.db, 'Algorithms')
        day = self.day.isoformat()
        academics.save_assessment(self.db, cid, 'Undated')
        academics.save_assessment(self.db, cid, 'Graded', due_day=day, score=0)
        done = academics.save_assessment(self.db, cid, 'Finished', due_day=day)
        worklog.update(self.db, academics.create_prep_task(self.db, done), outcome='Done')
        expected = academics.save_assessment(self.db, cid, 'Next', due_day=day)
        self.assertEqual(academics.next_class_overview(self.db, self.now)['relevant_assessment']['id'], expected)

    def test_hard_boundaries_are_half_open(self):
        minute = dt.timedelta(minutes=1)
        event = dict(start=self.now - minute, end=self.now + 30 * minute)
        for kind in ('class', 'fixed', 'meal', 'sleep', 'break'):
            with self.subTest(kind=kind):
                row = dict(kind=kind, start=self.now - minute, end=self.now + minute)
                view = dict(rows=[row])
                self.assertEqual(agenda.booking_window(event, self.now, view=view), (0, 'Blocked by ' + kind))
                self.assertEqual(agenda.remaining_booking_minutes(event, self.now, view=view), 0)
                self.assertEqual(agenda.remaining_booking_minutes(event, row['end'], view=view), 29)

    def test_day_view_matches_planner_day_and_accepts_prefetched_events(self):
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218')
        academics.save_slot(self.db, cid, self.day.weekday(), '10:30', '11:30')
        agenda.save_block(self.db, self.day, 'Lab meeting', '14:00', 30, 'fixed')
        agenda.save_block(self.db, self.day, 'CP drill', '15:00', 40, 'focus', [self.day.weekday()])
        wid = self._task('Draft intro', due_at=int(dt.datetime.combine(self.day, dt.time(16, 0)).timestamp()))
        key = worklog.book(self.db, wid, int(self.now.timestamp()), False, minutes=45)
        # Logged timer slice (20 min) + eligible manual work (15 min) + ineligible manual work.
        s_start = int(dt.datetime.combine(self.day, dt.time(8, 30)).timestamp())
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, outcome, planned_minutes, work_id, status) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (s_start, s_start + 1200, 'Morning prep', 'research', 'Partial', 20, wid, 'done'),
        )
        m_ok = self._task('Offline reading')
        m_skip = self._task('Skipped reading')
        worklog.update(self.db, m_ok, manual_minutes=15, manual_day=self.day.isoformat(), outcome='Progress')
        worklog.update(self.db, m_skip, manual_minutes=30, manual_day=self.day.isoformat(), outcome="Didn't start")
        self.db.commit()

        before_changes = self.db.total_changes
        app_stub = SimpleNamespace(db=self.db, cfg=self.cfg, state={})
        api_day = planner._day(app_stub, self.day, self.now, detailed=True)
        prefetched = agenda.day_events(self.db, self.day, self.cfg, self.now, {})
        with patch.object(agenda, 'day_events', side_effect=AssertionError('must not re-fetch')):
            view = agenda.day_view(self.db, self.day, self.cfg, self.now, {}, events=prefetched, include_deadlines=True)

        self.assertEqual(self.db.total_changes, before_changes)
        self.assertEqual(view['totals']['logged_seconds'], api_day['logged_seconds'])
        self.assertEqual(view['totals']['logged_seconds'], 20 * 60 + 15 * 60)
        self.assertEqual(view['totals']['target_minutes'], api_day['target_minutes'])
        self.assertEqual(view['totals']['open_seconds'], sum(b['end'] - b['start'] for b in api_day['openings']))

        # API busy matches projected non-logged rows, allowing for class travel buffer in reserve_from.
        non_logged = [r for r in view['rows'] if r['kind'] != 'logged']
        self.assertEqual(len(non_logged), len(api_day['busy']))
        for row, busy in zip(non_logged, api_day['busy']):
            self.assertEqual(row['kind'], busy['kind'])
            expected_start = int((row['leave_by'] or row['start']).timestamp())
            self.assertEqual(expected_start, busy['start'])
            self.assertEqual(int(row['end'].timestamp()), busy['end'])

        focus_row, = [r for r in view['rows'] if r['id'] == key]
        self.assertEqual(focus_row['work_id'], wid)
        self.assertEqual(focus_row['label'], 'Reminder')
        self.assertEqual(focus_row['duration_minutes'], 45)
        self.assertTrue(focus_row['can_start'])

        # Class, fixed, meal labels match C3 mapping.
        self.assertEqual([r['label'] for r in view['rows'] if r['kind'] == 'class'], ['Class'])
        self.assertEqual([r['label'] for r in view['rows'] if r['kind'] == 'fixed'], ['Busy'])
        self.assertIn('Lunch', [r['label'] for r in view['rows'] if r['kind'] == 'meal'])

        # Deadline coexists with the reminder on the same task and consumes no calendar time.
        dl, = view['deadlines']
        self.assertEqual(dl['id'], f'deadline:{wid}')
        self.assertEqual(dl['work_id'], wid)
        self.assertEqual(dl['label'], 'Due 16:00')
        self.assertFalse(any(r['kind'] == 'deadline' for r in view['rows']))

    def test_day_view_batch_loads_goals_and_work_without_per_row_queries(self):
        for i in range(6):
            gid = goals.save(self.db, f'Goal {i}', 'daily', 'minutes', 15)
            agenda.save_block(self.db, self.day, f'Block {i}', f'{10 + i:02d}:00', 20, 'focus',
                              [self.day.weekday()], goal_id=gid)
        view, queries = self._trace_sql(
            lambda: agenda.day_view(self.db, self.day, self.cfg, self.now, {})
        )
        goal_selects = [q for q in queries if 'FROM goals WHERE id IN' in q]
        self.assertEqual(len(goal_selects), 1)
        focus_rows = [r for r in view['rows'] if r['kind'] == 'focus']
        self.assertEqual(len(focus_rows), 6)
        self.assertEqual({r['goal_name'] for r in focus_rows}, {f'Goal {i}' for i in range(6)})

    def test_preview_to_appointment_keeps_identity_and_never_creates_work(self):
        agenda.save_block(self.db, self.day, 'CP practice', '10:00', 35, 'focus', [self.day.weekday()])
        view_before = agenda.day_view(self.db, self.day, self.cfg, self.now, {})
        self.assertEqual(self.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM appointments').fetchone()[0], 0)

        preview, = [r for r in view_before['rows'] if r['kind'] == 'focus']
        key = agenda.event_key(preview['event'])
        self.assertEqual(preview['id'], key)
        self.assertEqual(preview['label'], 'Routine')
        self.assertEqual(preview['mode_label'], 'Reminder')
        self.assertEqual(preview['decision'], 'preview')
        self.assertIsNone(preview['work_id'])

        # Simulate the scheduler's 2-minute preview materializing the appointment.
        wid = worklog.create(self.db, 'CP practice', 'research', 'schedule', now=int(self.now.timestamp()))
        due = int(dt.datetime.combine(self.day, dt.time(10, 0)).timestamp())
        worklog.book(self.db, wid, due, False, key=key, minutes=35)

        view_after = agenda.day_view(self.db, self.day, self.cfg, self.now, {})
        after_rows = [r for r in view_after['rows'] if r['kind'] == 'focus']
        self.assertEqual(len(after_rows), 1)
        appt_row = after_rows[0]
        self.assertEqual(appt_row['id'], preview['id'])
        self.assertEqual(appt_row['label'], 'Reminder')
        self.assertEqual(appt_row['decision'], 'planned')
        self.assertEqual(appt_row['work_id'], wid)

    def test_simultaneous_bookings_overnight_pause_cancelled_repeat_and_moved(self):
        # Simultaneous bookings remain separate rows, flagged conflict, unioned to 30 min.
        w1 = self._task('Task A')
        w2 = self._task('Task A')  # Intentionally same title!
        t10 = int(dt.datetime.combine(self.day, dt.time(10, 0)).timestamp())
        k1 = worklog.book(self.db, w1, t10, False, minutes=30)
        k2 = worklog.book(self.db, w2, t10, True, minutes=30)

        # Held and missed appointments show Needs review and still reserve their time.
        w_held = self._task('Held task')
        t11 = int(dt.datetime.combine(self.day, dt.time(11, 0)).timestamp())
        k_held = worklog.book(self.db, w_held, t11, True, minutes=45)
        worklog.decide(self.db, k_held, 'held')

        # Overnight 23:40–00:30 booking (50 min total: 20 min Day 1, 30 min Day 2).
        w_late = self._task('Late proof')
        t_late = int(dt.datetime.combine(self.day, dt.time(23, 40)).timestamp())
        k_late = worklog.book(self.db, w_late, t_late, False, minutes=50)

        # Legacy appointment with minutes=None falls back to cfg['minutes'] (25).
        w_legacy = self._task('Legacy')
        t14 = int(dt.datetime.combine(self.day, dt.time(14, 0)).timestamp())
        k_legacy = worklog.book(self.db, w_legacy, t14, False, minutes=None)

        # Cancelled repeat on this day stays visible on tomorrow.
        rep = agenda.save_block(self.db, self.day, 'Daily drill', '16:00', 20, 'focus', range(7))
        with self.db:
            agenda.remove_block(self.db, rep, self.day, series=False)

        # Active paused session: 5 min elapsed before pause, 20 min remaining.
        live_start = int(dt.datetime.combine(self.day, dt.time(9, 25)).timestamp())
        paused_at = live_start + 300
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, outcome, planned_minutes, work_id, status) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (live_start, live_start + 1500, 'Paused work', 'research', '', 25, w1, 'active'),
        )
        self.db.execute('INSERT INTO focus_pauses(session, paused, resumed) VALUES(?,?,NULL)', (live_start, paused_at))
        self.db.commit()
        state = {'phase': 'paused', 'task': 'Paused work', 'start': live_start,
                 'end': live_start + 1500, 'paused_at': paused_at, 'work_id': w1}

        v1 = agenda.day_view(self.db, self.day, self.cfg, self.now, state)
        rows1 = {r['id']: r for r in v1['rows']}
        self.assertIn(k1, rows1)
        self.assertIn(k2, rows1)
        self.assertTrue(rows1[k1]['conflict'] and rows1[k2]['conflict'])
        self.assertEqual((rows1[k1]['label'], rows1[k2]['label']), ('Reminder', 'Auto-start'))
        self.assertEqual(rows1[k_held]['label'], 'Needs review')
        self.assertTrue(rows1[k_held]['needs_review'])
        self.assertFalse(rows1[k_held]['can_start'])
        self.assertEqual(rows1[k_legacy]['duration_minutes'], 25)
        self.assertEqual(rows1[k_late]['duration_minutes'], 50)
        self.assertEqual(rows1[k_late]['display_minutes'], 20)
        self.assertEqual(rows1[k_late]['end_text'], '24:00')
        self.assertEqual(rows1[k_late]['boundary_notes'], ['Until 00:30 tomorrow'])
        self.assertFalse(any(r['title'] == 'Daily drill' for r in v1['rows']))
        # Union: 30m (10:00–10:30) + 25m (14:00–14:25) + 20m (23:40–24:00) + 45m held = 120 min.
        self.assertEqual(v1['totals']['remaining_booked_seconds'], 120 * 60)
        self.assertEqual(v1['totals']['logged_seconds'], 5 * 60)
        self.assertEqual(v1['totals']['live_phase'], 'paused')
        self.assertEqual(v1['totals']['live_remaining_seconds'], 20 * 60)
        self.assertEqual(v1['totals']['live_elapsed_seconds'], 5 * 60)
        self.assertTrue(v1['totals']['has_conflict'])
        live_row, = [r for r in v1['rows'] if r['kind'] == 'live']
        self.assertEqual(live_row['label'], 'Paused')

        tomorrow = self.day + dt.timedelta(days=1)
        v2 = agenda.day_view(self.db, tomorrow, self.cfg, self.now, state)
        cont, = [r for r in v2['rows'] if r['id'] == k_late]
        self.assertTrue(cont['continued'])
        self.assertFalse(cont['can_start'])
        self.assertEqual(cont['display_minutes'], 30)
        self.assertEqual(cont['boundary_notes'], ['From yesterday'])
        self.assertTrue(any(r['title'] == 'Daily drill' for r in v2['rows']))
        # Tomorrow's remaining: 30m (00:00–00:30) + 20m (Daily drill) = 50 min.
        self.assertEqual(v2['totals']['remaining_booked_seconds'], 50 * 60)
        self.assertEqual(agenda.format_clock_range(cont['start'], cont['end'], today=self.day, include_day=True),
                         'Tue 07 Apr · 00:00–00:30')

        # Elapsed portion of an ongoing booking is excluded from remaining_booked_seconds.
        mid = dt.datetime.combine(self.day, dt.time(10, 10))
        v_mid = agenda.day_view(self.db, self.day, self.cfg, mid, {})
        # 20m (10:10–10:30) + 25m (14:00–14:25) + 20m (23:40–24:00) + 45m held = 110 min.
        self.assertEqual(v_mid['totals']['remaining_booked_seconds'], 110 * 60)

        # Moved reminder appears only at new time.
        t18 = int(dt.datetime.combine(self.day, dt.time(18, 0)).timestamp())
        k_moved = worklog.book(self.db, w_legacy, t18, False, minutes=30)
        v_moved = agenda.day_view(self.db, self.day, self.cfg, self.now, {})
        self.assertNotIn(k_legacy, {r['id'] for r in v_moved['rows']})
        self.assertIn(k_moved, {r['id'] for r in v_moved['rows']})

    def test_validate_schedule_action_detects_stale_busy_wrong_day_and_review(self):
        wid = self._task('Read paper')
        t10 = int(dt.datetime.combine(self.day, dt.time(10, 0)).timestamp())
        key = worklog.book(self.db, wid, t10, False, minutes=30)
        event, = [e for e in agenda.day_events(self.db, self.day, self.cfg, self.now, {})
                  if agenda.event_key(e) == key]
        changes = self.db.total_changes

        live, reason = agenda.validate_schedule_action(self.db, event, self.day, 'requested', self.cfg, self.now, {})
        self.assertIsNotNone(live)
        self.assertIsNone(reason)
        self.assertEqual(self.db.total_changes, changes)

        # Wrong day & busy guards.
        tomorrow = self.day + dt.timedelta(days=1)
        self.assertEqual(agenda.validate_schedule_action(self.db, event, tomorrow, 'requested', self.cfg, self.now, {}),
                         (None, 'wrong_day'))
        self.assertEqual(agenda.validate_schedule_action(self.db, event, self.day, 'requested', self.cfg, self.now,
                                                         {'phase': 'focus'}),
                         (None, 'busy'))
        self.assertEqual(agenda.validate_schedule_action(self.db, event, self.day, 'requested', self.cfg, self.now, {},
                                                         starting=True),
                         (None, 'busy'))
        self.assertEqual(agenda.validate_schedule_action(self.db, event, self.day, 'requested', self.cfg, self.now, {},
                                                         eligible=lambda _: False),
                         (None, 'ineligible'))

        # Mutate minutes -> stale.
        with self.db:
            self.db.execute('UPDATE appointments SET minutes=45 WHERE key=?', (key,))
        self.assertEqual(agenda.validate_schedule_action(self.db, event, self.day, 'requested', self.cfg, self.now, {}),
                         (None, 'stale'))

        # Held appointment requires allow_review=True for requested start.
        with self.db:
            self.db.execute('UPDATE appointments SET minutes=30 WHERE key=?', (key,))
            worklog.decide(self.db, key, 'held')
        held_event, = [e for e in agenda.day_events(self.db, self.day, self.cfg, self.now, {})
                       if agenda.event_key(e) == key]
        self.assertEqual(agenda.validate_schedule_action(self.db, held_event, self.day, 'requested',
                                                         self.cfg, self.now, {}),
                         (None, 'needs_review'))
        ok_review, reason_review = agenda.validate_schedule_action(
            self.db, held_event, self.day, 'requested', self.cfg, self.now, {}, allow_review=True)
        self.assertIsNotNone(ok_review)
        self.assertIsNone(reason_review)

    def test_day_view_conflicts_provenance_travel_and_gap_helpers(self):
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218')
        academics.save_slot(self.db, cid, self.day.weekday(), '10:30', '11:30')
        agenda.save_block(self.db, self.day, 'Faculty sync', '11:00', 30, 'fixed', planner_owned=True)
        w_planner = worklog.create(
            self.db, 'Muse task', 'research', 'planner', now=int(self.now.timestamp()) - 3600,
        )
        k_planner = worklog.book(
            self.db, w_planner, int(dt.datetime.combine(self.day, dt.time(15, 0)).timestamp()), False, minutes=40,
        )
        w_waiting = self._task('Blocked')
        worklog.update(self.db, w_waiting, waiting_on='Feedback')
        w_open = self._task('Free task')

        before_changes = self.db.total_changes
        view = agenda.day_view(self.db, self.day, self.cfg, self.now, {})
        self.assertEqual(self.db.total_changes, before_changes)

        cls_row, = [r for r in view['rows'] if r['kind'] == 'class']
        self.assertEqual(cls_row['travel_text'], 'Travel 10:20–10:30')
        self.assertTrue(cls_row['conflict'])
        self.assertIn('Faculty sync 11:00–11:30', cls_row['conflict_text'])
        self.assertFalse(cls_row['planner_owned'])

        sync_row, = [r for r in view['rows'] if r['title'] == 'Faculty sync']
        self.assertTrue(sync_row['planner_owned'])
        self.assertIn('CS 218', sync_row['conflict_text'])
        self.assertIn('10:30–11:30', sync_row['conflict_text'])

        # work_items.source='planner' alone must not set planner_owned provenance.
        muse_row, = [r for r in view['rows'] if r['id'] == k_planner]
        self.assertFalse(muse_row['planner_owned'])
        self.assertTrue(muse_row['movable'])

        # plan_task_choices includes pending bookings in one batch query and omits waiting items.
        choices, queries = self._trace_sql(lambda: agenda.plan_task_choices(self.db))
        choice_map = {c['id']: c for c in choices}
        self.assertIn(w_planner, choice_map)
        self.assertIn(w_open, choice_map)
        self.assertNotIn(w_waiting, choice_map)
        self.assertEqual(choice_map[w_planner]['pending']['key'], k_planner)
        self.assertIsNone(choice_map[w_open]['pending'])
        appt_queries = [q for q in queries if q.startswith('SELECT * FROM appointments WHERE decision IN')]
        self.assertEqual(len(appt_queries), 1)

        # gap_fit_suggestions detects overlap, reports conflict details, and returns move_options.
        overlap_start = dt.datetime.combine(self.day, dt.time(11, 0))
        fit = agenda.gap_fit_suggestions(self.db, self.cfg, {}, overlap_start, 45, now=self.now)
        self.assertFalse(fit['fits'])
        self.assertIn('CS 218', fit['conflict_text'])
        self.assertIn('10:30–11:30', fit['conflict_text'])
        self.assertTrue(fit['options'])
        free_start = dt.datetime.combine(self.day, dt.time(16, 0))
        ok_fit = agenda.gap_fit_suggestions(self.db, self.cfg, {}, free_start, 45, now=self.now)
        self.assertTrue(ok_fit['fits'])
        self.assertEqual(ok_fit['options'], [])
        self.assertEqual(self.db.total_changes, before_changes)


if __name__ == '__main__':
    unittest.main()
