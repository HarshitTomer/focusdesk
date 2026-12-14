"""Local work items. Timers and schedule decisions never imply an outcome."""
import datetime as dt
import statistics
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import study


OUTCOMES = ('Done', 'Progress', 'Blocked', "Didn't start")
TASK_KINDS = ('', 'study', 'assignment', 'lab', 'reading', 'exam_prep', 'admin')


def timer_intervals(start, finish, paused, resumed, lower, upper):
    """Clip a timer to a reporting window and exclude a break before the five-minute extension."""
    start = max(start, lower)
    end = min(finish or upper, upper)
    if paused is not None:
        if start < min(paused, end):
            yield start, min(paused, end)
        start = max(start, resumed)
    if start < end:
        yield start, end


def migrate(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS work_items (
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
        CREATE TABLE IF NOT EXISTS appointments (
            key TEXT PRIMARY KEY,
            work_id INTEGER NOT NULL,
            planned INTEGER NOT NULL,
            due INTEGER NOT NULL,
            automatic INTEGER NOT NULL,
            decision TEXT NOT NULL DEFAULT 'planned'
        );
        CREATE INDEX IF NOT EXISTS appointment_due ON appointments(decision, due);
        CREATE INDEX IF NOT EXISTS appointment_work ON appointments(work_id);
    """)
    study.migrate(db)
    for table, column, spec in (
        ('sessions', 'work_id', 'INTEGER'),
        ('sessions', 'result', "TEXT DEFAULT ''"),
        ('subtasks', 'work_id', 'INTEGER'),
        ('work_items', 'goal_id', 'INTEGER'),
        ('work_items', 'manual_minutes', 'INTEGER NOT NULL DEFAULT 0'),
        ('work_items', 'manual_day', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'done_on', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'course_id', 'INTEGER'),
        ('work_items', 'kind', "TEXT NOT NULL DEFAULT ''"),
        ('work_items', 'due_at', 'INTEGER'),
        ('work_items', 'estimate_minutes', 'INTEGER NOT NULL DEFAULT 0'),
    ):
        if column not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {spec}')
    db.execute('CREATE INDEX IF NOT EXISTS session_work ON sessions(work_id)')
    db.execute('CREATE INDEX IF NOT EXISTS work_course ON work_items(course_id)')
    db.execute("""UPDATE work_items SET done_on=date(updated,'unixepoch','localtime')
                  WHERE outcome='Done' AND done_on=''""")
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


def create(db, task, profile, source='manual', action='', resource='', now=None, goal_id=None,
           course_id=None, kind='', due_at=None, estimate_minutes=0):
    stamp = int(time.time() if now is None else now)
    if not task.strip() or profile not in ('closed', 'research'):
        raise ValueError('Choose a task and profile.')
    if kind not in TASK_KINDS:
        raise ValueError('Choose a valid task type.')
    if type(estimate_minutes) is not int or not 0 <= estimate_minutes <= 1440:
        raise ValueError('Estimated minutes must be between 0 and 1440.')
    if due_at is not None and type(due_at) is not int:
        raise ValueError('Invalid due timestamp.')
    if course_id is not None:
        row = db.execute('SELECT goal_id FROM courses WHERE id=?', (course_id,)).fetchone()
        if not row:
            raise ValueError('Choose an existing course.')
        if goal_id is None and row[0] is not None:
            goal_id = row[0]
    with db:
        return db.execute(
            """INSERT INTO work_items
               (task, profile, created, updated, source, action, resource, goal_id, course_id, kind, due_at, estimate_minutes)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (task.strip(), profile, stamp, stamp, source, action.strip(), resource.strip(),
             goal_id, course_id, kind, due_at, estimate_minutes),
        ).lastrowid


def update(db, work_id, **values):
    """Only write explicitly supplied fields. Empty outcome means unreported."""
    if values.keys() - {'action', 'profile', 'resource', 'outcome', 'result', 'first_work',
                        'goal_id', 'manual_day', 'manual_minutes', 'course_id', 'kind',
                        'due_at', 'estimate_minutes', 'task'}:
        raise ValueError('Unknown work field')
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
    if values.get('goal_id') is not None and not db.execute(
            'SELECT 1 FROM goals WHERE id=?', (values['goal_id'],)).fetchone():
        raise ValueError('Choose an existing goal.')
    if values.get('course_id') is not None:
        crow = db.execute('SELECT goal_id FROM courses WHERE id=?', (values['course_id'],)).fetchone()
        if not crow:
            raise ValueError('Choose an existing course.')
        if 'goal_id' not in values and crow[0] is not None:
            item = get(db, work_id)
            if item and item['goal_id'] is None:
                values['goal_id'] = crow[0]
    if {'outcome', 'manual_day', 'manual_minutes'} & values.keys():
        item = get(db, work_id)
        if not item:
            raise ValueError('Work item no longer exists.')
        if 'manual_day' in values or 'manual_minutes' in values:
            validate_log(values.get('manual_day', item['manual_day']),
                         values.get('manual_minutes', item['manual_minutes']))
        outcome = values.get('outcome', item['outcome'])
        if outcome == 'Done':
            values['done_on'] = (values.get('manual_day', item['manual_day']) or
                                 item['done_on'] or dt.date.today().isoformat())
        else:
            values['done_on'] = ''
    values['updated'] = int(time.time())
    fields = ', '.join(f'{key}=?' for key in values)
    with db:
        db.execute(f'UPDATE work_items SET {fields} WHERE id=?', (*values.values(), work_id))
        if 'task' in values:
            db.execute('UPDATE subtasks SET task=? WHERE work_id=?', (values['task'], work_id))
        if values.get('outcome') == 'Done':
            db.execute("""UPDATE appointments SET decision='closed' WHERE work_id=?
                          AND decision IN ('planned','snoozed','missed','offered')""", (work_id,))


def validate_log(day, minutes):
    try:
        date = dt.date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError('Enter the date as YYYY-MM-DD.') from exc
    if date > dt.date.today() or day != date.isoformat():
        raise ValueError('Choose today or a past date in YYYY-MM-DD format.')
    if type(minutes) is not int or not 0 <= minutes <= 1440:
        raise ValueError('Enter up to 1440 minutes.')


def list_work(db, since=0, today=None, goal_id=None, course_id=None):
    now = int(time.time())
    has_courses = _has_table(db, 'courses')
    course_cols = ', c.code AS course_code, c.name AS course_name' if has_courses else ", '' AS course_code, '' AS course_name"
    course_join = 'LEFT JOIN courses c ON c.id=w.course_id' if has_courses else ''
    items = rows(db, f"""
        SELECT w.*, count(s.start) AS timers, g.name AS goal_name,
            a.key AS appointment, a.planned, a.automatic, a.decision,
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
               OR EXISTS (SELECT 1 FROM appointments a WHERE a.work_id=w.id AND a.planned>=?
                          AND a.planned<=?))
        GROUP BY w.id ORDER BY coalesce(nullif(w.manual_day,''),date(w.updated,'unixepoch','localtime')) DESC,
                               w.updated DESC, w.id DESC
    """, (goal_id, goal_id, course_id, course_id, today, today, today,
          today, today, today, today, today, since, since, since, since, now))
    totals = {item['id']: 0 for item in items if item['timers']}
    ids = list(totals)
    for offset in range(0, len(ids), 500):
        group = ids[offset:offset + 500]
        places = ','.join('?' for _ in group)
        timers = db.execute(f"""SELECT work_id,start,finish,paused,resumed FROM sessions
                                LEFT JOIN timer_breaks ON session=start
                                WHERE work_id IN ({places}) AND coalesce(outcome,'')!=?""",
                            (*group, "Didn't start"))
        for wid, start, finish, paused, resumed in timers:
            totals[wid] += sum(b - a for a, b in timer_intervals(start, finish, paused, resumed, start, now))
    for item in items:
        item['timer_seconds'] = totals.get(item['id'], 0)
    return items


def summary(db, since):
    planned = rows(db, """
        SELECT w.id, w.outcome, w.first_work, min(a.planned) AS planned
        FROM work_items w JOIN appointments a ON a.work_id=w.id
        WHERE a.planned BETWEEN ? AND ? AND a.decision NOT IN ('replaced','cancelled')
        GROUP BY w.id
    """, (since, int(time.time())))
    if not planned:
        return 'No scheduled results due in this period. Plan ahead to track starts and outcomes.'
    done = sum(w['outcome'] == 'Done' for w in planned)
    missed = sum(w['outcome'] == "Didn't start" for w in planned)
    unknown = sum(not w['outcome'] for w in planned)
    delays = [max(0, w['first_work'] - w['planned']) for w in planned
              if w['first_work'] and w['outcome'] != "Didn't start"]
    text = f'{done} of {len(planned)} scheduled results done   ·   {missed} did not start   ·   {unknown} unreported'
    if delays:
        text += f'\nMedian start delay {statistics.median(delays) / 60:.0f} min across {len(delays)} confirmed starts'
    return text


def book(db, work_id, planned, automatic, key=None):
    key = key or uuid.uuid4().hex
    with db:
        db.execute("""UPDATE appointments SET decision='replaced' WHERE work_id=?
                      AND decision IN ('planned', 'snoozed', 'missed')""", (work_id,))
        db.execute('INSERT INTO appointments(key, work_id, planned, due, automatic) VALUES (?,?,?,?,?)',
                   (key, work_id, planned, planned, int(automatic)))
    return key


def appointment(db, key):
    found = rows(db, 'SELECT * FROM appointments WHERE key=?', (key,))
    return found[0] if found else None


def decide(db, key, decision, due=None):
    with db:
        db.execute('UPDATE appointments SET decision=?, due=coalesce(?,due) WHERE key=?',
                   (decision, due, key))
        db.execute('INSERT OR IGNORE INTO slots VALUES(?)', (key,))


def next_time(text, now=None):
    now = now or dt.datetime.now()
    clock = dt.datetime.strptime(text.strip(), '%H:%M').time()
    when = dt.datetime.combine(now.date(), clock)
    if when <= now:
        when += dt.timedelta(days=1)
    return int(when.timestamp())


def resource_uri(value):
    """Only handle explicit web links or existing local documents and directories."""
    value = value.strip()
    if value.startswith(('https://', 'http://')):
        url = urlsplit(value)
        if url.hostname and not url.username and not any(c.isspace() for c in value):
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
    if any(word in title for word in ('paper', 'read', 'article')):
        return 'Read the abstract and write down one question'
    if any(word in title for word in ('plot', 'experiment', 'code', 'test', 'run ')):
        return 'Open the last run and inspect one output'
    if any(word in title for word in ('solve', 'proof', 'problem', 'assignment')):
        return 'Write down the known quantities for one problem'
    return 'Open the draft and write one rough sentence'


def erase(db):
    with db:
        for table in ('study_days', 'timer_breaks', 'sessions', 'activity', 'events', 'appointments',
                      'work_items', 'goals', 'subtasks', 'parking_lot'):
            db.execute(f'DELETE FROM {table}')
        for table in ('attendance_log', 'class_overrides', 'assessments'):
            if _has_table(db, table):
                db.execute(f'DELETE FROM {table}')
        if _has_table(db, 'courses'):
            db.execute('UPDATE courses SET goal_id=NULL')
        if _has_table(db, 'course_topics'):
            db.execute("UPDATE course_topics SET status='not_started', notes=''")
    db.execute('VACUUM')


def pending_for(db, work_id):
    found = rows(db, """SELECT * FROM appointments WHERE work_id=?
        AND decision IN ('planned','snoozed','missed','offered') ORDER BY rowid DESC LIMIT 1""", (work_id,))
    return found[0] if found else None


def resume_candidate(db):
    """Only suggest explicitly prepared or unfinished work. Don't guess by title."""
    found = rows(db, """SELECT * FROM work_items
        WHERE outcome != 'Done' AND source NOT IN ('manual log', 'study')
        AND (source != 'course' OR outcome IN ('Progress', 'Blocked'))
        AND (action != '' OR source = 'plan' OR outcome IN ('Progress', 'Blocked'))
        AND NOT EXISTS (SELECT 1 FROM appointments WHERE work_id=work_items.id
            AND decision IN ('planned', 'snoozed', 'skipped', 'cancelled', 'missed'))
        ORDER BY updated DESC, id DESC LIMIT 1""")
    return found[0]['id'] if found else None
