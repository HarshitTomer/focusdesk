import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import academics
import core
import goals
import study
import worklog


class StudyComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = core.setup(self.root, self.root, self.root)
        self.addCleanup(self.db.close)
        self.dates = ['2030-04-01', '2030-04-02']
        self.now = int(dt.datetime(2030, 3, 31, 9).timestamp())

    def plan(self, dates=None):
        with patch('study.secrets.randbelow', return_value=1):
            study.plan_pair(self.db, dates or self.dates, ['Paper A', 'Paper B'],
                            '09:30', 90, 'research', self.now)
        return study.days(self.db)

    def test_pair_contexts_migrate_validate_and_keep_one_reminder(self):
        self.db.execute('ALTER TABLE study_days DROP COLUMN note')
        study.migrate(self.db)
        study.migrate(self.db)
        gid = goals.save(self.db, 'Papers', 'daily', 'minutes', 30)
        cid = academics.save_course(self.db, 'ML', goal_id=gid)
        first = dict(course_id=cid, action=' Read abstract ', resource='https://arxiv.org/', note=' TA duty ')
        args = (self.db, self.dates, ['A', 'B'], '10:00', 45, 'research', self.now)
        for bad in [dict(resource='relative'), dict(course_id=999), dict(goal_id=True), dict(note='a'*241)]:
            with self.assertRaises(ValueError):
                study.plan_pair(*args, contexts=[first, bad])
        self.assertEqual(worklog.list_work(self.db), [])
        study.plan_pair(*args, contexts=[first, dict(goal_id=gid, note='Lab')])
        second, saved = study.days(self.db)
        self.assertEqual((saved['action'], saved['note'], saved['resource']),
                         ('Read abstract', 'TA duty', 'https://arxiv.org/'))
        self.assertEqual((saved['goal_id'], saved['course_id']), (gid, cid))
        self.assertEqual((second['note'], second['goal_id'], second['course_id']), ('Lab', gid, None))
        self.assertEqual(self.db.execute('SELECT count(*) FROM appointments').fetchone()[0], 1)

    def test_no_enrollment_or_profile_changes(self):
        original = core.config(self.root)
        self.assertEqual(study.days(self.db), [])
        focus, usual = self.plan()
        self.assertEqual(focus['routine'], 'Focusdesk')
        self.assertEqual(usual['routine'], 'Usual routine')
        self.assertEqual(focus['deadline'] - focus['planned'], 5400)
        self.assertEqual(focus['pair'], usual['pair'])
        self.assertIsNone(worklog.pending_for(self.db, usual['work_id']))
        self.assertFalse(worklog.pending_for(self.db, focus['work_id'])['automatic'])
        self.assertEqual(core.config(self.root), original)
        self.assertFalse(self.db.execute('SELECT 1 FROM sessions').fetchone())
        self.assertEqual(worklog.list_work(self.db, self.now, today='2030-03-31'), [])
        items = worklog.list_work(self.db, usual['planned'], today=self.dates[0])
        self.assertEqual([item['task'] for item in items], ['Paper A'])

    def test_invalid_pair_does_not_leave_orphan_work(self):
        self.plan()
        for dates in (('2030-04-04', '2030-04-01'), ('2030-04-05', '2030-04-05'),
                      ('2030-03-30', '2030-04-06'), ('invalid', '2030-04-06')):
            with self.assertRaises(ValueError):
                self.plan(dates)
        self.assertEqual(len(worklog.list_work(self.db)), 2)
        self.assertEqual(len(study.days(self.db)), 2)
        self.assertEqual(self.db.execute('SELECT count(*) FROM appointments').fetchone()[0], 1)

    def test_reporting_is_explicit_and_independent(self):
        focus, usual = self.plan()
        deadline = focus['deadline']
        with self.assertRaises(ValueError):
            study.report(self.db, focus['work_id'], 'Done on time', now=deadline - 1)
        for outcome, delay, interruptions in [('bad', 1, 1), ('Progress', 100, 0), ('Progress', 0, -1)]:
            with self.assertRaises(ValueError):
                study.report(self.db, focus['work_id'], outcome, delay, interruptions, now=deadline)
        study.report(self.db, usual['work_id'], 'Finished later', 0, 0, now=deadline)
        worklog.update(self.db, usual['work_id'], outcome='Done')
        worklog.update(self.db, focus['work_id'], outcome='Done')
        rows = study.days(self.db)
        self.assertEqual(study.compare(rows, deadline - 1)['Usual routine']['days'], 0)
        result = study.compare(rows, deadline)
        self.assertEqual(result['Usual routine']['on_time'], 0)
        self.assertEqual(result['Usual routine']['late'], 1)
        self.assertEqual(result['Usual routine']['median_delay'], 0)
        self.assertEqual(result['Usual routine']['interruptions'], 0)
        self.assertEqual(result['Focusdesk']['unknown'], 1)
        self.assertIsNone(result['Focusdesk']['interruptions'])
        self.assertIsNone(result['Focusdesk']['median_delay'])

    def test_skip_snooze_and_restart_preserve_original_deadline(self):
        focus, usual = self.plan()
        appt = worklog.pending_for(self.db, focus['work_id'])
        worklog.decide(self.db, appt['key'], 'snoozed', focus['planned'] + 600)
        worklog.decide(self.db, appt['key'], 'skipped')
        study.report(self.db, usual['work_id'], 'Done on time', 5, 1, now=focus['deadline'])
        study.report(self.db, focus['work_id'], "Didn't start", 15, None, now=focus['deadline'])
        again = core.setup(self.root, self.root, self.root)
        self.addCleanup(again.close)
        entries = study.days(again)
        self.assertEqual(entries[0]['planned'], focus['planned'])
        self.assertEqual(entries[0]['deadline'], focus['deadline'])
        result = study.compare(entries, focus['deadline'])
        self.assertEqual(result['Focusdesk']['missed'], 1)
        self.assertEqual(result['Focusdesk']['starts'], 0)
        self.assertEqual(result['Usual routine']['on_time'], 1)
        core.export_history(again, self.root / 'history.json')
        payload = json.loads((self.root / 'history.json').read_text())
        self.assertEqual(len(payload['study_days']), 2)
        worklog.erase(again)
        self.assertEqual(study.days(again), [])
        self.assertEqual(worklog.list_work(again), [])
