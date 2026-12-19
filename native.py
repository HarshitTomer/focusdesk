#!/usr/bin/python3
"""Browser native messaging host. Receives foreground hostnames, thought capture, redirects and action requests."""
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import sys
import time
from core import RUN, domain_match, read, write

HOST_RE = re.compile(r'[a-z0-9.-]{0,253}')


def daemon_alive(run_dir=RUN, now=None, max_age=20):
    """Return True if status.json was updated within max_age seconds."""
    now = time.time() if now is None else now
    status = read(Path(run_dir) / 'status.json', {})
    if not isinstance(status, dict) or 'updated_at' not in status:
        return False
    updated = status.get('updated_at', 0)
    if not isinstance(updated, (int, float)) or isinstance(updated, bool):
        return False
    return now - updated <= max_age


def build_policy(state, now=None, alive=True):
    now = time.time() if now is None else now
    paused = bool(state.get('focus_paused'))
    active = not paused and state.get('end', 0) > now and state.get('profile') in ('research', 'closed')
    return {
        'profile': state['profile'] if active else 'off',
        'session': state.get('session', '') if active or paused else '',
        'focus_paused': paused,
        'remaining_seconds': state.get('remaining_seconds', 0) if paused else 0,
        'domains': state.get('domains', []) if active else [],
        'blocked_sites': state.get('blocked_sites', []) if active else [],
        'allowed_sites': state.get('allowed_sites', []),
        'end': state.get('end', 0) if active else 0,
        'task': state.get('task', '') if active or paused else '',
        'next_step': state.get('next_step', '') if active else '',
        'carry_note': state.get('carry_note', '') if active else '',
        'daemon_alive': bool(alive),
    }


def sanitize_host(host, excluded_sites=(), paused=False):
    host = (host or '').strip().lower()
    if paused or not HOST_RE.fullmatch(host) or domain_match(host, excluded_sites):
        return ''
    return host


def write_inbox(run_dir, kind, text=''):
    run_path = Path(run_dir)
    run_path.mkdir(parents=True, exist_ok=True)
    cleaned = ' '.join(str(text or '').split())[:240]
    if kind == 'park' and not cleaned:
        return None
    dest = run_path / f'inbox-{os.getpid()}-{time.time_ns()}.json'
    write(dest, {'kind': kind, 'text': cleaned, 'at': time.time()})
    return dest


def handle_message(msg, state, entry_path, run_dir=RUN, alive=True):
    if msg.get('blocked_hit'):
        write_inbox(run_dir, 'redirect')
    if msg.get('smaller') and msg['smaller'] == state.get('session'):
        write_inbox(run_dir, 'smaller', msg['smaller'])
    if 'park' in msg and alive:
        saved = write_inbox(run_dir, 'park', msg.get('park', ''))
        if saved and msg.get('request'):
            return str(msg['request'])[:80]
    if 'host' in msg:
        host = sanitize_host(msg.get('host', ''), state.get('excluded_sites', []), state.get('paused', False))
        write(entry_path, {'host': host, 'at': time.time(), 'family': str(msg.get('family', ''))[:16]})


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            break
        data.extend(chunk)
    return data


def send_packet(message):
    packet = json.dumps(message, ensure_ascii=False).encode()
    sys.stdout.buffer.write(struct.pack('=I', len(packet)) + packet)
    sys.stdout.buffer.flush()


def planner_socket(run_dir):
    # Linux autobind keeps the reply address private to this native host.
    peer = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        peer.bind('')
        peer.setblocking(False)
        peer.connect(str(run_dir / 'command'))
        return peer
    except OSError:
        peer.close()
        raise


def main():
    os.umask(0o077)
    RUN.mkdir(parents=True, exist_ok=True)
    entry = RUN / ('browser-' + str(os.getpid()))
    peer = None
    stdin = os.fdopen(sys.stdin.fileno(), "rb", buffering=0, closefd=False)
    try:
        while True:
            state = read(RUN / 'web.json', {})
            send_packet(build_policy(state, alive=daemon_alive(RUN)))
            inputs = [sys.stdin] + ([peer] if peer else [])
            ready = select.select(inputs, [], [], 2)[0]
            if peer and peer in ready:
                send_packet(json.loads(peer.recv(121000)))
            if sys.stdin not in ready:
                continue
            head = read_exact(stdin, 4)
            if len(head) != 4:
                break
            size = struct.unpack('=I', head)[0]
            if size > 4096:
                break
            data = read_exact(stdin, size)
            if len(data) != size:
                break
            msg = json.loads(data)
            if 'planner' in msg:
                # Don't block policy updates or thought capture waiting for GTK.
                try:
                    if peer is None:
                        peer = planner_socket(RUN)
                    peer.send(b'planner:' + json.dumps(msg['planner'], ensure_ascii=False).encode())
                except OSError:
                    if peer:
                        peer.close()
                        peer = None
                    send_packet(dict(plannerReply=msg['planner']['call'],
                                     result=dict(ok=False, error='Desktop unavailable.')))
                continue
            receipt = handle_message(msg, state, entry, run_dir=RUN, alive=daemon_alive(RUN))
            if receipt:
                send_packet({'receipt': receipt})
            time.sleep(0.15)
    finally:
        if peer:
            peer.close()
        entry.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
