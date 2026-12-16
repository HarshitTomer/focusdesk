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
MAX_LEASE_MINUTES = 360


def atomic(path, data, mode):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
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


def recover(f, journal_path=JOURNAL):
    journal_path = Path(journal_path)
    if not journal_path.exists():
        return
    old, new = (base64.b64decode(s) for s in json.loads(journal_path.read_bytes()))
    current = f.read()
    # A partial tail write leaves a prefix of new followed by a suffix of old.
    common = 0
    while common < min(len(current), len(new)) and current[common] == new[common]:
        common += 1
    if current == old or current == new or (current == new[:common] + old[common:]):
        write_tail(f, current, new)
    # A different layout indicates an external edit. Reconcile rules from it.
    journal_path.unlink()
    flush_directory(journal_path.parent)
    f.seek(0)


def rules(active, domains_path=DOMAINS, hosts_path=HOSTS, journal_path=JOURNAL):
    hosts_path = Path(hosts_path)
    fd = os.open(hosts_path, os.O_RDWR | os.O_NOFOLLOW)
    with os.fdopen(fd, 'r+b') as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('Expected a regular hosts file')
        fcntl.flock(fd, fcntl.LOCK_EX)
        recover(f, journal_path=journal_path)
        return update_rules(f, active, domains_path=domains_path, hosts_path=hosts_path, journal_path=journal_path)


def update_rules(f, active, domains_path=DOMAINS, hosts_path=HOSTS, journal_path=JOURNAL):
    domains_path = Path(domains_path)
    hosts_path = Path(hosts_path)
    journal_path = Path(journal_path)
    old = f.read()
    clean = b''.join(line for line in old.splitlines(True) if not line.rstrip().endswith(MARK))
    domains = []
    if active:
        if domains_path.exists():
            domains = [
                s.strip().lower()
                for s in domains_path.read_text().splitlines()
                if s.strip() and not s.lstrip().startswith('#')
            ]
        if not all(NAME.fullmatch(d) for d in domains):
            raise ValueError('Check domain names in /etc/focusdesk/domains')
        if domains:
            if clean and not clean.endswith(b'\n'):
                clean += b'\n'
            for domain in domains:
                for addr in (b'0.0.0.0', b'::'):
                    clean += addr + b' ' + domain.encode() + MARK + b'\n'
    if old != clean:
        record = [base64.b64encode(data).decode() for data in (old, clean)]
        atomic(journal_path, json.dumps(record).encode(), 0o600)
        flush_directory(journal_path.parent)
        if hosts_path.read_bytes() != old:
            journal_path.unlink()
            raise OSError('Hosts file changed during update. Please retry.')
        write_tail(f, old, clean)
        journal_path.unlink()
        flush_directory(journal_path.parent)
    return domains


class Guard:
    def __init__(self, domains_path=DOMAINS, hosts_path=HOSTS, lease_path=LEASE, journal_path=JOURNAL):
        self.domains_path = Path(domains_path)
        self.hosts_path = Path(hosts_path)
        self.lease_path = Path(lease_path)
        self.journal_path = Path(journal_path)
        self.end, self.domains = 0, []
        if self.lease_path.exists():
            try:
                self.end = int(self.lease_path.read_text().strip())
            except ValueError:
                self.lease_path.unlink(missing_ok=True)
                self.end = 0
        self.domains = self._apply_rules(self.end > time.time())
        self.tick()

    def _apply_rules(self, active):
        return rules(
            active,
            domains_path=self.domains_path,
            hosts_path=self.hosts_path,
            journal_path=self.journal_path,
        )

    def tick(self):
        if self.end and time.time() >= self.end:
            self.stop()

    def stop(self):
        self._apply_rules(False)
        self.lease_path.unlink(missing_ok=True)
        self.end, self.domains = 0, []

    def act(self, msg):
        self.tick()
        op = msg.get('op')
        if op == 'resume' and self.end:
            raise ValueError('Another focus lease is active')
        if op in ('start', 'resume') and not self.end:
            if op == 'resume':
                seconds = msg.get('seconds')
                if type(seconds) is not int or not 1 <= seconds <= MAX_LEASE_MINUTES * 60:
                    raise ValueError('Invalid remaining focus time')
            else:
                minutes = msg.get('minutes')
                if type(minutes) is not int or not 1 <= minutes <= MAX_LEASE_MINUTES:
                    raise ValueError(f'Choose 1 to {MAX_LEASE_MINUTES} minutes')
                seconds = minutes * 60
            end = int(time.time()) + seconds
            atomic(self.lease_path, str(end).encode(), 0o600)
            try:
                self.domains = self._apply_rules(True)
            except Exception:
                self.stop()
                raise
            self.end = end
        elif op == 'extend':
            if not self.end:
                raise ValueError('No active focus session to extend')
            minutes = msg.get('minutes')
            if type(minutes) is not int or not 1 <= minutes <= 60:
                raise ValueError('Choose 1 to 60 minutes to extend')
            now = int(time.time())
            new_end = max(self.end, now) + minutes * 60
            if new_end - now > MAX_LEASE_MINUTES * 60:
                raise ValueError(f'Focus lease cannot exceed {MAX_LEASE_MINUTES} minutes remaining')
            old_end = self.end
            old_domains = list(self.domains)
            try:
                old_lease = self.lease_path.read_bytes()
            except FileNotFoundError:
                old_lease = None
            atomic(self.lease_path, str(new_end).encode(), 0o600)
            try:
                self.domains = self._apply_rules(True)
            except Exception:
                self.end = old_end
                self.domains = old_domains
                if old_lease is None:
                    self.lease_path.unlink(missing_ok=True)
                else:
                    atomic(self.lease_path, old_lease, 0o600)
                raise
            self.end = new_end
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
