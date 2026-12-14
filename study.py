"""Opt-in comparisons of two work routines. Only explicit reports count."""
import datetime as dt
import secrets
import sqlite3
import statistics
import time
import uuid


ROUTINES = ('Usual routine', 'Focusdesk')
OUTCOMES = ('Done on time', 'Finished later', 'Progress', 'Blocked', "Didn't start")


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
            UNIQUE(pair, routine)
        )
    """)


def plan_pair(db, dates, tasks, clock, minutes, profile, now=None):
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

    pair = uuid.uuid4().hex
    focus_idx = secrets.randbelow(2)
    try:
        with db:
            for idx, start in enumerate(starts):
                planned = int(start.timestamp())
                wid = db.execute(
                    """INSERT INTO work_items(task,profile,created,updated,source)
                       VALUES(?,?,?,?,'study')""", (tasks[idx].strip(), profile, stamp, stamp)
                ).lastrowid
                db.execute(
                    """INSERT INTO study_days(work_id,pair,day,routine,planned,deadline)
                       VALUES(?,?,?,?,?,?)""",
                    (wid, pair, start.date().isoformat(), ROUTINES[int(idx == focus_idx)],
                     planned, planned + minutes * 60),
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
    cursor = db.execute("""
        SELECT d.*, w.task, w.first_work
        FROM study_days d JOIN work_items w ON w.id=d.work_id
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
