"""Planner contract and desktop message path, using a disposable database."""
import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import uuid

import academics
import core
import planner
import worklog


class PlannerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        self.db = core.setup(root, root, root)
        self.addCleanup(self.db.close)
        self.site, self.key = planner.pair(self.db, 'https://planner.example')
        self.app = SimpleNamespace(db=self.db, state={}, starting=False, cfg=core.BASE | {'schedule': []})
        self.tomorrow = dt.date.today() + dt.timedelta(days=1)
        self.booking = dict(start=int(dt.datetime.combine(self.tomorrow, dt.time(10)).timestamp()), minutes=30)

    def send(self, op, args=None, request_id=None, *, fail=False):
        req = dict(version=1, op=op, key=self.key, args=args or {}, request_id=request_id or uuid.uuid4().hex)
        reply, changed = planner.handle(self.app, self.site, req)
        self.assertEqual(reply['ok'], not fail, reply)
        if fail:
            self.assertIsNone(changed)
        return reply

    def test_http_loopback_only_and_exact_port(self):
        self.site, self.key = planner.pair(self.db, 'http://127.0.0.1:43123/')
        self.send('context')
        for other in ['http://127.0.0.1:43124', 'http://localhost:43123', 'https://127.0.0.1:43123']:
            self.site = other
            self.send('context', fail=True)
        self.assertEqual(planner.pair(self.db, 'http://localhost:80')[0], 'http://localhost')
        self.assertEqual(planner.pair(self.db, 'https://muse.ai:443/')[0], 'https://muse.ai')
        for bad in ['http://muse.ai', 'http://localhost.example', 'http://127.0.0.1.example',
                    'http://localhost@other.example', 'http://localhost:7777/api', 'http://0.0.0.0']:
            with self.assertRaises(ValueError):
                planner.pair(self.db, bad)

    def test_pairing_privacy_and_revocation(self):
        with self.assertRaises(ValueError):
            planner.pair(self.db, 'http://planner.example')
        worklog.create(self.db, 'Private', 'research', resource='/private/folder')
        self.assertNotIn('/private', json.dumps(self.send('progress')))
        self.assertNotIn('delete', self.send('context')['commands'])
        self.site = 'https://other.example'
        self.send('context', fail=True)
        self.site = 'https://planner.example'
        planner.revoke(self.db, self.site)
        self.send('progress', fail=True)

    def test_atomic_schedule_move_cancel_and_retry(self):
        args = dict(fields={'task': 'CP', 'estimate_minutes': 45}, booking=self.booking)
        first = self.send('create', args, 'same-123')
        self.assertTrue(self.send('create', args, 'same-123')['replay'])
        self.send('create', {'fields': {'task': 'Changed'}}, 'same-123', fail=True)
        self.send('create', args, fail=True)
        tasks = self.send('progress')['tasks']
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]['reminder']['automatic'], 0)
        day = self.send('day', {'date': self.tomorrow.isoformat()})
        self.assertFalse(any(g['start'] <= self.booking['start'] < g['end'] for g in day['openings']))
        ref = dict(id=first['id'], revision=first['revision'])
        self.send('schedule', dict(ref, booking=self.booking), fail=True)
        moved = self.send('move', dict(ref, booking=dict(self.booking, start=self.booking['start']+600)))
        self.send('cancel', ref, fail=True)
        ref['revision'] = moved['revision']
        self.send('cancel', ref)
        self.assertIsNone(worklog.pending_for(self.db, first['id']))

    def test_edit_trash_restore_and_explicit_delete(self):
        wid = worklog.create(self.db, 'Lab', 'research')
        other = worklog.create(self.db, 'Lab', 'research')
        def ref():
            task = self.send('progress', {'id': wid})['tasks'][0]
            return dict(id=wid, revision=task['revision'])
        old = ref()
        self.send('edit', dict(old, fields={'task': 'New', 'action': 'Step', 'result': 'Finding'}))
        self.send('trash', old, fail=True)
        self.app.state = {'work_id': wid}
        self.send('trash', ref(), fail=True)
        self.app.state = {}
        self.send('schedule', dict(ref(), booking=self.booking))
        self.send('trash', ref())
        self.assertEqual([w['id'] for w in academics.list_tasks(self.db, trash=True)], [wid])
        self.assertFalse(academics.list_tasks(self.db, archived=True))
        self.send('delete', dict(ref(), confirm=f'DELETE {wid}'), fail=True)
        self.send('restore', ref())
        self.assertIsNone(worklog.pending_for(self.db, wid))
        self.assertEqual(worklog.get(self.db, wid)['result'], 'Finding')
        self.site, self.key = planner.pair(self.db, self.site, allow_purge=True)
        self.send('delete', dict(ref(), confirm=f'DELETE {wid}'), fail=True)
        self.send('trash', ref())
        self.send('delete', ref(), fail=True)
        self.send('delete', dict(ref(), confirm=f'DELETE {wid}'))
        self.assertIsNone(worklog.get(self.db, wid))
        self.assertEqual(worklog.get(self.db, other)['task'], 'Lab')

    def test_guide_checklist_and_history_erasure(self):
        self.assertIn('One-time instructions', self.send('guide')['guide'])
        created = self.send('create', {'fields': {'task': 'Practice'}})
        ref = dict(id=created['id'], revision=created['revision'])
        step = self.send('step', dict(ref, step={'title': 'Reproduce'}))
        self.send('archive', ref, fail=True)
        sid = self.send('progress')['tasks'][0]['steps'][0]['id']
        ref['revision'] = step['revision']
        change = self.send('step', dict(ref, step={'id': sid, 'done': True}))
        ref['revision'] = change['revision']
        self.send('archive', ref)
        self.assertEqual(self.send('progress', {'status': 'archived'})['tasks'][0]['steps'][0]['done'], 1)
        worklog.erase(self.db)
        self.send('context', fail=True)
        self.assertEqual(self.db.execute('SELECT count(*) FROM planner_receipts').fetchone()[0], 0)

    def test_progress_paging_and_logged_time(self):
        ids = [worklog.create(self.db, 'Practice', 'research') for _ in range(12)]
        with self.db:
            self.db.execute('INSERT INTO sessions(start,finish,work_id) VALUES(1,601,?)', (ids[-1],))
            self.db.execute('INSERT INTO focus_pauses VALUES(1,60,120)')
        first = self.send('progress')
        self.assertEqual(first['next_after'], ids[9])
        page = self.send('progress', {'after': first['next_after']})
        self.assertIsNone(page['next_after'])
        self.assertEqual([t['id'] for t in page['tasks']], ids[10:])
        self.assertEqual(page['tasks'][-1]['logged_seconds'], 540)

    def test_invalid_fields_and_conflicts(self):
        for fields in (None, {'task': 'Bad', 'resource': '/file'}, {'task': 'Bad', 'goal_id': 777},
                       {'task': 'Bad', 'estimate_minutes': -1}):
            self.send('create', dict(fields=fields), fail=True)
        self.send('create', dict(fields={'task': 'Bad'}, booking=dict(self.booking, automatic=True)), fail=True)
        self.assertEqual(self.send('progress')['tasks'], [])

    def test_long_term_permissions_and_goal_link(self):
        import agenda
        import goals
        self.send('goals', fail=True)  # Chrome grants remain separate.
        self.site, self.key = planner.pair_rest(self.db, True)
        planner.allow_management(self.db, 'goal_access', True)
        self.send('routines', fail=True)
        automatic = goals.save(self.db, 'Manual control', 'daily', 'minutes', 10,
                               reminder='16:00', automatic=True)
        row = self.send('goals', {'id': automatic})['goals'][0]
        self.send('edit_goal', dict(id=automatic, revision=row['revision'], fields={'target': 99}), fail=True)
        self.assertEqual(goals.get(self.db, automatic)['target'], 10)
        goal = self.send('create_goal', dict(fields=dict(name='Practice', period='weekly', unit='minutes',
                                                        target=100, reminder='10:00')))
        planner.allow_management(self.db, 'routine_access', True)
        fields = dict(title='Practice', kind='focus', weekdays='0123456', clock='10:00', minutes=30,
                      goal_id=goal['id'], first_day=self.tomorrow.isoformat(),
                      end_day=(self.tomorrow + dt.timedelta(days=6)).isoformat())
        routine = self.send('create_routine', dict(fields=fields))
        events = agenda.day_events(self.db, self.tomorrow, self.app.cfg)
        matches = [e for e in events if e.get('slot', {}).get('goal_id') == goal['id']]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['block']['id'], routine['id'])
        self.assertFalse(matches[0]['slot']['automatic'])
        planner.allow_management(self.db, 'routine_access', False)
        self.send('end_routine', dict(id=routine['id'], revision=routine['revision']), fail=True)

    def test_erase_revokes_credentials_and_preserves_settings_and_timetable(self):
        import academics
        cid = academics.save_course(self.db, 'Algorithms', code='CS 201', today=self.tomorrow)
        academics.save_slot(self.db, cid, 1, '11:00', '12:00')
        cfg = core.config(self.root)
        cfg['schedule'] = [{
            'days': [0, 1, 2, 3, 4], 'time': '09:00', 'task': 'Morning research',
            'profile': 'research', 'enabled': True, 'automatic': False,
        }]
        core.write(self.root / 'settings.json', cfg)
        rest_site, rest_key = planner.pair_rest(self.db, True)
        created = self.send('create', {'fields': {'task': 'Graph lab'}})
        self.assertEqual(self.db.execute('SELECT count(*) FROM planner_receipts').fetchone()[0], 1)
        counts = worklog.erase_counts(self.db)
        self.assertEqual(counts['planner_clients'], 2)
        self.assertNotIn(self.key, str(counts))
        self.assertNotIn(rest_key, str(counts))

        worklog.erase(self.db)

        self.send('context', fail=True)
        rest_reply, _ = planner.handle(
            self.app, rest_site, dict(version=1, op='context', key=rest_key, args={}, request_id=uuid.uuid4().hex))
        self.assertFalse(rest_reply['ok'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM planner_clients').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM planner_receipts').fetchone()[0], 0)
        self.assertEqual(core.config(self.root)['schedule'], cfg['schedule'])
        self.assertEqual(len(academics.all_courses(self.db)), 1)
        self.assertEqual(len(academics.list_slots(self.db, cid)), 1)
