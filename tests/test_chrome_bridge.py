import json
import socket
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path


class BridgeTests(unittest.TestCase):
    def test_missing_and_refused_bridge_have_clean_diagnostics(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / 'chrome_bridge.py'
            script.write_bytes(Path('chrome_bridge.py').read_bytes())
            script.chmod(0o700)
            for stale in (False, True):
                if stale:
                    with socket.socket(socket.AF_UNIX) as peer:
                        peer.bind(str(script.with_name('native.sock')))
                proc = subprocess.run([script], capture_output=True, timeout=3)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, b'')
                self.assertIn(b'bridge socket unavailable', proc.stderr)
                self.assertNotIn(b'Traceback', proc.stderr)

    def test_flatpak_host_relays_native_frames_and_disconnects(self):
        with tempfile.TemporaryDirectory() as root, socket.socket(socket.AF_UNIX) as listener:
            script = Path(root) / 'chrome_bridge.py'
            script.write_bytes(Path('chrome_bridge.py').read_bytes())
            script.chmod(0o700)
            listener.bind(str(script.with_name('native.sock')))
            listener.settimeout(3)
            listener.listen()
            with subprocess.Popen([script], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    with listener.accept()[0] as peer:
                        peer.settimeout(3)
                        msg = json.dumps({'host': '', 'family': 'chromium'}).encode()
                        frame = struct.pack('=I', len(msg)) + msg
                        proc.stdin.write(frame)
                        proc.stdin.flush()
                        self.assertEqual(peer.recv(len(frame), socket.MSG_WAITALL), frame)
                        peer.sendall(frame[:3])
                        peer.sendall(frame[3:])
                        peer.shutdown(socket.SHUT_WR)
                        proc.wait(timeout=3)
                        self.assertEqual(proc.stdout.read(), frame)
                finally:
                    if proc.poll() is None:
                        proc.kill()
