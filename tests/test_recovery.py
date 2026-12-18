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


if __name__ == '__main__':
    unittest.main()
