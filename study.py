"""Opt-in comparisons of two work routines. Only explicit reports count."""
from collections.abc import Sequence
import datetime as dt
import secrets
import sqlite3
import statistics
import time
import uuid


ROUTINES = ('Usual routine', 'Focusdesk')
OUTCOMES = ('Done on time', 'Finished later', 'Progress', 'Blocked', "Didn't start")
CONTEXT_FIELDS = frozenset({'action', 'resource', 'goal_id', 'course_id', 'note'})
MAX_NOTE_LENGTH = 240


def _has_table(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _normalize_contexts(db, contexts):
    """Validate and normalize per-day context dictionaries for a planned study pair."""
    if contexts is None:
        return [dict(action='', resource='', goal_id=None, course_id=None, note='') for _ in range(2)]
    if isinstance(contexts, (str, bytes, bytearray)) or not isinstance(contexts, Sequence) or len(contexts) != 2:
        raise ValueError('Provide context details for both study days.')

    has_goals = _has_table(db, 'goals')
    has_courses = _has_table(db, 'courses')
    normalized = []
    for raw in contexts:
        if not isinstance(raw, dict):
            raise ValueError('Each study day context must be a dictionary.')
        if raw.keys() - CONTEXT_FIELDS:
            raise ValueError('Unknown study context field.')
        action = raw.get('action', '')
        resource = raw.get('resource', '')
        note = raw.get('note', '')
        if not isinstance(action, str) or not isinstance(resource, str) or not isinstance(note, str):
            raise ValueError('Action, resource, and note must be text.')
        action = action.strip()
        resource = resource.strip()
        note = note.strip()
        if len(note) > MAX_NOTE_LENGTH:
            raise ValueError(f'Keep each day note to {MAX_NOTE_LENGTH} characters or fewer.')
        if resource:
            import worklog

            try:
                worklog.resource_uri(resource)
            except OSError as exc:
                raise ValueError('Choose an existing absolute path or an http(s) link.') from exc
        goal_id = raw.get('goal_id')
        if goal_id is not None:
            if type(goal_id) is not int or goal_id <= 0:
                raise ValueError('Choose an existing goal.')
            if not has_goals or not db.execute('SELECT 1 FROM goals WHERE id=?', (goal_id,)).fetchone():
                raise ValueError('Choose an existing goal.')
        course_id = raw.get('course_id')
        if course_id is not None:
            if type(course_id) is not int or course_id <= 0:
                raise ValueError('Choose an existing course.')
            row = (
                db.execute('SELECT goal_id FROM courses WHERE id=?', (course_id,)).fetchone()
                if has_courses else None
            )
            if not row:
                raise ValueError('Choose an existing course.')
            if goal_id is None and row[0] is not None:
                goal_id = row[0]
        normalized.append({
            'action': action,
            'resource': resource,
            'goal_id': goal_id,
            'course_id': course_id,
            'note': note,
        })
    return normalized


def migrate(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS study_days (
            work_id INTEGER PRIMARY KEY REFERENCES work_items(id),
            pair TEXT NOT NULL,
            day TEXT NOT NULL UNIQUE,
            routine TEXT NOT NULL,
            planned INTEGER NOT NULL,
            deadline INTEGER NOT NULL,
            outcome TEXT NOT NULL DEFAULT '',
            delay INTEGER,
            interruptions INTEGER,
            note TEXT NOT NULL DEFAULT '',
            UNIQUE(pair, routine)
        )
    """)
    if 'note' not in {r[1] for r in db.execute('PRAGMA table_info(study_days)')}:
        db.execute("ALTER TABLE study_days ADD COLUMN note TEXT NOT NULL DEFAULT ''")


def plan_pair(db, dates, tasks, clock, minutes, profile, now=None, *, contexts=None):
    """Save both commitments and exactly one reminder in one transaction."""
    stamp = int(time.time() if now is None else now)
    if len(dates) != 2 or len(tasks) != 2 or not all(task.strip() for task in tasks):
        raise ValueError('Enter a result for both days.')
    if not 1 <= minutes <= 1440 or profile not in ('closed', 'research'):
        raise ValueError('Check the available time and profile.')
    try:
        start_time = dt.datetime.strptime(clock, '%H:%M').time()
        starts = [dt.datetime.combine(dt.date.fromisoformat(day), start_time) for day in dates]
    except ValueError as exc:
        raise ValueError('Use YYYY-MM-DD for dates and HH:MM for time.') from exc
    if starts[0].date() == starts[1].date():
        raise ValueError('Choose two different dates.')
    if any(start.timestamp() <= stamp for start in starts):
        raise ValueError('Both study windows must start in the future.')
    if abs(starts[0].timestamp() - starts[1].timestamp()) < minutes * 60:
        raise ValueError('Choose study windows that do not overlap.')

    pair_contexts = _normalize_contexts(db, contexts)
    pair = uuid.uuid4().hex
    focus_idx = secrets.randbelow(2)
    try:
        with db:
            for idx, (start, ctx) in enumerate(zip(starts, pair_contexts)):
                planned = int(start.timestamp())
                wid = db.execute(
                    """INSERT INTO work_items
                       (task,profile,created,updated,source,action,resource,goal_id,course_id)
                       VALUES(?,?,?,?,'study',?,?,?,?)""",
                    (tasks[idx].strip(), profile, stamp, stamp,
                     ctx['action'], ctx['resource'], ctx['goal_id'], ctx['course_id']),
                ).lastrowid
                db.execute(
                    """INSERT INTO study_days(work_id,pair,day,routine,planned,deadline,note)
                       VALUES(?,?,?,?,?,?,?)""",
                    (wid, pair, start.date().isoformat(), ROUTINES[int(idx == focus_idx)],
                     planned, planned + minutes * 60, ctx['note']),
                )
                if idx == focus_idx:
                    db.execute(
                        """INSERT INTO appointments(key,work_id,planned,due,automatic)
                           VALUES(?,?,?,?,0)""", (uuid.uuid4().hex, wid, planned, planned)
                    )
    except sqlite3.IntegrityError as exc:
        raise ValueError('One of these dates already has a study plan.') from exc
    return pair


def days(db):
    has_goals = _has_table(db, 'goals')
    has_courses = _has_table(db, 'courses')
    goal_col = ', g.name AS goal_name' if has_goals else ", '' AS goal_name"
    goal_join = 'LEFT JOIN goals g ON g.id=w.goal_id' if has_goals else ''
    course_cols = ', c.code AS course_code, c.name AS course_name' if has_courses else ", '' AS course_code, '' AS course_name"
    course_join = 'LEFT JOIN courses c ON c.id=w.course_id' if has_courses else ''
    cursor = db.execute(f"""
        SELECT d.*, w.task, w.first_work, w.action, w.resource, w.goal_id, w.course_id
               {goal_col}
               {course_cols}
        FROM study_days d
        JOIN work_items w ON w.id=d.work_id
        {goal_join}
        {course_join}
        ORDER BY d.planned DESC
    """)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def report(db, work_id, outcome, delay=None, interruptions=None, now=None):
    stamp = int(time.time() if now is None else now)
    row = db.execute('SELECT planned,deadline FROM study_days WHERE work_id=?', (work_id,)).fetchone()
    if not row or stamp < row[1]:
        raise ValueError('Wait until the end of the planned window to report.')
    if outcome not in ('', *OUTCOMES):
        raise ValueError('Choose a valid outcome.')
    if any(n is not None and (type(n) is not int or n < 0) for n in (delay, interruptions)):
        raise ValueError('Use non-negative whole numbers or leave the fields blank.')
    if outcome == "Didn't start":
        delay = None
    if delay is not None and delay * 60 > row[1] - row[0]:
        raise ValueError('Enter the delay within this window or leave it blank.')
    with db:
        db.execute("""UPDATE study_days SET outcome=?, delay=?, interruptions=? WHERE work_id=?""",
                   (outcome, delay, interruptions, work_id))


def compare(entries, now=None):
    """Both deadlines must pass before either day enters the comparison."""
    stamp = int(time.time() if now is None else now)
    pairs = {}
    for entry in entries:
        if entry['deadline'] <= stamp:
            pairs.setdefault(entry['pair'], {})[entry['routine']] = entry
    complete = [pair for pair in pairs.values() if all(r in pair for r in ROUTINES)]
    stats = {}
    for routine in ROUTINES:
        group = [pair[routine] for pair in complete]
        delays = [d['delay'] for d in group if d['delay'] is not None]
        interruptions = [d['interruptions'] for d in group if d['interruptions'] is not None]
        stats[routine] = {
            'days': len(group),
            'on_time': sum(d['outcome'] == 'Done on time' for d in group),
            'late': sum(d['outcome'] == 'Finished later' for d in group),
            'missed': sum(d['outcome'] == "Didn't start" for d in group),
            'unknown': sum(not d['outcome'] for d in group),
            'median_delay': statistics.median(delays) if delays else None,
            'starts': len(delays),
            'interruptions': sum(interruptions) if interruptions else None,
            'interruption_reports': len(interruptions),
        }
    return stats
