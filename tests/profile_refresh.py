#!/usr/bin/env python3
"""Standalone dashboard refresh profiler (not discovered by unittest)."""
import contextlib, datetime as dt, functools, statistics, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk

import academics, agenda, core, desk, ui, worklog
from test_ui_smoke import FakeDesktop

_PERF, _DT, _DATE = time.perf_counter, dt.datetime, dt.date
BASE = _DT(2026, 10, 14, 10, 15, 0)  # Wed 10:15: Slot 5 ongoing, Slot 6 next
SAMPLES = 5


def _drain():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)


def _seed(app):
    db, today = app.db, BASE.date()
    monday = today - dt.timedelta(days=today.weekday())
    start, end, ts = monday - dt.timedelta(days=77), monday + dt.timedelta(days=46), int(BASE.timestamp())
    cids = []
    for i, (code, name, slot) in enumerate((
        ('CS 207', 'Discrete', '1'), ('CS 213', 'DSA', '2'), ('CS 215', 'Data Analysis', '5'),
        ('CS 224', 'Networks', '6'), ('CS 251', 'Systems Lab', 'L2'),
    )):
        cid = academics.save_course(db, name=name, code=code, term='Autumn 2026', room=f'LH 10{i}',
                                    start_day=start.isoformat(), end_day=end.isoformat(), today=start)
        academics.apply_iitb_slot(db, cid, slot, room=f'LH 10{i}')
        academics.ensure_course_goal(db, cid, weekly_minutes=180, today=start)
        academics.save_assessment(db, cid, f'{code} Quiz 1', 'Quiz', (today - dt.timedelta(days=10)).isoformat(),
                                  '10:00', 10, 20, 16, now=ts)
        academics.save_assessment(db, cid, f'{code} Quiz 2', 'Quiz', (today + dt.timedelta(days=3 + i)).isoformat(),
                                  '11:00', 15, 30, now=ts)
        for p in range(1, 5):
            academics.add_topic(db, cid, f'{code} Topic {p}', status='reviewed' if p < 3 else 'not_started', now=ts)
        cids.append(cid)
    past = [o for n in range(14, 0, -1)
            for o in academics.day_classes(db, today - dt.timedelta(days=n), now=BASE, include_cancelled=False)]
    for i, o in enumerate(past[:-3]):
        academics.mark_attendance(db, o['course_id'], o['day'], o['start_time'], o['end_time'], o['kind'],
                                  'Absent' if i % 9 == 0 else 'Present', slot_id=o['slot_id'],
                                  override_id=o['override_id'], now=ts - 3600)
    wids = []
    for i in range(300):
        due_at = (ts - 600 if i == 0 else ts + (3 + (i - 1) * 2) * 3600 if i < 10
                  else ts + (i - 7) * 86400 if i < 24 else None)
        wid = worklog.create(db, f'Task {i + 1}', 'research', 'course', f'Step {i + 1}', now=ts - (i + 1) * 3600,
                             course_id=cids[i % len(cids)], kind='assignment' if i % 2 else 'study',
                             due_at=due_at, estimate_minutes=30)
        if i >= 295:
            worklog.update(db, wid, outcome='Done')
        elif i < 5:
            core.add_subtask(db, f'Task {i + 1}', f'Check {i + 1}', now_ts=ts, work_id=wid)
        wids.append(wid)
    for wid, hour in ((wids[3], 16), (wids[4], 19)):
        worklog.book(db, wid, int(_DT.combine(today, dt.time(hour, 0)).timestamp()), False, minutes=25)
    agenda.save_block(db, today, 'Lunch break', '12:45', 45, 'break', weekdays=(0, 1, 2, 3, 4, 5, 6))
    agenda.save_block(db, today, 'Lab meeting', '15:30', 60, 'fixed', weekdays=(3,))
    with db:
        db.executemany(
            'INSERT INTO sessions(start,finish,task,profile,outcome,note,fatigue,planned_minutes,status,work_id,result) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            [(ts - (i + 2) * 3600, ts - (i + 2) * 3600 + 1500, f'Focus {i}', 'research', 'Progress', '', 2, 25,
              'completed', wids[i % 10], '') for i in range(10)],
        )
        db.executemany('INSERT INTO activity(stamp,seconds,app,domain) VALUES(?,?,?,?)',
                       [(ts - (i + 1) * 180, 120, 'google-chrome' if i % 2 else 'com.system76.CosmicTerm',
                         'arxiv.org' if i % 2 else '') for i in range(30)])
    return wids[1], wids[2]  # edit_wid, active_wid (wids[0] is picked by _recover)


def main():
    if not Gtk.init_check([])[0]:
        print('No graphical display available.', file=sys.stderr)
        return 2
    clock, guard_end = {'wall': BASE.timestamp(), 'mono': 1000.0}, [0]

    class _NowDate(_DATE):
        @classmethod
        def today(cls):
            d = _DT.fromtimestamp(clock['wall']).date()
            return cls(d.year, d.month, d.day)

    class _NowDatetime(_DT):
        @classmethod
        def now(cls, tz=None):
            d = _DT.fromtimestamp(clock['wall'], tz=tz)
            return cls(d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond, d.tzinfo)
        @classmethod
        def today(cls):
            return cls.now()

    def fake_guard(op='status', minutes=None):
        now = int(clock['wall'])
        if op == 'start': guard_end[0] = now + int(minutes or 0) * 60
        elif op == 'resume': guard_end[0] = now + int(minutes or 0)
        elif op == 'extend': guard_end[0] = max(guard_end[0], now) + int(minutes or 0) * 60
        elif op == 'stop': guard_end[0] = 0
        return {'end': guard_end[0], 'domains': ['social.invalid'] if guard_end[0] else []}

    with tempfile.TemporaryDirectory(prefix='focusdesk-prof-') as tmp, contextlib.ExitStack() as stack:
        root = Path(tmp)
        (root / 'conf').mkdir(mode=0o700)
        core.write(root / 'conf/settings.json', core.BASE | {'hide_on_focus_start': False, 'quiet_popups': True})
        for target, attr, val in (
            (dt, 'date', _NowDate), (dt, 'datetime', _NowDatetime), (desk, 'locked', lambda: False),
            (core, 'system_domains', lambda *_a, **_k: []), (ui, 'system_domains', lambda *_a, **_k: []),
            (desk, 'overlay', lambda *_a, **_k: None), (ui, 'overlay', lambda *_a, **_k: None),
            (desk, 'dismiss_popup', lambda: None), (ui, 'dismiss_popup', lambda: None),
        ):
            stack.enter_context(patch.object(target, attr, val))
        stack.enter_context(patch('time.time', lambda: clock['wall']))
        stack.enter_context(patch('time.monotonic', lambda: clock['mono']))
        app = desk.App(conf_dir=root / 'conf', data_dir=root / 'data', run_dir=root / 'run',
                       guard_fn=fake_guard, enable_tray=False, enable_desktop=False, enable_timer=False)
        for cb in (app.cmd.close, app.lock.close, app.db.close, ui.dismiss_popup):
            stack.callback(cb)
        app.desktop = FakeDesktop()
        app.clients = lambda: [{'family': 'chromium', 'host': 'arxiv.org', 'at': int(clock['wall'])}]
        edit_wid, active_wid = _seed(app)
        app.dashboard()
        win = app.window
        stack.callback(win.destroy)
        _drain()
        win.tick_update()
        _drain()

        counts = {'active': False, 'sql': 0, 'pages': 0, 'rows': 0}

        def wrap(obj, attr, key):
            orig = getattr(obj, attr)
            @functools.wraps(orig)
            def wrapped(*args, **kwargs):
                if counts['active']:
                    counts[key] += 1
                return orig(*args, **kwargs)
            stack.enter_context(patch.object(obj, attr, wrapped))

        for attr in ('_refresh_today_card', '_refresh_rules', '_refresh_insights', '_refresh_timeline', '_refresh_setup'):
            wrap(win, attr, 'pages')
        for page_obj in (win.goals_page, win.timetable_page, win.courses_page, win.tasks_page, win.day_page):
            wrap(page_obj, 'refresh', 'pages')
        wrap(win.tasks_page, '_task_row', 'rows')

        wrap(win.day_page, 'row', 'day_rows')

        def on_sql(_stmt):
            if counts['active']:
                counts['sql'] += 1

        def measure(fn):
            counts.update(active=True, sql=0, pages=0, rows=0, day_rows=0)
            app.db.set_trace_callback(on_sql)
            t0 = _PERF()
            try:
                fn()
            finally:
                ms = (_PERF() - t0) * 1000.0
                counts['active'] = False
                app.db.set_trace_callback(None)
            return ms, counts['sql'], counts['pages'], counts['rows'], counts['day_rows']

        def emit(label, rows):
            print(f"{label:<28} {statistics.median(r[0] for r in rows):7.2f} {statistics.median(r[1] for r in rows):5.0f} "
                  f"{statistics.median(r[2] for r in rows):5.0f} {statistics.median(r[3] for r in rows):5.0f} {statistics.median(r[4] for r in rows):5.0f}")

        def go(page):
            clock['wall'] = BASE.timestamp()
            win.notebook.set_current_page(page)
            win._refresh_page(page)
            win._display_minute, win._clients_due = int(clock['wall'] // 60), clock['mono'] + 4.0
            win.goals_page.last_update = clock['wall']
            _drain()

        def run(label, fn, prep):
            rows = []
            for i in range(SAMPLES):
                prep(i)
                rows.append(measure(fn))
                _drain()
            emit(label, rows)

        def steady(i):
            clock['wall'] = (BASE + dt.timedelta(seconds=10 + i)).timestamp()
            clock['mono'] += 1.0
            win._display_minute, win._clients_due = int(clock['wall'] // 60), clock['mono'] + 4.0

        def rollover(i):
            clock['wall'] = (BASE + dt.timedelta(minutes=i + 1)).timestamp()
            clock['mono'] += 60.0
            win._display_minute, win._clients_due = int((clock['wall'] - 1) // 60), clock['mono'] + 4.0

        def run_tab(label, page, dirty):
            go(page)
            go(0)
            rows = []
            for _ in range(SAMPLES):
                (win._dirty_pages.add if dirty else win._dirty_pages.discard)(page)
                rows.append(measure(lambda p=page: win.notebook.set_current_page(p)))
                _drain()
                win.notebook.set_current_page(0)
                win._dirty_pages.discard(0)
                _drain()
            emit(label, rows)

        print(f"{'event':<28} {'ms':>7} {'sql':>5} {'pages':>5} {'trows':>5} {'drows':>5}")
        go(0)
        run('idle steady (p0)', win.tick_update, steady)
        go(0)
        run('idle rollover (p0)', win.tick_update, rollover)
        go(8)
        run('Tasks rollover (p8)', win.tick_update, rollover)
        go(9)
        run('Day rollover (p9)', win.tick_update, rollover)
        for label, page, dirty in (('clean tab Day (p9)', 9, False), ('dirty tab Day (p9)', 9, True),
                                   ('clean tab Tasks (p8)', 8, False), ('dirty tab Tasks (p8)', 8, True)):
            run_tab(label, page, dirty)
        go(8)
        edit_n = [0]
        def edit():
            edit_n[0] += 1
            app.update_work(edit_wid, action=f'Edit step {edit_n[0]}')
        run('task edit (update_work)', edit, steady)
        clock['wall'] = BASE.timestamp()
        app.start(overrides={'work_id': active_wid, 'minutes': 60, 'profile': 'research'}, sync=True)
        _drain()
        assert app.state.get('phase') == 'focus' and app.state.get('work_id') == active_wid, app.state
        go(0)
        run('active steady (p0)', win.tick_update, steady)
        go(0)
        run('active rollover (p0)', win.tick_update, rollover)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
