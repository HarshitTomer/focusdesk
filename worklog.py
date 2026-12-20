"""Local work items. Timers and schedule decisions never imply an outcome."""
from contextlib import nullcontext
import datetime as dt
import re
import sqlite3
import statistics
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import study


PENDING_DECISIONS = ('planned', 'snoozed', 'missed', 'offered', 'held')
PENDING_SQL = '(' + ','.join('?' for _ in PENDING_DECISIONS) + ')'
OUTCOMES = ('Done', 'Progress', 'Blocked', "Didn't start")
TASK_KINDS = ('', 'study', 'assignment', 'lab', 'reading', 'exam_prep', 'admin')
CANDIDATE_KINDS = ('work', 'assessment', 'goal')


def timer_intervals(db, start, finish, paused, resumed, lower, upper):
    """Clip work to a reporting window, excluding every pause and pre-extension break."""
    gaps = db.execute('SELECT paused, resumed FROM focus_pauses WHERE session=?', (start,)).fetchall()
    yield from _active_intervals(start, finish, paused, resumed, lower, upper, gaps)


def _active_intervals(start, finish, paused, resumed, lower, upper, gaps):
    if paused is not None:
        gaps.append((paused, resumed))
    cursor, end = max(start, lower), min(finish or upper, upper)
    for begin, resume in sorted(gaps):
        if cursor < min(begin, end):
            yield cursor, min(begin, end)
        cursor = max(cursor, resume if resume is not None else end)
    if cursor < end:
        yield cursor, end


def migrate(db):
    in_transaction = db.in_transaction
    for statement in (
        """CREATE TABLE IF NOT EXISTS routine_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL, status TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS planner_clients (
            origin TEXT PRIMARY KEY, key_hash TEXT NOT NULL, allow_purge INTEGER NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS planner_receipts (
            origin TEXT NOT NULL, request_id TEXT NOT NULL, digest TEXT NOT NULL,
            receipt TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(origin, request_id)
        )""",
        """CREATE TABLE IF NOT EXISTS day_blocks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, first_day TEXT NOT NULL, until_day TEXT,
            weekdays TEXT NOT NULL, clock TEXT NOT NULL, minutes INTEGER NOT NULL,
            title TEXT NOT NULL, kind TEXT NOT NULL, profile TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS day_skips (
            block_id INTEGER NOT NULL, day TEXT NOT NULL, PRIMARY KEY(block_id,day)
        )""",
        """CREATE TABLE IF NOT EXISTS focus_draft (
            id INTEGER PRIMARY KEY, saved INTEGER NOT NULL, work_id INTEGER,
            title TEXT NOT NULL, action TEXT NOT NULL, minutes INTEGER NOT NULL, profile TEXT NOT NULL,
            goal_id INTEGER, original_title TEXT, original_action TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS focus_pauses (
            session INTEGER NOT NULL, paused INTEGER NOT NULL, resumed INTEGER,
            PRIMARY KEY (session, paused)
        )""",
        """CREATE TABLE IF NOT EXISTS work_items (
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
        )""",
        """CREATE TABLE IF NOT EXISTS appointments (
            key TEXT PRIMARY KEY,
            work_id INTEGER NOT NULL,
            planned INTEGER NOT NULL,
            due INTEGER NOT NULL,
            automatic INTEGER NOT NULL,
            decision TEXT NOT NULL DEFAULT 'planned'
        )""",
        """CREATE TABLE IF NOT EXISTS next_up_pin (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            kind TEXT NOT NULL,
            item_id INTEGER NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS next_up_order (
            position INTEGER PRIMARY KEY,
            kind TEXT NOT NULL,
            item_id INTEGER NOT NULL,
            UNIQUE (kind, item_id)
        )""",
        'CREATE INDEX IF NOT EXISTS appointment_due ON appointments(decision, due)',
        'CREATE INDEX IF NOT EXISTS appointment_work ON appointments(work_id)',
    ):
        db.execute(statement)
    # Upgrade the previous single-slot draft without changing its identity.
    draft_schema = db.execute("SELECT sql FROM sqlite_master WHERE name='focus_draft'").fetchone()[0]
    if 'CHECK(id=1)' in draft_schema:
        db.execute('SAVEPOINT focus_draft_upgrade')
        try:
            db.execute('ALTER TABLE focus_draft RENAME TO old_focus_draft')
            db.execute(draft_schema.replace('CHECK(id=1)', ''))
            db.execute('INSERT INTO focus_draft SELECT * FROM old_focus_draft')
            db.execute('DROP TABLE old_focus_draft')
        except Exception:
            db.execute('ROLLBACK TO SAVEPOINT focus_draft_upgrade')
            db.execute('RELEASE SAVEPOINT focus_draft_upgrade')
            raise
        db.execute('RELEASE SAVEPOINT focus_draft_upgrade')
    study.migrate(db)
    for table, column, spec in (
        ('planner_clients', 'day_access', 'INTEGER NOT NULL DEFAULT 0'),
        ('planner_clients', 'goal_access', 'INTEGER NOT NULL DEFAULT 0'),
        ('planner_clients', 'academic_access', 'INTEGER NOT NULL DEFAULT 0'),
        ('planner_clients', 'routine_access', 'INTEGER NOT NULL DEFAULT 0'),
        ('planner_clients', 'daily_access', 'INTEGER NOT NULL DEFAULT 0'),
        ('planner_clients', 'schedule_access', 'INTEGER NOT NULL DEFAULT 0'),
        ('day_blocks', 'planner_owned', 'INTEGER NOT NULL DEFAULT 0'),
        ('day_blocks', 'goal_id', 'INTEGER'),
        ('appointments', 'minutes', 'INTEGER'),
        ('sessions', 'work_id', 'INTEGER'),
        ('sessions', 'result', "TEXT DEFAULT ''"),
        ('subtasks', 'work_id', 'INTEGER'),
        ('work_items', 'trashed_at', 'INTEGER'),
        ('work_items', 'archived', 'INTEGER NOT NULL DEFAULT 0'),
        ('work_items', 'goal_id', 'INTEGER'),
        ('work_items', 'manual_minutes', 'INTEGER NOT NULL DEFAULT 0'),
        ('work_items', 'manual_day', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'done_on', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'course_id', 'INTEGER'),
        ('work_items', 'kind', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'due_at', 'INTEGER'),
        ('work_items', 'estimate_minutes', 'INTEGER NOT NULL DEFAULT 0'),
        ('work_items', 'waiting_on', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'workspace_extra', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'open_on_start', 'INTEGER NOT NULL DEFAULT 0'),
    ):
        if column not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {spec}')
    db.execute('CREATE INDEX IF NOT EXISTS session_work ON sessions(work_id)')
    db.execute('CREATE INDEX IF NOT EXISTS work_course ON work_items(course_id)')
    db.execute("""UPDATE work_items SET done_on=date(updated,'unixepoch','localtime')
                  WHERE outcome='Done' AND done_on=''""")
    if not in_transaction:
        db.commit()


def rows(db, query, params=()):
    cursor = db.execute(query, params)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def get(db, work_id):
    found = rows(db, 'SELECT * FROM work_items WHERE id=?', (work_id,))
    return found[0] if found else None


def _has_table(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _normalize_workspace_extra(extra):
    if not isinstance(extra, str):
        raise ValueError('Extra workspace paths or links must be text.')
    lines = [line.strip() for line in extra.splitlines() if line.strip()]
    if len(lines) > 2:
        raise ValueError('Add at most two extra workspace paths or links.')
    for line in lines:
        resource_uri(line)
    return '\n'.join(lines)


def _validate_workspace(resource, workspace_extra, open_on_start, *, validate_primary=True):
    if not isinstance(resource, str):
        raise ValueError('Primary folder or link must be text.')
    if type(open_on_start) is not bool:
        raise ValueError('Open workspace setting must be a boolean.')
    primary = resource.strip()
    if '\n' in primary or '\r' in primary:
        raise ValueError('Primary folder or link must be a single line.')
    extra = _normalize_workspace_extra(workspace_extra)
    if (extra or open_on_start) and not primary:
        raise ValueError('Add a primary folder or link before configuring workspace launch or extras.')
    if primary and (validate_primary or extra or open_on_start):
        resource_uri(primary)
    return primary, extra, int(open_on_start)


def workspace_resources(item):
    """Return deduplicated raw workspace paths or links, primary first, independent of open_on_start."""
    if not item:
        return []
    primary = (item.get('resource') or '').strip()
    extras = (item.get('workspace_extra') or '').splitlines()[:2]
    return list(dict.fromkeys(raw.strip() for raw in [primary, *extras] if raw.strip()))


def create(db, task, profile, source='manual', action='', resource='', now=None, goal_id=None,
           course_id=None, kind='', due_at=None, estimate_minutes=0, waiting_on='',
           workspace_extra='', open_on_start=False, *, parked_id=None, commit=True):
    stamp = int(time.time() if now is None else now)
    if not task.strip() or profile not in ('closed', 'research'):
        raise ValueError('Choose a task and profile.')
    if kind not in TASK_KINDS:
        raise ValueError('Choose a valid task type.')
    if type(estimate_minutes) is not int or not 0 <= estimate_minutes <= 1440:
        raise ValueError('Estimated minutes must be between 0 and 1440.')
    if due_at is not None and type(due_at) is not int:
        raise ValueError('Invalid due timestamp.')
    if parked_id is not None and (
        type(parked_id) is not int or not -(1 << 63) <= parked_id < (1 << 63)
    ):
        raise ValueError('Invalid saved thought.')
    # Schedules and course resources may refer to a disconnected drive.
    # Only require an existing primary at creation for an explicit workspace.
    primary, extra, open_flag = _validate_workspace(
        resource, workspace_extra, open_on_start, validate_primary=False
    )
    if course_id is not None:
        row = db.execute('SELECT goal_id FROM courses WHERE id=?', (course_id,)).fetchone()
        if not row:
            raise ValueError('Choose an existing course.')
        if goal_id is None and row[0] is not None:
            goal_id = row[0]
    with db if commit else nullcontext():
        if parked_id is not None:
            if not _has_table(db, 'parking_lot') or db.execute(
                'UPDATE parking_lot SET done = 1 WHERE id = ? AND done = 0',
                (parked_id,),
            ).rowcount != 1:
                raise ValueError('Choose an open saved thought.')
        return db.execute(
            """INSERT INTO work_items
               (task, profile, created, updated, source, action, resource, goal_id, course_id,
                kind, due_at, estimate_minutes, waiting_on, workspace_extra, open_on_start)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (task.strip(), profile, stamp, stamp, source, action.strip(), primary,
             goal_id, course_id, kind, due_at, estimate_minutes, (waiting_on or '').strip(),
             extra, open_flag),
        ).lastrowid


def update(db, work_id, *, commit=True, **values):
    """Only write explicitly supplied fields. Empty outcome means unreported."""
    if values.keys() - {'archived', 'action', 'profile', 'resource', 'outcome', 'result', 'first_work',
                        'goal_id', 'manual_day', 'manual_minutes', 'course_id', 'kind',
                        'due_at', 'estimate_minutes', 'task', 'waiting_on',
                        'workspace_extra', 'open_on_start'}:
        raise ValueError('Unknown work field')
    if 'archived' in values and type(values['archived']) is not bool:
        raise ValueError('Choose Archive or Restore.')
    if 'waiting_on' in values:
        values['waiting_on'] = (values['waiting_on'] or '').strip()
    if values.get('archived') is False:
        values['trashed_at'] = None
    if 'task' in values:
        values['task'] = (values['task'] or '').strip()
        if not values['task']:
            raise ValueError('Enter an intended result.')
    if 'kind' in values and values['kind'] not in TASK_KINDS:
        raise ValueError('Choose a valid task type.')
    if 'estimate_minutes' in values and (
        type(values['estimate_minutes']) is not int or not 0 <= values['estimate_minutes'] <= 1440
    ):
        raise ValueError('Estimated minutes must be between 0 and 1440.')
    if 'due_at' in values and values['due_at'] is not None and type(values['due_at']) is not int:
        raise ValueError('Invalid due timestamp.')
    if 'outcome' in values and values['outcome'] not in ('', *OUTCOMES):
        raise ValueError('Unknown outcome')
    item = None
    if {'resource', 'workspace_extra', 'open_on_start'} & values.keys():
        item = get(db, work_id)
        if not item:
            raise ValueError('Work item no longer exists.')
        raw_resource = values['resource'] if 'resource' in values else item['resource']
        raw_extra = values['workspace_extra'] if 'workspace_extra' in values else item['workspace_extra']
        raw_open = values['open_on_start'] if 'open_on_start' in values else bool(item['open_on_start'])
        primary_changed = 'resource' in values and isinstance(raw_resource, str) and raw_resource.strip() != item['resource']
        primary, extra, open_flag = _validate_workspace(
            raw_resource, raw_extra, raw_open, validate_primary=primary_changed
        )
        if 'resource' in values:
            values['resource'] = primary
        if 'workspace_extra' in values:
            values['workspace_extra'] = extra
        if 'open_on_start' in values:
            values['open_on_start'] = open_flag
    if values.get('goal_id') is not None and not db.execute(
            'SELECT 1 FROM goals WHERE id=?', (values['goal_id'],)).fetchone():
        raise ValueError('Choose an existing goal.')
    if values.get('course_id') is not None:
        crow = db.execute('SELECT goal_id FROM courses WHERE id=?', (values['course_id'],)).fetchone()
        if not crow:
            raise ValueError('Choose an existing course.')
        if 'goal_id' not in values and crow[0] is not None:
            item = item or get(db, work_id)
            if item and item['goal_id'] is None:
                values['goal_id'] = crow[0]
    if {'outcome', 'manual_day', 'manual_minutes'} & values.keys():
        item = item or get(db, work_id)
        if not item:
            raise ValueError('Work item no longer exists.')
        if 'manual_day' in values or 'manual_minutes' in values:
            validate_log(values.get('manual_day', item['manual_day']),
                         values.get('manual_minutes', item['manual_minutes']))
        outcome = values.get('outcome', item['outcome'])
        if outcome == 'Done':
            values['waiting_on'] = ''
            values['done_on'] = (values.get('manual_day', item['manual_day']) or
                                 item['done_on'] or dt.date.today().isoformat())
        else:
            values['done_on'] = ''
    values['updated'] = int(time.time())
    fields = ', '.join(f'{key}=?' for key in values)
    with db if commit else nullcontext():
        db.execute(f'UPDATE work_items SET {fields} WHERE id=?', (*values.values(), work_id))
        if 'task' in values:
            db.execute('UPDATE subtasks SET task=? WHERE work_id=?', (values['task'], work_id))
        if values.get('archived') or values.get('outcome') == 'Done' or values.get('waiting_on'):
            decision = 'closed' if values.get('outcome') == 'Done' else 'deferred'
            if values.get('archived'):
                decision = 'cancelled'
            db.execute(f"""UPDATE appointments SET decision=? WHERE work_id=?
                          AND decision IN {PENDING_SQL}""", (decision, work_id, *PENDING_DECISIONS))


def trash_task(db, wid, *, commit=True):
    """Archive for all existing queries and keep the original history and links."""
    with db if commit else nullcontext():
        update(db, wid, archived=True, commit=False)
        db.execute('UPDATE work_items SET trashed_at=? WHERE id=?', (int(time.time()), wid))


def purge_task(db, wid, *, commit=True):
    """Remove a trashed task. Keep independent session history and assessments."""
    with db if commit else nullcontext():
        item = get(db, wid)
        if not item or not item['trashed_at'] or not item['archived'] or item['source'] == 'study':
            raise ValueError('Only a task in Trash can be permanently deleted.')
        for table in ('appointments', 'subtasks', 'focus_draft'):
            db.execute(f'DELETE FROM {table} WHERE work_id=?', (wid,))
        for table in ('next_up_pin', 'next_up_order'):
            db.execute(f"DELETE FROM {table} WHERE kind='work' AND item_id=?", (wid,))
        for table in ('sessions', 'assessments'):
            db.execute(f'UPDATE {table} SET work_id=NULL WHERE work_id=?', (wid,))
        db.execute('DELETE FROM work_items WHERE id=?', (wid,))


def validate_log(day, minutes):
    try:
        date = dt.date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError('Enter the date as YYYY-MM-DD.') from exc
    if date > dt.date.today() or day != date.isoformat():
        raise ValueError('Choose today or a past date in YYYY-MM-DD format.')
    if type(minutes) is not int or not 0 <= minutes <= 1440:
        raise ValueError('Enter up to 1440 minutes.')


def dismissed_occurrence(item):
    return (item['source'] in ('schedule', 'goal reminder')
            and not item['timers'] and not item['outcome']
            and item['decision'] in ('skipped', 'cancelled', 'cleared', 'replaced'))


def list_work(db, since=0, today=None, goal_id=None, course_id=None):
    now = int(time.time())
    has_courses = _has_table(db, 'courses')
    course_cols = ', c.code AS course_code, c.name AS course_name' if has_courses else ", '' AS course_code, '' AS course_name"
    course_join = 'LEFT JOIN courses c ON c.id=w.course_id' if has_courses else ''
    items = rows(db, f"""
        SELECT w.*, count(s.start) AS timers, g.name AS goal_name,
            a.key AS appointment, a.planned, a.due AS reminder_due, a.automatic, a.decision, a.minutes AS reminder_minutes,
            d.day AS study_date, d.routine AS routine, d.planned AS study_start, d.deadline
            {course_cols}
        FROM work_items w LEFT JOIN sessions s ON s.work_id=w.id
        LEFT JOIN goals g ON g.id=w.goal_id
        {course_join}
        LEFT JOIN study_days d ON d.work_id=w.id
        LEFT JOIN appointments a ON a.key=(
            SELECT key FROM appointments WHERE work_id=w.id ORDER BY rowid DESC LIMIT 1)
        WHERE (? IS NULL OR w.goal_id=?) AND (? IS NULL OR w.course_id=?)
          AND (d.day IS NULL OR ? IS NULL OR d.day<=?)
          AND (d.day=?
               OR (? IS NOT NULL AND w.source='course' AND w.due_at IS NOT NULL
                   AND date(w.due_at,'unixepoch','localtime')=?)
               OR ((w.source!='course' OR ? IS NULL OR w.done_on=? OR w.manual_day=?)
                   AND (CASE WHEN w.manual_day!='' THEN w.manual_day>=date(?,'unixepoch','localtime')
                             ELSE w.updated>=? END))
               OR s.start>=?
               OR (a.decision IN {PENDING_SQL} AND date(a.due,'unixepoch','localtime')=?)
               OR EXISTS (SELECT 1 FROM appointments a WHERE a.work_id=w.id AND a.planned>=?
                          AND a.planned<=?))
        GROUP BY w.id ORDER BY coalesce(nullif(w.manual_day,''),date(w.updated,'unixepoch','localtime')) DESC,
                               w.updated DESC, w.id DESC
    """, (goal_id, goal_id, course_id, course_id, today, today, today,
          today, today, today, today, today, since, since, since, *PENDING_DECISIONS, today, since, now))
    totals = timer_totals(db, (item['id'] for item in items if item['timers']), now)
    for item in items:
        item['timer_seconds'] = totals.get(item['id'], 0)
    return items


def timer_totals(db, work_ids, now):
    totals = dict.fromkeys(work_ids, 0)
    ids = list(totals)
    for offset in range(0, len(ids), 500):
        group = ids[offset:offset + 500]
        places = ','.join('?' for _ in group)
        # Load all the pauses for this batch, including open pauses. Reading
        # them per session makes even a text search scale with timer history.
        gaps = {}
        for session, begin, end in db.execute(f'''SELECT p.session,p.paused,p.resumed
                FROM focus_pauses p JOIN sessions s ON s.start=p.session
                WHERE s.work_id IN ({places})''', group):
            gaps.setdefault(session, []).append((begin, end))
        timers = db.execute(f"""SELECT work_id,start,finish,paused,resumed FROM sessions
                                LEFT JOIN timer_breaks ON session=start
                                WHERE work_id IN ({places}) AND coalesce(outcome,'')!=?""",
                            (*group, "Didn't start"))
        for wid, start, finish, paused, resumed in timers:
            intervals = _active_intervals(start, finish, paused, resumed, start, now, gaps.get(start, []))
            totals[wid] += sum(b - a for a, b in intervals)
    return totals


def logged_seconds(item, timer_seconds=None):
    """Whole-task effort. Timer totals already exclude pauses and non-starts."""
    if timer_seconds is None:
        timer_seconds = item['timer_seconds']
    manual = 0 if item.get('outcome') == "Didn't start" else item.get('manual_minutes', 0)
    return timer_seconds + (manual or 0) * 60


def summary(db, since):
    planned = rows(db, """
        SELECT w.id, w.outcome, w.first_work, min(a.planned) AS planned
        FROM work_items w JOIN appointments a ON a.work_id=w.id
        WHERE a.planned BETWEEN ? AND ? AND a.decision NOT IN ('replaced','cancelled','cleared')
        GROUP BY w.id
    """, (since, int(time.time())))
    if not planned:
        return 'No scheduled results due in this period. Set a reminder to track starts and outcomes.'
    done = sum(w['outcome'] == 'Done' for w in planned)
    missed = sum(w['outcome'] == "Didn't start" for w in planned)
    unknown = sum(not w['outcome'] for w in planned)
    delays = [max(0, w['first_work'] - w['planned']) for w in planned
              if w['first_work'] and w['outcome'] != "Didn't start"]
    text = f'{done} of {len(planned)} scheduled results done   ·   {missed} did not start   ·   {unknown} unreported'
    if delays:
        text += f'\nMedian start delay {statistics.median(delays) / 60:.0f} min across {len(delays)} confirmed starts'
    return text


def book(db, work_id, planned, automatic, key=None, *, minutes=None, commit=True):
    if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 360):
        raise ValueError('Choose a focus time from 1 to 360 minutes.')
    key = key or uuid.uuid4().hex
    with db if commit else nullcontext():
        db.execute(f"""UPDATE appointments SET decision='replaced' WHERE work_id=?
                      AND decision IN {PENDING_SQL}""", (work_id, *PENDING_DECISIONS))
        db.execute('INSERT INTO appointments(key, work_id, planned, due, automatic, minutes) VALUES (?,?,?,?,?,?)',
                   (key, work_id, planned, planned, int(automatic), minutes))
    return key


def clear_reminder(db, work_id):
    with db:
        db.execute(f"UPDATE appointments SET decision='cleared' WHERE work_id=? AND decision IN {PENDING_SQL}",
                   (work_id, *PENDING_DECISIONS))


def appointment(db, key):
    found = rows(db, 'SELECT * FROM appointments WHERE key=?', (key,))
    return found[0] if found else None


def decide(db, key, decision, due=None, *, commit=True):
    def _run():
        db.execute('UPDATE appointments SET decision=?, due=coalesce(?,due) WHERE key=?',
                   (decision, due, key))
        db.execute('INSERT OR IGNORE INTO slots VALUES(?)', (key,))
    if commit:
        with db:
            _run()
    else:
        _run()


def decide_if(db, key, decision, *, expected_decision, expected_due=None, due=None, commit=True):
    """Conditionally update an appointment only if decision (and optional due) still matches."""
    def _run():
        if expected_due is None:
            cur = db.execute(
                'UPDATE appointments SET decision=?, due=coalesce(?,due) WHERE key=? AND decision=?',
                (decision, due, key, expected_decision),
            )
        else:
            cur = db.execute(
                'UPDATE appointments SET decision=?, due=coalesce(?,due) WHERE key=? AND decision=? AND due=?',
                (decision, due, key, expected_decision, expected_due),
            )
        if cur.rowcount == 1:
            db.execute('INSERT OR IGNORE INTO slots VALUES(?)', (key,))
            return True
        return False
    if commit:
        with db:
            return _run()
    return _run()


def next_time(text, now=None, *, day=None):
    now = now or dt.datetime.now()
    try:
        clock = dt.datetime.strptime(text.strip(), '%H:%M').time()
    except ValueError as exc:
        raise ValueError('Enter a reminder time as HH:MM.') from exc
    when = dt.datetime.combine(day or now.date(), clock)
    if when <= now:
        if day:
            raise ValueError('Choose a time that is still ahead.')
        when += dt.timedelta(days=1)
    return int(when.timestamp())


def resource_uri(value):
    """Only handle explicit web links or existing local documents and directories."""
    value = value.strip()
    if value.startswith(('https://', 'http://')):
        url = urlsplit(value)
        if url.hostname and url.username is None and not any(c.isspace() or ord(c) < 32 for c in value):
            return value
    elif value:
        try:
            path = Path(value).expanduser()
        except RuntimeError as exc:
            raise ValueError('Choose an existing local path.') from exc
        if path.is_absolute() and (path.is_file() or path.is_dir()):
            path = path.resolve()
            if path.is_file() and (path.stat().st_mode & 0o111 or path.suffix.lower() == '.desktop'):
                raise ValueError('Choose a document or folder instead of an executable.')
            return path.as_uri()
    raise ValueError('Choose an existing absolute path or an http(s) link.')


def smaller_step(task):
    title = task.lower()
    if re.search(r'\b(cp|codeforces|leetcode|atcoder|dsa|algo\w*|code|coding|debug\w*|implement\w*|script|build|fix)\b', title):
        return 'Open the editor and write the first small function or test'
    if any(word in title for word in ('paper', 'read', 'article', 'notes', 'slides', 'chapter', 'lecture')):
        return 'Read the first section and note one key takeaway'
    if any(word in title for word in ('solve', 'proof', 'problem', 'assignment', 'quiz', 'exam', 'hw', 'tutorial')):
        return 'Write down the given facts for one problem'
    if any(word in title for word in ('plot', 'experiment', 'run ', 'train', 'eval', 'model')):
        return 'Open the latest run and check one output'
    return 'Spend 5 minutes on the smallest first piece'


ERASE_TABLES = (
    'routine_proposals', 'planner_clients', 'planner_receipts', 'day_skips', 'day_blocks',
    'focus_draft', 'study_days', 'timer_breaks', 'focus_pauses', 'sessions', 'activity',
    'events', 'appointments', 'work_items', 'goals', 'subtasks', 'parking_lot',
    'next_up_pin', 'next_up_order',
)
ERASE_OPTIONAL_TABLES = ('attendance_log', 'class_overrides', 'assessments')
ERASE_RESET_COLUMNS = (
    ('courses', 'goal_id=NULL'),
    ('course_topics', "status='not_started', notes=''"),
)


class EraseChanged(Exception):
    """Raised when the database changed after preview and before erase committed."""

    def __init__(self, snapshot):
        super().__init__('Database changed before reset.')
        self.snapshot = snapshot


class EraseCompactError(Exception):
    """Raised when local work data deletion committed, but post-commit VACUUM failed."""


def erase_counts(db):
    """Return read-only preview counts for local work data reset (no keys exposed)."""
    return {
        'open_tasks': db.execute(
            "SELECT count(*) FROM work_items WHERE archived=0 AND outcome != 'Done'"
        ).fetchone()[0],
        'all_tasks': db.execute('SELECT count(*) FROM work_items').fetchone()[0],
        'sessions': db.execute('SELECT count(*) FROM sessions').fetchone()[0],
        'goals': db.execute('SELECT count(*) FROM goals').fetchone()[0],
        'assessments': (
            db.execute('SELECT count(*) FROM assessments').fetchone()[0]
            if _has_table(db, 'assessments') else 0
        ),
        'day_blocks': db.execute('SELECT count(*) FROM day_blocks').fetchone()[0],
        'planner_clients': db.execute('SELECT count(*) FROM planner_clients').fetchone()[0],
    }


def erase_snapshot(db):
    """Return (total_changes, data_version, counts) without modifying the database."""
    data_version = db.execute('PRAGMA data_version').fetchone()[0]
    return (db.total_changes, data_version, erase_counts(db))


def erase(db, *, expected_snapshot=None, validate=None):
    """Atomically erase local work data and revoke planner pairings.

    When expected_snapshot or validate is provided, both are rechecked under
    an immediate SQLite write lock before any rows are modified. Post-commit
    VACUUM failures raise EraseCompactError so callers know deletion committed.
    """
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    try:
        if expected_snapshot is not None:
            current = erase_snapshot(db)
            if current != expected_snapshot:
                raise EraseChanged(current)
        if validate is not None:
            validate()
        for table in ERASE_TABLES:
            db.execute(f'DELETE FROM {table}')
        for table in ERASE_OPTIONAL_TABLES:
            if _has_table(db, table):
                db.execute(f'DELETE FROM {table}')
        for table, assignments in ERASE_RESET_COLUMNS:
            if _has_table(db, table):
                db.execute(f'UPDATE {table} SET {assignments}')
        db.commit()
    except BaseException:
        if db.in_transaction:
            db.rollback()
        raise
    try:
        db.execute('VACUUM')
    except sqlite3.Error as exc:
        raise EraseCompactError(str(exc)) from exc


def pending_for(db, work_id):
    found = rows(db, f"""SELECT * FROM appointments WHERE work_id=?
        AND decision IN {PENDING_SQL} ORDER BY rowid DESC LIMIT 1""", (work_id, *PENDING_DECISIONS))
    return found[0] if found else None


def list_waiting(db):
    """Return open work items currently blocked waiting on someone or something."""
    return rows(
        db,
        "SELECT * FROM work_items WHERE archived=0 AND trim(waiting_on) != '' AND outcome != 'Done' ORDER BY updated DESC, id DESC",
    )


def due_commitment(db, now=None):
    """Return the earliest due eligible work item with a pending reminder due by now."""
    now_ts = int(time.time() if now is None else (now.timestamp() if isinstance(now, dt.datetime) else now))
    has_courses = _has_table(db, 'courses')
    course_join = 'LEFT JOIN courses c ON c.id=w.course_id' if has_courses else ''
    course_filter = 'AND (w.course_id IS NULL OR c.archived=0)' if has_courses else ''
    has_study = _has_table(db, 'study_days')
    study_join = 'LEFT JOIN study_days d ON d.work_id=w.id' if has_study else ''
    study_filter = ("AND (d.work_id IS NULL OR (d.routine!='Usual routine'"
                    " AND (d.routine!='Focusdesk' OR d.day<=date(?,'unixepoch','localtime'))))") if has_study else ''
    params = (*PENDING_DECISIONS, now_ts) + ((now_ts,) if has_study else ())
    found = rows(db, f"""
        SELECT w.* FROM work_items w
        JOIN appointments a ON a.key=(
            SELECT key FROM appointments WHERE work_id=w.id ORDER BY rowid DESC LIMIT 1)
        {course_join}
        {study_join}
        WHERE w.archived=0 AND w.outcome != 'Done' AND trim(w.waiting_on) = ''
          AND a.decision IN {PENDING_SQL} AND a.due <= ?
          {course_filter}
          {study_filter}
        ORDER BY a.due ASC, w.id ASC LIMIT 1
    """, params)
    return found[0] if found else None


def resume_candidate(db):
    """Only suggest explicitly prepared or unfinished work. Don't guess by title."""
    found = rows(db, """SELECT * FROM work_items
        WHERE archived=0 AND outcome != 'Done' AND trim(waiting_on) = '' AND source NOT IN ('manual log', 'study')
        AND (source != 'course' OR outcome IN ('Progress', 'Blocked'))
        AND (action != '' OR source = 'plan' OR outcome IN ('Progress', 'Blocked'))
        AND NOT EXISTS (SELECT 1 FROM appointments WHERE work_id=work_items.id
            AND decision IN ('planned', 'snoozed', 'skipped', 'cancelled', 'missed'))
        ORDER BY updated DESC, id DESC LIMIT 1""")
    return found[0]['id'] if found else None


def _due_badge(due_at, now_ts, today):
    due_dt = dt.datetime.fromtimestamp(due_at)
    diff = due_at - now_ts
    if diff < 0:
        late = -diff
        if late < 3600:
            return f'Overdue {max(1, late // 60)}m'
        if late < 86400:
            return f'Overdue {late // 3600}h'
        return f'Overdue {late // 86400}d'
    if due_dt.date() == today:
        return f"Due today {due_dt.strftime('%H:%M')}"
    if due_dt.date() == today + dt.timedelta(days=1):
        clock = due_dt.strftime('%H:%M')
        return 'Due tomorrow' if clock == '23:59' else f'Due tomorrow {clock}'
    return f"Due {due_dt.strftime('%a %d %b')}"


def _goal_remaining_text(goal):
    diff = max(0, goal['required'] - goal['progress'])
    when = 'today' if goal['period'] == 'daily' else 'this week'
    if goal['unit'] == 'minutes':
        mins = max(1, (diff + 59) // 60)
        if mins < 60:
            amount = f'{mins} min'
        elif mins % 60 == 0:
            amount = f'{mins // 60}h'
        else:
            amount = f'{mins // 60}h {mins % 60}m'
    else:
        amount = f"{diff} result{'s' if diff != 1 else ''}"
    return f'{amount} left {when}'


def candidate_key(item):
    """Stable identity for Next Up and study plan actions across refreshes."""
    kind = item['kind']
    return kind, item[kind + '_id']


def _normalize_order_keys(keys):
    if keys is None or isinstance(keys, (str, bytes, dict, set, frozenset)):
        raise ValueError('Next Up order must be an ordered iterable of candidate keys.')
    ordered = []
    seen = set()
    for key in keys:
        if not isinstance(key, (tuple, list)) or len(key) != 2:
            raise ValueError('Each Next Up key must be a (kind, id) tuple.')
        kind, item_id = key
        if kind not in CANDIDATE_KINDS or type(item_id) is not int or not -(1 << 63) <= item_id < (1 << 63):
            raise ValueError('Each Next Up key must use a valid candidate kind and integer id.')
        normalized = (kind, item_id)
        if normalized not in seen:
            seen.add(normalized)
            ordered.append(normalized)
    return ordered


def _next_up_order(db):
    if _has_table(db, 'next_up_order'):
        order = db.execute('SELECT kind, item_id FROM next_up_order ORDER BY position ASC').fetchall()
        if order:
            return [(row[0], row[1]) for row in order]
    if _has_table(db, 'next_up_pin'):
        pin = db.execute('SELECT kind, item_id FROM next_up_pin WHERE singleton=1').fetchone()
        if pin:
            return [(pin[0], pin[1])]
    return []


def set_next_up_order(db, keys):
    """Persist manual Next Up order atomically, clearing any legacy pin."""
    ordered = _normalize_order_keys(keys)
    with db:
        if _has_table(db, 'next_up_pin'):
            db.execute('DELETE FROM next_up_pin WHERE singleton=1')
        db.execute('DELETE FROM next_up_order')
        db.executemany(
            'INSERT INTO next_up_order (position, kind, item_id) VALUES (?, ?, ?)',
            [(pos, kind, item_id) for pos, (kind, item_id) in enumerate(ordered)],
        )


def _apply_manual_order(result, order):
    if not order or not result:
        return result
    by_key = {candidate_key(item): idx for idx, item in enumerate(result)}
    slot_index = {}
    claimed = set()
    for pos, key in enumerate(order):
        idx = by_key.get(key)
        if idx is not None and idx not in claimed:
            slot_index[pos] = idx
            claimed.add(idx)
    for pos, (kind, item_id) in enumerate(order):
        if pos in slot_index or kind == 'work':
            continue
        # An assessment or goal can become linked work after its first start.
        idx = next(
            (i for i, item in enumerate(result) if i not in claimed and item.get(f'{kind}_id') == item_id),
            None,
        )
        if idx is not None:
            slot_index[pos] = idx
            claimed.add(idx)
    ordered = [result[slot_index[pos]] for pos in range(len(order)) if pos in slot_index]
    ordered.extend(item for i, item in enumerate(result) if i not in claimed)
    return ordered


def suggestion_fit(item, window, minutes, now=None):
    from academics import fit_focus_minutes

    if window and window.get('in_booking'):
        return 0, f"Reserved for {window['label']} until {window['ends_at']}"
    reason = ''
    if item.get('due_at') and now:
        until = int((item['due_at'] - now.timestamp()) // 60)
        if 0 < until < minutes:
            minutes = until
            deadline = dt.datetime.fromtimestamp(item['due_at'])
            reason = f'Fits before the {deadline:%H:%M} deadline'
    remaining = item.get('remaining_minutes')
    if remaining and remaining < minutes:
        minutes = remaining
        reason = f'{remaining} min left on today’s goal'
    fitted = fit_focus_minutes(window, minutes)
    if window and fitted < minutes:
        if window.get('ends_at'):
            reason = f"{window['label']} until {window['ends_at']}"
        else:
            boundary = window.get('next_label', 'Next commitment')
            clock = window.get('next_time', '')
            reason = f"Fits before {boundary} at {clock}" if fitted else f"Too close to {boundary} at {clock}"
            if window.get('boundary') == 'class':
                reason += ' · 10 min for travel'
    return fitted, reason


def suggestion_minutes(item, window, minutes, now=None):
    return suggestion_fit(item, window, minutes, now)[0]


def _break_shortfall_ties(db, entries, limit, now_dt, now_ts, horizon_end_ts, *, work_items, assessments,
                          minutes, daily_minutes, schedule, break_minutes, meals, routine, plan_context):
    """Break ties strictly inside matching urgency/deadline buckets using Study Plan shortfall."""
    if len(entries) < 2:
        return entries
    groups = []
    start = 0
    while start < len(entries):
        key = entries[start][0][:3]
        end = start + 1
        while end < len(entries) and entries[end][0][:3] == key:
            end += 1
        groups.append((start, end))
        start = end
    cutoff = len(entries) if limit is None else min(len(entries), limit)
    tie_indices = [
        idx for idx, (s, e) in enumerate(groups)
        if s < cutoff and e - s > 1
        and any(item.get('due_at') is not None and item['due_at'] <= horizon_end_ts
                for _, item in entries[s:e])
    ]
    if not tie_indices:
        return entries
    import planning

    last_tie = tie_indices[-1]
    need_calendar = any(
        item.get('due_at') is not None and now_ts < item['due_at'] <= horizon_end_ts
        for idx in tie_indices
        for _, item in entries[groups[idx][0]:groups[idx][1]]
    )
    if plan_context is not None:
        ctx = plan_context
        day_free = [list(spans) for spans in ctx['day_free']]
        day_budgets = list(ctx['day_budgets'])
    else:
        work_by_id = {w['id']: w for w in work_items}
        load_spent = any(
            item.get('work_id') is not None
            and (work_by_id.get(item['work_id']) or {}).get('estimate_minutes', 0) > 0
            for idx in tie_indices
            for _, item in entries[groups[idx][0]:groups[idx][1]]
        )
        ctx = planning.build_context(
            db, now=now_dt, minutes=minutes, daily_minutes=daily_minutes, schedule=schedule,
            break_minutes=break_minutes, meals=meals, routine=routine,
            work_items=work_items, assessments=assessments,
            include_calendar=need_calendar, load_topics=False, load_spent=load_spent,
        )
        day_free = ctx['day_free']
        day_budgets = ctx['day_budgets']
    reserved = set()
    result = []
    for idx, (s, e) in enumerate(groups):
        group = entries[s:e]
        if idx in tie_indices:
            scored = []
            for skey, item in group:
                due = item.get('due_at')
                if due is not None and due <= horizon_end_ts:
                    sf = planning.item_shortfall(
                        db, ctx, item,
                        [list(spans) for spans in day_free], list(day_budgets), set(reserved),
                    )
                else:
                    sf = 0
                scored.append((-sf, skey, item))
            scored.sort(key=lambda row: (row[0], row[1]))
            group = [(skey, item) for _, skey, item in scored]
        result.extend(group)
        if need_calendar and idx < last_tie:
            for _, item in group:
                planning.allocate_item(db, ctx, item, day_free, day_budgets, reserved)
    return result


def next_up(db, now=None, limit=6, *, ready_only=False, respect_order=True, planning=False,
            minutes=25, daily_minutes=120, schedule=(), break_minutes=5, meals=None, routine=None,
            plan_context=None):
    """Build a deduplicated, urgency-ranked queue across work items, assessments, and goals."""
    if limit is not None and limit <= 0:
        return []
    if now is None:
        now_dt = dt.datetime.now()
        now_ts = int(now_dt.timestamp())
    elif isinstance(now, dt.datetime):
        now_dt = now.astimezone().replace(tzinfo=None) if now.tzinfo is not None else now
        now_ts = int(now_dt.timestamp())
    else:
        now_ts = int(now)
        now_dt = dt.datetime.fromtimestamp(now_ts)
    today = now_dt.date()
    today_str = today.isoformat()
    horizon_48h = now_ts + 48 * 3600
    horizon_7d = now_ts + 7 * 86400
    horizon_14d = now_ts + 14 * 86400
    plan_horizon_ts = int(dt.datetime.combine(today + dt.timedelta(days=7), dt.time.min).timestamp())

    has_courses = _has_table(db, 'courses')
    has_assessments = _has_table(db, 'assessments')
    has_goals = _has_table(db, 'goals')

    active_courses = {}
    course_by_goal = {}
    if has_courses:
        import academics
        for c in academics.all_courses(db, include_archived=False):
            active_courses[c['id']] = c
            if c.get('goal_id') and c['goal_id'] not in course_by_goal:
                course_by_goal[c['goal_id']] = c

    assessments = []
    assessment_by_work = {}
    if has_assessments:
        import academics
        assessments = plan_context['assessments'] if plan_context is not None else academics.list_assessments(db)
        for a in assessments:
            if a.get('work_id') and a['work_id'] not in assessment_by_work:
                assessment_by_work[a['work_id']] = a

    goal_reports = []
    inactive_goals = set()
    if has_goals:
        import goals
        goal_reports = goals.reports(db, now=now_ts)
        inactive_goals = {g['id'] for g in goal_reports if not g['current']}

    daily_minutes_left = {
        goal['id']: (goal['required'] - goal['progress'] + 59) // 60
        for goal in goal_reports
        if goal['current'] and goal['due'] and not goal['met']
        and goal['period'] == 'daily' and goal['unit'] == 'minutes'
    }

    work_items = plan_context['work_items'] if plan_context is not None else list_work(db)
    candidates = []
    open_work_ids = set()
    deferred_goals = set()
    for w in work_items:
        if w['archived']:
            open_work_ids.add(w['id'])
            continue
        if w['outcome'] == 'Done':
            continue
        # A skipped notification is not a decision to hide a real task.
        linked_a = assessment_by_work.get(w['id'])
        due_at = academics.effective_deadline(w, linked_a) if has_assessments else w['due_at']
        future = w['decision'] in ('planned', 'snoozed') and w['reminder_due'] > now_ts
        if ready_only and (dismissed_occurrence(w)
                           or (future and not (planning and due_at))
                           or (linked_a and linked_a.get('score') is not None)):
            open_work_ids.add(w['id'])
            if w['source'] == 'goal reminder' and w['planned'] and dt.date.fromtimestamp(w['planned']) == today:
                deferred_goals.add(w['goal_id'])
            continue
        if (w.get('waiting_on') or '').strip():
            open_work_ids.add(w['id'])
            continue
        if w.get('routine') == 'Usual routine':
            continue
        if w.get('routine') == 'Focusdesk' and w.get('study_date') and w['study_date'] > today_str:
            continue
        if w.get('source') == 'goal reminder':
            if w.get('decision') in ('skipped', 'cancelled') or w.get('goal_id') in inactive_goals:
                continue
        if w.get('source') == 'manual log' and w.get('outcome') == "Didn't start" and not w.get('due_at'):
            continue
        if w.get('course_id') and has_courses and w['course_id'] not in active_courses:
            continue

        open_work_ids.add(w['id'])
        planned = w.get('reminder_due') or w.get('planned')
        if (w['source'] in ('schedule', 'goal reminder') and planned
                and dt.date.fromtimestamp(planned) < today and not w['timers'] and not w['outcome']):
            continue
        sched_today = (
            w.get('decision') in PENDING_DECISIONS
            and planned is not None
            and dt.date.fromtimestamp(planned) == today
        )
        study_today = (
            w.get('routine') == 'Focusdesk'
            and w.get('study_date')
            and w['study_date'] <= today_str
        )
        course = active_courses.get(w.get('course_id')) if w.get('course_id') else None
        course_tag = w.get('course_code') or w.get('course_name') or (
            (course.get('code') or course.get('name')) if course else ''
        )
        resource = (w.get('resource') or '').strip()
        if not resource and course:
            resource = (course.get('resource') or '').strip()

        sub_parts = []
        if due_at is not None:
            sub_parts.append(_due_badge(due_at, now_ts, today))
        elif sched_today:
            sub_parts.append(f"Scheduled {dt.datetime.fromtimestamp(planned).strftime('%H:%M')}")
        elif study_today and w.get('study_start'):
            sub_parts.append(f"Study {dt.datetime.fromtimestamp(w['study_start']).strftime('%H:%M')}")
        elif w.get('outcome') in ('Progress', 'Blocked'):
            sub_parts.append(w['outcome'])
        elif w.get('action'):
            sub_parts.append(f"Next · {w['action']}")
        else:
            sub_parts.append('Open task')
        if course_tag:
            sub_parts.append(course_tag)

        if due_at is not None and due_at <= horizon_48h:
            urgency = 'high'
            skey = (0, 0 if due_at < now_ts else 1, due_at, 1, w['task'].casefold(), w['id'])
        elif sched_today or study_today or (due_at is not None and due_at <= horizon_7d):
            urgency = 'medium'
            eff = planned if sched_today else (w.get('study_start') if study_today else due_at)
            if due_at is not None and (eff is None or due_at < eff):
                eff = due_at
            skey = (1, 0, eff or now_ts, 1, w['task'].casefold(), w['id'])
        else:
            urgency = 'normal'
            if due_at is not None:
                skey = (3, 0, due_at, 1, w['task'].casefold(), w['id'])
            elif w['outcome'] in ('Progress', 'Blocked') or w.get('action'):
                skey = (3, 1, -w['updated'], 1, w['task'].casefold(), w['id'])
            else:
                skey = (3, 2, -w['updated'], 1, w['task'].casefold(), w['id'])

        candidates.append((skey, w.get('source', ''), {
            'title': w['task'],
            'subtitle': ' · '.join(sub_parts),
            'kind': 'work',
            'work_id': w['id'],
            'goal_id': w.get('goal_id'),
            'assessment_id': linked_a['id'] if linked_a else None,
            'course_id': w.get('course_id'),
            'profile': w.get('profile') or 'research',
            'action': w.get('action') or '',
            'resource': resource,
            'urgency': urgency,
            'due_at': due_at,
            'not_before': w['reminder_due'] if future else None,
        }))

    for a in assessments:
        if a.get('score') is not None or a.get('work_outcome') == 'Done':
            continue
        if a.get('work_id') and a['work_id'] in open_work_ids:
            continue
        if not a.get('due_day'):
            continue
        course = active_courses.get(a['course_id'])
        if has_courses and not course:
            continue
        clock = a.get('due_time') or '23:59'
        due_at = int(dt.datetime.combine(
            dt.date.fromisoformat(a['due_day']),
            dt.time.fromisoformat(clock),
        ).timestamp())
        if due_at > horizon_14d:
            continue
        course_tag = (course.get('code') or course.get('name')) if course else (
            a.get('course_code') or a.get('course_name') or ''
        )
        title = f"{course_tag} · {a['title']}" if course_tag else a['title']
        sub_parts = [_due_badge(due_at, now_ts, today)]
        if course_tag:
            sub_parts.append(course_tag)
        elif a.get('kind'):
            sub_parts.append(a['kind'])

        if due_at <= horizon_48h:
            urgency = 'high'
            skey = (0, 0 if due_at < now_ts else 1, due_at, 0, title.casefold(), a['id'])
        elif due_at <= horizon_7d:
            urgency = 'medium'
            skey = (1, 0, due_at, 0, title.casefold(), a['id'])
        else:
            urgency = 'normal'
            skey = (3, 0, due_at, 0, title.casefold(), a['id'])

        candidates.append((skey, 'assessment', {
            'title': title,
            'subtitle': ' · '.join(sub_parts),
            'kind': 'assessment',
            'work_id': None,
            'goal_id': course.get('goal_id') if course else None,
            'assessment_id': a['id'],
            'course_id': a['course_id'],
            'profile': 'research',
            'action': f"Review syllabus and solve one past problem for {a['title']}",
            'resource': (course.get('resource') or '').strip() if course else '',
            'urgency': urgency,
            'due_at': due_at,
        }))

    linked_goals = {item['goal_id'] for _, src, item in candidates if src != 'goal reminder'}
    for g in goal_reports:
        if not g['current'] or g['met'] or g['id'] in deferred_goals or g['id'] in linked_goals:
            continue
        if g['period'] == 'daily' and not g['due']:
            continue
        course = course_by_goal.get(g['id'])
        ratio = g['progress'] / g['required'] if g['required'] else 1.0
        skey = (2, 0 if g['due'] else 1, 0 if g['period'] == 'daily' else 1, ratio,
                g['reminder'] or '24:00', g['name'].casefold(), g['id'])
        candidates.append((skey, 'goal', {
            'title': g['name'],
            'subtitle': _goal_remaining_text(g),
            'kind': 'goal',
            'work_id': None,
            'goal_id': g['id'],
            'assessment_id': None,
            'course_id': course['id'] if course else None,
            'profile': 'research',
            'action': g.get('action') or '',
            'resource': (course.get('resource') or '').strip() if course else '',
            'urgency': 'medium' if g['due'] else 'normal',
        }))

    candidates.sort(key=lambda entry: entry[0])
    entries = []
    seen_work = set()
    seen_assessments = set()
    covered_goals = set()
    goal_kind_seen = set()

    for skey, src, entry in candidates:
        if src == 'goal reminder' and entry['goal_id'] in linked_goals:
            continue
        wid = entry['work_id']
        aid = entry['assessment_id']
        gid = entry['goal_id']
        if wid is not None and wid in seen_work:
            continue
        if aid is not None and aid in seen_assessments:
            continue
        if gid is not None:
            if entry['kind'] == 'goal' and gid in covered_goals:
                continue
            if gid in goal_kind_seen:
                continue
            if src == 'goal reminder' and gid in covered_goals:
                continue
        if wid is not None:
            seen_work.add(wid)
        if aid is not None:
            seen_assessments.add(aid)
        if gid is not None:
            covered_goals.add(gid)
            if entry['kind'] == 'goal' or src == 'goal reminder':
                goal_kind_seen.add(gid)
        if gid in daily_minutes_left:
            entry['remaining_minutes'] = daily_minutes_left[gid]
        entries.append((skey, entry))

    order = _next_up_order(db) if respect_order else []
    tie_limit = None if (respect_order and order) else limit
    entries = _break_shortfall_ties(
        db, entries, tie_limit, now_dt, now_ts, plan_horizon_ts,
        work_items=work_items, assessments=assessments,
        minutes=minutes, daily_minutes=daily_minutes, schedule=schedule,
        break_minutes=break_minutes, meals=meals, routine=routine, plan_context=plan_context,
    )
    result = [entry for _, entry in entries]
    if order:
        result = _apply_manual_order(result, order)
    return result[:limit]


def reversible(db, tables, action):
    """Return a one-step undo for a synchronous edit, retaining only changed rows.

    Tables and optional filters are internal constants. Refuse stale restores
    rather than replacing subsequent edits or rearming an elapsed reminder.
    """
    import sqlite3

    def snapshot(table):
        where, args = tables[table] if isinstance(tables, dict) else ('1', ())
        return {row[0]: row[1:] for row in db.execute(
            f'SELECT rowid, * FROM {table} WHERE {where}', args)}

    before = {table: snapshot(table) for table in tables}
    action()
    changes = []
    for table, original in before.items():
        after = snapshot(table)
        for key in original.keys() | after.keys():
            if original.get(key) != after.get(key):
                changes.append((table, key, original.get(key), after.get(key)))

    def undo():
        try:
            with db:
                for table, key, old, new in changes:
                    current = db.execute(f'SELECT * FROM {table} WHERE rowid=?', (key,)).fetchone()
                    if current != new:
                        return False
                    if table == 'appointments' and old:
                        previous = appointment(db, old[0])
                        if not previous or pending_for(db, previous['work_id']):
                            return False
                for table, key, old, new in changes:
                    if old is None:
                        db.execute(f'DELETE FROM {table} WHERE rowid=?', (key,))
                    elif new is None:
                        marks = ','.join('?' for _ in old)
                        db.execute(f'INSERT INTO {table} VALUES ({marks})', old)
                    else:
                        columns = [r[1] for r in db.execute(f'PRAGMA table_info({table})')]
                        values = dict(zip(columns, old))
                        if table == 'appointments' and values['due'] <= time.time():
                            values['decision'] = 'held'
                        fields = ','.join(f'{col}=?' for col in columns)
                        db.execute(f'UPDATE {table} SET {fields} WHERE rowid=?', (*values.values(), key))
            return True
        except sqlite3.IntegrityError:
            return False

    return undo if changes else None
