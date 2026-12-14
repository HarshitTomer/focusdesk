#!/usr/bin/python3 -I
"""Relay Flatpak Chrome's native messaging stream to the user's Focusdesk host."""
import os
from pathlib import Path
import select
import socket
import sys


def relay(peer, source, target):
    while True:
        readable, _, _ = select.select([source, peer], [], [])
        if source in readable:
            chunk = os.read(source.fileno(), 65536)
            if not chunk:
                return
            peer.sendall(chunk)
        if peer in readable:
            chunk = peer.recv(65536)
            if not chunk:
                return
            target.write(chunk)
            target.flush()


def main():
    # Chrome can already access its own data directory. Keep the desktop's
    # runtime files, command socket and settings outside the sandbox.
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(str(Path(__file__).with_name('native.sock')))
        relay(peer, sys.stdin.buffer, sys.stdout.buffer)


if __name__ == '__main__':
    try:
        main()
    except (BrokenPipeError, ConnectionResetError):
        pass
    except (FileNotFoundError, ConnectionRefusedError) as e:
        print(f'Focusdesk bridge socket unavailable: {e}', file=sys.stderr)
        raise SystemExit(1)
