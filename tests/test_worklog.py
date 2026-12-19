import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import academics
import core
import goals
import worklog


class WorkLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = core.setup(self.root, self.root, self.root)
        self.addCleanup(self.db.close)

    def test_planned_and_offline_results_survive_without_a_timer(self):
        wid = worklog.create(self.db, 'Draft', 'research', 'plan', action='Open figures')
        offline = worklog.create(self.db, 'Draft', 'research', 'manual log')
        worklog.update(self.db, offline, outcome='Progress', result='Wrote two paragraphs')
        key = worklog.book(self.db, wid, 5000, False)
        worklog.decide(self.db, key, 'snoozed', 5600)
        again = core.setup(self.root, self.root, self.root)
        self.addCleanup(again.close)
        self.assertEqual(worklog.appointment(again, key)['planned'], 5000)
        self.assertEqual(worklog.appointment(again, key)['due'], 5600)
        self.assertEqual(worklog.get(again, wid)['outcome'], '')
        self.assertEqual(worklog.get(again, offline)['result'], 'Wrote two paragraphs')
        worklog.update(again, wid, outcome='Done')
        self.assertEqual(worklog.appointment(again, key)['decision'], 'closed')
        self.assertEqual(len(worklog.list_work(again)), 2)

    def test_convert_parked_thought_once_and_roll_back_on_insert_failure(self):
        pid = core.add_park_item(self.db, 'Read paper', source='browser')
        self.db.execute("""CREATE TRIGGER fail_task BEFORE INSERT ON work_items
                           BEGIN SELECT RAISE(ABORT, 'insertion failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            worklog.create(self.db, 'Read', 'research', parked_id=pid)
        self.assertEqual(core.list_park_items(self.db)[0]['id'], pid)
        self.db.execute('DROP TRIGGER fail_task')
        wid = worklog.create(self.db, 'Read', 'research', parked_id=pid)
        self.assertEqual(worklog.get(self.db, wid)['task'], 'Read')
        self.assertFalse(core.list_park_items(self.db))
        for invalid in (pid, True, pid + 1):
            with self.assertRaises(ValueError):
                worklog.create(self.db, 'Duplicate', 'research', parked_id=invalid)
        self.assertEqual(len(worklog.list_work(self.db)), 1)

    def test_resource_and_clock(self):
        self.assertEqual(worklog.resource_uri(str(self.root)), self.root.as_uri())
        self.assertEqual(worklog.resource_uri('https://arxiv.org/'), 'https://arxiv.org/')
        path = self.root / 'test.desktop'
        path.touch()
        for value in ('javascript:alert(1)', 'file:///tmp/foo', '/bin/sh', str(path), 'relative', 'https://'):
            with self.assertRaises(ValueError):
                worklog.resource_uri(value)
        now = dt.datetime(2026, 12, 12, 21, 15)
        self.assertEqual(dt.datetime.fromtimestamp(worklog.next_time('09:00', now)), dt.datetime(2026, 12, 13, 9))

    def test_tomorrow_keeps_one_action_visible_before_its_reminder_after_restart(self):
        now = dt.datetime(2030, 2, 1, 8, 15)
        tomorrow = now.date() + dt.timedelta(days=1)
        when = worklog.next_time('09:30', now, day=tomorrow)
        self.assertEqual(dt.datetime.fromtimestamp(when), dt.datetime(2030, 2, 2, 9, 30))
        wid = worklog.create(self.db, 'Draft', 'research', action='Check units', now=int(now.timestamp()))
        old = worklog.book(self.db, wid, int(now.timestamp()), True)
        worklog.decide(self.db, old, 'held')
        key = worklog.book(self.db, wid, when, False)
        again = core.setup(self.root, self.root, self.root)
        self.addCleanup(again.close)
        midnight = int(dt.datetime.combine(tomorrow, dt.time.min).timestamp())
        items = worklog.list_work(again, midnight, today=tomorrow.isoformat())
        self.assertEqual([(w['id'], w['action'], w['appointment']) for w in items], [(wid, 'Check units', key)])
        self.assertFalse(items[0]['automatic'])
        self.assertEqual(worklog.appointment(again, old)['decision'], 'replaced')
        self.assertFalse(worklog.next_up(again, now=midnight, ready_only=True))

    def test_summary_distinguishes_skip_unknown_and_reported_start(self):
        for name in ('A', 'B', 'C', 'D'):
            wid = worklog.create(self.db, name, 'research')
            key = worklog.book(self.db, wid, 5000, False)
            if name == 'A':
                worklog.update(self.db, wid, outcome='Done', first_work=5600)
            if name == 'B':
                worklog.decide(self.db, key, 'skipped')
            if name == 'C':
                worklog.update(self.db, wid, outcome="Didn't start")
            if name == 'D':
                worklog.update(self.db, wid, outcome='Progress')
        text = worklog.summary(self.db, 0)
        self.assertIn('1 of 4', text)
        self.assertIn('1 did not start', text)
        self.assertIn('1 unreported', text)
        self.assertIn('10 min', text)

    def test_export_and_clear(self):
        wid = worklog.create(self.db, 'Draft', 'research')
        worklog.book(self.db, wid, 5000, False)
        core.add_subtask(self.db, 'Draft', 'Write', work_id=wid)
        core.add_park_item(self.db, 'Save this')
        core.export_history(self.db, self.root / 'export')
        payload = json.loads((self.root / 'export').read_text())
        for key in ('events', 'work_items', 'appointments', 'steps', 'saved_thoughts'):
            self.assertTrue(payload[key])
        worklog.erase(self.db)
        for table in ('events', 'work_items', 'appointments', 'subtasks', 'parking_lot'):
            self.assertFalse(self.db.execute(f'SELECT * FROM {table}').fetchall())
        self.assertTrue(core.config(self.root)['schedule'])

    def test_rename_work_item_preserves_and_syncs_subtasks(self):
        wid = worklog.create(self.db, 'Old title', 'research')
        core.add_subtask(self.db, 'Old title', 'Step one', work_id=wid)
        worklog.update(self.db, wid, task='New title')
        steps = core.list_subtasks(self.db, task='New title', work_id=wid)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]['title'], 'Step one')
        self.assertEqual(steps[0]['task'], 'New title')
        # Calling with work_id still finds subtasks even if caller passes a different task label.
        self.assertEqual(len(core.list_subtasks(self.db, task='Stale title', work_id=wid)), 1)

    def test_next_up_ranking_deduplication_and_limit(self):
        # Completion dates are recorded in local calendar time.
        today = dt.date.today()
        now = dt.datetime.combine(today, dt.time(10))
        cid = academics.save_course(
            self.db,
            'Distributed Systems',
            code='CS 601',
            resource='https://example.com/cs601',
            today=today,
        )

        # Tier 1: Overdue assessment (no prep task yet) & due-tomorrow assessment (with prep task)
        aid_overdue = academics.save_assessment(
            self.db,
            cid,
            'Quiz 1',
            kind='Quiz',
            due_day=(today - dt.timedelta(days=1)).isoformat(),
            due_time='18:00',
        )
        aid_soon = academics.save_assessment(
            self.db,
            cid,
            'Midsem',
            kind='Midsem',
            due_day=(today + dt.timedelta(days=1)).isoformat(),
            due_time='09:00',
        )
        prep_wid = academics.create_prep_task(self.db, aid_soon, profile='closed')

        # Completed / out-of-window assessments should be excluded
        academics.save_assessment(
            self.db,
            cid,
            'Old Graded',
            due_day=(today - dt.timedelta(days=2)).isoformat(),
            score=90.0,
        )
        academics.save_assessment(
            self.db,
            cid,
            'Far Future',
            due_day=(today + dt.timedelta(days=20)).isoformat(),
        )

        # Tier 2: Scheduled today work item + task due in 5 days
        sched_wid = worklog.create(
            self.db, 'Scheduled sprint', 'research', source='plan', action='Open slides', now=int(now.timestamp())
        )
        worklog.book(self.db, sched_wid, int(dt.datetime.combine(today, dt.time(15, 0)).timestamp()), False)
        due_5d = int(dt.datetime.combine(today + dt.timedelta(days=5), dt.time(23, 59)).timestamp())
        due_5d_wid = worklog.create(
            self.db, 'Lab 3', 'research', source='course', course_id=cid, kind='lab', due_at=due_5d,
            now=int(now.timestamp()),
        )

        # Tier 3: Behind-pace goal + duplicate work item sharing goal_id
        gid = goals.save(self.db, 'CP practice', 'weekly', 'minutes', 45, action='Solve 1 problem', today=today)
        worklog.create(self.db, 'CP practice', 'research', source='goal reminder', goal_id=gid, now=int(now.timestamp()))
        # Archived and already-met goals should be skipped
        arch_gid = goals.save(self.db, 'Archived goal', 'daily', 'minutes', 20, today=today)
        goals.archive(self.db, arch_gid, True)
        met_gid = goals.save(self.db, 'Met goal', 'daily', 'results', 1, today=today)
        met_wid = worklog.create(self.db, 'Met goal', 'research', goal_id=met_gid, now=int(now.timestamp()))
        worklog.update(self.db, met_wid, outcome='Done')

        # Tier 4: Normal open work item & completed work item (excluded)
        normal_wid = worklog.create(self.db, 'Read paper', 'research', now=int(now.timestamp()))
        done_wid = worklog.create(self.db, 'Finished task', 'research', now=int(now.timestamp()))
        worklog.update(self.db, done_wid, outcome='Done')

        items = worklog.next_up(self.db, now=now, limit=10)
        expected_keys = {
            'title', 'subtitle', 'kind', 'work_id', 'goal_id',
            'assessment_id', 'course_id', 'profile', 'action', 'resource', 'urgency',
        }
        for item in items:
            self.assertEqual(set(item) - {'due_at', 'not_before'}, expected_keys)

        # Check deduplication:
        # - aid_soon has prep_wid, so only prep_wid appears (not a separate assessment candidate)
        self.assertEqual(sum(1 for i in items if i['assessment_id'] == aid_soon), 1)
        prep_item = next(i for i in items if i['assessment_id'] == aid_soon)
        self.assertEqual(prep_item['kind'], 'work')
        self.assertEqual(prep_item['work_id'], prep_wid)
        self.assertEqual(prep_item['profile'], 'closed')

        # - aid_overdue has no prep task, so appears as kind='assessment' with course resource
        overdue_item = next(i for i in items if i['assessment_id'] == aid_overdue)
        self.assertEqual(overdue_item['kind'], 'assessment')
        self.assertIsNone(overdue_item['work_id'])
        self.assertEqual(overdue_item['resource'], 'https://example.com/cs601')
        self.assertEqual(overdue_item['urgency'], 'high')

        # - gid appears once (not duplicated by its goal reminder work item)
        self.assertEqual(sum(1 for i in items if i['goal_id'] == gid), 1)
        goal_item = next(i for i in items if i['goal_id'] == gid)
        self.assertEqual(goal_item['kind'], 'goal')
        self.assertEqual(goal_item['subtitle'], '45 min left this week')

        # Excluded items are absent
        titles = [i['title'] for i in items]
        self.assertNotIn('Archived goal', titles)
        self.assertNotIn('Met goal', titles)
        self.assertNotIn('Finished task', titles)
        self.assertFalse(any('Old Graded' in t or 'Far Future' in t for t in titles))

        # Check strict priority ordering:
        # overdue assessment > due-soon prep work > scheduled today > 5d course work > behind-pace goal > normal work
        idx_overdue = items.index(overdue_item)
        idx_prep = items.index(prep_item)
        idx_sched = next(idx for idx, i in enumerate(items) if i['work_id'] == sched_wid)
        idx_5d = next(idx for idx, i in enumerate(items) if i['work_id'] == due_5d_wid)
        idx_goal = items.index(goal_item)
        idx_normal = next(idx for idx, i in enumerate(items) if i['work_id'] == normal_wid)
        self.assertLess(idx_overdue, idx_prep)
        self.assertLess(idx_prep, idx_sched)
        self.assertLess(idx_sched, idx_5d)
        self.assertLess(idx_5d, idx_goal)
        self.assertLess(idx_goal, idx_normal)
        self.assertEqual(items[idx_sched]['subtitle'], 'Scheduled 15:00')
        self.assertEqual(items[idx_sched]['urgency'], 'medium')
        self.assertEqual(items[idx_normal]['urgency'], 'normal')

        # Check limit enforcement
        self.assertEqual(len(worklog.next_up(self.db, now=now, limit=2)), 2)
        self.assertEqual(worklog.next_up(self.db, now=now, limit=0), [])

    def test_waiting_on_migration_update_list_and_next_up_exclusion(self):
        # Idempotent migration on existing database
        cols = {r[1] for r in self.db.execute('PRAGMA table_info(work_items)')}
        self.assertIn('waiting_on', cols)
        worklog.migrate(self.db)

        now = dt.datetime(2026, 12, 14, 10, 0)
        wid_open = worklog.create(self.db, 'Write draft', 'research', now=int(now.timestamp()))
        wid_wait = worklog.create(self.db, 'Submit report', 'research', now=int(now.timestamp()))
        wid_done_wait = worklog.create(self.db, 'Old blocked task', 'research', now=int(now.timestamp()))

        worklog.update(self.db, wid_wait, waiting_on='  Advisor feedback  ', outcome='Blocked')
        worklog.update(self.db, wid_done_wait, waiting_on='Something', outcome='Done')

        self.assertEqual(worklog.get(self.db, wid_wait)['waiting_on'], 'Advisor feedback')
        waiting = worklog.list_waiting(self.db)
        self.assertEqual([w['id'] for w in waiting], [wid_wait])

        # next_up excludes blocked items (and resume_candidate skips them too)
        up_ids = [i['work_id'] for i in worklog.next_up(self.db, now=now, limit=10)]
        self.assertIn(wid_open, up_ids)
        self.assertNotIn(wid_wait, up_ids)
        self.assertNotIn(wid_done_wait, up_ids)
        self.assertNotEqual(worklog.resume_candidate(self.db), wid_wait)

        # Unblocking restores the item to next_up and clears list_waiting
        worklog.update(self.db, wid_wait, waiting_on='', outcome='')
        self.assertEqual(worklog.list_waiting(self.db), [])
        up_ids_after = [i['work_id'] for i in worklog.next_up(self.db, now=now, limit=10)]
        self.assertIn(wid_wait, up_ids_after)

        # Assessment prep task with waiting_on does not surface as duplicate raw assessment
        cid = academics.save_course(self.db, 'OS', code='CS 344', today=now.date())
        aid = academics.save_assessment(
            self.db, cid, 'Quiz 2', due_day=now.date().isoformat(), due_time='23:59',
        )
        prep_wid = academics.create_prep_task(self.db, aid)
        worklog.update(self.db, prep_wid, waiting_on='TA clarification')
        up_after_prep_wait = worklog.next_up(self.db, now=now, limit=10)
        self.assertFalse(any(i.get('assessment_id') == aid for i in up_after_prep_wait))

        # True legacy schema without waiting_on migrates cleanly and preserves rows
        import sqlite3
        legacy = sqlite3.connect(':memory:')
        self.addCleanup(legacy.close)
        legacy.executescript("""
            CREATE TABLE work_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task TEXT NOT NULL,
                profile TEXT NOT NULL,
                created INTEGER NOT NULL,
                updated INTEGER NOT NULL,
                action TEXT NOT NULL DEFAULT '',
                resource TEXT NOT NULL DEFAULT '',
                outcome TEXT NOT NULL DEFAULT '',
                result TEXT NOT NULL DEFAULT '',
                first_work INTEGER,
                source TEXT NOT NULL
            );
            CREATE TABLE sessions (start INTEGER PRIMARY KEY, finish INTEGER, task TEXT, profile TEXT,
                planned_minutes INTEGER DEFAULT 0, status TEXT DEFAULT '', outcome TEXT DEFAULT '',
                note TEXT DEFAULT '', fatigue INTEGER);
            CREATE TABLE timer_breaks (session INTEGER PRIMARY KEY, paused INTEGER, resumed INTEGER);
            CREATE TABLE subtasks (id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL,
                title TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE goals (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);
            CREATE TABLE slots (key TEXT PRIMARY KEY);
            INSERT INTO work_items (task, profile, created, updated, source)
            VALUES ('Legacy task', 'research', 100, 100, 'manual');
        """)
        worklog.migrate(legacy)
        legacy_row = worklog.get(legacy, 1)
        self.assertEqual(legacy_row['task'], 'Legacy task')
        self.assertEqual(legacy_row['waiting_on'], '')

    def test_smaller_step_heuristics(self):
        cp_step = worklog.smaller_step('starting the cp before 2pm')
        self.assertNotIn('draft', cp_step.lower())
        self.assertEqual(cp_step, 'Open the editor and write the first small function or test')
        self.assertEqual(
            worklog.smaller_step('Read lecture slides for CS601'),
            'Read the first section and note one key takeaway',
        )
        self.assertEqual(
            worklog.smaller_step('Solve assignment 2 proof'),
            'Write down the given facts for one problem',
        )
        self.assertEqual(
            worklog.smaller_step('Train baseline model and plot loss'),
            'Open the latest run and check one output',
        )
        self.assertEqual(
            worklog.smaller_step('Organize desk files'),
            'Spend 5 minutes on the smallest first piece',
        )

    def test_legacy_single_draft_upgrade_respects_caller_transaction(self):
        schema = self.db.execute("SELECT sql FROM sqlite_master WHERE name='focus_draft'").fetchone()[0]
        self.db.execute('DROP TABLE focus_draft')
        self.db.execute(schema.replace('id INTEGER PRIMARY KEY', 'id INTEGER PRIMARY KEY CHECK(id=1)', 1))
        self.db.execute("INSERT INTO focus_draft VALUES (1, 100, NULL, 'Draft 1', 'Step 1', 25, 'research', NULL, '', '')")
        self.db.commit()
        self.db.execute('BEGIN')
        worklog.migrate(self.db)
        self.assertTrue(self.db.in_transaction)
        self.db.execute("INSERT INTO focus_draft VALUES (NULL, 200, NULL, 'Draft 2', '', 15, 'closed', NULL, '', '')")
        self.assertEqual(self.db.execute('SELECT id, title FROM focus_draft ORDER BY id').fetchall(), [(1, 'Draft 1'), (2, 'Draft 2')])
        self.db.rollback()
        self.assertIn('CHECK(id=1)', self.db.execute("SELECT sql FROM sqlite_master WHERE name='focus_draft'").fetchone()[0])
        self.assertEqual(self.db.execute('SELECT id, title FROM focus_draft').fetchall(), [(1, 'Draft 1')])

    def test_next_up_shortfall_tie_break_keeps_buckets_order_and_low_sql(self):
        import planning

        fri = dt.date(2024, 4, 5)
        now = dt.datetime.combine(fri, dt.time(15, 20))
        now_ts = int(now.timestamp())
        due_1545 = int(dt.datetime.combine(fri, dt.time(15, 45)).timestamp())
        due_1600 = int(dt.datetime.combine(fri, dt.time(16, 0)).timestamp())
        due_4d = int(dt.datetime.combine(fri + dt.timedelta(days=4), dt.time(16, 0)).timestamp())

        # Without ties, next_up avoids calendar/planning SQL queries.
        worklog.create(self.db, 'Earlier', 'research', due_at=due_1545, estimate_minutes=10, now=now_ts)
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            worklog.next_up(self.db, now=now, ready_only=True)
        finally:
            self.db.set_trace_callback(None)
        self.assertFalse(any(t in q for q in queries for t in ('class_slots', 'day_blocks', 'focus_pauses')))

        # Tied deadline 16:00: Zebra (90m remaining -> 60m short) beats Alpha (30m remaining -> 0m short).
        alpha = worklog.create(self.db, 'Alpha', 'research', due_at=due_1600, estimate_minutes=90, now=now_ts)
        self.db.execute(
            'INSERT INTO sessions(start, finish, task, profile, work_id, status) VALUES (?,?,?,?,?,?)',
            (now_ts - 3600, now_ts, 'Alpha', 'research', alpha, 'completed'),
        )
        zebra = worklog.create(self.db, 'Zebra', 'research', due_at=due_1600, estimate_minutes=90, now=now_ts)
        # Explicit reminder today stays ahead of a later medium-urgency task even with large estimate.
        sched = worklog.create(self.db, 'Scheduled', 'research', source='plan', now=now_ts)
        worklog.book(self.db, sched, due_1545, False)
        worklog.create(self.db, 'Far big', 'research', due_at=due_4d, estimate_minutes=900, now=now_ts)

        ranked = worklog.next_up(self.db, now=now, limit=None, ready_only=True, break_minutes=0)
        self.assertEqual([i['title'] for i in ranked], ['Earlier', 'Zebra', 'Alpha', 'Far big'])
        all_ranked = worklog.next_up(self.db, now=now, limit=None, break_minutes=0)
        self.assertEqual([i['title'] for i in all_ranked], ['Earlier', 'Zebra', 'Alpha', 'Scheduled', 'Far big'])

        plan = planning.build_plan(self.db, now=now, break_minutes=0)
        self.assertEqual([b['item']['title'] for b in plan['blocks'][:2]], ['Earlier', 'Zebra'])
        self.assertEqual([sf['work_id'] for sf in plan['shortfalls'][:2]], [zebra, alpha])

        worklog.set_next_up_order(self.db, [('work', alpha), ('work', zebra)])
        manual = worklog.next_up(self.db, now=now, limit=2, ready_only=True, break_minutes=0)
        self.assertEqual([i['work_id'] for i in manual], [alpha, zebra])
        auto = worklog.next_up(self.db, now=now, limit=3, ready_only=True, respect_order=False, break_minutes=0)
        self.assertEqual([i['title'] for i in auto], ['Earlier', 'Zebra', 'Alpha'])

    def test_due_commitment_priority_and_exclusions(self):
        now = dt.datetime(2026, 12, 19, 10, 0)
        now_ts = int(now.timestamp())
        # Future reminder is excluded until due.
        future = worklog.create(self.db, 'Future', 'research', now=now_ts)
        worklog.book(self.db, future, now_ts + 1800, False)
        self.assertIsNone(worklog.due_commitment(self.db, now))

        # Earliest due pending reminder wins over later due reminders.
        late = worklog.create(self.db, 'Late due', 'research', now=now_ts)
        worklog.book(self.db, late, now_ts - 60, False)
        early = worklog.create(self.db, 'Early due', 'research', now=now_ts)
        worklog.book(self.db, early, now_ts - 600, False)
        self.assertEqual(worklog.due_commitment(self.db, now)['id'], early)

        # Waiting, archived, done, and archived-course tasks are excluded.
        worklog.update(self.db, early, waiting_on='TA')
        self.assertEqual(worklog.due_commitment(self.db, now)['id'], late)
        cid = academics.save_course(self.db, 'Old Course', code='OC 101', today=now.date())
        course_task = worklog.create(self.db, 'Course due', 'research', course_id=cid, now=now_ts)
        worklog.book(self.db, course_task, now_ts - 900, False)
        self.assertEqual(worklog.due_commitment(self.db, now)['id'], course_task)
        academics.archive_course(self.db, cid, True)
        self.assertEqual(worklog.due_commitment(self.db, now)['id'], late)
        worklog.update(self.db, late, archived=True)
        self.assertIsNone(worklog.due_commitment(self.db, now))

    def test_erase_counts_snapshot_scope_and_atomic_revalidation(self):
        import sqlite3
        import agenda
        import planner

        # Empty DB reports explicit zeroes with zero writes.
        before_changes = self.db.total_changes
        before_version = self.db.execute('PRAGMA data_version').fetchone()[0]
        empty = worklog.erase_counts(self.db)
        self.assertEqual(empty, {
            'open_tasks': 0,
            'all_tasks': 0,
            'sessions': 0,
            'goals': 0,
            'assessments': 0,
            'day_blocks': 0,
            'planner_clients': 0,
        })
        self.assertEqual(self.db.total_changes, before_changes)
        self.assertEqual(self.db.execute('PRAGMA data_version').fetchone()[0], before_version)

        # Populate representative data across erased, reset, and retained tables.
        today = dt.date(2026, 12, 19)
        now_ts = int(dt.datetime.combine(today, dt.time(10, 0)).timestamp())
        cid = academics.save_course(self.db, 'Systems', code='CS 301', today=today)
        academics.save_slot(self.db, cid, 0, '09:00', '10:00')
        tids = academics.add_topics_bulk(self.db, cid, 'Concurrency')
        academics.cycle_topic_status(self.db, tids[0])
        gid = goals.save(self.db, 'Weekly study', 'weekly', 'minutes', 120, today=today)
        academics.ensure_course_goal(self.db, cid, weekly_minutes=120, today=today)
        academics.save_assessment(self.db, cid, 'Midterm', due_day='2026-12-28')

        open_wid = worklog.create(self.db, 'Open task', 'research', goal_id=gid, now=now_ts)
        done_wid = worklog.create(self.db, 'Done task', 'research', now=now_ts)
        worklog.update(self.db, done_wid, outcome='Done')
        trashed_wid = worklog.create(self.db, 'Trashed task', 'research', now=now_ts)
        worklog.trash_task(self.db, trashed_wid)
        with self.db:
            self.db.execute(
                'INSERT INTO sessions(start, finish, task, profile, status, work_id) VALUES (?,?,?,?,?,?)',
                (now_ts - 1800, now_ts - 600, 'Open task', 'research', 'completed', open_wid),
            )
        agenda.save_block(self.db, today, 'Deep block', '14:00', 45, 'focus')
        _site, token = planner.pair(self.db, 'https://planner.example')

        counts = worklog.erase_counts(self.db)
        self.assertEqual(counts, {
            'open_tasks': 1,
            'all_tasks': 3,
            'sessions': 1,
            'goals': 2,
            'assessments': 1,
            'day_blocks': 1,
            'planner_clients': 1,
        })
        self.assertNotIn(token, str(counts))
        self.assertNotIn('key_hash', str(counts))

        # Same-connection non-count edit invalidates snapshot.
        snap = worklog.erase_snapshot(self.db)
        worklog.update(self.db, open_wid, task='Renamed open task')
        with self.assertRaises(worklog.EraseChanged) as ctx:
            worklog.erase(self.db, expected_snapshot=snap)
        self.assertEqual(ctx.exception.snapshot[2], counts)
        self.assertEqual(worklog.get(self.db, open_wid)['task'], 'Renamed open task')

        # External-connection non-count edit invalidates snapshot via data_version.
        snap = worklog.erase_snapshot(self.db)
        ext = sqlite3.connect(self.root / 'history.sqlite', timeout=0)
        try:
            ext.execute('UPDATE work_items SET task=? WHERE id=?', ('External rename', open_wid))
            ext.commit()
            with self.assertRaises(worklog.EraseChanged) as ctx:
                worklog.erase(self.db, expected_snapshot=snap)
            self.assertEqual(ctx.exception.snapshot[2], counts)
            self.assertEqual(worklog.get(self.db, open_wid)['task'], 'External rename')

            # validate() runs while the BEGIN IMMEDIATE write lock is held.
            snap = worklog.erase_snapshot(self.db)
            def check_locked():
                with self.assertRaises(sqlite3.OperationalError):
                    ext.execute('BEGIN IMMEDIATE')
                raise RuntimeError('blocked by validate')
            with self.assertRaises(RuntimeError):
                worklog.erase(self.db, expected_snapshot=snap, validate=check_locked)
            self.assertIsNotNone(worklog.get(self.db, open_wid))
        finally:
            ext.close()

        # Pre-commit failure rolls back completely without EraseCompactError.
        snap = worklog.erase_snapshot(self.db)
        with self.db:
            self.db.execute(
                "CREATE TRIGGER fail_erase BEFORE DELETE ON work_items "
                "BEGIN SELECT RAISE(ABORT, 'boom'); END"
            )
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                worklog.erase(self.db, expected_snapshot=snap)
            self.assertEqual(self.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 3)
            self.assertEqual(self.db.execute('SELECT count(*) FROM planner_clients').fetchone()[0], 1)
        finally:
            with self.db:
                self.db.execute('DROP TRIGGER fail_erase')

        # Post-commit VACUUM failure raises EraseCompactError while deletion is committed.
        snap = worklog.erase_snapshot(self.db)
        real_db = self.db

        class VacuumFailProxy:
            @property
            def in_transaction(self):
                return real_db.in_transaction

            @property
            def total_changes(self):
                return real_db.total_changes

            def execute(self, sql, *args):
                if sql.strip().upper() == 'VACUUM':
                    raise sqlite3.OperationalError('disk full')
                return real_db.execute(sql, *args)

            def commit(self):
                return real_db.commit()

            def rollback(self):
                return real_db.rollback()

        with self.assertRaises(worklog.EraseCompactError):
            worklog.erase(VacuumFailProxy(), expected_snapshot=snap)

        # Authoritative scope check: all erased tables empty, linked state reset, retained state intact.
        for table in (*worklog.ERASE_TABLES, *worklog.ERASE_OPTIONAL_TABLES):
            self.assertEqual(self.db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0, table)
        course = academics.get_course(self.db, cid)
        self.assertIsNotNone(course)
        self.assertIsNone(course['goal_id'])
        self.assertEqual(len(academics.list_slots(self.db, cid)), 1)
        topic = academics.list_topics(self.db, cid)[0]
        self.assertEqual((topic['status'], topic['notes']), ('not_started', ''))
        self.assertTrue(core.config(self.root)['schedule'])
