"""GTK UI tests for Focus dashboard (Ticket E)."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk

import academics
import agenda
import core
import desk
import goals
import planning
import ui
import worklog
from test_ui_smoke import FakeDesktop, _find_widgets


def _drain():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)


def _labels(container):
    return [w.get_text() for w in _find_widgets(container, Gtk.Label) if w.get_visible()]


def _buttons(container):
    return {w.get_label(): w for w in _find_widgets(container, Gtk.Button) if w.get_label() and w.get_visible()}


def _fixed_now(target):
    class FixedNow(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(target.year, target.month, target.day, target.hour, target.minute,
                       target.second, target.microsecond, tzinfo=tz)
    return FixedNow


class FocusDashboardUiTests(unittest.TestCase):
    def setUp(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'conf').mkdir(mode=0o700)
        core.write(root / 'conf/settings.json', core.BASE | {
            'schedule': [],
            'routine': {},
            'minutes': 15,
            'break_minutes': 5,
            'daily_goal_minutes': 120,
            'hide_on_focus_start': False,
            'quiet_popups': True,
        })
        self.guard_end = [0]
        self.wall = [dt.datetime.combine(dt.date.today(), dt.time(9, 40)).timestamp()]

        def fake_guard(op='status', minutes=0):
            now = int(self.wall[0])
            if op == 'start':
                self.guard_end[0] = now + int(minutes or 0) * 60
            elif op == 'resume':
                self.guard_end[0] = now + int(minutes or 0)
            elif op == 'extend':
                self.guard_end[0] = max(self.guard_end[0], now) + int(minutes or 0) * 60
            elif op == 'stop':
                self.guard_end[0] = 0
            return {'end': self.guard_end[0], 'domains': ['blocked.invalid'] if self.guard_end[0] else []}

        # Initialize lazy GUI bindings before patching them so cleanup restores the real overlay.
        desk._ensure_gui()
        p_time = patch('time.time', lambda: self.wall[0])
        p_lock = patch.object(desk, 'locked', lambda: False)
        p_ov = patch.object(desk, 'overlay', lambda *_a, **_k: None)
        p_ui_ov = patch.object(ui, 'overlay', lambda *_a, **_k: None)
        for p in (p_time, p_lock, p_ov, p_ui_ov):
            p.start()
            self.addCleanup(p.stop)

        self.app = desk.App(
            conf_dir=root / 'conf',
            data_dir=root / 'data',
            run_dir=root / 'run',
            guard_fn=fake_guard,
            enable_tray=False,
            enable_desktop=False,
            enable_timer=False,
        )
        self.addCleanup(self.app.db.close)
        self.addCleanup(self.app.lock.close)
        self.addCleanup(self.app.cmd.close)
        self.addCleanup(ui.dismiss_popup)
        self.app.desktop = FakeDesktop()
        self.app.clients = lambda: [{'family': 'chromium'}]
        self.now = dt.datetime.combine(dt.date.today(), dt.time(9, 40))

    def _window(self):
        self.app.dashboard()
        win = self.app.window
        self.addCleanup(win.destroy)
        _drain()
        return win

    def _set_empty_routine(self):
        tpl = {'wake': '00:00', 'bed': '23:59', 'breaks': {}}
        self.app.cfg['routine'] = {'usual': tpl, 'weekend': tpl, 'weekend_days': [5, 6], 'overrides': {}}

    def _at(self, hour, minute, second=0):
        self._set_empty_routine()
        self.now = self.now.replace(hour=hour, minute=minute, second=second)
        self.wall[0] = self.now.timestamp()
        self.enterContext(patch.object(ui.dt, 'datetime', _fixed_now(self.now)))

    def _book(self, title, offset=0, minutes=60):
        wid = worklog.create(self.app.db, title, 'research')
        return worklog.book(self.app.db, wid, int(self.wall[0]) + offset, False, minutes=minutes)

    def test_recurring_move_hidden_and_reschedule_guarded(self):
        self._at(9, 40)
        slot = dict(core.BASE['schedule'][0], days=[self.now.weekday()])
        self.app.cfg['schedule'] = [slot]
        win = self._window()
        for materialized in (False, True):
            if materialized:
                self.app.prepare_slot(self.app.slot_key(self.now.date(), slot), slot)
                win._refresh_today_card()
            row = win._focus_dashboard['due_rows'][0]
            self.assertFalse(row['movable'])
            self.assertNotIn('Move…', _buttons(win.focus_booking_box))
            with patch.object(win.day_page, '_stale') as stale, patch.object(win, '_reminder_dialog') as dlg:
                win.day_page.reschedule(row['event'])
                stale.assert_called_once()
                dlg.assert_not_called()

    def test_launcher_continuation_opens_owner_and_future_can_start(self):
        import launcher_data
        self._at(0, 10)
        night = self._book('Overnight', -1800, 50)
        future = self._book('Tomorrow', 86400, 25)
        win = self._window()
        items = {i.get('reminder_key'): i for i in launcher_data.palette_items(
            self.app.db, cfg=self.app.cfg, now=self.now)}
        self.assertEqual(items[night]['enter_hint'], 'open original day')
        owner = self.now.date() - dt.timedelta(days=1)
        event = next(e for e in agenda.day_events(self.app.db, owner, self.app.cfg, self.now)
                     if e['kind'] == 'focus' and agenda.event_key(e) == night)
        self.assertEqual(self.app.act_on_event(event, owner, 'requested'), (False, 'wrong_day'))
        with patch.object(win.day_page, '_jump_to_day') as jump, patch.object(self.app, 'start', return_value=True) as start:
            win._start_palette_booking(items[night])
            jump.assert_called_once_with(self.now.date() - dt.timedelta(days=1))
            start.assert_not_called()
            win._start_palette_booking(items[future])
            self.assertEqual(start.call_args.args[0]['appointment'], future)

    def test_blocked_booking_explains_conflict_on_focus_and_launcher(self):
        import launcher_data
        self._at(11, 5)
        key = self._book('Reading', -300, 60)
        agenda.save_block(self.app.db, self.now.date(), 'Lunch', '11:00', 30, 'fixed')
        win = self._window()
        item = next(i for i in launcher_data.palette_items(self.app.db, cfg=self.app.cfg, now=self.now)
                    if i.get('reminder_key') == key)
        self.assertEqual(item['enter_hint'], 'Blocked by Lunch')
        text = ' '.join(_labels(win.focus_booking_box))
        self.assertIn('Blocked by Lunch', text)
        self.assertNotIn('Under 1 min', text)

    def test_class_clamps_all_booking_actions_and_live_guard(self):
        self._at(9, 16)
        db = self.app.db
        key = self._book('Article', -960)
        cid = academics.save_course(db, 'Algorithms')
        academics.save_slot(db, cid, self.now.weekday(), '09:40', '10:30')
        win = self._window()
        win.tasks_page.refresh()
        win.day_page.refresh()
        self.assertIn('Start · 14 min', _buttons(win.focus_booking_box))
        self.assertIn('Start · 14 min', _buttons(win.today_slot_box))
        self.assertIn('Start 14 min', _buttons(win.tasks_page._today_rows['event:' + key][1]))
        self.assertIn('Start 14 min', _buttons(win.day_page.flow))
        win.tasks_page._set_status('open')
        self.assertIn('Start 14 min', _buttons(win.tasks_page.box))
        items = ui.palette_items(db, cfg=self.app.cfg, now=self.now)
        item = next(i for i in items if i.get('reminder_key') == key)
        self.assertEqual(item['enter_hint'], 'start 14 min reminder')
        event = win._focus_dashboard['current_bookings'][0]['event']
        self.assertEqual(self.app.act_on_event(event, self.now.date(), 'requested', minutes=15), (False, 'invalid'))
        win._start_palette_booking(item)
        self.assertTrue(self.app.is_starting_key(key))
        self.assertFalse(_buttons(win.focus_booking_box)['Starting…'].get_sensitive())
        _drain()
        self.assertEqual(self.guard_end[0] - self.wall[0], 14 * 60)
        self.assertEqual(worklog.appointment(db, key)['decision'], 'protected')

    def test_travel_is_single_and_active_boundary_blocks_booking(self):
        self._at(11, 24)
        cid = academics.save_course(self.app.db, 'Algorithms')
        academics.save_slot(self.app.db, cid, self.now.weekday(), '11:30', '12:30')
        win = self._window()
        text = ' '.join(_labels(win.focus_alert_box) + _labels(win.class_banner))
        self.assertEqual(text.count('Leave for class until 11:30'), 1)
        self.assertFalse(any(b.startswith('Use ') for b in _buttons(win.class_banner)))
        self._book('No time')
        win._refresh_today_card()
        self.assertEqual(win._focus_dashboard['current_bookings'][0]['remaining_minutes'], 0)
        self.assertNotIn('Open until', ' '.join(_labels(win.focus_dashboard_box)))

    def test_draft_reset_and_zero_sql_while_typing(self):
        self._at(9, 16)
        key = self._book('Booked')
        win = self._window()
        sql = []
        self.app.db.set_trace_callback(sql.append)
        try:
            for text in ('A', 'AB', 'ABC'):
                win.goal_entry.set_text(text)
                self.assertTrue(win.booking_conflict_row.get_visible())
            win.goal_entry.set_text('')
        finally:
            self.app.db.set_trace_callback(None)
        self.assertEqual(sql, [])
        win.preset_btns[10].clicked()
        win.minutes_spin.set_value(20)
        self.assertFalse(win._has_active_user_draft())
        self.assertFalse(win._form_touched)
        self.assertFalse(win.booking_conflict_row.get_visible())
        self.assertTrue(win._focus_controls['primary_start', key].get_style_context().has_class('suggested-action'))

    def test_long_goal_name_and_composer_tab_order(self):
        self._at(9, 16)
        name = 'Draft the full report on computational methods for the weekly seminar'
        gid = goals.save(self.app.db, name, 'weekly', 'minutes', 120, today=self.now.date())
        win = self._window()
        win.goal_choice.set_active_id(str(gid))
        self.assertIn(name, win.start_btn.get_tooltip_text())
        self.assertIn(name, win.start_btn.get_accessible().get_name())
        self.assertIn('…', win.start_btn.get_label())
        self.assertIn('Draft', win.plan_details.get_label())
        with patch.object(goals, 'get', side_effect=AssertionError('unexpected lookup')) as get:
            win.goal_entry.set_text('A')
            win.goal_entry.set_text('')
            get.assert_not_called()
        win.preset_btns[10].grab_focus()
        for expected in (win.preset_btns[25], win.preset_btns[60], win.minutes_spin,
                         win.prof_btns['research'], win.prof_btns['closed'], win.plan_details):
            win.child_focus(Gtk.DirectionType.TAB_FORWARD)
            self.assertEqual(win.get_focus(), expected)

    def test_ctrl_enter_subminute_and_ime(self):
        from gi.repository import Gdk
        self._at(9, 59, 30)
        key = self._book('Almost over', -3570)
        win = self._window()
        win.goal_entry.grab_focus()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval, event.state = Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK
        for control in (win.minutes_spin, win.focus_new_btn):
            control.grab_focus()
            self.assertFalse(win._on_key_press(win, event))
        win.goal_entry.grab_focus()
        win.goal_entry.emit('preedit-changed', 'あ')
        win.goal_entry.emit('activate')
        self.assertFalse(win._on_key_press(win, event))
        win.goal_entry.emit('preedit-changed', '')
        self.assertTrue(win._on_key_press(win, event))
        self.assertEqual(win.get_focus(), win._focus_controls['primary_move', key])
        self.assertFalse(self.app.starting)
        self.assertFalse(self.app.state)

    def test_review_and_overnight_and_overlap_choices(self):
        self._at(0, 15)
        key = self._book('Continued', -1800)
        win = self._window()
        self.assertIn('From yesterday', ' '.join(_labels(win.focus_booking_box)))
        self.assertIn('Open original day', _buttons(win.focus_booking_box))
        worklog.decide(self.app.db, key, 'skipped')
        held = self._book('One')
        missed = self._book('Two')
        for k, status in [(held, 'held'), (missed, 'missed')]:
            worklog.decide(self.app.db, k, status)
        win._refresh_today_card()
        text = ' '.join(_labels(win.focus_booking_box))
        self.assertIn('Reminder held', text)
        self.assertIn('Reminder missed', text)
        win._on_start_clicked()
        self.assertEqual(win.get_focus().get_label(), 'Review')
        self.assertFalse(self.app.starting)
        for k in (held, missed):
            worklog.decide(self.app.db, k, 'offered')
        win._refresh_today_card()
        for k in (held, missed):
            btn = win._focus_controls['primary_start', k]
            self.assertFalse(btn.get_style_context().has_class('suggested-action'))
        win._on_start_clicked()
        self.assertFalse(self.app.starting)

    def test_review_releases_modal_before_move(self):
        self._at(9, 16)
        key = self._book('Review me')
        worklog.decide(self.app.db, key, 'held')
        win = self._window()
        row = dict(win._focus_dashboard['current_bookings'][0], day=self.now.date())
        for page, review, move in [(win.day_page, 'review_occurrence', 'move'),
                                   (win.tasks_page, '_review_occurrence', '_move_event')]:
            order = []
            def choose(dialog):
                dialog.connect('destroy', lambda *_: order.append('destroy'))
                return dialog.get_response_for_widget(_buttons(dialog)['Move…'])
            with patch.object(Gtk.Dialog, 'run', choose), patch.object(
                    page, move, side_effect=lambda *_a, **_k: order.append('move')):
                getattr(page, review)(row)
            self.assertEqual(order, ['destroy', 'move'])

    def test_successor_after_skip_is_not_an_unrelated_start(self):
        self._at(9, 16)
        first = self._book('First', 600)
        second = self._book('Second', 3600)
        win = self._window()
        win.notebook.set_current_page(8)
        _drain()
        page = win.tasks_page
        row = page._today_rows['event:' + first][1]
        _buttons(row)['Start early · 60 min'].grab_focus()
        self.app.schedule_action(first, 'skipped')
        _drain()
        self.assertNotIn('event:' + first, page._today_rows)
        self.assertEqual(win.get_focus(), page._today_rows['event:' + second][1])

    def test_break_prefers_due_and_surfaces_blocked(self):
        self._at(9, 16)
        key = self._book('Handoff')
        win = self._window()
        self.app.start(overrides={'task': 'Original'}, sync=True)
        self.app.finish_early(take_break=True)
        win.outcome_buttons['Blocked'].clicked()
        self.assertTrue(win.break_details_expand.get_expanded())
        self.assertTrue(win.break_waiting_btn.get_visible())
        self.assertIn('Start booking', win.continue_btn.get_label())
        win.continue_btn.clicked()
        _drain()
        self.assertEqual(self.app.state['task'], 'Handoff')
        self.assertEqual(worklog.appointment(self.app.db, key)['decision'], 'protected')

    def test_name_active_session(self):
        self._at(9, 16)
        win = self._window()
        win.start_btn.clicked()
        _drain()
        self.assertTrue(win.name_task_btn.get_visible())
        wid = self.app.state['work_id']
        def name(dialog):
            _find_widgets(dialog, Gtk.Entry)[0].set_text('Read article')
            return Gtk.ResponseType.OK
        with patch.object(Gtk.Dialog, 'run', name):
            win.name_task_btn.clicked()
        self.assertEqual(self.app.state['task'], 'Read article')
        self.assertEqual(worklog.get(self.app.db, wid)['task'], 'Read article')
        self.assertFalse(win.name_task_btn.get_visible())

    def test_defer_boundary_and_coalesce_minute(self):
        self._at(9, 16)
        win = self._window()
        for page, owner, method in [(0, win, '_refresh_today_card'), (8, win.tasks_page, 'refresh'),
                                    (9, win.day_page, 'refresh')]:
            win.notebook.set_current_page(page)
            _drain()
            owner._next_change_at = self.now
            win._display_minute -= 1
            with patch.object(owner, method, wraps=getattr(owner, method)) as refresh:
                with patch.object(win, '_menu_open', return_value=True):
                    win.tick_update()
                    refresh.assert_not_called()
                win.tick_update()
                win.tick_update()
                refresh.assert_called_once()

    def test_due_reminder_starts_exact_booking_and_links_open_today_views(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(self.app.db, 'Define the research deliverable', 'closed',
                             action='Write the success metric', now=ts - 3600)
        worklog.update(self.app.db, wid, result='Scope agreed')
        key = worklog.book(self.app.db, wid, ts, False, minutes=90)
        dup = worklog.create(self.app.db, 'Define the research deliverable', 'research', now=ts - 3000)
        dup_key = worklog.book(self.app.db, dup, int(self.now.replace(hour=14, minute=0).timestamp()), False, minutes=30)
        agenda.save_block(self.app.db, self.now.date(), 'Lunch', '12:30', 45, 'break')
        extra = worklog.create(self.app.db, 'Evening summary', 'research', now=ts - 2000)
        worklog.book(self.app.db, extra, int(self.now.replace(hour=18, minute=0).timestamp()), True, minutes=20)

        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn), patch.object(desk.dt, 'datetime', fn), \
                patch.object(planning, 'build_plan', side_effect=AssertionError('must not call 7-day plan')):
            win = self._window()
            win._refresh_today_card()
            _drain()

            self.assertTrue(win.focus_dashboard_box.get_visible())
            primary_text = '\n'.join(_labels(win.focus_booking_box))
            self.assertIn('Booked', primary_text)
            self.assertIn('09:40–11:10 · 90 min left', primary_text)
            self.assertIn('Define the research deliverable', primary_text)
            self.assertIn('Next · Write the success metric', primary_text)
            self.assertEqual(worklog.get(self.app.db, wid)['result'], 'Scope agreed')
            self.assertEqual(win._focus_dashboard['featured']['profile'], 'closed')

            later_text = '\n'.join(_labels(win.focus_later_box))
            self.assertIn('Lunch', later_text)
            self.assertIn('Define the research deliverable · Reminder', later_text)
            self.assertIn('2 more', later_text)
            self.assertNotIn('09:40–11:10', later_text)
            self.assertTrue(any(r['id'] == dup_key for r in win._focus_dashboard['later_rows']))

            # Full day navigates to page 9 on today even when Day was on a future date.
            win.day_page.navigate(3)
            _buttons(win.focus_later_box)['Full day'].clicked()
            _drain()
            self.assertEqual(win.notebook.get_current_page(), 9)
            self.assertEqual(win.day_page.day, self.now.date())

            # All today's tasks opens page 8 on Today view.
            win.tasks_page._set_status('open')
            win.notebook.set_current_page(0)
            _buttons(win.focus_later_box)["All today's tasks"].clicked()
            _drain()
            self.assertEqual(win.notebook.get_current_page(), 8)
            self.assertEqual(win.tasks_page.filter_status, 'today')

            # Back on Focus, starting the due booking uses the safe API with booked 90 min (not 15).
            win.notebook.set_current_page(0)
            win._refresh_today_card()
            _drain()
            _buttons(win.focus_booking_box)['Start · 90 min'].clicked()
            _drain()

        self.assertEqual(self.app.state.get('phase'), 'focus')
        self.assertEqual(self.app.state.get('work_id'), wid)
        self.assertEqual(self.app.state.get('profile'), 'closed')
        self.assertGreater(self.app.remaining_seconds(), 89 * 60)
        self.assertEqual(worklog.appointment(self.app.db, key)['decision'], 'protected')
        self.assertEqual(win.selected_minutes, 15)
        self.assertFalse(win.focus_dashboard_box.get_visible())

    def test_draft_preserved_across_tabs_planner_move_and_due_alert(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(self.app.db, 'Planner task', 'research', now=ts - 3600)
        key = worklog.book(self.app.db, wid, int(self.now.replace(hour=13, minute=0).timestamp()), False, minutes=45)

        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn), patch.object(desk.dt, 'datetime', fn):
            win = self._window()
            win._refresh_today_card()
            win.goal_entry.set_text('My unsaved research goal')
            win.first_entry.set_text('Draft first step')
            win.goal_entry.select_region(3, 10)
            _drain()

            # Switch tab while planner moves the reminder to NOW.
            win.notebook.set_current_page(8)
            _drain()
            worklog.decide(self.app.db, key, 'snoozed', ts)
            win._last_mode = 'hidden'
            win.notebook.set_current_page(0)
            win._refresh_hero_static()
            win._refresh_today_card()
            _drain()

            # Draft and selection remain intact; clearly named alert appears without overwriting input.
            self.assertEqual(win.goal_entry.get_text(), 'My unsaved research goal')
            self.assertEqual(win.first_entry.get_text(), 'Draft first step')
            self.assertEqual(win.goal_entry.get_selection_bounds(), (3, 10))
            alert_text = '\n'.join(_labels(win.focus_alert_box))
            self.assertNotIn('Planner task', alert_text)
            self.assertTrue(win.booking_conflict_row.get_visible())
            self.assertIn('Planner task', win.booking_conflict_label.get_text())
            self.assertEqual(self.app.state, {})

    def test_simultaneous_reminders_protected_time_and_empty_day(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        # Empty day has no fabricated default research title.
        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn):
            win = self._window()
            win._refresh_today_card()
            _drain()
            empty_text = '\n'.join(_labels(win.focus_primary_box))
            self.assertFalse(win.focus_primary_box.get_visible())
            self.assertNotIn('Advance my current research task', empty_text)

        # Simultaneous reminders share a booking card; ongoing class names commitment & end.
        cid = academics.save_course(self.app.db, 'Networks', code='CS 224')
        academics.save_slot(self.app.db, cid, self.now.weekday(), '09:00', '10:30', room='LH 101')
        w1 = worklog.create(self.app.db, 'Task A', 'research', now=ts - 600)
        w2 = worklog.create(self.app.db, 'Task B', 'research', now=ts - 500)
        worklog.book(self.app.db, w1, ts, False, minutes=30)
        worklog.book(self.app.db, w2, ts, False, minutes=30)
        with patch.object(ui.dt, 'datetime', fn):
            win._refresh_today_card()
            _drain()
            alert_text = '\n'.join(_labels(win.focus_alert_box))
            card = ' '.join(_labels(win.focus_booking_box))
            for title in ('Task A', 'Task B', 'CS 224', '10:30'):
                self.assertIn(title, card)
            self.assertFalse(any(k.startswith('Start') for k in _buttons(win.focus_booking_box)))
            self.assertNotIn('CS 224', alert_text)

    def test_active_checkpoint_pause_break_and_steady_countdown_zero_sql(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(self.app.db, 'Proof draft', 'research', action='Check lemma 2', now=ts - 600)
        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn), patch.object(desk.dt, 'datetime', fn):
            win = self._window()
            win._select_work(worklog.get(self.app.db, wid))
            win._on_start_clicked(25)
            _drain()
            self.assertEqual(self.app.state.get('phase'), 'focus')
            self.assertFalse(win.focus_dashboard_box.get_visible())
            self.assertTrue(win.active_box.get_visible())
            self.assertTrue(win.focus_pause_btn.get_visible())
            self.assertTrue(win.finish_btn.get_visible())
            self.assertTrue(win.checkpoint_btn.get_visible())

            # Steady active countdown performs zero SQL and skips _refresh_today_card.
            win._tick_clients = self.app.clients()
            win._display_minute = int(self.wall[0] // 60)
            win._clients_due = float('inf')
            sql = []
            self.app.db.set_trace_callback(sql.append)
            try:
                with patch.object(win, '_refresh_today_card', wraps=win._refresh_today_card) as today_spy:
                    self.wall[0] += 1
                    win.tick_update()
            finally:
                self.app.db.set_trace_callback(None)
            self.assertEqual(sql, [])
            today_spy.assert_not_called()

            # Saving checkpoint updates inline feedback without ending the attempt.
            orig_start = self.app.state['start']

            class TrackDialog(Gtk.Dialog):
                def run(self):
                    for e in _find_widgets(self.get_content_area(), Gtk.Entry):
                        if e.get_placeholder_text() == 'Result or blocker':
                            e.set_text('Lemma 2 holds for n >= 3')
                    return Gtk.ResponseType.OK

            with patch.object(ui.Gtk, 'Dialog', TrackDialog):
                win._save_checkpoint()
            _drain()
            self.assertEqual(self.app.state['start'], orig_start)
            self.assertEqual(worklog.get(self.app.db, wid)['result'], 'Lemma 2 holds for n >= 3')
            self.assertIn('Checkpoint saved', win.active_checkpoint_feedback.get_text())
            self.assertTrue(win.active_checkpoint_feedback.get_visible())

            # Pause explains frozen clock; break (after >= 10 active min) exposes Continue & End break.
            self.app.toggle_focus_pause()
            _drain()
            self.assertEqual(self.app.state['phase'], 'paused')
            self.assertIn('Timer frozen', win.active_rules_label.get_text())
            self.app.toggle_focus_pause()
            self.wall[0] += 11 * 60
            self.app.finish_early()
            _drain()
            self.assertEqual(self.app.state.get('phase'), 'break')
            self.assertTrue(win.break_box.get_visible())
            self.assertFalse(win.focus_tools.get_visible())
            self.assertTrue(win.end_break_btn.get_visible())
            self.assertTrue(win.continue_btn.get_visible())

    def test_small_window_680x720_and_keyboard_focus_retention(self):
        self._set_empty_routine()
        ts = int(self.now.timestamp())
        wid = worklog.create(
            self.app.db,
            'Long deliverable title that wraps cleanly on narrow virtual screens without overflow',
            'research',
            action='Write the concise verification summary',
            now=ts - 3600,
        )
        worklog.book(self.app.db, wid, ts, False, minutes=60)
        fn = _fixed_now(self.now)
        with patch.object(ui.dt, 'datetime', fn):
            win = self._window()
            win.resize(680, 720)
            win._refresh_today_card()
            for _ in range(5):
                _drain()

            start_btn = win._focus_controls[('primary_start', worklog.pending_for(self.app.db, wid)['key'])]
            start_btn.grab_focus()
            _drain()
            # Refreshing on an idle minute preserves keyboard focus on the Start action.
            win._refresh_today_card()
            _drain()
            focused = win.get_focus()
            self.assertIsInstance(focused, Gtk.Button)
            self.assertEqual(focused.get_label(), 'Start · 60 min')

            # Small window requires no horizontal scrolling on Focus tab.
            win_min_w, _ = win.get_preferred_width()
            dash_min_w, dash_nat_w = win.focus_dashboard_box.get_preferred_width()
            prim_min_w, prim_nat_w = win.focus_primary_box.get_preferred_width()
            self.assertLessEqual(win_min_w, 680)
            self.assertLessEqual(dash_min_w, 644)
            self.assertLessEqual(dash_nat_w, 644)
            self.assertLessEqual(prim_min_w, 644)
            self.assertLessEqual(prim_nat_w, 644)


if __name__ == '__main__':
    unittest.main()
