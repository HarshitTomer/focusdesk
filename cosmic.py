"""Small COSMIC v1 Wayland client. Read app IDs and request minimization.
Window title payloads are discarded. Protocol descriptions: github.com/pop-os/cosmic-protocols
"""
import os
import socket
import struct
import time
from pathlib import Path


def ints(*v):
    return struct.pack('=' + 'I' * len(v), *v)


def word(data, offset=0):
    if offset < 0 or offset + 4 > len(data):
        raise ValueError('Truncated Wayland word')
    return struct.unpack_from('=I', data, offset)[0]


def string(data, offset=0):
    size = word(data, offset)
    padded = ((size + 3) // 4) * 4
    if offset + 4 + padded > len(data):
        raise ValueError('Truncated Wayland string')
    raw = data[offset + 4 : offset + 4 + size].rstrip(b'\x00')
    return raw.decode(errors='replace'), offset + 4 + padded


class Desktop:
    def __init__(self, idle_ms=180000, sock=None):
        if sock is None:
            self.sock = socket.socket(socket.AF_UNIX)
            self.sock.connect(str(Path(os.environ['XDG_RUNTIME_DIR']) / os.environ['WAYLAND_DISPLAY']))
        else:
            self.sock = sock
        self.idle_ms = max(10000, int(idle_ms))
        self.pending = b''
        self.ids = {}
        self.windows = {}
        self.next = 3
        self.idle = False
        self.ready = self.can_minimize = False
        self.active = 0
        self._last_minimize = {}
        self.send(1, 1, ints(2))  # wl_display.get_registry

    def send(self, obj, op, args=b''):
        self.sock.sendall(ints(obj, ((len(args) + 8) << 16) | op) + args)

    def allocate(self):
        obj = self.next
        self.next += 1
        return obj

    def global_added(self, data):
        name, off = string(data, 4)
        if name not in ('wl_seat', 'ext_idle_notifier_v1', 'zcosmic_toplevel_info_v1', 'zcosmic_toplevel_manager_v1') or name in self.ids:
            return
        obj = self.allocate()
        self.ids[name] = obj
        self.send(2, 0, data[:off] + ints(1, obj))
        if 'idle' not in self.ids and {'wl_seat', 'ext_idle_notifier_v1'} <= self.ids.keys():
            self.ids['idle'] = self.allocate()
            self.send(self.ids['ext_idle_notifier_v1'], 1, ints(self.ids['idle'], self.idle_ms, self.ids['wl_seat']))

    def read(self):
        buf = self.sock.recv(65536)
        if not buf:
            raise ConnectionError('COSMIC disconnected')
        self.pending += buf
        while len(self.pending) >= 8:
            obj, header = struct.unpack_from('=II', self.pending)
            size, op = header >> 16, header & 65535
            if size < 8:
                raise ValueError('Invalid Wayland message')
            if len(self.pending) < size:
                break
            data, self.pending = self.pending[8:size], self.pending[size:]
            self.event(obj, op, data)

    def event(self, obj, op, data):
        if obj == 1 and op == 0:
            raise ConnectionError('Wayland protocol error')
        if obj == 2 and op == 0:
            self.global_added(data)
        elif obj == self.ids.get('idle'):
            self.idle = op == 0
        elif obj == self.ids.get('zcosmic_toplevel_manager_v1') and op == 0:
            self.can_minimize = 4 in self.values(data)
        elif obj == self.ids.get('zcosmic_toplevel_info_v1') and op == 0:
            self.windows[word(data)] = {'app': '', 'active': False, 'minimized': False}
            self.ready = True
        elif obj in self.windows:
            win = self.windows[obj]
            if op == 0:
                del self.windows[obj]
                self._last_minimize.pop(obj, None)
                if self.active == obj:
                    self.active = 0
                self.send(obj, 0)
            elif op == 3:
                win['app'] = string(data)[0]
            elif op == 8:
                states = self.values(data)
                win['active'] = 2 in states
                win['minimized'] = 1 in states
            elif op == 1:
                if win['active'] and not win['minimized']:
                    self.active = obj
                elif self.active == obj:
                    self.active = 0

    @staticmethod
    def values(data):
        byte_len = word(data)
        if 4 + byte_len > len(data):
            raise ValueError('Truncated Wayland array')
        return [v[0] for v in struct.iter_unpack('=I', data[4 : 4 + byte_len])]

    @property
    def app(self):
        return self.windows.get(self.active, {}).get('app', '')

    def capabilities(self):
        return {
            'connected': True,
            'toplevel_info': 'zcosmic_toplevel_info_v1' in self.ids,
            'toplevel_manager': 'zcosmic_toplevel_manager_v1' in self.ids,
            'idle_notifier': 'idle' in self.ids,
            'can_minimize': self.can_minimize,
            'ready': self.ready,
            'windows': len(self.windows),
            'active_app': self.app,
        }

    def minimize(self, cooldown=1.0):
        return self._minimize(self.active, cooldown)

    def _minimize(self, obj, cooldown=1.0):
        if not self.can_minimize or not obj or self.windows.get(obj, {}).get('minimized'):
            return False
        now = time.monotonic()
        if now - self._last_minimize.get(obj, -cooldown) < cooldown:
            return False
        self.send(self.ids['zcosmic_toplevel_manager_v1'], 5, ints(obj))
        self._last_minimize[obj] = now
        return True

    def sweep(self, restricted):
        """Minimize matching toplevels without changing the foreground pointer."""
        return [win['app'] for obj, win in self.windows.items()
                if win['app'] and restricted(win['app']) and self._minimize(obj)]
