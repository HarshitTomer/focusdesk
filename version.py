"""Identity of the desktop code on disk, independent of Git and installation path."""
import hashlib
from pathlib import Path

VERSION = '1.14.1'
ROOT = Path(__file__).resolve().parent
ICON = ROOT / 'extension' / 'icon-256.png'
DESKTOP_FILES = ('academics.py', 'academics_ui.py', 'agenda.py', 'agenda_ui.py', 'routines.py', 'routine_ui.py', 'core.py', 'cosmic.py', 'date_time_ui.py', 'desk.py', 'goal_ui.py', 'goals.py', 'launcher.py', 'launcher_data.py', 'overlays.py', 'planner.py', 'planner_api.py', 'planner_records.py', 'planning.py', 'planning_ui.py', 'study.py', 'ui.py', 'version.py', 'worklog.py')


def build_id(root=ROOT):
    digest = hashlib.sha256()
    for filename in DESKTOP_FILES:
        digest.update(filename.encode() + b'\0')
        digest.update((root / filename).read_bytes())
    return digest.hexdigest()[:8]


# Capture once at startup. Replacing files must not relabel a live daemon.
BUILD = build_id()
LABEL = f'Focusdesk {VERSION} · {BUILD}'
