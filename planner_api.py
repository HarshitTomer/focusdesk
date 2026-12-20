"""Optional loopback HTTP adapter. All authority and mutations stay in the desktop."""
import asyncio
import json
import logging
import re
import secrets
import time
from collections import deque

from aiohttp import web

import native
import planner

PORT = 48271
MAX_BODY = 6144
LOG = logging.getLogger('focusdesk.api')


async def desktop(origin, request):
    call = secrets.token_hex(16)
    packet = b'planner:' + json.dumps(dict(call=call, origin=origin, request=request),
                                      ensure_ascii=False).encode()
    if len(packet) > 8192:
        raise ValueError
    loop = asyncio.get_running_loop()
    with native.planner_socket(native.RUN) as peer:
        await loop.sock_sendall(peer, packet)
        answer = json.loads(await loop.sock_recv(peer, 120001))
    if answer['plannerReply'] != call:
        raise OSError
    return answer['result']


def reply(status, error):
    return web.json_response(dict(ok=False, error=error), status=status)


async def decode(req, key):
    path = req.path
    resource = path.removeprefix('/v1/')
    if req.method == 'GET' and path.startswith('/v1/') and resource in (
            *planner.READS, *planner.DAY_READS, *planner.records.SCOPE, 'daily_routine', 'schedules'):
        if req.can_read_body or len(req.query) != len(set(req.query)):
            raise ValueError
        args = dict(req.query)
        for field in ('id', 'after', 'goal_id', 'days'):
            if field in args:
                args[field] = int(args[field])
        return dict(version=1, key=key, op=resource, args=args)

    task = re.fullmatch(r'/v1/tasks/([1-9][0-9]{0,15})(?:/(step|schedule|move|cancel|archive|trash|restore))?', path)
    schedule = re.fullmatch(r'/v1/schedules/([0-9a-f]{10})/(skip|move|disable)', path)
    block = re.fullmatch(r'/v1/blocks/([1-9][0-9]{0,15})/(reschedule|release)', path)
    record = re.fullmatch(r'/v1/([a-z]+)/([1-9][0-9]{0,15})(?:/(prepare|end))?', path)
    if path == '/v1/routine_proposals' and req.method == 'POST':
        op = 'propose_routine'
    elif path.startswith('/v1/') and resource in planner.records.SCOPE and req.method == 'POST':
        op = 'create_' + resource[:-1]
    elif record and record[1] in planner.records.SCOPE and req.method == ('POST' if record[3] else 'PATCH'):
        op = (record[3] or 'edit') + '_' + record[1][:-1]
        if op not in planner.records.WRITES:
            return None
    elif path == '/v1/blocks' and req.method == 'POST':
        op = 'reserve'
    elif schedule and req.method == 'POST':
        op = schedule[2] + '_schedule'
    elif block and req.method == 'POST':
        op = block[2]
    elif path == '/v1/tasks' and req.method == 'POST':
        op = 'create'
    elif task and req.method == ('POST' if task[2] else 'PATCH'):
        op = task[2] or 'edit'
    else:
        return None
    if req.query or req.content_type != 'application/json':
        raise ValueError
    args = json.loads((await req.read()).decode('utf-8'))
    if not isinstance(args, dict) or 'id' in args:
        raise ValueError
    if schedule:
        args['id'] = schedule[1]
    elif block or task:
        args['id'] = int((block or task)[1])
    elif record:
        args['id'] = int(record[2])
    request_id = req.headers.get('Idempotency-Key', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', request_id):
        raise ValueError
    return dict(version=1, key=key, op=op, args=args, request_id=request_id)


def create_app(send=desktop):
    # One laptop, one planner. Bound pressure even when forwarded IPs are untrusted.
    recent = deque()
    slots = asyncio.Semaphore(4)

    async def handle(req):
        now = time.monotonic()
        while recent and recent[0] <= now - 60:
            recent.popleft()
        if len(recent) >= 120 or slots.locked():
            return reply(429, 'Slow down and retry later.')
        recent.append(now)
        auth = req.headers.getall('Authorization', [])
        match = re.fullmatch(r'Bearer ([rw]_[A-Za-z0-9_-]{43})', auth[0]) if len(auth) == 1 else None
        if not match:
            return reply(401, 'Access denied.')
        key = match[1]
        origin = planner.REST_READ if key.startswith('r_') else planner.REST_WRITE
        if 'Content-Encoding' in req.headers or len(req.headers.getall('Idempotency-Key', [])) > 1:
            return reply(400, 'Invalid headers.')
        async with slots:
            try:
                request = await asyncio.wait_for(decode(req, key), 5)
                if request is None:
                    return reply(404, 'Unknown route.')
                result = await asyncio.wait_for(send(origin, request), 5)
            except (ValueError, RecursionError, web.HTTPRequestEntityTooLarge):
                return reply(400, 'Invalid or oversized request.')
            except (OSError, asyncio.TimeoutError):
                return reply(503, 'Desktop unavailable. Retry with the same request ID.')
        if result['ok']:
            if request['op'] in planner.SCHEDULE_WRITES and not result.get('replay'):
                LOG.warning('REST %s schedule %s', request['op'], result['id'])
            elif request['op'] in planner.records.WRITES and not result.get('replay'):
                LOG.warning('REST %s record %d', request['op'], result['id'])
            elif request['op'] in planner.BLOCK_WRITES and not result.get('replay'):
                LOG.warning('REST %s block %d', request['op'], result['id'])
            elif request['op'] in planner.WRITES and not result.get('replay'):
                LOG.warning('REST %s task %d', request['op'], result['id'])
            return web.json_response(result)
        error = result['error']
        status = {'Access denied.': 401, 'Permission denied.': 403}.get(error, 400)
        if error.startswith(('Schedule changed.', 'Routine changed.', 'Task changed.', 'Block changed.', 'Record changed.', 'Conflict.', 'Request ID already used.')):
            status = 409
        return reply(status, error)

    async def no_cache(req, response):
        response.headers['Cache-Control'] = 'no-store'

    app = web.Application(client_max_size=MAX_BODY, handler_args={'auto_decompress': False})
    app.on_response_prepare.append(no_cache)
    app.router.add_route('*', '/{path:.*}', handle)
    return app


if __name__ == '__main__':
    # Parser diagnostics can contain fragments of malformed request headers.
    logging.getLogger('aiohttp.server').disabled = True
    web.run_app(create_app(), host='127.0.0.1', port=PORT, access_log=None, print=None)
