"""Optional dependency. Exercise the real HTTP and Unix datagram boundary in isolation."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
import unittest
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
        app = SimpleNamespace(db=db, state={}, starting=False, cfg=core.BASE | {'schedule': []})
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
