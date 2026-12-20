"""Academic courses, weekly class timetable, attendance, syllabus progress, and tasks."""
from collections import OrderedDict, defaultdict
from contextlib import nullcontext
import datetime as dt
import time

import goals
import worklog


SLOT_KINDS = ('Lecture', 'Lab', 'Tutorial', 'Seminar', 'Other')
ATTENDANCE_STATUSES = ('Present', 'Absent', 'Excused', 'Cancelled')
TOPIC_STATUSES = ('not_started', 'in_class', 'reviewed', 'mastered')
TOPIC_LABELS = {
    'not_started': 'Not started',
    'in_class': 'In class',
    'reviewed': 'Reviewed',
    'mastered': 'Mastered',
}
TOPIC_ICONS = {
    'not_started': '○',
    'in_class': '◐',
    'reviewed': '◑',
    'mastered': '●',
}
ASSESSMENT_KINDS = ('Quiz', 'Assignment', 'Midsem', 'Endsem', 'Project', 'Exam', 'Other')
DAY_NAMES = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
UNMARKED_LOOKBACK_DAYS = 14
IITB_SLOTS = OrderedDict([
    ('1', {'label': 'Slot 1', 'kind': 'Lecture', 'meetings': [(0, '08:30', '09:25'), (1, '09:30', '10:25'), (3, '10:35', '11:30')]}),
    ('2', {'label': 'Slot 2', 'kind': 'Lecture', 'meetings': [(0, '09:30', '10:25'), (1, '10:35', '11:30'), (3, '11:35', '12:30')]}),
    ('3', {'label': 'Slot 3', 'kind': 'Lecture', 'meetings': [(0, '10:35', '11:30'), (1, '11:35', '12:30'), (3, '08:30', '09:25')]}),
    ('4', {'label': 'Slot 4', 'kind': 'Lecture', 'meetings': [(0, '11:35', '12:30'), (1, '08:30', '09:25'), (3, '09:30', '10:25')]}),
    ('5', {'label': 'Slot 5', 'kind': 'Lecture', 'meetings': [(2, '09:30', '10:55'), (4, '09:30', '10:55')]}),
    ('6', {'label': 'Slot 6', 'kind': 'Lecture', 'meetings': [(2, '11:05', '12:30'), (4, '11:05', '12:30')]}),
    ('7', {'label': 'Slot 7', 'kind': 'Lecture', 'meetings': [(2, '08:30', '09:25'), (4, '08:30', '09:25')]}),
    ('8', {'label': 'Slot 8', 'kind': 'Lecture', 'meetings': [(0, '14:00', '15:25'), (3, '14:00', '15:25')]}),
    ('9', {'label': 'Slot 9', 'kind': 'Lecture', 'meetings': [(0, '15:30', '16:55'), (3, '15:30', '16:55')]}),
    ('10', {'label': 'Slot 10', 'kind': 'Lecture', 'meetings': [(1, '14:00', '15:25'), (4, '14:00', '15:25')]}),
    ('11', {'label': 'Slot 11', 'kind': 'Lecture', 'meetings': [(1, '15:30', '16:55'), (4, '15:30', '16:55')]}),
    ('12', {'label': 'Slot 12', 'kind': 'Lecture', 'meetings': [(0, '17:30', '18:55'), (3, '17:30', '18:55')]}),
    ('13', {'label': 'Slot 13', 'kind': 'Lecture', 'meetings': [(0, '19:00', '20:25'), (3, '19:00', '20:25')]}),
    ('14', {'label': 'Slot 14', 'kind': 'Lecture', 'meetings': [(1, '17:30', '18:55'), (4, '17:30', '18:55')]}),
    ('15', {'label': 'Slot 15', 'kind': 'Lecture', 'meetings': [(1, '19:00', '20:25'), (4, '19:00', '20:25')]}),
    ('X', {'label': 'Slot X', 'kind': 'Lecture', 'meetings': [(2, '14:00', '16:55')]}),
    ('L1', {'label': 'Lab L1', 'kind': 'Lab', 'meetings': [(0, '14:00', '16:55')]}),
    ('L2', {'label': 'Lab L2', 'kind': 'Lab', 'meetings': [(1, '14:00', '16:55')]}),
    ('L3', {'label': 'Lab L3', 'kind': 'Lab', 'meetings': [(3, '14:00', '16:55')]}),
    ('L4', {'label': 'Lab L4', 'kind': 'Lab', 'meetings': [(4, '14:00', '16:55')]}),
    ('L5', {'label': 'Lab L5', 'kind': 'Lab', 'meetings': [(2, '09:30', '12:30')]}),
    ('L6', {'label': 'Lab L6', 'kind': 'Lab', 'meetings': [(4, '09:30', '12:30')]}),
])


def migrate(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
            name TEXT NOT NULL COLLATE NOCASE,
            term TEXT NOT NULL DEFAULT '',
            instructor TEXT NOT NULL DEFAULT '',
            room TEXT NOT NULL DEFAULT '',
            target_attendance INTEGER NOT NULL DEFAULT 75,
            start_day TEXT NOT NULL DEFAULT '',
            end_day TEXT NOT NULL DEFAULT '',
            goal_id INTEGER,
            resource TEXT NOT NULL DEFAULT '',
            slot_code TEXT NOT NULL DEFAULT '',
            created TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS class_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL REFERENCES courses(id),
            kind TEXT NOT NULL DEFAULT 'Lecture',
            weekday INTEGER NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            room TEXT NOT NULL DEFAULT '',
            effective_from TEXT NOT NULL DEFAULT '',
            effective_until TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            slot_code TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS class_slots_day ON class_slots(active, weekday);
        CREATE INDEX IF NOT EXISTS class_slots_course ON class_slots(course_id);
        CREATE TABLE IF NOT EXISTS class_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL REFERENCES courses(id),
            slot_id INTEGER,
            day TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'Lecture',
            room TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS class_overrides_day ON class_overrides(day);
        CREATE UNIQUE INDEX IF NOT EXISTS class_overrides_slot_day
            ON class_overrides(slot_id, day) WHERE slot_id IS NOT NULL;
        CREATE TABLE IF NOT EXISTS attendance_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL REFERENCES courses(id),
            slot_id INTEGER,
            override_id INTEGER,
            day TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'Lecture',
            status TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS attendance_course ON attendance_log(course_id, day);
        CREATE INDEX IF NOT EXISTS attendance_day ON attendance_log(day);
        CREATE TABLE IF NOT EXISTS course_topics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL REFERENCES courses(id),
            position INTEGER NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'not_started',
            resource TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS course_topics_course ON course_topics(course_id, position);
        CREATE TABLE IF NOT EXISTS assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL REFERENCES courses(id),
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'Exam',
            due_day TEXT NOT NULL DEFAULT '',
            due_time TEXT NOT NULL DEFAULT '',
            weight REAL,
            max_score REAL,
            score REAL,
            work_id INTEGER,
            notes TEXT NOT NULL DEFAULT '',
            created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS assessments_course ON assessments(course_id, due_day);
    """)
    for table in ('courses', 'class_slots'):
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        if 'slot_code' not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN slot_code TEXT NOT NULL DEFAULT ''")
    db.commit()


def _parse_clock(text):
    value = (text or '').strip()
    parsed = dt.datetime.strptime(value, '%H:%M')
    return parsed.strftime('%H:%M')


def _to_minutes(clock):
    hour, minute = map(int, clock.split(':'))
    return hour * 60 + minute


def _parse_day(text):
    value = (text or '').strip()
    if not value:
        return ''
    return dt.date.fromisoformat(value).isoformat()


def course_label(course):
    code = (course.get('code') or '').strip()
    name = (course.get('name') or '').strip()
    if code and name and code.casefold() != name.casefold():
        return f'{code} · {name}'
    return name or code


def short_course(course):
    return (course.get('code') or '').strip() or (course.get('name') or '').strip()


def all_courses(db, include_archived=True):
    where = '' if include_archived else 'WHERE archived=0'
    return worklog.rows(
        db,
        f'SELECT * FROM courses {where} ORDER BY archived, coalesce(nullif(code,\'\'), name) COLLATE NOCASE, name COLLATE NOCASE',
    )


def get_course(db, cid):
    if cid is None:
        return None
    found = worklog.rows(db, 'SELECT * FROM courses WHERE id=?', (cid,))
    return found[0] if found else None


def save_course(
    db,
    name,
    code='',
    term='',
    instructor='',
    room='',
    target_attendance=75,
    start_day='',
    end_day='',
    goal_id=None,
    resource='',
    cid=None,
    today=None,
    slot_code=None,
    *, commit=True,
):
    name, code, term, instructor, room, resource = (
        (v or '').strip() for v in (name, code, term, instructor, room, resource)
    )
    today = today or dt.date.today()
    if not name or len(name) > 80:
        raise ValueError('Give the course a name of up to 80 characters.')
    if len(code) > 24:
        raise ValueError('Keep the course code up to 24 characters.')
    if type(target_attendance) is not int or not 1 <= target_attendance <= 100:
        raise ValueError('Choose an attendance target from 1% to 100%.')
    if slot_code is not None and (not isinstance(slot_code, str) or (slot_code != '' and slot_code not in IITB_SLOTS)):
        raise ValueError('Choose a valid IITB timetable slot.')
    try:
        start_day = _parse_day(start_day)
        end_day = _parse_day(end_day)
    except ValueError as exc:
        raise ValueError('Use YYYY-MM-DD for start and end dates.') from exc
    if start_day and end_day and end_day < start_day:
        raise ValueError('Choose an end date on or after the start date.')
    if resource:
        worklog.resource_uri(resource)
    if goal_id is not None and not goals.get(db, goal_id):
        raise ValueError('Choose an existing study goal.')
    if code and db.execute('SELECT id FROM courses WHERE code=? AND id!=?', (code, cid or 0)).fetchone():
        raise ValueError('A course with this code already exists.')
    if not code and db.execute(
        "SELECT id FROM courses WHERE code='' AND name=? AND id!=?", (name, cid or 0)
    ).fetchone():
        raise ValueError('A course with this name already exists.')
    values = (code, name, term, instructor, room, target_attendance, start_day, end_day, goal_id, resource)
    with db if commit else nullcontext():
        if cid is None:
            return db.execute(
                """INSERT INTO courses
                   (code, name, term, instructor, room, target_attendance, start_day, end_day, goal_id, resource, slot_code, created)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (*values, '' if slot_code is None else slot_code, today.isoformat()),
            ).lastrowid
        if slot_code is None:
            db.execute(
                """UPDATE courses SET code=?, name=?, term=?, instructor=?, room=?, target_attendance=?,
                                      start_day=?, end_day=?, goal_id=?, resource=? WHERE id=?""",
                (*values, cid),
            )
        else:
            db.execute(
                """UPDATE courses SET code=?, name=?, term=?, instructor=?, room=?, target_attendance=?,
                                      start_day=?, end_day=?, goal_id=?, resource=?, slot_code=? WHERE id=?""",
                (*values, slot_code, cid),
            )
        return cid


def archive_course(db, cid, archived=True):
    with db:
        db.execute('UPDATE courses SET archived=? WHERE id=?', (int(bool(archived)), cid))


def delete_course(db, cid):
    with db:
        db.execute('UPDATE work_items SET course_id=NULL WHERE course_id=?', (cid,))
        for table in ('attendance_log', 'class_overrides', 'class_slots', 'course_topics', 'assessments'):
            db.execute(f'DELETE FROM {table} WHERE course_id=?', (cid,))
        db.execute('DELETE FROM courses WHERE id=?', (cid,))


def ensure_course_goal(db, cid, weekly_minutes=180, today=None):
    course = get_course(db, cid)
    if not course:
        raise ValueError('Course no longer exists.')
    if course['goal_id'] and goals.get(db, course['goal_id']):
        return course['goal_id']
    base_name = short_course(course)[:70]
    candidate = base_name
    if db.execute('SELECT 1 FROM goals WHERE name=?', (candidate,)).fetchone():
        candidate = f'{base_name[:56]} (Study)'
    action = f'Review notes for {short_course(course)}'
    gid = goals.save(
        db,
        candidate,
        'weekly',
        'minutes',
        weekly_minutes,
        weekdays='0123456',
        action=action,
        until_day=course['end_day'],
        today=today,
    )
    with db:
        db.execute('UPDATE courses SET goal_id=? WHERE id=?', (gid, cid))
        db.execute('UPDATE work_items SET goal_id=? WHERE course_id=? AND goal_id IS NULL', (gid, cid))
    return gid


def slot_summary(slot_code):
    """Return a human-readable weekly timing string for an IITB slot code, or '' if unknown."""
    info = IITB_SLOTS.get(slot_code or '')
    if not info:
        return ''
    meetings = info['meetings']
    times = {(start, end) for _, start, end in meetings}
    if len(times) == 1:
        start, end = meetings[0][1], meetings[0][2]
        days = ' & '.join(DAY_NAMES[w] for w, _, _ in meetings)
        return f'{days} · {start}–{end}'
    return ', '.join(f'{DAY_NAMES[w]} {start}–{end}' for w, start, end in meetings)


def slot_clashes(db, slot_code, exclude_course_id=None):
    """Return conflicting short course labels for active class_slots overlapping `slot_code`."""
    info = IITB_SLOTS.get(slot_code or '')
    if not info:
        return []
    candidate_meetings = [
        (weekday, _to_minutes(start), _to_minutes(end))
        for weekday, start, end in info['meetings']
    ]
    slots = worklog.rows(
        db,
        """SELECT s.course_id, s.weekday, s.start_time, s.end_time, s.slot_code,
                  c.code AS course_code, c.name AS course_name
           FROM class_slots s JOIN courses c ON c.id=s.course_id
           WHERE s.active=1 AND c.archived=0""",
    )
    clashing = {}
    for s in slots:
        cid = s['course_id']
        if exclude_course_id is not None and cid == exclude_course_id:
            continue
        s_start = _to_minutes(s['start_time'])
        s_end = _to_minutes(s['end_time'])
        if not any(
            w == s['weekday'] and m_start < s_end and s_start < m_end
            for w, m_start, m_end in candidate_meetings
        ):
            continue
        short = short_course({'code': s['course_code'], 'name': s['course_name']})
        sc = s['slot_code'] or ''
        if sc:
            slot_lbl = IITB_SLOTS[sc]['label'] if sc in IITB_SLOTS else f'Slot {sc}'
            text = f'{short} ({slot_lbl})'
        else:
            text = short
        if cid not in clashing or (sc and '(' not in clashing[cid][1]):
            clashing[cid] = (short.casefold(), text)
    return [lbl for _, (_, lbl) in sorted(clashing.items(), key=lambda kv: (kv[1][0], kv[0]))]


def apply_iitb_slot(db, course_id, slot_code, room=''):
    """Assign an IITB slot to a course and replace only its auto-generated class_slots."""
    course = get_course(db, course_id)
    if not course:
        raise ValueError('Choose an existing course.')
    if not isinstance(slot_code, str) or (slot_code != '' and slot_code not in IITB_SLOTS):
        raise ValueError('Choose a valid IITB timetable slot.')
    resolved_room = (room or '').strip() or (course['room'] or '').strip()
    created = []
    with db:
        db.execute('UPDATE courses SET slot_code=? WHERE id=?', (slot_code, course_id))
        old_ids = [
            r[0]
            for r in db.execute(
                "SELECT id FROM class_slots WHERE course_id=? AND slot_code!=''",
                (course_id,),
            )
        ]
        if old_ids:
            placeholders = ','.join('?' * len(old_ids))
            db.execute(f'UPDATE attendance_log SET slot_id=NULL WHERE slot_id IN ({placeholders})', old_ids)
            db.execute(f'DELETE FROM class_overrides WHERE slot_id IN ({placeholders})', old_ids)
            db.execute(f'DELETE FROM class_slots WHERE id IN ({placeholders})', old_ids)
        if slot_code:
            info = IITB_SLOTS[slot_code]
            for weekday, start_time, end_time in info['meetings']:
                sid = db.execute(
                    """INSERT INTO class_slots
                       (course_id, kind, weekday, start_time, end_time, room, effective_from, effective_until, active, slot_code)
                       VALUES (?,?,?,?,?,?,'','',1,?)""",
                    (course_id, info['kind'], weekday, start_time, end_time, resolved_room, slot_code),
                ).lastrowid
                created.append(sid)
    return created


def list_slots(db, course_id=None, include_inactive=False):
    clauses = []
    params = []
    if course_id is not None:
        clauses.append('s.course_id=?')
        params.append(course_id)
    if not include_inactive:
        clauses.append('s.active=1 AND c.archived=0')
    where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
    return worklog.rows(
        db,
        f"""SELECT s.*, c.code AS course_code, c.name AS course_name, c.room AS course_room, c.slot_code AS course_slot_code
            FROM class_slots s JOIN courses c ON c.id=s.course_id
            {where}
            ORDER BY s.weekday, s.start_time, s.end_time, c.code COLLATE NOCASE, c.name COLLATE NOCASE""",
        params,
    )


def get_slot(db, sid):
    found = worklog.rows(db, 'SELECT * FROM class_slots WHERE id=?', (sid,))
    return found[0] if found else None


def save_slot(
    db,
    course_id,
    weekday,
    start_time,
    end_time,
    kind='Lecture',
    room='',
    effective_from='',
    effective_until='',
    active=True,
    sid=None,
    *, commit=True,
):
    if not get_course(db, course_id):
        raise ValueError('Choose an existing course.')
    if type(weekday) is not int or not 0 <= weekday <= 6:
        raise ValueError('Choose a weekday from Monday to Sunday.')
    if kind not in SLOT_KINDS:
        raise ValueError('Choose a valid class type.')
    try:
        start_time = _parse_clock(start_time)
        end_time = _parse_clock(end_time)
    except ValueError as exc:
        raise ValueError('Use HH:MM for start and end times.') from exc
    if end_time <= start_time:
        raise ValueError('End time must be after start time.')
    try:
        effective_from = _parse_day(effective_from)
        effective_until = _parse_day(effective_until)
    except ValueError as exc:
        raise ValueError('Use YYYY-MM-DD for effective dates.') from exc
    if effective_from and effective_until and effective_until < effective_from:
        raise ValueError('Effective end date must be on or after start date.')
    room = (room or '').strip()
    values = (course_id, kind, weekday, start_time, end_time, room, effective_from, effective_until, int(bool(active)))
    with db if commit else nullcontext():
        if sid is None:
            return db.execute(
                """INSERT INTO class_slots
                   (course_id, kind, weekday, start_time, end_time, room, effective_from, effective_until, active)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                values,
            ).lastrowid
        db.execute(
            """UPDATE class_slots SET course_id=?, kind=?, weekday=?, start_time=?, end_time=?,
                                      room=?, effective_from=?, effective_until=?, active=? WHERE id=?""",
            (*values, sid),
        )
        return sid


def remove_slot(db, sid):
    with db:
        db.execute('UPDATE attendance_log SET slot_id=NULL WHERE slot_id=?', (sid,))
        db.execute('DELETE FROM class_overrides WHERE slot_id=?', (sid,))
        db.execute('DELETE FROM class_slots WHERE id=?', (sid,))


def add_extra_class(db, course_id, day, start_time, end_time, kind='Lecture', room='', note=''):
    if not get_course(db, course_id):
        raise ValueError('Choose an existing course.')
    if kind not in SLOT_KINDS:
        raise ValueError('Choose a valid class type.')
    try:
        day = _parse_day(day)
        start_time = _parse_clock(start_time)
        end_time = _parse_clock(end_time)
    except ValueError as exc:
        raise ValueError('Use YYYY-MM-DD for the date and HH:MM for times.') from exc
    if not day:
        raise ValueError('Enter the class date.')
    if end_time <= start_time:
        raise ValueError('End time must be after start time.')
    with db:
        return db.execute(
            """INSERT INTO class_overrides
               (course_id, slot_id, day, start_time, end_time, kind, room, status, note)
               VALUES (?,NULL,?,?,?,?,?,'extra',?)""",
            (course_id, day, start_time, end_time, kind, (room or '').strip(), (note or '').strip()),
        ).lastrowid


def remove_override(db, override_id):
    with db:
        db.execute('UPDATE attendance_log SET override_id=NULL WHERE override_id=?', (override_id,))
        db.execute('DELETE FROM class_overrides WHERE id=?', (override_id,))


def _find_attendance_row(db, course_id, day_str, start_time, kind, slot_id=None, override_id=None):
    if slot_id is not None:
        row = db.execute('SELECT id FROM attendance_log WHERE slot_id=? AND day=?', (slot_id, day_str)).fetchone()
        if row:
            return row[0]
        row = db.execute(
            """SELECT id FROM attendance_log
               WHERE course_id=? AND day=? AND start_time=? AND kind=?
                 AND slot_id IS NULL AND override_id IS NULL""",
            (course_id, day_str, start_time, kind),
        ).fetchone()
        return row[0] if row else None
    if override_id is not None:
        row = db.execute(
            'SELECT id FROM attendance_log WHERE override_id=? AND day=?', (override_id, day_str)
        ).fetchone()
        if row:
            return row[0]
        row = db.execute(
            """SELECT id FROM attendance_log
               WHERE course_id=? AND day=? AND start_time=? AND kind=?
                 AND slot_id IS NULL AND override_id IS NULL""",
            (course_id, day_str, start_time, kind),
        ).fetchone()
        return row[0] if row else None
    row = db.execute(
        """SELECT id FROM attendance_log
           WHERE course_id=? AND day=? AND start_time=? AND kind=?
           ORDER BY (slot_id IS NULL AND override_id IS NULL) DESC, id ASC""",
        (course_id, day_str, start_time, kind),
    ).fetchone()
    return row[0] if row else None


def mark_attendance(
    db,
    course_id,
    day,
    start_time,
    end_time,
    kind='Lecture',
    status='Present',
    note='',
    slot_id=None,
    override_id=None,
    now=None,
):
    if not get_course(db, course_id):
        raise ValueError('Choose an existing course.')
    if status not in ATTENDANCE_STATUSES:
        raise ValueError('Choose a valid attendance status.')
    if kind not in SLOT_KINDS:
        raise ValueError('Choose a valid class type.')
    try:
        day_str = _parse_day(day)
        start_time = _parse_clock(start_time)
        end_time = _parse_clock(end_time)
    except ValueError as exc:
        raise ValueError('Use YYYY-MM-DD for the date and HH:MM for times.') from exc
    if not day_str:
        raise ValueError('Enter a valid date.')
    stamp = int(time.time() if now is None else now)
    note = (note or '').strip()
    existing_id = _find_attendance_row(db, course_id, day_str, start_time, kind, slot_id, override_id)
    with db:
        if existing_id is not None:
            db.execute(
                """UPDATE attendance_log
                   SET course_id=?, slot_id=?, override_id=?, day=?, start_time=?, end_time=?,
                       kind=?, status=?, note=?, updated=?
                   WHERE id=?""",
                (course_id, slot_id, override_id, day_str, start_time, end_time, kind, status, note, stamp, existing_id),
            )
        else:
            existing_id = db.execute(
                """INSERT INTO attendance_log
                   (course_id, slot_id, override_id, day, start_time, end_time, kind, status, note, updated)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (course_id, slot_id, override_id, day_str, start_time, end_time, kind, status, note, stamp),
            ).lastrowid
        if slot_id is not None:
            if status == 'Cancelled':
                db.execute(
                    """INSERT INTO class_overrides
                       (course_id, slot_id, day, start_time, end_time, kind, room, status, note)
                       VALUES (?,?,?,?,?,?,'','cancelled',?)
                       ON CONFLICT(slot_id, day) WHERE slot_id IS NOT NULL
                       DO UPDATE SET status='cancelled', note=excluded.note""",
                    (course_id, slot_id, day_str, start_time, end_time, kind, note),
                )
            else:
                db.execute(
                    "DELETE FROM class_overrides WHERE slot_id=? AND day=? AND status='cancelled'",
                    (slot_id, day_str),
                )
    return existing_id


def clear_attendance(db, course_id, day, start_time, kind='Lecture', slot_id=None, override_id=None):
    day_str = _parse_day(day)
    with db:
        rid = _find_attendance_row(db, course_id, day_str, start_time, kind, slot_id, override_id)
        if rid is not None:
            db.execute('DELETE FROM attendance_log WHERE id=?', (rid,))
        if slot_id is not None:
            db.execute(
                "DELETE FROM class_overrides WHERE slot_id=? AND day=? AND status='cancelled'",
                (slot_id, day_str),
            )


def cancel_occurrence(db, course_id, day, start_time, end_time, kind='Lecture', slot_id=None, override_id=None, note=''):
    if override_id is not None and slot_id is None:
        return mark_attendance(
            db, course_id, day, start_time, end_time, kind=kind, status='Cancelled', note=note, override_id=override_id
        )
    return mark_attendance(
        db, course_id, day, start_time, end_time, kind=kind, status='Cancelled', note=note, slot_id=slot_id
    )


def restore_occurrence(db, course_id, day, start_time, kind='Lecture', slot_id=None, override_id=None):
    clear_attendance(db, course_id, day, start_time, kind=kind, slot_id=slot_id, override_id=override_id)


def cancel_day(db, day, note='Holiday'):
    day_obj = dt.date.fromisoformat(day) if isinstance(day, str) else day
    classes = day_classes(db, day_obj, include_cancelled=False)
    count = 0
    for occ in classes:
        if occ['attendance_status'] or occ['attendance_note']:
            continue
        cancel_occurrence(
            db,
            occ['course_id'],
            day_obj.isoformat(),
            occ['start_time'],
            occ['end_time'],
            kind=occ['kind'],
            slot_id=occ['slot_id'],
            override_id=occ['override_id'],
            note=note,
        )
        count += 1
    return count


def occurrence_key(occ):
    return (
        occ['day'],
        occ['course_id'],
        occ.get('slot_id'),
        occ.get('override_id'),
        occ['start_time'],
        occ['kind'],
    )


def _occurrence_recency(occ):
    return (
        occ['day'],
        occ.get('end_min', _to_minutes(occ['end_time'])),
        occ.get('start_min', _to_minutes(occ['start_time'])),
        occ.get('slot_id') or 0,
        occ.get('override_id') or 0,
        occ.get('kind', ''),
    )


def day_classes(db, day, now=None, include_cancelled=True):
    day_obj = dt.date.fromisoformat(day) if isinstance(day, str) else day
    day_str = day_obj.isoformat()
    ref_now = now or dt.datetime.now()
    ref_stamp = ref_now.timestamp()
    slots = worklog.rows(
        db,
        """SELECT s.id AS slot_id, s.course_id, s.kind, s.start_time, s.end_time,
                  coalesce(nullif(s.slot_code,''), c.slot_code) AS slot_code,
                  coalesce(nullif(s.room,''), c.room) AS room,
                  c.code AS course_code, c.name AS course_name, c.goal_id, c.resource
           FROM class_slots s JOIN courses c ON c.id=s.course_id
           WHERE s.active=1 AND c.archived=0 AND s.weekday=?
             AND (c.start_day='' OR c.start_day<=?)
             AND (c.end_day='' OR c.end_day>=?)
             AND (s.effective_from='' OR s.effective_from<=?)
             AND (s.effective_until='' OR s.effective_until>=?)""",
        (day_obj.weekday(), day_str, day_str, day_str, day_str),
    )
    overrides = worklog.rows(
        db,
        """SELECT o.*, c.code AS course_code, c.name AS course_name, c.goal_id, c.resource,
                  c.room AS course_room, c.slot_code AS course_slot_code
           FROM class_overrides o JOIN courses c ON c.id=o.course_id
           WHERE o.day=? AND c.archived=0""",
        (day_str,),
    )
    cancelled_slots = {o['slot_id']: o for o in overrides if o['slot_id'] is not None and o['status'] == 'cancelled'}
    logs = worklog.rows(db, 'SELECT * FROM attendance_log WHERE day=?', (day_str,))
    by_slot = {r['slot_id']: r for r in logs if r['slot_id'] is not None}
    by_ovr = {r['override_id']: r for r in logs if r['override_id'] is not None}
    by_tuple = {
        (r['course_id'], r['start_time'], r['kind']): r
        for r in logs
        if r['slot_id'] is None and r['override_id'] is None
    }

    items = []
    for s in slots:
        ovr = cancelled_slots.get(s['slot_id'])
        att = by_slot.get(s['slot_id']) or by_tuple.get((s['course_id'], s['start_time'], s['kind']))
        is_cancelled = bool(ovr) or bool(att and att['status'] == 'Cancelled')
        if is_cancelled and not include_cancelled:
            continue
        start_dt = dt.datetime.combine(day_obj, dt.time.fromisoformat(s['start_time']))
        end_dt = dt.datetime.combine(day_obj, dt.time.fromisoformat(s['end_time']))
        items.append({
            'course_id': s['course_id'],
            'course_code': s['course_code'],
            'course_name': s['course_name'],
            'goal_id': s['goal_id'],
            'resource': s['resource'],
            'slot_id': s['slot_id'],
            'override_id': None,
            'slot_code': s['slot_code'] or '',
            'extra': False,
            'day': day_str,
            'kind': s['kind'],
            'start_time': s['start_time'],
            'end_time': s['end_time'],
            'start_min': _to_minutes(s['start_time']),
            'end_min': _to_minutes(s['end_time']),
            'start_ts': int(start_dt.timestamp()),
            'end_ts': int(end_dt.timestamp()),
            'room': s['room'],
            'cancelled': is_cancelled,
            'cancel_note': (ovr['note'] if ovr else '') or (att['note'] if is_cancelled and att else ''),
            'attendance_status': att['status'] if att else ('Cancelled' if is_cancelled else ''),
            'attendance_note': att['note'] if att else '',
        })
    for o in overrides:
        if o['status'] != 'extra':
            continue
        att = by_ovr.get(o['id']) or by_tuple.get((o['course_id'], o['start_time'], o['kind']))
        is_cancelled = bool(att and att['status'] == 'Cancelled')
        if is_cancelled and not include_cancelled:
            continue
        start_dt = dt.datetime.combine(day_obj, dt.time.fromisoformat(o['start_time']))
        end_dt = dt.datetime.combine(day_obj, dt.time.fromisoformat(o['end_time']))
        items.append({
            'course_id': o['course_id'],
            'course_code': o['course_code'],
            'course_name': o['course_name'],
            'goal_id': o['goal_id'],
            'resource': o['resource'],
            'slot_id': None,
            'override_id': o['id'],
            'slot_code': o['course_slot_code'] or '',
            'extra': True,
            'day': day_str,
            'kind': o['kind'],
            'start_time': o['start_time'],
            'end_time': o['end_time'],
            'start_min': _to_minutes(o['start_time']),
            'end_min': _to_minutes(o['end_time']),
            'start_ts': int(start_dt.timestamp()),
            'end_ts': int(end_dt.timestamp()),
            'room': o['room'] or o['course_room'],
            'cancelled': is_cancelled,
            'cancel_note': att['note'] if is_cancelled and att else '',
            'attendance_status': att['status'] if att else '',
            'attendance_note': att['note'] if att else o['note'],
        })
    items.sort(key=lambda r: (r['start_min'], r['end_min'], r['course_code'].casefold(), r['course_name'].casefold()))
    active_items = [r for r in items if not r['cancelled']]
    for idx, occ in enumerate(items):
        if occ['cancelled']:
            occ['state'] = 'cancelled'
        elif ref_stamp < occ['start_ts']:
            occ['state'] = 'upcoming'
        elif ref_stamp < occ['end_ts']:
            occ['state'] = 'ongoing'
        else:
            occ['state'] = 'ended'
        occ['conflict'] = (not occ['cancelled']) and any(
            other is not occ and other['start_min'] < occ['end_min'] and occ['start_min'] < other['end_min']
            for other in active_items
        )
        occ['label'] = short_course({'code': occ['course_code'], 'name': occ['course_name']})
    return items


def week_schedule(db, ref_day=None, now=None):
    ref_day = ref_day or dt.date.today()
    monday = ref_day - dt.timedelta(days=ref_day.weekday())
    return [(monday + dt.timedelta(days=i), day_classes(db, monday + dt.timedelta(days=i), now=now)) for i in range(7)]


_TIMETABLE_BANDS = (
    ('m0', '08:30–09:25', '08:30', '09:25', 'band', False),
    ('m1', '09:30–10:55', '09:30', '10:55', 'band', True),
    ('m1b', '10:35–11:30', '10:35', '11:30', 'band', False),
    ('m2', '11:05–12:30', '11:05', '12:30', 'band', True),
    ('lunch', '12:30–14:00', '12:30', '14:00', 'lunch', True),
    ('a1', '14:00–15:25', '14:00', '15:25', 'band', True),
    ('a2', '15:30–16:55', '15:30', '16:55', 'band', True),
    ('e1', '17:30–18:55', '17:30', '18:55', 'band', False),
    ('e2', '19:00–20:25', '19:00', '20:25', 'band', False),
)


def _band_for_start(start_min):
    if start_min < 570:
        return 'm0'
    if start_min < 630:
        return 'm1'
    if start_min < 665:
        return 'm1b'
    if start_min < 750:
        return 'm2'
    if start_min < 925:
        return 'a1'
    if start_min < 1035:
        return 'a2'
    if start_min < 1135:
        return 'e1'
    return 'e2'


def timetable_grid(db, ref_day=None, now=None):
    """Build a time-aligned weekly timetable grid with lunch band and multi-band lab spans."""
    week = week_schedule(db, ref_day=ref_day, now=now)
    show_days = 7 if any(classes for _, classes in week[5:]) else 5
    days = [day_obj for day_obj, _ in week[:show_days]]

    rows_by_key = {}
    ordered_rows = []
    for key, lbl, start, end, kind, always in _TIMETABLE_BANDS:
        row = {
            'key': key,
            'label': lbl,
            'start': start,
            'end': end,
            'kind': kind,
            'always': always,
            'cells': {i: [] for i in range(show_days)},
        }
        rows_by_key[key] = row
        ordered_rows.append(row)

    for day_idx, (_, classes) in enumerate(week[:show_days]):
        for occ in classes:
            start_min = occ['start_min'] if 'start_min' in occ else _to_minutes(occ['start_time'])
            band_key = _band_for_start(start_min)
            item = dict(occ)
            item['rowspan'] = 1
            rows_by_key[band_key]['cells'][day_idx].append(item)

    has_m1b = any(rows_by_key['m1b']['cells'].values())
    for day_idx in range(show_days):
        for item in rows_by_key['a1']['cells'][day_idx]:
            end_min = item['end_min'] if 'end_min' in item else _to_minutes(item['end_time'])
            if end_min >= 975 and not rows_by_key['a2']['cells'][day_idx]:
                item['rowspan'] = 2
        if not has_m1b:
            for item in rows_by_key['m1']['cells'][day_idx]:
                end_min = item['end_min'] if 'end_min' in item else _to_minutes(item['end_time'])
                if end_min >= 720 and not rows_by_key['m2']['cells'][day_idx]:
                    item['rowspan'] = 2

    visible_rows = [
        {k: row[k] for k in ('key', 'label', 'start', 'end', 'kind', 'cells')}
        for row in ordered_rows
        if row['always'] or any(row['cells'].values())
    ]
    return {'days': days, 'rows': visible_rows}


def class_blocks(db, day, gap_minutes=15):
    """Group simultaneous, overlapping, or back-to-back non-cancelled classes into contiguous stretches."""
    day_obj = dt.date.fromisoformat(day) if isinstance(day, str) else day
    classes = day_classes(db, day_obj, include_cancelled=False)
    blocks = []
    for occ in classes:
        if blocks and occ['start_min'] <= blocks[-1]['end_min'] + gap_minutes:
            cur = blocks[-1]
            cur['classes'].append(occ)
            if occ['end_min'] > cur['end_min']:
                cur['end_min'] = occ['end_min']
                cur['end_time'] = occ['end_time']
                cur['end_ts'] = occ['end_ts']
        else:
            blocks.append({
                'day': day_obj.isoformat(),
                'block_key': f"classblock/{day_obj.isoformat()}/{occ['start_time']}",
                'start_time': occ['start_time'],
                'end_time': occ['end_time'],
                'start_min': occ['start_min'],
                'end_min': occ['end_min'],
                'start_ts': occ['start_ts'],
                'end_ts': occ['end_ts'],
                'classes': [occ],
            })
    for block in blocks:
        parts = []
        for occ in block['classes']:
            line = f"{occ['label']} {occ['kind']} ({occ['start_time']}–{occ['end_time']})"
            if occ['room']:
                line += f" · {occ['room']}"
            parts.append(line)
        block['summary'] = '\n'.join(parts)
    return blocks


def active_classes(db, now=None, gap_minutes=15):
    """Return non-cancelled classes in an active stretch covering `now`."""
    now = now or dt.datetime.now()
    stamp = now.timestamp()
    for block in class_blocks(db, now.date(), gap_minutes=gap_minutes):
        if block['start_ts'] <= stamp < block['end_ts']:
            return block['classes']
    return []


def in_class_at(db, when, gap_minutes=15):
    stamp = when.timestamp()
    for block in class_blocks(db, when.date(), gap_minutes=gap_minutes):
        if block['start_ts'] <= stamp < block['end_ts']:
            return True
    return False


def next_class_today(db, now=None):
    now = now or dt.datetime.now()
    stamp = now.timestamp()
    upcoming = [occ for occ in day_classes(db, now.date(), now=now, include_cancelled=False) if occ['start_ts'] > stamp]
    return upcoming[0] if upcoming else None


_FOCUS_DURATIONS = (360, 300, 240, 180, 120, 90, 60, 45, 30, 25, 15, 10)


CLASS_BUFFER_MINUTES = 10
MEAL_WINDOWS = (
    ('Lunch', dt.time(12, 30), dt.time(14)),
    ('Snacks', dt.time(17), dt.time(17, 30)),
)


def meal_windows(settings=None):
    if settings is None:
        return MEAL_WINDOWS
    windows = []
    if not isinstance(settings, dict) or set(settings) != {'Lunch', 'Snacks'}:
        raise ValueError('Check the lunch and snack settings.')
    for name, span in settings.items():
        if span is None:
            continue
        try:
            if not isinstance(span, list) or len(span) != 2:
                raise ValueError
            start, end = (dt.datetime.strptime(t, '%H:%M').time() for t in span)
        except (TypeError, ValueError):
            raise ValueError(f'{name} needs a start and end time in HH:MM.') from None
        if start >= end:
            raise ValueError(f'{name} must end later on the same day.')
        windows.append((name, start, end))
    windows.sort(key=lambda span: span[1])
    if len(windows) == 2 and windows[0][2] > windows[1][1]:
        raise ValueError('Lunch and snacks overlap. Change one time or turn it off.')
    return windows


def suggestion_window(db, now=None, meals=None):
    """Respect meal breaks even on days without classes. Manual timers remain available."""
    return free_focus_window(db, now, reserve_meals=True, meals=meals)


def free_focus_window(db, now=None, buffer_minutes=CLASS_BUFFER_MINUTES, *, reserve_meals=False, meals=None):
    """Return active class info or the next free focus window today before class or lunch."""
    now_dt = _coerce_datetime(now)
    now_ts = now_dt.timestamp()
    blocks = class_blocks(db, now_dt.date())

    for block in blocks:
        if block['start_ts'] <= now_ts < block['end_ts']:
            active = [o for o in block['classes'] if o['start_ts'] <= now_ts < o['end_ts']]
            active_label = ', '.join(dict.fromkeys(o['label'] for o in (active or block['classes'])))
            return {
                'in_class': True,
                'label': active_label,
                'ends_at': block['end_time'],
                'available_minutes': 0,
                'suggested_minutes': 0,
            }

    next_block = next((b for b in blocks if b['start_ts'] > now_ts), None)
    boundary_ts = next_block['start_ts'] if next_block else None
    if next_block:
        first = [o for o in next_block['classes'] if o['start_min'] == next_block['start_min']]
        next_label = ', '.join(dict.fromkeys(o['label'] for o in (first or next_block['classes'])))
        next_time = next_block['start_time']
    elif not reserve_meals:
        return None

    is_lunch = False
    boundary = 'class'
    windows = meal_windows(meals)
    if not reserve_meals:
        windows = [span for span in windows if span[0] == 'Lunch']
    for label, start, end in windows:
        if reserve_meals and start <= now_dt.time() < end:
            return {'in_class': False, 'in_meal': True, 'label': label, 'ends_at': end.strftime('%H:%M'),
                    'available_minutes': 0, 'suggested_minutes': 0}
        meal_ts = dt.datetime.combine(now_dt.date(), start).timestamp()
        if now_ts < meal_ts and (boundary_ts is None or meal_ts < boundary_ts):
            # A class immediately after a meal boundary still needs its travel buffer.
            if reserve_meals and boundary_ts and boundary_ts - buffer_minutes * 60 < meal_ts:
                break
            boundary_ts = meal_ts
            next_label, next_time = label, start.strftime('%H:%M')
            boundary = 'meal'
            is_lunch = label == 'Lunch'
            if reserve_meals:
                buffer_minutes = 0
            break
    if boundary_ts is None:
        return None

    gap_minutes = int((boundary_ts - now_ts) // 60)
    available_minutes = max(0, gap_minutes - max(0, int(buffer_minutes)))
    suggested_minutes = next((d for d in _FOCUS_DURATIONS if d <= available_minutes), 0)
    return {
        'in_class': False,
        'next_label': next_label,
        'next_time': next_time,
        'is_lunch': is_lunch,
        **({'boundary': boundary} if reserve_meals else {}),
        'gap_minutes': gap_minutes,
        'available_minutes': available_minutes,
        'suggested_minutes': suggested_minutes,
    }


def fit_focus_minutes(window, minutes):
    """Keep the chosen length when it fits, reserving bookings, meals and class travel time."""
    if not window:
        return minutes
    if window['in_class'] or window.get('in_booking') or window.get('in_meal') or not window['suggested_minutes']:
        return 0
    return minutes if minutes <= window['available_minutes'] else window['suggested_minutes']


def due_class_reminder(db, now=None, lead_minutes=30, gap_minutes=15):
    """Return one unnotified class block starting within `lead_minutes` from `now`."""
    if not lead_minutes or lead_minutes <= 0:
        return None
    now = now or dt.datetime.now()
    stamp = now.timestamp()
    lead_sec = lead_minutes * 60
    for block in class_blocks(db, now.date(), gap_minutes=gap_minutes):
        if block['start_ts'] - lead_sec <= stamp < block['start_ts']:
            if not db.execute('SELECT 1 FROM slots WHERE key=?', (block['block_key'],)).fetchone():
                return dict(block, minutes_until=max(1, int((block['start_ts'] - stamp + 59) // 60)))
    return None


def unmarked_classes(db, now=None, days_back=UNMARKED_LOOKBACK_DAYS):
    now = _coerce_datetime(now)
    today = now.date()
    stamp = now.timestamp()
    courses = {c['id']: c for c in all_courses(db, include_archived=False)}
    if not courses:
        return []
    out = []
    for offset in range(days_back + 1):
        day = today - dt.timedelta(days=offset)
        day_str = day.isoformat()
        for occ in day_classes(db, day, now=now, include_cancelled=False):
            course = courses.get(occ['course_id'])
            if not course:
                continue
            track_from = course['start_day'] or course['created']
            if day_str < track_from:
                continue
            if occ['end_ts'] <= stamp and not occ['attendance_status']:
                out.append(occ)
    return out


def _remaining_scheduled_classes(db, course, today, now_ts):
    if not course['end_day'] or course['end_day'] < today.isoformat():
        return None
    end = dt.date.fromisoformat(course['end_day'])
    if (end - today).days > 366:
        return None
    slots = list_slots(db, course_id=course['id'])
    by_weekday = defaultdict(list)
    for s in slots:
        by_weekday[s['weekday']].append(s)
    overrides = worklog.rows(
        db,
        """SELECT slot_id, day, status, start_time FROM class_overrides o
           WHERE course_id=? AND day>=? AND day<=?
             AND NOT EXISTS (SELECT 1 FROM attendance_log a
                             WHERE a.override_id=o.id AND a.status='Cancelled')""",
        (course['id'], today.isoformat(), course['end_day']),
    )
    cancelled = {(o['slot_id'], o['day']) for o in overrides if o['slot_id'] and o['status'] == 'cancelled'}
    extra_days = [o for o in overrides if o['status'] == 'extra']
    count = 0
    cur = max(today, dt.date.fromisoformat(course['start_day'])) if course['start_day'] else today
    while cur <= end:
        dstr = cur.isoformat()
        for s in by_weekday.get(cur.weekday(), ()):
            if (s['effective_from'] and dstr < s['effective_from']) or (
                s['effective_until'] and dstr > s['effective_until']
            ):
                continue
            if (s['id'], dstr) in cancelled:
                continue
            start_ts = int(dt.datetime.combine(cur, dt.time.fromisoformat(s['start_time'])).timestamp())
            if cur > today or start_ts > now_ts:
                count += 1
        cur += dt.timedelta(days=1)
    for o in extra_days:
        oday = dt.date.fromisoformat(o['day'])
        if oday > today:
            count += 1
        elif oday == today:
            start_ts = int(dt.datetime.combine(oday, dt.time.fromisoformat(o['start_time'])).timestamp())
            if start_ts > now_ts:
                count += 1
    return count


def attendance_stats(db, course_id, now=None, unmarked_count=None):
    course = get_course(db, course_id)
    if not course:
        return None
    now = _coerce_datetime(now)
    rows = worklog.rows(db, 'SELECT status FROM attendance_log WHERE course_id=?', (course_id,))
    attended = sum(r['status'] == 'Present' for r in rows)
    absent = sum(r['status'] == 'Absent' for r in rows)
    excused = sum(r['status'] == 'Excused' for r in rows)
    cancelled = sum(r['status'] == 'Cancelled' for r in rows)
    # Only Present (attended) counts toward the attendance goal.
    held = attended + absent + excused
    target = course['target_attendance']
    pct = (attended * 100.0 / held) if held else None
    met = held > 0 and attended * 100 >= target * held
    can_miss = None
    need_attend = None
    if held > 0:
        if met:
            can_miss = (attended * 100) // target - held
            need_attend = 0
        else:
            can_miss = 0
            if target < 100:
                num = target * held - 100 * attended
                den = 100 - target
                need_attend = (num + den - 1) // den
    if unmarked_count is None:
        unmarked_count = sum(
            1 for u in unmarked_classes(db, now=now, days_back=UNMARKED_LOOKBACK_DAYS) if u['course_id'] == course_id
        )
    remaining = _remaining_scheduled_classes(db, course, now.date(), now.timestamp())
    feasible = True
    if remaining is not None and need_attend is not None and need_attend > remaining:
        feasible = False
    elif remaining is not None and held > 0 and not met and need_attend is None and absent + excused > 0:
        feasible = False
    return {
        'attended': attended,
        'absent': absent,
        'excused': excused,
        'cancelled': cancelled,
        'held': held,
        'target': target,
        'percentage': pct,
        'met': met,
        'can_miss': can_miss,
        'need_attend': need_attend,
        'unmarked': unmarked_count,
        'remaining': remaining,
        'feasible': feasible,
    }


def list_topics(db, course_id):
    return worklog.rows(
        db,
        'SELECT * FROM course_topics WHERE course_id=? ORDER BY position ASC, id ASC',
        (course_id,),
    )


def unfinished_topics(db, course_id, limit=4):
    """Return up to `limit` topics for a course that are not yet finished."""
    if not course_id:
        return []
    items = [t for t in list_topics(db, course_id) if t.get('status') not in ('mastered', 'done')]
    return items[:limit] if limit is not None else items


def add_topic(db, course_id, title, resource='', status='not_started', now=None):
    if not get_course(db, course_id):
        raise ValueError('Choose an existing course.')
    cleaned = ' '.join((title or '').split())[:140]
    if not cleaned:
        raise ValueError('Enter a topic title.')
    if status not in TOPIC_STATUSES:
        raise ValueError('Choose a valid topic status.')
    resource = (resource or '').strip()
    if resource:
        worklog.resource_uri(resource)
    stamp = int(time.time() if now is None else now)
    pos = (db.execute('SELECT coalesce(max(position), 0) FROM course_topics WHERE course_id=?', (course_id,)).fetchone()[0] or 0) + 1
    with db:
        return db.execute(
            """INSERT INTO course_topics(course_id, position, title, status, resource, notes, updated)
               VALUES (?,?,?,?,?,'',?)""",
            (course_id, pos, cleaned, status, resource, stamp),
        ).lastrowid


def add_topics_bulk(db, course_id, text, now=None):
    if not get_course(db, course_id):
        raise ValueError('Choose an existing course.')
    lines = []
    for raw in (text or '').splitlines():
        item = raw.strip()
        if item.startswith(('- ', '* ')):
            item = item[2:].strip()
        item = ' '.join(item.split())[:140]
        if item:
            lines.append(item)
    if not lines:
        raise ValueError('Paste at least one topic line.')
    stamp = int(time.time() if now is None else now)
    pos = db.execute('SELECT coalesce(max(position), 0) FROM course_topics WHERE course_id=?', (course_id,)).fetchone()[0] or 0
    created = []
    with db:
        for idx, line in enumerate(lines, start=1):
            created.append(
                db.execute(
                    """INSERT INTO course_topics(course_id, position, title, status, resource, notes, updated)
                       VALUES (?,?,?,'not_started','','',?)""",
                    (course_id, pos + idx, line, stamp),
                ).lastrowid
            )
    return created


def set_topic_status(db, topic_id, status, notes=None, now=None):
    if status not in TOPIC_STATUSES:
        raise ValueError('Choose a valid topic status.')
    stamp = int(time.time() if now is None else now)
    with db:
        if notes is None:
            db.execute('UPDATE course_topics SET status=?, updated=? WHERE id=?', (status, stamp, topic_id))
        else:
            db.execute(
                'UPDATE course_topics SET status=?, notes=?, updated=? WHERE id=?',
                (status, notes.strip(), stamp, topic_id),
            )


def cycle_topic_status(db, topic_id, now=None):
    row = db.execute('SELECT status FROM course_topics WHERE id=?', (topic_id,)).fetchone()
    if not row:
        return None
    nxt = TOPIC_STATUSES[(TOPIC_STATUSES.index(row[0]) + 1) % len(TOPIC_STATUSES)]
    set_topic_status(db, topic_id, nxt, now=now)
    return nxt


def delete_topic(db, topic_id):
    with db:
        db.execute('DELETE FROM course_topics WHERE id=?', (topic_id,))


def topic_summary(topics):
    total = len(topics)
    covered = sum(t['status'] in ('in_class', 'reviewed', 'mastered') for t in topics)
    reviewed = sum(t['status'] in ('reviewed', 'mastered') for t in topics)
    mastered = sum(t['status'] == 'mastered' for t in topics)
    behind = max(0, covered - reviewed)
    next_topic = next((t for t in topics if t['status'] == 'in_class'), None) or next(
        (t for t in topics if t['status'] == 'not_started'), None
    )
    return {
        'total': total,
        'covered': covered,
        'reviewed': reviewed,
        'mastered': mastered,
        'behind': behind,
        'next_topic': next_topic,
    }


def list_assessments(db, course_id=None):
    where = 'WHERE a.course_id=?' if course_id is not None else ''
    params = (course_id,) if course_id is not None else ()
    return worklog.rows(
        db,
        f"""SELECT a.*, c.code AS course_code, c.name AS course_name, w.outcome AS work_outcome, w.due_at AS personal_due
            FROM assessments a
            JOIN courses c ON c.id=a.course_id
            LEFT JOIN work_items w ON w.id=a.work_id
            {where}
            ORDER BY CASE WHEN a.due_day='' THEN 1 ELSE 0 END, a.due_day, a.due_time, a.id""",
        params,
    )


def _assessment_timestamp(day, clock):
    if day:
        due = dt.datetime.combine(dt.date.fromisoformat(day), dt.time.fromisoformat(clock or '23:59'))
        return int(due.timestamp())
    return None


def effective_deadline(work, assessment=None):
    """Earlier personal or academic deadline, without overwriting either."""
    dates = [work.get('due_at'), work.get('deadline')]
    if assessment:
        dates.append(_assessment_timestamp(assessment.get('due_day'), assessment.get('due_time')))
    return min((stamp for stamp in dates if stamp is not None), default=None)


def save_assessment(
    db,
    course_id,
    title,
    kind='Exam',
    due_day='',
    due_time='',
    weight=None,
    max_score=None,
    score=None,
    notes='',
    aid=None,
    now=None,
    *, commit=True,
):
    if not get_course(db, course_id):
        raise ValueError('Choose an existing course.')
    title = ' '.join((title or '').split())[:100]
    if not title:
        raise ValueError('Enter an assessment title.')
    if kind not in ASSESSMENT_KINDS:
        raise ValueError('Choose a valid assessment type.')
    try:
        due_day = _parse_day(due_day)
        due_time = _parse_clock(due_time) if (due_time or '').strip() else ''
    except ValueError as exc:
        raise ValueError('Use YYYY-MM-DD for the date and HH:MM for the time.') from exc
    if due_time and not due_day:
        raise ValueError('Enter a due date with the time.')
    if weight is not None and not 0 <= weight <= 100:
        raise ValueError('Weightage must be between 0 and 100%.')
    if max_score is not None and max_score <= 0:
        raise ValueError('Max score must be greater than 0.')
    if score is not None and score < 0:
        raise ValueError('Score cannot be negative.')
    if score is not None and max_score is not None and score > max_score:
        raise ValueError('Score cannot exceed max score.')
    stamp = int(time.time() if now is None else now)
    notes = (notes or '').strip()
    values = (course_id, title, kind, due_day, due_time, weight, max_score, score, notes)
    with db if commit else nullcontext():
        if aid is None:
            return db.execute(
                """INSERT INTO assessments
                   (course_id, title, kind, due_day, due_time, weight, max_score, score, notes, created)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (*values, stamp),
            ).lastrowid
        # Follow a changed exam date only if the task still uses the
        # inherited deadline. Keep any earlier personal target intact.
        old = db.execute('SELECT work_id, due_day, due_time FROM assessments WHERE id=?', (aid,)).fetchone()
        if old and old[0] and (due_day, due_time) != old[1:]:
            db.execute('UPDATE work_items SET due_at=? WHERE id=? AND due_at IS ?',
                       (_assessment_timestamp(due_day, due_time), old[0], _assessment_timestamp(*old[1:])))
        db.execute(
            """UPDATE assessments SET course_id=?, title=?, kind=?, due_day=?, due_time=?,
                                      weight=?, max_score=?, score=?, notes=? WHERE id=?""",
            (*values, aid),
        )
        return aid


def delete_assessment(db, aid):
    with db:
        db.execute('DELETE FROM assessments WHERE id=?', (aid,))


def create_prep_task(db, aid, profile='research', *, commit=True):
    rows = worklog.rows(db, 'SELECT * FROM assessments WHERE id=?', (aid,))
    if not rows:
        raise ValueError('Assessment no longer exists.')
    item = rows[0]
    if item['work_id'] and worklog.get(db, item['work_id']):
        return item['work_id']
    course = get_course(db, item['course_id'])
    due_at = _assessment_timestamp(item['due_day'], item['due_time'])
    topics = unfinished_topics(db, item['course_id'], limit=1)
    title = f"{short_course(course)} · Prepare for {item['title']}"
    wid = worklog.create(
        db,
        title,
        profile,
        source='course',
        action=topics[0]['title'] if topics else f"Review syllabus and solve one past problem for {item['title']}",
        resource=item.get('resource') or (course['resource'] if course else ''),
        goal_id=course['goal_id'] if course else None,
        course_id=item['course_id'],
        kind='exam_prep',
        due_at=due_at,
        commit=commit,
    )
    with db if commit else nullcontext():
        db.execute('UPDATE assessments SET work_id=? WHERE id=?', (wid, aid))
    return wid


def course_prep_tasks(db):
    """Return the best existing linked prep task per active course ID."""
    rows = worklog.rows(db, """
        SELECT w.*, a.id AS assessment_id, a.title AS assessment_title,
               a.due_day AS assessment_due_day, a.due_time AS assessment_due_time
        FROM work_items w
        LEFT JOIN assessments a ON a.work_id = w.id
        WHERE w.course_id IS NOT NULL
          AND COALESCE(w.archived, 0) = 0
          AND COALESCE(w.trashed_at, 0) = 0
          AND w.outcome != 'Done'
        ORDER BY
          CASE WHEN w.kind = 'exam_prep' OR a.id IS NOT NULL THEN 0 ELSE 1 END,
          CASE WHEN w.due_at > 0 THEN 0 ELSE 1 END,
          w.due_at ASC,
          w.updated DESC,
          w.id DESC
    """)
    out = {}
    for row in rows:
        cid = row['course_id']
        if cid not in out:
            out[cid] = row
    return out


def next_class_overview(db, now=None, buffer_minutes=CLASS_BUFFER_MINUTES):
    """Summarize the next upcoming class, travel boundary and relevant assessment."""
    now_dt = _coerce_datetime(now)
    today = now_dt.date()
    nxt = next_class_today(db, now=now_dt)
    if nxt is None:
        for offset in range(1, 8):
            day = today + dt.timedelta(days=offset)
            upcoming = [o for o in day_classes(db, day, now=now_dt, include_cancelled=False)
                        if not o['cancelled']]
            if upcoming:
                nxt = upcoming[0]
                break
    leave_by = None
    if nxt is not None:
        occ_day = dt.date.fromisoformat(nxt['day'])
        start_time = dt.datetime.strptime(_parse_clock(nxt['start_time']), '%H:%M').time()
        start_dt = dt.datetime.combine(occ_day, start_time)
        leave_by = start_dt - dt.timedelta(minutes=max(0, int(buffer_minutes or 0)))

    courses = {c['id']: c for c in all_courses(db, include_archived=False)}
    assessments = [a for a in list_assessments(db) if a['course_id'] in courses]
    upcoming_assessments = []
    for a in assessments:
        if a.get('score') is not None or a.get('work_outcome') == 'Done':
            continue
        due_day = _parse_day(a['due_day'])
        if not due_day or due_day < today.isoformat():
            continue
        due_ts = _assessment_timestamp(a['due_day'], a['due_time'])
        if due_ts and due_ts < now_dt.timestamp():
            continue
        enriched = dict(a)
        enriched['course_short'] = short_course(courses[a['course_id']])
        upcoming_assessments.append(enriched)
    upcoming_assessments.sort(key=lambda a: (a['due_day'], a['due_time'] or '23:59', a['id']))
    relevant = None
    if nxt is not None:
        relevant = next((a for a in upcoming_assessments if a['course_id'] == nxt['course_id']), None)
    if relevant is None and upcoming_assessments:
        relevant = upcoming_assessments[0]
    return dict(
        next_class=nxt,
        leave_by=leave_by,
        travel_minutes=max(0, int(buffer_minutes or 0)),
        relevant_assessment=relevant,
    )


def list_tasks(db, course_id=None, include_done=True, *, archived=False, trash=False):
    items = worklog.list_work(db, since=0, course_id=course_id)
    linked = {a['work_id']: a for a in list_assessments(db) if a['work_id']}
    out = []
    for item in items:
        if bool(item['trashed_at']) != trash or bool(item['archived']) != (archived or trash):
            continue
        if (
            not trash and course_id is None
            and item.get('source') in ('manual log', 'study', 'schedule', 'goal reminder')
            and not item.get('course_id')
            and not item.get('due_at')
            and item.get('kind') in ('', None)
        ):
            continue
        if not include_done and item['outcome'] == 'Done':
            continue
        item['effective_due'] = effective_deadline(item, linked.get(item['id']))
        out.append(item)

    def sort_key(item):
        done = item['outcome'] == 'Done'
        due = item['effective_due'] or 10**12
        return (done, due if not done else -item['updated'], -item['updated'], -item['id'])

    out.sort(key=sort_key)
    return out


def course_reports(db, now=None):
    now = _coerce_datetime(now)
    goal_by_id = {g['id']: g for g in goals.reports(db, now.timestamp())}
    slots_by_course = defaultdict(list)
    for slot in list_slots(db, include_inactive=False):
        slots_by_course[slot['course_id']].append(slot)
    topics_by_course = defaultdict(list)
    for t in worklog.rows(db, 'SELECT * FROM course_topics ORDER BY position ASC, id ASC'):
        topics_by_course[t['course_id']].append(t)
    assess_by_course = defaultdict(list)
    for a in list_assessments(db):
        assess_by_course[a['course_id']].append(a)
    tasks_by_course = defaultdict(list)
    for w in worklog.list_work(db, since=0):
        if w.get('course_id') and not w['archived']:
            tasks_by_course[w['course_id']].append(w)
    unmarked_counts = defaultdict(int)
    latest_unmarked = {}
    for u in unmarked_classes(db, now=now, days_back=UNMARKED_LOOKBACK_DAYS):
        cid = u['course_id']
        unmarked_counts[cid] += 1
        prev = latest_unmarked.get(cid)
        if prev is None or _occurrence_recency(u) > _occurrence_recency(prev):
            latest_unmarked[cid] = u

    out = []
    for course in all_courses(db, include_archived=True):
        cid = course['id']
        topics = topics_by_course[cid]
        tasks = tasks_by_course[cid]
        out.append(
            dict(
                course,
                label=course_label(course),
                short=short_course(course),
                slots=slots_by_course[cid],
                attendance=attendance_stats(db, cid, now=now, unmarked_count=unmarked_counts[cid]),
                latest_unmarked=latest_unmarked.get(cid),
                topics=topics,
                topic_summary=topic_summary(topics),
                assessments=assess_by_course[cid],
                open_tasks=sum(t['outcome'] != 'Done' for t in tasks),
                done_tasks=sum(t['outcome'] == 'Done' for t in tasks),
                goal=goal_by_id.get(course['goal_id']),
            )
        )
    return out


def _coerce_datetime(now):
    if now is None:
        return dt.datetime.now()
    if isinstance(now, dt.datetime):
        return now
    if isinstance(now, dt.date):
        return dt.datetime.combine(now, dt.time.min)
    return dt.datetime.fromtimestamp(now)


def _latest_marked_occurrence(db, course_id, now_dt):
    today = now_dt.date()
    start_str = (today - dt.timedelta(days=UNMARKED_LOOKBACK_DAYS)).isoformat()
    today_str = today.isoformat()
    now_ts = now_dt.timestamp()
    rows = worklog.rows(
        db,
        """SELECT id, course_id, slot_id, override_id, day, start_time, end_time, kind, status
           FROM attendance_log
           WHERE course_id=? AND status != 'Cancelled' AND day >= ? AND day <= ?
           ORDER BY day DESC, end_time DESC, start_time DESC, id DESC""",
        (course_id, start_str, today_str),
    )
    day_cache = {}
    for row in rows:
        legacy = row['slot_id'] is None and row['override_id'] is None
        dstr = row['day']
        if dstr not in day_cache:
            try:
                day_obj = dt.date.fromisoformat(dstr)
            except ValueError:
                day_cache[dstr] = []
            else:
                day_cache[dstr] = day_classes(db, day_obj, now=now_dt, include_cancelled=False)
        matches = [
            o for o in day_cache[dstr]
            if (legacy or (o['slot_id'] == row['slot_id'] and o['override_id'] == row['override_id']))
            and o['course_id'] == row['course_id']
            and o['start_time'] == row['start_time']
            and o['kind'] == row['kind']
            and o['attendance_status'] == row['status']
            and o['end_ts'] <= now_ts
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def workload_radar(db, now=None, days_ahead=14, study_window_days=7):
    """Return upcoming assessment risk rollups and attendance watch alerts across active courses."""
    now_dt = _coerce_datetime(now)
    now_ts = int(now_dt.timestamp())
    today = now_dt.date()
    window_start = now_ts - max(0, int(study_window_days)) * 86400

    focus_seconds = defaultdict(int)
    for course_id, start, finish, paused, resumed in db.execute(
        """SELECT w.course_id, s.start, s.finish, b.paused, b.resumed
           FROM sessions s
           JOIN work_items w ON s.work_id = w.id
           LEFT JOIN timer_breaks b ON b.session = s.start
           WHERE w.course_id IS NOT NULL
             AND coalesce(s.outcome, '') != ?
             AND s.start < ?
             AND (s.finish > ? OR s.start >= ?)""",
        ("Didn't start", now_ts, window_start, window_start),
    ):
        for begin, end in worklog.timer_intervals(db, start, finish, paused, resumed, window_start, now_ts):
            focus_seconds[course_id] += end - begin

    upcoming = []
    attendance_watch = []
    for course in course_reports(db, now=now_dt):
        if course.get('archived'):
            continue
        cid = course['id']
        short = course.get('short') or short_course(course) or 'General'
        att = course['attendance']
        held = att['held']
        pct = att['percentage']
        min_att = att['target']
        if held > 0 and pct is not None:
            if pct < min_att:
                att_status = 'below'
            elif pct <= min_att + 5:
                att_status = 'near'
            else:
                att_status = None
            if att_status is not None:
                target_occ = course.get('latest_unmarked')
                if target_occ is not None:
                    target_kind = 'unmarked'
                else:
                    target_occ = _latest_marked_occurrence(db, cid, now_dt)
                    target_kind = 'marked' if target_occ is not None else None
                attendance_watch.append({
                    'course_id': cid,
                    'course_short': short,
                    'percentage': pct,
                    'min_attendance': min_att,
                    'target': att['target'],
                    'attended': att['attended'],
                    'absent': att['absent'],
                    'excused': att['excused'],
                    'cancelled': att['cancelled'],
                    'held': held,
                    'met': att['met'],
                    'can_miss': att['can_miss'],
                    'need_attend': att['need_attend'],
                    'remaining': att['remaining'],
                    'feasible': att['feasible'],
                    'unmarked': att['unmarked'],
                    'lookback_days': UNMARKED_LOOKBACK_DAYS,
                    'status': att_status,
                    'target_occurrence': target_occ,
                    'target_key': occurrence_key(target_occ) if target_occ is not None else None,
                    'target_kind': target_kind,
                })

        ts = course['topic_summary']
        topics_done = ts['reviewed']
        topics_total = ts['total']
        course_focus_minutes = int(focus_seconds.get(cid, 0) // 60)

        for a in course['assessments']:
            if a.get('score') is not None or a.get('work_outcome') == 'Done':
                continue
            due_at = effective_deadline({'due_at': a['personal_due']}, a)
            if due_at is None:
                continue
            due_date = dt.date.fromtimestamp(due_at)
            days_left = (due_date - today).days
            overdue = due_at < now_ts
            if overdue and days_left >= 0:
                days_left = -1
            if days_left > days_ahead:
                continue
            if overdue or (days_left <= 3 and course_focus_minutes < 60):
                risk = 'high'
            elif days_left <= 7 and course_focus_minutes < 90:
                risk = 'medium'
            else:
                risk = 'ok'
            upcoming.append({
                'id': a['id'],
                'title': a['title'],
                'kind': a['kind'],
                'due_at': due_at,
                'days_left': days_left,
                'course_id': cid,
                'course_short': short,
                'course_focus_minutes': course_focus_minutes,
                'topics_done': topics_done,
                'topics_total': topics_total,
                'risk': risk,
            })

    upcoming.sort(key=lambda item: (item['due_at'], item['id']))
    attendance_watch.sort(
        key=lambda item: (
            0 if item['status'] == 'below' else 1,
            item['percentage'] - item['min_attendance'],
            item['course_short'].casefold(),
            item['course_id'],
        )
    )
    return {
        'upcoming': upcoming,
        'attendance_watch': attendance_watch,
    }
