"""Local, bounded focus leases. Installed root-owned. No shell commands."""
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import sys
import tempfile
import time

DOMAINS = Path('/etc/focusdesk/domains')
HOSTS = Path('/etc/hosts')
SOCKET = Path('/run/focusdesk/control')
LEASE = Path('/run/focusdesk/lease')
JOURNAL = Path('/var/lib/focusdesk/hosts-transaction')
MARK = b' # managed by focusdesk'
NAME = re.compile(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$')

def atomic(path, data, mode):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

def flush_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def write_tail(f, old, new):
    offset = 0
    while offset < min(len(old), len(new)) and old[offset] == new[offset]:
        offset += 1
    f.seek(offset)
    f.write(new[offset:])
    f.truncate(len(new))
    f.flush()
    os.fsync(f.fileno())

def recover(f):
    if not JOURNAL.exists():
        return
    old, new = (base64.b64decode(s) for s in json.loads(JOURNAL.read_bytes()))
    current = f.read()
    # A partial tail write leaves a prefix of new followed by a suffix of old.
    common = 0
    while common < min(len(current), len(new)) and current[common] == new[common]:
        common += 1
    if current == old or current == new or (current == new[:common] + old[common:]):
        write_tail(f, current, new)
    # A different layout indicates an external edit. Reconcile rules from it.
    JOURNAL.unlink()
    flush_directory(JOURNAL.parent)
    f.seek(0)

def rules(active):
    fd = os.open(HOSTS, os.O_RDWR | os.O_NOFOLLOW)
    with os.fdopen(fd, 'r+b') as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('Expected a regular hosts file')
        fcntl.flock(fd, fcntl.LOCK_EX)
        recover(f)
        return update_rules(f, active)

def update_rules(f, active):
    old = f.read()
    clean = b''.join(line for line in old.splitlines(True) if not line.rstrip().endswith(MARK))
    domains = []
    if active:
        domains = [s.strip().lower() for s in DOMAINS.read_text().splitlines() if s.strip() and not s.lstrip().startswith('#')]
        if not domains or not all(NAME.fullmatch(d) for d in domains):
            raise ValueError('Check domain names in /etc/focusdesk/domains')
        if clean and not clean.endswith(b'\n'):
            clean += b'\n'
        for domain in domains:
            for addr in (b'0.0.0.0', b'::'):
                clean += addr + b' ' + domain.encode() + MARK + b'\n'
    if old != clean:
        record = [base64.b64encode(data).decode() for data in (old, clean)]
        atomic(JOURNAL, json.dumps(record).encode(), 0o600)
        flush_directory(JOURNAL.parent)
        if HOSTS.read_bytes() != old:
            JOURNAL.unlink()
            raise OSError('Hosts file changed during update. Please retry.')
        write_tail(f, old, clean)
        JOURNAL.unlink()
        flush_directory(JOURNAL.parent)
    return domains

class Guard:
    def __init__(self):
        self.end, self.domains = 0, []
        if LEASE.exists():
            self.end = int(LEASE.read_text())
        self.domains = rules(self.end > time.time())
        self.tick()

    def tick(self):
        if self.end and time.time() >= self.end:
            self.stop()

    def stop(self):
        rules(False)
        LEASE.unlink(missing_ok=True)
        self.end, self.domains = 0, []

    def act(self, msg):
        self.tick()
        op = msg.get('op')
        if op == 'start' and not self.end:
            minutes = msg.get('minutes')
            if type(minutes) is not int or not 1 <= minutes <= 120:
                raise ValueError('Choose 1 to 120 minutes')
            end = int(time.time()) + minutes * 60
            atomic(LEASE, str(end).encode(), 0o600)
            try:
                self.domains = rules(True)
            except Exception:
                self.stop()
                raise
            self.end = end
        elif op == 'stop':
            self.stop()
        elif op not in ('status', 'start'):
            raise ValueError('Unknown request')
        return {'end': self.end, 'domains': self.domains}

def main(uid):
    guard = Guard()
    SOCKET.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(SOCKET))
        os.chown(SOCKET, uid, -1)
        os.chmod(SOCKET, 0o600)
        server.listen(8)
        server.settimeout(1)
        while True:
            guard.tick()
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            with conn:
                conn.settimeout(1)
                try:
                    peer = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
                    if peer not in (0, uid):
                        continue
                    with conn.makefile('rb') as stream:
                        reply = guard.act(json.loads(stream.readline(1024)))
                except (ValueError, OSError, AttributeError) as e:
                    reply = {'error': str(e)}
                try:
                    conn.sendall(json.dumps(reply).encode())
                except OSError:
                    pass

if __name__ == '__main__':
    if sys.argv[1] == 'clean':
        rules(False)
        LEASE.unlink(missing_ok=True)
    else:
        main(int(sys.argv[1]))
