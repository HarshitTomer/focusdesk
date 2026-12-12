import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk

import core
import ui


class DummyDesktop:
    ready = True
    can_minimize = True
    app = 'com.system76.CosmicTerm'

    def capabilities(self):
        return {
            'connected': True,
            'toplevel_info': True,
            'toplevel_manager': True,
            'idle_notifier': True,
            'can_minimize': True,
            'ready': True,
            'windows': 1,
            'active_app': self.app,
        }


class DummyApp:
    def __init__(self, tmp_path):
        self.db = core.setup(
            data_dir=tmp_path / 'data',
            conf_dir=tmp_path / 'conf',
            run_dir=tmp_path / 'run',
        )
        self.cfg = core.config(tmp_path / 'conf')
        self.state = {}
        self.settings = {'paused': False}
        self.desktop = DummyDesktop()
        self.cosmic_error = ''

    def clients(self):
        return [{'family': 'chromium', 'host': 'arxiv.org', 'at': time.time()}]

    def slot_key(self, day, slot):
        return day.isoformat() + '/' + core.slot_identifier(slot)

    def __getattr__(self, _name):
        return lambda *a, **kw: None


class UiSmokeTests(unittest.TestCase):
    def test_css_loads_cleanly(self):
        provider = Gtk.CssProvider()
        errors = []
        provider.connect('parsing-error', lambda _p, _sec, err: errors.append(err.message))
        provider.load_from_data(ui.APP_CSS)
        self.assertEqual(errors, [])

    def test_cli_help_status_and_unknown(self):
        res = subprocess.run([sys.executable, 'desk.py', '--help'], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0)
        self.assertIn('Usage:', res.stdout)

        bad = subprocess.run([sys.executable, 'desk.py', 'bogus-cmd'], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_RUNTIME_DIR=tmp)
            down = subprocess.run([sys.executable, 'desk.py', 'status'], capture_output=True, text=True, env=env)
            self.assertEqual(down.returncode, 1)

            fdir = Path(tmp) / 'focusdesk'
            fdir.mkdir()
            (fdir / 'status.json').write_text(
                json.dumps(
                    {
                        'phase': 'focus',
                        'remaining_seconds': 125,
                        'profile': 'research',
                        'task': 'Write tests',
                        'paused': False,
                        'browsers': 1,
                        'cosmic_ready': True,
                    }
                )
            )
            up = subprocess.run([sys.executable, 'desk.py', 'status'], capture_output=True, text=True, env=env)
            self.assertEqual(up.returncode, 0)
            self.assertIn('focus (02:05)', up.stdout)
            self.assertIn('Write tests', up.stdout)

    def test_dashboard_window_builds_if_display_available(self):
        ok, _ = Gtk.init_check([])
        if not ok:
            self.skipTest('No graphical display available')
        with tempfile.TemporaryDirectory() as tmp:
            app = DummyApp(Path(tmp))
            now = int(time.time())
            today_base = int(dt.datetime.combine(dt.date.today(), dt.time(9, 0)).timestamp())
            app.db.executemany(
                'INSERT INTO activity VALUES (?,?,?,?)',
                [
                    (today_base, 120, 'com.system76.CosmicTerm', ''),
                    (today_base + 120, 90, 'google-chrome', 'arxiv.org'),
                    (today_base + 210, 240, 'Idle', ''),
                ],
            )
            app.db.execute(
                "INSERT INTO sessions(start, finish, task, profile, outcome, note, fatigue, planned_minutes, status) VALUES (?,?,?,?,?,?,?,?,?)",
                (today_base, today_base + 1500, 'Draft intro', 'research', 'Made progress', 'Add chart', 2, 25, 'completed'),
            )
            app.db.commit()

            win = ui.DashboardWindow(app)
            win._set_duration(50)
            win._set_profile('closed')
            win.refresh_all()
            self.assertEqual(win.selected_minutes, 50)
            self.assertEqual(win.selected_profile, 'closed')
            for idx in range(win.notebook.get_n_pages()):
                win.notebook.set_current_page(idx)
                win.refresh_all()

            app.state = {
                'phase': 'focus',
                'start': now - 60,
                'end': now + 1440,
                'profile': 'research',
                'domains': ['youtube.com'],
                'task': 'Draft intro',
                'carry_note': 'Add chart',
            }
            win.refresh_all()
            win.tick_update()

            app.state = {
                'phase': 'break',
                'start': now - 1500,
                'end': now + 300,
                'break_total': 300,
                'long_break': True,
                'task': 'Draft intro',
                'extended': False,
            }
            win.refresh_all()
            win.tick_update()

            toast = ui.overlay('Test toast', 'Body text', [('Action', lambda: None)], duration=1)
            toast.destroy()
            win.destroy()
            app.db.close()


if __name__ == '__main__':
    unittest.main()
