import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import academics
import core
import goals
import worklog


class AcademicsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = core.setup(self.root, self.root, self.root)
        self.addCleanup(self.db.close)
        self.monday = dt.date(2026, 12, 14)

    def test_course_and_slot_validation_and_goal_link(self):
        cid = academics.save_course(
            self.db,
            'Reinforcement Learning',
            code='CS 747',
            target_attendance=75,
            start_day='2026-12-01',
            end_day='2027-04-30',
            today=self.monday,
        )
        wid = worklog.create(self.db, 'Read Ch 1', 'research', source='course', course_id=cid)
        gid = academics.ensure_course_goal(self.db, cid, weekly_minutes=180, today=self.monday)
        self.assertEqual(academics.get_course(self.db, cid)['goal_id'], gid)
        self.assertEqual(worklog.get(self.db, wid)['goal_id'], gid)
        self.assertEqual(goals.get(self.db, gid)['target'], 180)

        for bad in (
            dict(name=''),
            dict(name='Dup', code='cs 747'),
            dict(name='Bad pct', target_attendance=0),
            dict(name='Bad pct2', target_attendance=101),
            dict(name='Bad dates', start_day='2026-12-20', end_day='2026-12-01'),
            dict(name='Bad res', resource='/definitely/missing/file'),
        ):
            with self.assertRaises(ValueError):
                academics.save_course(self.db, **bad)

        sid = academics.save_slot(self.db, cid, 0, '09:30', '10:30', kind='Lecture', room='LH 102')
        self.assertEqual(len(academics.list_slots(self.db, cid)), 1)
        for bad_slot in (
            dict(weekday=7, start_time='09:30', end_time='10:30'),
            dict(weekday=0, start_time='11:00', end_time='10:30'),
            dict(weekday=0, start_time='09:30', end_time='10:30', kind='Bogus'),
        ):
            with self.assertRaises(ValueError):
                academics.save_slot(self.db, cid, **bad_slot)
        academics.mark_attendance(
            self.db, cid, self.monday.isoformat(), '09:30', '10:30', status='Present', slot_id=sid
        )
        academics.remove_slot(self.db, sid)
        self.assertEqual(academics.attendance_stats(self.db, cid)['attended'], 1)

    def test_simultaneous_and_contiguous_blocks_and_30m_reminder(self):
        c1 = academics.save_course(self.db, 'Algorithms', code='CS 218', start_day='2026-12-01', today=self.monday)
        c2 = academics.save_course(self.db, 'Linear Algebra', code='MA 106', start_day='2026-12-01', today=self.monday)
        c3 = academics.save_course(self.db, 'Compilers', code='CS 302', start_day='2026-12-01', today=self.monday)
        c4 = academics.save_course(self.db, 'Ethics Lab', code='HS 200', start_day='2026-12-01', today=self.monday)

        # Simultaneous at 09:30-10:30 plus back-to-back at 10:35-11:35 -> ONE morning block.
        s1 = academics.save_slot(self.db, c1, 0, '09:30', '10:30', room='LH 101')
        academics.save_slot(self.db, c2, 0, '09:30', '10:30', room='LH 201')
        academics.save_slot(self.db, c3, 0, '10:35', '11:35', room='CC 102')
        # Separate afternoon class -> second block.
        academics.save_slot(self.db, c4, 0, '14:00', '15:00', kind='Lab', room='Lab 3')

        classes = academics.day_classes(self.db, self.monday)
        self.assertTrue(classes[0]['conflict'])
        self.assertTrue(classes[1]['conflict'])
        self.assertFalse(classes[2]['conflict'])

        blocks = academics.class_blocks(self.db, self.monday)
        self.assertEqual(len(blocks), 2)
        self.assertEqual((blocks[0]['start_time'], blocks[0]['end_time']), ('09:30', '11:35'))
        self.assertEqual(len(blocks[0]['classes']), 3)

        # 30 min before block start -> single reminder covering the whole stretch.
        at_905 = dt.datetime.combine(self.monday, dt.time(9, 5))
        rem = academics.due_class_reminder(self.db, at_905, lead_minutes=30)
        self.assertIsNotNone(rem)
        self.assertEqual(rem['minutes_until'], 25)
        self.assertEqual(len(rem['classes']), 3)
        with self.db:
            self.db.execute('INSERT INTO slots VALUES(?)', (rem['block_key'],))

        # No extra reminder before the 10:35 class inside the same contiguous block.
        at_1015 = dt.datetime.combine(self.monday, dt.time(10, 15))
        self.assertIsNone(academics.due_class_reminder(self.db, at_1015, lead_minutes=30))
        self.assertTrue(academics.in_class_at(self.db, at_1015))
        self.assertTrue(academics.in_class_at(self.db, dt.datetime.combine(self.monday, dt.time(10, 32))))

        # Waking up after shutdown at 12:15 does not fire stale morning reminders.
        at_1215 = dt.datetime.combine(self.monday, dt.time(12, 15))
        self.assertIsNone(academics.due_class_reminder(self.db, at_1215, lead_minutes=30))
        self.assertFalse(academics.in_class_at(self.db, at_1215))

        # Afternoon block gets its own reminder at 13:35, unless cancelled.
        at_1335 = dt.datetime.combine(self.monday, dt.time(13, 35))
        self.assertEqual(academics.due_class_reminder(self.db, at_1335, lead_minutes=30)['start_time'], '14:00')
        academics.cancel_day(self.db, self.monday, note='Holiday')
        self.assertEqual(academics.class_blocks(self.db, self.monday), [])
        self.assertIsNone(academics.due_class_reminder(self.db, at_1335, lead_minutes=30))
        academics.restore_occurrence(self.db, c1, self.monday.isoformat(), '09:30', slot_id=s1)
        self.assertEqual(len(academics.class_blocks(self.db, self.monday)), 1)

    def test_attendance_math_only_present_counts_toward_goal(self):
        cid = academics.save_course(
            self.db, 'Systems', code='CS 600', target_attendance=75,
            start_day='2026-12-01', end_day='2026-12-21', today=self.monday,
        )
        academics.save_slot(self.db, cid, 0, '09:30', '10:30')
        for day_num, status in (
            ('2026-12-01', 'Present'),
            ('2026-12-02', 'Present'),
            ('2026-12-03', 'Present'),
            ('2026-12-04', 'Absent'),
            ('2026-12-05', 'Excused'),
            ('2026-12-06', 'Cancelled'),
            ('2026-12-07', 'Cancelled'),
        ):
            academics.mark_attendance(self.db, cid, day_num, '09:30', '10:30', status=status)

        now = dt.datetime.combine(self.monday, dt.time(12, 0))
        stats = academics.attendance_stats(self.db, cid, now=now)
        # Only Present (3) counts toward goal; Excused stays in held denominator (5); Cancelled excluded.
        self.assertEqual(stats['attended'], 3)
        self.assertEqual(stats['held'], 5)
        self.assertEqual(stats['excused'], 1)
        self.assertEqual(stats['cancelled'], 2)
        self.assertAlmostEqual(stats['percentage'], 60.0)
        self.assertFalse(stats['met'])
        self.assertEqual(stats['need_attend'], 3)
        self.assertEqual(stats['unmarked'], 1)  # 2026-12-14 09:30 ended before 12:00
        self.assertEqual(stats['remaining'], 1)  # 2026-12-21
        self.assertFalse(stats['feasible'])

        # Reach 9 / 11 -> can miss 1 class while staying >= 75%.
        for day_num in ('2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11', '2026-12-12', '2026-12-13'):
            academics.mark_attendance(self.db, cid, day_num, '09:30', '10:30', status='Present')
        stats2 = academics.attendance_stats(self.db, cid, now=now)
        self.assertEqual((stats2['attended'], stats2['held']), (9, 11))
        self.assertTrue(stats2['met'])
        self.assertEqual(stats2['can_miss'], 1)

    def test_topics_assessments_tasks_export_and_erase(self):
        cid = academics.save_course(self.db, 'ML', code='CS 419', today=self.monday)
        academics.save_slot(self.db, cid, 2, '10:00', '11:00')
        academics.mark_attendance(self.db, cid, self.monday.isoformat(), '10:00', '11:00', status='Present')

        tids = academics.add_topics_bulk(self.db, cid, '- Linear Regression\n* Logistic Regression\nSVM')
        self.assertEqual(len(tids), 3)
        self.assertEqual(academics.cycle_topic_status(self.db, tids[0]), 'in_class')
        self.assertEqual(academics.cycle_topic_status(self.db, tids[1]), 'in_class')
        self.assertEqual(academics.cycle_topic_status(self.db, tids[0]), 'reviewed')
        summary = academics.topic_summary(academics.list_topics(self.db, cid))
        self.assertEqual((summary['covered'], summary['reviewed'], summary['behind']), (2, 1, 1))
        self.assertEqual(summary['next_topic']['id'], tids[1])

        aid = academics.save_assessment(
            self.db, cid, 'Midsem', kind='Midsem', due_day='2026-12-22', due_time='09:00', weight=30.0
        )
        prep_wid = academics.create_prep_task(self.db, aid)
        self.assertEqual(academics.list_assessments(self.db, cid)[0]['work_id'], prep_wid)

        # Future course task stays out of Today until worked on or due today; due-today task appears in Today.
        future_due = int(dt.datetime(2026, 12, 25, 23, 59).timestamp())
        today_due = int(dt.datetime.combine(dt.date.today(), dt.time(23, 59)).timestamp())
        worklog.create(self.db, 'Future Asgn', 'research', source='course', course_id=cid, kind='assignment', due_at=future_due)
        due_now = worklog.create(self.db, 'Due Today', 'research', source='course', course_id=cid, kind='lab', due_at=today_due)
        today_items = worklog.list_work(
            self.db,
            since=int(dt.datetime.combine(dt.date.today(), dt.time.min).timestamp()),
            today=dt.date.today().isoformat(),
        )
        self.assertEqual([i['id'] for i in today_items], [due_now])
        self.assertIsNone(worklog.resume_candidate(self.db))
        self.assertEqual(len(academics.list_tasks(self.db, course_id=cid)), 3)

        dest = self.root / 'export.json'
        core.export_history(self.db, dest)
        payload = json.loads(dest.read_text())
        for key in ('courses', 'class_slots', 'attendance_log', 'course_topics', 'assessments'):
            self.assertTrue(payload[key])

        # Erase wipes attendance, assessments, and tasks while preserving courses, timetable, and syllabus list.
        worklog.erase(self.db)
        self.assertEqual(len(academics.all_courses(self.db)), 1)
        self.assertEqual(len(academics.list_slots(self.db)), 1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM attendance_log').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM assessments').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 0)
        self.assertTrue(all(t['status'] == 'not_started' for t in academics.list_topics(self.db, cid)))

    def test_course_reports_single_pass_unmarked_matches_attendance_stats(self):
        cids = []
        for idx, code in enumerate(('CS 101', 'CS 102', 'CS 103')):
            cid = academics.save_course(
                self.db, f'Course {idx}', code=code, start_day='2026-12-01', today=self.monday
            )
            academics.save_slot(self.db, cid, 0, f'{9 + idx:02d}:00', f'{9 + idx:02d}:50')
            cids.append(cid)
        now = dt.datetime.combine(self.monday, dt.time(15, 0))
        with patch('academics.unmarked_classes', wraps=academics.unmarked_classes) as spy:
            reports = academics.course_reports(self.db, now=now)
            self.assertEqual(spy.call_count, 1)
        by_id = {r['id']: r for r in reports}
        for cid in cids:
            expected = academics.attendance_stats(self.db, cid, now=now)['unmarked']
            self.assertEqual(by_id[cid]['attendance']['unmarked'], expected)
            self.assertGreaterEqual(expected, 1)

    def test_unfinished_topics_caps_and_excludes_mastered(self):
        cid = academics.save_course(self.db, 'Compilers', code='CS 302', today=self.monday)
        tids = academics.add_topics_bulk(
            self.db,
            cid,
            'Lexing\nParsing\nType checking\nIR generation\nCodegen',
        )
        self.assertEqual(len(academics.unfinished_topics(self.db, cid, limit=4)), 4)
        self.assertEqual([t['id'] for t in academics.unfinished_topics(self.db, cid, limit=4)], tids[:4])

        # Cycling Lexing through not_started -> in_class -> reviewed -> mastered removes it
        self.assertEqual(academics.cycle_topic_status(self.db, tids[0]), 'in_class')
        self.assertEqual(academics.cycle_topic_status(self.db, tids[0]), 'reviewed')
        self.assertEqual(academics.cycle_topic_status(self.db, tids[0]), 'mastered')
        remaining = academics.unfinished_topics(self.db, cid, limit=4)
        self.assertEqual([t['id'] for t in remaining], tids[1:])

        for tid in tids[1:]:
            academics.set_topic_status(self.db, tid, 'mastered')
        self.assertEqual(academics.unfinished_topics(self.db, cid, limit=4), [])
        self.assertEqual(academics.unfinished_topics(self.db, None, limit=4), [])

    def test_workload_radar_risk_focus_rollup_and_attendance_watch(self):
        now = dt.datetime.combine(self.monday, dt.time(12, 0))
        now_ts = int(now.timestamp())
        today = now.date()

        # Course 1: high risk (due in 2d, 40m focus), overdue assessment, syllabus topics, and BELOW attendance (50% < 75%)
        c_high = academics.save_course(
            self.db, 'Algorithms', code='CS 218', target_attendance=75, today=today
        )
        t_ids = academics.add_topics_bulk(self.db, c_high, 'DP\nGraphs\nFlows')
        academics.set_topic_status(self.db, t_ids[0], 'reviewed')
        academics.set_topic_status(self.db, t_ids[1], 'mastered')
        academics.set_topic_status(self.db, t_ids[2], 'in_class')

        w1 = worklog.create(self.db, 'DP practice', 'research', source='course', course_id=c_high)
        w2 = worklog.create(self.db, 'Graph review', 'research', source='course', course_id=c_high)
        # 25m + 15m = 40m within 7d window; plus an old 120m session outside 7d window and a "Didn't start" session
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)",
            (now_ts - 3600, now_ts - 2100, 'DP practice', 'research', w1, 'completed'),
        )
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)",
            (now_ts - 7200, now_ts - 6300, 'Graph review', 'research', w2, 'completed'),
        )
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)",
            (now_ts - 9 * 86400, now_ts - 9 * 86400 + 7200, 'Old study', 'research', w1, 'completed'),
        )
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, outcome, work_id, status) VALUES (?,?,?,?,?,?,?)",
            (now_ts - 1800, now_ts - 600, 'Skipped', 'research', "Didn't start", w1, 'stopped'),
        )

        # Overdue assessment (even if another course had >=60m it would still be high), due in 2d, graded/done/no-date/far-future excluded
        aid_overdue = academics.save_assessment(
            self.db, c_high, 'Quiz 1', kind='Quiz', due_day=(today - dt.timedelta(days=1)).isoformat(), due_time='10:00'
        )
        aid_high = academics.save_assessment(
            self.db, c_high, 'Midsem', kind='Midsem', due_day=(today + dt.timedelta(days=2)).isoformat(), due_time='09:00'
        )
        academics.save_assessment(
            self.db, c_high, 'Graded Quiz', kind='Quiz', due_day=(today + dt.timedelta(days=1)).isoformat(), score=18.0
        )
        aid_done = academics.save_assessment(
            self.db, c_high, 'Done Prep', kind='Assignment', due_day=(today + dt.timedelta(days=1)).isoformat()
        )
        done_wid = academics.create_prep_task(self.db, aid_done)
        worklog.update(self.db, done_wid, outcome='Done')
        academics.save_assessment(self.db, c_high, 'Undated Project', kind='Project')
        academics.save_assessment(
            self.db, c_high, 'Final Exam', kind='Endsem', due_day=(today + dt.timedelta(days=20)).isoformat()
        )

        # Attendance: 1 Present, 1 Absent -> 50% (< 75% => below)
        academics.mark_attendance(self.db, c_high, '2026-12-08', '09:00', '10:00', status='Present')
        academics.mark_attendance(self.db, c_high, '2026-12-10', '09:00', '10:00', status='Absent')

        # Course 2: medium risk (due in 6d with 70m focus -> < 90m) and due in 2d with 70m -> also medium (>=60, <90);
        # plus NEAR attendance (80% with target 75% => <= min + 5)
        c_med = academics.save_course(
            self.db, 'Systems', code='CS 601', target_attendance=75, today=today
        )
        w_med = worklog.create(self.db, 'Lab study', 'research', source='course', course_id=c_med)
        # 80m raw with a 10m break = 70m net focus
        b_start = now_ts - 6000
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)",
            (b_start, b_start + 4800, 'Lab study', 'research', w_med, 'completed'),
        )
        self.db.execute("INSERT INTO timer_breaks VALUES (?,?,?)", (b_start, b_start + 1800, b_start + 2400))
        aid_med = academics.save_assessment(
            self.db, c_med, 'Lab Quiz', kind='Quiz', due_day=(today + dt.timedelta(days=6)).isoformat(), due_time='14:00'
        )
        for i in range(4):
            academics.mark_attendance(self.db, c_med, f'2026-12-0{i + 1}', '11:00', '12:00', status='Present')
        academics.mark_attendance(self.db, c_med, '2026-12-05', '11:00', '12:00', status='Absent')

        # Course 3: ok risk (due in 3d with 95m focus, AND due in 10d with 0m), SAFE attendance (85.7% > 80%)
        c_ok = academics.save_course(
            self.db, 'Compilers', code='CS 302', target_attendance=75, today=today
        )
        w_ok = worklog.create(self.db, 'Parser prep', 'research', source='course', course_id=c_ok)
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)",
            (now_ts - 8000, now_ts - 8000 + 5700, 'Parser prep', 'research', w_ok, 'completed'),
        )
        aid_ok_soon = academics.save_assessment(
            self.db, c_ok, 'Project Demo', kind='Project', due_day=(today + dt.timedelta(days=3)).isoformat(), due_time='16:00'
        )
        aid_ok_far = academics.save_assessment(
            self.db, c_ok, 'Term Paper', kind='Other', due_day=(today + dt.timedelta(days=10)).isoformat(), due_time='23:59'
        )
        for i in range(6):
            academics.mark_attendance(self.db, c_ok, f'2026-12-0{i + 1}', '15:00', '16:00', status='Present')
        academics.mark_attendance(self.db, c_ok, '2026-12-07', '15:00', '16:00', status='Absent')

        # Course 4: archived course should be excluded from both upcoming and attendance_watch
        c_arch = academics.save_course(self.db, 'Old Course', code='CS 100', target_attendance=80, today=today)
        academics.save_assessment(
            self.db, c_arch, 'Old Exam', due_day=(today + dt.timedelta(days=1)).isoformat()
        )
        academics.mark_attendance(self.db, c_arch, '2026-12-01', '09:00', '10:00', status='Absent')
        academics.archive_course(self.db, c_arch, True)

        # Course 5: held=0 should be excluded from attendance_watch
        academics.save_course(self.db, 'No Logs Yet', code='CS 101', target_attendance=75, today=today)

        radar = academics.workload_radar(self.db, now=now, days_ahead=14, study_window_days=7)
        upcoming = radar['upcoming']
        self.assertEqual([u['id'] for u in upcoming], [aid_overdue, aid_high, aid_ok_soon, aid_med, aid_ok_far])

        by_id = {u['id']: u for u in upcoming}
        self.assertEqual(by_id[aid_overdue]['days_left'], -1)
        self.assertEqual(by_id[aid_overdue]['risk'], 'high')
        self.assertEqual(by_id[aid_high]['course_short'], 'CS 218')
        self.assertEqual(by_id[aid_high]['course_focus_minutes'], 40)
        self.assertEqual((by_id[aid_high]['topics_done'], by_id[aid_high]['topics_total']), (2, 3))
        self.assertEqual(by_id[aid_high]['risk'], 'high')

        self.assertEqual(by_id[aid_med]['course_focus_minutes'], 70)
        self.assertEqual(by_id[aid_med]['days_left'], 6)
        self.assertEqual(by_id[aid_med]['risk'], 'medium')

        self.assertEqual(by_id[aid_ok_soon]['course_focus_minutes'], 95)
        self.assertEqual(by_id[aid_ok_soon]['risk'], 'ok')
        self.assertEqual(by_id[aid_ok_far]['days_left'], 10)
        self.assertEqual(by_id[aid_ok_far]['risk'], 'ok')

        watch = radar['attendance_watch']
        self.assertEqual([(w['course_id'], w['status']) for w in watch], [(c_high, 'below'), (c_med, 'near')])
        self.assertAlmostEqual(watch[0]['percentage'], 50.0)
        self.assertEqual((watch[0]['attended'], watch[0]['held'], watch[0]['min_attendance']), (1, 2, 75))
        self.assertAlmostEqual(watch[1]['percentage'], 80.0)
        self.assertEqual((watch[1]['attended'], watch[1]['held'], watch[1]['min_attendance']), (4, 5, 75))


if __name__ == '__main__':
    unittest.main()
