import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import core
import worklog


class WorkLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = core.setup(self.root, self.root, self.root)
        self.addCleanup(self.db.close)

    def test_planned_and_offline_results_survive_without_a_timer(self):
        wid = worklog.create(self.db, 'Draft', 'research', 'plan', action='Open figures')
        offline = worklog.create(self.db, 'Draft', 'research', 'manual log')
        worklog.update(self.db, offline, outcome='Progress', result='Wrote two paragraphs')
        key = worklog.book(self.db, wid, 5000, False)
        worklog.decide(self.db, key, 'snoozed', 5600)
        again = core.setup(self.root, self.root, self.root)
        self.addCleanup(again.close)
        self.assertEqual(worklog.appointment(again, key)['planned'], 5000)
        self.assertEqual(worklog.appointment(again, key)['due'], 5600)
        self.assertEqual(worklog.get(again, wid)['outcome'], '')
        self.assertEqual(worklog.get(again, offline)['result'], 'Wrote two paragraphs')
        worklog.update(again, wid, outcome='Done')
        self.assertEqual(worklog.appointment(again, key)['decision'], 'closed')
        self.assertEqual(len(worklog.list_work(again)), 2)

    def test_resource_and_clock(self):
        self.assertEqual(worklog.resource_uri(str(self.root)), self.root.as_uri())
        self.assertEqual(worklog.resource_uri('https://arxiv.org/'), 'https://arxiv.org/')
        path = self.root / 'test.desktop'
        path.touch()
        for value in ('javascript:alert(1)', 'file:///tmp/foo', '/bin/sh', str(path), 'relative', 'https://'):
            with self.assertRaises(ValueError):
                worklog.resource_uri(value)
        now = dt.datetime(2026, 12, 12, 21, 15)
        self.assertEqual(dt.datetime.fromtimestamp(worklog.next_time('09:00', now)), dt.datetime(2026, 12, 13, 9))

    def test_summary_distinguishes_skip_unknown_and_reported_start(self):
        for name in ('A', 'B', 'C', 'D'):
            wid = worklog.create(self.db, name, 'research')
            key = worklog.book(self.db, wid, 5000, False)
            if name == 'A':
                worklog.update(self.db, wid, outcome='Done', first_work=5600)
            if name == 'B':
                worklog.decide(self.db, key, 'skipped')
            if name == 'C':
                worklog.update(self.db, wid, outcome="Didn't start")
            if name == 'D':
                worklog.update(self.db, wid, outcome='Progress')
        text = worklog.summary(self.db, 0)
        self.assertIn('1 of 4', text)
        self.assertIn('1 did not start', text)
        self.assertIn('1 unreported', text)
        self.assertIn('10 min', text)

    def test_export_and_clear(self):
        wid = worklog.create(self.db, 'Draft', 'research')
        worklog.book(self.db, wid, 5000, False)
        core.add_subtask(self.db, 'Draft', 'Write', work_id=wid)
        core.add_park_item(self.db, 'Save this')
        core.export_history(self.db, self.root / 'export')
        payload = json.loads((self.root / 'export').read_text())
        for key in ('events', 'work_items', 'appointments', 'steps', 'saved_thoughts'):
            self.assertTrue(payload[key])
        worklog.erase(self.db)
        for table in ('events', 'work_items', 'appointments', 'subtasks', 'parking_lot'):
            self.assertFalse(self.db.execute(f'SELECT * FROM {table}').fetchall())
        self.assertTrue(core.config(self.root)['schedule'])

    def test_rename_work_item_preserves_and_syncs_subtasks(self):
        wid = worklog.create(self.db, 'Old title', 'research')
        core.add_subtask(self.db, 'Old title', 'Step one', work_id=wid)
        worklog.update(self.db, wid, task='New title')
        steps = core.list_subtasks(self.db, task='New title', work_id=wid)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]['title'], 'Step one')
        self.assertEqual(steps[0]['task'], 'New title')
        # Calling with work_id still finds subtasks even if caller passes a different task label.
        self.assertEqual(len(core.list_subtasks(self.db, task='Stale title', work_id=wid)), 1)
