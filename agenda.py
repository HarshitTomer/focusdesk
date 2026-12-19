"""A day's commitments, quiet routines, free time and actual focus history."""
from contextlib import nullcontext
import datetime as dt

import academics
import goals
import routines
import worklog
from core import slot_identifier


def at(day, clock):
    return dt.datetime.combine(day, dt.time.fromisoformat(clock).replace(tzinfo=None))


def blocks_on(db, day):
    return worklog.rows(db, """SELECT b.* FROM day_blocks b
        WHERE first_day<=? AND (until_day IS NULL OR until_day>?)
        AND ((weekdays='' AND first_day=?) OR instr(weekdays,?)>0)
        AND NOT EXISTS (SELECT 1 FROM day_skips WHERE block_id=b.id AND day=?)
        ORDER BY clock,id""", (day.isoformat(),) * 3 + (str(day.weekday()), day.isoformat()))


def save_block(db, day, title, clock, minutes, kind, weekdays=(), profile='research', goal_id=None,
               *, planner_owned=False, commit=True, until_day=None):
    """A series edit applies from the selected date forward, preserving earlier days."""
    title = title.strip()
    if not title or kind not in ('fixed', 'break', 'focus') or profile not in ('research', 'closed'):
        raise ValueError('Choose a name, type and protection mode.')
    if any(type(d) is not int or not 0 <= d <= 6 for d in weekdays):
        raise ValueError('Choose the days to repeat.')
    start = at(day, clock)
    if type(minutes) is not int or not 1 <= minutes <= (360 if kind == 'focus' else 1440):
        raise ValueError('Check the duration. Focus timers can last up to 360 minutes.')
    if goal_id and (kind != 'focus' or not goals.current(goals.get(db, goal_id) or {'archived': True}, day)):
        raise ValueError('Choose a current goal.')
    days = ''.join(map(str, sorted(set(weekdays))))
    with db if commit else nullcontext():
        block_id = db.execute("""INSERT INTO day_blocks(first_day,weekdays,clock,minutes,title,kind,profile,goal_id,planner_owned,until_day)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                          (day.isoformat(), days, start.strftime('%H:%M'), minutes, title, kind, profile, goal_id,
                           int(planner_owned), until_day)).lastrowid
        if goal_id:
            # A two-minute preview may already have created the goal appointment.
            pending = db.execute(f'''SELECT key FROM appointments WHERE key LIKE ?
                AND decision IN {worklog.PENDING_SQL}''', (f'%/goal-{goal_id}-%', *worklog.PENDING_DECISIONS))
            for key, in pending.fetchall():
                if goals.planned_on(db, goal_id, dt.date.fromisoformat(key.split('/')[0])):
                    db.execute("UPDATE appointments SET decision='cancelled' WHERE key=?", (key,))
        return block_id


def remove_block(db, block_id, day, *, series=False):
    """Called inside the caller's transaction, including cancellation of a pending prompt."""
    if series:
        db.execute('UPDATE day_blocks SET until_day=? WHERE id=?', (day.isoformat(), block_id))
    else:
        db.execute('INSERT OR IGNORE INTO day_skips VALUES(?,?)', (block_id, day.isoformat()))
    condition = '>=' if series else '='
    db.execute(f"""UPDATE appointments SET decision='cancelled' WHERE key LIKE ?
                   AND substr(key,1,10){condition}? AND decision IN {worklog.PENDING_SQL}""",
               (f'%/day-{block_id}', day.isoformat(), *worklog.PENDING_DECISIONS))


def focus_slots(db, day, now=None, *, reserve_goals=False):
    blocks = [b for b in blocks_on(db, day) if b['kind'] == 'focus']
    linked = {}
    if any(b['goal_id'] for b in blocks):
        now = now or dt.datetime.now()
        reference = now if now.date() == day else at(day, '00:00')
        candidates = goals.all_goals(db) if reserve_goals else goals.reports(db, reference.timestamp())
        linked = {g['id']: g for g in candidates if goals.current(g, day) and not g.get('met')}
    return [dict(block_id=b['id'], days=[day.weekday()], time=b['clock'], minutes=b['minutes'],
                 task=b['title'], automatic=False, profile=b['profile'], goal_id=b['goal_id'],
                 action=linked[b['goal_id']]['action'] if b['goal_id'] else '')
            for b in blocks if not b['goal_id'] or b['goal_id'] in linked]


def quiet_blocks(db, day):
    midnight = at(day, '00:00')
    for owner in (day - routines.DAY, day):
        for b in blocks_on(db, owner):
            if b['kind'] != 'focus':
                start = at(owner, b['clock'])
                end = start + dt.timedelta(minutes=b['minutes'])
                if end > midnight:
                    yield start, end, b


def quiet_at(db, when, routine=None):
    return routines.quiet_at(routine, when) or next(
        (b['title'] for start, end, b in quiet_blocks(db, when.date()) if start <= when < end), None)


def day_events(db, day, cfg, now=None, state=None, *, reserve_goals=False):
    """Local wall-clock times. Never materialize a reminder just by viewing a day."""
    now = now or dt.datetime.now()
    midnight = at(day, '00:00')
    tomorrow = midnight + dt.timedelta(days=1)
    events = []

    def add(kind, title, start, end, **extra):
        events.append(dict(kind=kind, title=title, start=max(midnight, start), end=min(tomorrow, end),
                           conflict=False, continued=start < midnight, until=end, **extra))

    for occ in academics.day_classes(db, day, now=now, include_cancelled=False):
        add('class', occ['label'], at(day, occ['start_time']), at(day, occ['end_time']), occurrence=occ)
    routine = cfg.get('routine')
    if routine:
        for start, end, name, owner in routines.windows(routine, day):
            add('sleep' if name == 'Sleep' else 'meal', name, start, end, owner=owner)
    else:
        for name, start, end in academics.meal_windows(cfg.get('meals')):
            add('meal', name, dt.datetime.combine(day, start), dt.datetime.combine(day, end))
    for start, end, block in quiet_blocks(db, day):
        add(block['kind'], block['title'], start, end, block=block)
    records = worklog.rows(db, f"""SELECT a.*,w.task,w.profile FROM appointments a
        JOIN work_items w ON a.work_id=w.id LEFT JOIN courses c ON c.id=w.course_id
        WHERE a.decision IN {worklog.PENDING_SQL} AND a.due>=? AND a.due<?
        AND w.archived=0 AND w.outcome!='Done' AND w.waiting_on='' AND coalesce(c.archived,0)=0""",
        (*worklog.PENDING_DECISIONS, midnight.timestamp() - 360*60, tomorrow.timestamp()))
    blocks = {b['id']: b for b in blocks_on(db, day)}
    for appt in records:
        start = dt.datetime.fromtimestamp(appt['due'])
        minutes = appt['minutes'] or (10 if '/goal-' in appt['key'] else cfg['minutes'])
        if start + dt.timedelta(minutes=minutes) <= midnight:
            continue
        suffix = appt['key'].partition('/day-')[2]
        add('focus', appt['task'], start, start + dt.timedelta(minutes=minutes), appointment=appt,
            block=blocks.get(int(suffix)) if suffix.isdigit() and appt['key'].startswith(f'{day}/') else None)
    for owner in (day-routines.DAY, day):
        seen = {r[0] for r in db.execute('SELECT key FROM appointments WHERE key LIKE ? UNION SELECT key FROM slots WHERE key LIKE ?',
                                         (f'{owner}/%', f'{owner}/%'))}
        reference = now if owner == now.date() else at(owner, '08:00')
        slots = (cfg['schedule'] + goals.reminder_slots(db, reference, reserve_goals=reserve_goals)
                 + focus_slots(db, owner, now, reserve_goals=reserve_goals))
        for slot in slots:
            key = f'{owner}/{slot_identifier(slot)}'
            if key in seen or owner.weekday() not in slot['days'] or not slot.get('enabled', True):
                continue
            start = at(owner, slot['time'])
            minutes = slot.get('minutes') or (10 if slot.get('goal_id') else cfg['minutes'])
            end = start + dt.timedelta(minutes=minutes)
            if end > midnight:
                add('focus', slot.get('task') or cfg['task'], start, end, slot=slot, key=key,
                    block=blocks.get(slot.get('block_id')))
            seen.add(key)
    phase = state.get('phase') if state else None
    if phase in ('focus', 'paused', 'break'):
        if phase == 'paused' and state.get('paused_at') is not None:
            remaining = max(0, state['end'] - state['paused_at'])
            end = now + dt.timedelta(seconds=remaining)
        else:
            end = dt.datetime.fromtimestamp(state['end'])
        if now < tomorrow and end > max(now, midnight):
            title = 'Current break' if phase == 'break' else state['task']
            add('live', title, now, end, phase=phase)
    events.sort(key=lambda e: e['start'])
    latest = None
    for event in events:
        if event['kind'] == 'class':
            event['reserve_from'] = event['start'] - dt.timedelta(minutes=academics.CLASS_BUFFER_MINUTES)
        if event['kind'] == 'focus' and event['until'] > tomorrow and routines.overlaps(
                routine, event['start'], (event['until'] - event['start']).total_seconds()/60):
            event['conflict'] = True
        if latest and event.get('reserve_from', event['start']) < latest['end']:
            event['conflict'] = latest['conflict'] = True
        if not latest or event['end'] > latest['end']:
            latest = event

    # Show actual work separately from bookings. Keep pauses and breaks out of totals.
    for start, finish, task, status, paused, resumed in db.execute("""
        SELECT start,finish,task,status,paused,resumed FROM sessions LEFT JOIN timer_breaks ON session=start
        WHERE start<? AND finish>? AND coalesce(outcome,'')!=? """,
        (tomorrow.timestamp(), midnight.timestamp(), "Didn't start")):
        for a, b in worklog.timer_intervals(db, start, finish, paused, resumed,
                                             midnight.timestamp(), min(tomorrow.timestamp(), now.timestamp())):
            add('logged', task, dt.datetime.fromtimestamp(a), dt.datetime.fromtimestamp(b), status=status)
    return sorted(events, key=lambda e: e['start'])


def first_conflict(db, cfg, state, when, minutes, weekdays, ignore=None, single_day=None, goal_id=None,
                   *, reserve_goals=False):
    """Check the first week of a routine, including travel before classes."""
    for offset in range(7 if weekdays else 1):
        start = when + dt.timedelta(days=offset)
        if weekdays and start.weekday() not in weekdays:
            continue
        end = start + dt.timedelta(minutes=minutes)
        for date in dict.fromkeys((start.date(), (end-dt.timedelta(seconds=1)).date())):
            for event in day_events(db, date, cfg, state=state, reserve_goals=reserve_goals):
                if event['kind'] == 'logged':
                    continue
                slot = event.get('slot') or {}
                if goal_id and slot.get('goal_id') == goal_id and not slot.get('block_id'):
                    continue
                if ignore:
                    key = event_key(event)
                    if single_day:
                        event_day = event['start'].date() - (routines.DAY if event['continued'] else dt.timedelta(0))
                        if key == f'{single_day}/day-{ignore}' or (
                                not key and (event.get('block') or {}).get('id') == ignore and event_day == single_day):
                            continue
                    elif (event.get('block') or {}).get('id') == ignore:
                        continue
                if event.get('reserve_from', event['start']) < end and event['end'] > start:
                    return event
    return None


def event_key(event):
    appt = event.get('appointment')
    return appt['key'] if appt else event.get('key')


def _ceil_minute(when):
    if when.second or when.microsecond:
        return when.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    return when


def move_options(db, cfg, state, event, now=None, *, days=7, limit=5):
    """Return distinct full-duration starts on the first usable date within days."""
    now = now or dt.datetime.now()
    start = event['start']
    duration = event['until'] - start
    if duration <= dt.timedelta(0):
        return []
    origin = max(start.date(), now.date())
    preferred = _ceil_minute(start)
    original_key = event_key(event)
    routine = cfg.get('routine')
    step_minutes = 30 if duration < dt.timedelta(minutes=60) else 60
    step = dt.timedelta(minutes=step_minutes)
    for offset in range(days + 1):
        day = origin + dt.timedelta(days=offset)
        events = day_events(db, day, cfg, now, state)
        others = [e for e in events if e['kind'] != 'logged'
                  and not (e['kind'] == 'focus' and original_key and event_key(e) == original_key)]
        options = set()
        for a, b in open_times(day, others, now, routine):
            a = _ceil_minute(a)
            latest = (b - duration).replace(second=0, microsecond=0)
            if latest < a:
                continue
            options.update((a, latest, max(a, min(preferred, latest))))
            first = a.replace(minute=(a.minute // step_minutes) * step_minutes)
            if first < a:
                first += step
            while first <= latest:
                options.add(first)
                first += step
        options.discard(start)
        if options:
            return sorted(options, key=lambda t: (abs(t - start), t))[:limit]
    return []


def open_times(day, events, now, routine=None):
    """Offer usable gaps in the study day. Users can still add earlier or later blocks."""
    cursor = at(day, '00:00' if routine else '08:00')
    if day == now.date():
        cursor = max(cursor, now.replace(second=0, microsecond=0) + dt.timedelta(minutes=5 - now.minute % 5))
    limit = at(day+routines.DAY, '00:00') if routine else at(day, '22:00')
    if day < now.date():
        return []
    spans = []
    for event in events:
        spans.append((event.get('reserve_from', event['start']), event['end']))
    gaps = []
    for start, end in sorted(spans) + [(limit, limit)]:
        if min(start, limit) - cursor >= dt.timedelta(minutes=10):
            gaps.append((cursor, min(start, limit)))
        cursor = max(cursor, end)
        if cursor >= limit:
            break
    return gaps
