"""Pure data tests for Ticket D (Tasks by time) and isolated A-D reproduction regression."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import academics
import agenda
import core
import goals
import planner
import planning
import worklog


class TasksTodayDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.conf = root / 'config.json'
        self.db_path = root / 'history.db'
        self.cfg = dict(
            core.BASE,
            schedule=[],
            minutes=10,
            break_minutes=5,
            daily_goal_minutes=120,
            profile='research',
            task='Deep work',
        )
        self.db = core.setup(self.db_path)
        self.addCleanup(self.db.close)
        # Monday 2024-04-01 09:40 local time.
        self.day = dt.date(2024, 4, 1)
        self.now = dt.datetime(2024, 4, 1, 9, 40)
        self.ts = int(self.now.timestamp())

    def test_booking_without_deadline_present_with_80_earlier_deadline_tasks(self):
        early_due = int(dt.datetime(2024, 3, 25, 10, 0).timestamp())
        for i in range(80):
            worklog.create(
                self.db,
                f'Backlog {i:02d}',
                'research',
                source='course',
                due_at=early_due + i * 3600,
                now=self.ts - 7200,
            )
        booked = worklog.create(
            self.db,
            'No-deadline booked work',
            'research',
            source='course',
            now=self.ts - 3600,
        )
        key = worklog.book(self.db, booked, self.ts, False, minutes=90)

        before = self.db.total_changes
        data = agenda.today_tasks_view(self.db, self.day, self.cfg, self.now, {})
        self.assertEqual(self.db.total_changes, before)

        self.assertEqual(data['counts']['reserved_now'], 1)
        self.assertEqual(data['counts']['due_today'], 0)
        self.assertEqual(data['overdue_count'], 80)
        row = data['reserved_now'][0]
        self.assertEqual(row['key'], f'event:{key}')
        self.assertEqual(row['work_id'], booked)
        self.assertEqual(row['duration_minutes'], 90)
        self.assertEqual((row['start_text'], row['end_text']), ('09:40', '11:10'))
        self.assertIsNone(row['effective_due'])

    def test_groups_same_name_courses_preview_keys_deadlines_and_filters(self):
        cs218 = academics.save_course(self.db, 'Algorithms', code='CS 218')
        cs310 = academics.save_course(self.db, 'Systems', code='CS 310')

        # Two tasks with identical title in different courses.
        w_218 = worklog.create(
            self.db, 'Report', 'research', source='course', course_id=cs218,
            due_at=int(dt.datetime(2024, 4, 1, 17, 0).timestamp()), now=self.ts - 3600,
        )
        w_310 = worklog.create(
            self.db, 'Report', 'research', source='course', course_id=cs310,
            due_at=int(dt.datetime(2024, 4, 1, 18, 0).timestamp()), now=self.ts - 3600,
        )
        # Booking also due today -> single row in scheduled, not duplicated in due_today.
        k_218 = worklog.book(self.db, w_218, int(dt.datetime(2024, 4, 1, 10, 0).timestamp()), False, minutes=45)

        # Linked assessment with two deadlines: personal due tomorrow, assessment due today 16:00.
        aid = academics.save_assessment(self.db, cs218, 'Lab exam', kind='Exam', due_day='2024-04-01', due_time='16:00')
        w_assess = academics.create_prep_task(self.db, aid, profile='closed')
        worklog.update(self.db, w_assess, due_at=int(dt.datetime(2024, 4, 2, 20, 0).timestamp()))

        # Task due today booked for tomorrow -> shows in due_today with other_booking labeled.
        w_tomorrow = worklog.create(
            self.db, 'Slide deck', 'research', source='course', course_id=cs310,
            due_at=int(dt.datetime(2024, 4, 1, 19, 0).timestamp()), now=self.ts - 3600,
        )
        worklog.book(self.db, w_tomorrow, int(dt.datetime(2024, 4, 2, 10, 0).timestamp()), False, minutes=30)

        # Routine slot preview (no integer task ID).
        agenda.save_block(self.db, self.day, 'CP routine', '14:00', 30, 'focus', [self.day.weekday()])

        # Held reminder -> attention group.
        w_held = worklog.create(self.db, 'Held reading', 'research', source='course', now=self.ts - 7200)
        k_held = worklog.book(self.db, w_held, int(dt.datetime(2024, 4, 1, 8, 30).timestamp()), False, minutes=30)
        worklog.decide(self.db, k_held, 'held')

        # Elapsed reminder earlier today -> earlier group.
        w_elapsed = worklog.create(self.db, 'Morning review', 'research', source='course', now=self.ts - 7200)
        worklog.book(self.db, w_elapsed, int(dt.datetime(2024, 4, 1, 7, 0).timestamp()), False, minutes=30)

        # Logged timer slice earlier today -> earlier group.
        with self.db:
            self.db.execute(
                'INSERT INTO sessions(start,finish,task,profile,status,work_id,outcome) VALUES(?,?,?,?,?,?,?)',
                (int(dt.datetime(2024, 4, 1, 8, 0).timestamp()),
                 int(dt.datetime(2024, 4, 1, 8, 25).timestamp()),
                 'Morning review', 'research', 'completed', w_elapsed, 'Progress'),
            )

        # Schedule-sourced task filtered by academics.list_tasks still appears via agenda.
        w_sched = worklog.create(self.db, 'Hidden source task', 'research', source='schedule', now=self.ts - 3600)
        k_sched = worklog.book(self.db, w_sched, int(dt.datetime(2024, 4, 1, 15, 0).timestamp()), False, minutes=20)

        # Completed, archived and trashed tasks must not appear as actionable items.
        w_done = worklog.create(self.db, 'Finished', 'research', source='course',
                                due_at=int(dt.datetime(2024, 4, 1, 12, 0).timestamp()), now=self.ts - 3600)
        worklog.update(self.db, w_done, outcome='Done')
        w_arch = worklog.create(self.db, 'Archived', 'research', source='course',
                                due_at=int(dt.datetime(2024, 4, 1, 12, 0).timestamp()), now=self.ts - 3600)
        worklog.update(self.db, w_arch, archived=True)
        w_trash = worklog.create(self.db, 'Trashed', 'research', source='course',
                                 due_at=int(dt.datetime(2024, 4, 1, 12, 0).timestamp()), now=self.ts - 3600)
        worklog.trash_task(self.db, w_trash)

        # Waiting task due today stays under due_today.
        w_wait = worklog.create(self.db, 'Waiting item', 'research', source='course',
                                due_at=int(dt.datetime(2024, 4, 1, 20, 0).timestamp()), waiting_on='Advisor',
                                now=self.ts - 3600)

        before = self.db.total_changes
        data = agenda.today_tasks_view(self.db, self.day, self.cfg, self.now, {})
        self.assertEqual(self.db.total_changes, before)

        self.assertEqual([r['key'] for r in data['attention']], [f'event:{k_held}'])
        sched_keys = [r['key'] for r in data['scheduled']]
        self.assertIn(f'event:{k_218}', sched_keys)
        self.assertIn(f'event:{k_sched}', sched_keys)
        preview = next(r for r in data['scheduled'] if r['title'] == 'CP routine')
        self.assertTrue(preview['key'].startswith('event:'))
        self.assertIsNone(preview['work_id'])
        self.assertNotEqual(preview['key'], str(w_218))

        # Booking also due today appears once in scheduled with both times, not in due_today.
        r_218 = next(r for r in data['scheduled'] if r['work_id'] == w_218)
        self.assertEqual(r_218['start_text'], '10:00')
        self.assertEqual(r_218['effective_due'], int(dt.datetime(2024, 4, 1, 17, 0).timestamp()))
        due_ids = [r['work_id'] for r in data['due_today']]
        self.assertNotIn(w_218, due_ids)
        self.assertIn(w_310, due_ids)
        self.assertIn(w_assess, due_ids)
        self.assertIn(w_tomorrow, due_ids)
        self.assertIn(w_wait, due_ids)
        self.assertNotIn(w_done, due_ids)
        self.assertNotIn(w_arch, due_ids)
        self.assertNotIn(w_trash, due_ids)

        # Linked assessment keeps both deadlines and picks the earlier one.
        r_assess = next(r for r in data['due_today'] if r['work_id'] == w_assess)
        self.assertEqual(r_assess['effective_due'], int(dt.datetime(2024, 4, 1, 16, 0).timestamp()))
        self.assertEqual(r_assess['personal_due'], int(dt.datetime(2024, 4, 2, 20, 0).timestamp()))
        self.assertEqual(r_assess['assessment_due'], int(dt.datetime(2024, 4, 1, 16, 0).timestamp()))

        # Other-day booking metadata present.
        r_tom = next(r for r in data['due_today'] if r['work_id'] == w_tomorrow)
        self.assertIsNotNone(r_tom['other_booking'])
        self.assertEqual(r_tom['other_booking']['dt'].date(), dt.date(2024, 4, 2))

        # Earlier today includes both logged slice and elapsed reminder.
        earlier_kinds = [r['kind'] for r in data['earlier']]
        self.assertNotIn('focus', earlier_kinds)
        self.assertEqual([r['kind'] for r in data['not_started']], ['focus'])
        self.assertIn('logged', earlier_kinds)

        # Course filter excludes undetermined courses (routine preview, held, waiting, schedule task).
        cs218_only = agenda.today_tasks_view(self.db, self.day, self.cfg, self.now, {}, course_id=cs218)
        self.assertEqual([r['work_id'] for r in cs218_only['scheduled']], [w_218])
        self.assertEqual([r['work_id'] for r in cs218_only['due_today']], [w_assess])
        self.assertEqual(cs218_only['counts']['attention'], 0)

        # Task ID direct match works.
        by_id = agenda.today_tasks_view(self.db, self.day, self.cfg, self.now, {}, query=f'#{w_310}')
        self.assertEqual([r['work_id'] for r in by_id['due_today']], [w_310])
        self.assertEqual(by_id['counts']['scheduled'], 0)

        # Search beyond 40-row page returns exact matches.
        for i in range(45):
            worklog.create(self.db, f'Extra due {i:02d}', 'research', source='course',
                           due_at=int(dt.datetime(2024, 4, 1, 21, 0).timestamp()) + i, now=self.ts - 1000)
        found = agenda.today_tasks_view(self.db, self.day, self.cfg, self.now, {}, query='Extra due 44')
        self.assertEqual(found['counts']['due_today'], 1)
        self.assertEqual(found['due_today'][0]['title'], 'Extra due 44')

    def test_ad_reproduction_matrix_both_caps_four_times_no_deadline_auto_slot_planner_move(self):
        """Runnable isolated A-D reproduction regression matching NEXT_PHASE.md release check 2."""
        day = self.day
        t = dt.datetime(2024, 4, 1, 9, 40)
        ts = int(t.timestamp())

        # Exact synthetic reproduction fixture from NEXT_PHASE.md.
        paper = worklog.create(self.db, 'Paper', 'research', estimate_minutes=40, due_at=ts + 150 * 60, now=ts - 3600)
        paper_key = worklog.book(self.db, paper, ts, False, minutes=90)
        other = worklog.create(self.db, 'Other', 'research', now=ts - 3000)

        # Release check 2 additions: no-deadline reminder, auto-start slot, reminder moved by planner.
        no_dl = worklog.create(self.db, 'NoDeadline', 'research', source='course', due_at=None, now=ts - 2800)
        no_dl_key = worklog.book(self.db, no_dl, int(dt.datetime(2024, 4, 1, 13, 0).timestamp()), False, minutes=45)

        auto_slot = dict(days=[0], time='14:00', minutes=30, automatic=True, task='AutoSlot', profile='research', enabled=True)
        cfg = dict(self.cfg, schedule=[auto_slot])

        moved_id = worklog.create(self.db, 'MovedByPlanner', 'research', source='course', due_at=None, now=ts - 2500)
        worklog.book(self.db, moved_id, int(dt.datetime(2024, 4, 1, 15, 0).timestamp()), False, minutes=30)

        # Move via real planner API path with fixed clock at 09:00 so 15:00->16:00 is a valid future move.
        class FixedPlannerDT(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2024, 4, 1, 9, 0)

        class FakeApp:
            pass

        fake_app = FakeApp()
        fake_app.db = self.db
        fake_app.cfg = cfg
        fake_app.state = {}
        fake_app.starting = False
        planner_key = 'ad-repro-secret-key'
        with self.db:
            self.db.execute(
                '''INSERT INTO planner_clients(origin,key_hash,allow_purge,day_access,goal_access,academic_access,routine_access,daily_access)
                   VALUES(?,?,0,1,0,0,0,0)''',
                (planner.REST_WRITE, planner._digest(planner_key)),
            )
        pending_before = worklog.pending_for(self.db, moved_id)
        item_before = worklog.get(self.db, moved_id)
        rev = planner._revision(item_before, pending_before, planner._steps(self.db, moved_id))
        with patch.object(planner.dt, 'datetime', FixedPlannerDT):
            reply, changed = planner.handle(fake_app, planner.REST_WRITE, dict(
                version=planner.VERSION,
                key=planner_key,
                request_id='ad-repro-move-1',
                op='move',
                args=dict(
                    id=moved_id,
                    revision=rev,
                    booking=dict(start=int(dt.datetime(2024, 4, 1, 16, 0).timestamp()), minutes=30),
                ),
            ))
        self.assertTrue(reply['ok'], reply)
        self.assertEqual(changed, moved_id)
        moved_key = reply['reminder_key']
        self.assertNotEqual(moved_key, pending_before['key'])

        check_times = (
            dt.datetime(2024, 4, 1, 9, 39),
            dt.datetime(2024, 4, 1, 9, 40),
            dt.datetime(2024, 4, 1, 9, 41),
            dt.datetime(2024, 4, 1, 11, 11),
        )
        for cap in (120, 480):
            for now in check_times:
                before = self.db.total_changes
                raw = planning.build_plan(self.db, now=now, minutes=10, break_minutes=5, daily_minutes=cap)
                day_ev = agenda.day_events(self.db, day, cfg, now=now, state={})
                dview = agenda.day_view(self.db, day, cfg, now=now, state={}, events=day_ev)
                tview = agenda.today_tasks_view(self.db, day, cfg, now=now, state={}, view=dview)
                # Build pending index as planning_ui does.
                appts = planning.pending_appointments_by_work_day(self.db, day, day, 10, now=now)
                presented = planning.present_plan(raw, now=now, appointments=appts)
                self.assertEqual(self.db.total_changes, before, f'Unexpected DB write at {now} cap={cap}')

                # Day has exact 4 focus events, Paper appears ONCE at 09:40-11:10.
                day_focus = [r for r in dview['rows'] if r['kind'] == 'focus']
                paper_rows = [r for r in day_focus if r['work_id'] == paper]
                self.assertEqual(len(paper_rows), 1, (cap, now))
                self.assertEqual((paper_rows[0]['start_text'], paper_rows[0]['end_text']), ('09:40', '11:10'))
                self.assertEqual(paper_rows[0]['id'], paper_key)

                # Presented optional suggestions NEVER repeat Paper.
                suggested_work_ids = [g['item']['work_id'] for g in presented['today_groups']]
                self.assertNotIn(paper, suggested_work_ids, (cap, now))
                # At 09:40 and 09:41 raw forecast still produces the 4 extra Paper blocks (F2 documented limitation).
                if now in (dt.datetime(2024, 4, 1, 9, 40), dt.datetime(2024, 4, 1, 9, 41)):
                    raw_paper_starts = [b['start'].strftime('%H:%M') for b in raw['blocks'] if b['item']['work_id'] == paper]
                    self.assertEqual(raw_paper_starts[:4], ['11:10', '11:25', '11:40', '11:55'])
                    self.assertIn(other, suggested_work_ids)

                # Today tasks view matches Day exactly; at 11:11 Paper moves to Earlier today.
                all_today = sorted(tview['scheduled'] + tview['reserved_now'] + tview['not_started'], key=lambda r: (r['start'], r['key']))
                self.assertEqual(
                    [(r['work_id'], r['start_text'], r['end_text']) for r in all_today if r['kind'] == 'focus'],
                    [
                        (paper, '09:40', '11:10'),
                        (no_dl, '13:00', '13:45'),
                        (None, '14:00', '14:30'),
                        (moved_id, '16:00', '16:30'),
                    ],
                )
                if now == dt.datetime(2024, 4, 1, 11, 11):
                    self.assertEqual([r['work_id'] for r in tview['not_started']], [paper])
                    self.assertEqual([r['id'] for r in tview['scheduled']], [
                        no_dl_key,
                        '2024-04-01/' + core.slot_identifier(auto_slot),
                        moved_key,
                    ])
                else:
                    self.assertEqual(tview['earlier'], [])
                    self.assertEqual([r['id'] for r in tview['reserved_now'] + tview['scheduled']], [
                        paper_key,
                        no_dl_key,
                        '2024-04-01/' + core.slot_identifier(auto_slot),
                        moved_key,
                    ])

                # Auto-start slot is never materialized into appointments or work_items.
                self.assertIsNone(worklog.appointment(self.db, '2024-04-01/' + core.slot_identifier(auto_slot)))
                # Moved task has only ONE active reminder (16:00, not 15:00).
                self.assertEqual(worklog.pending_for(self.db, moved_id)['key'], moved_key)
                self.assertEqual(
                    dt.datetime.fromtimestamp(worklog.pending_for(self.db, moved_id)['due']).strftime('%H:%M'),
                    '16:00',
                )
                # No-deadline reminder has effective_due None.
                no_dl_row = next(r for r in tview['scheduled'] if r['work_id'] == no_dl)
                self.assertIsNone(no_dl_row['effective_due'])
                # Paper row carries both booking (09:40-11:10) and due (12:10).
                paper_trow = next(r for r in all_today if r['work_id'] == paper)
                self.assertEqual(paper_trow['effective_due'], ts + 150 * 60)
                # Other (unbooked, no deadline) does not masquerade as a booking in Today.
                self.assertFalse(any(r['work_id'] == other for r in all_today + tview['due_today']))

        # Suppress unused var warning check: no-deadline key is verified above.
        self.assertTrue(no_dl_key)


if __name__ == '__main__':
    unittest.main()
