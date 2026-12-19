"""Pure-data tests for Ticket F4–F5 launcher_data (no GTK imports)."""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

import academics
import core
import launcher_data
import worklog


class LauncherDataTests(unittest.TestCase):
    def setUp(self):
        launcher_data._RECENT_SELECTIONS.clear()
        launcher_data._SELECTION_SEQ = 0
        self.addCleanup(launcher_data._RECENT_SELECTIONS.clear)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db = core.setup(root, root, root)
        self.addCleanup(self.db.close)
        self.day = dt.date(2026, 4, 6)
        self.now = dt.datetime.combine(self.day, dt.time(9, 40))
        self.cfg = core.BASE | {'minutes': 25, 'schedule': []}

    def _trace(self, fn):
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            return fn(), queries
        finally:
            self.db.set_trace_callback(None)

    def test_module_has_no_gtk_dependency_and_navigation_commands_safe(self):
        self.assertNotIn('launcher_data', [m for m in sys.modules if 'gi.repository.Gtk' in m])
        items = launcher_data.palette_items(self.db, cfg=self.cfg, now=self.now)
        cmds = {i['title']: i for i in items if i['kind'] == 'command'}
        self.assertIn("Today's tasks", cmds)
        self.assertEqual((cmds["Today's tasks"]['command'], cmds["Today's tasks"]['page']), ('today_tasks', 8))
        self.assertIn('Open today in Day', cmds)
        self.assertEqual((cmds['Open today in Day']['command'], cmds['Open today in Day']['page']), ('open_today_day', 9))
        # No destructive reset/erase/delete commands.
        for title in cmds:
            lower = title.casefold()
            self.assertNotIn('reset', lower)
            self.assertNotIn('erase', lower)
            self.assertNotIn('delete', lower)

    def test_reminder_metadata_batched_before_due_single_row_and_zero_filter_sql(self):
        cs218 = academics.save_course(self.db, 'Algorithms', code='CS 218')
        ee204 = academics.save_course(self.db, 'Signals', code='EE 204')
        due_ts = int(dt.datetime.combine(self.day, dt.time(17, 0)).timestamp())
        cur_start = int(dt.datetime.combine(self.day, dt.time(9, 30)).timestamp())
        fut_start = int(dt.datetime.combine(self.day, dt.time(14, 0)).timestamp())
        held_start = int(dt.datetime.combine(self.day, dt.time(8, 0)).timestamp())

        w_cur = worklog.create(
            self.db, 'Study notes', 'research', source='course', course_id=cs218,
            due_at=due_ts, action='Draft metric', now=cur_start - 3600,
        )
        k_cur = worklog.book(self.db, w_cur, cur_start, False, minutes=90)

        w_fut = worklog.create(
            self.db, 'Study notes', 'research', source='course', course_id=ee204,
            due_at=due_ts, action='Read chapter 2', now=cur_start - 3600,
        )
        k_fut = worklog.book(self.db, w_fut, fut_start, True, minutes=45)

        w_held = worklog.create(
            self.db, 'Missed proof', 'research', source='manual', due_at=due_ts, now=held_start - 3600,
        )
        k_held = worklog.book(self.db, w_held, held_start, False, minutes=30)
        worklog.decide(self.db, k_held, 'held')

        before_changes = self.db.total_changes
        catalog, queries = self._trace(
            lambda: launcher_data.palette_items(self.db, cfg=self.cfg, now=self.now)
        )
        self.assertEqual(self.db.total_changes, before_changes)
        appt_queries = [q for q in queries if q.startswith('SELECT * FROM appointments WHERE decision IN')]
        self.assertEqual(len(appt_queries), 1)

        # Exactly one result per work item (no duplicate entry for a booked reminder).
        work_items = [i for i in catalog if i['kind'] == 'work']
        self.assertEqual(len([i for i in work_items if i['work_id'] == w_cur]), 1)
        self.assertEqual(len([i for i in work_items if i['work_id'] == w_fut]), 1)
        self.assertEqual(len([i for i in work_items if i['work_id'] == w_held]), 1)

        by_id = {i['work_id']: i for i in work_items}
        # Reminder metadata appears BEFORE due metadata (including duplicate disambiguation).
        cur_sub = by_id[w_cur]['subtitle']
        self.assertIn('Reminder today 09:30–11:00 · 90 min', cur_sub)
        self.assertIn('Due today 17:00', cur_sub)
        self.assertLess(cur_sub.index('Reminder today 09:30–11:00'), cur_sub.index('Due today 17:00'))
        self.assertEqual(by_id[w_cur]['reminder_key'], k_cur)
        self.assertTrue(by_id[w_cur]['reminder_is_current'])
        self.assertEqual(by_id[w_cur]['enter_hint'], 'start 90 min reminder')

        fut_sub = by_id[w_fut]['subtitle']
        self.assertIn('Auto-start today 14:00–14:45 · 45 min', fut_sub)
        self.assertLess(fut_sub.index('Auto-start today 14:00–14:45'), fut_sub.index('Due today 17:00'))
        self.assertEqual(by_id[w_fut]['reminder_key'], k_fut)
        self.assertFalse(by_id[w_fut]['reminder_is_current'])
        self.assertEqual(by_id[w_fut]['enter_hint'], 'start early · 45 min')

        held_sub = by_id[w_held]['subtitle']
        self.assertIn('Needs review today 08:00–08:30 · 30 min', held_sub)
        self.assertLess(held_sub.index('Needs review today'), held_sub.index('Due today 17:00'))
        self.assertEqual(by_id[w_held]['enter_hint'], 'review reminder')

        # Keystroke matching performs zero SQL.
        filtered, filter_queries = self._trace(
            lambda: launcher_data._filter_palette(catalog, 'cs 218 study')
        )
        self.assertEqual(filter_queries, [])
        self.assertEqual(filtered[0]['work_id'], w_cur)


if __name__ == '__main__':
    unittest.main()
