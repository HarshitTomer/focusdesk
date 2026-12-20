"""Pure-data tests for Focus dashboard projection (Ticket E, no GTK)."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path

import academics
import agenda
import core
import worklog


class FocusDashboardDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db = core.setup(data_dir=root / 'data', conf_dir=root / 'conf', run_dir=root / 'run')
        self.addCleanup(self.db.close)
        self.day = dt.date(2024, 4, 1)  # Monday
        self.cfg = core.BASE | {
            'schedule': [],
            'routine': {},
            'minutes': 25,
            'daily_goal_minutes': 120,
            'profile': 'research',
        }

    def _at(self, hour, minute=0):
        return dt.datetime(self.day.year, self.day.month, self.day.day, hour, minute)

    def _empty_routine_cfg(self):
        day_tpl = {'wake': '00:00', 'bed': '23:59', 'breaks': {}}
        return self.cfg | {'routine': {'usual': day_tpl, 'weekend': day_tpl, 'weekend_days': [5, 6], 'overrides': {}}}

    def _cfg_with_schedule(self, slots):
        return self.cfg | {'schedule': slots}

    def test_due_reminder_precedes_recovery_and_next_up_with_zero_writes(self):
        now = self._at(9, 40)
        ts = int(now.timestamp())
        rec_id = worklog.create(self.db, 'Interrupted paper', 'research', action='Resume proof', now=ts - 600)
        due_id = worklog.create(
            self.db, 'Define the research deliverable', 'research',
            action='Write the success metric', now=ts - 3600,
        )
        worklog.update(self.db, due_id, result='Draft outline done')
        key = worklog.book(self.db, due_id, ts, False, minutes=90)
        agenda.save_block(self.db, self.day, 'Lunch', '12:30', 45, 'break')
        graph_id = worklog.create(self.db, 'Solve one graph problem', 'closed', now=ts - 3000)
        worklog.book(self.db, graph_id, int(self._at(14, 0).timestamp()), False, minutes=30)
        extra_id = worklog.create(self.db, 'Evening reading', 'research', now=ts - 2500)
        worklog.book(self.db, extra_id, int(self._at(18, 0).timestamp()), True, minutes=20)
        with self.db:
            self.db.execute(
                "INSERT INTO sessions(start,finish,task,profile,outcome,note,fatigue,planned_minutes,status,work_id,result) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (ts - 7200, ts - 7200 + 35 * 60, 'Earlier session', 'research', 'Progress', '', 0, 35,
                 'completed', rec_id, ''),
            )

        changes_before = self.db.total_changes
        queue = worklog.next_up(self.db, now=now, ready_only=True)
        dash = agenda.focus_dashboard_view(self.db, self._empty_routine_cfg(), now=now, recovered_id=rec_id, ready_queue=queue)
        self.assertEqual(self.db.total_changes, changes_before)

        self.assertEqual(dash['date_label'], 'Today · Mon 1 Apr')
        self.assertEqual(dash['clock_label'], '09:40')
        self.assertEqual(dash['summary_label'], 'Logged 35 min / Target 2 h')
        feat = dash['featured']
        self.assertEqual(feat['kind'], 'due_booking')
        self.assertEqual(feat['eyebrow'], 'REMINDER NOW')
        self.assertEqual(feat['key'], key)
        self.assertEqual(feat['duration_minutes'], 90)
        self.assertEqual(feat['window_text'], '09:40–11:10 · 1 h 30 min')
        self.assertEqual(feat['action'], 'Write the success metric')
        self.assertEqual(feat['checkpoint'], 'Draft outline done')
        self.assertEqual(feat['profile'], 'research')
        self.assertFalse(feat['automatic'])

        # Featured event excluded by key; next two real commitments shown; remainder summarized (Evening reading + Sleep).
        self.assertEqual([r['title'] for r in dash['later_rows']], ['Lunch', 'Solve one graph problem'])
        self.assertEqual(dash['more_count'], 2)
        self.assertFalse(any(r['id'] == key for r in dash['later_rows']))
        self.assertIsNone(dash['open_until'])

    def test_due_reminder_later_rows_exact_two_and_more_count(self):
        now = self._at(9, 40)
        ts = int(now.timestamp())
        due_id = worklog.create(self.db, 'Paper deliverable', 'research', now=ts - 3600)
        key = worklog.book(self.db, due_id, ts, False, minutes=90)
        agenda.save_block(self.db, self.day, 'Lunch', '12:30', 45, 'break')
        graph_id = worklog.create(self.db, 'Solve one graph problem', 'closed', now=ts - 3000)
        worklog.book(self.db, graph_id, int(self._at(14, 0).timestamp()), False, minutes=30)
        extra_id = worklog.create(self.db, 'Evening reading', 'research', now=ts - 2500)
        worklog.book(self.db, extra_id, int(self._at(18, 0).timestamp()), True, minutes=20)

        dash = agenda.focus_dashboard_view(self.db, self._empty_routine_cfg(), now=now)
        self.assertEqual([r['title'] for r in dash['later_rows']], ['Lunch', 'Solve one graph problem'])
        self.assertEqual(dash['more_count'], 2)
        self.assertFalse(any(r['id'] == key for r in dash['later_rows']))

    def test_auto_start_due_and_simultaneous_reminders_preserve_duplicate_titles(self):
        now = self._at(9, 40)
        ts = int(now.timestamp())
        w1 = worklog.create(self.db, 'Submit lab', 'research', now=ts - 600)
        w2 = worklog.create(self.db, 'Submit lab', 'closed', now=ts - 500)
        k1 = worklog.book(self.db, w1, ts, True, minutes=45)
        k2 = worklog.book(self.db, w2, ts, False, minutes=30)

        dash = agenda.focus_dashboard_view(self.db, self._empty_routine_cfg(), now=now)
        self.assertEqual(dash['featured']['eyebrow'], 'AUTO-START NOW')
        self.assertTrue(dash['featured']['automatic'])
        self.assertEqual(len(dash['simultaneous_due']), 2)
        self.assertTrue(dash['has_conflict'])
        self.assertIn('Overlaps', dash['summary_label'])
        # Both reminders stay pinned under distinct keys, with no Later duplicate.
        self.assertEqual(dash['featured']['key'], k1)
        self.assertEqual([r['id'] for r in dash['current_bookings']], [k1, k2])
        self.assertFalse({k1, k2}.intersection(r['id'] for r in dash['later_rows']))

    def test_routine_preview_never_creates_task_or_crashes_profile_lookup(self):
        now = self._at(10, 0)
        cfg = self._cfg_with_schedule([
            dict(days=[0], time='10:00', minutes=30, task='Morning routine', automatic=False, profile='closed')
        ])
        work_count_before = self.db.execute('SELECT count(*) FROM work_items').fetchone()[0]
        changes_before = self.db.total_changes

        dash = agenda.focus_dashboard_view(self.db, cfg, now=now)
        self.assertEqual(self.db.total_changes, changes_before)
        self.assertEqual(self.db.execute('SELECT count(*) FROM work_items').fetchone()[0], work_count_before)
        self.assertEqual(dash['featured']['kind'], 'due_booking')
        self.assertEqual(dash['featured']['profile'], 'closed')
        self.assertEqual(dash['featured']['title'], 'Morning routine')
        self.assertFalse(dash['featured']['automatic'])

    def test_priority_recovery_then_next_up_then_future_booking_then_empty(self):
        now = self._at(9, 0)
        ts = int(now.timestamp())
        cfg = self._empty_routine_cfg()
        # Empty day offers no fabricated research title.
        empty = agenda.focus_dashboard_view(self.db, cfg, now=now)
        self.assertIsNone(empty['featured'])
        self.assertTrue(empty['empty_day'])
        self.assertEqual(empty['open_until']['end_text'], '23:59')

        # Future booking only -> labeled NEXT AT HH:MM and listed once in Later today.
        fut_id = worklog.create(self.db, 'Paper draft', 'research', now=ts - 600)
        fut_key = worklog.book(self.db, fut_id, int(self._at(11, 30).timestamp()), False, minutes=60)
        fut_dash = agenda.focus_dashboard_view(self.db, cfg, now=now)
        self.assertEqual(fut_dash['featured']['kind'], 'future_booking')
        self.assertEqual(fut_dash['featured']['eyebrow'], 'NEXT AT 11:30')
        self.assertEqual(fut_dash['featured']['key'], fut_key)
        self.assertEqual([r['id'] for r in fut_dash['later_rows']].count(fut_key), 1)
        self.assertEqual(fut_dash['open_until']['end_text'], '11:30')

        # Next Up candidate beats future booking when idle and no booking is due yet.
        worklog.create(self.db, 'Unbooked ready task', 'research', action='Read intro', now=ts - 300)
        ready_q = worklog.next_up(self.db, now=now, ready_only=True)
        nu_dash = agenda.focus_dashboard_view(self.db, cfg, now=now, ready_queue=ready_q)
        self.assertEqual(nu_dash['featured']['kind'], 'ready_next')
        self.assertEqual(nu_dash['featured']['eyebrow'], 'SUGGESTED NEXT')
        # Future booking now appears in later_rows because it is not the featured event.
        self.assertEqual(nu_dash['later_rows'][0]['id'], fut_key)

        # Recovery beats Next Up.
        rec_id = worklog.create(self.db, 'Interrupted task', 'research', action='Fix test', now=ts - 900)
        worklog.update(self.db, rec_id, result='Half done')
        rec_dash = agenda.focus_dashboard_view(self.db, cfg, now=now, recovered_id=rec_id, ready_queue=ready_q)
        self.assertEqual(rec_dash['featured']['kind'], 'recovery')
        self.assertEqual(rec_dash['featured']['eyebrow'], 'INTERRUPTED')
        self.assertEqual(rec_dash['featured']['checkpoint'], 'Half done')

    def test_protected_time_and_needs_review_surface_explicitly(self):
        now = self._at(11, 30)
        ts = int(now.timestamp())
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218')
        academics.save_slot(self.db, cid, self.day.weekday(), '11:05', '12:30', room='LH 102')
        missed_id = worklog.create(self.db, 'Missed problem set', 'research', now=ts - 7200)
        worklog.book(self.db, missed_id, int(self._at(9, 0).timestamp()), False, minutes=30)
        worklog.decide(self.db, worklog.pending_for(self.db, missed_id)['key'], 'missed')

        dash = agenda.focus_dashboard_view(self.db, self._empty_routine_cfg(), now=now)
        self.assertIsNotNone(dash['protected_now'])
        self.assertEqual(dash['protected_now']['label'], 'Class')
        self.assertEqual(dash['protected_now']['end_text'], '12:30')
        self.assertIsNone(dash['open_until'])
        self.assertEqual(len(dash['needs_review']), 1)
        self.assertEqual(dash['needs_review'][0]['title'], 'Missed problem set')
        # Protected current event is not duplicated in later_rows.
        self.assertFalse(any(r['id'] == dash['protected_now']['id'] for r in dash['later_rows']))


if __name__ == '__main__':
    unittest.main()
