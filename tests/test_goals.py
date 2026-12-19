import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import core
import goals
import worklog


class GoalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = core.setup(self.root, self.root, self.root)
        self.addCleanup(self.db.close)
        self.day = dt.date(2024, 4, 1)  # Monday
        self.midnight = int(dt.datetime.combine(self.day, dt.time.min).timestamp())
        self.now = self.midnight + 600
        self.gid = goals.save(self.db, 'CP practice', 'daily', 'minutes', 30, today=self.day,
                              reminder='09:00', automatic=True)

    def report(self):
        return next(r for r in goals.reports(self.db, self.now) if r['id'] == self.gid)

    def test_active_time_rollover_and_excluded_break(self):
        wid = worklog.create(self.db, 'Solve A', 'research', goal_id=self.gid)
        start = self.midnight - 120
        self.db.execute('INSERT INTO sessions(start,finish,work_id,status) VALUES(?,?,?,?)',
                        (start, self.now + 1000, wid, 'active'))
        self.db.execute('INSERT INTO timer_breaks VALUES(?,?,?)', (start, self.midnight - 30, self.midnight + 100))
        result = self.report()
        self.assertEqual(result['today'], 500)
        self.assertEqual(result['week'], 500)
        self.assertEqual(result['month'], 500)
        self.assertEqual(result['total'], 590)
        self.assertEqual(core.metrics(self.db, days=1, now_ts=self.now)['focus_seconds'], 500)
        with patch('time.time', return_value=self.now):
            self.assertEqual(core.seven_day_rhythm(self.db, self.day)[-1]['focus_seconds'], 500)
            self.assertEqual(core.recent_sessions(self.db)[0]['duration_sec'], 590)
            self.assertEqual(worklog.list_work(self.db, goal_id=self.gid)[0]['timer_seconds'], 590)
        self.assertEqual(result['done'], 0)
        self.assertFalse(result['met'])
        self.db.execute("UPDATE sessions SET outcome=?", ("Didn't start",))
        self.assertEqual(self.report()['total'], 0)

    def test_older_work_can_be_linked_without_matching_titles(self):
        first = worklog.create(self.db, 'Same title', 'research')
        other = worklog.create(self.db, 'Same title', 'research')
        self.db.executemany('INSERT INTO sessions(start,finish,work_id) VALUES(?,?,?)',
                            [(self.midnight, self.midnight + 120, first),
                             (self.midnight + 200, self.midnight + 500, other)])
        worklog.update(self.db, first, goal_id=self.gid)
        self.assertEqual(self.report()['total'], 120)
        self.assertEqual([r['id'] for r in worklog.list_work(self.db, goal_id=self.gid)], [first])
        worklog.update(self.db, first, goal_id=None)
        self.assertEqual(self.report()['total'], 0)

    def test_dates_manual_time_reattribution_and_independent_results(self):
        before = self.day - dt.timedelta(days=1)
        gid = goals.save(self.db, 'Course', 'weekly', 'results', 1, today=before)
        item = worklog.create(self.db, 'Assignment', 'research', 'manual log', goal_id=gid)
        worklog.update(self.db, item, outcome='Done', manual_day=before.isoformat(), manual_minutes=40)
        other = next(r for r in goals.reports(self.db, self.now) if r['id'] == gid)
        self.assertEqual(other['total'], 2400)
        self.assertEqual(other['progress'], 0)
        self.assertEqual(other['done'], 1)
        worklog.update(self.db, item, manual_day=self.day.isoformat(), manual_minutes=25)
        worklog.update(self.db, item, result='Done on paper')
        other = next(r for r in goals.reports(self.db, self.now) if r['id'] == gid)
        self.assertTrue(other['met'])
        self.assertEqual(other['done'], 1)
        worklog.update(self.db, item, outcome='Progress', goal_id=self.gid)
        self.assertEqual(self.report()['manual'], 1500)
        self.assertEqual(self.report()['done'], 0)
        worklog.update(self.db, item, goal_id=None)
        self.assertEqual(self.report()['manual'], 0)

    def test_no_extra_reminders_after_target_archive_or_deadline(self):
        now = dt.datetime.fromtimestamp(self.now)
        self.assertTrue(goals.reminder_slots(self.db, now)[0]['automatic'])
        wid = worklog.create(self.db, 'Round', 'research', 'manual log', goal_id=self.gid)
        worklog.update(self.db, wid, manual_day=self.day.isoformat(), manual_minutes=30)
        self.assertTrue(self.report()['met'])
        self.assertEqual(goals.reminder_slots(self.db, now), [])
        tomorrow = now + dt.timedelta(days=1)
        self.assertEqual(len(goals.reminder_slots(self.db, tomorrow)), 1)
        goals.archive(self.db, self.gid)
        self.assertFalse(goals.reminder_slots(self.db, tomorrow))
        self.assertEqual(self.report()['total'], 1800)
        goals.archive(self.db, self.gid, False)
        goals.save(self.db, 'CP practice', 'weekly', 'minutes', 60, '01', reminder='09:00',
                   until_day=self.day.isoformat(), gid=self.gid)
        self.assertEqual(len(goals.reminder_slots(self.db, now)), 1)
        self.assertFalse(goals.reminder_slots(self.db, tomorrow))

    def test_validation(self):
        for changes in (dict(name=''), dict(target=0), dict(reminder='29:34'), dict(automatic=True),
                        dict(weekdays=''), dict(weekdays='7'), dict(until_day='not a date'), dict(name='cp PRACTICE')):
            args = dict(name='Read', unit='minutes', period='daily', target=10)
            with self.assertRaises(ValueError):
                goals.save(self.db, **(args | changes))
        with self.assertRaises(ValueError):
            worklog.validate_log((dt.date.today() + dt.timedelta(days=1)).isoformat(), 10)
        with self.assertRaises(ValueError):
            worklog.validate_log(self.day.isoformat(), -1)

    def test_persistence_export_and_erase(self):
        item = worklog.create(self.db, 'Practice', 'research', goal_id=self.gid)
        worklog.update(self.db, item, outcome='Done', manual_minutes=20, manual_day=self.day.isoformat())
        again = core.setup(self.root, self.root, self.root)
        self.addCleanup(again.close)
        self.assertEqual(goals.all_goals(again)[0]['id'], self.gid)
        dest = self.root / 'out.json'
        core.export_history(again, dest)
        export = json.loads(dest.read_text())
        self.assertEqual(export['goals'][0]['name'], 'CP practice')
        self.assertEqual(export['work_items'][0]['goal_id'], self.gid)
        self.assertEqual(export['work_items'][0]['manual_minutes'], 20)
        worklog.erase(again)
        self.assertEqual(goals.reports(self.db), [])

    def test_goal_pace_classification(self):
        # Monday morning at 09:30 -> daily goal reminder 09:00 with 0 progress is Behind
        late_morning = int(dt.datetime.combine(self.day, dt.time(9, 30)).timestamp())
        rep_behind = next(r for r in goals.reports(self.db, late_morning) if r['id'] == self.gid)
        self.assertEqual(rep_behind['pace'], 'Behind')

        # Early morning 08:30 before reminder -> On track
        early = int(dt.datetime.combine(self.day, dt.time(8, 30)).timestamp())
        rep_on_track = next(r for r in goals.reports(self.db, early) if r['id'] == self.gid)
        self.assertEqual(rep_on_track['pace'], 'On track')

        # Weekly goal created on Monday: Wednesday with 0 progress is Behind,
        # Wednesday with >= 2/7 of weekly target is On track, >= target is Done
        wid_goal = goals.save(self.db, 'Weekly CS', 'weekly', 'minutes', 210, today=self.day)
        wednesday = int(dt.datetime.combine(self.day + dt.timedelta(days=2), dt.time(11, 0)).timestamp())
        rep_wed_behind = next(r for r in goals.reports(self.db, wednesday) if r['id'] == wid_goal)
        self.assertEqual(rep_wed_behind['pace'], 'Behind')

        witem = worklog.create(self.db, 'Study CS', 'research', goal_id=wid_goal)
        worklog.update(self.db, witem, manual_day=self.day.isoformat(), manual_minutes=60)
        rep_wed_ok = next(r for r in goals.reports(self.db, wednesday) if r['id'] == wid_goal)
        self.assertEqual(rep_wed_ok['pace'], 'On track')

        worklog.update(self.db, witem, manual_day=self.day.isoformat(), manual_minutes=210)
        rep_done = next(r for r in goals.reports(self.db, wednesday) if r['id'] == wid_goal)
        self.assertEqual(rep_done['pace'], 'Done')

    def test_next_linked_tasks_prioritizes_ready_scheduled_and_excludes_archived_done(self):
        done_id = worklog.create(self.db, 'Already finished', 'research', goal_id=self.gid)
        worklog.update(self.db, done_id, outcome='Done')
        archived_id = worklog.create(self.db, 'Old archived', 'research', goal_id=self.gid)
        worklog.update(self.db, archived_id, archived=True)
        waiting_id = worklog.create(self.db, 'Blocked task', 'research', goal_id=self.gid)
        worklog.update(self.db, waiting_id, waiting_on='lab partner')
        unscheduled_id = worklog.create(self.db, 'Unscheduled task', 'research', goal_id=self.gid)
        scheduled_id = worklog.create(self.db, 'Booked problem', 'research', goal_id=self.gid)
        due_ts = int(dt.datetime.combine(self.day, dt.time(14, 0)).timestamp())
        worklog.book(self.db, scheduled_id, due_ts, False, minutes=30)

        other_gid = goals.save(self.db, 'Empty goal', 'weekly', 'minutes', 120, today=self.day)
        linked = goals.next_linked_tasks(self.db, [self.gid, other_gid])
        self.assertEqual(linked[self.gid]['id'], scheduled_id)
        self.assertEqual(linked[self.gid]['next_due'], due_ts)
        self.assertNotIn(other_gid, linked)
        self.assertNotEqual(linked[self.gid]['id'], unscheduled_id)
        self.assertNotEqual(linked[self.gid]['id'], waiting_id)
        self.assertEqual(goals.next_linked_tasks(self.db, []), {})
