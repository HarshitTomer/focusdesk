import socket
import struct
import unittest

import cosmic


def pack_str(s):
    raw = s.encode() + b'\x00'
    pad = (-len(raw)) % 4
    return struct.pack('=I', len(raw)) + raw + (b'\x00' * pad)


def pack_msg(obj, op, payload=b''):
    return struct.pack('=II', obj, ((len(payload) + 8) << 16) | op) + payload


class CosmicTests(unittest.TestCase):
    def test_sweep_targets_background_windows_and_keeps_active_pointer(self):
        left, right = socket.socketpair()
        with left, right:
            desk = cosmic.Desktop(sock=left)
            right.recv(1024)
            desk.ids['zcosmic_toplevel_manager_v1'] = 7
            desk.active = 10
            desk.windows = {10: {'app': 'editor'}, 11: {'app': 'chat'},
                            12: {'app': 'chat', 'minimized': True}, 13: {'app': ''}}
            restricted = lambda app: app == 'chat'
            self.assertEqual(desk.sweep(restricted), [])
            desk.can_minimize = True
            self.assertEqual(desk.sweep(restricted), ['chat'])
            self.assertEqual(desk.active, 10)
            self.assertEqual(desk.sweep(restricted), [])
            right.settimeout(1)
            self.assertEqual(right.recv(1024), pack_msg(7, 5, cosmic.ints(11)))

    def test_wayland_event_parsing_and_minimize(self):
        client_sock, server_sock = socket.socketpair()
        try:
            d = cosmic.Desktop(idle_ms=120000, sock=client_sock)
            # Drain initial wl_display.get_registry
            init = server_sock.recv(1024)
            self.assertGreaterEqual(len(init), 12)

            # Advertise globals: wl_seat(1), ext_idle_notifier_v1(2), zcosmic_toplevel_info_v1(3), zcosmic_toplevel_manager_v1(4)
            events = b''.join(
                [
                    pack_msg(2, 0, struct.pack('=I', 1) + pack_str('wl_seat') + struct.pack('=I', 1)),
                    pack_msg(2, 0, struct.pack('=I', 2) + pack_str('ext_idle_notifier_v1') + struct.pack('=I', 1)),
                    pack_msg(2, 0, struct.pack('=I', 3) + pack_str('zcosmic_toplevel_info_v1') + struct.pack('=I', 1)),
                    pack_msg(2, 0, struct.pack('=I', 4) + pack_str('zcosmic_toplevel_manager_v1') + struct.pack('=I', 1)),
                ]
            )
            server_sock.sendall(events)
            d.read()

            info_id = d.ids['zcosmic_toplevel_info_v1']
            mgr_id = d.ids['zcosmic_toplevel_manager_v1']
            idle_id = d.ids['idle']

            # Capabilities: array containing 4 (minimize), new window 0xff000001, app_id, active state, done
            win_id = 0xFF000001
            cap_arr = struct.pack('=II', 4, 4)
            state_arr = struct.pack('=II', 4, 2)
            stream = b''.join(
                [
                    pack_msg(mgr_id, 0, cap_arr),
                    pack_msg(info_id, 0, struct.pack('=I', win_id)),
                    pack_msg(win_id, 3, pack_str('com.system76.CosmicTerm')),
                    pack_msg(win_id, 8, state_arr),
                    pack_msg(win_id, 1, b''),
                ]
            )
            server_sock.sendall(stream)
            d.read()

            self.assertTrue(d.ready)
            self.assertTrue(d.can_minimize)
            self.assertEqual(d.app, 'com.system76.CosmicTerm')
            self.assertTrue(d.minimize(cooldown=1.0))
            self.assertFalse(d.minimize(cooldown=1.0))  # cooldown prevents rapid spam

            # Drain binds + minimize request
            req = server_sock.recv(4096)
            self.assertIn(struct.pack('=II', mgr_id, (12 << 16) | 5) + struct.pack('=I', win_id), req)

            # Idle notification
            server_sock.sendall(pack_msg(idle_id, 0, b'') + pack_msg(win_id, 0, b''))
            d.read()
            self.assertTrue(d.idle)
            self.assertEqual(d.app, '')
        finally:
            client_sock.close()
            server_sock.close()

    def test_truncated_string_raises_value_error(self):
        with self.assertRaises(ValueError):
            cosmic.string(struct.pack('=I', 99) + b'abc')


if __name__ == '__main__':
    unittest.main()
