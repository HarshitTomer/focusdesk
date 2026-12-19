import ast
import datetime as dt
from pathlib import Path
import tempfile
from types import MappingProxyType
import unittest
from unittest.mock import patch

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

import agenda
import core
import desk
import planning
import planning_ui
import ui
import worklog


def _collect(widget, kind):
    found = []
    if isinstance(widget, kind):
        found.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found.extend(_collect(child, kind))
    return found


class FakeDesktop:
    ready = True
    can_minimize = True
    idle = False
    app = 'com.system76.CosmicTerm'

    def capabilities(self):
        return {
            'connected': True,
            'toplevel_info': True,
            'toplevel_manager': True,
            'idle_notifier': True,
            'can_minimize': True,
            'ready': True,
            'windows': 1,
            'active_app': self.app,
        }


class PlanningUiStructureTests(unittest.TestCase):
    def test_module_does_not_import_ui_or_planning(self):
        tree = ast.parse(Path(planning_ui.__file__).read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertNotIn('ui', imported)
        self.assertNotIn('planning', imported)


class PlanningUiRenderTests(unittest.TestCase):
    def setUp(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')

    def test_render_plan_clears_box_and_renders_empty_state(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(Gtk.Label(label='stale row'), False, False, 0)

        planning_ui.render_plan(
            box,
            planning.present_plan({'blocks': [], 'shortfalls': []}, now=dt.datetime(2026, 12, 14, 10, 0)),
            lambda _group: None,
            now=dt.datetime(2026, 12, 14, 10, 0),
        )

        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertNotIn('stale row', texts)
        self.assertIn(planning_ui.SUGGESTIONS_INTRO, texts)
        self.assertTrue(any('No optional suggestions right now.' in t for t in texts))
        self.assertEqual(_collect(box, Gtk.Button), [])

    def test_render_plan_chronological_order_eligibility_collapsed_future_and_shortfalls(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        now = dt.datetime(2026, 12, 14, 10, 15)

        b_tomorrow = MappingProxyType({
            'start': dt.datetime(2026, 12, 15, 9, 0),
            'end': dt.datetime(2026, 12, 15, 9, 45),
            'minutes': 45,
            'item': MappingProxyType({'title': 'Tomorrow reading', 'kind': 'work', 'work_id': 1}),
            'step': 'Read section 2',
        })
        b_later_today = MappingProxyType({
            'start': dt.datetime(2026, 12, 14, 15, 0),
            'end': dt.datetime(2026, 12, 14, 15, 45),
            'minutes': 45,
            'item': MappingProxyType({'title': 'Afternoon practice', 'kind': 'goal', 'goal_id': 2}),
            'step': '',
        })
        b_now = MappingProxyType({
            'start': dt.datetime(2026, 12, 14, 10, 0),
            'end': dt.datetime(2026, 12, 14, 10, 50),
            'minutes': 50,
            'item': MappingProxyType({'title': 'Current lab', 'kind': 'assessment', 'assessment_id': 3}),
            'step': 'Open starter file',
        })
        b_past_today = MappingProxyType({
            'start': dt.datetime(2026, 12, 14, 8, 0),
            'end': dt.datetime(2026, 12, 14, 8, 30),
            'minutes': 30,
            'item': MappingProxyType({'title': 'Morning warmup', 'kind': 'work', 'work_id': 4}),
            'step': '',
        })
        b_day_after = MappingProxyType({
            'start': dt.datetime(2026, 12, 16, 11, 0),
            'end': dt.datetime(2026, 12, 16, 12, 0),
            'minutes': 60,
            'item': MappingProxyType({'title': 'Wednesday review', 'kind': 'work', 'work_id': 5}),
            'step': 'Outline proofs',
        })

        plan = planning.present_plan(
            MappingProxyType({
                'blocks': (b_tomorrow, b_later_today, b_day_after, b_now, b_past_today),
                'shortfalls': (MappingProxyType({'title': 'Problem set 4', 'minutes': 75}),),
            }),
            now=now,
        )

        started = []
        planning_ui.render_plan(box, plan, started.append, now=now)

        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertIn(planning_ui.SUGGESTIONS_INTRO, texts)
        self.assertLess(texts.index('Morning warmup'), texts.index('Current lab'))
        self.assertLess(texts.index('Current lab'), texts.index('Afternoon practice'))
        self.assertIn('08:00–08:30 · 30m · Suggested', texts)
        self.assertIn('10:00–10:50 · 50m · Suggested', texts)
        self.assertIn('Next · Open starter file', texts)
        self.assertIn('15:00–15:45 · 45m · Suggested', texts)
        self.assertIn('Problem set 4', texts)
        self.assertIn('1h 15m left', texts)

        buttons = _collect(box, Gtk.Button)
        self.assertEqual([btn.get_label() for btn in buttons], ['Start now · 50 min', 'Start now · 45 min'])
        buttons[0].clicked()
        buttons[1].clicked()
        self.assertEqual([g['key'] for g in started], [('assessment', 3), ('goal', 2)])

        expanders = _collect(box, Gtk.Expander)
        self.assertEqual(len(expanders), 2)
        self.assertTrue(all(not exp.get_expanded() for exp in expanders))
        self.assertTrue(expanders[0].get_label().startswith('Tomorrow · 1 block · 45m'))
        self.assertTrue(expanders[1].get_label().startswith('Wed 16 Dec · 1 block · 1h'))
        for exp in expanders:
            self.assertEqual(_collect(exp, Gtk.Button), [])
        expanders[0].set_expanded(True)
        planning_ui.render_plan(box, plan, started.append, now=now)
        self.assertTrue(_collect(box, Gtk.Expander)[0].get_expanded())

    def test_render_plan_reproduction_hides_extra_paper_and_keeps_saved_booking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = core.setup(root, root, root)
            self.addCleanup(db.close)
            monday = dt.date(2024, 4, 1)
            t = dt.datetime.combine(monday, dt.time(9, 40))
            ts = int(t.timestamp())
            paper = worklog.create(db, 'Paper', 'research', estimate_minutes=40,
                                   due_at=ts + 150 * 60, now=ts - 3600)
            worklog.book(db, paper, ts, False, minutes=90)
            worklog.create(db, 'Other', 'research', now=ts - 3000)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for clock in (dt.time(9, 39), dt.time(9, 40), dt.time(9, 41)):
                now = dt.datetime.combine(monday, clock)
                raw = planning.build_plan(db, now=now, minutes=10, break_minutes=5, daily_minutes=120)
                appts = planning.pending_appointments_by_work_day(db, monday, monday, 10, now=now)
                presented = planning.present_plan(raw, now=now, appointments=appts)
                opened = []
                planning_ui.render_plan(box, presented, lambda _g: None, now=now,
                                        on_open_booking=opened.append)
                texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
                self.assertIn(planning_ui.SUGGESTIONS_INTRO, texts)
                self.assertEqual(texts.count('Paper'), 1, clock)
                self.assertTrue(any('09:40–11:10 · 1h 30m · Booked' in txt for txt in texts), clock)
                # No extra Paper suggestion blocks appear; only Other is suggested.
                self.assertEqual([g['item']['title'] for g in presented['today_groups']], ['Other'], clock)
                self.assertIn('Other', texts, clock)
                if clock != dt.time(9, 39):
                    self.assertFalse(any('11:10–11:20' in txt for txt in texts), clock)
                    self.assertFalse(any('11:25–11:35' in txt for txt in texts), clock)
                    self.assertFalse(any('11:40–11:50' in txt for txt in texts), clock)
                    self.assertFalse(any('11:55–12:05' in txt for txt in texts), clock)
                    self.assertTrue(any('12:10–12:20 · 10m · Suggested' in txt for txt in texts), clock)
                bk_buttons = [b for b in _collect(box, Gtk.Button) if b.get_label() == 'Open booking']
                self.assertEqual(len(bk_buttons), 1)
                bk_buttons[0].clicked()
                self.assertEqual([b['work_id'] for b in opened], [paper])

    def test_render_plan_groups_multiple_times_caps_three_and_separates_same_titles(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        now = dt.datetime(2026, 12, 14, 10, 0)
        blocks = [
            {'start': dt.datetime(2026, 12, 14, 10, 0), 'end': dt.datetime(2026, 12, 14, 10, 10),
             'minutes': 10, 'item': {'title': 'Same name', 'kind': 'work', 'work_id': 1}, 'step': 'Step 1'},
            {'start': dt.datetime(2026, 12, 14, 10, 15), 'end': dt.datetime(2026, 12, 14, 10, 25),
             'minutes': 10, 'item': {'title': 'Same name', 'kind': 'work', 'work_id': 1}, 'step': 'Step 2'},
            {'start': dt.datetime(2026, 12, 14, 10, 30), 'end': dt.datetime(2026, 12, 14, 10, 40),
             'minutes': 10, 'item': {'title': 'Same name', 'kind': 'work', 'work_id': 2}, 'step': 'Other task'},
            {'start': dt.datetime(2026, 12, 14, 11, 0), 'end': dt.datetime(2026, 12, 14, 11, 10),
             'minutes': 10, 'item': {'title': 'Third', 'kind': 'work', 'work_id': 3}, 'step': ''},
            {'start': dt.datetime(2026, 12, 14, 11, 15), 'end': dt.datetime(2026, 12, 14, 11, 25),
             'minutes': 10, 'item': {'title': 'Fourth', 'kind': 'work', 'work_id': 4}, 'step': ''},
        ]
        presented = planning.present_plan({'blocks': blocks, 'shortfalls': [], 'free_minutes': 30}, now=now)
        planning_ui.render_plan(box, presented, lambda _g: None, now=now)

        expanders = _collect(box, Gtk.Expander)
        times_exp = next(e for e in expanders if e.get_label() == 'View suggested times (2)')
        more_exp = next(e for e in expanders if e.get_label() == 'Show more (1)')
        self.assertFalse(times_exp.get_expanded())
        self.assertFalse(more_exp.get_expanded())
        # Expanded alternatives are informational only (no Start buttons inside).
        self.assertEqual(_collect(times_exp, Gtk.Button), [])
        alt_texts = [lbl.get_text() for lbl in _collect(times_exp, Gtk.Label)]
        self.assertIn('10:00–10:10 · 10m · Suggested', alt_texts)
        self.assertIn('10:15–10:25 · 10m · Suggested', alt_texts)
        # Two tasks sharing a title stay two distinct rows.
        all_labels = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertEqual(all_labels.count('Same name'), 2)
        # Open state persists across refresh.
        times_exp.set_expanded(True)
        more_exp.set_expanded(True)
        planning_ui.render_plan(box, presented, lambda _g: None, now=now)
        refreshed_exps = {e.get_label(): e.get_expanded() for e in _collect(box, Gtk.Expander)}
        self.assertTrue(refreshed_exps['View suggested times (2)'])
        self.assertTrue(refreshed_exps['Show more (1)'])

    def test_render_plan_long_estimate_and_elapsed_review_booking(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        now = dt.datetime(2026, 12, 14, 11, 30)
        booking = {
            'key': '2026-12-14/rem-1',
            'work_id': 9,
            'title': 'Draft chapter',
            'decision': 'held',
            'automatic': False,
            'start': dt.datetime(2026, 12, 14, 9, 40),
            'end': dt.datetime(2026, 12, 14, 11, 10),
            'minutes': 90,
            'due_at': dt.datetime(2026, 12, 18, 16, 0).timestamp(),
            'remaining_estimate': 130,
            'needs_review': True,
        }
        presented = planning.present_plan(
            {'blocks': [], 'shortfalls': []},
            now=now,
            appointments={(9, dt.date(2026, 12, 14)): [booking]},
        )
        reviewed = []
        planning_ui.render_plan(box, presented, lambda _g: None, now=now, on_open_booking=reviewed.append)
        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertIn('Already booked today', texts)
        self.assertTrue(any('09:40–11:10 · 1h 30m · Needs review' in t for t in texts))
        self.assertTrue(any('2h 10m remaining estimate · 1h 30m booked' in t for t in texts))
        self.assertTrue(any('Due Fri 16:00' in t for t in texts))
        buttons = _collect(box, Gtk.Button)
        self.assertEqual([b.get_label() for b in buttons], ['Review'])
        buttons[0].clicked()
        self.assertEqual(reviewed, [booking])

    def test_render_plan_start_boundary_conditions(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        start = dt.datetime(2026, 12, 14, 14, 0)
        end = dt.datetime(2026, 12, 14, 14, 45)
        block = {
            'start': start,
            'end': end,
            'minutes': 45,
            'item': {'title': 'Boundary task', 'kind': 'work', 'work_id': 1},
            'step': '',
        }
        plan = {'blocks': [block], 'shortfalls': []}

        early = start - dt.timedelta(hours=1)
        planning_ui.render_plan(
            box, planning.present_plan(dict(plan, free_minutes=15), now=early), lambda _g: None, now=early
        )
        self.assertEqual([b.get_label() for b in _collect(box, Gtk.Button)], ['Start now · 15 min'])
        planning_ui.render_plan(
            box, planning.present_plan(dict(plan, free_minutes=9), now=early), lambda _g: None, now=early
        )
        self.assertEqual(_collect(box, Gtk.Button), [])

        planning_ui.render_plan(
            box,
            planning.present_plan(dict(plan, break_notice='Lunch until 14:00', manual_minutes=25), now=early),
            lambda _g: None,
            now=early,
        )
        self.assertEqual([b.get_label() for b in _collect(box, Gtk.Button)], ['Start anyway · 25 min'])

        planning_ui.render_plan(box, planning.present_plan(plan, now=start), lambda _g: None, now=start)
        self.assertEqual([b.get_label() for b in _collect(box, Gtk.Button)], ['Start now · 45 min'])

        planning_ui.render_plan(box, planning.present_plan(plan, now=end), lambda _g: None, now=end)
        self.assertEqual(_collect(box, Gtk.Button), [])

    def test_render_plan_aware_datetimes_use_local_order(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        local_tz = dt.datetime(2026, 12, 14, 12, 0).astimezone().tzinfo
        other_tz = dt.timezone(dt.timedelta(hours=-5))
        now = dt.datetime(2026, 12, 14, 12, 10, tzinfo=local_tz).astimezone(other_tz)
        early = dt.datetime(2026, 12, 14, 11, 0, tzinfo=local_tz).astimezone(other_tz)
        active_start = dt.datetime(2026, 12, 14, 12, 0, tzinfo=local_tz).astimezone(other_tz)
        active_end = dt.datetime(2026, 12, 14, 12, 30, tzinfo=local_tz).astimezone(other_tz)

        b1 = {
            'start': active_start,
            'end': active_end,
            'minutes': 30,
            'item': {'title': 'Active block', 'kind': 'work', 'work_id': 1},
            'step': '',
        }
        b2 = {
            'start': early,
            'end': early + dt.timedelta(minutes=30),
            'minutes': 30,
            'item': {'title': 'Earlier block', 'kind': 'work', 'work_id': 2},
            'step': '',
        }
        started = []
        presented = planning.present_plan({'blocks': [b1, b2], 'shortfalls': []}, now=now)
        planning_ui.render_plan(box, presented, started.append, now=now)

        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertLess(texts.index('Earlier block'), texts.index('Active block'))
        self.assertIn('12:00–12:30 · 30m · Suggested', texts)
        buttons = _collect(box, Gtk.Button)
        self.assertEqual(len(buttons), 1)
        buttons[0].clicked()
        self.assertEqual([g['key'] for g in started], [('work', 1)])

    def test_render_plan_bounded_height_and_no_markup_on_user_data(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        now = dt.datetime(2026, 12, 14, 8, 0)
        unsafe = '<script> & <b>bold</b>'
        blocks = []
        for idx in range(40):
            start = now + dt.timedelta(minutes=15 * idx)
            blocks.append({
                'start': start,
                'end': start + dt.timedelta(minutes=10),
                'minutes': 10,
                'item': {'title': f'{unsafe} #{idx}', 'kind': 'work', 'work_id': idx + 1},
                'step': f'Step {unsafe}',
            })
        plan = planning.present_plan(
            {'blocks': blocks, 'shortfalls': [{'title': f'Shortfall {unsafe}', 'minutes': 20}]},
            now=now,
        )

        planning_ui.render_plan(box, plan, lambda _g: None, now=now)

        labels = _collect(box, Gtk.Label)
        self.assertTrue(all(not lbl.get_use_markup() for lbl in labels))
        texts = [lbl.get_text() for lbl in labels]
        self.assertIn(f'{unsafe} #0', texts)
        self.assertIn(f'Next · Step {unsafe}', texts)
        self.assertIn(f'Shortfall {unsafe}', texts)

        # Also verify bounded scroll triggers when total top-level rows exceed 8 (e.g. shortfalls).
        many_sfs = [{'title': f'SF {i}', 'minutes': 15} for i in range(12)]
        planning_ui.render_plan(
            box, planning.present_plan({'blocks': [], 'shortfalls': many_sfs}, now=now), lambda _g: None, now=now
        )
        scrolls = _collect(box, Gtk.ScrolledWindow)
        self.assertEqual(len(scrolls), 1)
        scroll = scrolls[0]
        self.assertTrue(scroll.get_propagate_natural_height())
        self.assertEqual(scroll.get_max_content_height(), planning_ui.MAX_PLAN_HEIGHT)
        content = scroll.get_child().get_child()
        self.assertLessEqual(scroll.get_preferred_height()[1], planning_ui.MAX_PLAN_HEIGHT)
        self.assertLess(scroll.get_preferred_height()[1], content.get_preferred_height()[1])

    def test_render_week_appends_summary_and_only_neglected_course_buttons(self):
        radar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        existing = Gtk.Label(label='Existing radar item')
        radar.pack_start(existing, False, False, 0)

        review = MappingProxyType({
            'since': dt.date(2026, 12, 14),
            'research_minutes': 95,
            'results': 2,
            'courses': (
                MappingProxyType({'id': 3, 'label': 'Active Course', 'minutes': 180, 'neglected': False}),
                MappingProxyType({'id': 7, 'label': 'CS 218 & <Labs>', 'minutes': 0, 'neglected': True}),
                MappingProxyType({'id': 12, 'label': 'MA 105', 'minutes': 15, 'neglected': True}),
            ),
        })

        opened = []
        planning_ui.render_week(radar, review, opened.append)

        labels = _collect(radar, Gtk.Label)
        self.assertTrue(all(not lbl.get_use_markup() for lbl in labels))
        texts = [lbl.get_text() for lbl in labels]
        self.assertEqual(texts[0], 'Existing radar item')
        self.assertTrue(any(
            'Research mode' in t and '1h 35m' in t and '2 results' in t and 'Mon 14 Dec' in t
            for t in texts
        ))
        self.assertFalse(any('Active Course' in t for t in texts))
        self.assertTrue(any('CS 218 & <Labs>' in t and '0m' in t for t in texts))
        self.assertTrue(any('MA 105' in t and '15m' in t for t in texts))

        buttons = _collect(radar, Gtk.Button)
        self.assertEqual(len(buttons), 2)
        for btn in buttons:
            btn.clicked()
        self.assertEqual(opened, [7, 12])

    def test_render_plan_concrete_shortfall_estimated_and_editors_by_id(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        now = dt.datetime(2026, 12, 14, 10, 0)
        fri_1600 = dt.datetime(2026, 12, 18, 16, 0)
        shortfalls = [
            {'title': 'Quiz', 'minutes': 50, 'remaining_minutes': 90, 'free_minutes': 40,
             'estimated': False, 'deadline': fri_1600, 'work_id': 11, 'assessment_id': None},
            {'title': 'Quiz', 'minutes': 25, 'remaining_minutes': 50, 'free_minutes': 25,
             'estimated': True, 'deadline': fri_1600, 'work_id': None, 'assessment_id': 22},
        ]
        edited = []
        planning_ui.render_plan(
            box, planning.present_plan({'blocks': [], 'shortfalls': shortfalls}, now=now), None, now=now,
            on_edit=lambda kind, ident: edited.append((kind, ident)),
        )
        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertIn('90 min remaining · 40 min free before Fri 16:00 · 50 min short', texts)
        self.assertIn('50 min remaining (estimated) · 25 min free before Fri 16:00 · 25 min short', texts)
        for btn in _collect(box, Gtk.Button):
            btn.clicked()
        self.assertEqual(edited, [('work', 11), ('assessment', 22)])


class PlanningDashboardIntegrationTests(unittest.TestCase):
    def setUp(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.guard_calls = []
        self.app = desk.App(
            conf_dir=root / 'conf', data_dir=root / 'data', run_dir=root / 'run',
            guard_fn=lambda *a: self.guard_calls.append(a) or {'end': 0, 'domains': []},
            enable_tray=False, enable_desktop=False, enable_timer=False,
        )
        self.addCleanup(self.app.db.close)
        self.addCleanup(self.app.lock.close)
        self.addCleanup(self.app.cmd.close)
        self.app.desktop = FakeDesktop()
        self.win = ui.DashboardWindow(self.app)
        self.addCleanup(self.win.destroy)

    def test_expander_default_closed_no_side_effects_on_expand_refresh_or_rollover(self):
        self.assertEqual(self.win.plan_expand.get_label(), 'Study suggestions · optional')
        self.assertFalse(self.win.plan_expand.get_expanded())

        now = dt.datetime.combine(dt.date.today(), dt.time(9, 40))
        ts = int(now.timestamp())
        paper = worklog.create(self.app.db, 'Paper', 'research', estimate_minutes=40,
                               due_at=ts + 150 * 60, now=ts - 3600)
        worklog.book(self.app.db, paper, ts, False, minutes=90)
        worklog.create(self.app.db, 'Other', 'research', now=ts - 3000)
        self.app.db.commit()

        before_changes = self.app.db.total_changes
        counts_before = (
            self.app.db.execute('SELECT count(*) FROM appointments').fetchone()[0],
            self.app.db.execute('SELECT count(*) FROM work_items').fetchone()[0],
        )

        # Collapsed dashboard must not build the 7-day plan.
        with patch.object(planning, 'build_plan', wraps=planning.build_plan) as spy_build:
            self.win.refresh_all()
            spy_build.assert_not_called()

        # Expanding, refreshing, and rolling past midnight cause zero DB writes, guard calls or starts.
        self.guard_calls.clear()
        with patch.object(self.app, 'start_next') as start_spy:
            self.win.plan_expand.set_expanded(True)
            self.win.refresh_all()
            self.win._day = dt.date.today() - dt.timedelta(days=1)
            self.win.tick_update()
            start_spy.assert_not_called()

        self.assertEqual(self.app.db.total_changes, before_changes)
        counts_after = (
            self.app.db.execute('SELECT count(*) FROM appointments').fetchone()[0],
            self.app.db.execute('SELECT count(*) FROM work_items').fetchone()[0],
        )
        self.assertEqual(counts_after, counts_before)
        self.assertEqual(self.guard_calls, [])
        self.assertEqual(self.app.state, {})

    def test_start_block_revalidates_duration_and_time_at_click(self):
        now = dt.datetime.combine(dt.date.today(), dt.time(10, 0))
        wid = worklog.create(self.app.db, 'Deep work', 'research', estimate_minutes=30, now=int(now.timestamp()))
        b_orig = {
            'start': now + dt.timedelta(hours=1),
            'end': now + dt.timedelta(hours=1, minutes=25),
            'minutes': 25,
            'item': {'title': 'Deep work', 'kind': 'work', 'work_id': wid, 'due_at': None},
            'step': '',
        }
        presented_orig = planning.present_plan({'blocks': [b_orig], 'shortfalls': [], 'free_minutes': 25}, now=now)
        group_snapshot = presented_orig['today_groups'][0]
        self.assertEqual(group_snapshot['start_minutes'], 25)

        b_shifted = dict(b_orig, start=b_orig['start'] + dt.timedelta(minutes=30),
                         end=b_orig['end'] + dt.timedelta(minutes=30))
        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_shifted], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now
            self.win._start_block(group_snapshot)
            start_spy.assert_not_called()

        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_orig], 'free_minutes': 15}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now
            self.win._start_block(group_snapshot)
            start_spy.assert_not_called()

        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_orig], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now
            self.win._start_block(group_snapshot)
            start_spy.assert_called_once_with(candidate=group_snapshot['item'], minutes=25)

        # Raw legacy block dict must refresh instead of bypassing B5 revalidation.
        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_orig], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now
            self.win._start_block(b_orig)
            start_spy.assert_not_called()

        # Changed deadline must refresh instead of starting silently.
        b_due = dict(b_orig, item=dict(b_orig['item'], due_at=int((now + dt.timedelta(hours=3)).timestamp())))
        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_due], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now
            self.win._start_block(group_snapshot)
            start_spy.assert_not_called()

        # Active interval checks reject shifted intervals, allow same-minute seconds, and reject minute rollover.
        now_act = dt.datetime.combine(dt.date.today(), dt.time(10, 15, 2))
        b_act = {
            'start': dt.datetime.combine(dt.date.today(), dt.time(10, 0, 2)),
            'end': dt.datetime.combine(dt.date.today(), dt.time(10, 45, 2)),
            'minutes': 25,
            'item': {'title': 'Deep work', 'kind': 'work', 'work_id': wid, 'due_at': None},
            'step': '',
        }
        act_snap = planning.present_plan(
            {'blocks': [b_act], 'shortfalls': [], 'free_minutes': 25}, now=now_act
        )['today_groups'][0]
        b_act_shifted = dict(
            b_act,
            start=dt.datetime.combine(dt.date.today(), dt.time(10, 5)),
            end=dt.datetime.combine(dt.date.today(), dt.time(10, 50)),
        )
        b_act_same_min = dict(
            b_act,
            start=dt.datetime.combine(dt.date.today(), dt.time(10, 0, 45)),
            end=dt.datetime.combine(dt.date.today(), dt.time(10, 45, 45)),
        )
        b_act_next_min = dict(
            b_act,
            start=dt.datetime.combine(dt.date.today(), dt.time(10, 1, 1)),
            end=dt.datetime.combine(dt.date.today(), dt.time(10, 46, 1)),
        )
        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_act_shifted], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now_act
            self.win._start_block(act_snap)
            start_spy.assert_not_called()

        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_act_same_min], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now_act.replace(second=45)
            self.win._start_block(act_snap)
            start_spy.assert_called_once_with(candidate=act_snap['item'], minutes=25)

        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_act_next_min], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now_act
            self.win._start_block(act_snap)
            start_spy.assert_not_called()

        # Future reminder group must never start from a suggestion action.
        b_future_rem = dict(
            b_orig,
            item=dict(b_orig['item'], not_before=int((now + dt.timedelta(hours=1)).timestamp())),
        )
        with patch.object(ui, 'dt', wraps=dt) as clock, \
                patch.object(self.win, '_study_plan', return_value={'blocks': [b_future_rem], 'free_minutes': 25}), \
                patch.object(self.app, 'start_next') as start_spy:
            clock.datetime.now.return_value = now
            self.win._start_block(group_snapshot)
            start_spy.assert_not_called()


if __name__ == '__main__':
    unittest.main()
