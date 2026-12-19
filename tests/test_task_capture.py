import datetime as dt
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import GLib, Gtk

import academics
import academics_ui
import core
import desk
import goals
import study
import worklog


class TaskCaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = core.setup(self.root, self.root, self.root)
        self.addCleanup(self.db.close)

    def test_workspace_migration_idempotency_and_defaults(self):
        cols = {r[1] for r in self.db.execute('PRAGMA table_info(work_items)')}
        self.assertIn('workspace_extra', cols)
        self.assertIn('open_on_start', cols)
        worklog.migrate(self.db)

        wid = worklog.create(self.db, 'Plain task', 'research')
        item = worklog.get(self.db, wid)
        self.assertEqual(item['resource'], '')
        self.assertEqual(item['workspace_extra'], '')
        self.assertEqual(item['open_on_start'], 0)

        legacy = sqlite3.connect(':memory:')
        self.addCleanup(legacy.close)
        legacy.executescript("""
            CREATE TABLE work_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task TEXT NOT NULL,
                profile TEXT NOT NULL,
                created INTEGER NOT NULL,
                updated INTEGER NOT NULL,
                action TEXT NOT NULL DEFAULT '',
                resource TEXT NOT NULL DEFAULT '',
                outcome TEXT NOT NULL DEFAULT '',
                result TEXT NOT NULL DEFAULT '',
                first_work INTEGER,
                source TEXT NOT NULL
            );
            CREATE TABLE sessions (start INTEGER PRIMARY KEY, finish INTEGER, task TEXT, profile TEXT,
                planned_minutes INTEGER DEFAULT 0, status TEXT DEFAULT '', outcome TEXT DEFAULT '',
                note TEXT DEFAULT '', fatigue INTEGER);
            CREATE TABLE timer_breaks (session INTEGER PRIMARY KEY, paused INTEGER, resumed INTEGER);
            CREATE TABLE subtasks (id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL,
                title TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE goals (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);
            CREATE TABLE slots (key TEXT PRIMARY KEY);
            INSERT INTO work_items (task, profile, created, updated, source)
            VALUES ('Legacy task', 'research', 100, 100, 'manual');
        """)
        worklog.migrate(legacy)
        worklog.migrate(legacy)
        row = worklog.get(legacy, 1)
        self.assertEqual(row['task'], 'Legacy task')
        self.assertEqual(row['workspace_extra'], '')
        self.assertEqual(row['open_on_start'], 0)

    def test_workspace_validation_preservation_and_resources(self):
        doc1 = self.root / 'notes.md'
        doc2 = self.root / 'slides.pdf'
        folder = self.root / 'workspace'
        desktop = self.root / 'bad.desktop'
        doc1.write_text('notes')
        doc2.write_text('slides')
        folder.mkdir()
        desktop.write_text('[Desktop Entry]\n')

        wid = worklog.create(
            self.db,
            'Paper review',
            'research',
            resource=f' {doc1} ',
            workspace_extra=f'\n  {doc2} \n\n https://arxiv.org/abs/1234 \n',
            open_on_start=True,
        )
        item = worklog.get(self.db, wid)
        self.assertEqual(item['resource'], str(doc1))
        self.assertEqual(item['workspace_extra'], f'{doc2}\nhttps://arxiv.org/abs/1234')
        self.assertEqual(item['open_on_start'], 1)
        self.assertEqual(
            worklog.workspace_resources(item),
            [str(doc1), str(doc2), 'https://arxiv.org/abs/1234'],
        )

        # Deduplication and independence of open_on_start
        wid_dedup = worklog.create(
            self.db,
            'Dedup task',
            'research',
            resource=str(doc1),
            workspace_extra=f'{doc1}\n{folder}',
            open_on_start=False,
        )
        dedup_item = worklog.get(self.db, wid_dedup)
        self.assertEqual(dedup_item['open_on_start'], 0)
        self.assertEqual(worklog.workspace_resources(dedup_item), [str(doc1), str(folder)])
        self.assertEqual(worklog.workspace_resources(None), [])
        self.assertEqual(worklog.workspace_resources({}), [])

        # Preservation when absent in update
        worklog.update(self.db, wid, action='Read section 1')
        preserved = worklog.get(self.db, wid)
        self.assertEqual(preserved['resource'], str(doc1))
        self.assertEqual(preserved['workspace_extra'], f'{doc2}\nhttps://arxiv.org/abs/1234')
        self.assertEqual(preserved['open_on_start'], 1)

        worklog.update(self.db, wid, open_on_start=False)
        self.assertEqual(worklog.get(self.db, wid)['open_on_start'], 0)
        self.assertEqual(worklog.get(self.db, wid)['workspace_extra'], f'{doc2}\nhttps://arxiv.org/abs/1234')

        worklog.update(self.db, wid, workspace_extra='https://example.com')
        self.assertEqual(worklog.get(self.db, wid)['resource'], str(doc1))
        self.assertEqual(worklog.get(self.db, wid)['workspace_extra'], 'https://example.com')
        self.assertEqual(worklog.get(self.db, wid)['open_on_start'], 0)

        # Unrelated update on stale resource succeeds, while explicit opt-in validates primary
        stale = self.root / 'temp.txt'
        stale.write_text('temp')
        wid_stale = worklog.create(self.db, 'Stale res task', 'research', resource=str(stale))
        stale.unlink()
        worklog.update(self.db, wid_stale, outcome='Done')
        worklog.update(self.db, wid_stale, resource=str(stale), action='Summary')
        with self.assertRaises(ValueError):
            worklog.update(self.db, wid_stale, open_on_start=True)

        # Validation failures
        with self.assertRaises(ValueError):
            worklog.create(self.db, 'No primary', 'research', workspace_extra='https://example.com')
        with self.assertRaises(ValueError):
            worklog.create(self.db, 'Opt-in no primary', 'research', open_on_start=True)
        with self.assertRaises(ValueError):
            worklog.create(
                self.db,
                'Multiline primary',
                'research',
                resource=f'{doc1}\n{doc2}',
            )
        with self.assertRaises(ValueError):
            worklog.create(
                self.db,
                'Too many extras',
                'research',
                resource=str(doc1),
                workspace_extra=f'{doc2}\n{folder}\nhttps://example.com',
            )
        with self.assertRaises(ValueError):
            worklog.create(
                self.db,
                'Bad extra URI',
                'research',
                resource=str(doc1),
                workspace_extra='relative/path',
            )
        with self.assertRaises(ValueError):
            worklog.create(
                self.db,
                'Desktop extra',
                'research',
                resource=str(doc1),
                workspace_extra=str(desktop),
            )
        with self.assertRaises(ValueError):
            worklog.create(self.db, 'Bad flag', 'research', resource=str(doc1), open_on_start=1)
        with self.assertRaises(ValueError):
            worklog.create(self.db, 'Bad extra type', 'research', resource=str(doc1), workspace_extra=['a'])

        # Clearing primary while extras/opt-in remain fails; clearing all succeeds
        with self.assertRaises(ValueError):
            worklog.update(self.db, wid, resource='')
        worklog.update(self.db, wid, resource='', workspace_extra='', open_on_start=False)
        cleared = worklog.get(self.db, wid)
        self.assertEqual((cleared['resource'], cleared['workspace_extra'], cleared['open_on_start']), ('', '', 0))

    def test_list_tasks_includes_plain_tasks_and_filters_generated_or_logs(self):
        now_dt = dt.datetime(2026, 12, 14, 10, 0)
        now_ts = int(now_dt.timestamp())
        today = now_dt.date()

        cid = academics.save_course(self.db, 'Algorithms', code='CS 218', today=today)
        arch_cid = academics.save_course(self.db, 'Old Course', code='CS 001', today=today)
        academics.archive_course(self.db, arch_cid, True)
        gid = goals.save(self.db, 'Daily reading', 'daily', 'minutes', 30)

        t_course_plain = worklog.create(self.db, 'Plain course-tab task', 'research', source='course', now=now_ts)
        t_manual = worklog.create(self.db, 'Manual timer task', 'research', source='manual', now=now_ts)
        t_plan = worklog.create(self.db, 'Planned task', 'research', source='plan', now=now_ts)
        t_done = worklog.create(self.db, 'Completed plain task', 'research', source='course', now=now_ts)
        worklog.update(self.db, t_done, outcome='Done')
        t_arch = worklog.create(self.db, 'Archived course task', 'research', source='course', course_id=arch_cid, now=now_ts)

        log_plain = worklog.create(self.db, 'Offline log', 'research', source='manual log', now=now_ts)
        log_linked = worklog.create(self.db, 'Reading log', 'research', source='manual log', kind='reading', now=now_ts)
        sched_plain = worklog.create(self.db, 'Daily routine', 'research', source='schedule', now=now_ts)
        goal_rem = worklog.create(self.db, 'Goal reminder', 'research', source='goal reminder', goal_id=gid, now=now_ts)

        study.plan_pair(
            self.db,
            [(today + dt.timedelta(days=1)).isoformat(), (today + dt.timedelta(days=2)).isoformat()],
            ['Study A', 'Study B'],
            '10:00',
            45,
            'research',
            now=now_ts,
        )
        study.plan_pair(
            self.db,
            [(today + dt.timedelta(days=3)).isoformat(), (today + dt.timedelta(days=4)).isoformat()],
            ['Linked study', 'Unlinked study'],
            '10:00',
            45,
            'research',
            now=now_ts,
            contexts=[{'course_id': cid}, {}],
        )
        linked_study_id = self.db.execute(
            "SELECT id FROM work_items WHERE task='Linked study'"
        ).fetchone()[0]

        all_ids = {item['id'] for item in academics.list_tasks(self.db, include_done=True)}
        for expected in (t_course_plain, t_manual, t_plan, t_done, t_arch, log_linked, linked_study_id):
            self.assertIn(expected, all_ids)
        for excluded in (log_plain, sched_plain, goal_rem):
            self.assertNotIn(excluded, all_ids)
        unlinked_study_ids = {
            r[0] for r in self.db.execute(
                "SELECT id FROM work_items WHERE source='study' AND course_id IS NULL"
            )
        }
        self.assertTrue(all_ids.isdisjoint(unlinked_study_ids))

        open_ids = {item['id'] for item in academics.list_tasks(self.db, include_done=False)}
        self.assertIn(t_course_plain, open_ids)
        self.assertNotIn(t_done, open_ids)

        course_ids = {item['id'] for item in academics.list_tasks(self.db, course_id=cid)}
        self.assertEqual(course_ids, {linked_study_id})
        arch_ids = {item['id'] for item in academics.list_tasks(self.db, course_id=arch_cid)}
        self.assertEqual(arch_ids, {t_arch})

    def test_gtk_task_row_and_dialog_capture(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')

        win = Gtk.Window()
        self.addCleanup(win.destroy)
        win.app = SimpleNamespace(
            db=self.db,
            state={},
            update_work=lambda wid, **kw: worklog.update(self.db, wid, **kw),
        )
        win.selected_profile = 'research'
        win.selected_minutes = 25
        win.refresh_all = lambda: None

        page = academics_ui.TasksPage(win)
        cid = academics.save_course(self.db, 'Algorithms', code='CS 218')
        gid = goals.save(self.db, 'Weekly problem sets', 'weekly', 'results', 2)
        doc1 = self.root / 'paper.pdf'
        doc2 = self.root / 'notes.txt'
        doc1.write_text('pdf')
        doc2.write_text('notes')

        # Task row label simplification: avoid 'General · Task'
        w_plain = worklog.create(self.db, 'Buy notebook', 'research', source='course')
        w_course = worklog.create(self.db, 'Read Ch 2', 'research', source='course', course_id=cid)
        w_full = worklog.create(
            self.db, 'Problem set 1', 'research', source='course', course_id=cid, kind='assignment'
        )
        by_id = {t['id']: t for t in academics.list_tasks(self.db)}

        def first_label(row):
            return row.get_children()[0].get_children()[0].get_text()

        plain_lbl = first_label(page._task_row(by_id[w_plain], 0))
        self.assertEqual(plain_lbl, 'Buy notebook')
        self.assertNotIn('General', plain_lbl)
        self.assertEqual(first_label(page._task_row(by_id[w_course], 0)), 'CS 218 · Read Ch 2')
        self.assertEqual(first_label(page._task_row(by_id[w_full], 0)), 'CS 218 · Assignment · Problem set 1')

        def find_dialog(title):
            return next(d for d in Gtk.Window.list_toplevels() if isinstance(d, Gtk.Dialog) and d.get_title() == title)

        def task_grid(dialog):
            scroll = dialog.get_content_area().get_children()[0]
            self.assertIsInstance(scroll, Gtk.ScrolledWindow)
            grid = scroll.get_child().get_child()
            self.assertIsInstance(grid, Gtk.Grid)
            return grid

        # 1) New task: collapsed details, default '' Task, Enter on title saves
        errors = []

        def submit_title_enter():
            try:
                dlg = find_dialog('New task')
                grid = task_grid(dlg)
                title_e = grid.get_child_at(1, 0)
                details = grid.get_child_at(0, 4)
                details_grid = details.get_child()
                kind_c = details_grid.get_child_at(1, 0)
                self.assertFalse(details.get_expanded())
                self.assertEqual(kind_c.get_active_id(), '')
                title_e.set_text('Quick enter task')
                title_e.activate()
            except BaseException as exc:
                errors.append(exc)
                find_dialog('New task').response(Gtk.ResponseType.CANCEL)
            return False

        GLib.idle_add(submit_title_enter)
        page._task_dialog()
        self.assertEqual(errors, [])
        quick = self.db.execute("SELECT * FROM work_items WHERE task='Quick enter task'").fetchone()
        self.assertIsNotNone(quick)
        quick_item = worklog.get(self.db, quick[0])
        self.assertEqual(quick_item['kind'], '')
        self.assertEqual(quick_item['source'], 'course')

        # 2) Parked thought conversion preserves '' default kind and closes parked thought
        pid = core.add_park_item(self.db, 'Convert parked idea')

        def submit_parked():
            try:
                dlg = find_dialog('New task')
                grid = task_grid(dlg)
                title_e = grid.get_child_at(1, 0)
                details = grid.get_child_at(0, 4)
                kind_c = details.get_child().get_child_at(1, 0)
                self.assertEqual(title_e.get_text(), 'Convert parked idea')
                self.assertFalse(details.get_expanded())
                self.assertEqual(kind_c.get_active_id(), '')
                dlg.response(Gtk.ResponseType.OK)
            except BaseException as exc:
                errors.append(exc)
                find_dialog('New task').response(Gtk.ResponseType.CANCEL)
            return False

        GLib.idle_add(submit_parked)
        page._task_dialog(parked={'id': pid, 'text': 'Convert parked idea'})
        self.assertEqual(errors, [])
        self.assertEqual(core.list_park_items(self.db), [])
        parked_row = self.db.execute("SELECT id, kind FROM work_items WHERE task='Convert parked idea'").fetchone()
        self.assertIsNotNone(parked_row)
        self.assertEqual(parked_row[1], '')

        # 3) Hidden details validation expands details and shows error, then valid workspace saves
        def submit_bad_then_fix():
            try:
                dlg = find_dialog('New task')
                grid = task_grid(dlg)
                title_e = grid.get_child_at(1, 0)
                details = grid.get_child_at(0, 4)
                details_grid = details.get_child()
                extra_tv = details_grid.get_child_at(1, 3).get_child()
                self.assertFalse(details.get_expanded())
                title_e.set_text('Workspace paper')
                extra_tv.get_buffer().set_text('relative/bad/path')

                def check_expanded_and_fix():
                    try:
                        err_lbl = grid.get_child_at(0, 5)
                        res_e = details_grid.get_child_at(1, 2)
                        open_chk = details_grid.get_child_at(1, 4)
                        self.assertTrue(details.get_expanded())
                        self.assertTrue(err_lbl.get_text())
                        res_e.set_text(str(doc1))
                        extra_tv.get_buffer().set_text(f'{doc2}\nhttps://arxiv.org/abs/1234')
                        open_chk.set_active(True)
                        dlg.response(Gtk.ResponseType.OK)
                    except BaseException as exc:
                        errors.append(exc)
                        dlg.response(Gtk.ResponseType.CANCEL)
                    return False

                GLib.idle_add(check_expanded_and_fix)
                dlg.response(Gtk.ResponseType.OK)
            except BaseException as exc:
                errors.append(exc)
                find_dialog('New task').response(Gtk.ResponseType.CANCEL)
            return False

        GLib.idle_add(submit_bad_then_fix)
        page._task_dialog()
        self.assertEqual(errors, [])
        ws_id = self.db.execute("SELECT id FROM work_items WHERE task='Workspace paper'").fetchone()[0]
        ws_item = worklog.get(self.db, ws_id)
        self.assertEqual(ws_item['resource'], str(doc1))
        self.assertEqual(ws_item['workspace_extra'], f'{doc2}\nhttps://arxiv.org/abs/1234')
        self.assertEqual(ws_item['open_on_start'], 1)

        # 4) Editing a linked task preserves kind, goal, estimate, and workspace when details stay collapsed
        linked_id = worklog.create(
            self.db,
            'Linked assignment',
            'research',
            source='course',
            course_id=cid,
            goal_id=gid,
            kind='assignment',
            estimate_minutes=60,
            resource=str(doc1),
            workspace_extra=str(doc2),
            open_on_start=True,
        )

        def edit_linked():
            try:
                dlg = find_dialog('Edit task')
                grid = task_grid(dlg)
                title_e = grid.get_child_at(1, 0)
                details = grid.get_child_at(0, 4)
                self.assertFalse(details.get_expanded())
                title_e.set_text('Linked assignment v2')
                dlg.response(Gtk.ResponseType.OK)
            except BaseException as exc:
                errors.append(exc)
                find_dialog('Edit task').response(Gtk.ResponseType.CANCEL)
            return False

        GLib.idle_add(edit_linked)
        page._task_dialog(worklog.get(self.db, linked_id))
        self.assertEqual(errors, [])
        edited = worklog.get(self.db, linked_id)
        self.assertEqual(edited['task'], 'Linked assignment v2')
        self.assertEqual(edited['kind'], 'assignment')
        self.assertEqual(edited['goal_id'], gid)
        self.assertEqual(edited['estimate_minutes'], 60)
        self.assertEqual(edited['resource'], str(doc1))
        self.assertEqual(edited['workspace_extra'], str(doc2))
        self.assertEqual(edited['open_on_start'], 1)

    def test_task_dialog_refresh_count(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')

        app = desk.App(
            conf_dir=self.root / 'conf',
            data_dir=self.root / 'data',
            run_dir=self.root / 'run',
            guard_fn=lambda op='status', minutes=None: {'end': 0, 'domains': []},
            enable_tray=False,
            enable_desktop=False,
            enable_timer=False,
        )
        self.addCleanup(app.cmd.close)
        self.addCleanup(app.lock.close)
        self.addCleanup(app.db.close)

        win = Gtk.Window()
        self.addCleanup(win.destroy)
        win.app = app
        app.window = win
        win.selected_profile = 'research'
        win.selected_minutes = 25
        refreshes = []

        def record_refresh(*, work_only=False):
            refreshes.append(work_only)

        win.refresh_all = record_refresh
        page = academics_ui.TasksPage(win)
        errors = []

        def find_dialog(title):
            return next(d for d in Gtk.Window.list_toplevels() if isinstance(d, Gtk.Dialog) and d.get_title() == title)

        def task_grid(dialog):
            return dialog.get_content_area().get_children()[0].get_child().get_child()

        def schedule(title, action, text=None):
            def act():
                dlg = find_dialog(title)
                try:
                    if text is not None:
                        task_grid(dlg).get_child_at(1, 0).set_text(text)
                    dlg.response(action)
                except BaseException as exc:
                    errors.append(exc)
                    dlg.response(Gtk.ResponseType.CANCEL)
                return False

            GLib.idle_add(act)

        # Create save refreshes once
        refreshes.clear()
        schedule('New task', Gtk.ResponseType.OK, 'Created task')
        created_id = page._task_dialog()
        self.assertEqual(errors, [])
        self.assertIsNotNone(created_id)
        self.assertEqual(worklog.get(app.db, created_id)['task'], 'Created task')
        self.assertEqual(refreshes, [False])

        # Create cancel refreshes once
        refreshes.clear()
        schedule('New task', Gtk.ResponseType.CANCEL, 'Cancelled create')
        self.assertIsNone(page._task_dialog())
        self.assertEqual(errors, [])
        self.assertEqual(refreshes, [False])

        # Existing task edit save refreshes once via App.update_work -> save -> refresh_dashboard
        refreshes.clear()
        schedule('Edit task', Gtk.ResponseType.OK, 'Edited task')
        self.assertIsNone(page._task_dialog(worklog.get(app.db, created_id)))
        self.assertEqual(errors, [])
        self.assertEqual(worklog.get(app.db, created_id)['task'], 'Edited task')
        self.assertEqual(refreshes, [True])

        # Existing task edit cancel refreshes once
        refreshes.clear()
        schedule('Edit task', Gtk.ResponseType.CANCEL, 'Cancelled edit')
        page._task_dialog(worklog.get(app.db, created_id))
        self.assertEqual(errors, [])
        self.assertEqual(worklog.get(app.db, created_id)['task'], 'Edited task')
        self.assertEqual(refreshes, [False])

        # Failed edit validation followed by cancel still refreshes once
        def invalid_then_cancel():
            dlg = find_dialog('Edit task')
            try:
                grid = task_grid(dlg)
                grid.get_child_at(1, 0).set_text('')

                def check_error_and_cancel():
                    try:
                        self.assertTrue(grid.get_child_at(0, 5).get_text())
                    except BaseException as exc:
                        errors.append(exc)
                    dlg.response(Gtk.ResponseType.CANCEL)
                    return False

                GLib.idle_add(check_error_and_cancel)
                dlg.response(Gtk.ResponseType.OK)
            except BaseException as exc:
                errors.append(exc)
                dlg.response(Gtk.ResponseType.CANCEL)
            return False

        refreshes.clear()
        GLib.idle_add(invalid_then_cancel)
        page._task_dialog(worklog.get(app.db, created_id))
        self.assertEqual(errors, [])
        self.assertEqual(worklog.get(app.db, created_id)['task'], 'Edited task')
        self.assertEqual(refreshes, [False])


if __name__ == '__main__':
    unittest.main()
