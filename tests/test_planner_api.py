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
