import datetime as dt
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import academics
import core
import desk
import study
import worklog


class FakeGuard:
    def __init__(self, end=0, domains=None, error=None):
        self.end = end
        self.domains = list(domains or [])
        self.error = error
        self.calls = []
        self.now_fn = time.time

    def __call__(self, op='status', minutes=None):
        self.calls.append((op, minutes))
        if self.error is not None:
            raise self.error
        if op == 'start':
            self.end = int(self.now_fn()) + minutes * 60
            if not self.domains:
                self.domains = ['youtube.com']
        elif op == 'resume':
            self.end = int(self.now_fn()) + minutes
            if not self.domains:
                self.domains = ['youtube.com']
        elif op == 'extend':
            self.end += minutes * 60
        elif op == 'stop':
            self.end = 0
            self.domains = []
        return {'end': self.end, 'domains': list(self.domains) if self.end else []}


class FakeClock:
    def __init__(self, start=1700000000):
        self.now = start

    def __call__(self):
        return float(self.now)

    def advance(self, seconds):
        self.now += seconds
        return self.now


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        desk._ensure_gui()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.conf = self.root / 'conf'
        self.data = self.root / 'data'
        self.run = self.root / 'run'
        self._apps = []

    def tearDown(self):
        for app in reversed(self._apps):
            self._close_app(app)

    def _close_app(self, app):
        for handle in (getattr(app, 'cmd', None), getattr(app, 'lock', None), getattr(app, 'db', None)):
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass

    def _new_app(self, guard_fn):
        app = desk.App(
            conf_dir=self.conf,
            data_dir=self.data,
            run_dir=self.run,
            guard_fn=guard_fn,
            enable_tray=False,
            enable_desktop=False,
            enable_timer=False,
        )
        self._apps.append(app)
        return app

    def _restart_app(self, old_app, guard_fn):
        self._close_app(old_app)
        if old_app in self._apps:
            self._apps.remove(old_app)
        return self._new_app(guard_fn)

    def test_recover_pause_without_snapshot_or_lease(self):
        clock = FakeClock()
        guard = FakeGuard()
        guard.now_fn = clock
        with patch('desk.time.time', side_effect=clock):
            app = self._new_app(guard)
            app.start(overrides={'minutes': 10}, sync=True)
            clock.advance(31)
            app.pause_focus()
            (self.data / 'session.json').unlink()
            clock.advance(800)
            guard.calls.clear()
            app = self._restart_app(app, guard)
            self.assertEqual(guard.calls, [('status', None)])
            self.assertEqual(app.state['phase'], 'paused')
            self.assertEqual(app.remaining_seconds(), 569)
            self.assertEqual(core.recent_sessions(app.db)[0]['duration_sec'], 31)

    def test_preserve_valid_matching_live_guard_session_on_restart(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard(domains=['youtube.com'])
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            app1 = self._new_app(guard)
            app1.start(overrides={'task': 'Solve PDE', 'action': 'Check boundary', 'minutes': 25}, sync=True)
            wid = app1.state['work_id']
            clock.advance(300)
            guard.calls.clear()

            with patch.object(desk, 'overlay') as popup:
                app2 = self._restart_app(app1, guard)
                popup.assert_not_called()

        self.assertEqual(guard.calls, [('status', None)])
        self.assertEqual(app2.state['phase'], 'focus')
        self.assertEqual(app2.state['start'], 1700000000)
        self.assertEqual(app2.state['end'], 1700001500)
        self.assertEqual(app2.state['work_id'], wid)
        self.assertTrue(app2.guard_ok)
        self.assertIsNone(app2.recovered_id)
        self.assertEqual(app2.cue(), 'Check boundary')
        web = core.read(self.run / 'web.json', {})
        self.assertEqual(web['profile'], 'research')
        self.assertEqual(web['end'], 1700001500)
        self.assertEqual(web['task'], 'Solve PDE')
        self.assertEqual(web['next_step'], 'Check boundary')
        self.assertEqual(app2.db.execute('SELECT count(*) FROM sessions').fetchone()[0], 1)

    def test_reconcile_missing_malformed_and_stale_session_json_with_subtask_cue(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard(domains=['youtube.com'])
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            app = self._new_app(guard)
            app.start(overrides={'task': 'Proof', 'minutes': 25}, sync=True)
            wid = app.state['work_id']
            app.add_step('Proof', 'Verify lemma 1', work_id=wid)
            clock.advance(200)

            for corrupt in (None, '{not-json', '[1, 2]', json.dumps({'phase': 'focus', 'start': 999, 'end': 1200})):
                session_file = self.data / 'session.json'
                if corrupt is None:
                    session_file.unlink(missing_ok=True)
                else:
                    session_file.write_text(corrupt)
                guard.calls.clear()
                with patch.object(desk, 'overlay') as popup:
                    app = self._restart_app(app, guard)
                    popup.assert_not_called()

                self.assertEqual(guard.calls, [('status', None)])
                self.assertEqual(app.state['phase'], 'focus')
                self.assertEqual(app.state['work_id'], wid)
                self.assertEqual(app.state['end'], 1700001500)
                self.assertEqual(app.cue(), 'Verify lemma 1')
                self.assertIsNone(app.recovered_id)
                self.assertTrue(app.guard_ok)
                web = core.read(self.run / 'web.json', {})
                self.assertEqual(web['next_step'], 'Verify lemma 1')
                repaired = core.read(session_file, {})
                self.assertEqual(repaired['phase'], 'focus')
                self.assertEqual(repaired['end'], 1700001500)
                self.assertEqual(app.db.execute('SELECT count(*) FROM sessions').fetchone()[0], 1)

    def test_never_attach_unrelated_guard_lease_or_auto_restart(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard(end=1700000900, domains=['youtube.com'])
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            # Clean DB with unrelated live guard lease
            with patch.object(desk, 'overlay') as popup:
                app = self._new_app(guard)
                popup.assert_not_called()
            self.assertEqual(guard.calls, [('status', None)])
            self.assertEqual(app.state, {})
            self.assertFalse(app.guard_ok)
            self.assertIsNone(app.recovered_id)
            self.assertEqual(core.read(self.run / 'web.json', {})['profile'], 'off')

            # Crashed active session whose finish does not match the unrelated guard lease
            wid = worklog.create(app.db, 'Draft notes', 'research', now=clock.now)
            with app.db:
                app.db.execute(
                    "INSERT INTO sessions(start, finish, task, profile, planned_minutes, work_id, status) VALUES(?,?,?,?,?,?,'active')",
                    (1700000000, 1700001500, 'Draft notes', 'research', 25, wid),
                )
            core.write(self.data / 'session.json', {
                'phase': 'focus',
                'start': 1700000000,
                'end': 1700001500,
                'work_id': wid,
                'heartbeat': 1700000240,
            })
            clock.advance(400)
            guard.end = 1700099999
            guard.calls.clear()

            with patch.object(desk, 'overlay') as popup:
                app2 = self._restart_app(app, guard)
                popup.assert_not_called()

        self.assertEqual(guard.calls, [('status', None)])
        self.assertEqual(app2.state, {})
        self.assertFalse(app2.guard_ok)
        self.assertEqual(app2.recovered_id, wid)
        self.assertEqual(app2.resume_id, wid)
        row = worklog.rows(app2.db, 'SELECT * FROM sessions WHERE start=?', (1700000000,))[0]
        self.assertEqual(row['finish'], 1700000240)
        self.assertEqual(row['status'], 'stopped')
        self.assertEqual(row['outcome'], '')

    def test_reboot_recovery_exact_work_id_duplicate_titles_course_task_and_dismiss(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard()
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            app1 = self._new_app(guard)
            app1.cfg['schedule'] = []
            wid_other = worklog.create(app1.db, 'Lab 3', 'research', action='Old section', now=clock.now)
            cid = academics.save_course(app1.db, 'Operating Systems', code='CS 344')
            wid_course = worklog.create(
                app1.db, 'Lab 3', 'research', source='course', course_id=cid, now=clock.now
            )
            app1.add_step('Lab 3', 'Run scheduler tests', work_id=wid_course)

            app1.start(overrides={'work_id': wid_course, 'minutes': 25}, sync=True)
            clock.advance(120)
            app1.step()  # Writes heartbeat at +120s
            # Update the duplicate-title item later so naive updated-DESC lookup would pick wid_other
            clock.advance(60)
            worklog.update(app1.db, wid_other, action='Even newer note')

            # Simulate reboot past planned finish: /run wiped and guard has no lease
            clock.advance(4000)
            (self.run / 'status.json').unlink(missing_ok=True)
            guard.end = 0
            guard.domains = []
            guard.calls.clear()

            with patch.object(desk, 'overlay') as popup:
                app2 = self._restart_app(app1, guard)
                popup.assert_not_called()

            self.assertEqual(guard.calls, [('status', None)])
            self.assertEqual(app2.state, {})
            self.assertEqual(app2.recovered_id, wid_course)
            self.assertEqual(type(app2.recovered_id), int)
            self.assertEqual(app2.resume_id, wid_course)

            sessions = worklog.rows(app2.db, 'SELECT * FROM sessions')
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]['finish'], 1700000120)
            self.assertEqual(sessions[0]['status'], 'stopped')
            self.assertEqual(sessions[0]['outcome'], '')
            self.assertEqual(worklog.get(app2.db, wid_course)['outcome'], '')

            # Dismiss recovery safely (idempotent, no guard mutation)
            guard.calls.clear()
            app2.dismiss_recovery()
            app2.dismiss_recovery()
            self.assertIsNone(app2.recovered_id)
            self.assertEqual(guard.calls, [])

            # Resuming remembers exact work_id and surfaces pending SQLite subtask via cue()
            app2.start(sync=True)
            self.assertEqual(app2.state['work_id'], wid_course)
            self.assertEqual(app2.cue(), 'Run scheduler tests')

            # Repeated restart after clean stop avoids duplicate history
            app2.stop()
            app3 = self._restart_app(app2, guard)
            self.assertEqual(app3.db.execute('SELECT count(*) FROM sessions').fetchone()[0], 2)
            self.assertIsNone(app3.recovered_id)

    def test_guard_temporarily_unreachable_preserves_data_and_recovers_later(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard()
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            app1 = self._new_app(guard)
            app1.cfg['schedule'] = []
            app1.start(overrides={'task': 'Analyze logs', 'minutes': 25}, sync=True)
            wid = app1.state['work_id']
            clock.advance(420)
            app1._write_status()
            (self.data / 'session.json').unlink(missing_ok=True)

            # Restart past expiry while guard is temporarily unreachable
            clock.advance(3000)
            guard.end = 0
            guard.error = OSError('guard socket unavailable')
            with patch.object(desk, 'overlay') as popup:
                app2 = self._restart_app(app1, guard)
                popup.assert_not_called()

            self.assertEqual(app2.state['phase'], 'focus')
            self.assertFalse(app2.guard_ok)
            self.assertIsNone(app2.recovered_id)
            row = worklog.rows(app2.db, 'SELECT * FROM sessions WHERE start=?', (1700000000,))[0]
            self.assertEqual(row['status'], 'active')
            self.assertEqual(row['finish'], 1700001500)

            # A step while guard is still unreachable preserves data without popup
            clock.advance(5)
            with patch.object(desk, 'overlay') as popup:
                app2.step()
                popup.assert_not_called()
            row = worklog.rows(app2.db, 'SELECT * FROM sessions WHERE start=?', (1700000000,))[0]
            self.assertEqual(row['status'], 'active')

            # Guard comes back online with no active lease -> quiet reconciliation without fabricated time
            clock.advance(5)
            guard.error = None
            with patch.object(desk, 'overlay') as popup:
                app2.step()
                popup.assert_not_called()

            self.assertEqual(app2.state, {})
            self.assertEqual(app2.recovered_id, wid)
            self.assertEqual(app2.resume_id, wid)
            row = worklog.rows(app2.db, 'SELECT * FROM sessions WHERE start=?', (1700000000,))[0]
            self.assertEqual(row['finish'], 1700000420)
            self.assertEqual(row['status'], 'stopped')
            self.assertEqual(row['outcome'], '')

    def test_long_sleep_across_expiry_and_stale_break(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard()
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            app = self._new_app(guard)
            app.cfg['schedule'] = []
            app.start(overrides={'task': 'Write section 2', 'minutes': 25}, sync=True)
            wid = app.state['work_id']
            clock.advance(200)
            app.step()

            # Sleep 1 hour across focus expiry
            clock.advance(3600)
            guard.end = 0
            with patch.object(desk, 'overlay') as popup:
                app.step()
                popup.assert_not_called()

            self.assertEqual(app.state, {})
            self.assertEqual(app.recovered_id, wid)
            self.assertEqual(app.resume_id, wid)
            row = worklog.rows(app.db, 'SELECT * FROM sessions WHERE start=?', (1700000000,))[0]
            self.assertEqual(row['finish'], 1700000200)
            self.assertEqual(row['status'], 'stopped')
            self.assertEqual(row['outcome'], '')

            # Stale break across long sleep emits no Break complete popup
            app.start(overrides={'work_id': wid, 'minutes': 10}, sync=True)
            clock.advance(100)
            app.finish_early(take_break=True)
            self.assertEqual(app.state['phase'], 'break')
            clock.advance(2000)
            with patch.object(desk, 'overlay') as popup:
                app.step()
                popup.assert_not_called()
            self.assertEqual(app.state, {})
            self.assertEqual(app._break_ended_at, 0)

            # Restart with expired break in session.json clears quietly
            core.write(self.data / 'session.json', {
                'phase': 'break',
                'start': 1700004000,
                'end': clock.now - 300,
                'work_id': wid,
            })
            with patch.object(desk, 'overlay') as popup:
                app2 = self._restart_app(app, guard)
                popup.assert_not_called()
            self.assertEqual(app2.state, {})
            self.assertIsNone(app2.recovered_id)
            self.assertEqual(app2.resume_id, wid)

    def test_respects_done_waiting_and_opt_in_study_privacy(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard()
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            app = self._new_app(guard)
            app.cfg['schedule'] = []

            # Done item must never be surfaced as recovered_id or resume_id
            wid_done = worklog.create(app.db, 'Finished work', 'research', now=clock.now)
            with app.db:
                app.db.execute(
                    "INSERT INTO sessions(start, finish, task, profile, planned_minutes, work_id, status) VALUES(?,?,?,?,?,?,'active')",
                    (1700000000, 1700001500, 'Finished work', 'research', 25, wid_done),
                )
            worklog.update(app.db, wid_done, outcome='Done')
            app = self._restart_app(app, guard)
            self.assertIsNone(app.recovered_id)
            self.assertNotEqual(app.resume_id, wid_done)

            # Waiting item must never be surfaced as recovered_id or resume_id
            wid_wait = worklog.create(app.db, 'Blocked work', 'research', now=clock.now)
            with app.db:
                app.db.execute(
                    "INSERT INTO sessions(start, finish, task, profile, planned_minutes, work_id, status) VALUES(?,?,?,?,?,?,'active')",
                    (1700002000, 1700003500, 'Blocked work', 'research', 25, wid_wait),
                )
            worklog.update(app.db, wid_wait, waiting_on='Advisor reply')
            app = self._restart_app(app, guard)
            self.assertIsNone(app.recovered_id)
            self.assertNotEqual(app.resume_id, wid_wait)

            # Opt-in study privacy: never auto-report study_days or expose study items
            day1 = (dt.date.fromtimestamp(clock.now) + dt.timedelta(days=1)).isoformat()
            day2 = (dt.date.fromtimestamp(clock.now) + dt.timedelta(days=2)).isoformat()
            with patch('study.secrets.randbelow', return_value=1):
                study.plan_pair(
                    app.db,
                    [day1, day2],
                    ['Private usual task', 'Private focus task'],
                    '09:30',
                    60,
                    'research',
                    now=clock.now,
                    contexts=[{'note': 'Private usual note'}, {'note': 'Private focus note'}],
                )
            entries = {d['routine']: d for d in study.days(app.db)}
            focus_study_wid = entries['Focusdesk']['work_id']
            usual_study_wid = entries['Usual routine']['work_id']
            with app.db:
                app.db.execute(
                    "INSERT INTO sessions(start, finish, task, profile, planned_minutes, work_id, status) VALUES(?,?,?,?,?,?,'active')",
                    (1700004000, 1700007600, 'Private focus task', 'research', 60, focus_study_wid),
                )
            clock.advance(8000)
            with patch.object(desk, 'overlay') as popup:
                app = self._restart_app(app, guard)
                popup.assert_not_called()

            self.assertIsNone(app.recovered_id)
            self.assertNotIn(app.resume_id, (focus_study_wid, usual_study_wid))
            for entry in study.days(app.db):
                self.assertEqual(entry['outcome'], '')
                self.assertIsNone(entry['delay'])
                self.assertIsNone(entry['interruptions'])
            web_text = (self.run / 'web.json').read_text()
            self.assertNotIn('Private', web_text)

    def test_outage_at_expiry_warns_and_preserves_alert_across_competing_prompts(self):
        clock = FakeClock(int(dt.datetime.combine(dt.date.today(), dt.time(9, 30)).timestamp()))
        guard = FakeGuard()
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock), \
                patch('desk.locked', return_value=False):
            app = self._new_app(guard)
            app.desktop = type('D', (), {'ready': True, 'can_minimize': True, 'idle': False, 'app': 'code'})()
            app.cfg['schedule'] = []
            cid = academics.save_course(app.db, 'Systems', code='CS 301')
            academics.save_slot(app.db, cid, dt.date.today().weekday(), '10:00', '11:00')
            due_wid = worklog.create(app.db, 'Read spec', 'research', now=clock.now)
            due_key = worklog.book(app.db, due_wid, clock.now + 601, False)

            # Subcase A: outage right at expiry (gap < 120, now - end < 120) preserves warning over class/work prompts
            app.start(overrides={'task': 'Proof', 'minutes': 10}, sync=True)
            clock.advance(601)
            app.last_tick = clock.now - 2
            guard.error = OSError('guard offline')
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual(app.state, {})
            self.assertFalse(app.guard_ok)
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Blocking service unavailable'])
            self.assertEqual(worklog.appointment(app.db, due_key)['decision'], 'planned')
            self.assertEqual(app.db.execute('SELECT count(*) FROM slots').fetchone()[0], 0)

            # After the alert window passes, class reminder fires and displaces the fresh work reminder to held
            clock.advance(10)
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Class in 20 min'])
            self.assertEqual(worklog.appointment(app.db, due_key)['decision'], 'held')

            # Subcase B: outage starting at +180s and persisting past end + 120 (even with small gap) recovers at heartbeat
            guard.error = None
            app.start(overrides={'task': 'Code lab', 'minutes': 10}, sync=True)
            wid_b = app.state['work_id']
            start_b = app.state['start']
            clock.advance(180)
            app.step()  # heartbeat at +180s
            clock.advance(5)
            guard.error = OSError('guard offline')
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Blocking service unavailable'])
            self.assertFalse(app.guard_ok)
            # Simulate ticks continuing during outage past end + 120 with small gap
            app.last_tick = start_b + 750
            clock.now = start_b + 760
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual(app.state, {})
            self.assertEqual(app.recovered_id, wid_b)
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Blocking service unavailable'])
            row_b = worklog.rows(app.db, 'SELECT * FROM sessions WHERE start=?', (start_b,))[0]
            self.assertEqual(row_b['finish'], start_b + 185)
            self.assertEqual(row_b['status'], 'stopped')
            self.assertEqual(row_b['outcome'], '')

            # Subcase C: guard already down before expiry still alerts once at expiry
            guard.error = None
            app.start(overrides={'task': 'Draft', 'minutes': 10}, sync=True)
            clock.advance(30)
            guard.error = OSError('guard offline')
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Blocking service unavailable'])
            self.assertFalse(app.guard_ok)
            clock.advance(571)
            app.last_tick = clock.now - 1
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual(app.state, {})
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Blocking service unavailable'])

    def test_unrelated_lease_malformed_guard_stray_active_and_late_sleep_gap(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard()
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock):
            app = self._new_app(guard)
            app.cfg['schedule'] = []

            # Malformed non-dict guard reply during focus is treated as outage, not lease expiry
            app.start(overrides={'task': 'Analyze', 'minutes': 10}, sync=True)
            wid = app.state['work_id']
            start = app.state['start']
            clock.advance(30)
            with patch.object(app, '_guard', return_value=None), patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual(app.state['phase'], 'focus')
            self.assertFalse(app.guard_ok)
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Blocking service unavailable'])

            # Unrelated guard lease while running stops focus at heartbeat and never attaches foreign lease
            guard.end = start + 99999
            clock.advance(10)
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual(app.state, {})
            self.assertFalse(app.guard_ok)
            self.assertEqual(app.recovered_id, wid)
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Focus stopped'])
            row = worklog.rows(app.db, 'SELECT * FROM sessions WHERE start=?', (start,))[0]
            self.assertEqual(row['status'], 'stopped')
            self.assertEqual(row['outcome'], '')

            # Finalize stray older active row on reconnect & guard extend_focus while reconciling
            guard.end = 0
            app.start(overrides={'task': 'Resume task', 'minutes': 10}, sync=True)
            cur_start = app.state['start']
            cur_end = app.state['end']
            old_wid = worklog.create(app.db, 'Old stray', 'research', now=clock.now - 500)
            with app.db:
                app.db.execute(
                    "INSERT INTO sessions(start, finish, task, profile, planned_minutes, work_id, status) VALUES(?,?,?,?,?,?,'active')",
                    (cur_start - 500, cur_start - 200, 'Old stray', 'research', 5, old_wid),
                )
            app._needs_guard_reconcile = True
            guard.calls.clear()
            with patch.object(desk, 'overlay') as popup:
                app.extend_focus(5)
            self.assertEqual(guard.calls, [])
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Checking focus timer'])
            clock.advance(5)
            guard.end = cur_end
            app.step()
            self.assertFalse(app._needs_guard_reconcile)
            old_row = worklog.rows(app.db, 'SELECT * FROM sessions WHERE start=?', (cur_start - 500,))[0]
            self.assertEqual(old_row['status'], 'stopped')

            # _last_heartbeat includes focus_pauses resume timestamp when session.json was lost
            clock.advance(20)
            app.pause_focus()
            pause_ts = clock.now
            clock.advance(15)
            app.resume_focus()
            resume_ts = clock.now
            cur_row = worklog.rows(app.db, 'SELECT * FROM sessions WHERE start=?', (cur_start,))[0]
            self.assertGreaterEqual(app._last_heartbeat(cur_row, {}, {}, resume_ts + 5), resume_ts)
            self.assertGreater(resume_ts, pause_ts)

            # Long sleep spanning the final 60s before expiry recovers instead of inventing completion
            app.stop()
            app.start(overrides={'task': 'Final minute sleep', 'minutes': 10}, sync=True)
            s_last = app.state['start']
            end_last = app.state['end']
            wid_last = app.state['work_id']
            app.last_tick = end_last - 20
            clock.now = end_last + 110  # gap = 130 >= 120, now - end = 110 < 120
            guard.end = 0
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual(app.state, {})
            self.assertEqual(app.recovered_id, wid_last)
            popup.assert_not_called()
            last_row = worklog.rows(app.db, 'SELECT * FROM sessions WHERE start=?', (s_last,))[0]
            self.assertEqual(last_row['finish'], end_last - 20)
            self.assertEqual(last_row['status'], 'stopped')
            self.assertEqual(last_row['outcome'], '')

    def test_stale_work_id_and_session_start_callbacks_rejected(self):
        clock = FakeClock(1700000000)
        guard = FakeGuard()
        guard.now_fn = clock

        with patch('desk.time.time', side_effect=clock), patch('worklog.time.time', side_effect=clock), \
                patch('desk.locked', return_value=False):
            app = self._new_app(guard)
            app.desktop = type('D', (), {'ready': True, 'can_minimize': True, 'idle': False, 'app': 'code'})()
            app.cfg.update(schedule=[], quiet_popups=False)
            wid1 = worklog.create(app.db, 'Task A', 'research', resource='https://example.org/a', now=clock.now)
            wid2 = worklog.create(app.db, 'Task B', 'research', now=clock.now)

            # _enter_focus Open work callback rejected if work_id or start changed
            with patch.object(desk, 'overlay') as popup, patch.object(app, 'clients', return_value=[{}]), \
                    patch.object(desk.GLib, 'idle_add', side_effect=lambda fn: fn()):
                app.start(overrides={'work_id': wid1, 'minutes': 10})
            open_work = dict(popup.call_args.args[2])['Open work']
            app.state['work_id'] = wid2
            with patch.object(app, 'open_resource') as open_res:
                open_work()
                open_res.assert_not_called()
            app.state['work_id'] = wid1

            # rest() shortcuts rejected if work_id changes even with matching start
            with patch.object(desk, 'overlay') as popup:
                app.finish_early(take_break=True)
            shortcuts = dict(popup.call_args.kwargs['shortcuts'])
            break_actions = dict(popup.call_args.args[2])
            app.state['work_id'] = wid2
            shortcuts['Done']()
            break_actions['End break']()
            self.assertEqual(app.state['phase'], 'break')
            self.assertEqual(worklog.get(app.db, wid1)['outcome'], '')
            app.state['work_id'] = wid1
            app.skip_break()

            # _break_handoff callbacks rejected after another session starts and ends
            with patch.object(desk, 'overlay') as popup:
                app._break_handoff(clock.now, clock.now)
            handoff_actions = dict(popup.call_args.args[2])
            clock.advance(10)
            with patch.object(desk, 'overlay'):
                app.start(overrides={'work_id': wid2, 'minutes': 10}, sync=True)
                app.stop()
            with patch.object(app, 'start_after_break') as cont, patch.object(app, 'start_next') as nxt, \
                    patch.object(desk, 'overlay'):
                for fn in handoff_actions.values():
                    fn()
                cont.assert_not_called()
                nxt.assert_not_called()

            # _check_nudges Start 10 min callback rejected after session boundary changes
            app.resume_id = wid1
            app._break_ended_at = clock.now - 150
            with patch.object(desk, 'overlay') as popup:
                app._check_nudges(clock.now)
            nudge_start = dict(popup.call_args.args[2])['Start 10 min']
            clock.advance(5)
            with patch.object(desk, 'overlay'):
                app.start(overrides={'work_id': wid2, 'minutes': 10}, sync=True)
                app.stop()
            with patch.object(app, 'start_after_break') as cont, patch.object(desk, 'overlay'):
                nudge_start()
                cont.assert_not_called()


if __name__ == '__main__':
    unittest.main()
