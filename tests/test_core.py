import datetime as dt
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import core


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conf = self.root / 'conf'
        self.data = self.root / 'data'
        self.run = self.root / 'run'
        self.db = core.setup(data_dir=self.data, conf_dir=self.conf, run_dir=self.run)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_config_defaults_and_validation(self):
        cfg = core.config(self.conf)
        self.assertEqual(cfg['profile'], 'research')
        self.assertEqual(cfg['idle_minutes'], 3)
        self.assertEqual(cfg['blocked_sites'], [])
        self.assertTrue(cfg['schedule'][0]['enabled'])
        self.assertTrue(cfg['hide_on_focus_start'])
        self.assertFalse(cfg['minimize_browsers_in_closed'])
        self.assertIn('google-chrome', core.BROWSER_APPS)
        self.assertIn('firefox', core.BROWSER_APPS)

        bad = dict(cfg, idle_minutes=0)
        core.write(self.conf / 'settings.json', bad)
        with self.assertRaises(ValueError):
            core.config(self.conf)

        bad_sites = dict(cfg, blocked_sites=[''])
        core.write(self.conf / 'settings.json', bad_sites)
        with self.assertRaises(ValueError):
            core.config(self.conf)

        for flag in ('hide_on_focus_start', 'minimize_browsers_in_closed'):
            core.write(self.conf / 'settings.json', dict(cfg, **{flag: 'yes'}))
            with self.assertRaises(ValueError):
                core.config(self.conf)

    def test_legacy_sqlite_migration(self):
        legacy_dir = self.root / 'legacy_data'
        legacy_dir.mkdir()
        legacy_db = sqlite3.connect(legacy_dir / 'history.sqlite')
        legacy_db.executescript(
            """
            CREATE TABLE activity (stamp INTEGER, seconds INTEGER, app TEXT, domain TEXT);
            CREATE TABLE sessions (start INTEGER PRIMARY KEY, finish INTEGER, task TEXT, profile TEXT, outcome TEXT DEFAULT '', note TEXT DEFAULT '', fatigue INTEGER);
            CREATE TABLE slots (key TEXT PRIMARY KEY);
            INSERT INTO sessions(start, finish, task, profile, outcome, note, fatigue) VALUES (1000, 2500, 'Old task', 'research', 'Made progress', 'Check log', 1);
            """
        )
        legacy_db.close()

        migrated = core.setup(data_dir=legacy_dir, conf_dir=self.conf, run_dir=self.run)
        cols = {r[1] for r in migrated.execute('PRAGMA table_info(sessions)').fetchall()}
        self.assertIn('planned_minutes', cols)
        self.assertIn('status', cols)
        rows = core.recent_sessions(migrated)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['task'], 'Old task')
        self.assertEqual(rows[0]['status'], 'completed')
        migrated.close()

    def test_matching_and_formatting(self):
        self.assertTrue(core.matches('Code', ['code', 'firefox']))
        self.assertFalse(core.matches('steam', ['code']))
        self.assertTrue(core.domain_match('Sub.YouTube.com', ['youtube.com']))
        self.assertFalse(core.domain_match('notyoutube.com', ['youtube.com']))
        self.assertEqual(core.friendly_app('com.system76.CosmicTerm'), 'COSMIC Terminal')
        self.assertEqual(core.friendly_app('org.kde.kate'), 'kate')
        self.assertEqual(core.format_duration(45), '45s')
        self.assertEqual(core.format_duration(3900), '1h 05m')

    def test_due_and_stable_slot_identifier(self):
        slot = {'days': [0, 2], 'time': '09:30', 'profile': 'research', 'task': 'Write', 'enabled': True}
        mon_928 = dt.datetime(2026, 12, 7, 9, 28)  # Monday
        self.assertTrue(core.due(slot, mon_928, 2))
        self.assertFalse(core.due(slot, mon_928, 0))
        disabled = dict(slot, enabled=False)
        self.assertFalse(core.due(disabled, mon_928, 2))
        self.assertEqual(core.slot_identifier(slot), core.slot_identifier(dict(slot, days=[2, 0])))

    def test_metrics_timeline_and_idle_relabel(self):
        today = dt.date.today()
        base = int(dt.datetime.combine(today, dt.time(10, 0)).timestamp())
        # Activity: 60s code -> 5s blip firefox -> 60s code -> 300s Idle
        rows = [
            (base, 60, 'code', ''),
            (base + 60, 5, 'firefox', 'github.com'),
            (base + 65, 60, 'code', ''),
            (base + 125, 180, 'Idle', ''),
            (base + 305, 120, 'Idle', ''),
        ]
        self.db.executemany('INSERT INTO activity VALUES (?,?,?,?)', rows)
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, outcome, note, fatigue, planned_minutes, status) VALUES (?,?,?,?,?,?,?,?,?)",
            (base, base + 1500, 'Build widget', 'research', 'Reached target', 'Wire tests', 1, 25, 'completed'),
        )
        self.db.execute(
            "INSERT INTO sessions(start, finish, task, profile, status) VALUES (?,?,?,?,?)",
            (base + 2000, base + 2030, 'Aborted', 'research', 'stopped'),
        )
        self.db.commit()

        m = core.metrics(self.db, days=1, now_ts=base + 3000)
        self.assertEqual(m['completed_sessions'], 1)
        self.assertEqual(m['stopped_sessions'], 1)
        self.assertEqual(m['focus_seconds'], 1530)
        self.assertEqual(m['idle_seconds'], 300)
        self.assertEqual(m['apps'][0], ('code', 120))
        self.assertEqual(core.latest_note_for_task(self.db, 'Build widget'), 'Wire tests')
        self.assertIn('Build widget', core.task_suggestions(self.db))

        raw = core.timeline_blocks(self.db, day_date=today, grouped=False)
        grouped = core.timeline_blocks(self.db, day_date=today, grouped=True)
        self.assertEqual(len(raw), 4)
        self.assertEqual(len(grouped), 2)
        self.assertEqual(grouped[1]['seconds'], 125)

        stretch = core.latest_idle_stretch(self.db, day_date=today)
        self.assertIsNotNone(stretch)
        self.assertEqual(stretch['seconds'], 300)
        core.relabel_idle_stretch(self.db, stretch['rowids'])
        m2 = core.metrics(self.db, days=1, now_ts=base + 3000)
        self.assertEqual(m2['paper_seconds'], 300)
        self.assertEqual(m2['idle_seconds'], 0)

        out = self.root / 'export.json'
        core.export_history(self.db, out)
        exported = json.loads(out.read_text())
        self.assertEqual(len(exported['sessions']), 2)
        self.assertIn('Foreground activity', core.report(self.db, days=1))

    def test_parking_lot_subtasks_events_and_rhythm(self):
        pid = core.add_park_item(self.db, '  Check Moodle deadline  ', source='browser')
        self.assertIsNotNone(pid)
        items = core.list_park_items(self.db)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['text'], 'Check Moodle deadline')
        self.assertEqual(items[0]['source'], 'browser')
        core.toggle_park_item(self.db, pid)
        self.assertEqual(core.list_park_items(self.db, include_done=False), [])
        core.delete_park_item(self.db, pid)
        self.assertEqual(core.list_park_items(self.db, include_done=True), [])

        sid1 = core.add_subtask(self.db, 'ML Homework', 'Check tensor shape')
        sid2 = core.add_subtask(self.db, 'ML Homework', 'Plot loss curve')
        steps = core.list_subtasks(self.db, task='ML Homework')
        self.assertEqual([s['title'] for s in steps], ['Check tensor shape', 'Plot loss curve'])
        core.toggle_subtask(self.db, sid1)
        open_steps = core.list_subtasks(self.db, task='ML Homework', only_open=True)
        self.assertEqual([s['id'] for s in open_steps], [sid2])
        core.clear_done_subtasks(self.db, task='ML Homework')
        self.assertEqual(len(core.list_subtasks(self.db, task='ML Homework')), 1)
        core.delete_subtask(self.db, sid2)

        core.record_event(self.db, 'redirect', 'browser')
        core.record_event(self.db, 'minimize', 'discord')
        m = core.metrics(self.db, days=1)
        self.assertEqual(m['redirects_count'], 1)
        self.assertEqual(m['minimized_count'], 1)
        self.assertEqual(m['parked_count'], 1)
        self.assertEqual(m['saves_count'], 3)

        rhythm = core.seven_day_rhythm(self.db)
        self.assertEqual(len(rhythm), 7)

    def test_read_handles_corrupt_json_and_returns_copy(self):
        bad_file = self.root / 'corrupt.json'
        bad_file.write_text('{broken json')
        sentinel = {'nested': [1]}
        loaded = core.read(bad_file, sentinel)
        self.assertEqual(loaded, {'nested': [1]})
        loaded['nested'].append(2)
        self.assertEqual(sentinel['nested'], [1])
        self.assertIsNone(core.read(bad_file))

    def test_stuck_summary_aggregation_and_since_filter(self):
        base = 1_700_000_000
        since = base - 7 * 86400
        self.assertEqual(core.stuck_summary(self.db, since), {'blocked_count': 0, 'top_stuck_tasks': []})

        rows = [
            # Before `since`: must be excluded
            (since - 100, since - 50, 'Old blocked task', 'research', 'Blocked', 3, 'stopped'),
            # Task A: 3 stuck sessions (Blocked, Stuck, stopped+fatigue=3 counts as 1)
            (since, since + 600, 'Task A', 'research', 'Blocked', 2, 'completed'),
            (since + 1000, since + 1500, 'Task A', 'research', 'Stuck', 1, 'completed'),
            (since + 2000, since + 2300, 'Task A', 'research', 'Blocked', 3, 'stopped'),
            # Task B: 2 stuck sessions (one ended early, one drained)
            (since + 3000, since + 3200, 'Task B', 'research', '', 1, 'stopped'),
            (since + 4000, since + 5500, 'Task B', 'research', 'Progress', 3, 'completed'),
            # Task C: 2 stuck sessions (more recent than Task B)
            (since + 6000, since + 6400, 'Task C', 'research', '', 3, 'completed'),
            (since + 7000, since + 7400, 'Task C', 'research', 'Blocked', 2, 'completed'),
            # Task D: 1 stuck session (should be truncated by top-3 limit)
            (since + 8000, since + 8200, 'Task D', 'research', '', 1, 'stopped'),
            # Normal completed session: must NOT count as stuck
            (since + 9000, since + 10500, 'Smooth Task', 'research', 'Done', 1, 'completed'),
            # Blank task with Blocked outcome: increments blocked_count, omitted from top_stuck_tasks
            (since + 11000, since + 11200, '', 'research', 'Blocked', 2, 'completed'),
        ]
        self.db.executemany(
            'INSERT INTO sessions(start, finish, task, profile, outcome, fatigue, status) VALUES (?,?,?,?,?,?,?)',
            rows,
        )
        self.db.commit()

        summary = core.stuck_summary(self.db, since)
        self.assertEqual(summary['blocked_count'], 5)
        self.assertEqual(summary['top_stuck_tasks'], [('Task A', 3), ('Task C', 2), ('Task B', 2)])

        # Narrowing `since` filters out earlier sessions
        recent = core.stuck_summary(self.db, since + 7500)
        self.assertEqual(recent['blocked_count'], 1)
        self.assertEqual(recent['top_stuck_tasks'], [('Task D', 1)])

    def test_theme_defaults_normalization_and_no_rewrite(self):
        self.assertEqual(core.BASE['theme'], 'system')
        self.assertEqual(core.config(self.conf)['theme'], 'system')

        settings_path = self.conf / 'settings.json'
        for raw_val, expected in (
            ('system', 'system'),
            ('light', 'light'),
            ('dark', 'dark'),
            ('  DARK  ', 'dark'),
            ('Light', 'light'),
            ('sepia', 'system'),
            ('', 'system'),
            (None, 'system'),
            (True, 'system'),
            (123, 'system'),
            (['dark'], 'system'),
            ({'mode': 'dark'}, 'system'),
        ):
            payload = dict(core.BASE, theme=raw_val, minutes=42, blocked_sites=['example.com'])
            core.write(settings_path, payload)
            before_text = settings_path.read_text()
            cfg = core.config(self.conf)
            self.assertEqual(cfg['theme'], expected)
            self.assertEqual(cfg['minutes'], 42)
            self.assertEqual(cfg['blocked_sites'], ['example.com'])
            self.assertTrue(cfg['schedule'][0]['enabled'])
            self.assertEqual(settings_path.read_text(), before_text)

        # Missing theme key falls back cleanly without rewriting the file
        no_theme = dict(core.BASE, minutes=33)
        no_theme.pop('theme', None)
        core.write(settings_path, no_theme)
        before_text = settings_path.read_text()
        cfg = core.config(self.conf)
        self.assertEqual(cfg['theme'], 'system')
        self.assertEqual(cfg['minutes'], 33)
        self.assertEqual(settings_path.read_text(), before_text)


if __name__ == '__main__':
    unittest.main()
