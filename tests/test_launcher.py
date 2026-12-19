"""Focused regression tests for Quick Launcher (Finding work)."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, Gtk

import academics
import core
import goals
import launcher
import worklog


def _find_widgets(root, widget_type):
    found = []
    if isinstance(root, widget_type):
        found.append(root)
    if isinstance(root, Gtk.Container):
        for child in root.get_children():
            found.extend(_find_widgets(child, widget_type))
    return found


def _clear_recency():
    launcher._RECENT_SELECTIONS.clear()
    launcher._SELECTION_SEQ = 0


class LauncherFindingWorkTests(unittest.TestCase):
    def setUp(self):
        _clear_recency()
        self.addCleanup(_clear_recency)

    def _make_db(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        db = core.setup(root, root, root)
        self.addCleanup(db.close)
        return db

    def test_exact_title_and_course_code_including_work_outrank_partial(self):
        db = self._make_db()
        cs218 = academics.save_course(db, 'Algorithms', code='CS 218')
        cs2180 = academics.save_course(db, 'Seminar', code='CS 2180')
        cs219 = academics.save_course(db, 'Systems', code='CS 219')
        goal_id = goals.save(db, 'CS 218', 'daily', 'minutes', 30)

        w_exact_title = worklog.create(db, 'CS 218', 'research', source='manual')
        w_in_code = worklog.create(db, 'Read chapter 1', 'research', source='course', course_id=cs218)
        w_other_prefix = worklog.create(db, 'CS 218 notes', 'research', source='course', course_id=cs219)
        w_other_partial = worklog.create(db, 'Compare CS 2180', 'research', source='course', course_id=cs219)
        w_goal_only = worklog.create(db, 'Daily drills', 'research', source='goal', goal_id=goal_id)

        results = launcher.palette_items(db, 'cs 218')
        order = [(i['kind'], i['work_id'], i['course_id'], i['title']) for i in results]
        idx_exact_title = next(i for i, x in enumerate(order) if x[1] == w_exact_title)
        idx_course = next(i for i, x in enumerate(order) if x[0] == 'course' and x[2] == cs218)
        idx_in_code = next(i for i, x in enumerate(order) if x[1] == w_in_code)
        idx_other_prefix = next(i for i, x in enumerate(order) if x[1] == w_other_prefix)
        idx_course_prefix = next(i for i, x in enumerate(order) if x[0] == 'course' and x[2] == cs2180)
        idx_other_partial = next(i for i, x in enumerate(order) if x[1] == w_other_partial)
        idx_goal_only = next(i for i, x in enumerate(order) if x[1] == w_goal_only)

        self.assertLess(idx_exact_title, idx_course)
        self.assertLess(idx_course, idx_in_code)
        self.assertLess(idx_in_code, idx_other_prefix)
        self.assertLess(idx_in_code, idx_course_prefix)
        self.assertLess(idx_other_prefix, idx_other_partial)
        # Goal label matching query must not masquerade as an exact course code.
        self.assertLess(idx_in_code, idx_goal_only)

        # Space-less course code query still ranks exact code work ahead of prefix/partial.
        compact = launcher.palette_items(db, 'cs218')
        c_idx_course = next(i for i, x in enumerate(compact) if x['kind'] == 'course' and x['course_id'] == cs218)
        c_idx_in_code = next(i for i, x in enumerate(compact) if x['work_id'] == w_in_code)
        c_idx_course_prefix = next(i for i, x in enumerate(compact) if x['kind'] == 'course' and x['course_id'] == cs2180)
        self.assertLess(c_idx_course, c_idx_in_code)
        self.assertLess(c_idx_in_code, c_idx_course_prefix)

    def test_recent_explicit_selection_breaks_ties_without_beating_exact(self):
        first = {'kind': 'work', 'title': 'Submit lab', 'label': '', 'course_code': '', 'work_id': 11}
        second = {'kind': 'work', 'title': 'Submit lab', 'label': '', 'course_code': '', 'work_id': 12}
        exact = {'kind': 'work', 'title': 'lab', 'label': '', 'course_code': '', 'work_id': 13}

        self.assertEqual([i['work_id'] for i in launcher._filter_palette([first, second], 'lab')], [11, 12])

        launcher._record_selection(second)
        self.assertEqual([i['work_id'] for i in launcher._filter_palette([first, second], 'lab')], [12, 11])

        # Recency only breaks ties; exact title still beats partial match.
        ordered = launcher._filter_palette([first, second, exact], 'lab')
        self.assertEqual([i['work_id'] for i in ordered], [13, 12, 11])

        # More recent explicit selection wins over older selection.
        launcher._record_selection(first)
        self.assertEqual([i['work_id'] for i in launcher._filter_palette([first, second], 'lab')], [11, 12])

    def test_duplicate_titles_disambiguate_course_due_action_and_id(self):
        db = self._make_db()
        cs218 = academics.save_course(db, 'Algorithms', code='CS 218')
        ee204 = academics.save_course(db, 'Signals', code='EE 204')
        due_at = int((dt.datetime.now() + dt.timedelta(days=2)).timestamp())

        w_a = worklog.create(
            db, 'Submit lab', 'research', source='course', course_id=cs218,
            action='Push repo', due_at=due_at,
        )
        w_b = worklog.create(
            db, 'Submit lab', 'research', source='course', course_id=ee204,
            action='Upload PDF',
        )
        items = {i['work_id']: i for i in launcher.palette_items(db, 'Submit lab') if i['kind'] == 'work'}
        self.assertTrue(items[w_a]['subtitle'].startswith('CS 218 · '))
        self.assertIn('Push repo', items[w_a]['subtitle'])
        self.assertIn('Due', items[w_a]['subtitle'])
        self.assertTrue(items[w_b]['subtitle'].startswith('EE 204 · '))
        self.assertIn('Upload PDF', items[w_b]['subtitle'])
        self.assertNotEqual(items[w_a]['subtitle'], items[w_b]['subtitle'])

        # Identical metadata still disambiguates via work ID.
        w_c = worklog.create(db, 'Untitled check', 'research', source='manual')
        w_d = worklog.create(db, 'Untitled check', 'research', source='manual')
        dups = {i['work_id']: i for i in launcher.palette_items(db, 'Untitled check') if i['kind'] == 'work'}
        self.assertIn(f'#{w_c}', dups[w_c]['subtitle'])
        self.assertIn(f'#{w_d}', dups[w_d]['subtitle'])
        self.assertNotEqual(dups[w_c]['subtitle'], dups[w_d]['subtitle'])

    def test_dialog_preserves_query_and_id_on_refresh_records_selection_and_restores_focus(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')

        parent = Gtk.Window()
        box = Gtk.Box()
        btn = Gtk.Button(label='Original')
        box.add(btn)
        parent.add(box)
        parent.show_all()
        btn.grab_focus()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

        items = [
            {'kind': 'work', 'kind_label': 'Task', 'title': 'Alpha lab', 'label': '', 'course_code': '', 'subtitle': '', 'work_id': 1, 'resource': ''},
            {'kind': 'work', 'kind_label': 'Task', 'title': 'Beta lab', 'label': '', 'course_code': '', 'subtitle': '', 'work_id': 2, 'resource': ''},
        ]
        app = SimpleNamespace(state={}, db=SimpleNamespace(total_changes=1))
        executed = []
        opened = []

        def open_dlg():
            return launcher.open_palette_dialog(
                parent,
                app,
                collect_items=lambda *_a, **_k: [dict(it) for it in items],
                open_uri=opened.append,
                execute_item=executed.append,
                styled=lambda w, _c: w,
                clear_children=lambda c: [c.remove(ch) for ch in c.get_children()],
            )

        dlg = open_dlg()
        try:
            entry = _find_widgets(dlg, Gtk.Entry)[0]
            listbox = _find_widgets(dlg, Gtk.ListBox)[0]
            entry.set_text('lab')
            listbox.select_row(listbox.get_row_at_index(1))

            # Rename and change course/subtitle of work_id=2 while reordering catalog.
            app.db.total_changes = 2
            items[:] = [
                {'kind': 'work', 'kind_label': 'Task', 'title': 'Zero lab', 'label': '', 'course_code': '', 'subtitle': '', 'work_id': 0, 'resource': ''},
                {'kind': 'work', 'kind_label': 'Task', 'title': 'Alpha lab', 'label': '', 'course_code': '', 'subtitle': '', 'work_id': 1, 'resource': ''},
                {'kind': 'work', 'kind_label': 'Task', 'title': 'Beta lab renamed', 'label': 'CS 218', 'course_code': 'CS 218', 'subtitle': 'CS 218', 'work_id': 2, 'course_id': 9, 'resource': ''},
            ]
            # Trigger revision refresh via Enter (stale catalog path).
            enter = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            enter.keyval = Gdk.KEY_Return
            enter.state = 0
            entry.emit('key-press-event', enter)

            self.assertEqual(entry.get_text(), 'lab')
            self.assertEqual(executed, [])
            sel = listbox.get_selected_row()
            self.assertEqual(sel.get_index(), 2)
            self.assertIn('Beta lab renamed', [l.get_text() for l in _find_widgets(sel, Gtk.Label)])

            # Shift+Enter with empty resource must not record selection or open URI.
            shift_enter = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            shift_enter.keyval = Gdk.KEY_Return
            shift_enter.state = Gdk.ModifierType.SHIFT_MASK
            entry.emit('key-press-event', shift_enter)
            self.assertEqual(opened, [])
            self.assertEqual(launcher._selection_recency(items[2]), 0)

            # Pressing Enter again confirms and records explicit selection (without restoring prior focus).
            btn.grab_focus = MagicMock()
            with patch.object(btn, 'get_mapped', return_value=True):
                entry.emit('key-press-event', enter)
            self.assertEqual([it['work_id'] for it in executed], [2])
            self.assertGreater(launcher._selection_recency(items[2]), 0)
            btn.grab_focus.assert_not_called()

            # Reopening and searching 'lab' ranks recently selected work_id=2 first.
            dlg2 = open_dlg()
            try:
                entry2 = _find_widgets(dlg2, Gtk.Entry)[0]
                listbox2 = _find_widgets(dlg2, Gtk.ListBox)[0]
                entry2.set_text('lab')
                top = listbox2.get_row_at_index(0)
                self.assertIn('Beta lab renamed', [l.get_text() for l in _find_widgets(top, Gtk.Label)])
                self.assertEqual(listbox2.get_selected_row().get_index(), 0)

                # Escape restores original focus once; DELETE_EVENT afterward does not double-fire.
                esc = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
                esc.keyval = Gdk.KEY_Escape
                esc.state = 0
                with patch.object(btn, 'get_mapped', return_value=True):
                    entry2.emit('key-press-event', esc)
                    dlg2.emit('response', Gtk.ResponseType.DELETE_EVENT)
                btn.grab_focus.assert_called_once()
            finally:
                if dlg2.get_visible():
                    dlg2.destroy()
        finally:
            if dlg.get_visible():
                dlg.destroy()
            parent.destroy()


if __name__ == '__main__':
    unittest.main()
