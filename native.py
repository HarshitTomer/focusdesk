#!/usr/bin/python3
"""Browser native messaging host. Receives foreground hostnames only."""
import json
import os
import re
import select
import struct
import sys
import time
from core import RUN, domain_match, read, write

HOST_RE = re.compile(r'[a-z0-9.-]{0,253}')


def build_policy(state, now=None):
    now = time.time() if now is None else now
    active = state.get('end', 0) > now and state.get('profile') in ('research', 'closed')
    return {
        'profile': state['profile'] if active else 'off',
        'domains': state.get('domains', []) if active else [],
        'blocked_sites': state.get('blocked_sites', []) if active else [],
        'allowed_sites': state.get('allowed_sites', []),
        'end': state.get('end', 0) if active else 0,
        'task': state.get('task', '') if active else '',
    }


def sanitize_host(host, excluded_sites=(), paused=False):
    host = (host or '').strip().lower()
    if paused or not HOST_RE.fullmatch(host) or domain_match(host, excluded_sites):
        return ''
    return host


def main():
    os.umask(0o077)
    RUN.mkdir(parents=True, exist_ok=True)
    entry = RUN / ('browser-' + str(os.getpid()))
    try:
        while True:
            state = read(RUN / 'web.json', {})
            packet = json.dumps(build_policy(state)).encode()
            sys.stdout.buffer.write(struct.pack('=I', len(packet)) + packet)
            sys.stdout.buffer.flush()
            if not select.select([sys.stdin], [], [], 2)[0]:
                continue
            head = os.read(0, 4)
            if len(head) != 4:
                break
            size = struct.unpack('=I', head)[0]
            if size > 2048:
                break
            data = b''
            while len(data) < size:
                chunk = os.read(0, size - len(data))
                if not chunk:
                    return
                data += chunk
            msg = json.loads(data)
            host = sanitize_host(msg.get('host', ''), state.get('excluded_sites', []), state.get('paused', False))
            write(entry, {'host': host, 'at': time.time(), 'family': str(msg.get('family', ''))[:16]})
            # Send policy on a steady cadence even during tab changes.
            time.sleep(0.15)
    finally:
        entry.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
