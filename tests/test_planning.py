import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import academics
import agenda
import core
import planning
import study
import worklog


class PlanningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = core.setup(self.root, self.root, self.root)
        self.addCleanup(self.db.close)
        self.monday = dt.date(2024, 4, 1)

    def test_manual_breaks_leave_automatic_windows_and_commitments_intact(self):
        cfg = {'routine': {'usual': dict(wake='08:00', bed='22:00',
                                         breaks={'Walk': ['16:00', '16:45']})}}
        agenda.save_block(self.db, self.monday, 'Rest', '10:00', 30, 'break')
        for hour, label in [(7, 'Sleep'), (10, 'Rest'), (16, 'Walk'), (23, 'Sleep')]:
            now = dt.datetime.combine(self.monday, dt.time(hour, 5))
            window, notice = planning.manual_window(self.db, now, cfg)
            self.assertIn(label, notice)
            self.assertEqual(academics.fit_focus_minutes(window, 25), 25)
            auto = planning.suggestion_window(self.db, now, routine=cfg['routine'])
            self.assertEqual(academics.fit_focus_minutes(auto, 25), 0)
        now = now.replace(hour=16)
        cfg['schedule'] = [dict(days=[0], time='16:20', minutes=25)]
        self.assertEqual(planning.manual_window(self.db, now, cfg)[0]['available_minutes'], 15)
        agenda.save_block(self.db, self.monday, 'Meeting', '16:00', 30, 'fixed')
        window, notice = planning.manual_window(self.db, now, cfg)
        self.assertEqual(window['label'], 'Meeting')
        self.assertFalse(notice)

    def test_start_early_window_respects_commitments_before_first_block(self):
        now = dt.datetime.combine(self.monday, dt.time(7, 20))
        worklog.create(self.db, 'Proof', 'research')
        schedule = [dict(days=[0], time='07:35', minutes=25)]
        plan = planning.build_plan(self.db, now=now, schedule=schedule)
        self.assertEqual(plan['blocks'][0]['start'].time(), dt.time(8))
        self.assertEqual(plan['free_minutes'], 15)
        for clock in (dt.time(7, 40), dt.time(13), dt.time(17, 10)):
            plan = planning.build_plan(self.db, now=dt.datetime.combine(self.monday, clock), schedule=schedule)
            self.assertEqual(plan['free_minutes'], 0)

    def test_start_now_with_seconds_and_small_daily_limit(self):
        now = dt.datetime.combine(self.monday, dt.time(10, 11, 42))
        worklog.create(self.db, 'Proof', 'research', estimate_minutes=30)
        blocks = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=15)['blocks']
        self.assertEqual([b['minutes'] for b in blocks], [15, 15])
        self.assertEqual(blocks[0]['start'], now)
        self.assertNotEqual(blocks[0]['start'].date(), blocks[1]['start'].date())

    def test_honor_saved_action_and_breaks_when_backfilling(self):
        now = dt.datetime.combine(self.monday, dt.time(10))
        cid = academics.save_course(self.db, 'Analysis', today=self.monday)
        academics.add_topics_bulk(self.db, cid, 'Limits')
        aid = academics.save_assessment(self.db, cid, 'Quiz', due_day=self.monday.isoformat(), due_time='12:00')
        wid = academics.create_prep_task(self.db, aid)
        worklog.update(self.db, wid, estimate_minutes=50, action='Redo example 1')
        blocks = planning.build_plan(self.db, now=now, break_minutes=7)['blocks']
        self.assertEqual([b['step'] for b in blocks], ['Redo example 1', 'Limits'])
        self.assertEqual(blocks[1]['start'] - blocks[0]['end'], dt.timedelta(minutes=7))

    def test_rescheduled_exam_and_personal_prep_target(self):
        now = dt.datetime.combine(self.monday, dt.time(9))
        cid = academics.save_course(self.db, 'Maths', today=self.monday)
        day = self.monday.isoformat()
        aid = academics.save_assessment(self.db, cid, 'Exam', due_day=day, due_time='14:00')
        wid = academics.create_prep_task(self.db, aid)
        academics.save_assessment(self.db, cid, 'Exam', due_day=day, due_time='09:20', aid=aid)
        self.assertEqual(worklog.get(self.db, wid)['due_at'], int(now.timestamp()) + 1200)
        plan = planning.build_plan(self.db, now=now)
        self.assertEqual(plan['blocks'][0]['minutes'], 20)
        self.assertEqual(plan['shortfalls'][0]['minutes'], 5)
        target = int(now.timestamp()) + 900
        worklog.update(self.db, wid, due_at=target)
        academics.save_assessment(self.db, cid, 'Exam', due_day=day, due_time='10:00', aid=aid)
        self.assertEqual(worklog.get(self.db, wid)['due_at'], target)
        self.assertEqual(planning.build_plan(self.db, now=now)['blocks'][0]['minutes'], 15)

    def test_classes_extras_buffer_meals_bounds_appointments_and_schedule(self):
        now = dt.datetime.combine(self.monday, dt.time(9, 10))
        now_ts = int(now.timestamp())
        cid = academics.save_course(
            self.db, 'Algorithms', code='CS 218', start_day='2024-01-01', today=self.monday
        )
        # Regular class 09:30-10:30 (10m pre-buffer blocks 09:20-10:30; 09:10-09:20 is only 10m < 25m)
        academics.save_slot(self.db, cid, 0, '09:30', '10:30')
        # Extra class 10:35-11:30 on Monday (buffer blocks 10:25-11:30)
        academics.add_extra_class(self.db, cid, self.monday.isoformat(), '10:35', '11:30', kind='Tutorial')
        # Cancelled afternoon class 14:00-15:00 should remain free
        slot_pm = academics.save_slot(self.db, cid, 0, '14:00', '15:00')
        academics.cancel_occurrence(
            self.db, cid, self.monday.isoformat(), '14:00', '15:00', slot_id=slot_pm
        )

        # Pending appointment at 15:00 blocks 15:00-15:25 and skips future plan from Next Up
        appt_wid = worklog.create(self.db, 'Future appointment', 'research', now=now_ts)
        appt_ts = int(dt.datetime.combine(self.monday, dt.time(15, 0)).timestamp())
        worklog.book(self.db, appt_wid, appt_ts, False)

        # Open tasks enough to fill today and spill into Tuesday
        wids = [
            worklog.create(self.db, f'Task {i}', 'research', action=f'Step {i}', now=now_ts - i)
            for i in range(6)
        ]

        schedule = (
            {'days': [0], 'time': '15:30', 'task': 'Standup', 'profile': 'research', 'enabled': True},
            {'days': [0], 'time': '16:00', 'task': 'Disabled slot', 'profile': 'research', 'enabled': False},
        )
        plan = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=120, schedule=schedule)
        blocks = plan['blocks']
        self.assertEqual(len(blocks), 6)
        self.assertEqual(plan['shortfalls'], [])

        expected_keys = {'start', 'end', 'minutes', 'item', 'step'}
        for b in blocks:
            self.assertEqual(set(b.keys()), expected_keys)
            self.assertIsInstance(b['start'], dt.datetime)
            self.assertIsInstance(b['end'], dt.datetime)
            self.assertEqual(b['minutes'], 25)
            self.assertEqual(b['end'] - b['start'], dt.timedelta(minutes=25))
            self.assertGreaterEqual(b['start'], now)
            self.assertGreaterEqual(b['start'].time(), dt.time(8, 0))
            self.assertLessEqual(b['end'].time(), dt.time(22, 0))
            self.assertLess((b['start'].date() - self.monday).days, 7)
            self.assertNotEqual(b['item']['work_id'], appt_wid)

        # Verify no overlaps with class + 10m buffer, extra class, lunch, snack, appointment, enabled schedule
        mon_blocks = [b for b in blocks if b['start'].date() == self.monday]
        self.assertEqual(len(mon_blocks), 4)  # 4 x 25m = 100m <= 120m daily goal
        forbidden = [
            (dt.datetime.combine(self.monday, dt.time(9, 20)), dt.datetime.combine(self.monday, dt.time(11, 30))),
            (dt.datetime.combine(self.monday, dt.time(12, 30)), dt.datetime.combine(self.monday, dt.time(14, 0))),
            (dt.datetime.combine(self.monday, dt.time(15, 0)), dt.datetime.combine(self.monday, dt.time(15, 25))),
            (dt.datetime.combine(self.monday, dt.time(15, 30)), dt.datetime.combine(self.monday, dt.time(15, 55))),
            (dt.datetime.combine(self.monday, dt.time(17, 0)), dt.datetime.combine(self.monday, dt.time(17, 30))),
        ]
        for b in mon_blocks:
            for f_start, f_end in forbidden:
                self.assertFalse(b['start'] < f_end and f_start < b['end'])

        # Cancelled 14:00 slot is used first; 11:30-12:30 was after extra class
        self.assertEqual(mon_blocks[0]['start'], dt.datetime.combine(self.monday, dt.time(11, 30)))
        self.assertIn(dt.datetime.combine(self.monday, dt.time(14, 0)), [b['start'] for b in mon_blocks])
        # Spilled tasks move to Tuesday starting 08:00
        tue_blocks = [b for b in blocks if b['start'].date() == self.monday + dt.timedelta(days=1)]
        self.assertEqual(len(tue_blocks), 2)
        self.assertEqual(tue_blocks[0]['start'], dt.datetime.combine(self.monday + dt.timedelta(days=1), dt.time(8, 0)))
        self.assertEqual({b['item']['work_id'] for b in blocks}, set(wids))

    def test_daily_goal_adapts_to_clipped_timer_and_manual_work(self):
        now = dt.datetime.combine(self.monday, dt.time(14, 0))
        now_ts = int(now.timestamp())
        mid_ts = int(dt.datetime.combine(self.monday, dt.time(0, 0)).timestamp())

        # Session crossing midnight (yesterday 23:40 -> today 00:35) with 10m break (00:10-00:20) => 25m today
        w_done = worklog.create(self.db, 'Morning study', 'research', now=mid_ts - 2000)
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (mid_ts - 1200, mid_ts + 2100, 'Morning study', 'research', w_done, 'completed'),
        )
        self.db.execute('INSERT INTO timer_breaks VALUES (?,?,?)', (mid_ts - 1200, mid_ts + 600, mid_ts + 1200))
        # Manual work today (50m) + ignored "Didn't start" manual item (30m)
        worklog.update(self.db, w_done, outcome='Done', manual_day=self.monday.isoformat(), manual_minutes=50)
        w_missed = worklog.create(self.db, 'Skipped manual', 'research', source='manual log', now=now_ts - 100)
        worklog.update(
            self.db, w_missed, outcome="Didn't start", manual_day=self.monday.isoformat(), manual_minutes=30
        )

        # Open work needing 3 blocks: today has 100 - (25 + 50) = 25m left -> 1 block today, 2 tomorrow
        for i in range(3):
            worklog.create(self.db, f'Open {i}', 'research', now=now_ts - i)

        plan = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=100)
        mon_blocks = [b for b in plan['blocks'] if b['start'].date() == self.monday]
        tue_blocks = [b for b in plan['blocks'] if b['start'].date() == self.monday + dt.timedelta(days=1)]
        self.assertEqual(len(mon_blocks), 1)
        self.assertEqual(len(tue_blocks), 2)
        # The previous date's exception ends at 00:30. The pause removes 10 minutes.
        routine = {'usual': dict(wake='07:30', bed='23:00', breaks={}),
                   str(self.monday - dt.timedelta(days=1)): dict(wake='08:00', bed='00:30', breaks={})}
        budget = planning.build_plan(self.db, now, daily_minutes=100, routine=routine)['budget']
        self.assertEqual((budget['logged'], budget['before_bed'], budget['remaining']), (75, 20, 25))

    def test_linked_prep_topics_estimates_spreading_skips_and_shortfalls(self):
        now = dt.datetime.combine(self.monday, dt.time(9, 30))
        now_ts = int(now.timestamp())
        cid = academics.save_course(self.db, 'Systems', code='CS 344', today=self.monday)
        tids = academics.add_topics_bulk(self.db, cid, 'Scheduling\nPaging\nLocks\nFilesystems\nMastered topic', now=now_ts)
        academics.set_topic_status(self.db, tids[-1], 'mastered', now=now_ts)

        # Raw assessment due in 4 days (no prep task) -> up to 3 unfinished topics * 25m = 75m spread over 3 days
        aid_raw = academics.save_assessment(
            self.db, cid, 'Midsem', due_day=(self.monday + dt.timedelta(days=4)).isoformat(), due_time='23:59', now=now_ts
        )

        # Linked prep task with estimate 60m and 20m already spent -> remaining 40m (25m + 15m), no duplication
        aid_linked = academics.save_assessment(
            self.db, cid, 'Lab Exam', due_day=(self.monday + dt.timedelta(days=2)).isoformat(), due_time='23:59', now=now_ts
        )
        prep_wid = academics.create_prep_task(self.db, aid_linked, profile='closed')
        worklog.update(self.db, prep_wid, estimate_minutes=60)
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (now_ts - 1500, now_ts - 300, 'CS 344 · Prepare for Lab Exam', 'closed', prep_wid, 'completed'),
        )

        # Tight deadline today 10:00 needing 75m -> only 1 x 25m fits in 09:30-10:00; 50m shortfall
        tight_due = int(dt.datetime.combine(self.monday, dt.time(10, 0)).timestamp())
        tight_wid = worklog.create(
            self.db, 'Submit proof', 'research', due_at=tight_due, estimate_minutes=75, now=now_ts
        )

        # Skipped items: done, waiting, usual study, future Focusdesk study
        done_wid = worklog.create(self.db, 'Already done', 'research', now=now_ts)
        worklog.update(self.db, done_wid, outcome='Done', manual_day=self.monday.isoformat())
        wait_wid = worklog.create(self.db, 'Waiting item', 'research', waiting_on='TA reply', now=now_ts)
        d1 = (self.monday + dt.timedelta(days=1)).isoformat()
        d2 = (self.monday + dt.timedelta(days=2)).isoformat()
        study.plan_pair(self.db, [d1, d2], ['Study A', 'Study B'], '16:00', 30, 'research', now=now_ts)

        plan = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=120)
        blocks = plan['blocks']

        # Tight deadline: scheduled before 10:00, never beyond deadline, and 50m surfaced in shortfalls
        tight_blocks = [b for b in blocks if b['item']['work_id'] == tight_wid]
        self.assertEqual(len(tight_blocks), 1)
        self.assertLessEqual(tight_blocks[0]['end'], dt.datetime.combine(self.monday, dt.time(10, 0)))
        self.assertEqual(plan['shortfalls'], [{
            'title': 'Submit proof', 'minutes': 50,
            'remaining_minutes': 75, 'free_minutes': 25, 'estimated': False,
            'deadline': dt.datetime.fromtimestamp(tight_due),
            'work_id': tight_wid, 'assessment_id': None,
        }])

        # Linked prep: 40m total (25m + 15m), no duplicate raw assessment entry
        linked_blocks = [b for b in blocks if b['item']['assessment_id'] == aid_linked]
        self.assertEqual(sum(b['minutes'] for b in linked_blocks), 40)
        self.assertEqual({b['item']['kind'] for b in linked_blocks}, {'work'})
        self.assertEqual(len({b['start'].date() for b in linked_blocks}), 2)

        # Raw assessment: 3 unfinished topics -> 75m spread across 3 distinct days with topic steps
        raw_blocks = [b for b in blocks if b['item']['assessment_id'] == aid_raw]
        self.assertEqual([b['minutes'] for b in raw_blocks], [25, 25, 25])
        self.assertEqual(len({b['start'].date() for b in raw_blocks}), 3)
        self.assertEqual([b['step'] for b in raw_blocks], ['Scheduling', 'Paging', 'Locks'])

        # Done, waiting, and future/usual study excluded
        titles = {b['item']['title'] for b in blocks}
        self.assertNotIn('Already done', titles)
        self.assertNotIn('Waiting item', titles)
        self.assertNotIn('Study A', titles)
        self.assertNotIn('Study B', titles)
        self.assertNotIn(wait_wid, {b['item']['work_id'] for b in blocks})

    def test_weekly_review_clipped_time_breaks_non_double_count_and_neglected(self):
        wed = self.monday + dt.timedelta(days=2)
        now = dt.datetime.combine(wed, dt.time(15, 0))
        now_ts = int(now.timestamp())
        mon_mid = int(dt.datetime.combine(self.monday, dt.time.min).timestamp())

        c1 = academics.save_course(self.db, 'Algorithms', code='CS 218', today=self.monday)
        c2 = academics.save_course(self.db, 'Databases', code='CS 317', today=self.monday)
        c_arch = academics.save_course(self.db, 'Archived', code='CS 100', today=self.monday)
        academics.archive_course(self.db, c_arch, True)
        academics.save_course(
            self.db, 'Future Course', code='CS 999', start_day='2024-05-01', today=self.monday
        )

        # Work item on c1 with multiple sessions + manual minutes (must not double-count manual_minutes)
        w1 = worklog.create(self.db, 'DP set', 'research', course_id=c1, now=mon_mid)
        # Session 1: Sunday 23:40 -> Monday 00:30 with break 00:05..00:15 => 20m inside this week
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (mon_mid - 1200, mon_mid + 1800, 'DP set', 'research', w1, 'completed'),
        )
        self.db.execute('INSERT INTO timer_breaks VALUES (?,?,?)', (mon_mid - 1200, mon_mid + 300, mon_mid + 900))
        # Session 2: ongoing active timer started Wed 14:40 => clipped at now (15:00) = 20m
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (now_ts - 1200, None, 'DP set', 'research', w1, 'active'),
        )
        # Session 3: Didn't start => excluded
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, outcome, work_id, status) VALUES (?,?,?,?,?,?,?)',
            (now_ts - 3600, now_ts - 1800, 'Skipped', 'research', "Didn't start", w1, 'stopped'),
        )
        # Manual minutes on w1 (15m on Tue) => counted once for c1 and research_minutes
        worklog.update(
            self.db, w1, outcome='Done', manual_day=(self.monday + dt.timedelta(days=1)).isoformat(), manual_minutes=15
        )

        # Closed-profile session on c1 (10m) => counts for c1, NOT for research_minutes
        w_closed = worklog.create(self.db, 'Lab code', 'closed', course_id=c1, now=mon_mid)
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (now_ts - 7200, now_ts - 6600, 'Lab code', 'closed', w_closed, 'completed'),
        )
        self.db.execute(
            "UPDATE work_items SET outcome='Done', done_on=? WHERE id=?",
            (wed.isoformat(), w_closed),
        )

        # Standalone Research session (25m) + old Done item from last week (excluded from results)
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (mon_mid + 36000, mon_mid + 37500, 'Paper reading', 'research', None, 'completed'),
        )
        w_old = worklog.create(self.db, 'Old work', 'research', course_id=c2, now=mon_mid - 7 * 86400)
        worklog.update(
            self.db, w_old, outcome='Done', manual_day=(self.monday - dt.timedelta(days=2)).isoformat(), manual_minutes=30
        )

        review = planning.weekly_review(self.db, now=now)
        self.assertEqual(review['since'], self.monday)
        # c1: 20 + 20 + 15 + 10 = 65m; c2: 0m & neglected=True; archived & future excluded
        self.assertEqual(
            review['courses'],
            [
                {'id': c1, 'label': 'CS 218 · Algorithms', 'minutes': 65, 'neglected': False},
                {'id': c2, 'label': 'CS 317 · Databases', 'minutes': 0, 'neglected': True},
            ],
        )
        # Research: 20 + 20 + 15 + 25 = 80m
        self.assertEqual(review['research_minutes'], 80)
        # Results: w1 and w_closed Done this week (w_old was last week)
        self.assertEqual(review['results'], 2)

    def test_plan_and_weekly_review_never_write_to_db(self):
        now = dt.datetime.combine(self.monday, dt.time(10, 0))
        now_ts = int(now.timestamp())
        cid = academics.save_course(self.db, 'Compilers', code='CS 302', today=self.monday)
        academics.save_slot(self.db, cid, 0, '11:00', '12:00')
        academics.add_topics_bulk(self.db, cid, 'Lexing\nParsing', now=now_ts)
        academics.save_assessment(
            self.db, cid, 'Quiz 1', due_day=(self.monday + dt.timedelta(days=1)).isoformat(), now=now_ts
        )
        wid = worklog.create(self.db, 'Read notes', 'research', now=now_ts)
        worklog.book(self.db, wid, int(dt.datetime.combine(self.monday, dt.time(15, 0)).timestamp()), False)
        self.db.commit()

        before_changes = self.db.total_changes
        counts_before = {
            t: self.db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
            for t in ('work_items', 'appointments', 'sessions', 'assessments', 'course_topics')
        }

        plan = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=120)
        review = planning.weekly_review(self.db, now=now)

        self.assertTrue(plan['blocks'])
        self.assertEqual(review['since'], self.monday)
        self.assertEqual(self.db.total_changes, before_changes)
        counts_after = {
            t: self.db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
            for t in ('work_items', 'appointments', 'sessions', 'assessments', 'course_topics')
        }
        self.assertEqual(counts_after, counts_before)

    def test_reminder_reservation_ignores_missing_deadline(self):
        now = dt.datetime.combine(self.monday, dt.time(10, 0))
        rem_dt = dt.datetime.combine(self.monday, dt.time(15, 0))
        rem_ts = int(rem_dt.timestamp())
        wid = worklog.create(self.db, 'Undated', 'research', estimate_minutes=45, now=int(now.timestamp()))
        item = worklog.next_up(self.db, now=now, ready_only=True, planning=True)[0]
        worklog.book(self.db, wid, rem_ts, False, minutes=30)
        with patch('worklog.next_up', return_value=[dict(item, not_before=rem_ts)]):
            blocks = planning.build_plan(self.db, now=now)['blocks']
        self.assertEqual((blocks[0]['start'], blocks[0]['end'], blocks[0]['minutes']), (rem_dt, rem_dt + dt.timedelta(minutes=30), 30))

    def test_shortfall_numbers_completed_effort_overlaps_breaks_and_estimated(self):
        fri = dt.date(2024, 4, 5)
        now = dt.datetime.combine(fri, dt.time(13, 30))
        now_ts = int(now.timestamp())
        due_1600 = int(dt.datetime.combine(fri, dt.time(16, 0)).timestamp())
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218', start_day='2024-01-01', today=fri)
        academics.save_slot(self.db, cid, 4, '14:00', '15:00')  # Buffer 13:50-15:00 overlaps lunch 12:30-14:00
        appt_wid = worklog.create(self.db, 'Office hours', 'research', now=now_ts)
        worklog.book(self.db, appt_wid, int(dt.datetime.combine(fri, dt.time(15, 0)).timestamp()), False, minutes=20)

        # 125m estimate - 20m completed timer - 15m manual today = 90m remaining (Didn't start excluded).
        wid = worklog.create(self.db, 'Lab report', 'research', due_at=due_1600, estimate_minutes=125, now=now_ts)
        t_start = int(dt.datetime.combine(fri, dt.time(11, 0)).timestamp())
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, outcome, work_id, status) VALUES (?,?,?,?,?,?,?)',
            (t_start, t_start + 1200, 'Lab report', 'research', 'Done', wid, 'completed'),
        )
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, outcome, work_id, status) VALUES (?,?,?,?,?,?,?)',
            (t_start + 1800, t_start + 3600, 'Lab report', 'research', "Didn't start", wid, 'stopped'),
        )
        worklog.update(self.db, wid, outcome='Progress', manual_day=fri.isoformat(), manual_minutes=15)

        plan = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=120, break_minutes=0)
        self.assertEqual(plan['budget']['logged'], 35)
        self.assertEqual(plan['shortfalls'], [{
            'title': 'Lab report', 'minutes': 50, 'remaining_minutes': 90, 'free_minutes': 40,
            'estimated': False, 'deadline': dt.datetime.fromtimestamp(due_1600),
            'work_id': wid, 'assessment_id': None,
        }])
        with_break = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=120, break_minutes=5)
        self.assertEqual((with_break['shortfalls'][0]['free_minutes'], with_break['shortfalls'][0]['minutes']), (35, 55))

        # Linked prep with unknown estimate uses earlier assessment deadline once and flags estimated=True.
        academics.add_topics_bulk(self.db, cid, 'Graphs\nFlows', now=now_ts)
        aid = academics.save_assessment(self.db, cid, 'Quiz', due_day=fri.isoformat(), due_time='16:00', now=now_ts)
        prep_wid = academics.create_prep_task(self.db, aid)
        worklog.update(self.db, prep_wid, due_at=int(dt.datetime.combine(fri, dt.time(20, 0)).timestamp()))
        est_plan = planning.build_plan(self.db, now=now, minutes=25, daily_minutes=50, break_minutes=0)
        prep_sfs = [sf for sf in est_plan['shortfalls'] if sf['assessment_id'] == aid]
        self.assertEqual(len(prep_sfs), 1)
        self.assertEqual(
            (prep_sfs[0]['remaining_minutes'], prep_sfs[0]['estimated'], prep_sfs[0]['deadline']),
            (50, True, dt.datetime.fromtimestamp(due_1600)),
        )
        self.assertLessEqual(sum(b['minutes'] for b in est_plan['blocks']), 15)

    def test_reproduction_separates_booking_from_suggestions_at_due_boundary(self):
        t = dt.datetime.combine(self.monday, dt.time(9, 40))
        ts = int(t.timestamp())
        paper = worklog.create(self.db, 'Paper', 'research', estimate_minutes=40, due_at=ts + 150 * 60, now=ts - 3600)
        worklog.book(self.db, paper, ts, False, minutes=90)
        other = worklog.create(self.db, 'Other', 'research', now=ts - 3000)
        self.db.commit()

        before_changes = self.db.total_changes
        for cap in (120, 480):
            for clock in (dt.time(9, 39), dt.time(9, 40), dt.time(9, 41)):
                now = dt.datetime.combine(self.monday, clock)
                day_focus = [
                    e for e in agenda.day_events(self.db, t.date(), dict(schedule=[], minutes=10), now=now)
                    if e['kind'] == 'focus'
                ]
                self.assertEqual(len(day_focus), 1)
                self.assertEqual(day_focus[0]['title'], 'Paper')
                self.assertEqual(day_focus[0]['start'], t)
                self.assertEqual(day_focus[0]['end'], t + dt.timedelta(minutes=90))

                raw = planning.build_plan(self.db, now=now, minutes=10, break_minutes=5, daily_minutes=cap)
                appts = planning.pending_appointments_by_work_day(self.db, t.date(), t.date(), 10, now=now)
                presented = planning.present_plan(raw, now=now, appointments=appts)

                if clock == dt.time(9, 39):
                    self.assertEqual(len(raw['reservations']), 1)
                    self.assertEqual(raw['reservations'][0]['start'], t)
                    self.assertEqual(raw['reservations'][0]['minutes'], 40)
                else:
                    paper_raw = [b for b in raw['blocks'] if b['item']['work_id'] == paper]
                    self.assertEqual(
                        [b['start'].strftime('%H:%M') for b in paper_raw],
                        ['11:10', '11:25', '11:40', '11:55'],
                    )
                    self.assertEqual(raw['reservations'], [])

                # Saved booking is never clipped to the 40-minute forecast reservation.
                self.assertEqual(len(presented['booked']), 1)
                bk = presented['booked'][0]
                self.assertEqual((bk['work_id'], bk['start'], bk['end'], bk['minutes']),
                                 (paper, t, t + dt.timedelta(minutes=90), 90))
                # Extra Paper rows disappear; Other stays inside optional suggestions only.
                self.assertEqual([g['item']['work_id'] for g in presented['today_groups']], [other])
                if clock != dt.time(9, 39):
                    self.assertEqual(presented['today_groups'][0]['blocks'][0]['start'].strftime('%H:%M'), '12:10')

        self.assertEqual(self.db.total_changes, before_changes)

    def test_pending_decisions_suppress_suggestions_and_earn_no_credit(self):
        t = dt.datetime.combine(self.monday, dt.time(9, 40))
        ts = int(t.timestamp())
        now = dt.datetime.combine(self.monday, dt.time(11, 20))
        wid = worklog.create(self.db, 'Paper', 'research', estimate_minutes=150, due_at=ts + 240 * 60, now=ts - 3600)
        key = worklog.book(self.db, wid, ts, False, minutes=90)
        # Log 20 minutes of actual timer work; booking must never subtract from remaining estimate.
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (ts - 1800, ts - 600, 'Paper', 'research', wid, 'completed'),
        )
        for decision in worklog.PENDING_DECISIONS:
            worklog.decide(self.db, key, decision)
            raw = planning.build_plan(self.db, now=now, minutes=10, break_minutes=5, daily_minutes=240)
            appts = planning.pending_appointments_by_work_day(self.db, self.monday, self.monday, 10, now=now)
            presented = planning.present_plan(raw, now=now, appointments=appts)
            self.assertNotIn(wid, [g['item']['work_id'] for g in presented['today_groups']], decision)
            self.assertEqual(len(presented['booked']), 1, decision)
            bk = presented['booked'][0]
            self.assertEqual(bk['remaining_estimate'], 130, decision)
            self.assertEqual(bk['minutes'], 90, decision)
            self.assertEqual(bk['needs_review'], decision in ('held', 'missed'), decision)
            self.assertEqual(bk['due_at'], ts + 240 * 60, decision)

    def test_same_title_tasks_ten_minute_booking_empty_day_and_shortfall_only(self):
        t = dt.datetime.combine(self.monday, dt.time(10, 0))
        ts = int(t.timestamp())
        w1 = worklog.create(self.db, 'Read paper', 'research', now=ts - 100)
        w2 = worklog.create(self.db, 'Read paper', 'research', now=ts - 200)
        # Empty day with no tasks except a 10-minute appointment on w1.
        worklog.book(self.db, w1, ts + 3600, False, minutes=10)
        raw = planning.build_plan(self.db, now=t, minutes=25, daily_minutes=120)
        appts = planning.pending_appointments_by_work_day(self.db, self.monday, self.monday, 25, now=t)
        presented = planning.present_plan(raw, now=t, appointments=appts)
        self.assertEqual(len(presented['booked']), 1)
        self.assertEqual(presented['booked'][0]['minutes'], 10)
        self.assertEqual([g['item']['work_id'] for g in presented['today_groups']], [w2])

        # Neither booked: both share a title but stay separate groups by candidate_key.
        worklog.clear_reminder(self.db, w1)
        raw2 = planning.build_plan(self.db, now=t, minutes=25, daily_minutes=120)
        presented2 = planning.present_plan(raw2, now=t, appointments={})
        self.assertEqual({g['key'] for g in presented2['today_groups']}, {('work', w1), ('work', w2)})

        # Deadline shortage survives even when suggestions are empty.
        shortfall = {'title': 'Proof', 'minutes': 30, 'remaining_minutes': 30,
                     'free_minutes': 0, 'estimated': False,
                     'deadline': t + dt.timedelta(hours=1), 'work_id': w1, 'assessment_id': None}
        sf_only = planning.present_plan({'blocks': [], 'shortfalls': [shortfall]}, now=t, appointments={})
        self.assertEqual(sf_only['today_groups'], [])
        self.assertEqual(sf_only['future_days'], {})
        self.assertEqual(sf_only['shortfalls'], [shortfall])

        empty = planning.present_plan({'blocks': [], 'shortfalls': []}, now=t, appointments={})
        self.assertEqual((empty['today_groups'], empty['future_days'], empty['booked'], empty['shortfalls']),
                         ([], {}, [], []))

    def test_present_plan_groups_distinct_ranges_and_blocks_future_reminder_start(self):
        now = dt.datetime.combine(self.monday, dt.time(10, 0))
        b1 = {
            'start': dt.datetime.combine(self.monday, dt.time(10, 0)),
            'end': dt.datetime.combine(self.monday, dt.time(10, 10)),
            'minutes': 10,
            'item': {'title': 'Task A', 'kind': 'work', 'work_id': 1, 'not_before': None},
            'step': 'First step',
        }
        b2 = {
            'start': dt.datetime.combine(self.monday, dt.time(10, 15)),
            'end': dt.datetime.combine(self.monday, dt.time(10, 25)),
            'minutes': 10,
            'item': {'title': 'Task A', 'kind': 'work', 'work_id': 1, 'not_before': None},
            'step': 'Second step',
        }
        b_future = {
            'start': dt.datetime.combine(self.monday, dt.time(15, 0)),
            'end': dt.datetime.combine(self.monday, dt.time(15, 25)),
            'minutes': 25,
            'item': {'title': 'Reminder item', 'kind': 'work', 'work_id': 2,
                     'not_before': int(dt.datetime.combine(self.monday, dt.time(15, 0)).timestamp())},
            'step': '',
        }
        presented = planning.present_plan(
            {'blocks': [b1, b2, b_future], 'shortfalls': [], 'free_minutes': 25}, now=now, appointments={}
        )
        self.assertEqual(len(presented['today_groups']), 2)
        g_a, g_f = presented['today_groups']
        self.assertEqual(g_a['count'], 2)
        self.assertEqual(g_a['total_minutes'], 20)
        self.assertEqual([(b['start'].strftime('%H:%M'), b['end'].strftime('%H:%M')) for b in g_a['blocks']],
                         [('10:00', '10:10'), ('10:15', '10:25')])
        self.assertEqual(g_a['step'], 'First step')
        self.assertEqual(g_a['start_minutes'], 10)
        self.assertTrue(g_f['is_future_reminder'])
        self.assertEqual(g_f['start_minutes'], 0)
        self.assertIsNone(g_f['start_block'])

    def test_allocate_item_reserved_slots_preserves_tuple_and_shortfall(self):
        now = dt.datetime.combine(self.monday, dt.time(10, 0))
        rem_dt = dt.datetime.combine(self.monday, dt.time(15, 0))
        rem_ts = int(rem_dt.timestamp())
        wid = worklog.create(self.db, 'Undated', 'research', estimate_minutes=45, now=int(now.timestamp()))
        item = dict(worklog.next_up(self.db, now=now, ready_only=True, planning=True)[0], not_before=rem_ts)
        worklog.book(self.db, wid, rem_ts, False, minutes=30)
        ctx = planning.build_context(self.db, now=now)
        res_slots = set()
        slots, needed, remaining, estimated, deadline, topics = planning.allocate_item(
            self.db, ctx, item, [list(s) for s in ctx['day_free']], list(ctx['day_budgets']), set(),
            reserved_slots=res_slots,
        )
        self.assertEqual((needed, remaining, estimated, deadline), (45, 0, False, None))
        self.assertEqual(len(res_slots), 1)
        self.assertIn((rem_dt, rem_dt + dt.timedelta(minutes=30), 30), slots)
        self.assertEqual(res_slots, {(rem_dt, rem_dt + dt.timedelta(minutes=30), 30)})
        sf = planning.item_shortfall(
            self.db, ctx, item, [list(s) for s in ctx['day_free']], list(ctx['day_budgets']), set()
        )
        self.assertEqual(sf, 0)

    def test_present_plan_caps_start_minutes_with_window_and_free_gap(self):
        now = dt.datetime.combine(self.monday, dt.time(10, 15))
        b_active = {
            'start': dt.datetime.combine(self.monday, dt.time(10, 0)),
            'end': dt.datetime.combine(self.monday, dt.time(10, 45)),
            'minutes': 15,
            'item': {'title': 'Active', 'kind': 'work', 'work_id': 1},
            'step': '',
        }
        b_later = {
            'start': dt.datetime.combine(self.monday, dt.time(16, 0)),
            'end': dt.datetime.combine(self.monday, dt.time(16, 45)),
            'minutes': 45,
            'item': {'title': 'Later', 'kind': 'work', 'work_id': 2},
            'step': '',
        }
        open_window = {'in_class': False, 'available_minutes': 135, 'suggested_minutes': 90,
                       'next_label': 'Lunch', 'next_time': '12:30', 'boundary': 'meal'}
        tight_window = {'in_class': False, 'available_minutes': 20, 'suggested_minutes': 20,
                        'next_label': 'Lunch', 'next_time': '10:35', 'boundary': 'meal'}
        class_window = {'in_class': True, 'available_minutes': 0, 'suggested_minutes': 0}

        # Missing free_minutes with active block caps non-active start even when window is open.
        p_active_cap = planning.present_plan({'blocks': [b_active, b_later]}, now=now, window=open_window)
        later_grp = next(g for g in p_active_cap['today_groups'] if g['key'] == ('work', 2))
        self.assertEqual(later_grp['start_minutes'], 15)

        # Explicit free_minutes represents the true continuous gap, overriding a shorter active block.
        p_gap = planning.present_plan(
            {'blocks': [b_active, b_later], 'free_minutes': 135}, now=now, window=open_window
        )
        self.assertEqual(next(g for g in p_gap['today_groups'] if g['key'] == ('work', 2))['start_minutes'], 45)

        # Shorter free_minutes caps offered duration and suppresses start below 10 min; clears stale reason.
        p_18 = planning.present_plan({'blocks': [b_later], 'free_minutes': 18}, now=now, window=tight_window)
        g_18 = p_18['today_groups'][0]
        self.assertEqual((g_18['start_minutes'], g_18['start_reason']), (18, ''))
        p_9 = planning.present_plan({'blocks': [b_later], 'free_minutes': 9}, now=now, window=open_window)
        self.assertEqual(p_9['today_groups'][0]['start_minutes'], 0)
        p_0 = planning.present_plan({'blocks': [b_later], 'free_minutes': 0}, now=now, window=open_window)
        self.assertEqual(p_0['today_groups'][0]['start_minutes'], 0)

        # Window strictly smaller than free_minutes keeps the window fit and reason.
        p_win = planning.present_plan({'blocks': [b_later], 'free_minutes': 60}, now=now, window=tight_window)
        g_win = p_win['today_groups'][0]
        self.assertEqual(g_win['start_minutes'], 20)
        self.assertIn('Lunch at 10:35', g_win['start_reason'])

        # In-class window blocks start even if free_minutes is positive.
        p_cls = planning.present_plan({'blocks': [b_active, b_later], 'free_minutes': 60}, now=now, window=class_window)
        self.assertTrue(all(g['start_minutes'] == 0 for g in p_cls['today_groups']))

        # break_notice caps offered duration to manual_minutes when window ignores breaks.
        p_brk = planning.present_plan(
            {'blocks': [b_later], 'break_notice': 'Lunch until 14:00', 'manual_minutes': 25},
            now=now, window=open_window,
        )
        self.assertEqual(p_brk['today_groups'][0]['start_minutes'], 25)

        # Free gap of 0 on an active block refuses to start.
        p_act_zero = planning.present_plan({'blocks': [b_active], 'free_minutes': 0}, now=now, window=open_window)
        self.assertEqual(p_act_zero['today_groups'][0]['start_minutes'], 0)

    def test_same_interval_uses_minute_precision_and_rejects_shifted_active_slots(self):
        base = {'start': dt.datetime(2026, 12, 15, 10, 0, 2), 'end': dt.datetime(2026, 12, 15, 10, 45, 2)}
        same_min = {'start': dt.datetime(2026, 12, 15, 10, 0, 55), 'end': dt.datetime(2026, 12, 15, 10, 45, 55)}
        next_min = {'start': dt.datetime(2026, 12, 15, 10, 1, 1), 'end': dt.datetime(2026, 12, 15, 10, 46, 1)}
        shifted = {'start': dt.datetime(2026, 12, 15, 10, 5), 'end': dt.datetime(2026, 12, 15, 10, 50)}
        shrunk = {'start': dt.datetime(2026, 12, 15, 10, 0), 'end': dt.datetime(2026, 12, 15, 10, 30)}
        aware_same = {
            'start': dt.datetime(2026, 12, 15, 10, 0, 10).astimezone().astimezone(dt.timezone.utc),
            'end': dt.datetime(2026, 12, 15, 10, 45, 10).astimezone().astimezone(dt.timezone.utc),
        }
        self.assertTrue(planning.same_interval(base, same_min))
        self.assertTrue(planning.same_interval(base, aware_same))
        self.assertFalse(planning.same_interval(base, next_min))
        self.assertFalse(planning.same_interval(base, shifted))
        self.assertFalse(planning.same_interval(base, shrunk))
        self.assertFalse(planning.same_interval(base, None))
        self.assertFalse(planning.same_interval(base, {'start': base['start']}))
