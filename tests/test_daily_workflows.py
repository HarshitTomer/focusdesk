"""Regression checks for the Focus → Tasks → Review workflow."""
import datetime as dt
import unittest
from unittest.mock import Mock, patch

import academics
import agenda
import core
import desk
import goals
import planning
import routines
import test_app
import worklog


class DailyWorkflows(unittest.TestCase):
    def setUp(self):
        self.case = test_app.AppIntegrationTests()
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.app = self.case.app
        self.db = self.app.db
        self.app.cfg.update(schedule=[], hide_on_focus_start=False)
        self.now = dt.datetime.combine(dt.date.today(), dt.time(9))
        self.stamp = int(self.now.timestamp())
        self.clock = self.enterContext(patch('desk.time.time', return_value=self.stamp))
        self.popup = self.enterContext(patch('desk.overlay'))
        self.enterContext(patch('desk.locked', return_value=False))

    def task(self, title='Lab', **kw):
        return worklog.create(self.db, title, 'research', source='course', **kw)

    def launch(self, wid):
        self.app.start(overrides={'work_id': wid}, sync=True)
        return self.app.state['start']

    def window(self):
        if not desk.Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        self.app.dashboard()
        self.addCleanup(self.app.window.destroy)
        return self.app.window

    def flush(self):
        while self.app.starting:
            desk.Gtk.main_iteration_do(False)

    def test_research_checkpoint_and_effort(self):
        import academics_ui
        from test_ui_smoke import _find_widgets
        win = self.window()
        wid = self.task(estimate_minutes=15)
        other = self.task()
        start = self.launch(wid)
        end = self.app.state['end']

        def save(dialog):
            result, step = _find_widgets(dialog, desk.Gtk.Entry)
            result.set_text('Baseline reproduced')
            step.set_text('Compare run B')
            return desk.Gtk.ResponseType.OK

        with patch.object(desk.Gtk.Dialog, 'run', save):
            win._save_checkpoint()
        self.assertEqual(self.app.state['end'], end)
        self.assertEqual(self.app.cue(), 'Compare run B')
        self.assertEqual(self.db.execute('SELECT result,note,outcome FROM sessions WHERE start=?',
                                         (start,)).fetchone(), ('Baseline reproduced', 'Compare run B', ''))
        self.assertEqual(worklog.get(self.db, other)['result'], '')
        self.clock.return_value += 300
        self.app.pause_focus()
        self.clock.return_value += 120
        self.app.finish_early()
        win._select_work(worklog.get(self.db, wid))
        self.assertIn('Baseline reproduced', win.ready_checkpoint.get_text())
        self.assertEqual(win.first_entry.get_text(), 'Compare run B')
        win._select_work(worklog.get(self.db, other))
        self.assertFalse(win.ready_checkpoint.get_visible())
        worklog.update(self.db, wid, manual_day=self.now.date().isoformat(), manual_minutes=12)
        items = {w['id']: w for w in worklog.list_work(self.db)}
        self.assertIn('15m planned · 17m logged · 2m over estimate', academics_ui.effort_text(items[wid]))
        self.assertFalse(academics_ui.effort_text(items[other]))

    def test_manual_finish_counts_only_unpaused_time(self):
        a = self.app
        wid = self.task()
        start = self.launch(wid)
        self.clock.return_value += 299
        self.assertTrue(a.pause_focus())
        self.clock.return_value += 900
        a.finish_early()
        self.assertEqual(a.state, {})
        self.assertFalse(self.case.guard_end)
        self.assertEqual(a.recent_finish['elapsed'], 299)
        self.assertEqual(core.recent_sessions(self.db)[0]['duration_sec'], 299)
        a.take_recent_break()
        self.assertEqual(a.state['phase'], 'break')
        self.assertEqual(a.state['start'], start)
        a.skip_break()
        self.assertFalse(a.state)

    def test_ten_minutes_break_and_popup_release(self):
        self.launch(self.task())
        self.clock.return_value += 600
        self.app.finish_early()
        self.assertEqual(self.app.state['phase'], 'break')
        actions = dict(self.popup.call_args.args[2])
        end = actions['End break']
        end()
        self.assertFalse(self.app.state)
        self.launch(self.task('Next'))
        self.app.finish_early(take_break=True)
        end()
        actions['Finish step · 5 min']()
        self.assertEqual(self.app.state['phase'], 'break')

    def test_short_attempts_do_not_trigger_long_break(self):
        wid = self.task()
        for _ in range(4):
            start = self.launch(wid)
            self.clock.return_value += 300
            self.app.finish_early()
            self.app.update_session(start, outcome="Didn't start")
        self.app.take_recent_break()
        self.assertFalse(self.app.state['long_break'])

    def test_stop_cancels_a_queued_start(self):
        callbacks = []
        with patch.object(desk.GLib, 'idle_add', side_effect=callbacks.append):
            self.app.start()
            self.app.stop()
            callbacks[0]()
        self.assertFalse(self.case.guard_end)
        self.assertFalse(self.app.starting)
        self.assertFalse(core.recent_sessions(self.db))

    def test_switch_preserves_seconds_and_task_identity(self):
        a = self.app
        first = self.task(action='Compare plots')
        second = self.task(action='Read appendix')
        start = self.launch(first)
        self.clock.return_value += 127
        self.assertTrue(a.switch_task(second, start))
        self.flush()
        self.assertEqual(a.remaining_seconds(), 1373)
        self.assertIn('22:53 remaining', self.popup.call_args.kwargs['detail'])
        self.assertEqual(a.state['work_id'], second)
        self.assertEqual(a.cue(), 'Read appendix')
        self.assertEqual(worklog.get(self.db, first)['action'], 'Compare plots')
        self.assertEqual(core.recent_sessions(self.db)[1]['duration_sec'], 127)
        self.assertFalse(a.switch_task(first, start))
        a.pause_focus()
        self.assertTrue(a.switch_task(first, a.state['start'], minutes=10))
        self.flush()
        self.assertEqual(a.remaining_seconds(), 600)
        self.assertEqual(a.cue(), 'Compare plots')

    def test_new_switch_guard_failure_then_success(self):
        wid = self.task()
        start = self.launch(wid)
        self.clock.return_value += 20
        self.app.pause_focus()
        with patch.object(self.app, '_guard', side_effect=OSError('offline')):
            self.app.switch_task(None, start, new_task='Replacement', checkpoint='Saved')
            self.flush()
        self.assertEqual(self.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 1)
        self.assertFalse(worklog.get(self.db, wid)['result'])
        self.assertEqual(self.app.state['phase'], 'paused')
        self.app.switch_task(None, start, new_task='Replacement', checkpoint='Saved')
        self.flush()
        self.assertEqual(self.app.state['task'], 'Replacement')
        self.assertEqual(worklog.get(self.db, wid)['result'], 'Saved')
        self.assertEqual(self.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 2)

    def test_archive_while_start_queued(self):
        cid = academics.save_course(self.db, 'Archived during start')
        wid = self.task(course_id=cid)
        self.app.start(overrides={'work_id': wid})
        with self.db:
            self.db.execute('UPDATE courses SET archived=1 WHERE id=?', (cid,))
        self.flush()
        self.assertFalse(self.app.state)
        self.assertIsNone(self.app._eligible_work(wid))

    def test_manual_start_preserves_elapsed_and_review(self):
        for status, offset in [('held', -90), ('missed', -90000), ('planned', -3600)]:
            wid = self.task(status)
            key = worklog.book(self.db, wid, self.stamp + offset, False, minutes=25)
            if status != 'planned':
                worklog.decide(self.db, key, status)
            self.launch(wid)
            self.assertEqual(worklog.pending_for(self.db, wid)['decision'], status)
            self.app.stop()
            self.clock.return_value += 10

    def test_closed_rejection_keeps_decision_and_reports_failure(self):
        with patch.object(self.app, '_closed_ready', return_value=False):
            for decision in ('planned', 'snoozed', 'held', 'missed'):
                wid = worklog.create(self.db, decision, 'closed')
                key = worklog.book(self.db, wid, self.stamp, False, minutes=25)
                worklog.decide(self.db, key, decision)
                before = worklog.appointment(self.db, key)
                day = self.now.date()
                event = next(e for e in agenda.day_events(self.db, day, self.app.cfg, self.now)
                             if e['kind'] == 'focus' and agenda.event_key(e) == key)
                self.assertEqual(self.app.act_on_event(event, day, 'requested', allow_review=True),
                                 (False, 'start_failed'))
                self.assertEqual(worklog.appointment(self.db, key), before)
                self.assertFalse(self.app.is_starting_key(key))
                with patch.object(worklog, 'decide_if', return_value=False):
                    self.assertEqual(self.app.act_on_event(event, day, 'skipped'), (False, 'stale'))

    def test_waiting_appointment_does_not_block_plan(self):
        wid = self.task(waiting_on='Notes')
        worklog.book(self.db, wid, self.stamp, False, minutes=25)
        day = self.now.date()
        self.assertFalse(planning._pending_appointments_by_day(self.db, day, day, 25))

    def test_fixed_prompt_respects_interruption_limits(self):
        agenda.save_block(self.db, self.now.date(), 'Lab meeting', '09:00', 30, 'fixed')
        with patch('desk.locked', return_value=True):
            self.app.schedule(self.now, 1)
        self.app.desktop.idle = True
        self.app.schedule(self.now + dt.timedelta(seconds=10), 1)
        self.app.desktop.idle = False
        with patch.dict(self.app.state, phase='focus'):
            self.app.schedule(self.now + dt.timedelta(seconds=20), 1)
        with patch.object(routines, 'quiet_at', return_value='Sleep'):
            self.app.schedule(self.now + dt.timedelta(seconds=30), 1)
        self.app.schedule(self.now + dt.timedelta(minutes=1), 30)
        self.popup.assert_not_called()

    def test_fixed_prompt_once_and_reminder_modes(self):
        agenda.save_block(self.db, self.now.date(), 'Lab meeting', '09:00', 30, 'fixed')
        self.app.schedule(self.now, 1)
        self.assertTrue(self.popup.call_args.kwargs['fullscreen'])
        self.assertEqual(self.popup.call_args.args[1], 'Lab meeting')
        self.app._reminder_until = 0
        self.app.schedule(self.now + dt.timedelta(seconds=30), 1)
        self.popup.assert_called_once()
        key = worklog.book(self.db, self.task(), self.stamp, False)
        appt = worklog.appointment(self.db, key)
        self.app._offer(appt, 'Ready?')
        self.assertTrue(self.popup.call_args.kwargs['fullscreen'])
        self.app._offer(appt, 'Soon', preview=True)
        self.assertFalse(self.popup.call_args.kwargs['fullscreen'])
        self.app.cfg['focus_overlays'] = False
        self.app._offer(appt, 'Ready?')
        self.assertFalse(self.popup.call_args.kwargs['fullscreen'])

    def test_switch_insert_failure_rolls_back_work_and_checkpoint(self):
        wid = self.task()
        start = self.launch(wid)
        self.clock.return_value += 30
        self.app.pause_focus()
        with self.db:
            self.db.execute("CREATE TEMP TRIGGER reject_attempt BEFORE INSERT ON sessions "
                            "BEGIN SELECT RAISE(ABORT, 'no space'); END")
        prompt = self.app.intervention = Mock()
        self.app.switch_task(None, start, new_task='Rollback', checkpoint='Not committed')
        self.flush()
        self.assertEqual(self.app.state['paused_at'], self.clock.return_value)
        self.assertEqual(self.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT status FROM sessions').fetchall(), [('active',)])
        self.assertFalse(worklog.get(self.db, wid)['result'])
        self.assertEqual(self.case.guard_end, 0)
        prompt.destroy.assert_not_called()
        self.assertIs(self.app.intervention, prompt)
        self.assertTrue(self.app.resume_focus())
        prompt.destroy.assert_called_once()

    def test_recover_requested_checks_window_and_identity(self):
        wid = self.task()
        start = self.launch(wid)
        match = worklog.book(self.db, wid, start - 60, False, minutes=10)
        other = worklog.book(self.db, self.task(), start - 60, False, minutes=10)
        with self.db:
            self.db.execute("UPDATE appointments SET decision='requested'")
        self.app._recover()
        self.assertEqual(worklog.appointment(self.db, match)['decision'], 'requested')
        self.assertEqual(worklog.appointment(self.db, other)['decision'], 'held')
        with self.db:
            self.db.execute('UPDATE appointments SET due=? WHERE key=?', (start + 1, match))
        self.app._recover()
        self.assertEqual(worklog.appointment(self.db, match)['decision'], 'held')

    def test_failed_switch_leaves_resumable_attempt(self):
        a = self.app
        start = self.launch(self.task())
        self.clock.return_value += 20
        a.pause_focus()
        with patch.object(a, '_guard', side_effect=OSError('offline')):
            a.switch_task(self.task('New lab'), start)
            self.flush()
        self.assertEqual(a.state['phase'], 'paused')
        self.assertEqual(a.state['start'], start)
        self.assertTrue(a.resume_focus())
        self.assertEqual(a.remaining_seconds(), 1480)

    def test_skipping_a_prompt_does_not_bury_work(self):
        wid = self.task(due_at=self.stamp + 3600)
        key = worklog.book(self.db, wid, self.stamp, False)
        self.app.schedule_action(key, 'skipped')
        for days in (0, 1):
            when = self.now + dt.timedelta(days=days)
            self.assertEqual(worklog.next_up(self.db, now=when, ready_only=True)[0]['work_id'], wid)
        self.assertFalse(worklog.pending_for(self.db, wid))
        self.assertTrue(planning.build_plan(self.db, self.now)['blocks'])

    def test_default_reminds_and_legacy_auto_stays_enabled(self):
        a = self.app
        slot = dict(core.config(a.conf_dir)['schedule'][0], days=[self.now.weekday()], time='09:00')
        self.assertIs(slot['automatic'], False)
        a.cfg['schedule'] = [slot]
        a.schedule(self.now, 1)
        self.assertFalse(a.starting)
        self.assertEqual(self.popup.call_args.args[0], 'Ready to start?')
        legacy = dict(slot, task='Existing schedule')
        del legacy['automatic']
        a.cfg['schedule'] = [legacy]
        a.previous_minute = ''
        a.schedule(self.now, 1)
        self.flush()
        self.assertEqual(a.state['task'], 'Existing schedule')

    def test_reminders_keep_duration_and_constrain_next_up(self):
        a = self.app
        self.task('Write')
        wid = self.task('Present')
        key = worklog.book(self.db, wid, self.stamp + 600, True, minutes=45)
        self.assertEqual(planning.build_plan(self.db, self.now)['free_minutes'], 10)
        a.start_next(self.now)
        self.flush()
        self.assertEqual(a.remaining_seconds(), 600)
        a.stop()
        a.schedule_action(key, 'requested')
        self.flush()
        self.assertEqual(a.remaining_seconds(), 2700)

    def test_due_reminder_beats_break_handoff(self):
        self.launch(self.task('Old work'))
        self.app.finish_early(take_break=True)
        self.clock.return_value = self.app.state['end']
        self.app.last_tick = self.clock.return_value - 1
        key = worklog.book(self.db, self.task('Due'), self.clock.return_value, False)
        self.popup.reset_mock()
        self.app.step()
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'offered')
        self.assertEqual([call.args[0] for call in self.popup.call_args_list], ['Ready to start?'])

    def test_future_reminder_preserves_deadline_risk(self):
        wid = self.task(estimate_minutes=90, due_at=self.stamp + 3600)
        worklog.book(self.db, wid, self.stamp + 600, False)
        self.assertFalse(worklog.next_up(self.db, now=self.now, ready_only=True))
        plan = planning.build_plan(self.db, self.now)
        blocks = plan['blocks']
        self.assertGreater(plan['shortfalls'][0]['minutes'], 0)
        self.assertEqual(sum(b['minutes'] for b in blocks) + plan['shortfalls'][0]['minutes'], 90)
        self.assertEqual(blocks[0]['start'], self.now + dt.timedelta(minutes=10))
        self.assertTrue(all(b['end'] <= self.now + dt.timedelta(hours=1) for b in blocks))

    def test_earliest_linked_deadline_is_consistent(self):
        cid = academics.save_course(self.db, 'Math')
        aid = academics.save_assessment(self.db, cid, 'Quiz', due_day=str(self.now.date()), due_time='09:20')
        wid = academics.create_prep_task(self.db, aid)
        worklog.update(self.db, wid, due_at=self.stamp + 10800)
        item = worklog.next_up(self.db, now=self.now, ready_only=True)[0]
        self.assertIn('09:20', item['subtitle'])
        self.assertEqual(worklog.suggestion_minutes(item, None, 25, self.now), 20)
        self.assertEqual(academics.list_tasks(self.db)[0]['effective_due'], self.stamp + 1200)
        self.assertEqual(planning.build_plan(self.db, self.now)['blocks'][0]['minutes'], 20)
        worklog.update(self.db, wid, due_at=self.stamp + 900)
        self.assertEqual(academics.workload_radar(self.db, self.now)['upcoming'][0]['due_at'], self.stamp + 900)

    def test_concrete_task_wins_over_goal(self):
        gid = goals.save(self.db, 'Daily research', 'daily', 'minutes', 30)
        wid = self.task('Finish report', goal_id=gid)
        self.assertEqual([i['work_id'] for i in worklog.next_up(self.db, self.now)], [wid])

    def test_holiday_keeps_marks_and_undo_restores_unmarked(self):
        cid = academics.save_course(self.db, 'Math')
        sid = academics.save_slot(self.db, cid, self.now.weekday(), '07:00', '08:00')
        academics.save_slot(self.db, cid, self.now.weekday(), '11:00', '12:00')
        day = self.now.date()
        academics.mark_attendance(self.db, cid, str(day), '07:00', '08:00', slot_id=sid, note='Quiz')
        undo = worklog.reversible(self.db, ('attendance_log', 'class_overrides'),
                                  lambda: academics.cancel_day(self.db, day))
        classes = academics.day_classes(self.db, day)
        self.assertEqual(classes[0]['attendance_note'], 'Quiz')
        self.assertTrue(classes[1]['cancelled'])
        self.assertTrue(undo())
        self.assertFalse(academics.day_classes(self.db, day)[1]['cancelled'])

    def test_undo_completion_restores_future_reminder_and_rejects_newer_edits(self):
        win = self.window()
        wid = self.task()
        key = worklog.book(self.db, wid, self.stamp + 3600, False)
        win.complete_task(wid)
        self.assertFalse(worklog.pending_for(self.db, wid))
        win.undo_edit()
        self.assertEqual(worklog.pending_for(self.db, wid)['key'], key)
        win.complete_task(wid)
        worklog.update(self.db, wid, action='Newer step')
        win.undo_edit()
        item = worklog.get(self.db, wid)
        self.assertEqual((item['action'], item['outcome']), ('Newer step', 'Done'))

    def test_rename_and_interrupt_without_losing_draft(self):
        win = self.window()
        wid = self.task(action='Check labels', due_at=self.stamp + 3600)
        win._select_work(worklog.get(self.db, wid))
        win.goal_entry.set_text('Lab report')
        self.app.update_work(wid, action='Review labels')
        self.assertEqual(win.goal_entry.get_text(), 'Lab report')
        self.assertEqual(win.first_entry.get_text(), 'Review labels')
        win.start_btn.clicked()
        self.flush()
        self.assertEqual(self.app.state['work_id'], wid)
        self.assertEqual(self.app.cue(), 'Review labels')
        self.assertEqual(len(worklog.list_work(self.db)), 1)
        self.assertEqual(worklog.get(self.db, wid)['due_at'], self.stamp + 3600)
        win.complete_task(wid)
        self.assertFalse(self.app.state)
        win.goal_entry.set_text('Unsaved report')
        win.first_entry.set_text('Compare plots')
        win._set_duration(45)
        self.app.start(slot={'task': 'Meeting'}, sync=True)
        self.clock.return_value += 300
        win.finish_btn.clicked()
        self.assertTrue(win.finish_row.get_visible())
        self.assertEqual(win.goal_entry.get_text(), 'Unsaved report')
        self.assertEqual(win.first_entry.get_text(), 'Compare plots')
        self.assertEqual(win.selected_minutes, 45)

    def test_course_button_and_continue_respect_their_labels(self):
        win = self.window()
        cid = academics.save_course(self.db, 'Math')
        tid = academics.add_topic(self.db, cid, 'Review')
        win._set_duration(45)
        course = academics.course_reports(self.db)[0]
        topic = academics.list_topics(self.db, cid)[0]
        self.assertEqual(topic['id'], tid)
        win.courses_page._start_study(course, topic, minutes=10)
        self.flush()
        self.assertEqual(self.app.remaining_seconds(), 600)
        self.app.stop()
        win._set_duration(45)
        win._resume(worklog.list_work(self.db)[0])
        self.flush()
        self.assertEqual(self.app.remaining_seconds(), 2700)

    def test_undo_done_keeps_typed_result_and_next_step(self):
        win = self.window()
        wid = self.task()
        start = self.launch(wid)
        self.clock.return_value += 600
        self.app.finish_early()
        win.break_note.set_text('Next graph')
        win.break_result.set_text('Saved plot')
        win._save_break_reflection('Done')
        self.assertEqual(worklog.get(self.db, wid)['outcome'], 'Done')
        win.undo_edit()
        item = worklog.get(self.db, wid)
        self.assertNotEqual(item['outcome'], 'Done')
        self.assertEqual((item['action'], item['result']), ('Next graph', 'Saved plot'))
        self.assertEqual(self.db.execute('SELECT note,result FROM sessions WHERE start=?',
                                         (start,)).fetchone(), ('Next graph', 'Saved plot'))

    def test_stale_start_cannot_start_a_completed_task(self):
        wid = self.task()
        with patch('desk.GLib.idle_add') as queue:
            self.app.start(overrides={'work_id': wid})
            callback = queue.call_args.args[0]
        worklog.update(self.db, wid, outcome='Done')
        callback()
        self.assertFalse(self.app.state)
        self.assertFalse(self.app.starting)

    def test_reminder_survives_failed_manual_start_and_paused_request(self):
        wid = worklog.create(self.db, 'Research', 'closed')
        key = worklog.book(self.db, wid, self.stamp + 3600, True)
        with patch.object(self.app, '_closed_ready', return_value=False):
            self.app.start(overrides={'work_id': wid})
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'planned')
        self.launch(self.task())
        self.app.pause_focus()
        self.app.schedule_action(key, 'requested')
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'planned')

    def test_switch_dialog_creates_one_task_with_explicit_duration(self):
        from test_ui_smoke import _find_widgets
        Gtk = desk.Gtk
        win = self.window()
        self.launch(self.task())
        self.clock.return_value += 90

        def choose(dialog):
            next(e for e in _find_widgets(dialog, Gtk.Entry)
                 if e.get_placeholder_text() == 'New task name').set_text('Correct figures')
            _find_widgets(dialog, Gtk.CheckButton)[0].set_active(False)
            _find_widgets(dialog, Gtk.SpinButton)[0].set_value(17)
            return Gtk.ResponseType.OK

        with patch.object(Gtk.Dialog, 'run', choose):
            win.switch_btn.clicked()
        self.flush()
        self.assertEqual(self.app.state['task'], 'Correct figures')
        self.assertEqual(self.app.remaining_seconds(), 17 * 60)
        self.assertEqual(len(worklog.list_work(self.db)), 2)

    def test_clear_reminder_undo_holds_elapsed_automatic_start(self):
        win = self.window()
        wid = self.task()
        key = worklog.book(self.db, wid, self.stamp + 300, True)
        Gtk = desk.Gtk
        with patch.object(Gtk.Dialog, 'run', return_value=Gtk.ResponseType.REJECT):
            win._reminder_dialog(worklog.get(self.db, wid))
        self.assertFalse(worklog.pending_for(self.db, wid))
        self.clock.return_value += 305
        self.assertTrue(win.undo_edit())
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'held')

    def test_editing_schedule_keeps_unsaved_preferences_and_rule(self):
        win = self.window()
        win._refresh_rules()
        win.daily_goal_spin.set_value(180)
        win._rule_entries['allowed_sites'].set_text('example.edu')
        self.app.cfg['quiet_popups'] = False
        win._refresh_rules()
        self.assertEqual(win.daily_goal_spin.get_value_as_int(), 180)
        self.assertEqual(win._rule_entries['allowed_sites'].get_text(), 'example.edu')
        self.assertFalse(win.quiet_chk.get_active())

    def test_tasks_keep_control_focus_and_refresh_duration(self):
        from test_ui_smoke import _find_widgets
        win = self.window()
        first = self.task('Lab')
        self.task('Lab')
        win.notebook.set_current_page(8)
        page = win.tasks_page
        page._set_status('open')
        control = next(button for button in _find_widgets(page, desk.Gtk.Button)
                       if getattr(button, '_task_control', None) == (first, 'Done'))
        control.grab_focus()
        page.refresh()
        self.assertEqual(win.get_focus()._task_control, (first, 'Done'))
        win.notebook.set_current_page(0)
        win._set_duration(45)
        win.notebook.set_current_page(8)
        self.assertIn('Quick start · 45 min', [b.get_label() for b in _find_widgets(page, desk.Gtk.Button)])

    def test_reminder_display_time_is_independent_of_timer_minutes(self):
        key = worklog.book(self.db, self.task(), self.stamp + 600, False, minutes=120)
        self.app._offer(worklog.appointment(self.db, key), 'Ready?', duration=30)
        self.assertIn('120 min', self.popup.call_args.kwargs['detail'])
        self.assertEqual(self.popup.call_args.args[3], 30)

    def test_manual_start_preserves_future_reminder_and_respects_rebooking(self):
        win = self.window()
        wid = self.task()
        key = worklog.book(self.db, wid, self.stamp + 3600, True, minutes=40)
        self.app.start(overrides={'work_id': wid})
        self.flush()
        restored = worklog.pending_for(self.db, wid)
        self.assertEqual((restored['key'], restored['automatic'], restored['minutes']), (key, 1, 40))
        self.assertEqual(self.app.state['phase'], 'focus')
        self.app.stop()
        self.app.start(overrides={'work_id': wid})
        self.flush()
        other = worklog.book(self.db, wid, self.stamp + 7200, False)
        win.undo_edit()
        self.assertEqual(worklog.pending_for(self.db, wid)['key'], other)

    def test_obsolete_offer_cannot_open_resource_or_change_reminder(self):
        slot = dict(days=[self.now.weekday()], time='09:02', task='Lab', automatic=False,
                    resource='https://example.org')
        self.app.cfg['schedule'] = [slot]
        key = self.app.slot_key(self.now.date(), slot)
        appt = self.app.prepare_slot(key, slot)
        self.app._offer(appt, 'Ready?')
        actions = dict(self.popup.call_args.args[2])
        slot['enabled'] = False
        with patch.object(self.app, 'open_resource') as launch:
            actions['Open work']()
            launch.assert_not_called()
        self.assertFalse(self.app.starting)
        slot['enabled'] = True
        self.app.schedule_action(key, 'snoozed')
        actions['Skip']()
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'snoozed')

    def test_launcher_filters_skipped_occurrences_and_switches_by_id(self):
        import ui
        win = self.window()
        first = self.task('Lab')
        second = self.task('Lab')
        generated = worklog.create(self.db, 'Lab', 'research', source='schedule')
        key = worklog.book(self.db, generated, self.stamp, False)
        self.app.schedule_action(key, 'skipped')
        items = ui.palette_items(self.db, 'Lab')
        self.assertNotIn(generated, [i['work_id'] for i in items])
        target = next(i for i in items if i['work_id'] == second)
        self.launch(first)
        with patch.object(win, '_switch_task') as switch:
            win._execute_palette_item(target)
            switch.assert_called_once_with(selected_id=second)
        self.app.finish_early(take_break=True)
        win.break_note.set_text('Resume proof')
        win._execute_palette_item(target)
        self.flush()
        self.assertEqual(self.app.state['work_id'], second)
        self.assertEqual(worklog.get(self.db, first)['action'], 'Resume proof')

    def test_launcher_searches_beyond_initial_page_without_reloading_catalog(self):
        import ui
        from test_ui_smoke import _find_widgets
        win = self.window()
        for i in range(55):
            self.task(f'Report {i}')
        with patch.object(ui, 'palette_items', wraps=ui.palette_items) as collect:
            win.open_palette()
            dialog = win._palette_dialog
            try:
                entry = _find_widgets(dialog, desk.Gtk.Entry)[0]
                rows = _find_widgets(dialog, desk.Gtk.ListBox)[0]
                self.assertLess(len(rows.get_children()), 55)
                entry.set_text('Report')
                entry.set_text('Report 0')
                self.assertEqual(collect.call_count, 1)
                # Report 10, 20 etc. also match. The exact title must win.
                selected = rows.get_selected_row()
                self.assertIn('Report 0', [label.get_text() for label in _find_widgets(selected, desk.Gtk.Label)])
            finally:
                dialog.destroy()

    def test_natural_short_timer_returns_without_forced_rest(self):
        self.app.start(overrides={'work_id': self.task(), 'minutes': 5}, sync=True)
        self.clock.return_value += 300
        self.app.last_tick = self.clock.return_value - 1
        self.case.guard_end = 0
        self.app.step()
        self.assertFalse(self.app.state)
        self.assertEqual(self.app.recent_finish['elapsed'], 300)
        self.assertEqual(core.recent_sessions(self.db)[0]['status'], 'completed')
        self.app.take_recent_break()
        self.assertEqual(self.app.state['phase'], 'break')

    def test_draft_recovery_keeps_identity_and_discards_after_start(self):
        win = self.window()
        wid = self.task(action='Check setup')
        win._select_work(worklog.get(self.db, wid))
        win.goal_entry.set_text('Write conclusion')
        win.first_entry.set_text('Check the figures')
        win._set_duration(35)
        win.destroy()
        self.app.window = None
        restored = self.window()
        self.assertTrue(restored.draft_row.get_visible())
        restored.draft_row.get_children()[1].clicked()
        self.assertEqual(restored.selected_work, wid)
        self.assertEqual(restored.first_entry.get_text(), 'Check the figures')
        self.assertEqual(restored.selected_minutes, 35)
        restored.start_btn.clicked()
        self.flush()
        self.assertEqual(worklog.get(self.db, wid)['task'], 'Write conclusion')
        self.assertFalse(self.db.execute('SELECT * FROM focus_draft').fetchall())

    def test_start_anyway_from_next_up_during_personal_break(self):
        wid = self.task()
        agenda.save_block(self.db, self.now.date(), 'Walk', '08:50', 30, 'break')
        now = self.now

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(now.timestamp(), tz)

        with patch('datetime.datetime', Clock):
            win = self.window()
            win.refresh_all()
            button = win._suggestion_buttons[0]
            self.assertTrue(button.get_visible())
            self.assertIn('Start anyway', button.get_label())
            self.assertEqual(win._study_plan(Clock.now())['break_notice'], 'Walk until 09:20')
            button.clicked()
            self.flush()
            self.assertEqual(self.app.state['work_id'], wid)
            self.assertEqual(agenda.quiet_at(self.db, now), 'Walk')

    def test_meal_controls_and_fit_reason(self):
        win = self.window()
        win._refresh_rules()
        lunch, begin, end = win.meal_controls['Lunch']
        begin.set_text('09:15')
        end.set_text('09:45')
        win.meal_controls['Snacks'][0].set_active(False)
        win._save_behavior_settings()
        meals = self.app.cfg['meals']
        self.assertIsNone(meals['Snacks'])
        window = planning.suggestion_window(self.db, self.now, meals=meals)
        minutes, reason = worklog.suggestion_fit({}, window, 45, self.now)
        self.assertEqual(minutes, 15)
        self.assertIn('Lunch', reason)
        self.assertEqual(planning.build_plan(self.db, self.now, meals=meals)['free_minutes'], 15)
        lunch.set_active(False)
        self.assertIsNone(planning.suggestion_window(self.db, self.now, meals=win._meal_values()))

    def test_archive_preserves_history_and_hides_reminders(self):
        import ui
        win = self.window()
        wid = self.task('Dormant', action='Do research')
        key = worklog.book(self.db, wid, self.stamp + 900, True)
        win.archive_task(wid)
        self.assertFalse(worklog.pending_for(self.db, wid))
        self.assertFalse(self.app._eligible_work(wid))
        self.assertFalse(ui.palette_items(self.db, 'Dormant'))
        self.assertFalse(worklog.next_up(self.db, now=self.now, ready_only=True))
        self.assertEqual(academics.list_tasks(self.db, archived=True)[0]['id'], wid)
        win.undo_edit()
        self.assertEqual(worklog.pending_for(self.db, wid)['key'], key)
        win.archive_task(wid)
        win.archive_task(wid, False)
        self.assertEqual(worklog.get(self.db, wid)['action'], 'Do research')
        self.assertIsNone(worklog.pending_for(self.db, wid))

    def test_multiple_reminders_share_a_single_actionable_popup(self):
        keys = [worklog.book(self.db, self.task(title), self.stamp, False) for title in ('One', 'Two')]
        self.app.schedule(self.now, 1)
        self.popup.assert_called_once()
        self.assertIn('View all 2', dict(self.popup.call_args.args[2]))
        self.assertEqual({worklog.appointment(self.db, k)['decision'] for k in keys}, {'held', 'offered'})

    def test_waiting_does_not_save_a_suggestion_or_hide_work_on_failed_stop(self):
        from test_ui_smoke import _find_widgets
        win = self.window()
        wid = self.task('Read TCP paper', action='Start with figure 1')
        self.launch(wid)
        win.make_smaller()
        win.active_note_entry.set_text('Unconfirmed suggestion')
        Gtk = desk.Gtk
        def enter_reason(dialog):
            _find_widgets(dialog, Gtk.Entry)[0].set_text('Lab partner')
            return Gtk.ResponseType.OK
        with patch.object(Gtk.Dialog, 'run', enter_reason):
            with patch.object(self.app, '_guard', side_effect=OSError('offline')):
                win._prompt_waiting_on()
            self.assertFalse(worklog.get(self.db, wid)['waiting_on'])
            self.assertEqual(self.app.state['phase'], 'focus')
            win._prompt_waiting_on()
        self.assertFalse(self.app.state)
        self.assertEqual(worklog.get(self.db, wid)['action'], 'Start with figure 1')
        self.assertEqual(worklog.get(self.db, wid)['waiting_on'], 'Lab partner')
        win.undo_edit()
        self.assertFalse(worklog.get(self.db, wid)['waiting_on'])

    def test_mode_selector_and_smaller_action_undo(self):
        win = self.window()
        with patch.object(self.app, '_closed_ready', return_value=False):
            win.prof_btns['closed'].clicked()
            self.assertTrue(win.mode_setup.get_visible())
            self.assertFalse(win.prof_btns['research'].get_active())
            win.prof_btns['research'].clicked()
            self.assertFalse(win.mode_setup.get_visible())
        self.launch(self.task(action='Read chapter'))
        win.make_smaller()
        win.active_note_entry.set_text('Discard me')
        win._cancel_smaller()
        win.make_smaller()
        self.assertNotEqual(win.active_note_entry.get_text(), 'Discard me')
        win.active_note_entry.set_text('Read abstract')
        win._save_active_note()
        self.assertEqual(self.app.cue(), 'Read abstract')
        win.undo_edit()
        self.assertEqual(self.app.cue(), 'Read chapter')

    def test_waiting_from_tasks_preserves_step_and_leaves_other_timer_running(self):
        from test_ui_smoke import _find_widgets
        win = self.window()
        wid = self.task('Lab report', action='Check tables')
        live = self.launch(self.task('Writing'))
        Gtk = desk.Gtk

        def record(dialog):
            reason, step = _find_widgets(dialog, Gtk.Entry)
            reason.set_text('Results')
            step.set_text('Recalculate average')
            return Gtk.ResponseType.OK

        with patch.object(Gtk.Dialog, 'run', record):
            win._prompt_waiting_on(wid)
        self.assertEqual(self.app.state['start'], live)
        self.assertEqual(worklog.get(self.db, wid)['action'], 'Recalculate average')
        win.complete_task(wid)
        self.app.update_work(wid, outcome='')
        self.assertFalse(worklog.get(self.db, wid)['waiting_on'])

    def test_phase3_day_plan_uses_class_buffers_and_skip_dates(self):
        day = self.now.date()
        tomorrow = day + dt.timedelta(days=1)
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218')
        academics.save_slot(self.db, cid, day.weekday(), '09:30', '10:45')
        routine = agenda.save_block(self.db, day, 'CP', '11:00', 45, 'focus', range(7))
        agenda.save_block(self.db, day, 'Tea', '11:30', 10, 'break', range(7))
        events = agenda.day_events(self.db, day, self.app.cfg, self.now)
        self.assertTrue(any(e['kind'] == 'meal' for e in events))
        self.assertEqual({e['title'] for e in events if e['conflict']}, {'CP', 'Tea'})
        gaps = agenda.open_times(day, events, self.now)
        self.assertEqual(gaps[0][1], self.now + dt.timedelta(minutes=30-academics.CLASS_BUFFER_MINUTES))
        self.assertFalse(self.db.execute('SELECT * FROM appointments').fetchone())
        conflict = agenda.first_conflict(self.db, self.app.cfg, {}, self.now + dt.timedelta(days=1, minutes=15),
                                         15, range(7))
        self.assertEqual(conflict['title'], 'CS 218')
        with self.db:
            agenda.remove_block(self.db, routine, day)
        self.assertFalse(agenda.focus_slots(self.db, day))
        self.assertEqual(agenda.focus_slots(self.db, tomorrow)[0]['minutes'], 45)
        with self.db:
            agenda.remove_block(self.db, routine, tomorrow, series=True)
        self.assertFalse(agenda.focus_slots(self.db, tomorrow))

    def test_phase3_day_reminder_and_quiet_block(self):
        day = self.now.date()
        agenda.save_block(self.db, day, 'CP', '09:00', 35, 'focus', [day.weekday()])
        self.app.schedule(self.now, 1)
        self.popup.assert_called_once()
        events = agenda.day_events(self.db, day, self.app.cfg, self.now)
        cp, = [e for e in events if e['title'] == 'CP']
        self.assertEqual(cp['appointment']['minutes'], 35)
        win = self.window()
        win.day_page.act(cp, 'skipped')
        self.assertEqual(worklog.appointment(self.db, cp['appointment']['key'])['decision'], 'skipped')
        agenda.save_block(self.db, day, 'Lab meeting', '09:15', 30, 'fixed')
        self.assertEqual(agenda.quiet_at(self.db, self.now + dt.timedelta(minutes=20)), 'Lab meeting')
        self.assertEqual(planning.suggestion_window(self.db, self.now)['available_minutes'], 15)
        key = worklog.book(self.db, self.task(), self.stamp + 1200, True)
        self.clock.return_value += 1200
        self.app.schedule(self.now + dt.timedelta(minutes=20), 1)
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'held')
        self.assertFalse(self.app.state)

    def test_phase3_multiple_drafts(self):
        w = self.window()
        wid = self.task()
        w._select_work(worklog.get(self.db, wid))
        w.first_entry.set_text('First draft')
        w._new_result()
        w.goal_entry.set_text('Another task')
        w._new_result()
        self.assertEqual(len(w.draft_choice.get_model()), 2)
        w.draft_choice.set_active(1)
        w._restore_draft()
        self.assertEqual(w.selected_work, wid)
        self.assertEqual(w.first_entry.get_text(), 'First draft')
        w.preserve_ready_form(True)
        w._restore_draft()
        self.assertIsNone(w.selected_work)
        self.assertEqual(w.goal_entry.get_text(), 'Another task')

    def test_phase3_switch_and_list_edit(self):
        from test_ui_smoke import _find_widgets
        w = self.window()
        a = self.task(action='Read data')
        b = self.task(action='Run tests')
        page = w.tasks_page
        page._set_status('open')
        row = page._task_rows[a][1]
        worklog.update(self.db, b, action='Plot results')
        page.refresh()
        self.assertIs(row, page._task_rows[a][1])
        self.launch(self.task('Other'))
        self.clock.return_value += 90

        def choose(dialog):
            _find_widgets(dialog, desk.Gtk.SearchEntry)[0].set_text('lab plot')
            select = _find_widgets(dialog, desk.Gtk.ComboBoxText)[0]
            self.assertEqual(select.get_active_id(), str(b))
            return desk.Gtk.ResponseType.OK

        with patch.object(desk.Gtk.Dialog, 'run', choose):
            w._switch_task()
        self.flush()
        self.assertEqual(self.app.state['work_id'], b)

    def test_phase3_nearby_reminders(self):
        for seconds in (0, 30):
            worklog.book(self.db, self.task(), self.stamp + seconds, False)
        auto = worklog.book(self.db, self.task(), self.stamp + 35, True)
        self.app.schedule(self.now, 1)
        self.assertIn('View all 2', dict(self.popup.call_args.args[2]))
        self.assertEqual(worklog.appointment(self.db, auto)['decision'], 'planned')

    def test_phase3_move_one_day_without_moving_series(self):
        from test_ui_smoke import _find_widgets
        from date_time_ui import TimePicker
        win = self.window()
        win.nav_buttons[9].clicked()
        page = win.day_page
        page.navigate(1)
        day = page.day
        agenda.save_block(self.db, day, 'Practice', '10:00', 30, 'focus', range(7))
        block, = agenda.blocks_on(self.db, day)

        def move(dialog):
            _find_widgets(dialog, TimePicker)[0].set_text('11:00')
            return desk.Gtk.ResponseType.OK

        with patch.object(desk.Gtk.Dialog, 'run', move):
            page.edit(block=block, single=True)
        events = agenda.day_events(self.db, day, self.app.cfg)
        event, = [e for e in events if e['kind'] == 'focus']
        self.assertEqual(event['start'].hour, 11)
        self.assertEqual(agenda.focus_slots(self.db, day + dt.timedelta(days=1))[0]['time'], '10:00')
        wid = self.task('Personal')
        due = dt.datetime.combine(day, dt.time(10, 0))
        key = worklog.book(self.db, wid, int(due.timestamp()), False, minutes=30)
        agenda.save_block(self.db, day, 'Away', '08:00', 14 * 60, 'fixed')
        reminder, = [e for e in agenda.day_events(self.db, day, self.app.cfg)
                     if (e.get('appointment') or {}).get('key') == key]
        expected = agenda.move_options(self.db, self.app.cfg, self.app.state, reminder)
        self.assertGreater(len(expected), 1)
        with patch.object(desk.Gtk.Dialog, 'run', side_effect=[2, desk.Gtk.ResponseType.OK]):
            page.move(reminder)
        self.assertEqual(dt.datetime.fromtimestamp(worklog.pending_for(self.db, wid)['due']), expected[1])
        self.assertEqual(page.day, day + dt.timedelta(days=1))

    def test_phase4_sleep_meals_and_overrides(self):
        day = self.now.date()
        cfg = self.app.cfg
        default = dict(wake='07:00', bed='00:30', breaks={'Breakfast': ['08:00', '08:30']})
        custom = dict(wake='09:30', bed='23:30', breaks={'Dinner': ['20:00', '21:00']})
        cfg['routine'] = settings = {'usual': default, 'weekend': dict(custom, wake='10:00'), str(day): custom}
        routines.validate(settings)
        self.assertEqual(routines.profile(settings, day), custom)
        self.assertEqual(routines.profile(settings, day+dt.timedelta(days=7))['wake'],
                         '10:00' if day.weekday() >= 5 else '07:00')
        self.assertEqual(routines.quiet_at(settings, self.now), 'Sleep')
        self.assertEqual(planning.suggestion_window(self.db, self.now, routine=settings)['ends_at'], '09:30')
        self.task()
        plan = planning.build_plan(self.db, self.now, routine=settings)
        self.assertEqual(plan['free_minutes'], 0)
        self.assertEqual(plan['blocks'][0]['start'].time(), dt.time(9, 30))
        events = agenda.day_events(self.db, day, cfg, self.now)
        gaps = agenda.open_times(day, events, self.now, settings)
        self.assertEqual(gaps[0], (self.now.replace(minute=30), self.now.replace(hour=20)))
        self.assertFalse(any(e['title'] == 'Lunch' for e in events))
        key = worklog.book(self.db, self.task(), self.stamp, True)
        self.app.schedule(self.now, 1)
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'held')
        self.assertFalse(self.app.state)
        self.popup.assert_not_called()
        with self.assertRaises(ValueError):
            routines.validate({'usual': dict(default, breaks={'Dinner': ['23:45', '01:00']})})

    def test_phase4_overnight_and_alternate_time(self):
        day = self.now.date()
        cfg = self.app.cfg
        cfg['routine'] = settings = {'usual': dict(wake='07:30', bed='00:30', breaks={})}
        when = self.now.replace(hour=23, minute=45)
        tomorrow = day + dt.timedelta(days=1)
        self.assertEqual(planning.suggestion_window(self.db, when, routine=settings)['available_minutes'], 45)
        self.assertEqual(agenda.first_conflict(self.db, cfg, {}, when, 60, [])['title'], 'Sleep')
        agenda.save_block(self.db, day, 'Proof', '23:45', 60, 'focus')
        events = agenda.day_events(self.db, tomorrow, cfg, when)
        proof, = [e for e in events if e['title'] == 'Proof']
        self.assertTrue(proof['continued'] and proof['conflict'])
        self.assertEqual(proof['end'].time(), dt.time(0, 45))
        events = agenda.day_events(self.db, day, cfg, self.now)
        task, = [e for e in events if e['title'] == 'Proof']
        self.assertTrue(task['conflict'])
        self.assertEqual(agenda.blocks_on(self.db, day)[0]['clock'], '23:45')
        opts = agenda.move_options(self.db, cfg, {}, task, self.now)
        self.assertEqual(opts[0].time(), dt.time(23))
        self.assertGreater(len(opts), 1)
        self.assertEqual(len(opts), len(set(opts)))
        self.assertTrue(all(o.date() == day for o in opts))
        # Full day rolls to tomorrow while excluding only the original spill.
        settings[str(day)] = dict(wake='07:30', bed='02:00', breaks={})
        agenda.save_block(self.db, day, 'Busy', '09:00', 15 * 60, 'fixed')
        rolled = agenda.move_options(self.db, cfg, {}, task, self.now)
        self.assertEqual(rolled[0], dt.datetime.combine(tomorrow, dt.time()))
        self.assertTrue(all(o.date() == tomorrow for o in rolled))
        live = {'phase': 'focus', 'task': 'Late', 'end': int(dt.datetime.combine(tomorrow, dt.time(0, 30)).timestamp())}
        cid = academics.save_course(self.db, 'Math')
        academics.save_slot(self.db, cid, tomorrow.weekday(), '01:30', '02:00')
        agenda.save_block(self.db, tomorrow, 'Drill', '07:30', 60, 'focus', range(7))
        agenda.save_block(self.db, day, 'Daily', '08:30', 60, 'focus', range(7))
        daily, = [e for e in agenda.day_events(self.db, day, cfg, when) if e['title'] == 'Daily']
        nxt = agenda.move_options(self.db, cfg, live, daily, when)
        self.assertEqual(nxt[0], dt.datetime.combine(tomorrow, dt.time(9, 30)))
        sub = dict(live, end=live['end'] + 15)
        short = dict(task, until=task['start'] + dt.timedelta(minutes=30))
        rounded = agenda.move_options(self.db, cfg, sub, short, when)
        self.assertEqual(rounded[0], dt.datetime.combine(tomorrow, dt.time(0, 31)))
        self.assertTrue(all(t.second == 0 and t.microsecond == 0 for t in rounded))
        self.assertIsNone(agenda.first_conflict(
            self.db, cfg, {}, dt.datetime.combine(tomorrow, dt.time(0, 0)), 60, [], task['block']['id'], day))
        self.assertEqual(agenda.first_conflict(
            self.db, cfg, {}, dt.datetime.combine(tomorrow, dt.time(8, 30)), 60, [], daily['block']['id'], day)['title'], 'Daily')

    def test_phase4_goal_link_replaces_prompt_and_counts_minutes(self):
        day = self.now.date()
        gid = goals.save(self.db, 'CP', 'daily', 'minutes', 10, reminder='09:00')
        agenda.save_block(self.db, day, 'Solve B', '09:00', 45, 'focus', range(7), goal_id=gid)
        self.assertFalse(goals.reminder_slots(self.db, self.now))
        self.app.schedule(self.now, 1)
        self.popup.assert_called_once()
        event, = [e for e in agenda.day_events(self.db, day, self.app.cfg, self.now) if e['kind'] == 'focus']
        appt = event['appointment']
        self.assertEqual(appt['minutes'], 45)
        self.assertEqual(worklog.get(self.db, appt['work_id'])['goal_id'], gid)
        self.app.schedule_action(appt['key'], 'requested')
        self.flush()
        self.clock.return_value += 600
        later = self.now + dt.timedelta(minutes=10)
        self.assertTrue(goals.reports(self.db, later.timestamp())[0]['met'])
        self.assertEqual(agenda.focus_slots(self.db, day, later), [])
        self.assertTrue(agenda.focus_slots(self.db, day+dt.timedelta(days=1), later))

    def test_phase4_routine_editor_and_task_batches(self):
        import routine_ui
        from test_ui_smoke import _find_widgets
        w = self.window()
        day = self.now.date()

        def change(dialog):
            if dialog.get_title() == 'Review break times':
                self.assertIn('08:00–08:30 → 09:30–10:00',
                              [w.get_text() for w in _find_widgets(dialog, desk.Gtk.Label)])
                return desk.Gtk.ResponseType.OK
            usual, weekend, once = _find_widgets(dialog, routine_ui.Hours)
            usual.bed.set_text('00:45')
            usual.rows[1][0].set_active(True)
            weekend.enabled.set_active(True)
            weekend.bed.set_text('01:30')
            weekend.wake.set_text('09:30')
            once.enabled.set_active(True)
            once.wake.set_text('06:30')
            return desk.Gtk.ResponseType.OK

        with patch.object(desk.Gtk.Dialog, 'run', change):
            routine_ui.edit(w, day)
        saved = core.config(self.case.conf)['routine']
        self.assertEqual(saved['usual']['bed'], '00:45')
        self.assertEqual(saved['weekend']['bed'], '01:30')
        self.assertEqual(saved['weekend']['breaks']['Breakfast'], ['09:30', '10:00'])
        self.assertEqual(saved[str(day)]['wake'], '06:30')
        self.assertIn('Breakfast', saved[str(day)]['breaks'])
        for i in range(48):
            self.task(f'Lab {i:02d}')
        page = w.tasks_page
        page._set_status('open')
        self.assertEqual(len(page._task_rows), 40)
        page.load_more.clicked()
        self.assertEqual(len(page._task_rows), 48)
        page.search.set_text('Lab 00')
        page.refresh()
        self.assertEqual(len(page._task_rows), 1)

    def test_phase4_link_retires_existing_goal_preview_and_skip_stays_quiet(self):
        day = self.now.date()
        gid = goals.save(self.db, 'Practice', 'daily', 'minutes', 30, reminder='09:00', automatic=True)
        slot, = goals.reminder_slots(self.db, self.now)
        appt = self.app.prepare_slot(self.app.slot_key(day, slot), slot)
        block = agenda.save_block(self.db, day, 'CP', '11:00', 40, 'focus', range(7), goal_id=gid)
        self.assertEqual(worklog.appointment(self.db, appt['key'])['decision'], 'cancelled')
        with self.db:
            agenda.remove_block(self.db, block, day)
        self.assertFalse(goals.reminder_slots(self.db, self.now))
        self.assertFalse(agenda.focus_slots(self.db, day))

    def test_phase4_automatic_start_cannot_run_into_break(self):
        self.app.cfg['routine'] = {'usual': dict(wake='07:00', bed='23:30',
                                                 breaks={'Gym': ['09:15', '09:45']})}
        key = worklog.book(self.db, self.task(), self.stamp, True, minutes=30)
        self.app.schedule(self.now, 1)
        self.assertEqual(worklog.appointment(self.db, key)['decision'], 'held')
        self.assertFalse(self.app.state)
        self.popup.assert_not_called()

    def test_paused_live_focus_reserves_remaining_and_day_page(self):
        from test_ui_smoke import _find_widgets
        self.launch(self.task('Write proofs'))
        self.clock.return_value += 300
        self.assertTrue(self.app.pause_focus())
        later = self.now.replace(hour=14)
        self.clock.return_value = int(later.timestamp())
        events = agenda.day_events(self.db, later.date(), self.app.cfg, later, self.app.state)
        live, = [e for e in events if e['kind'] == 'live']
        self.assertEqual((live['title'], live['phase']), ('Write proofs', 'paused'))
        self.assertEqual((live['start'], live['end']), (later, later + dt.timedelta(minutes=20)))

        class LaterNow(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.combine(later.date(), later.time())

        with patch.object(agenda.dt, 'datetime', LaterNow):
            conflict = agenda.first_conflict(self.db, self.app.cfg, self.app.state,
                                             later + dt.timedelta(minutes=10), 15, [])
            self.assertEqual((conflict['kind'], conflict['phase']), ('live', 'paused'))
            page = self.window().day_page
            page.refresh()
            self.assertEqual(page.now_line.get_text().count('Write proofs'), 1)
            labels = [w.get_text() for w in _find_widgets(page.flow, desk.Gtk.Label)]
            self.assertIn('Paused', labels)
            self.assertNotIn('On break', labels)

    def test_switch_task_rejects_zero_remaining(self):
        first, second = self.task('First'), self.task('Second')
        start = self.launch(first)
        self.clock.return_value = self.app.state['end']
        self.assertFalse(self.app.switch_task(second, start))
        self.app.state.update(phase='paused', paused_at=self.app.state['end'])
        self.assertFalse(self.app.switch_task(second, start))
        self.assertFalse(self.app.switch_task(second, start, minutes=10))

    def test_reminder_dialog_tomorrow_preset_edits_before_save(self):
        from date_time_ui import DatePicker, TimePicker
        from test_ui_smoke import _find_widgets
        win, wid = self.window(), self.task('Slides')
        tomorrow = self.now.date() + dt.timedelta(days=1)

        def choose(dialog):
            next(b for b in _find_widgets(dialog, desk.Gtk.Button) if b.get_label() == 'Tomorrow morning').clicked()
            self.assertEqual(_find_widgets(dialog, DatePicker)[0].get_text(), tomorrow.isoformat())
            self.assertEqual(_find_widgets(dialog, TimePicker)[0].get_text(), '09:00')
            minutes = next(s for s in _find_widgets(dialog, desk.Gtk.SpinButton)
                           if s.get_accessible().get_name() == 'Reminder focus minutes')
            minutes.set_value(40)
            _find_widgets(dialog, desk.Gtk.CheckButton)[0].set_active(True)
            return desk.Gtk.ResponseType.OK

        with patch.object(desk.Gtk.Dialog, 'run', choose), patch.object(desk.Gtk.Dialog, 'response') as responded:
            win._reminder_dialog(worklog.get(self.db, wid))
        responded.assert_not_called()
        appt = worklog.pending_for(self.db, wid)
        self.assertEqual(dt.datetime.fromtimestamp(appt['due']), dt.datetime.combine(tomorrow, dt.time(9)))
        self.assertEqual((appt['minutes'], appt['automatic']), (40, 1))

    def test_reminder_pickers_fit_inside_editor(self):
        from date_time_ui import DatePicker, TimePicker
        from test_ui_smoke import _find_widgets
        win, wid = self.window(), self.task('Slides')
        from gi.repository import Gtk

        def inspect(dialog):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            for kind in (DatePicker, TimePicker):
                picker = _find_widgets(dialog, kind)[0]
                picker.menu.set_active(True)
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                popover = picker.popover
                self.assertTrue(popover.get_mapped())
                x, y = popover.translate_coordinates(dialog, 0, 0)
                self.assertGreaterEqual(x, 0)
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(x + popover.get_allocated_width(), dialog.get_allocated_width())
                self.assertLessEqual(y + popover.get_allocated_height(), dialog.get_allocated_height())
                picker.menu.set_active(False)
            return Gtk.ResponseType.CANCEL

        with patch.object(Gtk.Dialog, 'run', inspect):
            win._reminder_dialog(worklog.get(self.db, wid))

    def test_time_picker_spins_sync_apply_and_clear(self):
        from date_time_ui import TimePicker
        from test_ui_smoke import _find_widgets
        if not desk.Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        picker = TimePicker('07:45', optional=True)
        host = desk.Gtk.Window()
        self.addCleanup(host.destroy)
        host.add(picker)
        host.show_all()
        spins = _find_widgets(picker.popover, desk.Gtk.SpinButton)
        self.assertEqual([s.get_range() for s in spins], [(0, 23), (0, 59)])
        self.assertEqual([s.get_accessible().get_name() for s in spins], ['Time hour', 'Time minute'])
        picker.entry.set_text('13:27')
        picker.popover.show()
        self.assertEqual([s.get_value_as_int() for s in spins], [13, 27])
        spins[0].set_value(21)
        spins[1].set_value(43)
        buttons = {b.get_label(): b for b in _find_widgets(picker.popover, desk.Gtk.Button)}
        buttons['Use selected time'].clicked()
        self.assertEqual(picker.get_text(), '21:43')
        buttons['Clear'].clicked()
        self.assertEqual(picker.get_text(), '')

    def test_routine_weekend_conflict_tab_and_custom_title_copy(self):
        import routine_ui
        from test_ui_smoke import _find_widgets
        win = self.window()
        self.app.cfg['routine'] = {'usual': {'wake': '08:00', 'bed': '23:00', 'breaks': {'Gym': ['17:00', '18:00']}}}
        steps = []

        def drive(dialog):
            usual, weekend, _ = _find_widgets(dialog, routine_ui.Hours)
            book = _find_widgets(dialog, desk.Gtk.Notebook)[0]
            warn = next(w for w in _find_widgets(dialog, desk.Gtk.Label) if w.get_style_context().has_class('fd-badge-warn'))
            steps.append(len(steps))
            if steps[-1] == 0:
                self.assertFalse(warn.get_visible())
                usual.rows[-1][1].set_text('Swimming')
                weekend.enabled.set_active(True)
                self.assertEqual(weekend.rows[-1][1].get_text(), 'Swimming')
                usual.bed.set_text('07:30')
                weekend.wake.set_text('07:00')
                return desk.Gtk.ResponseType.OK
            self.assertEqual((warn.get_visible(), book.get_current_page()), (True, 1))
            return desk.Gtk.ResponseType.CANCEL

        with patch.object(desk.Gtk.Dialog, 'run', drive):
            routine_ui.edit(win, self.now.date())
        self.assertEqual(steps, [0, 1])

    def test_timetable_focus_occurrence_duplicate_stale_notes_and_undo(self):
        import academics_ui
        win = self.window()
        page = win.timetable_page
        today = self.now.date()
        target_day = today - dt.timedelta(days=8)
        prior_day = today - dt.timedelta(days=10)
        cid = academics.save_course(
            self.db, 'Algorithms', code='CS 218', target_attendance=75,
            start_day=(today - dt.timedelta(days=30)).isoformat(), today=today,
        )
        prior_ovr = academics.add_extra_class(self.db, cid, prior_day.isoformat(), '09:00', '10:00')
        academics.mark_attendance(self.db, cid, prior_day.isoformat(), '09:00', '10:00', status='Absent', override_id=prior_ovr)
        ovr1 = academics.add_extra_class(self.db, cid, target_day.isoformat(), '09:00', '10:00', note='First copy')
        academics.mark_attendance(self.db, cid, target_day.isoformat(), '09:00', '10:00', status='Present', note='First copy', override_id=ovr1)
        ovr2 = academics.add_extra_class(self.db, cid, target_day.isoformat(), '09:00', '10:00', note='Second copy')
        reg_sid = academics.save_slot(
            self.db, cid, target_day.weekday(), '14:00', '15:00',
            effective_from=target_day.isoformat(), effective_until=target_day.isoformat(),
        )
        with self.db:
            self.db.execute(
                """INSERT INTO class_overrides
                   (course_id, slot_id, day, start_time, end_time, kind, room, status, note)
                   VALUES (?,?,?,?,?,?,'','cancelled','Holiday')""",
                (cid, reg_sid, target_day.isoformat(), '14:00', '15:00', 'Lecture'),
            )

        att = academics.workload_radar(self.db, now=self.now)['attendance_watch'][0]
        self.assertEqual((att['target_kind'], att['unmarked']), ('unmarked', 1))
        self.assertEqual(att['target_occurrence']['override_id'], ovr2)
        self.assertIn('Attend next 2 classes', academics_ui.attendance_margin(att))

        def settle():
            while desk.Gtk.events_pending():
                desk.Gtk.main_iteration_do(False)

        page.review_unmarked()
        settle()
        self.assertEqual((page.week_offset, page.unmarked_expanded), (0, True))

        self.assertTrue(page.focus_occurrence(att['target_key']))
        settle()
        self.assertEqual(win.notebook.get_current_page(), 6)
        self.assertLess(page.week_offset, 0)
        self.assertIn(att['target_key'], page._tiles)
        self.assertIs(win.get_focus(), page._tiles[att['target_key']])

        def by_identity():
            return {(o['slot_id'], o['override_id']): o for o in academics.day_classes(self.db, target_day, include_cancelled=True)}

        # Mark and undo on the duplicate extra class preserves its note and leaves its sibling untouched.
        occ2 = by_identity()[(None, ovr2)]
        page._toggle_status(occ2, 'Present')
        settle()
        marked = by_identity()
        self.assertEqual((marked[(None, ovr2)]['attendance_status'], marked[(None, ovr2)]['attendance_note']), ('Present', 'Second copy'))
        self.assertTrue(page.undo_attendance())
        settle()
        after_undo = by_identity()
        self.assertEqual((after_undo[(None, ovr2)]['attendance_status'], after_undo[(None, ovr2)]['attendance_note']), ('', 'Second copy'))
        self.assertEqual((after_undo[(None, ovr1)]['attendance_status'], after_undo[(None, ovr1)]['attendance_note']), ('Present', 'First copy'))

        # Unmark and undo on the already-marked sibling restores status and note.
        page._toggle_status(after_undo[(None, ovr1)], 'Present')
        settle()
        self.assertEqual(by_identity()[(None, ovr1)]['attendance_status'], '')
        self.assertTrue(page.undo_attendance())
        settle()
        self.assertEqual((by_identity()[(None, ovr1)]['attendance_status'], by_identity()[(None, ovr1)]['attendance_note']), ('Present', 'First copy'))

        # Clearing and undoing a class_overrides-only cancellation preserves cancel_note.
        occ_reg = by_identity()[(reg_sid, None)]
        self.assertEqual((occ_reg['cancelled'], occ_reg['attendance_note'], occ_reg['cancel_note']), (True, '', 'Holiday'))
        page._toggle_status(occ_reg, 'Cancelled')
        settle()
        self.assertFalse(by_identity()[(reg_sid, None)]['cancelled'])
        self.assertTrue(page.undo_attendance())
        settle()
        restored_reg = by_identity()[(reg_sid, None)]
        self.assertEqual((restored_reg['cancelled'], restored_reg['cancel_note']), (True, 'Holiday'))

        # Stale, cancelled, and malformed targets fail safely without changing page or week.
        cancelled_key = academics.occurrence_key(restored_reg)
        academics.remove_override(self.db, ovr2)
        prev_offset = page.week_offset
        win.notebook.set_current_page(0)
        settle()
        with patch.object(win, 'feedback') as fb:
            self.assertFalse(page.focus_occurrence(att['target_key']))
            self.assertFalse(page.focus_occurrence(cancelled_key))
            self.assertFalse(page.focus_occurrence(None))
            self.assertFalse(page.focus_occurrence({}))
            self.assertEqual(fb.call_count, 4)
        self.assertEqual((win.notebook.get_current_page(), page.week_offset), (0, prev_offset))

    def test_next_up_uses_configured_plan_options_and_keeps_manual_order(self):
        from test_ui_smoke import _find_widgets
        self.app.cfg.update(minutes=25, daily_goal_minutes=60, break_minutes=5,
                            schedule=[], routine={})
        due = int(self.now.replace(hour=12).timestamp())
        alpha = self.task('Alpha', due_at=due, estimate_minutes=50)
        zeta = self.task('Zeta', due_at=due, estimate_minutes=90)
        expected_opts = {
            'minutes': 25, 'daily_minutes': 60, 'break_minutes': 5,
            'schedule': [], 'meals': self.app.cfg.get('meals'), 'routine': {},
        }
        self.assertEqual(planning.options_from_config(self.app.cfg), expected_opts)

        class FixedNow(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.combine(self.now.date(), self.now.time())

        def row_titles(box):
            rows = [w for w in _find_widgets(box, desk.Gtk.Box)
                    if 'fd-row' in w.get_style_context().list_classes()]
            return [
                [lbl.get_text() for lbl in _find_widgets(row, desk.Gtk.Label)
                 if 'fd-goal-line' in lbl.get_style_context().list_classes()][0]
                for row in rows
            ]

        with patch.object(desk.dt, 'datetime', FixedNow):
            now = FixedNow.now()
            self.assertEqual(
                [item['title'] for item in worklog.next_up(self.db, now=now, ready_only=True)],
                ['Alpha', 'Zeta'],
            )
            self.assertEqual(
                [item['title'] for item in worklog.next_up(
                    self.db, now=now, ready_only=True, **expected_opts)],
                ['Zeta', 'Alpha'],
            )

            win = self.window()
            win.plan_expand.set_expanded(True)
            win.refresh_all()
            self.assertEqual(row_titles(win.next_up_box), ['Zeta', 'Alpha'])
            self.assertEqual(row_titles(win.plan_box)[0], 'Zeta')
            self.assertTrue(any('30 min short' in lbl.get_text()
                                for lbl in _find_widgets(win.plan_box, desk.Gtk.Label)))

            # Editing Zeta so both fit in the 60-min cap restores tie-break order in both views.
            self.app.update_work(zeta, estimate_minutes=40)
            win.refresh_all()
            self.assertEqual(row_titles(win.next_up_box), ['Alpha', 'Zeta'])
            self.assertEqual(row_titles(win.plan_box)[0], 'Alpha')

            # Restoring Zeta's shortfall switches both back, then manual order overrides Next Up.
            self.app.update_work(zeta, estimate_minutes=90)
            win.refresh_all()
            self.assertEqual(row_titles(win.next_up_box), ['Zeta', 'Alpha'])
            self.assertEqual(row_titles(win.plan_box)[0], 'Zeta')
            self.assertTrue(win._move_next_up(('work', alpha), ('work', zeta)))
            win.refresh_all()
            self.assertEqual(row_titles(win.next_up_box), ['Alpha', 'Zeta'])
            self.assertEqual(row_titles(win.plan_box)[0], 'Zeta')

            # Completing Alpha removes it from both views and leaves Zeta first.
            win.complete_task(alpha)
            self.assertEqual(row_titles(win.next_up_box), ['Zeta'])
            self.assertEqual(row_titles(win.plan_box)[0], 'Zeta')
            self.assertFalse(any(t == 'Alpha' for t in row_titles(win.plan_box)))

    def test_morning_priority_preserves_draft_and_shows_upcoming(self):
        from test_ui_smoke import _find_widgets
        now_ts = int(self.now.timestamp())
        ready_wid = self.task('Ranked ready', action='Open notes', due_at=now_ts + 3600)
        due_wid = self.task('Due commitment', action='Submit PDF')
        worklog.book(self.db, due_wid, now_ts - 120, False)
        interrupted_wid = self.task('Interrupted work', action='Finish proof')
        future_wid = self.task('Later reminder', action='Read ch 2')
        worklog.book(self.db, future_wid, now_ts + 7200, False)

        class FixedNow(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.combine(self.now.date(), self.now.time())

        with patch.object(desk.dt, 'datetime', FixedNow):
            self.app.recovered_id = interrupted_wid
            win = self.window()
            self.assertIsNone(win.selected_work)
            self.assertEqual(win._focus_dashboard['featured']['work_id'], due_wid)
            worklog.clear_reminder(self.db, due_wid)
            worklog.update(self.db, due_wid, outcome='Done')
            win._refresh_today_card()
            self.assertEqual(win._focus_dashboard['featured']['work_id'], interrupted_wid)
            self.app.recovered_id = None
            win._refresh_today_card()
            self.assertEqual(win._focus_dashboard['featured']['work_id'], ready_wid)

            # Future reminder shows in the small Focus schedule (Later today), not duplicated in Next Up.
            win._refresh_today_card()
        later_labels = [lbl.get_text() for lbl in _find_widgets(win.focus_later_box, desk.Gtk.Label)]
        nu_labels = [lbl.get_text() for lbl in _find_widgets(win.next_up_box, desk.Gtk.Label)]
        self.assertTrue(any('Later reminder' in t for t in later_labels))
        self.assertFalse(any(t.startswith('Upcoming · ') for t in nu_labels))
        self.assertFalse(any(i.get('work_id') == future_wid for i in win._suggestion_candidates))

        # Typed text and cursor/selection survive tab switch + minute tick + hidden refresh.
        win.goal_entry.set_text('My typed draft')
        win.goal_entry.select_region(3, 8)
        win._last_mode = 'hidden'
        win._refresh_hero_static()
        self.assertEqual(win.goal_entry.get_text(), 'My typed draft')
        self.assertEqual(win.goal_entry.get_selection_bounds(), (3, 8))

        # An explicit goal selection with no text also counts as a ready draft.
        import goal_ui
        gid = goals.save(self.db, 'Thesis', 'daily', 'minutes', 30)
        win._select_work(None)
        goal_ui.choices(win.goal_choice, self.db, gid)
        win._last_mode = 'hidden'
        win._refresh_hero_static()
        self.assertEqual(goal_ui.goal_id(win.goal_choice), gid)

    def test_temporary_short_starts_keep_usual_and_cli_default(self):
        from test_ui_smoke import _find_widgets
        self.app.cfg.update(minutes=25, profile='research', schedule=[], routine={})
        wid = self.task('Write summary', action='Draft intro', due_at=int(self.now.timestamp()) + 3600)
        win = self.window()
        win._set_duration(40)
        win._save_default_duration()
        win._refresh_today_card()
        # Next Up row shows task, step, protection profile, and actual duration.
        meta_labels = [lbl.get_text() for lbl in _find_widgets(win.next_up_box, desk.Gtk.Label)]
        self.assertTrue(any('Draft intro' in t and 'Research' in t for t in meta_labels))

        # Temporary timetable fit updates displayed duration but preserves CLI default & next ordinary start.
        win._apply_temporary_fit(15)
        self.assertEqual(win.selected_minutes, 15)
        self.assertEqual(win.start_btn.get_label(), 'Start untitled · 15 min')
        self.assertIn('Temporary 15 min timer', win.start_btn.get_tooltip_text())
        # Choosing New task during a temporary fit restores the ordinary duration.
        win._new_result()
        self.assertEqual(win.selected_minutes, 40)
        self.assertEqual(win.minutes_spin.get_value_as_int(), 40)
        win._apply_temporary_fit(15)
        self.assertEqual(win.start_btn.get_label(), 'Start untitled · 15 min')
        win.goal_entry.set_text('Quick fit task')
        win.selected_work = None
        win._on_start_clicked()
        self.flush()
        self.assertEqual(self.app.remaining_seconds(), 15 * 60)
        self.assertEqual(self.app.cfg['minutes'], 40)
        self.assertEqual(win.selected_minutes, 40)
        self.assertEqual(win.minutes_spin.get_value_as_int(), 40)
        self.app.stop()

        # The one-shot preset leaves usual duration and CLI default intact.
        win._set_duration(35)
        win._save_default_duration()
        win.goal_entry.set_text('Short task')
        win.selected_work = None
        win.preset_btns[10].clicked()
        self.assertFalse(self.app.state)
        win.start_btn.clicked()
        self.flush()
        self.assertEqual(self.app.remaining_seconds(), 10 * 60)
        self.assertEqual(self.app.cfg['minutes'], 35)
        self.assertEqual(win.selected_minutes, 35)
        self.app.stop()

        # Workspace launch is opt-in only and defaults to False.
        self.assertEqual(worklog.get(self.db, wid)['open_on_start'], 0)

    def test_unstuck_guards_work_id_session_and_preserves_cursor_selection(self):
        from test_ui_smoke import _find_widgets
        Gtk = desk.Gtk
        wid = self.task('Debug parser', action='Check line 12')
        other = self.task('Write tests', action='Add edge case')
        start = self.launch(wid)
        win = self.window()
        win.make_smaller()
        win.active_note_entry.set_text('Unsaved smaller step')
        win.active_note_entry.select_region(2, 7)

        # Tab switch + minute tick + cancelled Waiting on dialog preserve text & selection.
        win.notebook.set_current_page(8)
        win._display_minute -= 1
        win.tick_update()
        win.notebook.set_current_page(0)
        with patch.object(Gtk.Dialog, 'run', return_value=Gtk.ResponseType.CANCEL):
            win._prompt_waiting_on()
        self.assertTrue(win.note_row.get_visible())
        self.assertEqual(win.active_note_entry.get_text(), 'Unsaved smaller step')
        self.assertEqual(win.active_note_entry.get_selection_bounds(), (2, 7))

        # Guard _save_active_note by work_id even when start and carry_note match.
        self.app.state['work_id'] = other
        win._save_active_note()
        self.assertEqual(worklog.get(self.db, other)['action'], 'Add edge case')
        self.app.state['work_id'] = wid

        # Guard _switch_task by work_id even when start matches.
        def mutate_and_confirm(_dlg):
            self.app.state['work_id'] = other
            return Gtk.ResponseType.OK

        with patch.object(Gtk.Dialog, 'run', mutate_and_confirm):
            win._switch_task()
        self.assertEqual(self.app.state['start'], start)
        self.assertEqual(self.app.state['work_id'], other)
        self.app.state['work_id'] = wid

        # Guard _edit_session_dialog against concurrent session edits.
        sess = {'start': start, 'task': 'Debug parser', 'outcome': '', 'result': '', 'note': 'Check line 12', 'fatigue': 0}

        def edit_db_behind_dialog(_dlg):
            self.db.execute("UPDATE sessions SET note='Newer note' WHERE start=?", (start,))
            self.db.commit()
            return Gtk.ResponseType.OK

        with patch.object(Gtk.Dialog, 'run', edit_db_behind_dialog):
            win._edit_session_dialog(sess)
        self.assertEqual(self.db.execute('SELECT note FROM sessions WHERE start=?', (start,)).fetchone()[0], 'Newer note')

    def test_tomorrow_shows_existing_reminder_and_defaults_auto_off(self):
        from test_ui_smoke import _find_widgets
        Gtk = desk.Gtk
        wid = self.task('Submit lab', action='Upload PDF')
        old_due = int(self.now.timestamp()) - 60
        old_key = worklog.book(self.db, wid, old_due, True, minutes=30)
        win = self.window()
        win._apply_temporary_fit(12)
        seen = {}

        def inspect_and_save(dialog):
            seen['labels'] = [lbl.get_text() for lbl in _find_widgets(dialog, Gtk.Label)]
            checks = _find_widgets(dialog, Gtk.CheckButton)
            seen['auto_active'] = checks[0].get_active()
            seen['auto_label'] = checks[0].get_label()
            return Gtk.ResponseType.OK

        item = worklog.get(self.db, wid)
        with patch.object(Gtk.Dialog, 'run', inspect_and_save):
            win._work_dialog(item, plan=True, tomorrow=True)
        self.assertTrue(any('Existing reminder' in text and 'Automatic' in text for text in seen['labels']))
        self.assertFalse(seen['auto_active'])
        # Uses ordinary duration rather than temporary fit.
        self.assertEqual(seen['auto_label'], f'Start {self.app.cfg["minutes"]} min automatically')
        new_appt = worklog.pending_for(self.db, wid)
        self.assertNotEqual(new_appt['key'], old_key)
        self.assertFalse(new_appt['automatic'])
        self.assertEqual(new_appt['minutes'], self.app.cfg['minutes'])

        # Concurrent reminder replacement is rejected rather than overwritten.
        current = worklog.pending_for(self.db, wid)
        def rebook_behind_dialog(_dialog):
            worklog.book(self.db, wid, old_due + 10000, True, minutes=45)
            return Gtk.ResponseType.OK

        with patch.object(Gtk.Dialog, 'run', rebook_behind_dialog):
            win._work_dialog(worklog.get(self.db, wid), plan=True, tomorrow=True)
        after = worklog.pending_for(self.db, wid)
        self.assertNotEqual(after['key'], current['key'])
        self.assertEqual(after['minutes'], 45)
        self.assertTrue(after['automatic'])
