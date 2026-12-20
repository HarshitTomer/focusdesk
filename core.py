import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import time

import worklog
import goals
import academics
import routines

RUN = Path(os.environ.get('XDG_RUNTIME_DIR', '/run/user/' + str(os.getuid()))) / 'focusdesk'
CONF = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'focusdesk'
DATA = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'focusdesk'
SYSTEM_DOMAINS = Path('/etc/focusdesk/domains')
MAX_FOCUS_MINUTES = 360
MAX_BREAK_MINUTES = 120
BREAK_THRESHOLD_MINUTES = 10

THEMES = ('system', 'light', 'dark')

BASE = {
    'profile': 'research',
    'theme': 'system',
    'minutes': 25,
    'break_minutes': 5,
    'idle_minutes': 3,
    'daily_goal_minutes': 120,
    'routine': {},
    'meals': {'Lunch': ['12:30', '14:00'], 'Snacks': ['17:00', '17:30']},
    'stop_cooldown_seconds': 0,
    'halfway_nudge': False,
    'winddown_nudge': False,
    'drift_alerts': False,
    'quiet_popups': True,
    'focus_overlays': True,
    'hide_on_focus_start': True,
    'minimize_browsers_in_closed': False,
    'class_reminder_minutes': 30,
    'pause_auto_during_classes': True,
    'task': 'Advance my current research task',
    'blocked_apps': ['discord', 'com.discordapp.Discord', 'steam'],
    'allowed_apps': [
        'com.system76.CosmicTerm',
        'org.gnome.Evince',
        'code',
        'firefox',
        'google-chrome',
        'chromium',
        'brave-browser',
    ],
    'blocked_sites': [],
    'allowed_sites': ['arxiv.org', 'iitb.ac.in', 'github.com', 'overleaf.com'],
    'excluded_sites': [],
    'schedule': [
        {
            'days': [0, 1, 2, 3, 4],
            'time': '09:30',
            'task': 'Advance my current research task',
            'profile': 'research',
            'enabled': True,
            'automatic': False,
        }
    ],
}

BROWSER_APPS = ('firefox', 'org.mozilla.firefox', 'google-chrome', 'chromium', 'chromium-browser', 'brave-browser')

APP_LABELS = {
    'com.system76.CosmicTerm': 'COSMIC Terminal',
    'com.system76.CosmicEdit': 'COSMIC Editor',
    'com.system76.CosmicFiles': 'COSMIC Files',
    'com.system76.CosmicSettings': 'COSMIC Settings',
    'com.system76.CosmicStore': 'COSMIC Store',
    'org.gnome.Evince': 'Evince PDF',
    'org.gnome.Nautilus': 'Files',
    'org.gnome.Terminal': 'GNOME Terminal',
    'com.discordapp.Discord': 'Discord',
    'discord': 'Discord',
    'steam': 'Steam',
    'zapfast': 'ZapFast',
    'code': 'VS Code',
    'code-oss': 'VS Code',
    'firefox': 'Firefox',
    'org.mozilla.firefox': 'Firefox',
    'google-chrome': 'Google Chrome',
    'chromium': 'Chromium',
    'chromium-browser': 'Chromium',
    'brave-browser': 'Brave',
    'vivaldi-stable': 'Vivaldi',
    'microsoft-edge': 'Edge',
    'slack': 'Slack',
    'obsidian': 'Obsidian',
    'alacritty': 'Alacritty',
    'kitty': 'Kitty',
    'org.wezfurlong.wezterm': 'WezTerm',
    'org.kde.okular': 'Okular',
    'libreoffice-writer': 'LibreOffice Writer',
    'libreoffice-calc': 'LibreOffice Calc',
    'zotero': 'Zotero',
}


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(obj, f, indent=2)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return copy.deepcopy(default)


def normalize_theme(value):
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in THEMES:
            return norm
    return 'system'


def validate_config(raw):
    c = BASE | raw
    c['theme'] = normalize_theme(c.get('theme'))
    academics.meal_windows(c['meals'])
    routines.validate(c['routine'])
    if c['profile'] not in ('research', 'closed') or any(
        type(c[key]) is not int or not 1 <= c[key] <= limit
        for key, limit in (('minutes', MAX_FOCUS_MINUTES), ('break_minutes', MAX_BREAK_MINUTES))
    ):
        raise ValueError('Check the profile and durations in settings.json')
    if type(c.get('idle_minutes', 3)) is not int or not 1 <= c.get('idle_minutes', 3) <= 30:
        raise ValueError('Idle minutes must be between 1 and 30')
    if type(c.get('daily_goal_minutes', 120)) is not int or not 15 <= c.get('daily_goal_minutes', 120) <= 600:
        raise ValueError('Daily goal minutes must be between 15 and 600')
    if type(c['stop_cooldown_seconds']) is not int or not 0 <= c['stop_cooldown_seconds'] <= 30:
        raise ValueError('Stop cooldown seconds must be between 0 and 30')
    for flag in ('halfway_nudge', 'winddown_nudge', 'drift_alerts', 'quiet_popups', 'focus_overlays',
                 'hide_on_focus_start', 'minimize_browsers_in_closed', 'pause_auto_during_classes'):
        if not isinstance(c[flag], bool):
            raise ValueError('Expected boolean for ' + flag)
    if type(c.get('class_reminder_minutes', 30)) is not int or not 0 <= c.get('class_reminder_minutes', 30) <= 120:
        raise ValueError('Class reminder minutes must be between 0 and 120')
    for k in ('blocked_apps', 'allowed_apps', 'blocked_sites', 'allowed_sites', 'excluded_sites'):
        if not isinstance(c[k], list) or not all(isinstance(s, str) and s.strip() for s in c[k]):
            raise ValueError('Expected a list of names in ' + k)
    if not isinstance(c['task'], str) or not isinstance(c['schedule'], list):
        raise ValueError('Check the task and schedule fields')
    normalized_schedule = []
    for slot in c['schedule']:
        if not isinstance(slot, dict) or not isinstance(slot.get('task', ''), str) or not isinstance(slot.get('days'), list):
            raise ValueError('Invalid schedule entry')
        # Scheduling and agenda ordering both use local minute precision.
        clock = dt.time.fromisoformat(slot['time'])
        if slot.get('profile', c['profile']) not in ('research', 'closed') or not all(
            type(x) is int and 0 <= x < 7 for x in slot['days']
        ):
            raise ValueError('Invalid schedule')
        if not isinstance(slot.get('enabled', True), bool):
            raise ValueError('Invalid schedule enabled flag')
        if not isinstance(slot.get('automatic', True), bool) or not all(
            isinstance(slot.get(field, ''), str) for field in ('action', 'resource')
        ):
            raise ValueError('Invalid schedule behavior or first action')
        entry = dict(slot, time=clock.strftime('%H:%M'))
        entry.setdefault('enabled', True)
        normalized_schedule.append(entry)
    c['schedule'] = normalized_schedule
    return c


def config(conf_dir=None):
    target = Path(conf_dir) if conf_dir is not None else CONF
    return validate_config(read(target / 'settings.json', {}))


def setup(data_dir=None, conf_dir=None, run_dir=None):
    run_target = Path(run_dir) if run_dir is not None else RUN
    conf_target = Path(conf_dir) if conf_dir is not None else CONF
    data_target = Path(data_dir) if data_dir is not None else DATA
    for path in (run_target, conf_target, data_target):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not (conf_target / 'settings.json').exists():
        write(conf_target / 'settings.json', BASE)
    db = sqlite3.connect(data_target / 'history.sqlite')
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS activity (stamp INTEGER, seconds INTEGER, app TEXT, domain TEXT);
        CREATE INDEX IF NOT EXISTS activity_time ON activity(stamp);
        CREATE TABLE IF NOT EXISTS sessions (
            start INTEGER PRIMARY KEY,
            finish INTEGER,
            task TEXT,
            profile TEXT,
            outcome TEXT DEFAULT '',
            note TEXT DEFAULT '',
            fatigue INTEGER,
            planned_minutes INTEGER DEFAULT 0,
            status TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS sessions_start ON sessions(start);
        CREATE TABLE IF NOT EXISTS slots (key TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS parking_lot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created INTEGER,
            text TEXT,
            source TEXT DEFAULT 'desktop',
            done INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS subtasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created INTEGER,
            task TEXT,
            title TEXT,
            done INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS events (
            stamp INTEGER,
            kind TEXT,
            detail TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS events_time ON events(stamp);
        """
    )
    cols = {row[1] for row in db.execute('PRAGMA table_info(sessions)').fetchall()}
    if 'planned_minutes' not in cols:
        db.execute('ALTER TABLE sessions ADD COLUMN planned_minutes INTEGER DEFAULT 0')
    if 'status' not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN status TEXT DEFAULT ''")
    worklog.migrate(db)
    goals.migrate(db)
    academics.migrate(db)
    db.commit()
    return db


def guard(op='status', minutes=None, socket_path='/run/focusdesk/control'):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(2)
        conn.connect(str(socket_path))
        unit = 'seconds' if op == 'resume' else 'minutes'
        conn.sendall(json.dumps({'op': op, unit: minutes}).encode() + b'\n')
        answer = json.load(conn.makefile('r'))
    if not isinstance(answer, dict):
        raise ValueError('Invalid blocking service response.')
    if 'error' in answer:
        raise ValueError(answer['error'])
    return answer


def due(slot, now, offset):
    if not slot.get('enabled', True):
        return False
    t = dt.time.fromisoformat(slot['time'])
    when = now + dt.timedelta(minutes=offset)
    return when.weekday() in slot['days'] and (t.hour, t.minute) == (when.hour, when.minute)


def slot_identifier(slot):
    if slot.get('block_id'):
        return f"day-{slot['block_id']}"
    if slot.get('goal_id'):
        return f"goal-{slot['goal_id']}-{slot['time']}"
    payload = json.dumps(
        {
            'days': sorted(slot.get('days', [])),
            'time': slot.get('time', ''),
            'profile': slot.get('profile', ''),
            'task': slot.get('task', ''),
        },
        sort_keys=True,
    )
    return hashlib.sha1(payload.encode()).hexdigest()[:10]


def matches(name, collection):
    return name.casefold() in {s.strip().casefold() for s in collection if s.strip()}


def is_focusdesk(app_id):
    return matches(app_id, ('focusdesk', 'desk.py', 'org.focusdesk', 'org.focusdesk.desktop'))


def domain_match(host, names):
    host = host.strip().lower()
    if not host:
        return False
    for raw in names:
        s = raw.strip().lower()
        if s and (host == s or host.endswith('.' + s)):
            return True
    return False


def system_domains(path=SYSTEM_DOMAINS):
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return []
    return [s.strip().lower() for s in lines if s.strip() and not s.lstrip().startswith('#')]


def friendly_app(app_id):
    if not app_id:
        return 'Unknown'
    if app_id in ('Idle', 'Paper / whiteboard'):
        return app_id
    lowered = app_id.lower()
    for key, label in APP_LABELS.items():
        if key.lower() == lowered:
            return label
    if '.' in app_id:
        tail = app_id.rsplit('.', 1)[-1]
        if tail:
            return tail
    return app_id


def format_duration(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f'{seconds}s'
    mins, secs = divmod(seconds, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f'{hours}h {mins:02d}m'
    if mins < 10 and secs:
        return f'{mins}m {secs:02d}s'
    return f'{mins}m'


def _day_bounds(day_date=None):
    target = day_date or dt.date.today()
    start_dt = dt.datetime.combine(target, dt.time.min)
    end_dt = start_dt + dt.timedelta(days=1)
    return int(start_dt.timestamp()), int(end_dt.timestamp())


def _timer_totals(db, lower, upper, only_completed=False):
    rows = db.execute("""SELECT start,finish,status,paused,resumed FROM sessions
                         LEFT JOIN timer_breaks ON session=start
                         WHERE start < ? AND (finish > ? OR start >= ?)""", (upper, lower, lower))
    elapsed = completed = stopped = count = 0
    for start, finish, status, paused, resumed in rows:
        done = status == 'completed' or (not status and (finish or 0) - start >= 60)
        if start >= lower:
            count += 1
            completed += int(done)
            stopped += int(status == 'stopped')
        if not only_completed or done:
            elapsed += sum(b - a for a, b in worklog.timer_intervals(db, start, finish, paused, resumed, lower, upper))
    return elapsed, completed, stopped, count


def completed_sessions_today(db):
    seconds, completed, _, _ = _timer_totals(db, _day_bounds()[0], int(time.time()) + 1, only_completed=True)
    return completed, seconds


def metrics(db, days=7, now_ts=None):
    now = int(now_ts if now_ts is not None else time.time())
    if days == 1:
        since = _day_bounds(dt.datetime.fromtimestamp(now).date())[0]
    else:
        since = now - days * 86400
    apps = db.execute(
        "SELECT app, sum(seconds) FROM activity WHERE stamp >= ? AND app != 'Idle' GROUP BY app ORDER BY 2 DESC LIMIT 10",
        (since,),
    ).fetchall()
    sites = db.execute(
        "SELECT domain, sum(seconds) FROM activity WHERE stamp >= ? AND domain != '' GROUP BY domain ORDER BY 2 DESC LIMIT 10",
        (since,),
    ).fetchall()
    active_seconds = (
        db.execute(
            "SELECT coalesce(sum(seconds), 0) FROM activity WHERE stamp >= ? AND app != 'Idle'",
            (since,),
        ).fetchone()[0]
        or 0
    )
    idle_seconds = (
        db.execute(
            "SELECT coalesce(sum(seconds), 0) FROM activity WHERE stamp >= ? AND app = 'Idle'",
            (since,),
        ).fetchone()[0]
        or 0
    )
    paper_seconds = (
        db.execute(
            "SELECT coalesce(sum(seconds), 0) FROM activity WHERE stamp >= ? AND app = 'Paper / whiteboard'",
            (since,),
        ).fetchone()[0]
        or 0
    )
    focus_seconds, completed, stopped, total = _timer_totals(db, since, now)
    drained = (
        db.execute('SELECT count(*) FROM sessions WHERE start >= ? AND fatigue = 3', (since,)).fetchone()[0] or 0
    )
    wins = db.execute(
        "SELECT strftime('%H', start, 'unixepoch', 'localtime'), count(*) FROM sessions WHERE start >= ? AND outcome IN ('Reached target','Done') GROUP BY 1 HAVING count(*) >= 2 ORDER BY 2 DESC LIMIT 1",
        (since,),
    ).fetchone()
    ev = event_counts(db, since)
    return {
        'days': days,
        'since': since,
        'focus_seconds': focus_seconds,
        'completed_sessions': completed,
        'stopped_sessions': stopped,
        'total_sessions': total,
        'active_seconds': active_seconds,
        'idle_seconds': idle_seconds,
        'paper_seconds': paper_seconds,
        'apps': apps,
        'sites': sites,
        'drained_count': drained,
        'best_hour': wins,
        'saves_count': ev['total_saves'],
        'redirects_count': ev['redirect'],
        'minimized_count': ev['minimize'],
        'parked_count': ev['park'],
    }


def stuck_summary(db, since):
    """Return blocked session count and top tasks where sessions stalled since `since`."""
    since_ts = 0 if since is None else since
    blocked_count = (
        db.execute(
            "SELECT count(*) FROM sessions WHERE start >= ? AND coalesce(outcome, '') IN ('Blocked', 'Stuck')",
            (since_ts,),
        ).fetchone()[0]
        or 0
    )
    rows = db.execute(
        """SELECT task, count(*) AS cnt
           FROM sessions
           WHERE start >= ?
             AND trim(coalesce(task, '')) != ''
             AND (
                 coalesce(outcome, '') IN ('Blocked', 'Stuck')
                 OR coalesce(status, '') = 'stopped'
                 OR fatigue = 3
             )
           GROUP BY task
           ORDER BY cnt DESC, max(start) DESC, task ASC
           LIMIT 3""",
        (since_ts,),
    ).fetchall()
    return {
        'blocked_count': blocked_count,
        'top_stuck_tasks': [(task, cnt) for task, cnt in rows],
    }


def record_event(db, kind, detail='', now_ts=None):
    db.execute('INSERT INTO events(stamp, kind, detail) VALUES(?,?,?)', (int(now_ts if now_ts is not None else time.time()), kind, detail))
    db.commit()


def event_counts(db, since_ts):
    rows = db.execute('SELECT kind, count(*) FROM events WHERE stamp >= ? GROUP BY kind', (since_ts,)).fetchall()
    counts = {'redirect': 0, 'minimize': 0, 'park': 0}
    for kind, cnt in rows:
        counts[kind] = cnt
    counts['total_saves'] = counts['redirect'] + counts['minimize'] + counts['park']
    return counts


def add_park_item(db, text, source='desktop', now_ts=None):
    cleaned = ' '.join((text or '').split())[:240]
    if not cleaned:
        return None
    ts = int(now_ts if now_ts is not None else time.time())
    cur = db.execute('INSERT INTO parking_lot(created, text, source, done) VALUES(?,?,?,0)', (ts, cleaned, source))
    record_event(db, 'park', source, now_ts=ts)
    return cur.lastrowid


def list_park_items(db, include_done=False, limit=30):
    q = 'SELECT id, created, text, source, done FROM parking_lot'
    if not include_done:
        q += ' WHERE done = 0'
    q += ' ORDER BY done ASC, id DESC LIMIT ?'
    rows = db.execute(q, (limit,)).fetchall()
    return [{'id': r[0], 'created': r[1], 'text': r[2], 'source': r[3], 'done': bool(r[4])} for r in rows]


def toggle_park_item(db, item_id):
    db.execute('UPDATE parking_lot SET done = CASE WHEN done = 0 THEN 1 ELSE 0 END WHERE id = ?', (item_id,))
    db.commit()


def delete_park_item(db, item_id):
    db.execute('DELETE FROM parking_lot WHERE id = ?', (item_id,))
    db.commit()


def add_subtask(db, task, title, now_ts=None, work_id=None):
    cleaned = ' '.join((title or '').split())[:160]
    if not cleaned:
        return None
    ts = int(now_ts if now_ts is not None else time.time())
    cur = db.execute('INSERT INTO subtasks(created, task, title, done, work_id) VALUES(?,?,?,0,?)', (ts, task or '', cleaned, work_id))
    db.commit()
    return cur.lastrowid


def list_subtasks(db, task='', only_open=False, work_id=None):
    if work_id is not None:
        clauses, params = ['work_id = ?'], [work_id]
    else:
        clauses, params = ['work_id IS NULL'], []
        if task:
            clauses.append('task = ?')
            params.append(task)
    if only_open:
        clauses.append('done = 0')
    where = ' WHERE ' + ' AND '.join(clauses)
    rows = db.execute(f'SELECT id, created, task, title, done FROM subtasks{where} ORDER BY done ASC, id ASC', params).fetchall()
    return [{'id': r[0], 'created': r[1], 'task': r[2], 'title': r[3], 'done': bool(r[4])} for r in rows]


def toggle_subtask(db, subtask_id):
    db.execute('UPDATE subtasks SET done = CASE WHEN done = 0 THEN 1 ELSE 0 END WHERE id = ?', (subtask_id,))
    db.commit()


def delete_subtask(db, subtask_id):
    db.execute('DELETE FROM subtasks WHERE id = ?', (subtask_id,))
    db.commit()


def clear_done_subtasks(db, task='', work_id=None):
    if task:
        db.execute('DELETE FROM subtasks WHERE task = ? AND done = 1 AND work_id IS ?', (task, work_id))
    else:
        db.execute('DELETE FROM subtasks WHERE done = 1 AND work_id IS ?', (work_id,))
    db.commit()


def seven_day_rhythm(db, today=None):
    ref = today or dt.date.today()
    out = []
    for offset in range(6, -1, -1):
        d = ref - dt.timedelta(days=offset)
        start, end = _day_bounds(d)
        sec, done_cnt, _, _ = _timer_totals(db, start, min(end, int(time.time())))
        out.append({'date': d, 'label': d.strftime('%a'), 'focus_seconds': sec, 'sessions': done_cnt})
    return out


def recent_sessions(db, limit=15):
    rows = db.execute(
        """SELECT start, finish, task, profile, outcome, note, fatigue, planned_minutes, status,
                  work_id, result, paused, resumed FROM sessions
                  LEFT JOIN timer_breaks ON session=start ORDER BY start DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    items = []
    now = int(time.time())
    for start, finish, task, profile, outcome, note, fatigue, planned_minutes, status, work_id, result, paused, resumed in rows:
        dur = sum(b - a for a, b in worklog.timer_intervals(db, start, finish, paused, resumed, start, now))
        inferred_status = status or ('completed' if dur >= 60 else 'stopped')
        items.append(
            {
                'start': start,
                'finish': finish or start,
                'duration_sec': dur,
                'task': task or '',
                'profile': profile or 'research',
                'outcome': outcome or '',
                'note': note or '',
                'fatigue': fatigue or 0,
                'planned_minutes': planned_minutes or 0,
                'status': inferred_status,
                'work_id': work_id,
                'result': result or '',
            }
        )
    return items


def latest_note_for_task(db, task, before_ts=None):
    if not task:
        return ''
    if before_ts is None:
        row = db.execute(
            "SELECT note FROM sessions WHERE task = ? AND note != '' ORDER BY start DESC LIMIT 1",
            (task,),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT note FROM sessions WHERE start < ? AND task = ? AND note != '' ORDER BY start DESC LIMIT 1",
            (before_ts, task),
        ).fetchone()
    return row[0] if row else ''


def task_suggestions(db, limit=8):
    rows = db.execute(
        "SELECT task, max(start) as latest FROM sessions WHERE task != '' GROUP BY task ORDER BY latest DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [r[0] for r in rows]


def timeline_blocks(db, day_date=None, grouped=True, min_blip_seconds=15):
    start, end = _day_bounds(day_date)
    rows = db.execute(
        'SELECT stamp, seconds, app, domain FROM activity WHERE stamp >= ? AND stamp < ? ORDER BY stamp',
        (start, end),
    ).fetchall()
    spans = []
    for stamp, sec, app, site in rows:
        if spans and spans[-1]['app'] == app and spans[-1]['domain'] == site and abs(spans[-1]['end'] - stamp) <= 2:
            spans[-1]['end'] = stamp + sec
            spans[-1]['seconds'] += sec
        else:
            spans.append({'start': stamp, 'end': stamp + sec, 'seconds': sec, 'app': app, 'domain': site})
    if not grouped or len(spans) < 3:
        return list(reversed(spans))
    # Collapse brief solitary switches (< min_blip_seconds) sandwiched by identical app+domain.
    smoothed = []
    i = 0
    while i < len(spans):
        cur = dict(spans[i])
        if (
            smoothed
            and i + 1 < len(spans)
            and cur['seconds'] < min_blip_seconds
            and cur['app'] != 'Idle'
            and smoothed[-1]['app'] == spans[i + 1]['app']
            and smoothed[-1]['domain'] == spans[i + 1]['domain']
            and abs(cur['start'] - smoothed[-1]['end']) <= 2
            and abs(spans[i + 1]['start'] - cur['end']) <= 2
        ):
            nxt = spans[i + 1]
            smoothed[-1]['end'] = nxt['end']
            smoothed[-1]['seconds'] += cur['seconds'] + nxt['seconds']
            i += 2
            continue
        if (
            smoothed
            and smoothed[-1]['app'] == cur['app']
            and smoothed[-1]['domain'] == cur['domain']
            and abs(cur['start'] - smoothed[-1]['end']) <= 2
        ):
            smoothed[-1]['end'] = cur['end']
            smoothed[-1]['seconds'] += cur['seconds']
        else:
            smoothed.append(cur)
        i += 1
    return list(reversed(smoothed))


def latest_idle_stretch(db, day_date=None):
    start, end = _day_bounds(day_date)
    rows = db.execute(
        'SELECT rowid, stamp, seconds, app FROM activity WHERE stamp >= ? AND stamp < ? ORDER BY stamp DESC',
        (start, end),
    ).fetchall()
    selected = []
    next_start = None
    stretch_end = None
    total_sec = 0
    for rowid, stamp, seconds, app in rows:
        if not selected and app != 'Idle':
            continue
        if app != 'Idle' or (next_start is not None and next_start - stamp - seconds > 2):
            break
        if stretch_end is None:
            stretch_end = stamp + seconds
        selected.append(rowid)
        next_start = stamp
        total_sec += seconds
    if not selected:
        return None
    return {
        'rowids': selected,
        'start': next_start,
        'end': stretch_end,
        'seconds': total_sec,
    }


def relabel_idle_stretch(db, rowids, label='Paper / whiteboard'):
    if not rowids:
        return 0
    db.executemany('UPDATE activity SET app = ? WHERE rowid = ?', [(label, rid) for rid in rowids])
    db.commit()
    return len(rowids)


def export_history(db, dest_path):
    sessions = recent_sessions(db, limit=10000)
    activity_rows = db.execute(
        'SELECT stamp, seconds, app, domain FROM activity ORDER BY stamp DESC LIMIT 50000'
    ).fetchall()
    payload = {
        'exported_at': dt.datetime.now().isoformat(timespec='seconds'),
        'sessions': sessions,
        'goals': goals.all_goals(db),
        'focus_pauses': worklog.rows(db, 'SELECT * FROM focus_pauses ORDER BY session, paused'),
        'timer_breaks': worklog.rows(db, 'SELECT * FROM timer_breaks ORDER BY session'),
        'work_items': worklog.list_work(db),
        'day_blocks': worklog.rows(db, 'SELECT * FROM day_blocks ORDER BY first_day,clock'),
        'day_skips': worklog.rows(db, 'SELECT * FROM day_skips ORDER BY day'),
        'study_days': worklog.rows(db, 'SELECT * FROM study_days ORDER BY planned'),
        'appointments': worklog.rows(db, 'SELECT * FROM appointments ORDER BY planned'),
        'events': worklog.rows(db, 'SELECT * FROM events ORDER BY stamp'),
        'steps': worklog.rows(db, 'SELECT * FROM subtasks ORDER BY id'),
        'saved_thoughts': worklog.rows(db, 'SELECT * FROM parking_lot ORDER BY id'),
        'courses': academics.all_courses(db),
        'class_slots': academics.list_slots(db, include_inactive=True),
        'class_overrides': worklog.rows(db, 'SELECT * FROM class_overrides ORDER BY day, start_time'),
        'attendance_log': worklog.rows(db, 'SELECT * FROM attendance_log ORDER BY day, start_time'),
        'course_topics': worklog.rows(db, 'SELECT * FROM course_topics ORDER BY course_id, position'),
        'assessments': worklog.rows(db, 'SELECT * FROM assessments ORDER BY course_id, due_day'),
        'activity': [
            {'stamp': s, 'seconds': sec, 'app': a, 'domain': d} for s, sec, a, d in activity_rows
        ],
    }
    write(dest_path, payload)
    return dest_path


def report(db, days=7):
    data = metrics(db, days=days)
    def fmt_rows(rows, is_app=False):
        if not rows:
            return 'No samples yet'
        return '\n'.join(f'{friendly_app(a) if is_app else a}   {format_duration(s)}' for a, s in rows[:8])

    sess = recent_sessions(db, limit=8)
    sess_lines = []
    for s in sess:
        if s['start'] < data['since']:
            continue
        when = dt.datetime.fromtimestamp(s['start']).strftime('%b %d %H:%M')
        parts = [when, format_duration(s['duration_sec']), s['task'] or 'Untitled']
        if s['outcome']:
            parts.append(s['outcome'])
        if s['note']:
            parts.append(s['note'])
        sess_lines.append(' · '.join(parts))

    text = 'Foreground activity\n' + fmt_rows(data['apps'], is_app=True)
    text += '\n\nSites within browser time\n' + fmt_rows(data['sites'])
    text += '\n\nRecent sessions\n' + ('\n'.join(sess_lines) or 'No sessions yet')
    if data['drained_count']:
        text += f"\nSessions marked drained: {data['drained_count']}. Consider a longer break if this keeps recurring."
    if days >= 7 and data['sites']:
        text += f"\n\nReview\nDoes time on {data['sites'][0][0]} support your current goal?"
    if data['best_hour']:
        hour, count = data['best_hour']
        text += f'\nYou marked {count} targets reached in sessions starting around {hour}:00. Try protecting that hour again.'
    return text


def timeline(db):
    blocks = timeline_blocks(db, grouped=False)
    if not blocks:
        return 'Your timeline will appear as you use the laptop.'
    def clock(ts):
        return dt.datetime.fromtimestamp(ts).strftime('%H:%M')
    lines = []
    for b in blocks:
        label = friendly_app(b['app']) + (' · ' + b['domain'] if b['domain'] else '')
        lines.append(f"{clock(b['start'])}–{clock(b['end'])}   {label}")
    return '\n'.join(lines)
