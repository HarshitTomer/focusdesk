import datetime as dt
import json
import sqlite3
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

        extra = academics.add_extra_class(self.db, cid, str(self.monday), '14:00', '15:00')
        self.assertEqual(academics.attendance_stats(self.db, cid, now)['remaining'], 2)
        academics.cancel_occurrence(self.db, cid, str(self.monday), '14:00', '15:00', override_id=extra)
        self.assertEqual(academics.attendance_stats(self.db, cid, now)['remaining'], 1)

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

    def test_prep_uses_first_open_topic_and_course_resource_once(self):
        cid = academics.save_course(self.db, 'Algorithms', resource='https://algo.example/')
        academics.add_topic(self.db, cid, 'Sorting', status='mastered')
        academics.add_topic(self.db, cid, 'Flow networks')
        academics.add_topic(self.db, cid, 'Matchings')
        aid = academics.save_assessment(self.db, cid, 'Quiz')
        wid = academics.create_prep_task(self.db, aid)
        item = worklog.get(self.db, wid)
        self.assertEqual(item['action'], 'Flow networks')
        self.assertEqual(item['resource'], 'https://algo.example/')
        worklog.update(self.db, wid, action='Practice Q2')
        self.assertEqual(academics.create_prep_task(self.db, aid), wid)
        self.assertEqual(worklog.get(self.db, wid)['action'], 'Practice Q2')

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

    def test_iitb_slot_migration_idempotent(self):
        legacy = sqlite3.connect(':memory:')
        self.addCleanup(legacy.close)
        legacy.executescript("""
            CREATE TABLE courses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
                name TEXT NOT NULL COLLATE NOCASE,
                term TEXT NOT NULL DEFAULT '',
                instructor TEXT NOT NULL DEFAULT '',
                room TEXT NOT NULL DEFAULT '',
                target_attendance INTEGER NOT NULL DEFAULT 75,
                start_day TEXT NOT NULL DEFAULT '',
                end_day TEXT NOT NULL DEFAULT '',
                goal_id INTEGER,
                resource TEXT NOT NULL DEFAULT '',
                created TEXT NOT NULL,
                archived INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE class_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                course_id INTEGER NOT NULL REFERENCES courses(id),
                kind TEXT NOT NULL DEFAULT 'Lecture',
                weekday INTEGER NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                room TEXT NOT NULL DEFAULT '',
                effective_from TEXT NOT NULL DEFAULT '',
                effective_until TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            );
            INSERT INTO courses(code, name, created) VALUES ('CS 101', 'Intro', '2026-12-01');
            INSERT INTO class_slots(course_id, weekday, start_time, end_time) VALUES (1, 0, '09:30', '10:30');
        """)
        academics.migrate(legacy)
        academics.migrate(legacy)

        course_cols = {r[1] for r in legacy.execute('PRAGMA table_info(courses)')}
        slot_cols = {r[1] for r in legacy.execute('PRAGMA table_info(class_slots)')}
        self.assertIn('slot_code', course_cols)
        self.assertIn('slot_code', slot_cols)
        self.assertEqual(legacy.execute('SELECT slot_code FROM courses WHERE id=1').fetchone()[0], '')
        self.assertEqual(legacy.execute('SELECT slot_code FROM class_slots WHERE id=1').fetchone()[0], '')

    def test_iitb_slot_registry_and_summary(self):
        expected_codes = [
            '1', '2', '3', '4', '5', '6', '7', '8', '9', '10',
            '11', '12', '13', '14', '15', 'X', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6',
        ]
        self.assertEqual(list(academics.IITB_SLOTS.keys()), expected_codes)
        for code, info in academics.IITB_SLOTS.items():
            self.assertIn(info['kind'], ('Lecture', 'Lab'))
            self.assertTrue(info['label'])
            self.assertTrue(info['meetings'])
            for weekday, start, end in info['meetings']:
                self.assertIn(weekday, range(5))
                self.assertLess(start, end)

        self.assertEqual(academics.slot_summary('8'), 'Mon & Thu · 14:00–15:25')
        self.assertEqual(academics.slot_summary('5'), 'Wed & Fri · 09:30–10:55')
        self.assertEqual(academics.slot_summary('1'), 'Mon 08:30–09:25, Tue 09:30–10:25, Thu 10:35–11:30')
        self.assertEqual(academics.slot_summary('L1'), 'Mon · 14:00–16:55')
        self.assertEqual(academics.slot_summary(''), '')
        self.assertEqual(academics.slot_summary(None), '')
        self.assertEqual(academics.slot_summary('99'), '')

    def test_apply_iitb_slot_creates_exact_meetings_and_validates(self):
        cases = [
            ('5', 'Lecture', [(2, '09:30', '10:55'), (4, '09:30', '10:55')]),
            ('8', 'Lecture', [(0, '14:00', '15:25'), (3, '14:00', '15:25')]),
            ('14', 'Lecture', [(1, '17:30', '18:55'), (4, '17:30', '18:55')]),
            ('1', 'Lecture', [(0, '08:30', '09:25'), (1, '09:30', '10:25'), (3, '10:35', '11:30')]),
            ('L1', 'Lab', [(0, '14:00', '16:55')]),
        ]
        for idx, (slot_code, expected_kind, expected_meetings) in enumerate(cases):
            cid = academics.save_course(
                self.db,
                f'Course {slot_code}',
                code=f'CS {700 + idx}',
                room=f'LH {100 + idx}',
                today=self.monday,
            )
            created_ids = academics.apply_iitb_slot(self.db, cid, slot_code)
            self.assertEqual(len(created_ids), len(expected_meetings))
            self.assertEqual(academics.get_course(self.db, cid)['slot_code'], slot_code)
            slots = academics.list_slots(self.db, cid)
            self.assertEqual(
                [(s['weekday'], s['start_time'], s['end_time'], s['kind'], s['room'], s['slot_code']) for s in slots],
                [(w, st, en, expected_kind, f'LH {100 + idx}', slot_code) for w, st, en in expected_meetings],
            )

        # Room override in apply_iitb_slot and save_course slot_code preservation
        cid = academics.save_course(self.db, 'Networks', code='CS 224', room='CC 101', slot_code='6', today=self.monday)
        self.assertEqual(academics.get_course(self.db, cid)['slot_code'], '6')
        academics.save_course(self.db, 'Computer Networks', code='CS 224', room='CC 101', cid=cid, today=self.monday)
        self.assertEqual(academics.get_course(self.db, cid)['slot_code'], '6')
        academics.apply_iitb_slot(self.db, cid, '6', room='LH 301')
        self.assertTrue(all(s['room'] == 'LH 301' for s in academics.list_slots(self.db, cid)))

        with self.assertRaises(ValueError):
            academics.apply_iitb_slot(self.db, cid, 'BAD')
        with self.assertRaises(ValueError):
            academics.apply_iitb_slot(self.db, 99999, '8')
        with self.assertRaises(ValueError):
            academics.save_course(self.db, 'Invalid Slot Course', slot_code='BAD')

    def test_apply_iitb_slot_replaces_auto_slots_and_preserves_manual_slots(self):
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218', room='LH 101', today=self.monday)
        tut_id = academics.save_slot(self.db, cid, 2, '16:00', '17:00', kind='Tutorial', room='Tut 2')

        slot5_ids = academics.apply_iitb_slot(self.db, cid, '5')
        self.assertEqual(len(academics.list_slots(self.db, cid)), 3)

        # Attendance and cancellation on an old auto slot should not fail or lose attendance history
        wed_str = (self.monday + dt.timedelta(days=2)).isoformat()
        fri_str = (self.monday + dt.timedelta(days=4)).isoformat()
        academics.mark_attendance(self.db, cid, wed_str, '09:30', '10:55', status='Present', slot_id=slot5_ids[0])
        academics.cancel_occurrence(self.db, cid, fri_str, '09:30', '10:55', slot_id=slot5_ids[1], note='No class')

        academics.apply_iitb_slot(self.db, cid, '8')
        all_rows = academics.list_slots(self.db, cid, include_inactive=True)
        auto_rows = [s for s in all_rows if s['slot_code'] != '']
        manual_rows = [s for s in all_rows if s['slot_code'] == '']
        self.assertEqual(len(auto_rows), 2)
        self.assertTrue(all(s['slot_code'] == '8' for s in auto_rows))
        self.assertEqual([(s['weekday'], s['start_time'], s['end_time']) for s in auto_rows], [(0, '14:00', '15:25'), (3, '14:00', '15:25')])
        self.assertEqual([s['id'] for s in manual_rows], [tut_id])
        self.assertEqual(manual_rows[0]['kind'], 'Tutorial')
        self.assertEqual(academics.attendance_stats(self.db, cid)['attended'], 1)

        # Clearing IITB slot removes auto-generated slots while keeping manual tutorial slot
        academics.apply_iitb_slot(self.db, cid, '')
        self.assertEqual(academics.get_course(self.db, cid)['slot_code'], '')
        remaining = academics.list_slots(self.db, cid, include_inactive=True)
        self.assertEqual([s['id'] for s in remaining], [tut_id])

    def test_slot_clashes_direct_cross_slot_archived_and_excluded(self):
        c1 = academics.save_course(self.db, 'Reinforcement Learning', code='CS 747', today=self.monday)
        academics.apply_iitb_slot(self.db, c1, '8')  # Mon & Thu 14:00-15:25

        c2 = academics.save_course(self.db, 'Systems Lab', code='CS 699', today=self.monday)
        academics.apply_iitb_slot(self.db, c2, 'L1')  # Mon 14:00-16:55

        c3 = academics.save_course(self.db, 'Compilers', code='CS 302', today=self.monday)
        academics.save_slot(self.db, c3, 1, '14:30', '15:30', kind='Tutorial')  # Tue manual clash with Slot 10 / L2

        c_arch = academics.save_course(self.db, 'Archived Slot 8', code='CS 001', today=self.monday)
        academics.apply_iitb_slot(self.db, c_arch, '8')
        academics.archive_course(self.db, c_arch, True)

        # Direct clash on Slot 8 plus cross-slot overlap with Lab L1, deduplicated per course, ignoring archived
        self.assertEqual(academics.slot_clashes(self.db, '8'), ['CS 699 (Lab L1)', 'CS 747 (Slot 8)'])
        # Excluding CS 747 leaves only CS 699 (Lab L1); excluding CS 699 leaves only CS 747 (Slot 8)
        self.assertEqual(academics.slot_clashes(self.db, '8', exclude_course_id=c1), ['CS 699 (Lab L1)'])
        self.assertEqual(academics.slot_clashes(self.db, 'L1', exclude_course_id=c2), ['CS 747 (Slot 8)'])

        # Slot 9 (Mon & Thu 15:30-16:55) does not overlap Slot 8, but overlaps Lab L1
        self.assertEqual(academics.slot_clashes(self.db, '9'), ['CS 699 (Lab L1)'])
        # Manual slot clash without slot_code
        self.assertEqual(academics.slot_clashes(self.db, '10'), ['CS 302'])
        # Non-overlapping slot
        self.assertEqual(academics.slot_clashes(self.db, '5'), [])
        self.assertEqual(academics.slot_clashes(self.db, ''), [])
        self.assertEqual(academics.slot_clashes(self.db, 'NOPE'), [])

    def test_day_classes_and_week_schedule_include_slot_code(self):
        c1 = academics.save_course(self.db, 'Reinforcement Learning', code='CS 747', start_day='2026-12-01', today=self.monday)
        academics.apply_iitb_slot(self.db, c1, '8')

        # Course with slot_code saved on course and a manually added slot falls back to courses.slot_code
        c2 = academics.save_course(self.db, 'Optics', code='PH 201', start_day='2026-12-01', slot_code='5', today=self.monday)
        academics.save_slot(self.db, c2, 0, '10:00', '11:00')

        # Manual course with no slot_code + extra class
        c3 = academics.save_course(self.db, 'Seminar', code='CS 799', start_day='2026-12-01', today=self.monday)
        academics.save_slot(self.db, c3, 0, '11:30', '12:30')
        academics.add_extra_class(self.db, c1, self.monday.isoformat(), '18:00', '19:00', note='Make-up')

        mon_classes = academics.day_classes(self.db, self.monday)
        by_key = {(o['course_id'], o['extra']): o for o in mon_classes}
        self.assertEqual(by_key[(c1, False)]['slot_code'], '8')
        self.assertEqual(by_key[(c2, False)]['slot_code'], '5')
        self.assertEqual(by_key[(c3, False)]['slot_code'], '')
        self.assertEqual(by_key[(c1, True)]['slot_code'], '8')

        week = dict(academics.week_schedule(self.db, ref_day=self.monday))
        thursday = self.monday + dt.timedelta(days=3)
        self.assertEqual([o['slot_code'] for o in week[thursday]], ['8'])

    def test_timetable_grid_bands_lunch_and_optional_rows(self):
        # Empty schedule: Mon-Fri (5 days) and fixed core bands + lunch, no optional rows.
        empty_grid = academics.timetable_grid(self.db, ref_day=self.monday)
        self.assertEqual(len(empty_grid['days']), 5)
        self.assertEqual([d.weekday() for d in empty_grid['days']], [0, 1, 2, 3, 4])
        self.assertEqual([r['key'] for r in empty_grid['rows']], ['m1', 'm2', 'lunch', 'a1', 'a2'])
        lunch_row = next(r for r in empty_grid['rows'] if r['key'] == 'lunch')
        self.assertEqual((lunch_row['kind'], lunch_row['start'], lunch_row['end']), ('lunch', '12:30', '14:00'))
        self.assertEqual(lunch_row['cells'], {0: [], 1: [], 2: [], 3: [], 4: []})

        # Slot 5 (Wed/Fri 09:30-10:55 -> m1) and Slot 8 (Mon/Thu 14:00-15:25 -> a1): still no evening rows.
        c5 = academics.save_course(self.db, 'Algorithms', code='CS 218', today=self.monday)
        academics.apply_iitb_slot(self.db, c5, '5')
        c8 = academics.save_course(self.db, 'RL', code='CS 747', today=self.monday)
        academics.apply_iitb_slot(self.db, c8, '8')

        grid1 = academics.timetable_grid(self.db, ref_day=self.monday)
        self.assertEqual([r['key'] for r in grid1['rows']], ['m1', 'm2', 'lunch', 'a1', 'a2'])
        by_key1 = {r['key']: r for r in grid1['rows']}
        self.assertEqual([o['course_id'] for o in by_key1['m1']['cells'][2]], [c5])
        self.assertEqual([o['course_id'] for o in by_key1['m1']['cells'][4]], [c5])
        self.assertEqual([o['course_id'] for o in by_key1['a1']['cells'][0]], [c8])
        self.assertEqual([o['course_id'] for o in by_key1['a1']['cells'][3]], [c8])

        # Add Slot 14 (Tue/Fri 17:30-18:55 -> e1): e1 appears while e2 stays hidden.
        c14 = academics.save_course(self.db, 'Robotics', code='ME 601', today=self.monday)
        academics.apply_iitb_slot(self.db, c14, '14')
        grid2 = academics.timetable_grid(self.db, ref_day=self.monday)
        self.assertEqual([r['key'] for r in grid2['rows']], ['m1', 'm2', 'lunch', 'a1', 'a2', 'e1'])
        by_key2 = {r['key']: r for r in grid2['rows']}
        self.assertEqual([o['course_id'] for o in by_key2['e1']['cells'][1]], [c14])
        self.assertEqual([o['course_id'] for o in by_key2['e1']['cells'][4]], [c14])

        # Add Saturday class -> expands days to 7 columns.
        c_sat = academics.save_course(self.db, 'Workshop', code='CS 790', today=self.monday)
        academics.save_slot(self.db, c_sat, 5, '19:00', '20:00')
        grid3 = academics.timetable_grid(self.db, ref_day=self.monday)
        self.assertEqual(len(grid3['days']), 7)
        self.assertEqual([r['key'] for r in grid3['rows']], ['m1', 'm2', 'lunch', 'a1', 'a2', 'e1', 'e2'])
        by_key3 = {r['key']: r for r in grid3['rows']}
        self.assertEqual([o['course_id'] for o in by_key3['e2']['cells'][5]], [c_sat])

    def test_timetable_grid_lab_rowspan_and_no_dropped_or_duplicated_classes(self):
        # L1 (Mon 14:00-16:55) gets rowspan=2 when a2 on Mon is free.
        c_lab = academics.save_course(self.db, 'Systems Lab', code='CS 699', today=self.monday)
        academics.apply_iitb_slot(self.db, c_lab, 'L1')
        # L5 (Wed 09:30-12:30) gets rowspan=2 when m1b is hidden and m2 on Wed is free.
        c_mlab = academics.save_course(self.db, 'Hardware Lab', code='EE 230', today=self.monday)
        academics.apply_iitb_slot(self.db, c_mlab, 'L5')

        grid_free = academics.timetable_grid(self.db, ref_day=self.monday)
        rows_free = {r['key']: r for r in grid_free['rows']}
        self.assertEqual(rows_free['a1']['cells'][0][0]['rowspan'], 2)
        self.assertEqual(rows_free['m1']['cells'][2][0]['rowspan'], 2)

        # Adding a Slot 9 class on Mon 15:30-16:55 (a2) forces L1 rowspan back to 1 so cells never collide.
        c9 = academics.save_course(self.db, 'Graphics', code='CS 475', today=self.monday)
        academics.apply_iitb_slot(self.db, c9, '9')
        grid_busy_a2 = academics.timetable_grid(self.db, ref_day=self.monday)
        rows_busy_a2 = {r['key']: r for r in grid_busy_a2['rows']}
        self.assertEqual(rows_busy_a2['a1']['cells'][0][0]['rowspan'], 1)
        self.assertEqual(rows_busy_a2['a2']['cells'][0][0]['course_id'], c9)
        self.assertEqual(rows_busy_a2['m1']['cells'][2][0]['rowspan'], 2)

        # Adding mixed 55-min Slot 1 (which enables m1b) + Slot 15 (e2) + Slot 6 (m2 on Wed)
        # drops L5 rowspan to 1 and places every single occurrence exactly once.
        c1 = academics.save_course(self.db, 'Calculus', code='MA 105', today=self.monday)
        academics.apply_iitb_slot(self.db, c1, '1')
        c6 = academics.save_course(self.db, 'Discrete Math', code='CS 207', today=self.monday)
        academics.apply_iitb_slot(self.db, c6, '6')
        c15 = academics.save_course(self.db, 'NLP', code='CS 626', today=self.monday)
        academics.apply_iitb_slot(self.db, c15, '15')

        grid_mixed = academics.timetable_grid(self.db, ref_day=self.monday)
        rows_mixed = {r['key']: r for r in grid_mixed['rows']}
        self.assertEqual([r['key'] for r in grid_mixed['rows']], ['m0', 'm1', 'm1b', 'm2', 'lunch', 'a1', 'a2', 'e2'])
        self.assertEqual(rows_mixed['m1']['cells'][2][0]['rowspan'], 1)

        # Verify every occurrence from week_schedule[:5] appears exactly once in grid_mixed.
        week_occs = [
            (d_idx, occ['slot_id'], occ['day'], occ['start_time'], occ['course_id'])
            for d_idx, (_day, items) in enumerate(academics.week_schedule(self.db, ref_day=self.monday)[:5])
            for occ in items
        ]
        grid_occs = [
            (d_idx, occ['slot_id'], occ['day'], occ['start_time'], occ['course_id'])
            for row in grid_mixed['rows']
            for d_idx, items in row['cells'].items()
            for occ in items
        ]
        self.assertEqual(sorted(grid_occs), sorted(week_occs))
        self.assertEqual(len(grid_occs), len(week_occs))

    def test_free_focus_window_active_lunch_buffer_and_end_of_day(self):
        # Day with no classes at all -> None even before 12:30.
        self.assertIsNone(academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(11, 0))))

        c_morn = academics.save_course(self.db, 'Algorithms', code='CS 218', today=self.monday)
        academics.save_slot(self.db, c_morn, 0, '09:30', '10:30')
        c_aft = academics.save_course(self.db, 'Reinforcement Learning', code='CS 747', today=self.monday)
        academics.apply_iitb_slot(self.db, c_aft, '8')  # Mon & Thu 14:00-15:25

        # Inside an active lecture -> in_class=True, available/suggested=0.
        during_morn = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(9, 45)))
        self.assertEqual(during_morn, {
            'in_class': True,
            'label': 'CS 218',
            'ends_at': '10:30',
            'available_minutes': 0,
            'suggested_minutes': 0,
        })
        self.assertTrue(academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(9, 30)))['in_class'])

        # 60m remaining before 14:00 (at 13:00): 10m buffer leaves 50m -> suggests 45m.
        at_1300 = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(13, 0)))
        self.assertEqual(at_1300, {
            'in_class': False,
            'next_label': 'CS 747',
            'next_time': '14:00',
            'is_lunch': False,
            'gap_minutes': 60,
            'available_minutes': 50,
            'suggested_minutes': 45,
        })

        # 11:40 before 12:30 lunch on a day with afternoon class -> stops at 12:30 Lunch (50m gap, 40m avail -> 30m).
        at_1140 = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(11, 40)))
        self.assertEqual(at_1140, {
            'in_class': False,
            'next_label': 'Lunch',
            'next_time': '12:30',
            'is_lunch': True,
            'gap_minutes': 50,
            'available_minutes': 40,
            'suggested_minutes': 30,
        })

        # At 12:30 lunch start -> skips lunch boundary and sees 14:00 class (90m gap, 80m avail -> 60m).
        at_1230 = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(12, 30)))
        self.assertFalse(at_1230['is_lunch'])
        self.assertEqual((at_1230['next_label'], at_1230['next_time']), ('CS 747', '14:00'))
        self.assertEqual((at_1230['gap_minutes'], at_1230['available_minutes'], at_1230['suggested_minutes']), (90, 80, 60))

        # Tight gap < 20m (15m remaining -> 5m available < 10m) -> suggested_minutes=0.
        at_1345 = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(13, 45)))
        self.assertEqual((at_1345['gap_minutes'], at_1345['available_minutes'], at_1345['suggested_minutes']), (15, 5, 0))

        # Before morning class starting before 12:30 -> picks morning class, not lunch.
        at_0830 = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(8, 30)))
        self.assertFalse(at_0830['is_lunch'])
        self.assertEqual((at_0830['next_label'], at_0830['next_time'], at_0830['suggested_minutes']), ('CS 218', '09:30', 45))

        # After the last class of the day -> None.
        self.assertIsNone(academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(15, 25))))
        self.assertIsNone(academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(17, 0))))

        # If afternoon class is cancelled, after morning class (even before 12:30) returns None.
        academics.cancel_occurrence(self.db, c_aft, self.monday.isoformat(), '14:00', '15:25')
        self.assertIsNone(academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(11, 40))))

    def test_free_focus_window_custom_and_disabled_lunch(self):
        c_eve = academics.save_course(self.db, 'RL', code='CS 747', today=self.monday)
        academics.save_slot(self.db, c_eve, 0, '18:00', '19:00')
        custom = {'Lunch': ['13:00', '14:00'], 'Snacks': ['17:00', '17:30']}
        at_1240 = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(12, 40)), meals=custom)
        self.assertEqual((at_1240['next_label'], at_1240['next_time'], at_1240['is_lunch'], at_1240['available_minutes']), ('Lunch', '13:00', True, 10))
        no_lunch = {'Lunch': None, 'Snacks': ['17:00', '17:30']}
        at_1200 = academics.free_focus_window(self.db, dt.datetime.combine(self.monday, dt.time(12, 0)), meals=no_lunch)
        self.assertEqual((at_1200['next_label'], at_1200['next_time'], at_1200['is_lunch'], at_1200['available_minutes']), ('CS 747', '18:00', False, 350))

    def test_attendance_watch_lookback_boundary_unknown_cancelled_and_margin(self):
        self.assertEqual(academics.UNMARKED_LOOKBACK_DAYS, 14)
        now = dt.datetime(2026, 12, 19, 12, 0)
        today = now.date()
        c1 = academics.save_course(
            self.db, 'Networks', code='CS 210', target_attendance=75,
            start_day=(today - dt.timedelta(days=40)).isoformat(),
            end_day=(today + dt.timedelta(days=7)).isoformat(),
            today=today,
        )
        # Semester marks older than the 14-day unmarked lookback still count in totals.
        for age, status in ((25, 'Present'), (24, 'Absent'), (23, 'Excused'), (22, 'Present')):
            day = (today - dt.timedelta(days=age)).isoformat()
            oid = academics.add_extra_class(self.db, c1, day, '09:00', '10:00')
            academics.mark_attendance(self.db, c1, day, '09:00', '10:00', status=status, override_id=oid, now=now.timestamp())

        # Boundary: 15 days ago excluded; 14 days ago included; cancelled and ongoing excluded.
        day_15 = (today - dt.timedelta(days=15)).isoformat()
        day_14 = (today - dt.timedelta(days=14)).isoformat()
        day_cancelled = (today - dt.timedelta(days=3)).isoformat()
        day_recent = (today - dt.timedelta(days=1)).isoformat()
        academics.add_extra_class(self.db, c1, day_15, '09:00', '10:00')
        ovr_14 = academics.add_extra_class(self.db, c1, day_14, '09:00', '10:00')
        ovr_cancelled = academics.add_extra_class(self.db, c1, day_cancelled, '09:00', '10:00')
        academics.cancel_occurrence(self.db, c1, day_cancelled, '09:00', '10:00', override_id=ovr_cancelled, note='Cancelled')
        ovr_early = academics.add_extra_class(self.db, c1, day_recent, '09:00', '10:00')
        ovr_late = academics.add_extra_class(self.db, c1, day_recent, '14:00', '15:00')
        academics.add_extra_class(self.db, c1, today.isoformat(), '11:30', '12:30')

        # Course with only unmarked classes distinguishes unknown from absence and stays out of Watch (held=0).
        c_unknown = academics.save_course(
            self.db, 'Seminar', code='CS 799', target_attendance=75,
            start_day=(today - dt.timedelta(days=10)).isoformat(), today=today,
        )
        academics.add_extra_class(self.db, c_unknown, day_recent, '10:00', '11:00')
        unknown_stats = academics.attendance_stats(self.db, c_unknown, now=now)
        self.assertEqual((unknown_stats['held'], unknown_stats['absent'], unknown_stats['unmarked']), (0, 0, 1))
        self.assertIsNone(unknown_stats['percentage'])

        with patch('academics.unmarked_classes', wraps=academics.unmarked_classes) as spy:
            radar = academics.workload_radar(self.db, now=now)
            self.assertEqual(spy.call_count, 1)

        watch = radar['attendance_watch']
        self.assertEqual([w['course_id'] for w in watch], [c1])
        w = watch[0]
        stats = academics.attendance_stats(self.db, c1, now=now)
        report_att = next(c['attendance'] for c in academics.course_reports(self.db, now=now) if c['id'] == c1)
        self.assertEqual(stats['unmarked'], 3)
        self.assertEqual(report_att['unmarked'], 3)
        self.assertEqual((w['attended'], w['absent'], w['excused'], w['cancelled'], w['held']), (2, 1, 1, 1, 4))
        self.assertAlmostEqual(w['percentage'], 50.0)
        self.assertEqual((w['target'], w['min_attendance'], w['status']), (75, 75, 'below'))
        self.assertEqual((w['met'], w['can_miss'], w['need_attend'], w['remaining'], w['feasible']), (False, 0, 4, 0, False))
        self.assertEqual((w['unmarked'], w['lookback_days']), (3, 14))
        self.assertEqual(w['target_kind'], 'unmarked')
        self.assertEqual(w['target_occurrence']['override_id'], ovr_late)
        self.assertEqual(w['target_key'], academics.occurrence_key(w['target_occurrence']))

        # Once all unmarked classes are marked, Watch falls back to the latest resolvable non-cancelled mark.
        academics.mark_attendance(self.db, c1, day_14, '09:00', '10:00', status='Present', override_id=ovr_14)
        academics.mark_attendance(self.db, c1, day_recent, '09:00', '10:00', status='Present', override_id=ovr_early)
        academics.mark_attendance(self.db, c1, day_recent, '14:00', '15:00', status='Present', override_id=ovr_late)
        w2 = academics.workload_radar(self.db, now=now)['attendance_watch'][0]
        self.assertEqual((w2['unmarked'], w2['status'], w2['target_kind']), (0, 'below', 'marked'))
        self.assertEqual(w2['target_occurrence']['override_id'], ovr_late)
        self.assertEqual(w2['target_key'], academics.occurrence_key(w2['target_occurrence']))

        # Removing the latest extra class safely skips the orphaned log and falls back to the prior valid mark.
        academics.remove_override(self.db, ovr_late)
        w3 = academics.workload_radar(self.db, now=now)['attendance_watch'][0]
        self.assertEqual(w3['target_kind'], 'marked')
        self.assertEqual(w3['target_occurrence']['override_id'], ovr_early)

        # If a course in Watch has no resolvable timetable occurrences, fallback stays None.
        c_orphan = academics.save_course(self.db, 'Legacy', code='CS 050', target_attendance=75, today=today)
        academics.mark_attendance(self.db, c_orphan, day_recent, '08:00', '09:00', status='Absent')
        w_orphan = next(item for item in academics.workload_radar(self.db, now=now)['attendance_watch'] if item['course_id'] == c_orphan)
        self.assertIsNone(w_orphan['target_occurrence'])
        self.assertIsNone(w_orphan['target_key'])
        self.assertIsNone(w_orphan['target_kind'])

        # A low-attendance course with only a mark 15 days ago stays on Watch without targeting the old class.
        c_old_mark = academics.save_course(
            self.db, 'History', code='HS 101', target_attendance=75,
            start_day=(today - dt.timedelta(days=20)).isoformat(), today=today,
        )
        ovr_old_mark = academics.add_extra_class(self.db, c_old_mark, day_15, '10:00', '11:00')
        academics.mark_attendance(
            self.db, c_old_mark, day_15, '10:00', '11:00', status='Absent', override_id=ovr_old_mark, now=now.timestamp(),
        )
        w_old = next(item for item in academics.workload_radar(self.db, now=now)['attendance_watch'] if item['course_id'] == c_old_mark)
        self.assertEqual((w_old['held'], w_old['absent'], w_old['unmarked'], w_old['status']), (1, 1, 0, 'below'))
        self.assertIsNone(w_old['target_occurrence'])
        self.assertIsNone(w_old['target_key'])
        self.assertIsNone(w_old['target_kind'])

    def test_duplicate_similar_classes_have_isolated_identity_and_marks(self):
        now = dt.datetime.combine(self.monday, dt.time(15, 0))
        cid = academics.save_course(
            self.db, 'Algorithms', code='CS 218', target_attendance=75,
            start_day=self.monday.isoformat(), today=self.monday,
        )
        s1 = academics.save_slot(self.db, cid, self.monday.weekday(), '09:30', '10:30', kind='Lecture')
        s2 = academics.save_slot(self.db, cid, self.monday.weekday(), '09:30', '10:30', kind='Lecture')
        ovr = academics.add_extra_class(
            self.db, cid, self.monday.isoformat(), '09:30', '10:30', kind='Lecture', note='Extra handout',
        )
        classes = academics.day_classes(self.db, self.monday, now=now)
        self.assertEqual(len(classes), 3)
        self.assertEqual(len({academics.occurrence_key(o) for o in classes}), 3)

        academics.mark_attendance(
            self.db, cid, self.monday.isoformat(), '09:30', '10:30', kind='Lecture',
            status='Absent', note='S1 note', slot_id=s1,
        )
        academics.cancel_occurrence(
            self.db, cid, self.monday.isoformat(), '09:30', '10:30', kind='Lecture',
            slot_id=s2, note='S2 cancelled',
        )
        by_id = {(o['slot_id'], o['override_id']): o for o in academics.day_classes(self.db, self.monday, now=now)}
        self.assertEqual((by_id[(s1, None)]['attendance_status'], by_id[(s1, None)]['attendance_note']), ('Absent', 'S1 note'))
        self.assertEqual((by_id[(s2, None)]['cancelled'], by_id[(s2, None)]['cancel_note']), (True, 'S2 cancelled'))
        self.assertEqual((by_id[(None, ovr)]['attendance_status'], by_id[(None, ovr)]['attendance_note']), ('', 'Extra handout'))

        w = academics.workload_radar(self.db, now=now)['attendance_watch'][0]
        self.assertEqual(w['unmarked'], 1)
        self.assertEqual(w['target_kind'], 'unmarked')
        self.assertEqual(w['target_occurrence']['override_id'], ovr)
        self.assertIsNone(w['target_occurrence']['slot_id'])

        academics.mark_attendance(
            self.db, cid, self.monday.isoformat(), '09:30', '10:30', kind='Lecture',
            status='Present', note='Extra handout', override_id=ovr,
        )
        academics.clear_attendance(
            self.db, cid, self.monday.isoformat(), '09:30', kind='Lecture', override_id=ovr,
        )
        after = {(o['slot_id'], o['override_id']): o for o in academics.day_classes(self.db, self.monday, now=now)}
        self.assertEqual((after[(s1, None)]['attendance_status'], after[(s1, None)]['attendance_note']), ('Absent', 'S1 note'))
        self.assertTrue(after[(s2, None)]['cancelled'])
        self.assertEqual((after[(None, ovr)]['attendance_status'], after[(None, ovr)]['attendance_note']), ('', 'Extra handout'))

    def test_latest_marked_occurrence_matches_manual_legacy_rows(self):
        now = dt.datetime.combine(self.monday, dt.time(12, 0))
        cid = academics.save_course(
            self.db, 'Legacy Systems', code='CS 601', target_attendance=75,
            start_day=self.monday.isoformat(), today=self.monday,
        )
        sid = academics.save_slot(self.db, cid, self.monday.weekday(), '09:00', '10:00', kind='Lecture')
        academics.save_slot(self.db, cid, self.monday.weekday(), '13:00', '14:00', kind='Lecture')
        # Insert manual/legacy rows with both slot_id and override_id NULL.
        academics.mark_attendance(
            self.db, cid, self.monday.isoformat(), '09:00', '10:00', kind='Lecture',
            status='Absent', note='Legacy mark', slot_id=None, override_id=None,
        )
        academics.mark_attendance(
            self.db, cid, self.monday.isoformat(), '13:00', '14:00', kind='Lecture',
            status='Present', note='Future row', slot_id=None, override_id=None,
        )
        watch = academics.workload_radar(self.db, now=now)['attendance_watch'][0]
        self.assertEqual(watch['target_kind'], 'marked')
        self.assertEqual(watch['target_occurrence']['slot_id'], sid)
        self.assertEqual(watch['target_occurrence']['start_time'], '09:00')
        self.assertEqual(watch['target_occurrence']['attendance_status'], 'Absent')

    def test_course_prep_tasks_and_next_class_overview(self):
        cid = academics.save_course(
            self.db, 'Algorithms', code='CS 201', room='LC 101',
            start_day=self.monday.isoformat(), today=self.monday,
        )
        academics.save_slot(self.db, cid, self.monday.weekday(), '11:00', '12:00', kind='Lecture', room='LC 101')
        aid = academics.save_assessment(
            self.db, cid, 'Quiz 1', kind='Quiz',
            due_day=(self.monday + dt.timedelta(days=2)).isoformat(), due_time='16:00',
        )
        prep_wid = academics.create_prep_task(self.db, aid)
        ordinary_wid = worklog.create(self.db, 'Extra notes', 'research', course_id=cid)
        self.assertNotEqual(prep_wid, ordinary_wid)

        prep_map = academics.course_prep_tasks(self.db)
        self.assertEqual(prep_map[cid]['id'], prep_wid)

        now = dt.datetime.combine(self.monday, dt.time(10, 0))
        overview = academics.next_class_overview(self.db, now=now, buffer_minutes=15)
        self.assertEqual(overview['next_class']['course_id'], cid)
        self.assertEqual(overview['next_class']['start_time'], '11:00')
        self.assertEqual(overview['leave_by'], dt.datetime.combine(self.monday, dt.time(10, 45)))
        self.assertEqual(overview['travel_minutes'], 15)
        self.assertEqual(overview['relevant_assessment']['id'], aid)
        self.assertEqual(overview['relevant_assessment']['work_id'], prep_wid)


if __name__ == '__main__':
    unittest.main()
