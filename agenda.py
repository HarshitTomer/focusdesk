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


def booking_window(event, now=None, *, view=None):
    """Return usable whole minutes and a display reason when no minute fits.

    - Future booking: returns resolved full duration.
    - Current booking: returns floor((until - now) / 60), clamped to any harder
      boundary (class leave_by, fixed, meal, sleep, break) intersecting [now, until).
    - Elapsed booking: returns 0 (never passes 0 or negative to the guard).
    """
    if not event:
        return 0, "Booking ended"
    now = now or dt.datetime.now()
    raw_start = event.get('raw_start', event['start'])
    until = event.get('until', event['end'])
    if now >= until:
        return 0, "Booking ended"
    if now < raw_start:
        resolved = event.get('minutes_resolved')
        if type(resolved) is int and resolved > 0:
            return resolved, None
        return max(0, int((until - raw_start).total_seconds() // 60)), None
    end_limit = until
    boundary = None
    if view is not None:
        for row in view.get('rows', ()):
            if row['kind'] not in ('class', 'fixed', 'meal', 'sleep', 'break'):
                continue
            b_start = row.get('leave_by') or row.get('raw_start', row['start'])
            if b_start <= now < row.get('until', row['end']):
                return 0, booking_conflict_label(row, now)
            if now < b_start < end_limit:
                end_limit = b_start
                boundary = row
    minutes = int((end_limit - now).total_seconds() // 60)
    if minutes:
        return minutes, None
    if boundary:
        return 0, f"Under 1 min before {boundary.get('title') or boundary['kind']}"
    return 0, 'Under 1 min left'


def booking_conflict_label(row, now):
    if row['kind'] == 'class' and now < row['start']:
        return 'Time to leave for class'
    return "Blocked by " + (row.get('title') or row['kind'])


def remaining_booking_minutes(event, now=None, *, view=None, cfg_minutes=25):
    return booking_window(event, now, view=view)[0]


def _study_minutes_map(db, work_ids):
    """Batch-load original study-pair durations (deadline - planned) for legacy appointments."""
    ids = sorted({wid for wid in work_ids if wid is not None})
    if not ids:
        return {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='study_days'").fetchone():
        return {}
    marks = ','.join('?' for _ in ids)
    result = {}
    for wid, planned, deadline in db.execute(
        f'SELECT work_id, planned, deadline FROM study_days WHERE work_id IN ({marks})',
        tuple(ids),
    ).fetchall():
        if planned is not None and deadline is not None and deadline > planned:
            mins = int((deadline - planned) // 60)
            if mins > 0:
                result[wid] = mins
    return result


def resolve_occurrence_minutes(cfg_minutes, *, appt=None, slot=None, study_minutes_by_work=None):
    """Single duration resolver for appointments, legacy study rows, and slot previews.

    Explicit positive minutes win. Legacy study appointments without minutes use
    their original (deadline - planned) span independent of snooze. Goal defaults
    to 10 minutes. Otherwise falls back to cfg_minutes (never 1).
    """
    fallback = cfg_minutes if type(cfg_minutes) is int and cfg_minutes > 0 else 25
    if appt:
        raw = appt.get('minutes')
        if type(raw) is int and raw > 0:
            return raw
        if study_minutes_by_work:
            sm = study_minutes_by_work.get(appt.get('work_id'))
            if type(sm) is int and sm > 0:
                return sm
        if '/goal-' in (appt.get('key') or ''):
            return 10
        return fallback
    if slot:
        raw = slot.get('minutes')
        if type(raw) is int and raw > 0:
            return raw
        if slot.get('goal_id'):
            return 10
    return fallback


def appointment_minutes(db, appt, cfg_minutes, *, study_minutes_by_work=None):
    """Resolve duration for one appointment row without modifying stored records."""
    if not appt:
        return cfg_minutes if type(cfg_minutes) is int and cfg_minutes > 0 else 25
    if study_minutes_by_work is None and not (type(appt.get('minutes')) is int and appt['minutes'] > 0):
        study_minutes_by_work = _study_minutes_map(db, [appt.get('work_id')])
    return resolve_occurrence_minutes(cfg_minutes, appt=appt, study_minutes_by_work=study_minutes_by_work)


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
        (*worklog.PENDING_DECISIONS, midnight.timestamp() - 1440*60, tomorrow.timestamp()))
    missing_minutes_wids = [a['work_id'] for a in records if not (type(a.get('minutes')) is int and a['minutes'] > 0)]
    study_minutes = _study_minutes_map(db, missing_minutes_wids)
    blocks = {b['id']: b for b in blocks_on(db, day)}
    for appt in records:
        start = dt.datetime.fromtimestamp(appt['due'])
        minutes = resolve_occurrence_minutes(cfg['minutes'], appt=appt, study_minutes_by_work=study_minutes)
        if start + dt.timedelta(minutes=minutes) <= midnight:
            continue
        suffix = appt['key'].partition('/day-')[2]
        add('focus', appt['task'], start, start + dt.timedelta(minutes=minutes), appointment=appt,
            minutes_resolved=minutes, raw_start=start,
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
            minutes = resolve_occurrence_minutes(cfg['minutes'], slot=slot)
            end = start + dt.timedelta(minutes=minutes)
            if end > midnight:
                add('focus', slot.get('task') or cfg['task'], start, end, slot=slot, key=key,
                    minutes_resolved=minutes, raw_start=start,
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
            add('live', title, now, end, phase=phase,
                session_start=state.get('start'), work_id=state.get('work_id'))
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
    for start, finish, task, status, paused, resumed, work_id in db.execute("""
        SELECT start,finish,task,status,paused,resumed,work_id FROM sessions LEFT JOIN timer_breaks ON session=start
        WHERE start<? AND finish>? AND coalesce(outcome,'')!=? """,
        (tomorrow.timestamp(), midnight.timestamp(), "Didn't start")):
        for a, b in worklog.timer_intervals(db, start, finish, paused, resumed,
                                             midnight.timestamp(), min(tomorrow.timestamp(), now.timestamp())):
            add('logged', task, dt.datetime.fromtimestamp(a), dt.datetime.fromtimestamp(b),
                status=status, session_start=start, work_id=work_id)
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


def can_move(event):
    if not event or event['kind'] != 'focus' or event.get('continued'):
        return False
    appt = event.get('appointment')
    return bool(event.get('block') or (appt and '/' not in appt['key']))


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


def event_identity(event):
    """Return a stable row identity without merging by title, nearest time or goal alone."""
    kind = event['kind']
    if kind == 'focus':
        key = event_key(event)
        if key:
            return key
        return f"focus:{event['start'].isoformat()}:{event['end'].isoformat()}"
    if kind == 'class':
        occ = event.get('occurrence') or {}
        return (f"class:{occ.get('course_id')}:{occ.get('slot_id') or ''}:"
                f"{occ.get('override_id') or ''}:{event['start'].isoformat()}")
    if kind in ('sleep', 'meal'):
        owner = event.get('owner') or event['start'].date()
        return f"{kind}:{owner.isoformat()}:{event['title']}:{event['start'].isoformat()}"
    if kind in ('fixed', 'break'):
        block = event.get('block')
        if block:
            return f"{kind}:{block['id']}:{event['start'].isoformat()}"
        return f"{kind}:{event['start'].isoformat()}:{event['title']}"
    if kind == 'live':
        session = event.get('session_start')
        return f"live:{event.get('phase', '')}:{session if session is not None else event['start'].isoformat()}"
    if kind == 'logged':
        return f"logged:{event.get('session_start')}:{int(event['start'].timestamp())}:{int(event['end'].timestamp())}"
    if kind == 'deadline':
        return f"deadline:{event['work_id']}"
    if kind == 'gap':
        return f"gap:{event['start'].isoformat()}:{event['end'].isoformat()}"
    return f"{kind}:{event['start'].isoformat()}:{event['end'].isoformat()}"


def union_seconds(spans):
    """Total seconds covered by the union of (start, end) intervals."""
    valid = sorted((a, b) for a, b in spans if b > a)
    if not valid:
        return 0
    cur_a, cur_b = valid[0]
    total = 0.0
    for a, b in valid[1:]:
        if a <= cur_b:
            if b > cur_b:
                cur_b = b
        else:
            total += (cur_b - cur_a).total_seconds()
            cur_a, cur_b = a, b
    total += (cur_b - cur_a).total_seconds()
    return int(total)


def boundary_labels(event):
    """Return overnight continuation/spillover labels in local 24-hour time."""
    notes = []
    if event.get('continued'):
        notes.append('From yesterday')
    until = event.get('until')
    if until and until > event['end']:
        days_ahead = (until.date() - event['start'].date()).days
        if days_ahead == 1:
            notes.append(f'Until {until:%H:%M} tomorrow')
        else:
            notes.append(f'Until {until:%H:%M %a %d %b}')
    return notes


def format_clock_range(start, end, *, today=None, include_day=False):
    """Format a local 24-hour half-open interval, labeling dates outside today."""
    end_text = '24:00' if end.date() > start.date() and end.time() == dt.time(0, 0) else f'{end:%H:%M}'
    clock = f'{start:%H:%M}–{end_text}'
    if include_day and today is not None and start.date() != today:
        return f'{start:%a %d %b} · {clock}'
    return clock


def project_event(event, day, cfg, now, *, state=None, goals_by_id=None, work_by_id=None):
    """Project a day_events entry into a GTK-free display row with stable identity."""
    kind = event['kind']
    start, end = event['start'], event['end']
    until = event.get('until', end)
    appt, slot, block = event.get('appointment'), event.get('slot'), event.get('block')
    goals_by_id = goals_by_id or {}
    work_by_id = work_by_id or {}
    work_id = appt['work_id'] if appt else event.get('work_id')
    work = work_by_id.get(work_id) if work_id is not None else None
    goal_id = (block or {}).get('goal_id') or (slot or {}).get('goal_id') or (work or {}).get('goal_id')
    goal_name = goals_by_id.get(goal_id) if goal_id is not None else None
    decision = appt['decision'] if appt else ('preview' if slot else None)
    automatic = False
    needs_review = False
    mode_label = None
    if kind == 'focus':
        source = appt or slot or {}
        automatic = bool(source.get('automatic', True))
        mode_label = 'Auto-start' if automatic else 'Reminder'
        resolved = event.get('minutes_resolved')
        duration_minutes = (
            resolved if type(resolved) is int and resolved > 0
            else resolve_occurrence_minutes(cfg['minutes'], appt=appt, slot=slot)
        )
        if appt:
            if appt['decision'] in ('held', 'missed'):
                label = 'Needs review'
                needs_review = True
            else:
                label = mode_label
        else:
            label = 'Routine'
    elif kind == 'live':
        label = {'focus': 'Focusing', 'paused': 'Paused', 'break': 'On break'}[event['phase']]
        duration_minutes = int((until - start).total_seconds() // 60)
    elif kind == 'logged':
        label = 'Logged'
        duration_minutes = int((until - start).total_seconds() // 60)
    elif kind == 'class':
        label = 'Class'
        duration_minutes = int((until - start).total_seconds() // 60)
    elif kind == 'fixed':
        label = 'Busy'
        duration_minutes = int((until - start).total_seconds() // 60)
    elif kind == 'meal':
        label = event['title']
        duration_minutes = int((until - start).total_seconds() // 60)
    elif kind == 'sleep':
        label = 'Sleep'
        duration_minutes = int((until - start).total_seconds() // 60)
    elif kind == 'break':
        label = 'Break'
        duration_minutes = int((until - start).total_seconds() // 60)
    else:
        label = kind.capitalize()
        duration_minutes = int((until - start).total_seconds() // 60)

    continued = bool(event.get('continued'))
    raw_start = event.get('raw_start', start)
    start_text = f'{start:%H:%M}'
    end_text = '24:00' if end.date() > start.date() and end.time() == dt.time(0, 0) else f'{end:%H:%M}'
    if kind == 'focus':
        if now < raw_start:
            timing = 'future'
            seconds_left = max(0, int((until - raw_start).total_seconds()))
        elif now < until:
            timing = 'current'
            seconds_left = max(0, int((until - now).total_seconds()))
        else:
            timing = 'elapsed'
            seconds_left = 0
        reserves_time = timing in ('future', 'current')
    else:
        timing = 'current' if start <= now < until else ('future' if now < start else 'elapsed')
        seconds_left = max(0, int((until - max(now, start)).total_seconds())) if now < until else 0
        reserves_time = kind in ('class', 'fixed', 'meal', 'sleep', 'break') and timing in ('future', 'current')
    can_start = bool(
        kind == 'focus'
        and not continued
        and raw_start.date() == now.date()
        and not needs_review
        and not state
        and timing in ('future', 'current')
    )
    restriction_reason = ''
    if kind == 'focus' and not can_start:
        if continued:
            restriction_reason = 'continued'
        elif raw_start.date() != now.date():
            restriction_reason = 'wrong_day'
        elif needs_review:
            restriction_reason = 'needs_review'
        elif state:
            restriction_reason = 'active_timer'
        elif timing == 'elapsed':
            restriction_reason = 'elapsed'
    movable = can_move(event)
    reserve_from = event.get('reserve_from')
    travel_text = (
        f'Travel {reserve_from:%H:%M}–{start:%H:%M}'
        if kind == 'class' and reserve_from is not None and reserve_from < start
        else ''
    )
    return dict(
        id=event_identity(event),
        kind=kind,
        title=event['title'],
        start=start,
        raw_start=raw_start,
        end=end,
        until=until,
        duration_minutes=duration_minutes,
        display_minutes=int((end - start).total_seconds() // 60),
        continued=continued,
        conflict=bool(event.get('conflict')),
        conflicts=[],
        conflict_text='',
        planner_owned=bool((block or {}).get('planner_owned')),
        movable=movable,
        travel_text=travel_text,
        work_id=work_id,
        decision=decision,
        automatic=automatic,
        label=label,
        mode_label=mode_label or label,
        needs_review=needs_review,
        timing=timing,
        reserves_time=reserves_time,
        seconds_left=seconds_left,
        restriction_reason=restriction_reason,
        goal_id=goal_id,
        goal_name=goal_name,
        work=work,
        is_current=bool(timing == 'current') if kind == 'focus' else bool(start <= now < end),
        can_start=can_start,
        start_text=start_text,
        end_text=end_text,
        range_text=format_clock_range(start, end, today=now.date(), include_day=False),
        range_with_day=format_clock_range(start, end, today=now.date(), include_day=True),
        boundary_notes=boundary_labels(event),
        leave_by=reserve_from,
        event=event,
    )


def deadline_rows(db, day, now=None):
    """Effective task deadlines due on `day`, grouped by work ID. Consumes no calendar time."""
    rows = []
    seen = set()
    for item in academics.list_tasks(db, include_done=False):
        due_ts = item.get('effective_due')
        if due_ts is None or item.get('archived') or item.get('outcome') == 'Done':
            continue
        due = dt.datetime.fromtimestamp(due_ts)
        if due.date() != day or item['id'] in seen:
            continue
        seen.add(item['id'])
        rows.append(dict(
            id=f"deadline:{item['id']}",
            kind='deadline',
            title=item['task'],
            start=due,
            end=due,
            until=due,
            duration_minutes=0,
            display_minutes=0,
            continued=False,
            conflict=False,
            work_id=item['id'],
            decision=item.get('decision'),
            automatic=False,
            label=f'Due {due:%H:%M}',
            mode_label='Deadline',
            needs_review=False,
            goal_id=item.get('goal_id'),
            goal_name=None,
            work=item,
            is_current=False,
            can_start=False,
            start_text=f'{due:%H:%M}',
            end_text=f'{due:%H:%M}',
            range_text=f'Due {due:%H:%M}',
            range_with_day=(f'Due {due:%H:%M}' if now is None or day == now.date()
                            else f'Due {due:%a %d %b · %H:%M}'),
            boundary_notes=[],
            leave_by=None,
            event=None,
        ))
    rows.sort(key=lambda r: (r['start'], r['work_id']))
    return rows


def day_totals(db, day, cfg, now=None, state=None, *, events=None, gaps=None):
    """Compute honest daily totals matching planner._day for logged time."""
    now = now or dt.datetime.now()
    if events is None:
        events = day_events(db, day, cfg, now, state)
    if gaps is None:
        gaps = open_times(day, events, now, cfg.get('routine'))
    timer_seconds = sum(int((e['end'] - e['start']).total_seconds()) for e in events if e['kind'] == 'logged')
    manual_minutes = db.execute(
        """SELECT coalesce(sum(manual_minutes),0) FROM work_items
           WHERE manual_day=? AND outcome!=?""",
        (day.isoformat(), "Didn't start"),
    ).fetchone()[0]
    logged_seconds = timer_seconds + manual_minutes * 60
    midnight = at(day, '00:00')
    tomorrow = midnight + dt.timedelta(days=1)
    cutoff = now if day == now.date() else (midnight if day > now.date() else tomorrow)
    remaining_spans = []
    live_event = None
    live_elapsed_seconds = 0
    has_conflict = False
    conflict_count = 0
    has_class_or_fixed_conflict = False
    for event in events:
        if event.get('conflict'):
            has_conflict = True
            conflict_count += 1
            if event['kind'] in ('class', 'fixed', 'sleep', 'meal', 'break'):
                has_class_or_fixed_conflict = True
        if event['kind'] == 'live':
            live_event = event
        elif event['kind'] == 'logged' and event.get('status') == 'active':
            live_elapsed_seconds += int((event['end'] - event['start']).total_seconds())
        elif event['kind'] == 'focus':
            # Every pending focus occurrence (including held/missed) reserves its
            # remaining interval until end, matching open_times.
            start = max(event['start'], cutoff)
            end = event['end']
            if end > start:
                remaining_spans.append((start, end))
    live_remaining_seconds = int(max(0, (live_event['end'] - live_event['start']).total_seconds())) if live_event else 0
    return dict(
        timer_seconds=timer_seconds,
        manual_minutes=manual_minutes,
        logged_seconds=logged_seconds,
        remaining_booked_seconds=union_seconds(remaining_spans),
        open_seconds=int(sum((b - a).total_seconds() for a, b in gaps)),
        target_minutes=cfg.get('daily_goal_minutes', 0),
        live_phase=live_event['phase'] if live_event else None,
        live_remaining_seconds=live_remaining_seconds,
        live_elapsed_seconds=live_elapsed_seconds,
        has_conflict=has_conflict,
        conflict_count=conflict_count,
        has_class_or_fixed_conflict=has_class_or_fixed_conflict,
    )


def _batch_details(db, events):
    """Batch-load linked work items and goals in at most two queries."""
    work_ids = sorted({
        wid for wid in (
            (e['appointment']['work_id'] if e.get('appointment') else e.get('work_id'))
            for e in events
        )
        if wid is not None
    })
    work_by_id = {}
    if work_ids:
        marks = ','.join('?' for _ in work_ids)
        for row in worklog.rows(
            db,
            f"""SELECT w.*, c.code AS course_code, c.name AS course_name,
                       coalesce(c.archived,0) AS course_archived
                FROM work_items w LEFT JOIN courses c ON c.id=w.course_id
                WHERE w.id IN ({marks})""",
            tuple(work_ids),
        ):
            work_by_id[row['id']] = row
    goal_ids = sorted({
        gid for gid in (
            (e.get('block') or {}).get('goal_id')
            or (e.get('slot') or {}).get('goal_id')
            or (work_by_id.get(e['appointment']['work_id'] if e.get('appointment') else e.get('work_id')) or {}).get('goal_id')
            for e in events
        )
        if gid is not None
    })
    goals_by_id = {}
    if goal_ids:
        marks = ','.join('?' for _ in goal_ids)
        for gid, name in db.execute(f'SELECT id, name FROM goals WHERE id IN ({marks})', tuple(goal_ids)).fetchall():
            goals_by_id[gid] = name
    return work_by_id, goals_by_id


def _attach_conflicts(rows):
    """Populate conflict details (other row names and times) in memory with zero SQL."""
    active = [r for r in rows if r['kind'] != 'logged']
    for row in active:
        row_start = row['leave_by'] or row['start']
        row_end = row['end']
        found = []
        for other in active:
            if other is row:
                continue
            other_start = other['leave_by'] or other['start']
            other_end = other['end']
            if other_start < row_end and row_start < other_end:
                found.append(dict(
                    id=other['id'],
                    title=other['title'],
                    range_text=other['range_text'],
                    start=other['start'],
                    end=other['end'],
                ))
        if found:
            row['conflict'] = True
            row['conflicts'] = found
            summary = ', '.join(f"{c['title']} {c['range_text']}" for c in found[:2])
            if len(found) > 2:
                summary += f' (+{len(found) - 2} more)'
            row['conflict_text'] = f'Overlaps {summary}'


def plan_task_choices(db):
    """Return eligible open tasks for Day planning, including pending booking info in one batch."""
    courses = {c['id'] for c in academics.all_courses(db, include_archived=False)}
    study_ids = {row[0] for row in db.execute('SELECT work_id FROM study_days')}
    tasks = [
        w for w in academics.list_tasks(db, include_done=False)
        if (w.get('source') != 'study' and w['id'] not in study_ids
            and not w['waiting_on'] and (not w['course_id'] or w['course_id'] in courses))
    ]
    if not tasks:
        return []
    pending_by_work = {}
    for appt in worklog.rows(
        db,
        f"""SELECT * FROM appointments WHERE decision IN {worklog.PENDING_SQL}
            ORDER BY CASE WHEN decision IN ('planned','snoozed','offered') THEN 0 ELSE 1 END, due, key""",
        (*worklog.PENDING_DECISIONS,),
    ):
        pending_by_work.setdefault(appt['work_id'], appt)
    choices = []
    for w in tasks:
        item = dict(w)
        item['pending'] = pending_by_work.get(w['id'])
        choices.append(item)
    return choices


def gap_fit_suggestions(db, cfg, state, start, minutes, now=None, *, weekdays=(),
                        ignore_block=None, single_day=None, goal_id=None, ignore_key=None,
                        limit=4):
    """Check whether (start, minutes) fits without overlap and suggest openings via move_options."""
    now = now or dt.datetime.now()
    conflict = first_conflict(db, cfg, state, start, minutes, weekdays,
                              ignore_block, single_day, goal_id)
    if not conflict:
        return dict(fits=True, conflict=None, conflict_text='', options=[])
    c_range = format_clock_range(conflict['start'], conflict['end'], today=now.date(), include_day=False)
    synthetic = dict(kind='focus', start=start, end=start + dt.timedelta(minutes=minutes),
                     until=start + dt.timedelta(minutes=minutes))
    if ignore_key:
        synthetic['key'] = ignore_key
    options = move_options(db, cfg, state, synthetic, now, limit=limit) if not weekdays else []
    return dict(
        fits=False,
        conflict=conflict,
        conflict_text=f"Overlaps {conflict['title']} on {conflict['start']:%a %d %b} {c_range}",
        options=options,
    )


def day_view(db, day, cfg, now=None, state=None, *, events=None, reserve_goals=False, include_deadlines=False):
    """Project one day's events, open gaps, honest totals and optional deadlines without writes."""
    now = now or dt.datetime.now()
    if events is None:
        events = day_events(db, day, cfg, now, state, reserve_goals=reserve_goals)
    gaps = open_times(day, events, now, cfg.get('routine'))
    work_by_id, goals_by_id = _batch_details(db, events)
    rows = [
        project_event(e, day, cfg, now, state=state, goals_by_id=goals_by_id, work_by_id=work_by_id)
        for e in events
    ]
    _attach_conflicts(rows)
    totals = day_totals(db, day, cfg, now, state, events=events, gaps=gaps)
    deadlines = deadline_rows(db, day, now) if include_deadlines else []
    view = dict(day=day, now=now, events=events, rows=rows, gaps=gaps, totals=totals, deadlines=deadlines)
    for row in rows:
        if row['kind'] == 'focus':
            row['remaining_minutes'], row['booking_reason'] = booking_window(row['event'], now, view=view)
    return view


def validate_live_event(db, event, day, cfg, now=None, state=None, *, reserve_goals=False):
    """Re-read and validate a focus event on its intended `day`, independent of UI state."""
    now = now or dt.datetime.now()
    if not event or event.get('kind') != 'focus' or event.get('continued'):
        return None
    if event['start'].date() != day:
        return None
    key = event_key(event)
    if not key:
        return None
    events = day_events(db, day, cfg, now, state, reserve_goals=reserve_goals)
    live = next((e for e in events if e['kind'] == 'focus' and not e['continued']
                 and event_key(e) == key), None)
    if not live:
        return None
    appt, block, slot = event.get('appointment'), event.get('block'), event.get('slot')
    if live.get('appointment') != appt or live.get('block') != block:
        return None
    if live['start'] != event['start'] or live['end'] != event['end'] or live['until'] != event['until']:
        return None
    if appt:
        current = worklog.appointment(db, key)
        if not current or current['decision'] not in worklog.PENDING_DECISIONS:
            return None
        if any(appt.get(k) != v for k, v in current.items()):
            return None
        item = worklog.get(db, appt['work_id'])
        if not item or item['archived'] or item['outcome'] == 'Done' or (item.get('waiting_on') or '').strip():
            return None
        if item['course_id'] and (academics.get_course(db, item['course_id']) or {}).get('archived'):
            return None
        if block:
            return live
        if '/' not in appt['key']:
            pending = worklog.pending_for(db, appt['work_id'])
            if pending and pending['key'] == appt['key']:
                return live
            return None
        return live
    if worklog.appointment(db, key):
        return None
    if live.get('slot') != slot:
        return None
    return live if block or slot else None


def validate_schedule_action(db, event, day, decision, cfg, now=None, state=None,
                             *, starting=False, eligible=None, require_same_day=False,
                             allow_review=False, reserve_goals=False):
    """Read-only validation for an explicit action on a scheduled focus event.

    Returns (live_event, None) when valid, or (None, reason) otherwise.
    Never creates tasks, appointments, or calls the scheduler.
    """
    now = now or dt.datetime.now()
    state = state or {}
    if decision not in ('requested', 'skipped', 'snoozed'):
        return None, 'invalid'
    if not event or event.get('kind') != 'focus' or event.get('continued'):
        return None, 'stale'
    if event['start'].date() != day:
        return None, 'wrong_day'
    if decision == 'requested' and (state or starting):
        return None, 'busy'
    # Future reminders can start early. Overnight continuations belong to the original day.
    continued_now = day < now.date() and now < event.get('until', event['end'])
    if decision == 'requested' and (continued_now or (require_same_day and day != now.date())):
        return None, 'wrong_day'
    live = validate_live_event(db, event, day, cfg, now, state, reserve_goals=reserve_goals)
    if not live:
        return None, 'stale'
    appt = live.get('appointment')
    if appt:
        if decision == 'requested' and not allow_review and appt['decision'] in ('held', 'missed'):
            return None, 'needs_review'
        if eligible is not None and not eligible(appt['work_id']):
            return None, 'ineligible'
        old_appt = event.get('appointment') or {}
        if (old_appt.get('key') != appt['key']
                or old_appt.get('due') != appt['due']
                or old_appt.get('minutes') != appt['minutes']
                or old_appt.get('automatic') != appt['automatic']
                or old_appt.get('profile') != appt['profile']):
            return None, 'stale'
    else:
        old_slot = event.get('slot') or {}
        slot = live.get('slot') or {}
        if (old_slot.get('minutes') != slot.get('minutes')
                or old_slot.get('automatic', True) != slot.get('automatic', True)
                or old_slot.get('profile', cfg.get('profile')) != slot.get('profile', cfg.get('profile'))
                or old_slot.get('time') != slot.get('time')):
            return None, 'stale'
    return live, None


def _parse_task_id_query(query):
    """Return integer task ID when query is '#123' or '123', else None."""
    cleaned = query.strip()
    if cleaned.startswith('#'):
        cleaned = cleaned[1:]
    if cleaned.isdigit():
        return int(cleaned)
    return None


def _assessment_due_ts(assessment):
    if not assessment:
        return None
    return academics._assessment_timestamp(assessment.get('due_day'), assessment.get('due_time'))


def _task_matches_query(row, query_cf, task_id_query):
    if not query_cf:
        return True
    wid = row.get('work_id')
    if task_id_query is not None and wid == task_id_query:
        return True
    item = row.get('work') or {}
    haystack = ' '.join(
        str(part) for part in (
            row.get('title') or '',
            item.get('task') or '',
            item.get('course_code') or '',
            item.get('course_name') or '',
            item.get('action') or '',
            item.get('waiting_on') or '',
            row.get('goal_name') or item.get('goal_name') or '',
            item.get('kind') or '',
        ) if part
    ).casefold()
    return query_cf in haystack


def today_tasks_view(db, day, cfg, now=None, state=None, *, query='', course_id=None,
                     view=None, tasks=None, step_counts=None):
    """Build the full Today tasks view before paging, with zero writes.

    Combines C's day_view focus/live/logged events with indexed open tasks and
    effective deadlines from academics.list_tasks without weakening global filters.
    Uses distinct key spaces ('live:...', 'event:...', 'logged:...', 'task:...') so
    slot previews never collide with integer task IDs.
    """
    now = now or dt.datetime.now()
    now_ts = int(now.timestamp())
    if view is None:
        view = day_view(db, day, cfg, now, state, include_deadlines=False)
    if tasks is None:
        tasks = academics.list_tasks(db, include_done=True)
    if step_counts is None:
        step_counts = {
            wid: (done or 0, total or 0)
            for wid, done, total in db.execute(
                'SELECT work_id, sum(done), count(*) FROM subtasks WHERE work_id IS NOT NULL GROUP BY work_id'
            )
        }
    linked_assessments = {
        a['work_id']: a for a in academics.list_assessments(db) if a.get('work_id')
    }
    tasks_by_id = {item['id']: item for item in tasks}

    # Batch timer totals only for scheduled/live work items filtered out of list_tasks.
    missing_timer_ids = sorted({
        r['work_id'] for r in view['rows']
        if r['kind'] in ('focus', 'live')
        and r.get('work_id') is not None
        and r['work_id'] not in tasks_by_id
        and r.get('work') is not None
    })
    extra_timers = worklog.timer_totals(db, missing_timer_ids, now_ts) if missing_timer_ids else {}

    def enrich_work(wid, base_work, appt=None):
        if wid is None:
            return None
        if wid in tasks_by_id:
            item = dict(tasks_by_id[wid])
        elif base_work is not None:
            item = dict(base_work)
            item['timer_seconds'] = extra_timers.get(wid, 0)
            item.setdefault('goal_name', '')
            item.setdefault('course_code', '')
            item.setdefault('course_name', '')
            item.setdefault('deadline', None)
            item.setdefault('decision', appt.get('decision') if appt else None)
            item.setdefault('reminder_due', appt.get('due') if appt else None)
            item.setdefault('automatic', appt.get('automatic') if appt else 0)
            item.setdefault('appointment', appt.get('key') if appt else None)
            item.setdefault('reminder_minutes', appt.get('minutes') if appt else None)
        else:
            return None
        assessment = linked_assessments.get(wid)
        personal_dates = [d for d in (item.get('due_at'), item.get('deadline')) if d is not None]
        item['personal_due'] = min(personal_dates) if personal_dates else None
        item['assessment_due'] = _assessment_due_ts(assessment)
        item['assessment_title'] = assessment.get('title') if assessment else None
        item['effective_due'] = academics.effective_deadline(item, assessment)
        item['step_counts'] = step_counts.get(wid, (0, 0))
        return item

    active = []
    reserved_now = []
    attention = []
    scheduled = []
    not_started = []
    earlier = []
    active_or_scheduled_work_ids = set()

    for pr in view['rows']:
        kind = pr['kind']
        if kind not in ('live', 'focus', 'logged'):
            continue
        event = pr['event'] or {}
        appt = event.get('appointment')
        wid = pr.get('work_id')
        work = enrich_work(wid, pr.get('work'), appt=appt)
        # Completed, archived and trashed work cannot appear as actionable items.
        if kind == 'focus' and work and (work.get('archived') or work.get('trashed_at') or work.get('outcome') == 'Done'):
            continue
        timing = pr.get('timing')
        if kind == 'live':
            row_key = f"live:{event.get('session_start') or 'current'}"
            group = 'active'
            if wid is not None:
                active_or_scheduled_work_ids.add(wid)
        elif kind == 'logged':
            row_key = f"logged:{event.get('session_start') or 'none'}:{pr['start'].isoformat()}"
            group = 'earlier'
        else:
            row_key = f"event:{pr['id']}"
            raw_s = pr.get('raw_start', pr['start'])
            is_cur = (timing == 'current') if timing else (raw_s <= now < pr.get('until', pr['end']))
            is_elapsed = (timing == 'elapsed') if timing else (pr.get('until', pr['end']) <= now)
            if is_cur:
                # Current bookings stay pinned in reserved_now even when held/missed.
                group = 'reserved_now'
                if wid is not None:
                    active_or_scheduled_work_ids.add(wid)
            elif pr['needs_review']:
                group = 'attention'
                if wid is not None:
                    active_or_scheduled_work_ids.add(wid)
            elif not is_elapsed:
                group = 'scheduled'
                if wid is not None:
                    active_or_scheduled_work_ids.add(wid)
            else:
                group = 'not_started'
        is_future = bool(kind == 'focus' and pr.get('raw_start', pr['start']) > now and not pr['continued'])
        row = dict(
            pr,
            key=row_key,
            group=group,
            work=work,
            course_id=work.get('course_id') if work else None,
            course_code=work.get('course_code') if work else '',
            course_name=work.get('course_name') if work else '',
            effective_due=work.get('effective_due') if work else None,
            personal_due=work.get('personal_due') if work else None,
            assessment_due=work.get('assessment_due') if work else None,
            assessment_title=work.get('assessment_title') if work else None,
            is_future=is_future,
            other_booking=None,
            day=day,
        )
        if group == 'active':
            active.append(row)
        elif group == 'reserved_now':
            reserved_now.append(row)
        elif group == 'attention':
            attention.append(row)
        elif group == 'scheduled':
            scheduled.append(row)
        elif group == 'not_started':
            not_started.append(row)
        else:
            earlier.append(row)

    due_today = []
    overdue_candidates = []
    for base_item in tasks:
        if base_item.get('archived') or base_item.get('trashed_at') or base_item.get('outcome') == 'Done':
            continue
        wid = base_item['id']
        item = enrich_work(wid, base_item)
        due_ts = item.get('effective_due')
        if due_ts is None:
            continue
        if due_ts < now_ts:
            overdue_candidates.append(item)
        if dt.datetime.fromtimestamp(due_ts).date() != day:
            continue
        if wid in active_or_scheduled_work_ids:
            continue
        other_booking = None
        if item.get('decision') in worklog.PENDING_DECISIONS and item.get('reminder_due'):
            rem_dt = dt.datetime.fromtimestamp(item['reminder_due'])
            if rem_dt.date() != day:
                other_booking = dict(
                    key=item.get('appointment'),
                    due=item['reminder_due'],
                    dt=rem_dt,
                    minutes=item.get('reminder_minutes') or (
                        10 if '/goal-' in (item.get('appointment') or '') else cfg.get('minutes', 25)
                    ),
                    automatic=bool(item.get('automatic')),
                    decision=item.get('decision'),
                )
        due_dt = dt.datetime.fromtimestamp(due_ts)
        due_today.append(dict(
            id=f'task:{wid}',
            key=f'task:{wid}',
            group='due_today',
            kind='due',
            title=item['task'],
            start=due_dt,
            end=due_dt,
            until=due_dt,
            duration_minutes=0,
            display_minutes=0,
            continued=False,
            conflict=False,
            work_id=wid,
            decision=item.get('decision'),
            automatic=bool(item.get('automatic')),
            label=f'Due {due_dt:%H:%M}',
            mode_label='Deadline',
            needs_review=False,
            goal_id=item.get('goal_id'),
            goal_name=item.get('goal_name') or None,
            work=item,
            course_id=item.get('course_id'),
            course_code=item.get('course_code') or '',
            course_name=item.get('course_name') or '',
            is_current=False,
            is_future=False,
            can_start=False,
            start_text=f'Due {due_dt:%H:%M}',
            end_text='',
            range_text=f'Due {due_dt:%H:%M}',
            range_with_day=f'Due {due_dt:%H:%M}',
            boundary_notes=[],
            leave_by=None,
            effective_due=due_ts,
            personal_due=item.get('personal_due'),
            assessment_due=item.get('assessment_due'),
            assessment_title=item.get('assessment_title'),
            other_booking=other_booking,
            event=None,
            day=day,
        ))

    query_cf = (query or '').strip().casefold()
    task_id_query = _parse_task_id_query(query_cf) if query_cf else None

    def keep(row):
        if course_id is not None and row.get('course_id') != course_id:
            return False
        return _task_matches_query(row, query_cf, task_id_query)

    total_reserved_before_filter = len(reserved_now)
    active = sorted((r for r in active if keep(r)), key=lambda r: (r['start'], r['key']))
    reserved_now = sorted((r for r in reserved_now if keep(r)), key=lambda r: (r.get('raw_start', r['start']), r['key']))
    attention = sorted((r for r in attention if keep(r)), key=lambda r: (r['start'], r['key']))
    scheduled = sorted((r for r in scheduled if keep(r)), key=lambda r: (r['start'], r['key']))
    due_today = sorted((r for r in due_today if keep(r)), key=lambda r: (r['effective_due'], r['work_id']))
    not_started = sorted((r for r in not_started if keep(r)), key=lambda r: (r['start'], r['key']))
    earlier = sorted((r for r in earlier if keep(r)), key=lambda r: (r['start'], r['key']))
    hidden_current_count = max(0, total_reserved_before_filter - len(reserved_now))

    overdue_count = 0
    for item in overdue_candidates:
        if course_id is not None and item.get('course_id') != course_id:
            continue
        if _task_matches_query(dict(title=item['task'], work_id=item['id'], work=item), query_cf, task_id_query):
            overdue_count += 1

    counts = dict(
        active=len(active),
        reserved_now=len(reserved_now),
        attention=len(attention),
        scheduled=len(scheduled),
        due_today=len(due_today),
        not_started=len(not_started),
        earlier=len(earlier),
        hidden_current_count=hidden_current_count,
        main_total=len(active) + len(reserved_now) + len(attention) + len(scheduled) + len(due_today),
        total=len(active) + len(reserved_now) + len(attention) + len(scheduled) + len(due_today) + len(not_started) + len(earlier),
    )
    return dict(
        day=day,
        now=now,
        active=active,
        reserved_now=reserved_now,
        attention=attention,
        scheduled=scheduled,
        due_today=due_today,
        not_started=not_started,
        earlier=earlier,
        hidden_current_count=hidden_current_count,
        next_change_at=snapshot_from_view(view, now, cfg=cfg)['next_change_at'],
        counts=counts,
        overdue_count=overdue_count,
        totals=view['totals'],
        has_conflict=view['totals']['has_conflict'],
    )


def _format_minutes_label(minutes):
    """Compact human duration for dashboard summaries, e.g. '35 min', '2 h', '1 h 30 min'."""
    minutes = max(0, int(minutes))
    hours, rem = divmod(minutes, 60)
    if hours and rem:
        return f'{hours} h {rem} min'
    if hours:
        return f'{hours} h'
    return f'{rem} min'


def _eligible_work_row(item):
    return bool(
        item
        and not item.get('archived')
        and not item.get('trashed_at')
        and item.get('outcome') != 'Done'
        and not (item.get('waiting_on') or '').strip()
    )


def _dashboard_summary_label(totals):
    logged_min = int(totals.get('logged_seconds', 0) // 60)
    target_min = int(totals.get('target_minutes', 0) or 0)
    text = f'Logged {_format_minutes_label(logged_min)}'
    if target_min > 0:
        text += f' / Target {_format_minutes_label(target_min)}'
    if totals.get('has_conflict'):
        text += ' · Overlaps'
    return text


def _merged_intervals(spans):
    if not spans:
        return []
    merged = []
    for s, e in sorted(spans):
        if e <= s:
            continue
        if merged and s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


def snapshot_from_view(view, now=None, *, cfg=None, next_day_rows=None):
    """Pure read-only projection over a day_view and a single local `now`.

    Keeps interval reservation independent from reminder review state: held and
    missed occurrences still reserve [start, until) until end or explicit decision.
    Includes class travel buffers (leave_by) in protected_now and boundaries.
    """
    now = now or view['now']
    day = view['day']
    routine = (cfg or {}).get('routine')
    midnight = at(day, '00:00')
    tomorrow = midnight + dt.timedelta(days=1)

    current_bookings = []
    protected_now = []
    live_info = None
    reserved_spans = []
    boundaries = []
    change_points = []

    all_rows = list(view['rows'])
    if next_day_rows:
        all_rows.extend(r for r in next_day_rows if not r.get('continued'))

    for row in all_rows:
        kind = row['kind']
        if kind == 'live':
            live_info = dict(
                phase=row['event'].get('phase'),
                title=row['title'],
                start=row['start'],
                end=row['end'],
                until=row.get('until', row['end']),
                remaining_seconds=max(0, int((row.get('until', row['end']) - now).total_seconds())),
                work_id=row.get('work_id'),
                session_start=row['event'].get('session_start'),
                row=row,
            )
            if row['end'] > now:
                change_points.append(row['end'])
            continue
        if kind == 'logged' or kind == 'deadline':
            continue
        raw_start = row.get('raw_start', row['start'])
        until = row.get('until', row['end'])
        eff_start = row.get('leave_by') or row['start']
        if raw_start > now:
            change_points.append(raw_start)
        if eff_start > now and eff_start != raw_start:
            change_points.append(eff_start)
        if until > now:
            change_points.append(until)
        if row['end'] > now and row['end'] != until:
            change_points.append(row['end'])

        if kind == 'focus':
            work = row.get('work')
            if work is not None and not _eligible_work_row(work):
                continue
            if raw_start <= now < until:
                current_bookings.append(row)
                reserved_spans.append((now, until))
            elif raw_start > now:
                reserved_spans.append((raw_start, until))
                boundaries.append((raw_start, kind, row['title'], row['label'], row))
        elif kind in ('class', 'fixed', 'meal', 'sleep', 'break'):
            if eff_start <= now < until:
                protected_now.append(row)
                reserved_spans.append((now, until))
            elif eff_start > now:
                reserved_spans.append((eff_start, until))
                label = 'Leave for class' if kind == 'class' and row.get('leave_by') and eff_start < raw_start else row['label']
                boundaries.append((eff_start, kind, row['title'], label, row))

    current_bookings.sort(key=lambda r: (r.get('raw_start', r['start']), r['id']))
    protected_now.sort(key=lambda r: (r.get('leave_by') or r['start'], r['id']))
    boundaries.sort(key=lambda item: (item[0], item[1], item[2]))
    reserved_intervals = _merged_intervals(reserved_spans)

    outside_planning_hours = False
    if not routine and day == now.date():
        if now < at(day, '08:00') or now >= at(day, '22:00'):
            outside_planning_hours = True

    next_boundary = None
    if boundaries:
        bat, bkind, btitle, blabel, brow = boundaries[0]
        next_boundary = dict(
            at=bat,
            at_text='24:00' if bat.date() > day and bat.time() == dt.time(0, 0) else f'{bat:%H:%M}',
            kind=bkind,
            title=btitle,
            label=blabel,
            row=brow,
        )

    open_until = None
    if not current_bookings and not protected_now and not outside_planning_hours:
        # Raw open window up to the nearest future boundary (or end of day/planning window).
        limit_dt = tomorrow if routine else at(day, '22:00')
        if next_boundary and next_boundary['at'] < limit_dt:
            end_dt = next_boundary['at']
            b_ref = next_boundary
        else:
            end_dt = limit_dt
            b_ref = None
        if end_dt > now:
            end_text = '24:00' if end_dt.date() > day and end_dt.time() == dt.time(0, 0) else f'{end_dt:%H:%M}'
            secs = int((end_dt - now).total_seconds())
            open_until = dict(
                start=now,
                end=end_dt,
                end_text=end_text,
                seconds=secs,
                minutes=max(0, secs // 60),
                boundary=b_ref,
            )

    booking_seconds_left = int(union_seconds([(now, r.get('until', r['end'])) for r in current_bookings]))
    next_change_at = min(change_points) if change_points else None
    return dict(
        day=day,
        now=now,
        current_bookings=current_bookings,
        protected_now=protected_now,
        reserved_intervals=reserved_intervals,
        booking_seconds_left=booking_seconds_left,
        next_boundary=next_boundary,
        open_until=open_until,
        outside_planning_hours=outside_planning_hours,
        live=live_info,
        next_change_at=next_change_at,
    )


def _verified_open_until(day, now, view):
    """Return verified raw open window info only when `now` is genuinely unoccupied."""
    snap = snapshot_from_view(view, now)
    return snap['open_until']


def focus_dashboard_view(db, cfg, now=None, state=None, *, recovered_id=None, resume_id=None,
                         ready_queue=None, view=None, future_limit=2):
    """GTK-free projection for the idle Focus dashboard (Ticket E).

    Reuses C's `day_view` with zero writes and never invokes the 7-day planner.
    Keep future events in `later_rows` even when they are the only plans.
    """
    now = now or dt.datetime.now()
    day = now.date()
    if view is None:
        view = day_view(db, day, cfg, now, state, include_deadlines=False)

    focus_rows = [r for r in view['rows'] if r['kind'] == 'focus']
    needs_review = sorted(
        (r for r in focus_rows if r.get('needs_review')),
        key=lambda r: (r['start'], r['id']),
    )

    due_rows = []
    future_focus_rows = []
    for r in focus_rows:
        work = r.get('work')
        if work is not None and not _eligible_work_row(work):
            continue
        if r['start'] <= now < r['end']:
            due_rows.append(r)
        elif r['start'] > now and not r.get('needs_review') and not r.get('continued'):
            future_focus_rows.append(r)
    due_rows.sort(key=lambda r: (r['start'], not r['automatic'], r['id']))
    future_focus_rows.sort(key=lambda r: (r['start'], r['id']))

    protected_now = None
    for r in view['rows']:
        if r['kind'] == 'class' and r.get('leave_by') and r['leave_by'] <= now < r['start']:
            protected_now = dict(r, kind='travel', label='Leave for class', start=r['leave_by'],
                                 end=r['start'], end_text=r['start_text'],
                                 range_text=f"{r['leave_by']:%H:%M}–{r['start_text']}")
            break
        if r['kind'] in ('class', 'fixed', 'meal', 'sleep', 'break') and r['start'] <= now < r['end']:
            protected_now = dict(
                id=r['id'],
                kind=r['kind'],
                label=r['label'],
                title=r['title'],
                start=r['start'],
                end=r['end'],
                end_text=r['end_text'],
                range_text=r['range_text'],
                event=r['event'],
            )
            break

    recovered_item = None
    if recovered_id is not None:
        item = worklog.get(db, recovered_id)
        if _eligible_work_row(item):
            recovered_item = item

    if ready_queue is None:
        ready_queue = []

    resume_item = None
    if resume_id is not None and not recovered_item:
        item = worklog.get(db, resume_id)
        if _eligible_work_row(item):
            resume_item = item

    snap = snapshot_from_view(view, now, cfg=cfg)
    open_until = snap['open_until']

    # Priority (E2): due commitment > recovery/resume > eligible Next Up > future booking > empty.
    featured = None
    if due_rows:
        row = due_rows[0]
        rem_mins = remaining_booking_minutes(row['event'], now, view=view, cfg_minutes=cfg['minutes'])
        featured = dict(
            kind='due_booking',
            remaining_minutes=rem_mins,
            key=row['id'],
            eyebrow='AUTO-START NOW' if row['automatic'] else 'REMINDER NOW',
            title=row['title'],
            action=((row.get('work') or {}).get('action') or '').strip(),
            checkpoint=((row.get('work') or {}).get('result') or '').strip(),
            course_label=((row.get('work') or {}).get('course_code') or (row.get('work') or {}).get('course_name') or '').strip(),
            profile=((row.get('event') or {}).get('appointment') or {}).get('profile')
                    or ((row.get('event') or {}).get('slot') or {}).get('profile')
                    or ((row.get('work') or {}).get('profile') or cfg.get('profile', 'research')),
            duration_minutes=row['duration_minutes'],
            window_text=f"{row['range_text']} · {_format_minutes_label(row['duration_minutes'])}",
            automatic=row['automatic'],
            needs_review=row['needs_review'],
            continued=row['continued'],
            is_future=False,
            work_id=row.get('work_id'),
            work=row.get('work'),
            event=row['event'],
            row=row,
            candidate=None,
            day=day,
        )
    elif recovered_item:
        featured = dict(
            kind='recovery',
            key=f"task:{recovered_item['id']}",
            eyebrow='INTERRUPTED',
            title=recovered_item['task'],
            action=(recovered_item.get('action') or '').strip(),
            checkpoint=(recovered_item.get('result') or '').strip(),
            course_label='',
            profile=recovered_item.get('profile') or cfg.get('profile', 'research'),
            duration_minutes=None,
            window_text=(f"Open until {open_until['end_text']}" if open_until else ''),
            automatic=False,
            needs_review=False,
            is_future=False,
            work_id=recovered_item['id'],
            work=recovered_item,
            event=None,
            row=None,
            candidate=None,
            day=day,
        )
    elif ready_queue and not resume_item:
        cand = ready_queue[0]
        featured = dict(
            kind='ready_next',
            key=f"candidate:{worklog.candidate_key(cand)}",
            eyebrow='SUGGESTED NEXT',
            title=cand['title'],
            action=(cand.get('action') or '').strip(),
            checkpoint='',
            course_label=(cand.get('course_code') or cand.get('course_name') or '').strip(),
            profile=cand.get('profile') or cfg.get('profile', 'research'),
            duration_minutes=None,
            window_text=(f"Open until {open_until['end_text']}" if open_until else ''),
            automatic=False,
            needs_review=False,
            is_future=False,
            work_id=cand.get('work_id'),
            work=None,
            event=None,
            row=None,
            candidate=cand,
            day=day,
        )
    elif resume_item:
        featured = dict(
            kind='recovery',
            key=f"task:{resume_item['id']}",
            eyebrow='RESUME',
            title=resume_item['task'],
            action=(resume_item.get('action') or '').strip(),
            checkpoint=(resume_item.get('result') or '').strip(),
            course_label='',
            profile=resume_item.get('profile') or cfg.get('profile', 'research'),
            duration_minutes=None,
            window_text=(f"Open until {open_until['end_text']}" if open_until else ''),
            automatic=False,
            needs_review=False,
            is_future=False,
            work_id=resume_item['id'],
            work=resume_item,
            event=None,
            row=None,
            candidate=None,
            day=day,
        )
    elif future_focus_rows:
        row = future_focus_rows[0]
        featured = dict(
            kind='future_booking',
            key=row['id'],
            eyebrow=f"NEXT AT {row['start_text']}",
            title=row['title'],
            action=((row.get('work') or {}).get('action') or '').strip(),
            checkpoint=((row.get('work') or {}).get('result') or '').strip(),
            course_label=((row.get('work') or {}).get('course_code') or (row.get('work') or {}).get('course_name') or '').strip(),
            profile=((row.get('event') or {}).get('appointment') or {}).get('profile')
                    or ((row.get('event') or {}).get('slot') or {}).get('profile')
                    or ((row.get('work') or {}).get('profile') or cfg.get('profile', 'research')),
            duration_minutes=row['duration_minutes'],
            window_text=f"{row['range_text']} · {_format_minutes_label(row['duration_minutes'])}",
            automatic=row['automatic'],
            needs_review=False,
            is_future=True,
            work_id=row.get('work_id'),
            work=row.get('work'),
            event=row['event'],
            row=row,
            candidate=None,
            day=day,
        )

    current_ids = {r['id'] for r in due_rows}
    protected_key = protected_now['id'] if protected_now else None

    upcoming_all = [
        r for r in view['rows']
        if r['kind'] in ('focus', 'class', 'fixed', 'meal', 'sleep', 'break')
        and not r.get('needs_review')
        and r['end'] > now
        and r['id'] not in current_ids
        and r['id'] != protected_key
        and not (r['kind'] == 'focus' and r.get('work') is not None and not _eligible_work_row(r.get('work')))
    ]
    upcoming_all.sort(key=lambda r: (r['start'], r['id']))
    later_rows = upcoming_all[:max(0, future_limit)]
    more_count = max(0, len(upcoming_all) - len(later_rows))

    has_commitments = any(r['kind'] in ('focus', 'class', 'fixed') for r in upcoming_all)
    return dict(
        day=day,
        now=now,
        date_label=f'Today · {now:%a} {now.day} {now:%b}',
        clock_label=f'{now:%H:%M}',
        totals=view['totals'],
        summary_label=_dashboard_summary_label(view['totals']),
        featured=featured,
        current_bookings=due_rows,
        due_rows=due_rows,
        simultaneous_due=due_rows if len(due_rows) > 1 else [],
        needs_review=needs_review,
        protected_now=protected_now,
        open_until=open_until,
        snapshot=snap,
        view=view,
        later_rows=later_rows,
        more_count=more_count,
        future_reminders=future_focus_rows,
        has_conflict=view['totals']['has_conflict'],
        empty_day=bool(featured is None and not has_commitments and not needs_review),
    )
