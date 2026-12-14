"""Local work items. Timers and schedule decisions never imply an outcome."""
import datetime as dt
import statistics
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import study


OUTCOMES = ('Done', 'Progress', 'Blocked', "Didn't start")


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
    ):
        if column not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {spec}')
    db.execute('CREATE INDEX IF NOT EXISTS session_work ON sessions(work_id)')


def rows(db, query, params=()):
    cursor = db.execute(query, params)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def get(db, work_id):
    found = rows(db, 'SELECT * FROM work_items WHERE id=?', (work_id,))
    return found[0] if found else None


def create(db, task, profile, source='manual', action='', resource='', now=None):
    stamp = int(time.time() if now is None else now)
    if not task.strip() or profile not in ('closed', 'research'):
        raise ValueError('Choose a task and profile.')
    with db:
        return db.execute(
            'INSERT INTO work_items(task, profile, created, updated, source, action, resource) VALUES (?,?,?,?,?,?,?)',
            (task.strip(), profile, stamp, stamp, source, action.strip(), resource.strip()),
        ).lastrowid


def update(db, work_id, **values):
    """Only write explicitly supplied fields. Empty outcome means unreported."""
    if values.keys() - {'action', 'profile', 'resource', 'outcome', 'result', 'first_work'}:
        raise ValueError('Unknown work field')
    if 'outcome' in values and values['outcome'] not in ('', *OUTCOMES):
        raise ValueError('Unknown outcome')
    values['updated'] = int(time.time())
    fields = ', '.join(f'{key}=?' for key in values)
    with db:
        db.execute(f'UPDATE work_items SET {fields} WHERE id=?', (*values.values(), work_id))
        if values.get('outcome') == 'Done':
            db.execute("""UPDATE appointments SET decision='closed' WHERE work_id=?
                          AND decision IN ('planned','snoozed','missed')""", (work_id,))


def list_work(db, since=0, today=None):
    return rows(db, """
        SELECT w.*, count(s.start) AS timers,
            a.key AS appointment, a.planned, a.automatic, a.decision,
            d.day AS study_date, d.routine AS routine, d.planned AS study_start, d.deadline
        FROM work_items w LEFT JOIN sessions s ON s.work_id=w.id
        LEFT JOIN study_days d ON d.work_id=w.id
        LEFT JOIN appointments a ON a.key=(
            SELECT key FROM appointments WHERE work_id=w.id ORDER BY rowid DESC LIMIT 1)
        WHERE (d.day IS NULL OR ? IS NULL OR d.day<=?)
          AND (d.day=? OR w.updated>=? OR s.start>=? OR EXISTS (
            SELECT 1 FROM appointments a WHERE a.work_id=w.id AND a.planned>=?
            AND a.planned<=?))
        GROUP BY w.id ORDER BY w.updated DESC, w.id DESC
    """, (today, today, today, since, since, since, int(time.time())))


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
        for table in ('study_days', 'sessions', 'activity', 'events', 'appointments', 'work_items', 'subtasks', 'parking_lot'):
            db.execute(f'DELETE FROM {table}')
    db.execute('VACUUM')


def pending_for(db, work_id):
    found = rows(db, """SELECT * FROM appointments WHERE work_id=?
        AND decision IN ('planned','snoozed','missed','offered') ORDER BY rowid DESC LIMIT 1""", (work_id,))
    return found[0] if found else None


def resume_candidate(db):
    """Only suggest explicitly prepared or unfinished work. Don't guess by title."""
    found = rows(db, """SELECT * FROM work_items
        WHERE outcome != 'Done' AND source NOT IN ('manual log', 'study')
        AND (action != '' OR source = 'plan' OR outcome IN ('Progress', 'Blocked'))
        AND NOT EXISTS (SELECT 1 FROM appointments WHERE work_id=work_items.id
            AND decision IN ('planned', 'snoozed', 'skipped', 'cancelled', 'missed'))
        ORDER BY updated DESC, id DESC LIMIT 1""")
    return found[0]['id'] if found else None
