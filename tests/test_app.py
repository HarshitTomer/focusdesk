import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import core
import goals
import worklog
import academics
import version
import datetime as dt
from unittest.mock import patch
import desk


class FakeTray:
    def __init__(self):
        self.icons = []
        self.labels = []

    def set_icon_full(self, icon, desc):
        self.icons.append((icon, desc))

    def set_label(self, label, guide):
        self.labels.append((label, guide))


class FakeDesktop:
    def __init__(self):
        self.ready = True
        self.can_minimize = True
        self.idle = False
        self.app = 'com.system76.CosmicTerm'
        self.minimized_count = 0

    def capabilities(self):
        return {
            'connected': True,
            'toplevel_info': True,
            'toplevel_manager': True,
            'idle_notifier': True,
            'can_minimize': self.can_minimize,
            'ready': self.ready,
            'windows': 1,
            'active_app': self.app,
        }

    def minimize(self):
        self.minimized_count += 1
        return True


class AppIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conf = self.root / 'conf'
        self.data = self.root / 'data'
        self.run = self.root / 'run'
        self.guard_end = 0

        def fake_guard(op='status', minutes=None):
            if op == 'start':
                self.guard_end = int(time.time()) + minutes * 60
            elif op == 'resume':
                self.guard_end = int(time.time()) + minutes
            elif op == 'extend':
                self.guard_end += minutes * 60
            elif op == 'stop':
                self.guard_end = 0
            return {'end': self.guard_end, 'domains': ['youtube.com'] if self.guard_end else []}

        self.app = desk.App(
            conf_dir=self.conf,
            data_dir=self.data,
            run_dir=self.run,
            guard_fn=fake_guard,
            enable_tray=False,
            enable_desktop=False,
            enable_timer=False,
        )
        self.app.desktop = FakeDesktop()
        self.app.tray = FakeTray()

    def tearDown(self):
        self.app.cmd.close()
        self.app.lock.close()
        self.app.db.close()
        self.tmp.cleanup()

    def test_planner_desktop_socket_receipt(self):
        import planner
        import native
        origin, key = planner.pair(self.app.db, 'https://planner.example')
        envelope = dict(call='example', origin=origin, request=dict(version=1, key=key, op='create',
                        request_id='task-one', args={'fields': {'task': 'Demo'}}))
        with native.planner_socket(self.run) as peer:
            peer.settimeout(1)
            peer.send(b'planner:' + json.dumps(envelope).encode())
            self.app._drain_commands()
            response = json.loads(peer.recv(4096))
        self.assertEqual(response['plannerReply'], 'example')
        self.assertTrue(response['result']['ok'])
        self.assertEqual(worklog.get(self.app.db, response['result']['id'])['task'], 'Demo')

    def test_workspace_opens_only_after_successful_manual_entry(self):
        from gi.repository import Gio
        app = self.app
        paper = self.root / 'paper.pdf'
        paper.touch()
        url = 'https://example.org/private-paper'
        wid = worklog.create(app.db, 'Read', 'research', resource=str(paper),
                             workspace_extra=url, open_on_start=True)

        with patch.object(desk.GLib, 'idle_add', side_effect=lambda fn: fn()), \
             patch.object(desk, 'overlay') as popup, \
             patch.object(Gio.AppInfo, 'launch_default_for_uri', return_value=True) as launch:
            with patch.object(app, '_guard', side_effect=OSError('offline')):
                app.start(overrides={'work_id': wid})
            self.assertFalse(app.state)
            launch.assert_not_called()

            key = worklog.book(app.db, wid, int(time.time()), True)
            app.start({'appointment': key, 'work_id': wid})
            self.assertEqual(app.state['phase'], 'focus')
            launch.assert_not_called()
            app.stop()

            app.start(overrides={'work_id': wid})
            self.assertEqual([c.args[0] for c in launch.call_args_list], [paper.as_uri(), url])
            app.extend_focus(5)
            self.assertEqual(launch.call_count, 2)
            web = (self.run / 'web.json').read_text()
            self.assertNotIn(url, web)
            self.assertNotIn(str(paper), web)
            app.stop()

            paper.unlink()
            launch.reset_mock()
            app.start(overrides={'work_id': wid})
            launch.assert_called_once_with(url, None)
            self.assertEqual(app.state['phase'], 'focus')
            self.assertIn('workspace item', popup.call_args.kwargs['warning'])

    def test_workspace_opt_out_and_disconnected_course_folder(self):
        from gi.repository import Gio
        wid = worklog.create(self.app.db, 'Continue notes', 'research',
                             resource=str(self.root / 'unmounted'))
        with patch.object(desk.GLib, 'idle_add', side_effect=lambda fn: fn()), \
             patch.object(desk, 'overlay'), patch.object(Gio.AppInfo, 'launch_default_for_uri') as launch:
            self.app.start(overrides={'work_id': wid})
            self.assertEqual(self.app.state['phase'], 'focus')
            launch.assert_not_called()

    def test_session_lifecycle_subtask_sync_and_inbox(self):
        self.app.add_step('Build solver', 'Check matrix shapes')
        self.app.start(overrides={'task': 'Build solver', 'minutes': 25, 'profile': 'research'}, sync=True)
        self.assertEqual(self.app.state['phase'], 'focus')
        web = json.loads((self.run / 'web.json').read_text())
        self.assertEqual(web['next_step'], 'Check matrix shapes')
        self.assertEqual(web['task'], 'Build solver')

        old_end = self.app.state['end']
        self.app.extend_focus(5)
        self.assertEqual(self.app.state['end'], old_end + 300)

        # Simulate native host dropping browser inbox events
        (self.run / 'inbox-1.json').write_text(json.dumps({'kind': 'redirect', 'text': '', 'at': time.time()}))
        (self.run / 'inbox-2.json').write_text(json.dumps({'kind': 'park', 'text': 'Check email later', 'at': time.time()}))
        self.app.drain_inbox()
        self.assertEqual(self.app.state['redirects'], 1)
        parked = core.list_park_items(self.app.db)
        self.assertEqual(parked[0]['text'], 'Check email later')

        self.app.finish_early(take_break=True)
        self.assertEqual(self.app.state['phase'], 'break')
        sessions = core.recent_sessions(self.app.db)
        self.assertEqual(sessions[0]['status'], 'completed')

        self.app.extend()
        self.assertEqual(self.app.state['phase'], 'focus')
        self.assertTrue(self.app.state['extended'])

        self.app.stop()
        self.assertEqual(self.app.state, {})
        sessions = core.recent_sessions(self.app.db)
        self.assertEqual(sessions[0]['status'], 'stopped')

    def test_cue_actions_same_title_and_private_logs(self):
        self.app.start(overrides={'task': 'Plot', 'action': 'Load data', 'resource': '/tmp/private'}, sync=True)
        first = self.app.state['work_id']
        self.app.add_step('Plot', 'Compare results')
        self.assertEqual(self.app.cue(), 'Load data')
        self.app.advance()
        web = json.loads((self.run / 'web.json').read_text())
        self.assertEqual(web['next_step'], 'Compare results')
        self.app.finish_early(take_break=True)
        self.assertEqual(worklog.get(self.app.db, first)['outcome'], '')
        self.app.update_session(self.app.state['start'], result='private notes', outcome='Progress')
        self.app.skip_break()
        self.app.start(overrides={'task': 'Plot'}, sync=True)
        self.assertNotEqual(self.app.state['work_id'], first)
        self.assertEqual(self.app.cue(), 'Plot')
        self.assertEqual(len(core.recent_sessions(self.app.db)), 2)
        self.assertNotIn('private', (self.run / 'web.json').read_text())
        self.assertIsNone(worklog.get(self.app.db, first)['first_work'])

    def test_break_continue_preserves_work_and_previous_attempt(self):
        self.app.start(slot={'task': 'Scheduled task'}, sync=True)
        wid = self.app.state['work_id']
        self.app.finish_early(take_break=True)
        self.app.update_session(self.app.state['start'], outcome='Progress', note='Check units', result='Plot saved')
        self.app.cfg['task'] = 'Another task'
        self.app.cfg['profile'] = 'closed'
        with patch.object(desk.GLib, 'idle_add', side_effect=lambda f: f()), \
                patch.object(academics, 'suggestion_window', return_value=None):
            self.app.start_after_break()
        self.assertEqual(self.app.state['work_id'], wid)
        self.assertEqual(self.app.state['profile'], 'research')
        self.assertEqual(self.app.cue(), 'Check units')
        self.app.finish_early(take_break=True)
        self.app.update_session(self.app.state['start'], outcome="Didn't start")
        self.assertEqual(core.recent_sessions(self.app.db)[1]['result'], 'Plot saved')
        self.assertEqual(worklog.get(self.app.db, wid)['result'], 'Plot saved')
        self.assertEqual(worklog.list_work(self.app.db)[0]['timers'], 2)

    @patch('desk.locked', return_value=False)
    def test_schedule_skip_snooze_and_missed(self, lock):
        now = dt.datetime.combine(dt.date.today(), dt.time(9))
        slot = dict(days=[now.weekday()], time=now.strftime('%H:%M'), task='One')
        self.app.cfg['schedule'] = [slot]
        key = self.app.slot_key(now.date(), slot)
        self.app.schedule_action(key, 'skipped', slot)
        with patch.object(self.app, 'start') as start:
            self.app.schedule(now, 1)
            start.assert_not_called()
        self.assertEqual(worklog.list_work(self.app.db)[0]['decision'], 'skipped')
        self.assertEqual(worklog.list_work(self.app.db)[0]['outcome'], '')
        item = worklog.create(self.app.db, 'Two', 'research')
        other = worklog.book(self.app.db, item, int(now.timestamp()), True)
        self.app.desktop.idle = True
        self.app.schedule(now + dt.timedelta(seconds=10), 1)
        self.assertEqual(worklog.appointment(self.app.db, other)['decision'], 'missed')
        self.app.desktop.idle = False
        with patch.object(self.app, '_offer') as offer, patch.object(self.app, 'start') as start:
            self.app.schedule(now + dt.timedelta(seconds=20), 1)
            self.app.schedule(now + dt.timedelta(seconds=30), 1)
            offer.assert_called_once()
            start.assert_not_called()
        with patch('desk.time.time', return_value=now.timestamp()):
            self.app.schedule_action(other, 'snoozed')
        with patch.object(self.app, 'start') as start:
            self.app.schedule(now + dt.timedelta(minutes=10), 1)
            start.assert_called_once_with({'work_id': item, 'appointment': other, 'minutes': 25})
        self.assertEqual(len(worklog.list_work(self.app.db)), 2)

    @patch('desk.locked', return_value=False)
    def test_reminder_only_and_no_automatic_late_start(self, lock):
        now = dt.datetime.combine(dt.date.today(), dt.time(9))
        self.app.cfg['schedule'] = []
        wid = worklog.create(self.app.db, 'Lab', 'research')
        key = worklog.book(self.app.db, wid, int(now.timestamp()), False)
        with patch.object(self.app, 'start') as start, patch.object(self.app, '_offer') as offer:
            self.app.schedule(now, 1)
            self.assertEqual(worklog.appointment(self.app.db, key)['decision'], 'offered')
            worklog.book(self.app.db, wid, int(now.timestamp()) + 120, True)
            self.app.schedule(now + dt.timedelta(minutes=30), 1800)
            self.assertEqual(offer.call_count, 2)
            start.assert_not_called()

    @patch('desk.locked', return_value=False)
    def test_running_build_and_quiet_popups(self, lock):
        app = self.app
        app.cfg['focus_overlays'] = False
        status = core.read(self.run / 'status.json', {})
        self.assertEqual(status['version'], version.VERSION)
        self.assertEqual(status['build'], version.BUILD)
        with patch.object(desk, 'overlay') as popup, patch.object(app, 'clients', return_value=[{}]), \
             patch.object(desk.GLib, 'idle_add', side_effect=lambda fn: fn()):
            app.start()
            app.extend_focus()
            popup.assert_not_called()
            app.finish_early(take_break=True)
            popup.assert_called_once()
            popup.reset_mock()
            app.skip_break()
            now = dt.datetime.combine(dt.date.today(), dt.time(10)).timestamp()
            app._break_ended_at = now - 150
            app._check_nudges(now)
            popup.assert_not_called()
            app.cfg['quiet_popups'] = False
            app._check_nudges(now)
            popup.assert_called_once()

    def test_quiet_mode_still_warns_about_partial_protection(self):
        with patch.object(desk, 'overlay') as popup, patch.object(desk.GLib, 'idle_add', side_effect=lambda fn: fn()):
            self.app.start()
            popup.assert_called_once()
            self.assertIn('Partial protection', popup.call_args.args)
            self.assertIn('Open Setup', dict(popup.call_args.args[2]))

    @patch('desk.locked')
    def test_return_from_lock_offers_one_fresh_task_and_keeps_the_rest_in_log(self, lock):
        app = self.app
        app.cfg['schedule'] = []
        now = dt.datetime.combine(dt.date.today(), dt.time(16))
        keys = []
        for age in (100, 8, 2):
            wid = worklog.create(app.db, f'Task {age}', 'research')
            keys.append(worklog.book(app.db, wid, int(now.timestamp()) - age * 60, True))
        with patch.object(app, '_offer') as offer, patch.object(app, 'start') as start:
            lock.return_value = True
            app.schedule(now, 7200)
            offer.assert_not_called()
            lock.return_value = False
            app.schedule(now + dt.timedelta(seconds=6), 1)
            app.schedule(now + dt.timedelta(minutes=2), 1)
            offer.assert_called_once()
            self.assertEqual(offer.call_args.args[0]['key'], keys[-1])
            start.assert_not_called()
        self.assertEqual([worklog.appointment(app.db, k)['decision'] for k in keys],
                         ['held', 'held', 'offered'])

    @patch('desk.locked', return_value=False)
    def test_snooze_into_class_is_quiet_and_actionable_after_sleep(self, lock):
        app = self.app
        app.cfg['schedule'] = []
        now = dt.datetime.combine(dt.date.today(), dt.time(12))
        cid = academics.save_course(app.db, 'Design')
        academics.save_slot(app.db, cid, now.weekday(), '12:05', '12:30')
        wid = worklog.create(app.db, 'Review draft', 'research')
        key = worklog.book(app.db, wid, int(now.timestamp()), True)
        worklog.decide(app.db, key, 'snoozed', int(now.timestamp()) + 600)
        with patch.object(app, '_offer') as offer, patch.object(app, 'start') as start:
            app.schedule(now.replace(minute=35), 2100)
            app.schedule(now.replace(hour=14), 1)
            offer.assert_not_called()
            start.assert_not_called()
            self.assertEqual(worklog.pending_for(app.db, wid)['decision'], 'held')
            app.schedule_action(key, 'requested')
            start.assert_called_once_with({'work_id': wid, 'appointment': key, 'minutes': 25})

    @patch('desk.locked', return_value=False)
    def test_reminders_around_focus_and_waiting_work(self, lock):
        app = self.app
        app.cfg['schedule'] = []
        now = dt.datetime.combine(dt.date.today(), dt.time(9, 45))
        cid = academics.save_course(app.db, 'Design')
        academics.save_slot(app.db, cid, now.weekday(), '10:00', '11:00')
        wid = worklog.create(app.db, 'Review draft', 'research')
        key = worklog.book(app.db, wid, int(now.timestamp()), True)
        app.update_work(wid, waiting_on='Review comments')
        app.start(overrides={'task': 'Proof'}, sync=True)
        with patch.object(desk, 'overlay') as popup, patch.object(app, 'start') as start:
            app.schedule(now, 1)
            popup.assert_not_called()
            app.stop()
            app.schedule(now + dt.timedelta(minutes=1), 1)
            self.assertEqual(popup.call_args.args[0], 'Class in 14 min')
            self.assertEqual(worklog.appointment(app.db, key)['decision'], 'deferred')
            start.assert_not_called()

    @patch('desk.locked')
    def test_nudges_expire_while_away(self, lock):
        app = self.app
        start = int(time.time())
        app.cfg.update(halfway_nudge=True, winddown_nudge=True)
        app.state = dict(phase='focus', start=start, end=start + 1800, task='Paper')
        with patch.object(desk, 'overlay') as popup:
            lock.return_value = True
            app._check_nudges(start + 900)
            lock.return_value = False
            app._check_nudges(start + 1200)
            popup.assert_not_called()
            app._check_nudges(start + 1500)
            app._check_nudges(start + 1501)
            popup.assert_called_once()
            self.assertEqual(popup.call_args.args[0], '5 minutes left')

    def test_transition_sweep_and_break_shortcuts(self):
        app = self.app
        restricted = []
        apps = ('discord', 'focusdesk', 'code', 'org.focusdesk')
        app.desktop.sweep = lambda rule: restricted.extend(name for name in apps if rule(name))
        with patch.object(desk, 'overlay') as popup, patch.object(app, 'clients', return_value=[{}]), \
                patch.object(desk.GLib, 'idle_add', side_effect=lambda fn: fn()):
            app.start(overrides=dict(task='Plot', action='Load data', resource='https://lab.example/'))
            self.assertEqual(restricted, ['discord'])
            self.assertEqual(popup.call_args.args[1], 'Plot')
            self.assertTrue(popup.call_args.kwargs['center'])
            self.assertTrue(popup.call_args.kwargs['transition'])
            self.assertIn('Open work', dict(popup.call_args.args[2]))
            self.assertEqual(popup.call_args.kwargs['step'], 'Load data')
            app.finish_early(take_break=True)
            shortcuts = dict(popup.call_args.kwargs['shortcuts'])
            self.assertEqual(list(shortcuts), ['Done', 'Progress', 'Blocked'])
            shortcuts['Progress']()
            self.assertEqual(core.recent_sessions(app.db)[0]['outcome'], 'Progress')
            app.skip_break()
            shortcuts['Done']()
            self.assertEqual(core.recent_sessions(app.db)[0]['outcome'], 'Progress')

    def test_named_next_rechecks_identity_and_readiness(self):
        app = self.app
        app.cfg['schedule'] = []
        now = dt.datetime.combine(dt.date.today(), dt.time(9))
        wid = worklog.create(app.db, 'Lab', 'research')
        named = worklog.next_up(app.db, now=now, ready_only=True)[0]
        other = worklog.create(app.db, 'Lab', 'research', due_at=int(now.timestamp()))
        with patch.object(app, 'start') as start, patch.object(app, '_confirmation') as feedback:
            app.start_next(now, candidate=named, minutes=45)
            start.assert_called_once_with(overrides={'work_id': wid, 'minutes': 45})
            key = worklog.book(app.db, wid, int(now.timestamp()), False)
            worklog.decide(app.db, key, 'snoozed', int(now.timestamp()) + 600)
            app.start_next(now, candidate=named)
            worklog.update(app.db, wid, waiting_on='Dataset')
            app.start_next(now, candidate=named)
            worklog.update(app.db, wid, waiting_on='', outcome='Done')
            app.start_next(now, candidate=named)
            self.assertEqual(start.call_count, 1)
            self.assertEqual(feedback.call_count, 3)
            app.start_next(now)
            start.assert_called_with(overrides={'work_id': other, 'minutes': app.cfg['minutes']})

    @patch('desk.locked', return_value=False)
    def test_meals_suppress_handoff_but_allow_explicit_next(self, lock):
        app = self.app
        worklog.create(app.db, 'Lab', 'research')
        with patch.object(app, 'start') as start, patch.object(desk, 'overlay') as popup:
            for clock in ('12:25', '12:30', '13:59', '17:05'):
                now = dt.datetime.combine(dt.date.today(), dt.time.fromisoformat(clock))
                app._break_handoff(now.timestamp(), now.timestamp())
                popup.assert_not_called()
                app.start_next(now)
                start.assert_called_once()
                start.reset_mock()
            app.start_next(now.replace(hour=17, minute=30))
            start.assert_called_once()

    def test_next_skips_snooze_and_fits_before_class(self):
        app = self.app
        now = dt.datetime.combine(dt.date.today(), dt.time(9))
        cid = academics.save_course(app.db, 'ML')
        academics.save_slot(app.db, cid, now.weekday(), '09:30', '10:30')
        wid = worklog.create(app.db, 'Later', 'research', due_at=int(now.timestamp()))
        key = worklog.book(app.db, wid, int(now.timestamp()), False)
        worklog.decide(app.db, key, 'snoozed', int(now.timestamp()) + 600)
        ready = worklog.create(app.db, 'Ready', 'closed')
        with patch.object(app, 'start') as start, patch.object(desk, 'overlay') as popup:
            app.start_next(now)
            start.assert_called_once_with(overrides={'work_id': ready, 'minutes': 10})
            app.start_next(now + dt.timedelta(minutes=19))
            app.start_next(now + dt.timedelta(minutes=35))
            self.assertEqual(start.call_count, 1)
            self.assertEqual(popup.call_count, 2)
        self.assertEqual(worklog.appointment(app.db, key)['decision'], 'snoozed')

    def test_lock_probe_is_background_cached_and_fails_closed(self):
        release = threading.Event()
        with patch.object(desk, '_lock_sample', (float('-inf'), True)), patch.object(desk, '_lock_probe', None), \
                patch.object(desk, '_query_locked', side_effect=lambda: not release.wait(2)) as query:
            try:
                self.assertTrue(desk.locked())
                self.assertTrue(desk._lock_probe.is_alive())
                self.assertTrue(desk.locked())
            finally:
                release.set()
                desk._lock_probe.join(3)
            self.assertFalse(desk.locked())
            query.assert_called_once()

    def test_warning_survives_expiry_if_guard_is_unreachable(self):
        import ui
        app = self.app
        app.cfg['schedule'] = []
        app.start(sync=True)
        app.state['end'] = time.time() - 1
        with patch.object(app, '_guard', side_effect=OSError('offline')):
            app.step()
        self.assertEqual(app.state, {})
        self.assertIsNotNone(ui._current_popup)
        self.addCleanup(ui.dismiss_popup)
        heading = ui._current_popup.get_child().get_children()[0].get_children()[1]
        self.assertEqual(heading.get_text(), 'Blocking service unavailable')

    def test_research_minimizes_zapfast_even_with_sampling_paused(self):
        app = self.app
        app.modify_list_rule('blocked_apps', 'zapfast')
        app.cfg['schedule'] = []
        app.toggle_pause(True)
        app.desktop.app = 'ZapFast'
        app.step()
        self.assertEqual(app.desktop.minimized_count, 0)
        app.start(sync=True)
        app.step()
        self.assertEqual(app.desktop.minimized_count, 1)
        app.desktop.app = 'focusdesk'
        app.step()
        self.assertEqual(app.desktop.minimized_count, 1)
        self.assertEqual(core.event_counts(app.db, 0)['minimize'], 1)
        self.assertFalse(app.db.execute('SELECT * FROM activity').fetchall())

    @patch('desk.locked', return_value=False)
    def test_midnight_goal_keeps_its_preview_until_due(self, lock):
        app = self.app
        app.cfg['schedule'] = []
        midnight = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time())
        goals.save(app.db, 'Read', 'daily', 'minutes', 10, str(midnight.weekday()), reminder='00:00')
        with patch.object(app, '_offer') as offer:
            for minutes in (2, 1, 0):
                app.schedule(midnight - dt.timedelta(minutes=minutes), 1)
        self.assertEqual(offer.call_count, 2)
        self.assertEqual(app.db.execute('SELECT decision FROM appointments').fetchall(), [('offered',)])

    @patch('desk.locked', return_value=False)
    def test_goal_reminders_snooze_and_automatic_start(self, lock):
        app = self.app
        app.cfg['schedule'] = []
        now = dt.datetime.combine(dt.date.today(), dt.time(14, 0))
        gid = goals.save(app.db, 'CP practice', 'daily', 'minutes', 30,
                         action='Solve A', reminder='14:00', automatic=True)
        with patch.object(app, '_offer') as offer:
            app.schedule(now - dt.timedelta(minutes=2), 1)
        appt = offer.call_args.args[0]
        self.assertEqual(worklog.get(app.db, appt['work_id'])['goal_id'], gid)
        with patch('desk.time.time', return_value=now.timestamp()):
            app.schedule_action(appt['key'], 'snoozed')
        with patch.object(app, 'start') as start:
            app.schedule(now, 1)
            start.assert_not_called()
            app.schedule(now + dt.timedelta(minutes=10), 1)
            start.assert_called_once()
            request = start.call_args.args[0]
            self.assertEqual(request['minutes'], 10)
            self.assertEqual(request['work_id'], appt['work_id'])
        app.start(request, sync=True)
        self.assertEqual(app.state['carry_note'], 'Solve A')
        self.assertEqual(app.state['work_id'], appt['work_id'])
        self.assertEqual(worklog.appointment(app.db, appt['key'])['decision'], 'protected')

    @patch('desk.locked', return_value=False)
    def test_class_block_reminder_and_pause_during_classes(self, lock):
        app = self.app
        today = dt.date.today()
        c1 = academics.save_course(app.db, 'Algorithms', code='CS 218', start_day=today.isoformat(), today=today)
        c2 = academics.save_course(app.db, 'Linear Algebra', code='MA 106', start_day=today.isoformat(), today=today)
        academics.save_slot(app.db, c1, today.weekday(), '10:00', '11:00', room='LH 101')
        academics.save_slot(app.db, c2, today.weekday(), '10:00', '11:00', room='LH 201')
        academics.save_slot(app.db, c2, today.weekday(), '11:00', '12:00', room='LH 202')

        # Auto study slot overlapping the class window + afternoon slot outside classes.
        app.cfg['schedule'] = [
            {'days': [today.weekday()], 'time': '10:30', 'task': 'Mid-class auto', 'profile': 'research', 'enabled': True, 'automatic': True},
            {'days': [today.weekday()], 'time': '14:00', 'task': 'Afternoon study', 'profile': 'research', 'enabled': True, 'automatic': True},
        ]
        with patch.object(desk, 'overlay') as popup, patch.object(app, 'start') as start:
            app.schedule(dt.datetime.combine(today, dt.time(9, 35)), 1)
            popup.assert_called_once()
            self.assertIn('3 classes starting in 25 min', popup.call_args.args[0])
            popup.reset_mock()

            # During the contiguous block (10:30), no extra class reminder fires and auto study start is suppressed.
            app.schedule(dt.datetime.combine(today, dt.time(10, 30)), 1)
            popup.assert_not_called()
            start.assert_not_called()

            # Waking up after shutdown at 12:30 does not emit stale missed-start popups for the 10:30 slot.
            app.schedule(dt.datetime.combine(today, dt.time(12, 30)), 7200)
            popup.assert_not_called()
            start.assert_not_called()

            # Normal schedule outside classes still runs as expected.
            app.schedule(dt.datetime.combine(today, dt.time(14, 0)), 1)
            start.assert_called_once()

        # Cancelling a lone class lifts suppression.
        c3 = academics.save_course(app.db, 'Seminar', code='CS 900', start_day=today.isoformat(), today=today)
        s_eve = academics.save_slot(app.db, c3, today.weekday(), '17:00', '18:00')
        app.cfg['schedule'] = [
            {'days': [today.weekday()], 'time': '17:30', 'task': 'Evening focus', 'profile': 'research', 'enabled': True, 'automatic': True},
        ]
        app.previous_minute = ''
        academics.cancel_occurrence(app.db, c3, today.isoformat(), '17:00', '18:00', slot_id=s_eve)
        with patch.object(app, 'start') as start:
            app.schedule(dt.datetime.combine(today, dt.time(17, 30)), 1)
            start.assert_called_once()

    def test_goal_sessions_break_gap_and_early_guard_release(self):
        app = self.app
        app.cfg['schedule'] = []
        gid = goals.save(app.db, 'Practice', 'daily', 'minutes', 30)
        now = int(time.time())
        with patch('desk.time.time', return_value=now):
            app.start(overrides={'task': 'A', 'goal_id': gid}, sync=True)
        with patch('desk.time.time', return_value=now + 60):
            app.finish_early(take_break=True)
        with patch('desk.time.time', return_value=now + 180):
            app.extend()
        with patch('desk.time.time', return_value=now + 240):
            self.guard_end = 0
            app.step()
        self.assertFalse(app.state)
        self.assertEqual(goals.reports(app.db, now + 800)[0]['total'], 120)
        self.assertEqual(core.recent_sessions(app.db)[0]['status'], 'stopped')

    def test_pause_freezes_clock_across_expiry_and_excludes_every_gap(self):
        app = self.app
        app.cfg['schedule'] = []
        base = int(dt.datetime.combine(dt.date.today(), dt.time(9)).timestamp())
        with patch('desk.time.time', return_value=base) as clock, patch.object(desk, 'overlay'):
            gid = goals.save(app.db, 'Writing', 'daily', 'minutes', 30)
            app.start(overrides={'task': 'Proof', 'minutes': 10, 'goal_id': gid}, sync=True)
            clock.return_value += 71
            self.assertTrue(app.pause_focus())
            self.assertFalse(self.guard_end)
            self.assertFalse(app.settings.get('paused'))
            clock.return_value += 1000
            app.step()
            app.start(sync=True)
            self.assertEqual(app.state['phase'], 'paused')
            self.assertEqual(core.recent_sessions(app.db)[0]['duration_sec'], 71)
            self.assertEqual(core.read(self.run / 'status.json', {})['remaining_seconds'], 529)
            self.assertTrue(core.read(self.run / 'web.json', {})['focus_paused'])
            self.assertEqual(self.app.tray.labels[-1][0], 'Ⅱ 08:49')
            with patch.object(app, '_guard', side_effect=OSError('offline')):
                self.assertFalse(app.resume_focus())
            self.assertEqual(app.state['phase'], 'paused')
            self.assertTrue(app.resume_focus())
            self.assertEqual(self.guard_end, clock.return_value + 529)
            self.assertEqual(core.read(self.run / 'web.json', {})['session'], str(base))
            clock.return_value += 29
            app.pause_focus()
            clock.return_value += 41
            app.finish_early(take_break=True)
            self.assertEqual(app.state['phase'], 'break')
            clock.return_value += 90
            app.extend()
            clock.return_value += 11
            app.pause_focus()
            clock.return_value += 35
            app.stop()
            self.assertEqual(goals.reports(app.db)[0]['total'], 111)
            self.assertEqual(core.metrics(app.db)['focus_seconds'], 111)
            self.assertEqual(core.recent_sessions(app.db)[0]['duration_sec'], 111)
            self.assertEqual(app.db.execute('SELECT count(*) FROM sessions').fetchone()[0], 1)

    def test_closed_drift_holds_once_and_accepts_keyboard_capture(self):
        import ui
        from gi.repository import Gtk
        app = self.app
        app.cfg.update(quiet_popups=True, focus_overlays=False, schedule=[])
        with patch.object(app, 'clients', return_value=[{}]), patch('desk.locked', return_value=False):
            app.start(overrides={'task': 'Read chapter', 'profile': 'closed'}, sync=True)
            app.dashboard()
            win = app.window
            self.addCleanup(win.destroy)
            app.desktop.app = 'unlisted.app'
            app.step()
            self.assertEqual(app.state['phase'], 'paused')
            self.assertEqual(win.phase_badge.get_text(), 'Paused')
            self.assertEqual(win.focus_pause_btn.get_label(), 'Resume focus')
            self.assertFalse(win.add_time_btn.get_visible())
            prompt = app.intervention
            self.addCleanup(prompt.destroy)
            self.assertTrue(prompt.get_visible())
            app.step()
            self.assertIs(app.intervention, prompt)
            self.assertEqual(app.desktop.minimized_count, 1)
            entry = prompt.get_focus()
            self.assertIsInstance(entry, Gtk.Entry)
            entry.set_text('Check library hours')
            entry.emit('activate')
            self.assertEqual(core.list_park_items(app.db)[0]['text'], 'Check library hours')
            self.assertEqual(app.state['phase'], 'paused')
            app.desktop.app = 'code'
            entry.emit('activate')
            self.assertFalse(prompt.get_visible())
            self.assertEqual(win.phase_badge.get_text(), 'Focusing')
            self.assertEqual(app.state['phase'], 'focus')
            self.assertTrue(self.guard_end)

    def test_icon_rotation_does_not_leak_pngs(self):
        for sec in range(1500, 1485, -1):
            self.app.icon('focus', sec)
        pngs = list(self.run.glob('*.png'))
        self.assertLessEqual(len(pngs), 2)
        self.assertEqual(len(self.app.tray.icons), 1)
        self.assertEqual(self.app.tray.labels[-1][0], '24:46')

    def test_panel_initializes_tray_without_name_error(self):
        self.app.panel()
        self.assertIsNotNone(self.app.tray)
        self.assertIsNotNone(self.app.pause_menu_item)
        self.app.icon('focus', 120)
        self.assertEqual(len(list(self.run.glob('*.png'))), 1)

    @patch('desk.locked', return_value=False)
    def test_sampling_drift_and_cli_park(self, lock):
        self.app.start(overrides={'task': 'Deep work', 'minutes': 25, 'profile': 'research'}, sync=True)
        base = time.time()
        self.app.last_sample = base - 6
        self.app.sample(base)
        rows = self.app.db.execute('SELECT app FROM activity').fetchall()
        self.assertEqual(rows[0][0], 'com.system76.CosmicTerm')

        for i in range(10):
            self.app._check_drift(base + i, ('firefox', 'code')[i % 2], '')
        self.assertEqual(self.app._last_drift_toast, 0)
        self.app.cfg['drift_alerts'] = True
        # Explicit opt-in keeps the rapid-switching reminder available.
        for i, name in enumerate(['firefox', 'code', 'discord', 'kitty', 'evince', 'obsidian', 'slack']):
            self.app._check_drift(base + i * 5, name, '')
        self.assertGreater(self.app._last_drift_toast, 0)

        # CLI `focusdesk park` sends command over UNIX socket or falls back cleanly
        env = dict(
            os.environ,
            XDG_CONFIG_HOME=str(self.root / 'cli_conf'),
            XDG_DATA_HOME=str(self.root / 'cli_data'),
            XDG_RUNTIME_DIR=str(self.root / 'cli_run'),
        )
        res = subprocess.run(
            [sys.executable, 'desk.py', 'park', 'Review lecture slides'],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(res.returncode, 0)
        cli_db = core.setup(
            data_dir=Path(env['XDG_DATA_HOME']) / 'focusdesk',
            conf_dir=Path(env['XDG_CONFIG_HOME']) / 'focusdesk',
            run_dir=Path(env['XDG_RUNTIME_DIR']) / 'focusdesk',
        )
        self.assertEqual(core.list_park_items(cli_db)[0]['text'], 'Review lecture slides')
        cli_db.close()

    def test_offer_includes_open_work_and_make_it_smaller(self):
        app = self.app
        now = int(time.time())
        wid_res = worklog.create(
            app.db,
            'Read paper on scheduling',
            'research',
            resource='https://arxiv.org/abs/1234.5678',
            now=now,
        )
        key_res = worklog.book(app.db, wid_res, now, False)
        appt_res = worklog.appointment(app.db, key_res)

        with patch.object(desk, 'overlay') as popup:
            app._offer(appt_res, 'Ready to start?')
            popup.assert_called_once()
            actions = dict(popup.call_args.args[2])
            self.assertIn('Start now', actions)
            self.assertIn('Open work', actions)
            self.assertNotIn('Make it smaller', actions)
            self.assertIn('Snooze 10 min', actions)
            self.assertIn('Skip', actions)

            # Invoking Open work opens the pinned resource and starts the scheduled session
            with patch.object(app, 'open_resource') as open_res, patch.object(app, 'schedule_action') as sched_act:
                actions['Open work']()
                open_res.assert_called_once_with(wid_res)
                sched_act.assert_called_once_with(key_res, 'requested')

        # A task with no resource offers the direct scheduling actions.
        wid_plain = worklog.create(app.db, 'Draft summary', 'research', now=now)
        key_plain = worklog.book(app.db, wid_plain, now, False)
        appt_plain = worklog.appointment(app.db, key_plain)
        with patch.object(desk, 'overlay') as popup:
            app._offer(appt_plain, 'Ready to start?')
            actions = dict(popup.call_args.args[2])
            self.assertNotIn('Open work', actions)
            self.assertNotIn('Make it smaller', actions)
            self.assertIn('Start now', actions)
            self.assertIn('Snooze 10 min', actions)
            self.assertIn('Skip', actions)

    def test_waiting_unblock_and_break_topic_helpers_headless(self):
        from types import SimpleNamespace
        import ui

        app = self.app
        now = int(time.time())
        cid = academics.save_course(app.db, 'Networks', code='CS 425', today=dt.date.today())
        t1 = academics.add_topic(app.db, cid, 'TCP Congestion Control')
        wid = worklog.create(app.db, 'Study TCP', 'research', course_id=cid, now=now)

        # Marking waiting_on clears resume_id if matching
        app.resume_id = wid
        app.update_work(wid, waiting_on='TA office hours', outcome='Blocked')
        self.assertIsNone(app.resume_id)
        self.assertEqual([w['id'] for w in worklog.list_waiting(app.db)], [wid])

        # Unblocking via DashboardWindow._unblock_work clears waiting_on and Blocked outcome
        win = SimpleNamespace(app=app)
        ui.DashboardWindow._unblock_work(win, wid)
        item = worklog.get(app.db, wid)
        self.assertEqual(item['waiting_on'], '')
        self.assertEqual(item['outcome'], '')

        # Unblocking preserves 'Progress' outcome if item was already in progress
        wid_prog = worklog.create(app.db, 'Draft lab', 'research', now=now)
        app.update_work(wid_prog, waiting_on='Partner push', outcome='Progress')
        ui.DashboardWindow._unblock_work(win, wid_prog)
        prog_item = worklog.get(app.db, wid_prog)
        self.assertEqual(prog_item['waiting_on'], '')
        self.assertEqual(prog_item['outcome'], 'Progress')

        # Break course topic cycle helper updates DB, break_feedback, and refreshes strip
        feedback_msgs = []
        refreshed = []
        break_win = SimpleNamespace(
            app=app,
            break_feedback=SimpleNamespace(set_text=lambda txt: feedback_msgs.append(txt)),
            _refresh_break_topics=lambda: refreshed.append(True),
        )
        ui.DashboardWindow._cycle_break_topic(break_win, t1)
        self.assertEqual(academics.list_topics(app.db, cid)[0]['status'], 'in_class')
        self.assertEqual(feedback_msgs[-1], 'Topic updated · In class')
        self.assertEqual(len(refreshed), 1)

    def test_focus_start_overlay_auto_hide_and_closed_browser_minimize(self):
        app = self.app
        fake_win = unittest.mock.MagicMock()
        fake_win.get_visible.return_value = True
        app.window = fake_win

        with patch.object(desk, 'overlay') as popup, patch.object(app, 'clients', return_value=[{}]), \
                patch.object(desk.GLib, 'idle_add', side_effect=lambda fn: fn()):
            app.start(overrides={'task': 'starting the cp before 2pm', 'minutes': 25, 'profile': 'research'})
            popup.assert_called_once()
            self.assertEqual(popup.call_args.kwargs['step'], '')
            actions = popup.call_args.args[2]
            self.assertEqual(actions[0], ('Start working', None))
            self.assertNotIn('Show task', dict(actions))
            self.assertNotIn('Make it smaller', dict(actions))
            fake_win.hide.assert_called_once()

            app.stop()
            fake_win.hide.reset_mock()
            app.cfg['hide_on_focus_start'] = False
            app.start(overrides={'task': 'Deep coding', 'minutes': 25, 'profile': 'closed'})
            fake_win.hide.assert_not_called()

            # Closed work browser minimization respects minimize_browsers_in_closed even when in allowed_apps
            self.assertIn('google-chrome', app.cfg['allowed_apps'])
            self.assertFalse(app._restricted('google-chrome'))
            self.assertFalse(app._restricted('code'))

            app.cfg['minimize_browsers_in_closed'] = True
            self.assertTrue(app._restricted('google-chrome'))
            self.assertTrue(app._restricted('firefox'))
            self.assertFalse(app._restricted('code'))
        app.window = None

    def test_ui_hide_on_focus_and_minimize_browsers_settings_sync(self):
        app = self.app
        app.dashboard()
        win = app.window
        self.addCleanup(win.destroy)
        self.assertTrue(win.hide_on_focus_chk.get_active())
        self.assertFalse(win.minimize_browsers_chk.get_active())
        self.assertFalse(win.min_browsers_toggle.get_visible())

        win._set_profile('closed')
        self.assertTrue(win.min_browsers_toggle.get_visible())
        win.min_browsers_toggle.set_active(True)
        self.assertTrue(app.cfg['minimize_browsers_in_closed'])
        self.assertTrue(core.config(self.conf)['minimize_browsers_in_closed'])

        win.nav_buttons[1].clicked()
        self.assertTrue(win.minimize_browsers_chk.get_active())

        win.hide_on_focus_chk.set_active(False)
        win.minimize_browsers_chk.set_active(False)
        win._save_behavior_settings()
        saved = core.config(self.conf)
        self.assertFalse(saved['hide_on_focus_start'])
        self.assertFalse(saved['minimize_browsers_in_closed'])
        win.nav_buttons[0].clicked()
        self.assertFalse(win.min_browsers_toggle.get_active())

    @patch('desk.locked', return_value=False)
    def test_prompt_priority_class_over_work_over_handoff_over_nudge(self, lock):
        app = self.app
        today = dt.date.today()
        app.cfg.update(schedule=[], quiet_popups=False)
        base = dt.datetime.combine(today, dt.time(9, 40))

        # Level 1: class > fresh work > break handoff > nudge (displaced work retained as held)
        cid = academics.save_course(app.db, 'OS', code='CS 344', start_day=today.isoformat(), today=today)
        slot_id = academics.save_slot(app.db, cid, today.weekday(), '10:00', '11:00')
        with patch('desk.time.time', return_value=base.timestamp()):
            app.start(overrides={'task': 'Old work', 'minutes': 10}, sync=True)
            app.finish_early(take_break=True)
            due_ts = int(app.state['end'])
            wid = worklog.create(app.db, 'Due work', 'research', now=base.timestamp())
            key = worklog.book(app.db, wid, due_ts, False)
            app.last_tick = due_ts - 10
            app.last_sample = due_ts - 10
            app.unbroken = 3600
        with patch('desk.time.time', return_value=due_ts), patch.object(desk, 'overlay') as popup:
            app.step()
        self.assertEqual([c.args[0] for c in popup.call_args_list], ['Class in 15 min'])
        self.assertEqual(worklog.appointment(app.db, key)['decision'], 'held')

        # Level 2: fresh work > break handoff > nudge
        academics.cancel_occurrence(app.db, cid, today.isoformat(), '10:00', '11:00', slot_id=slot_id)
        with patch('desk.time.time', return_value=due_ts):
            app.start(overrides={'task': 'Old work 2', 'minutes': 10}, sync=True)
            app.finish_early(take_break=True)
            due_ts2 = int(app.state['end'])
            wid2 = worklog.create(app.db, 'Due work 2', 'research', now=due_ts)
            key2 = worklog.book(app.db, wid2, due_ts2, False)
            app.last_tick = due_ts2 - 10
            app.last_sample = due_ts2 - 10
            app.unbroken = 3600
            app._reminder_until = 0
        with patch('desk.time.time', return_value=due_ts2), patch.object(desk, 'overlay') as popup:
            app.step()
        self.assertEqual([c.args[0] for c in popup.call_args_list], ['Ready to start?'])
        self.assertEqual(worklog.appointment(app.db, key2)['decision'], 'offered')

        # Release both still-reserved windows before isolating handoff vs nudge.
        for pending in (key, key2):
            worklog.decide(app.db, pending, 'skipped')
        # Level 3: break handoff > nudge
        with patch('desk.time.time', return_value=due_ts2):
            app.start(overrides={'task': 'Old work 3', 'minutes': 10}, sync=True)
            app.finish_early(take_break=True)
            due_ts3 = int(app.state['end'])
            app.last_tick = due_ts3 - 10
            app.last_sample = due_ts3 - 10
            app.unbroken = 3600
            app._reminder_until = 0
        with patch('desk.time.time', return_value=due_ts3), patch.object(desk, 'overlay') as popup:
            app.step()
        self.assertEqual([c.args[0] for c in popup.call_args_list], ['Break complete'])

        # Level 4: nudge fires when no higher-priority prompt exists
        with patch('desk.time.time', return_value=due_ts3 + 60):
            app.last_tick = due_ts3 + 50
            app.last_sample = due_ts3 + 50
            app.unbroken = 3600
            app._reminder_until = 0
            with patch.object(desk, 'overlay') as popup:
                app.step()
        self.assertEqual([c.args[0] for c in popup.call_args_list], ['A moment away'])

    @patch('desk.locked', return_value=False)
    def test_automatic_schedule_class_pause_flag_and_no_overdue_replay(self, lock):
        app = self.app
        today = dt.date.today()
        cid = academics.save_course(app.db, 'DBMS', code='CS 317', start_day=today.isoformat(), today=today)
        academics.save_slot(app.db, cid, today.weekday(), '10:00', '11:00')

        # pause_auto_during_classes=False allows on-time auto start in class, holds reminder-only and overdue auto
        app.cfg['pause_auto_during_classes'] = False
        app.cfg['schedule'] = []
        in_class = dt.datetime.combine(today, dt.time(10, 15))
        wid_rem = worklog.create(app.db, 'Reminder in class', 'research', now=in_class.timestamp())
        key_rem = worklog.book(app.db, wid_rem, int(in_class.timestamp()), False)
        wid_late = worklog.create(app.db, 'Overdue auto', 'research', now=in_class.timestamp())
        key_late = worklog.book(app.db, wid_late, int(in_class.timestamp()) - 30, True)
        with patch.object(app, 'start') as start, patch.object(app, '_offer') as offer:
            app.schedule(in_class - dt.timedelta(seconds=90), 1)
            offer.assert_not_called()  # no heads-up for reminder-only due in class
            app.schedule(in_class, 1)
            start.assert_not_called()
            offer.assert_not_called()
        self.assertEqual(worklog.appointment(app.db, key_rem)['decision'], 'held')
        self.assertEqual(worklog.appointment(app.db, key_late)['decision'], 'held')

        wid_on = worklog.create(app.db, 'On-time auto', 'research', now=in_class.timestamp())
        key_on = worklog.book(app.db, wid_on, int(in_class.timestamp()) + 60, True)
        with patch.object(app, 'start') as start:
            app.schedule(in_class + dt.timedelta(seconds=60), 1)
            start.assert_called_once_with({'work_id': wid_on, 'appointment': key_on, 'minutes': 25})

        # pause_auto_during_classes=True holds in-class auto start and does not replay after class
        app.cfg['pause_auto_during_classes'] = True
        wid_paused = worklog.create(app.db, 'Paused auto', 'research', now=in_class.timestamp())
        key_paused = worklog.book(app.db, wid_paused, int(in_class.timestamp()) + 120, True)
        with patch.object(app, 'start') as start:
            app.schedule(in_class + dt.timedelta(seconds=120), 1)
            app.schedule(dt.datetime.combine(today, dt.time(11, 5)), 1)
            start.assert_not_called()
        self.assertEqual(worklog.appointment(app.db, key_paused)['decision'], 'held')

        # During a protection alert window, due auto slot is marked missed and never started
        wid_alert = worklog.create(app.db, 'Alert auto', 'research', now=in_class.timestamp())
        after = dt.datetime.combine(today, dt.time(14, 0))
        key_alert = worklog.book(app.db, wid_alert, int(after.timestamp()), True)
        app._protection_alert_until = after.timestamp() + 7
        with patch.object(app, 'start') as start:
            app.schedule(after, 1)
            self.assertEqual(worklog.appointment(app.db, key_alert)['decision'], 'missed')
            app._protection_alert_until = 0
            app.schedule(after + dt.timedelta(seconds=10), 1)
            start.assert_not_called()
        self.assertEqual(worklog.appointment(app.db, key_alert)['decision'], 'offered')

    def test_stale_schedule_and_class_closures_rejected(self):
        import agenda
        app = self.app
        today = dt.date.today()
        now = dt.datetime.combine(today, dt.time(9, 0))
        with patch('desk.time.time', return_value=now.timestamp()), patch('worklog.time.time', return_value=now.timestamp()):
            # Day block duration edit invalidates stale offer popup
            bid = agenda.save_block(app.db, today, 'Deep block', '09:00', 25, 'focus', [today.weekday()])
            slot = agenda.focus_slots(app.db, today, now)[0]
            key = app.slot_key(today, slot)
            appt = app.prepare_slot(key, slot)
            with patch.object(desk, 'overlay') as popup:
                app._offer(appt, 'Ready?')
            actions = dict(popup.call_args.args[2])
            with app.db:
                app.db.execute('UPDATE day_blocks SET minutes=45 WHERE id=?', (bid,))
            with patch.object(app, 'schedule_action') as sched:
                actions['Start now']()
                sched.assert_not_called()

            # Goal reminder from yesterday is rejected after midnight
            goals.save(app.db, 'Reading', 'daily', 'minutes', 10, str(today.weekday()), reminder='09:00')
            gslot = goals.reminder_slots(app.db, now)[0]
            gkey = app.slot_key(today, gslot)
            gappt = app.prepare_slot(gkey, gslot)
            with patch.object(desk, 'overlay') as popup:
                app._offer(gappt, 'Ready?')
            gactions = dict(popup.call_args.args[2])
            tomorrow = dt.datetime.combine(today + dt.timedelta(days=1), dt.time(0, 5))
            with patch('desk.time.time', return_value=tomorrow.timestamp()), patch.object(app, 'schedule_action') as sched:
                gactions['Start now']()
                sched.assert_not_called()

            # Stale _offer after another session ran
            wid_plain = worklog.create(app.db, 'Fresh', 'research', now=now.timestamp())
            pkey = worklog.book(app.db, wid_plain, int(now.timestamp()), False)
            pappt = worklog.appointment(app.db, pkey)
            with patch.object(desk, 'overlay') as popup:
                app._offer(pappt, 'Ready?')
            pactions = dict(popup.call_args.args[2])
            app.start(overrides={'task': 'Other', 'minutes': 10}, sync=True)
            app.stop()
            with patch.object(app, 'schedule_action') as sched:
                pactions['Start now']()
                sched.assert_not_called()

            # Archived course appointment refused and cancelled by schedule_action
            cid = academics.save_course(app.db, 'Old course', code='CS 100', start_day=today.isoformat(), today=today)
            cwid = worklog.create(app.db, 'Prep', 'research', source='course', course_id=cid, now=now.timestamp())
            ckey = worklog.book(app.db, cwid, int(now.timestamp()), False)
            academics.archive_course(app.db, cid, True)
            with patch.object(app, 'start') as start:
                app.schedule_action(ckey, 'requested')
                start.assert_not_called()
            self.assertEqual(worklog.appointment(app.db, ckey)['decision'], 'cancelled')

            # _class_reminder Cancel today rejects stale/marked/past/archived occurrences
            cid2 = academics.save_course(app.db, 'Physics', code='PH 101', start_day=today.isoformat(), today=today)
            sid2 = academics.save_slot(app.db, cid2, today.weekday(), '09:20', '10:20')
            with patch.object(desk, 'overlay') as popup:
                app._class_reminder(now)
            cancel_cb = dict(popup.call_args.args[2])['Cancel today']
            occ = academics.day_classes(app.db, today, now=now)[0]
            app.mark_class_attendance(occ, 'Present')
            with patch.object(app, 'cancel_class_today') as cancel_fn:
                cancel_cb()
                cancel_fn.assert_not_called()
            academics.clear_attendance(app.db, cid2, today.isoformat(), '09:20', slot_id=sid2)
            with patch('desk.time.time', return_value=occ['end_ts'] + 10), patch.object(app, 'cancel_class_today') as cancel_fn:
                cancel_cb()
                cancel_fn.assert_not_called()
            academics.archive_course(app.db, cid2, True)
            with patch.object(app, 'cancel_class_today') as cancel_fn:
                cancel_cb()
                cancel_fn.assert_not_called()

    @patch('desk.locked', return_value=False)
    def test_closed_coverage_warning_respects_desktop_ready_and_guard_outage(self, lock):
        app = self.app
        app.cfg.update(schedule=[], quiet_popups=False)
        base = int(time.time())
        with patch('desk.time.time', return_value=base), patch.object(app, 'clients', return_value=[{}]):
            app.start(overrides={'task': 'Exam prep', 'minutes': 25, 'profile': 'closed'}, sync=True)
            app.desktop.ready = False
            app.last_tick = base
            with patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Closed work coverage reduced'])
            self.assertTrue(app.degraded)

            # While guard is down, coverage warning does not overwrite Blocking service unavailable
            app.stop()
            app.desktop.ready = True
            app.start(overrides={'task': 'Exam prep 2', 'minutes': 25, 'profile': 'closed'}, sync=True)
            app.desktop.ready = False
            app.last_guard = 0
            with patch.object(app, '_guard', side_effect=OSError('offline')), patch.object(desk, 'overlay') as popup:
                app.step()
            self.assertEqual([c.args[0] for c in popup.call_args_list], ['Blocking service unavailable'])
            self.assertFalse(app.degraded)

    def test_theme_startup_reload_and_restart_persistence(self):
        import gi
        gi.require_version('Gtk', '3.0')
        from gi.repository import Gtk
        import ui

        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        settings = Gtk.Settings.get_default()
        orig_theme = settings.get_property('gtk-theme-name')
        orig_prefer = settings.get_property('gtk-application-prefer-dark-theme')
        orig_choice = ui._theme_choice

        def restore():
            settings.set_property('gtk-theme-name', orig_theme)
            settings.set_property('gtk-application-prefer-dark-theme', orig_prefer)
            ui.install_style(orig_choice)

        self.addCleanup(restore)
        settings.set_property('gtk-theme-name', 'adw-gtk3-dark')
        settings.set_property('gtk-application-prefer-dark-theme', False)

        # Persist light mode and open dashboard; forced light wins over OS dark
        self.assertTrue(self.app.update_config(lambda d: d.update(theme='light')))
        self.assertFalse(ui._resolved_dark)
        self.app.dashboard()
        self.addCleanup(lambda: self.app.window and self.app.window.destroy())
        win = self.app.window
        win.goal_entry.set_text('Draft survives reload')
        now_ts = int(time.time())
        self.app.state = {
            'phase': 'paused', 'task': 'Paused task', 'profile': 'research',
            'start': now_ts - 120, 'end': now_ts + 900, 'remaining': 900, 'planned_minutes': 25,
        }
        handlers = ui._style_handlers

        # External settings.json change to dark reloads live without losing draft or timer
        settings_path = self.conf / 'settings.json'
        data = core.read(settings_path)
        data['theme'] = 'dark'
        core.write(settings_path, data)
        os.utime(settings_path, ns=(settings_path.stat().st_atime_ns, self.app.cfgstamp + 1_000_000_000))
        with patch.object(self.app, '_drain_commands'), patch.object(self.app, 'drain_inbox'), \
             patch('desk.locked', return_value=False):
            self.app.tick()
        self.assertEqual(self.app.cfg['theme'], 'dark')
        self.assertTrue(ui._resolved_dark)
        self.assertTrue(win.theme_buttons['dark'].get_active())
        self.assertEqual(win.goal_entry.get_text(), 'Draft survives reload')
        self.assertEqual(self.app.state['phase'], 'paused')
        self.assertEqual(self.app.state['remaining'], 900)
        self.assertEqual(ui._style_handlers, handlers)

        # Invalid theme in settings.json falls back to system without protection alert or rewrite
        bad = core.read(settings_path)
        bad['theme'] = 'invalid-mode'
        core.write(settings_path, bad)
        raw_bad = settings_path.read_text()
        os.utime(settings_path, ns=(settings_path.stat().st_atime_ns, self.app.cfgstamp + 1_000_000_000))
        with patch.object(self.app, '_drain_commands'), patch.object(self.app, 'drain_inbox'), \
             patch('desk.locked', return_value=False), patch.object(desk, 'overlay') as popup:
            self.app.tick()
        self.assertEqual(popup.call_count, 0)
        self.assertEqual(self.app.cfg['theme'], 'system')
        self.assertTrue(ui._resolved_dark)  # follows OS adw-gtk3-dark
        self.assertEqual(settings_path.read_text(), raw_bad)

        # Persist light, destroy app, restart fresh process-like App on same dirs under OS dark
        self.assertTrue(self.app.update_config(lambda d: d.update(theme='light')))
        win.destroy()
        self.app.cmd.close()
        self.app.lock.close()
        self.app.db.close()

        restarted = desk.App(
            conf_dir=self.conf, data_dir=self.data, run_dir=self.run,
            guard_fn=lambda op='status', minutes=None: {'end': 0, 'domains': []},
            enable_tray=False, enable_desktop=False, enable_timer=False,
        )
        restarted.desktop = FakeDesktop()
        restarted.tray = FakeTray()
        self.app = restarted  # tearDown closes restarted
        self.assertEqual(restarted.cfg['theme'], 'light')
        self.assertFalse(ui._resolved_dark)
        self.assertEqual(ui._style_handlers, handlers)


if __name__ == '__main__':
    unittest.main()
