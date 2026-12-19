"""Optional dependency. Exercise the real HTTP and Unix datagram boundary in isolation."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

import core
import planner

try:
    from aiohttp.test_utils import TestClient, TestServer
    import planner_api
except ModuleNotFoundError as exc:
    if exc.name != 'aiohttp':
        raise
    raise unittest.SkipTest('Install python3-aiohttp for the optional API')


class API(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        db = self.db = core.setup(root, root, root)
        self.addCleanup(db.close)
        self.app = app = SimpleNamespace(db=db, state={}, starting=False, cfg=core.BASE | {'schedule': []})
        run = patch.object(planner_api.native, 'RUN', root)
        run.start()
        self.addCleanup(run.stop)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.bind(str(root / 'command'))
        self.addCleanup(sock.close)
        loop = asyncio.get_running_loop()

        def dispatch():
            data, address = sock.recvfrom(8192)
            envelope = json.loads(data[8:])
            result, _ = planner.handle(app, envelope['origin'], envelope['request'])
            sock.sendto(json.dumps(dict(plannerReply=envelope['call'], result=result)).encode(), address)

        loop.add_reader(sock, dispatch)
        self.addCleanup(loop.remove_reader, sock)
        self.client = TestClient(TestServer(planner_api.create_app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_grants_and_retry(self):
        url = '/v1/context'
        self.assertEqual((await self.client.get(url)).status, 401)
        _, key = planner.pair_rest(self.db)
        headers = {'Authorization': 'Bearer ' + key, 'Idempotency-Key': 'example-01'}
        ctx = await self.client.get(url, headers=headers)
        self.assertEqual((await ctx.json())['commands'], list(planner.READS))
        tasks = '/v1/tasks'
        tomorrow = dt.date.today() + dt.timedelta(days=1)
        body = dict(fields=dict(task='CP'), booking=dict(
            start=int(dt.datetime.combine(tomorrow, dt.time(10)).timestamp()), minutes=30))
        self.assertEqual((await self.client.post(tasks, headers=headers, json=body)).status, 403)
        origin, key = planner.pair_rest(self.db, True)
        self.assertEqual((await self.client.get(url, headers=headers)).status, 401)
        headers['Authorization'] = 'Bearer ' + key
        created = await (await self.client.post(tasks, headers=headers, json=body)).json()
        self.assertTrue(created['ok'], created)
        replay = await (await self.client.post(tasks, headers=headers, json=body)).json()
        self.assertTrue(replay['replay'])
        resp = await self.client.get('/v1/progress?id=' + str(created['id']), headers=headers)
        self.assertTrue((await resp.json())['tasks'][0]['reminder'])
        item = tasks + '/' + str(created['id'])
        headers['Idempotency-Key'] = 'example-02'
        ref = dict(revision=created['revision'])
        self.assertEqual((await self.client.post(item+'/trash', headers=headers, json=ref)).status, 200)
        self.assertEqual((await self.client.post(item+'/delete', headers=headers, json=ref)).status, 404)
        planner.revoke(self.db, origin)
        self.assertEqual((await self.client.get(url, headers=headers)).status, 401)

    async def test_optional_day_planning(self):
        import agenda
        import academics
        import goals
        import worklog

        _, key = planner.pair_rest(self.db, True)
        headers = {'Authorization': 'Bearer ' + key}

        async def get(path, status=200):
            response = await self.client.get('/v1/' + path, headers=headers)
            self.assertEqual(response.status, status)
            return await response.json()

        async def post(path, body, token, status=200):
            response = await self.client.post('/v1/blocks' + path, json=body,
                                              headers={**headers, 'Idempotency-Key': token})
            self.assertEqual(response.status, status, await response.text())
            return await response.json()

        await get('outlook', 403)
        await get('review', 403)
        await post('', {}, 'no-grant', 403)
        planner.allow_day_planning(self.db, True)
        self.assertIn('reserve', (await get('context'))['commands'])
        today = dt.date.today()
        yesterday = today - dt.timedelta(days=1)
        tomorrow = today + dt.timedelta(days=1)
        cid = academics.save_course(self.db, 'Algorithms')
        academics.save_assessment(self.db, cid, 'Midterm', due_day=tomorrow.isoformat())
        gid = goals.save(self.db, 'CP', 'weekly', 'minutes', 120)
        wid = worklog.create(self.db, 'Trace duplicates', 'research', goal_id=gid)
        stamp = int(agenda.at(yesterday, '10:00').timestamp())
        with self.db:
            self.db.execute('INSERT INTO sessions(start,finish,work_id,note) VALUES(?,?,?,?)',
                            (stamp, stamp+900, wid, 'personal journal'))
            self.db.execute('INSERT INTO focus_pauses VALUES(?,?,?)', (stamp, stamp+60, stamp+120))
            worklog.update(self.db, wid, manual_day=yesterday.isoformat(), manual_minutes=5)
        review = await get('review')
        self.assertNotIn('personal journal', json.dumps(review))
        self.assertEqual(review['days'][-2]['tasks'], [dict(id=wid, logged_seconds=1140)])
        self.assertEqual(len(review['goals'][0]['weeks']), 4)
        self.assertEqual(review['assessments'][0]['title'], 'Midterm')
        manual = agenda.save_block(self.db, tomorrow, 'Library', '11:00', 30, 'fixed')
        body = dict(title='Walk', kind='break', booking=dict(
            start=int(agenda.at(tomorrow, '10:00').timestamp()), minutes=20))
        first = await post('', body, 'block-01')
        self.assertTrue((await post('', body, 'block-01'))['replay'])
        await post('', body, 'block-02', 409)
        await get('outlook?days=8', 400)
        days = (await get('outlook'))['days']
        self.assertEqual(len(days), 7)
        walk = next(e for e in days[1]['busy'] if e['title'] == 'Walk')
        self.assertEqual(walk['block_id'], first['id'])
        self.assertNotIn('block_id', next(e for e in days[1]['busy'] if e['title'] == 'Library'))
        ref = dict(revision=walk['revision'])
        await post(f'/{manual}/release', ref, 'block-03', 409)
        move = f"/{first['id']}/reschedule"
        await post(move, dict(ref, booking=dict(start=body['booking']['start']+3600, minutes=20)),
                   'block-04', 409)
        moved = await post(move, dict(ref, booking=dict(start=body['booking']['start']+600, minutes=20)),
                           'block-05')
        await post(move, dict(ref, booking=body['booking']), 'block-06', 409)
        await post(f"/{moved['id']}/release", dict(revision=moved['revision']), 'block-07')
        self.assertEqual([b['id'] for b in agenda.blocks_on(self.db, tomorrow)], [manual])
        planner.allow_day_planning(self.db, False)
        await get('review', 403)
        await get('progress')

    async def test_academic_and_goal_permissions(self):
        import academics
        import worklog

        _, key = planner.pair_rest(self.db, True)
        headers = {'Authorization': 'Bearer ' + key}
        today = dt.date.today()

        async def call(method, path, data=None, status=200, token=None):
            if data is not None:
                headers['Idempotency-Key'] = token or uuid.uuid4().hex
            response = await self.client.request(method, '/v1/' + path, headers=headers, json=data)
            self.assertEqual(response.status, status, await response.text())
            return await response.json()

        await call('GET', 'goals', status=403)
        await call('POST', 'courses', {'fields': {'name': 'private'}}, 403)
        planner.allow_management(self.db, 'goal_access', True)
        await call('GET', 'assessments', status=403)
        spec = dict(name='Algorithms', period='weekly', unit='minutes', target=120)
        await call('POST', 'goals', dict(fields=dict(spec, automatic=True)), 400)
        g = await call('POST', 'goals', dict(fields=spec), token='create-goal')
        self.assertTrue((await call('POST', 'goals', dict(fields=spec), token='create-goal'))['replay'])
        goal = 'goals/' + str(g['id'])
        edit = dict(fields=dict(target=150), revision=g['revision'])
        await call('PATCH', goal, edit)
        await call('PATCH', goal, edit, 409)
        self.assertEqual((await call('GET', 'goals'))['goals'][0]['target'], 150)
        planner.allow_management(self.db, 'academic_access', True)
        cid = (await call('POST', 'courses', dict(fields=dict(name='Graphs', code='CS', goal_id=g['id']))))['id']
        course = (await call('GET', f'courses?id={cid}'))['courses'][0]
        await call('PATCH', f'courses/{cid}', dict(revision=course['revision'], fields={'room': 'Hall B'}))
        self.assertEqual(academics.get_course(self.db, cid)['room'], 'Hall B')
        slot = dict(course_id=cid, weekday=3, start_time='10:00', end_time='11:00')
        await call('POST', 'slots', dict(fields=slot))
        await call('POST', 'slots', dict(fields=slot), 409)
        self.assertEqual(len((await call('GET', 'slots'))['slots']), 1)
        due = today + dt.timedelta(days=20)
        fields = dict(course_id=cid, title='Problem Set 1', due_day=due.isoformat(), kind='Assignment')
        a = await call('POST', 'assessments', dict(fields=fields))
        path = f"assessments/{a['id']}"
        await call('POST', 'assessments', dict(fields=fields), 409)
        prep = await call('POST', path + '/prepare', dict(revision=a['revision']))
        self.assertTrue(prep['work_id'])
        await call('PATCH', path, dict(revision=prep['revision'], fields={'score': 100}), 400)
        with self.db:
            self.db.execute("UPDATE assessments SET notes='secret',score=9,max_score=10")
        date = due + dt.timedelta(days=1)
        await call('PATCH', path, dict(revision=prep['revision'], fields={'due_day': date.isoformat()}))
        item = worklog.get(self.db, prep['work_id'])
        self.assertEqual(dt.date.fromtimestamp(item['due_at']), date)
        self.assertEqual(item['goal_id'], g['id'])
        self.assertEqual(self.db.execute('SELECT notes,score FROM assessments').fetchone(), ('secret', 9))
        public = (await call('GET', 'assessments'))['assessments'][0]
        self.assertFalse(set(public) & {'notes', 'score', 'max_score'})
        _, key = planner.pair_rest(self.db, True)
        headers['Authorization'] = 'Bearer ' + key
        await call('GET', 'goals', status=403)
        await call('GET', 'courses', status=403)

    async def test_recurring_routine_conflicts_and_edits(self):
        import agenda

        _, key = planner.pair_rest(self.db, True)
        headers = {'Authorization': 'Bearer ' + key}
        start = dt.date.today() + dt.timedelta(days=1)
        later = start + dt.timedelta(days=14)
        manual = agenda.save_block(self.db, later, 'Busy', '11:00', 30, 'fixed')
        spec = dict(title='Practice', kind='focus', clock='10:00', minutes=30, first_day=start.isoformat(),
                    weekdays=str(start.weekday()), end_day=later.isoformat())

        async def send(method, suffix, data, status=200):
            headers['Idempotency-Key'] = uuid.uuid4().hex
            r = await self.client.request(method, '/v1/routines' + suffix, headers=headers, json=data)
            self.assertEqual(r.status, status, await r.text())
            return await r.json()

        await send('POST', '', dict(fields=spec), 403)
        planner.allow_management(self.db, 'routine_access', True)
        await send('POST', '', dict(fields=dict(spec, clock='11:00')), 409)
        original = await send('POST', '', dict(fields=spec))
        self.assertEqual(len(agenda.focus_slots(self.db, later)), 1)
        self.assertEqual(agenda.focus_slots(self.db, later + dt.timedelta(days=7)), [])
        path = '/' + str(original['id'])
        await send('PATCH', path, dict(revision=original['revision'], fields=dict(clock='11:00')), 409)
        self.assertEqual(agenda.focus_slots(self.db, start)[0]['time'], '10:00')
        with self.db:
            agenda.remove_block(self.db, original['id'], start)
        await send('PATCH', path, dict(revision=original['revision'], fields=dict(clock='09:00')), 409)
        current = (await send('GET', '', None))['routines'][0]
        moved = await send('PATCH', path, dict(revision=current['revision'], fields=dict(clock='09:00')))
        self.assertEqual(agenda.focus_slots(self.db, start), [])
        self.assertEqual(agenda.focus_slots(self.db, later)[0]['time'], '09:00')
        await send('POST', f"/{moved['id']}/end", dict(revision=moved['revision']))
        self.assertEqual([b['id'] for b in agenda.blocks_on(self.db, later)], [manual])

    async def test_daily_routine_is_separate_and_read_only(self):
        _, key = planner.pair_rest(self.db, True)
        headers = {'Authorization': 'Bearer ' + key, 'Idempotency-Key': 'routine-01'}
        path = '/v1/daily_routine'
        planner.allow_day_planning(self.db, True)
        planner.allow_management(self.db, 'routine_access', True)
        self.assertEqual((await self.client.get(path, headers=headers)).status, 403)
        planner.allow_management(self.db, 'daily_access', True)
        ctx = await (await self.client.get('/v1/context', headers=headers)).json()
        self.assertIn('daily_routine', ctx['commands'])
        empty = await (await self.client.get(path, headers=headers)).json()
        self.assertFalse(empty['configured'])
        self.assertEqual(empty['fallback_meals'], core.BASE['meals'])
        self.assertIsNone(empty['usual'])
        usual = dict(wake='07:00', bed='00:30', breaks={'Breakfast': ['07:30', '08:00']})
        weekend = dict(usual, wake='07:15')
        dates = {f'2026-12-{i:02}': weekend for i in range(1, 22)}
        self.app.cfg['routine'] = dict(dates, usual=dict(usual, private='hidden'), weekend=weekend)
        first = await (await self.client.get(path, headers=headers)).json()
        self.assertEqual(first['usual'], usual)
        self.assertEqual(first['weekend'], weekend)
        self.assertIsNone(first['fallback_meals'])
        last = await (await self.client.get(path + '?after=' + str(first['next_after']), headers=headers)).json()
        self.assertEqual(first['exceptions'] | last['exceptions'], dates)
        self.assertIsNone(last['next_after'])
        for method in ('POST', 'PATCH', 'DELETE'):
            r = await self.client.request(method, path, headers=headers, json={'bed': '23:00'})
            self.assertEqual(r.status, 404)
        planner.allow_management(self.db, 'daily_access', False)
        self.assertEqual((await self.client.get(path, headers=headers)).status, 403)

    async def test_routine_decision_is_local(self):
        _, key = planner.pair_rest(self.db, True)
        headers = {'Authorization': 'Bearer ' + key}
        path = '/v1/routine_proposals'
        self.app.cfg['routine'] = {'usual': dict(wake='07:00', bed='23:00', breaks={'Lunch': ['12:30','13:00']})}
        async def read():
            return await (await self.client.get('/v1/daily_routine', headers=headers)).json()

        async def submit(data, status=200):
            headers['Idempotency-Key'] = uuid.uuid4().hex
            r = await self.client.post(path, headers=headers, json=data)
            self.assertEqual(r.status, status, await r.text())
            return await r.json()

        await submit({}, 403)
        planner.allow_management(self.db, 'daily_access', True)
        data = dict(profile='usual', revision=(await read())['revision'], reason='After class',
                    changes={'breaks': {'Lunch': ['13:00', '13:30']}})
        await submit(dict(data, changes={'wake':'14:00'}), 400)
        first = await submit(data)
        await submit(data, 409)
        self.assertEqual((await read())['usual']['breaks']['Lunch'][0], '12:30')
        self.assertEqual((await self.client.post(path+'/approve', headers=headers, json=first)).status, 404)
        self.assertTrue(planner.decide_routine(self.app, first['id'], False))
        self.assertEqual((await read())['proposal']['status'], 'rejected')
        second = await submit(data)
        self.app.cfg['routine']['usual']['wake'] = '06:00'
        self.assertFalse(planner.decide_routine(self.app, second['id'], True))
        await submit(data, 409)
        third = await submit(dict(data, revision=(await read())['revision']))
        self.app.update_config = lambda fn: fn(self.app.cfg) is None
        self.assertTrue(planner.decide_routine(self.app, third['id'], True))
        result = await read()
        self.assertEqual(result['proposal']['status'], 'approved')
        self.assertEqual(result['usual']['breaks']['Lunch'][0], '13:00')
        self.assertEqual(result['usual']['wake'], '06:00')

    async def test_onboarding_fetches_current_guide_without_writes(self):
        _, key = planner.pair_rest(self.db)
        headers = {'Authorization': 'Bearer ' + key}
        before = self.db.total_changes
        ctx = await (await self.client.get('/v1/context', headers=headers)).json()
        reply = await (await self.client.get('/v1/guide', headers=headers)).json()
        guide = reply['guide']
        self.assertIn(f"edition {ctx['guide_version']} (API v1)", guide)
        self.assertEqual(guide.count('https://YOUR-HOST'), 1)
        self.assertIn('Prevent duplicate work', guide)
        self.assertNotIn(key, guide)
        self.assertEqual(self.db.total_changes, before)
