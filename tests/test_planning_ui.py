import ast
import datetime as dt
from pathlib import Path
from types import MappingProxyType
import unittest

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

import planning_ui


def _collect(widget, kind):
    found = []
    if isinstance(widget, kind):
        found.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found.extend(_collect(child, kind))
    return found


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
            {'blocks': [], 'shortfalls': []},
            lambda _block: None,
            now=dt.datetime(2026, 12, 14, 10, 0),
        )

        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertNotIn('stale row', texts)
        self.assertTrue(any('No study blocks planned' in t for t in texts))
        self.assertEqual(_collect(box, Gtk.Button), [])

    def test_render_plan_chronological_order_eligibility_collapsed_future_and_shortfalls(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        now = dt.datetime(2026, 12, 14, 10, 15)

        b_tomorrow = MappingProxyType({
            'start': dt.datetime(2026, 12, 15, 9, 0),
            'end': dt.datetime(2026, 12, 15, 9, 45),
            'minutes': 45,
            'item': MappingProxyType({'title': 'Tomorrow reading', 'kind': 'work'}),
            'step': 'Read section 2',
        })
        b_later_today = MappingProxyType({
            'start': dt.datetime(2026, 12, 14, 15, 0),
            'end': dt.datetime(2026, 12, 14, 15, 45),
            'minutes': 45,
            'item': MappingProxyType({'title': 'Afternoon practice', 'kind': 'goal'}),
            'step': '',
        })
        b_now = MappingProxyType({
            'start': dt.datetime(2026, 12, 14, 10, 0),
            'end': dt.datetime(2026, 12, 14, 10, 50),
            'minutes': 50,
            'item': MappingProxyType({'title': 'Current lab', 'kind': 'assessment'}),
            'step': 'Open starter file',
        })
        b_past_today = MappingProxyType({
            'start': dt.datetime(2026, 12, 14, 8, 0),
            'end': dt.datetime(2026, 12, 14, 8, 30),
            'minutes': 30,
            'item': MappingProxyType({'title': 'Morning warmup', 'kind': 'work'}),
            'step': '',
        })
        b_day_after = MappingProxyType({
            'start': dt.datetime(2026, 12, 16, 11, 0),
            'end': dt.datetime(2026, 12, 16, 12, 0),
            'minutes': 60,
            'item': MappingProxyType({'title': 'Wednesday review', 'kind': 'work'}),
            'step': 'Outline proofs',
        })

        plan = MappingProxyType({
            'blocks': (b_tomorrow, b_later_today, b_day_after, b_now, b_past_today),
            'shortfalls': (MappingProxyType({'title': 'Problem set 4', 'minutes': 75}),),
        })

        started = []
        planning_ui.render_plan(box, plan, started.append, now=now)

        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertLess(texts.index('Morning warmup'), texts.index('Current lab'))
        self.assertLess(texts.index('Current lab'), texts.index('Afternoon practice'))
        self.assertIn('08:00–08:30 · 30m', texts)
        self.assertIn('10:00–10:50 · 50m', texts)
        self.assertIn('Next · Open starter file', texts)
        self.assertIn('15:00–15:45 · 45m', texts)
        self.assertIn('Problem set 4', texts)
        self.assertIn('1h 15m left', texts)

        buttons = _collect(box, Gtk.Button)
        self.assertEqual([btn.get_label() for btn in buttons], ['Start', 'Start early'])
        buttons[0].clicked()
        buttons[1].clicked()
        self.assertEqual(started, [b_now, b_later_today])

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

    def test_render_plan_start_boundary_conditions(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        start = dt.datetime(2026, 12, 14, 14, 0)
        end = dt.datetime(2026, 12, 14, 14, 45)
        block = {
            'start': start,
            'end': end,
            'minutes': 45,
            'item': {'title': 'Boundary task', 'kind': 'work'},
            'step': '',
        }
        plan = {'blocks': [block], 'shortfalls': []}

        early = start - dt.timedelta(hours=1)
        planning_ui.render_plan(box, dict(plan, free_minutes=15), lambda _b: None, now=early)
        self.assertEqual([b.get_label() for b in _collect(box, Gtk.Button)], ['Start early'])
        planning_ui.render_plan(box, dict(plan, free_minutes=9), lambda _b: None, now=early)
        self.assertEqual(_collect(box, Gtk.Button), [])

        planning_ui.render_plan(box, dict(plan, break_notice='Lunch until 14:00', manual_minutes=25),
                                lambda _b: None, now=early)
        self.assertEqual([b.get_label() for b in _collect(box, Gtk.Button)], ['Start anyway'])

        planning_ui.render_plan(box, plan, lambda _b: None, now=start)
        self.assertEqual([b.get_label() for b in _collect(box, Gtk.Button)], ['Start'])

        planning_ui.render_plan(box, plan, lambda _b: None, now=end)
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
            'item': {'title': 'Active block', 'kind': 'work'},
            'step': '',
        }
        b2 = {
            'start': early,
            'end': early + dt.timedelta(minutes=30),
            'minutes': 30,
            'item': {'title': 'Earlier block', 'kind': 'work'},
            'step': '',
        }
        started = []
        planning_ui.render_plan(box, {'blocks': [b1, b2], 'shortfalls': []}, started.append, now=now)

        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertLess(texts.index('Earlier block'), texts.index('Active block'))
        self.assertIn('12:00–12:30 · 30m', texts)
        buttons = _collect(box, Gtk.Button)
        self.assertEqual(len(buttons), 1)
        buttons[0].clicked()
        self.assertEqual(started, [b1])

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
                'item': {'title': f'{unsafe} #{idx}', 'kind': 'work'},
                'step': f'Step {unsafe}',
            })
        plan = {
            'blocks': blocks,
            'shortfalls': [{'title': f'Shortfall {unsafe}', 'minutes': 20}],
        }

        planning_ui.render_plan(box, plan, lambda _b: None, now=now)

        scrolls = _collect(box, Gtk.ScrolledWindow)
        self.assertEqual(len(scrolls), 1)
        scroll = scrolls[0]
        self.assertTrue(scroll.get_propagate_natural_height())
        self.assertEqual(scroll.get_max_content_height(), planning_ui.MAX_PLAN_HEIGHT)
        content = scroll.get_child().get_child()
        self.assertLessEqual(scroll.get_preferred_height()[1], planning_ui.MAX_PLAN_HEIGHT)
        self.assertLess(scroll.get_preferred_height()[1], content.get_preferred_height()[1])

        labels = _collect(box, Gtk.Label)
        self.assertTrue(all(not lbl.get_use_markup() for lbl in labels))
        texts = [lbl.get_text() for lbl in labels]
        self.assertIn(f'{unsafe} #0', texts)
        self.assertIn(f'Next · Step {unsafe}', texts)
        self.assertIn(f'Shortfall {unsafe}', texts)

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
            box, {'blocks': [], 'shortfalls': shortfalls}, None, now=now,
            on_edit=lambda kind, ident: edited.append((kind, ident)),
        )
        texts = [lbl.get_text() for lbl in _collect(box, Gtk.Label)]
        self.assertIn('90 min remaining · 40 min free before Fri 16:00 · 50 min short', texts)
        self.assertIn('50 min remaining (estimated) · 25 min free before Fri 16:00 · 25 min short', texts)
        for btn in _collect(box, Gtk.Button):
            btn.clicked()
        self.assertEqual(edited, [('work', 11), ('assessment', 22)])


if __name__ == '__main__':
    unittest.main()
