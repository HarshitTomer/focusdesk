"""Optional REST management of existing Focusdesk planning records.

Only the desktop calls these writers, inside the planner receipt transaction.
"""
import datetime as dt
import hashlib
import json
import math
import re

import academics
import agenda
import goals
import worklog

SCOPES = ('goal_access', 'academic_access', 'routine_access', 'daily_access', 'schedule_access')
SCOPE = {'goals': SCOPES[0], 'courses': SCOPES[1], 'slots': SCOPES[1],
         'assessments': SCOPES[1], 'routines': SCOPES[2]}
WRITES = {verb + '_' + name[:-1]: name for name in SCOPE for verb in ('create', 'edit')}
WRITES.update(prepare_assessment='assessments', end_routine='routines')
COMMANDS = {**{name: name for name in SCOPE}, **WRITES}

# Tables, filters and fields are internal constants. Local resources, scores,
# attendance and free-form notes never enter the public representation.
SOURCE = {
    'goals': ('goals', 'archived=0'),
    'courses': ('courses', 'archived=0'),
    'assessments': ('assessments', 'course_id IN (SELECT id FROM courses WHERE archived=0)'),
    'slots': ('class_slots', 'active=1 AND course_id IN (SELECT id FROM courses WHERE archived=0)'),
    'routines': ('day_blocks', "planner_owned=1 AND weekdays!=''"),
}
FIELDS = {
    'goals': ('name', 'period', 'unit', 'target', 'weekdays', 'action', 'reminder', 'until_day'),
    'courses': ('name', 'code', 'term', 'instructor', 'room', 'target_attendance', 'start_day', 'end_day', 'goal_id'),
    'assessments': ('course_id', 'title', 'kind', 'due_day', 'due_time', 'weight'),
    'slots': ('course_id', 'weekday', 'start_time', 'end_time', 'kind', 'room', 'effective_from', 'effective_until'),
    'routines': ('title', 'kind', 'first_day', 'end_day', 'weekdays', 'clock', 'minutes', 'goal_id'),
}
REQUIRED = {
    'goals': ('name', 'period', 'unit', 'target'),
    'courses': ('name',),
    'assessments': ('course_id', 'title'),
    'slots': ('course_id', 'weekday', 'start_time', 'end_time'),
    'routines': ('title', 'kind', 'first_day', 'end_day', 'weekdays', 'clock', 'minutes'),
}
DAY = dt.timedelta(days=1)


def _public(db, name, row):
    data = dict(id=row['id'])
    if name == 'routines':
        row = dict(row, end_day=(dt.date.fromisoformat(row['until_day']) - DAY).isoformat())
        data['skips'] = [d for d, in db.execute('SELECT day FROM day_skips WHERE block_id=? ORDER BY day',
                                                (row['id'],))]
    if name == 'assessments':
        data['work_id'] = row['work_id']
    if name == 'goals':
        data['automatic'] = bool(row['automatic'])
    if name == 'slots':
        data['slot_code'] = row['slot_code']
    data.update((k, row[k]) for k in FIELDS[name])
    data['revision'] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return data


def _id(value, minimum=1):
    if type(value) is not int or not minimum <= value <= 2**53 - 1:
        raise ValueError('Invalid record ID.')
    return value


def _fetch(db, name, rid):
    table, where = SOURCE[name]
    rows = worklog.rows(db, f'SELECT * FROM {table} WHERE id=? AND {where}', (_id(rid),))
    if not rows:
        raise ValueError('Record unavailable.')
    return rows[0]


def read(db, name, args, today):
    if args.keys() - {'after', 'id'} or len(args) > 1:
        raise ValueError('Use id or after.')
    if 'id' in args:
        rows = [_fetch(db, name, args['id'])]
    else:
        table, where = SOURCE[name]
        params = [_id(args.get('after', 0), 0)]
        if name == 'routines':
            where += ' AND until_day>? AND until_day>first_day'
            params.append(today.isoformat())
        rows = worklog.rows(db, f'SELECT * FROM {table} WHERE id>? AND {where} ORDER BY id LIMIT 21', params)
    return {name: [_public(db, name, r) for r in rows[:20]],
            'next_after': rows[19]['id'] if len(rows) > 20 else None}


def _validate(name, fields):
    if not isinstance(fields, dict) or not fields or fields.keys() - set(FIELDS[name]):
        raise ValueError('Supply editable fields only.')
    for k, v in fields.items():
        if k in ('goal_id', 'course_id'):
            if v is not None or k == 'course_id':
                _id(v)
        elif k in ('weekday', 'minutes', 'target', 'target_attendance'):
            if type(v) is not int:
                raise ValueError('Expected an integer.')
        elif k == 'weight':
            if v is not None and (type(v) not in (int, float) or not math.isfinite(v)):
                raise ValueError('Use a numeric percentage.')
        elif not isinstance(v, str) or '\x00' in v or len(v) > (500 if k == 'action' else 120):
            raise ValueError(f'Invalid {k}.')
        elif k == 'weekdays' and (not re.fullmatch('[0-6]{1,7}', v) or len(set(v)) != len(v)):
            raise ValueError('Choose distinct weekday digits 0 to 6.')
        elif k.endswith('_day') and v and dt.date.fromisoformat(v).isoformat() != v:
            raise ValueError('Use YYYY-MM-DD.')
        elif k in ('clock', 'reminder', 'due_time', 'start_time', 'end_time') and v:
            if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', v):
                raise ValueError('Use HH:MM.')


def _routine(app, old, values, now, end=False):
    """Split at tomorrow to preserve every past or in-progress occurrence."""
    db = app.db
    tomorrow = now.date() + DAY
    if old:
        if old['end_day'] < tomorrow.isoformat() or old['end_day'] < old['first_day']:
            raise ValueError('Routine has ended.')
        agenda.remove_block(db, old['id'], tomorrow, series=True)
        if end:
            return old['id']
    first = dt.date.fromisoformat(values['first_day'])
    last = dt.date.fromisoformat(values['end_day'])
    if not tomorrow <= first <= last <= now.date() + 365 * DAY or (last-first).days >= 91:
        raise ValueError('Choose 1–91 days starting tomorrow or later, within a year.')
    weekdays = [int(d) for d in values['weekdays']]
    minutes, kind, gid = values['minutes'], values['kind'], values.get('goal_id')
    if not 1 <= minutes <= 360 or kind not in ('fixed', 'break', 'focus'):
        raise ValueError('Use fixed, break or focus for 1–360 minutes.')
    skips = set(old['skips']) if old else set()
    occurrences = 0
    for offset in range((last-first).days + 1):
        day = first + offset * DAY
        if day.weekday() not in weekdays or day.isoformat() in skips:
            continue
        start = agenda.at(day, values['clock'])
        finish = start + dt.timedelta(minutes=minutes)
        if (finish.date() != day or finish.timestamp() - start.timestamp() != minutes*60
                or dt.datetime.fromtimestamp(start.timestamp()) != start):
            raise ValueError('Stay within one local day without a clock change.')
        if agenda.first_conflict(db, app.cfg, app.state, start, minutes, (), goal_id=gid, reserve_goals=True):
            raise ValueError(f'Conflict. Check the Day view for {day}.')
        occurrences += 1
    if not occurrences:
        raise ValueError('Choose dates containing a scheduled weekday.')
    bid = agenda.save_block(db, first, values['title'], values['clock'], minutes, kind, weekdays,
                            goal_id=gid, planner_owned=True, commit=False, until_day=(last + DAY).isoformat())
    db.executemany('INSERT INTO day_skips VALUES(?,?)', ((bid, day) for day in skips))
    return bid


def _save_slot(db, rid, row, values, today):
    if row and (row['slot_code'] or db.execute(
            'SELECT 1 FROM attendance_log WHERE slot_id=? UNION SELECT 1 FROM class_overrides WHERE slot_id=?',
            (rid, rid)).fetchone()):
        raise ValueError('Edit institutional slots or meetings with attendance history in Focusdesk.')
    if not row:
        values.setdefault('effective_from', today.isoformat())
    sid = academics.save_slot(db, sid=rid, **values, commit=False)
    saved = academics.get_slot(db, sid)
    course = academics.get_course(db, saved['course_id'])
    lower = max(today.isoformat(), saved['effective_from'], course['start_day'])
    upper = min(saved['effective_until'] or '9999-12-31', course['end_day'] or '9999-12-31')
    if upper < lower:
        raise ValueError('Class time is outside the course dates.')
    if db.execute("""SELECT 1 FROM class_slots s JOIN courses c ON s.course_id=c.id
            WHERE s.active=1 AND c.archived=0 AND s.id!=? AND s.weekday=?
              AND s.start_time<? AND s.end_time>? AND max(c.start_day,s.effective_from)<=?
              AND (c.end_day='' OR c.end_day>=?) AND (s.effective_until='' OR s.effective_until>=?)""",
            (sid, saved['weekday'], saved['end_time'], saved['start_time'], upper, lower, lower)).fetchone():
        raise ValueError('Conflict. Class times overlap.')
    return sid


def change(app, op, args, now):
    db = app.db
    name = WRITES[op]
    create = op.startswith('create_')
    action = op in ('prepare_assessment', 'end_routine')
    expected = set() if create else {'id', 'revision'}
    if not action:
        expected.add('fields')
    if args.keys() != expected:
        raise ValueError('Check fields, ID and revision.')
    rid = args.get('id')
    old = row = None
    if not create:
        row = _fetch(db, name, rid)
        old = _public(db, name, row)
        if args['revision'] != old['revision']:
            raise ValueError('Record changed. Read the record again.')
    fields = args.get('fields', {})
    if not action:
        _validate(name, fields)
    values = {k: old[k] for k in FIELDS[name]} if old else {}
    values.update(fields)
    if set(REQUIRED[name]) - values.keys():
        raise ValueError('Missing required fields.')
    if old and 'course_id' in fields and fields['course_id'] != old['course_id']:
        raise ValueError('Cannot reassign a course.')
    if values.get('course_id'):
        _fetch(db, 'courses', values['course_id'])
    if op != 'end_routine' and values.get('goal_id'):
        goal = _fetch(db, 'goals', values['goal_id'])
        if name == 'routines':
            if goal['automatic']:
                raise ValueError('Automatic goals stay under desktop control.')
            if goal['until_day'] and values['end_day'] > goal['until_day']:
                raise ValueError('Finish the routine by the goal end date.')

    if name == 'goals':
        if old and old['automatic']:
            raise ValueError('Edit automatic goals in Focusdesk.')
        rid = goals.save(db, gid=rid, **values, commit=False)
    elif name == 'courses':
        rid = academics.save_course(db, cid=rid, resource=row['resource'] if row else '', **values, commit=False)
    elif name == 'slots':
        rid = _save_slot(db, rid, row, values, now.date())
    elif name == 'assessments':
        if op == 'prepare_assessment':
            academics.create_prep_task(db, rid, commit=False)
        else:
            if len(values['title']) > 100:
                raise ValueError('Use at most 100 characters.')
            if db.execute("""SELECT 1 FROM assessments WHERE course_id=? AND title=? COLLATE NOCASE
                    AND due_day=? AND id!=?""", (values['course_id'], ' '.join(values['title'].split()),
                    values.get('due_day', ''), rid or 0)).fetchone():
                raise ValueError('Conflict. Assessment already exists.')
            private = {k: row[k] for k in ('notes', 'score', 'max_score')} if row else {}
            rid = academics.save_assessment(db, aid=rid, **values, **private, commit=False)
    else:
        if old and 'first_day' not in fields:
            values['first_day'] = max(old['first_day'], (now.date()+DAY).isoformat())
        rid = _routine(app, old, values, now, end=op == 'end_routine')
        if op == 'end_routine':
            return dict(id=rid, ended=True)
    saved = _public(db, name, _fetch(db, name, rid))
    result = dict(id=rid, revision=saved['revision'])
    if name == 'assessments':
        result['work_id'] = saved['work_id']
    return result
