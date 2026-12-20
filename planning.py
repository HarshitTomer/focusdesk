"""Read-only seven-day semester planning and weekly review."""
from collections import defaultdict
import datetime as dt

import academics
import agenda
import routines
import goals
from core import MAX_FOCUS_MINUTES, slot_identifier
import worklog


_DAY_START = dt.time(8, 0)
_DAY_END = dt.time(22, 0)
_PLAN_DAYS = 7


def _coerce_now(now):
    """Normalize None, date, datetime, or timestamp to a naive local datetime."""
    if now is None:
        return dt.datetime.now()
    if isinstance(now, dt.datetime):
        return now.astimezone().replace(tzinfo=None) if now.tzinfo is not None else now
    if isinstance(now, dt.date):
        return dt.datetime.combine(now, dt.time.min)
    return dt.datetime.fromtimestamp(now)


def elapsed_sessions(db, lower_ts, upper_ts):
    """Yield (work_id, course_id, profile, seconds) clipped to [lower_ts, upper_ts)."""
    if lower_ts is not None and lower_ts >= upper_ts:
        return
    rows = db.execute(
        """SELECT s.work_id, w.course_id, coalesce(nullif(s.profile, ''), w.profile),
                  s.start, s.finish, b.paused, b.resumed
           FROM sessions s LEFT JOIN work_items w ON w.id=s.work_id
           LEFT JOIN timer_breaks b ON b.session=s.start
           WHERE coalesce(s.outcome, '') != ? AND s.start < ?
           AND (? IS NULL OR s.finish IS NULL OR s.finish > ?)""",
        ("Didn't start", upper_ts, lower_ts, lower_ts),
    )
    for wid, cid, profile, start, finish, paused, resumed in rows:
        floor_ts = start if lower_ts is None else lower_ts
        sec = sum(b - a for a, b in worklog.timer_intervals(db, start, finish, paused, resumed, floor_ts, upper_ts))
        if sec > 0:
            yield wid, cid, profile, sec


def _free_intervals(window_start, window_end, blocked):
    """Return sorted free (start, end) intervals within [window_start, window_end)."""
    if window_start >= window_end:
        return []
    merged = []
    for start, end in sorted(blocked):
        if end <= window_start or start >= window_end:
            continue
        s = max(start, window_start)
        e = min(end, window_end)
        if s >= e:
            continue
        if merged and s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    free = []
    cursor = window_start
    for start, end in merged:
        if start > cursor:
            free.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < window_end:
        free.append((cursor, window_end))
    return free


def _local_dt(value):
    return value.astimezone() if value.tzinfo is not None else value


def _aware_dt(value):
    return value.astimezone()


def _is_active(start, end, now_dt):
    if (start.tzinfo is None) == (end.tzinfo is None) == (now_dt.tzinfo is None):
        return start <= now_dt < end
    return _aware_dt(start) <= _aware_dt(now_dt) < _aware_dt(end)


def _minute_stamp(value):
    return _aware_dt(value).astimezone(dt.timezone.utc).replace(second=0, microsecond=0)


def same_interval(expected, actual):
    """Compare two block intervals at the minute precision shown in suggestions."""
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return False
    if 'start' not in expected or 'end' not in expected or 'start' not in actual or 'end' not in actual:
        return False
    return (
        _minute_stamp(expected['start']) == _minute_stamp(actual['start'])
        and _minute_stamp(expected['end']) == _minute_stamp(actual['end'])
    )


def _block_minutes(block, start_local, end_local):
    minutes = block.get('minutes')
    if minutes is not None:
        return max(0, int(minutes))
    return max(0, int((end_local - start_local).total_seconds() // 60))


def _group_candidate_key(item, fallback_id):
    kind = item.get('kind') if isinstance(item, dict) or hasattr(item, 'get') else None
    if kind:
        ident = item.get(f'{kind}_id')
        if ident is not None:
            return (kind, ident)
    return ('unkeyed', fallback_id)


def _reservation_keys(plan):
    keys = set()
    for idx, block in enumerate((plan or {}).get('reservations') or ()):
        item = block.get('item') or {}
        ck = _group_candidate_key(item, f'res-{idx}')
        keys.add((_aware_dt(block['start']), _aware_dt(block['end']), ck))
    return keys


def _pending_appointments_by_day(db, first_day, last_day, default_minutes):
    """Collect pending appointment time ranges indexed by local date."""
    by_day = defaultdict(list)
    start_ts = int(dt.datetime.combine(first_day, dt.time.min).timestamp())
    end_ts = int(dt.datetime.combine(last_day + dt.timedelta(days=1), dt.time.min).timestamp())
    rows = db.execute(
        f"""SELECT a.planned, a.due, d.planned, d.deadline, a.minutes
            FROM appointments a
            JOIN work_items w ON w.id = a.work_id
            LEFT JOIN study_days d ON d.work_id=a.work_id
            LEFT JOIN courses c ON c.id=w.course_id
            WHERE coalesce(c.archived,0)=0 AND a.decision IN {worklog.PENDING_SQL}
              AND w.archived=0 AND w.outcome != 'Done' AND coalesce(trim(w.waiting_on), '')=''
              AND coalesce(nullif(a.due, 0), a.planned) >= ?
              AND coalesce(nullif(a.due, 0), a.planned) < ?""",
        (*worklog.PENDING_DECISIONS, start_ts - MAX_FOCUS_MINUTES*60, end_ts),
    )
    for planned, due, study_planned, study_deadline, minutes in rows:
        when_ts = due or planned
        start_dt = dt.datetime.fromtimestamp(when_ts)
        dur = minutes or default_minutes
        if study_planned and study_deadline and study_deadline > study_planned:
            dur = max(1, (study_deadline - study_planned) // 60)
        finish = start_dt + dt.timedelta(minutes=dur)
        by_day[start_dt.date()].append((start_dt, finish))
        if finish.date() > start_dt.date() and finish.time() != dt.time():
            by_day[finish.date()].append((start_dt, finish))
    return by_day


def pending_appointments_by_work_day(db, first_day, last_day, default_minutes=25, *,
                                     work_items=None, assessments=None, spent_by_work=None, now=None):
    """Index eligible pending appointments by (work_id, local_date) using saved intervals.

    Covers planned, snoozed, offered, missed and held reminders. Never clips bookings
    to forecast reservations and never subtracts scheduled minutes from actual effort.
    """
    start_ts = int(dt.datetime.combine(first_day, dt.time.min).timestamp())
    end_ts = int(dt.datetime.combine(last_day + dt.timedelta(days=1), dt.time.min).timestamp())
    rows = db.execute(
        f"""SELECT a.key, a.work_id, w.task, a.decision, a.automatic,
                   a.planned, a.due, d.planned, d.deadline, a.minutes, w.estimate_minutes
            FROM appointments a
            JOIN work_items w ON w.id = a.work_id
            LEFT JOIN study_days d ON d.work_id=a.work_id
            LEFT JOIN courses c ON c.id=w.course_id
            WHERE coalesce(c.archived,0)=0 AND a.decision IN {worklog.PENDING_SQL}
              AND w.archived=0 AND w.outcome != 'Done' AND coalesce(trim(w.waiting_on), '')=''
              AND coalesce(nullif(a.due, 0), a.planned) >= ?
              AND coalesce(nullif(a.due, 0), a.planned) < ?""",
        (*worklog.PENDING_DECISIONS, start_ts - MAX_FOCUS_MINUTES * 60, end_ts),
    ).fetchall()
    if not rows:
        return {}

    now_dt = _coerce_now(now)
    now_ts = int(now_dt.timestamp())
    today_start_ts = int(dt.datetime.combine(now_dt.date(), dt.time.min).timestamp())
    work_by_id = {w['id']: w for w in (worklog.list_work(db) if work_items is None else work_items)}
    assess_list = academics.list_assessments(db) if assessments is None else assessments
    assess_by_work = {}
    for a in assess_list:
        if a.get('work_id') and a['work_id'] not in assess_by_work:
            assess_by_work[a['work_id']] = a
    needs_spent = spent_by_work is None and any((r[10] or 0) > 0 for r in rows)
    spent = _session_totals(db, now_ts, today_start_ts)[0] if needs_spent else (spent_by_work or {})

    by_work_day = defaultdict(list)
    for key, wid, title, decision, automatic, planned, due, study_planned, study_deadline, minutes, est_min in rows:
        when_ts = due or planned
        start_dt = dt.datetime.fromtimestamp(when_ts)
        dur = minutes or (10 if '/goal-' in key else default_minutes)
        if study_planned and study_deadline and study_deadline > study_planned:
            dur = max(1, (study_deadline - study_planned) // 60)
        finish = start_dt + dt.timedelta(minutes=dur)

        w = work_by_id.get(wid)
        due_at = academics.effective_deadline(w or {}, assess_by_work.get(wid)) if (w or wid in assess_by_work) else None
        est_value = (w.get('estimate_minutes') if w else est_min) or 0
        if est_value > 0:
            spent_sec = worklog.logged_seconds(w or {'manual_minutes': 0}, spent.get(wid, 0))
            remaining_est = max(0, est_value - spent_sec // 60)
        else:
            remaining_est = None

        record = {
            'key': key,
            'work_id': wid,
            'title': title,
            'decision': decision,
            'automatic': bool(automatic),
            'start': start_dt,
            'end': finish,
            'minutes': dur,
            'due_at': due_at,
            'remaining_estimate': remaining_est,
            'needs_review': decision in ('held', 'missed'),
        }
        day = start_dt.date()
        if first_day <= day <= last_day:
            by_work_day[(wid, day)].append(record)
        end_day = finish.date()
        if end_day > day and finish.time() != dt.time() and first_day <= end_day <= last_day:
            by_work_day[(wid, end_day)].append(record)

    for entries in by_work_day.values():
        entries.sort(key=lambda r: (r['start'], r['key']))
    return dict(by_work_day)


def _upcoming_slots(db, day, schedule):
    # A materialized slot is represented by its appointment (including snoozes).
    seen = {row[0] for row in db.execute(
        "SELECT key FROM appointments WHERE key LIKE ? UNION SELECT key FROM slots WHERE key LIKE ?",
        (f'{day}/%', f'{day}/%'))}
    for slot in list(schedule or ()) + agenda.focus_slots(db, day):
        if (slot.get('enabled', True) and day.weekday() in slot.get('days', ())
                and slot.get('time') and f'{day}/{slot_identifier(slot)}' not in seen):
            yield dt.datetime.combine(day, dt.time.fromisoformat(slot['time'])), slot


def manual_window(db, now, cfg, *, view=None):
    """Return the fitted window and an advisory when a break would prevent starting.

    Bookings, classes, fixed commitments and class travel buffers remain occupied
    even when a meal or break notice is overridden.
    """
    now = _coerce_now(now)
    cfg_minutes = cfg.get('minutes', 25)
    args = (db, now, cfg.get('schedule', ()), cfg.get('meals'), cfg.get('routine'))
    window = suggestion_window(*args, minutes=cfg_minutes, view=view)
    if not window or window['suggested_minutes'] or window['in_class'] or window.get('in_booking'):
        return window, ''
    if window.get('in_meal'):
        notice = f"{window['label']} until {window['ends_at']}"
    elif window.get('boundary') in ('meal', 'break'):
        notice = f"{window['next_label']} at {window['next_time']}"
    else:
        return window, ''
    # Recheck commitments hidden by the break, including bookings and overlapping classes.
    fitted = suggestion_window(*args, ignore_breaks=True, minutes=cfg_minutes, view=view)
    return fitted, notice if not fitted or fitted['suggested_minutes'] else ''


def _booking_occupied(row, day):
    end_dt = row.get('until', row['end'])
    end_text = '24:00' if end_dt.date() > day and end_dt.time() == dt.time(0, 0) else f'{end_dt:%H:%M}'
    return dict(
        in_class=False,
        in_booking=True,
        label=row['title'],
        booking_key=row['id'],
        booking_work_id=row.get('work_id'),
        needs_review=bool(row.get('needs_review')),
        ends_at=end_text,
        end_dt=end_dt,
        available_minutes=0,
        suggested_minutes=0,
    )


def suggestion_window(db, now, schedule=(), meals=None, routine=None, *, ignore_breaks=False,
                      minutes=None, view=None):
    """Fit a suggested start around bookings, classes, travel, meals and upcoming commitments.

    Never passes a 1-minute duration fallback and never releases a held/missed booking
    before its end timestamp. Returns `in_booking=True` distinctly from `in_class`/`in_meal`.
    """
    now = _coerce_now(now)
    day = now.date()
    cfg_minutes = minutes if type(minutes) is int and minutes > 0 else 25

    # Fast path when caller already constructed a day_view (zero duplicate Day queries).
    if view is not None:
        snap = agenda.snapshot_from_view(view, now, cfg={'routine': routine})
        if snap['current_bookings']:
            return _booking_occupied(snap['current_bookings'][0], day)
        for prow in snap['protected_now']:
            kind = prow['kind']
            end_dt = prow.get('until', prow['end'])
            end_text = '24:00' if end_dt.date() > day and end_dt.time() == dt.time(0, 0) else f'{end_dt:%H:%M}'
            if kind == 'class':
                leave_by = prow.get('leave_by')
                if leave_by and now < prow['start']:
                    return dict(in_class=False, next_time=f'{prow["start"]:%H:%M}', next_label=prow['title'],
                                boundary='class', gap_minutes=max(0, int((prow['start'] - now).total_seconds() // 60)),
                                available_minutes=0, suggested_minutes=0)
                return dict(in_class=True, label=prow['title'], ends_at=end_text,
                            available_minutes=0, suggested_minutes=0)
            if kind in ('meal', 'sleep', 'break'):
                if not ignore_breaks:
                    return dict(in_class=False, in_meal=True, label=prow['label'] or prow['title'], ends_at=end_text,
                                available_minutes=0, suggested_minutes=0)
            else:
                return dict(in_class=False, in_meal=True, in_fixed=True, label=prow['title'], ends_at=end_text,
                            available_minutes=0, suggested_minutes=0)
        # Find nearest non-ignored future boundary from the same view.
        upcoming_b = []
        for row in view['rows']:
            kind = row['kind']
            if kind in ('live', 'logged', 'deadline'):
                continue
            if kind in ('meal', 'sleep', 'break') and ignore_breaks:
                continue
            eff = row.get('leave_by') or row.get('raw_start', row['start'])
            raw_s = row.get('raw_start', row['start'])
            if eff > now:
                is_cls = kind == 'class'
                b_at = raw_s if is_cls else eff
                if b_at > now:
                    upcoming_b.append((
                        b_at,
                        kind,
                        row['title'],
                        int((raw_s - eff).total_seconds() // 60) if is_cls else 0,
                    ))
        if not upcoming_b:
            return None
        b_at, b_kind, b_label, buf = min(upcoming_b, key=lambda x: x[0] - dt.timedelta(minutes=x[3]))
        gap = max(0, int((b_at - now).total_seconds() // 60))
        avail = max(0, gap - buf)
        boundary = 'class' if b_kind == 'class' else (
            'meal' if b_kind == 'meal' else ('break' if b_kind in ('break', 'sleep') else 'reminder'))
        return dict(in_class=False, next_time=b_at.strftime('%H:%M'), next_label=b_label,
                    boundary=boundary, gap_minutes=gap, available_minutes=avail,
                    suggested_minutes=min(avail, MAX_FOCUS_MINUTES) if avail >= 10 else 0)

    # Check active bookings first (appointments including held/missed + unmaterialized slots).
    last = day + routines.DAY if routine and now.hour >= 18 else day
    prev_day = day - routines.DAY
    active_bookings = []
    appt_rows = db.execute(
        f"""SELECT a.key, a.work_id, w.task, a.decision, a.planned, a.due,
                   d.planned, d.deadline, a.minutes
            FROM appointments a
            JOIN work_items w ON w.id = a.work_id
            LEFT JOIN study_days d ON d.work_id = a.work_id
            LEFT JOIN courses c ON c.id = w.course_id
            WHERE coalesce(c.archived,0)=0 AND a.decision IN {worklog.PENDING_SQL}
              AND w.archived=0 AND w.outcome != 'Done' AND coalesce(trim(w.waiting_on), '')=''
              AND coalesce(nullif(a.due, 0), a.planned) >= ?
              AND coalesce(nullif(a.due, 0), a.planned) < ?""",
        (*worklog.PENDING_DECISIONS, int(agenda.at(prev_day, '00:00').timestamp()),
         int(agenda.at(last + routines.DAY, '00:00').timestamp())),
    ).fetchall()
    upcoming, names, breaks = [], {}, set()
    for key, wid, title, decision, planned, due, s_plan, s_dead, appt_min in appt_rows:
        start_dt = dt.datetime.fromtimestamp(due or planned)
        sm = {wid: int((s_dead - s_plan) // 60)} if (s_plan and s_dead and s_dead > s_plan) else None
        dur = agenda.resolve_occurrence_minutes(
            cfg_minutes, appt={'key': key, 'work_id': wid, 'minutes': appt_min}, study_minutes_by_work=sm,
        )
        end_dt = start_dt + dt.timedelta(minutes=dur)
        if start_dt <= now < end_dt:
            active_bookings.append(dict(
                id=key, work_id=wid, title=title, needs_review=decision in ('held', 'missed'),
                end=end_dt, until=end_dt,
            ))
        elif start_dt > now:
            upcoming.append(start_dt)
            names.setdefault(start_dt, title or 'Reminder')
    for date in dict.fromkeys((prev_day, day, last)):
        check = now if date == day else agenda.at(date, '00:00')
        slots = list(schedule) + goals.reminder_slots(db, check)
        for slot_start, slot in _upcoming_slots(db, date, slots):
            dur = agenda.resolve_occurrence_minutes(cfg_minutes, slot=slot)
            slot_end = slot_start + dt.timedelta(minutes=dur)
            if slot_start <= now < slot_end:
                active_bookings.append(dict(
                    id=f'{date}/{slot_identifier(slot)}',
                    work_id=None,
                    title=slot.get('task') or 'Scheduled focus',
                    needs_review=False,
                    end=slot_end,
                    until=slot_end,
                ))
            elif slot_start > now and date in (day, last):
                upcoming.append(slot_start)
                names.setdefault(slot_start, slot.get('task') or 'Reminder')
    if active_bookings:
        active_bookings.sort(key=lambda b: (b['until'], b['id']))
        return _booking_occupied(active_bookings[0], day)

    window = academics.suggestion_window(db, now, meals={'Lunch': None, 'Snacks': None} if routine or ignore_breaks else meals)
    if window and (window['in_class'] or window.get('in_meal')):
        return window
    for date in dict.fromkeys((day, last)):
        quiet = [(a, b, block['title'], block['kind'] == 'break')
                 for a, b, block in agenda.quiet_blocks(db, date)]
        if not ignore_breaks:
            quiet.extend((a, b, label, True) for a, b, label, _ in routines.windows(routine, date))
        for start, end, label, is_break in quiet:
            if is_break and ignore_breaks:
                continue
            if start <= now < end:
                return dict(in_class=False, in_meal=True, label=label, ends_at=end.strftime('%H:%M'),
                            available_minutes=0, suggested_minutes=0)
            if start > now:
                upcoming.append(start)
                names[start] = label
                if is_break:
                    breaks.add(start)
    if not upcoming:
        return window
    next_time = min(upcoming)
    gap = int((next_time - now).total_seconds() // 60)
    if window and window['available_minutes'] <= gap:
        return window
    return dict(in_class=False, next_time=next_time.strftime('%H:%M'), next_label=names.get(next_time, 'Reminder'),
                boundary='break' if next_time in breaks else 'reminder', gap_minutes=gap, available_minutes=gap,
                suggested_minutes=min(gap, MAX_FOCUS_MINUTES) if gap >= 10 else 0)


def _day_free_intervals(db, day, now_dt, block_minutes, schedule, appts_by_day, meals=None, routine=None):
    # Sleep intervals clip both ends of the day, including a previous late night.
    window_start = now_dt if day == now_dt.date() else dt.datetime.combine(day, dt.time() if routine else _DAY_START)
    window_end = agenda.at(day+routines.DAY, '00:00') if routine else dt.datetime.combine(day, _DAY_END)
    if window_start >= window_end:
        return []

    blocked = list(appts_by_day.get(day, ()))
    blocked.extend((start, end) for start, end, _ in agenda.quiet_blocks(db, day))
    blocked.extend((a, b) for a, b, _, _ in routines.windows(routine, day))
    for _, meal_start, meal_end in (() if routine else academics.meal_windows(meals)):
        blocked.append((dt.datetime.combine(day, meal_start), dt.datetime.combine(day, meal_end)))

    for occ in academics.day_classes(db, day, now=now_dt, include_cancelled=False):
        cls_start = dt.datetime.combine(day, dt.time.fromisoformat(occ['start_time']))
        cls_end = dt.datetime.combine(day, dt.time.fromisoformat(occ['end_time']))
        blocked.append((cls_start - dt.timedelta(minutes=academics.CLASS_BUFFER_MINUTES), cls_end))

    for owner in (day-routines.DAY, day):
        reference = now_dt if owner == now_dt.date() else agenda.at(owner, '08:00')
        slots = list(schedule) + goals.reminder_slots(db, reference)
        for sched_start, slot in _upcoming_slots(db, owner, slots):
            dur = slot.get('minutes') or (10 if slot.get('goal_id') else block_minutes)
            blocked.append((sched_start, sched_start + dt.timedelta(minutes=dur)))

    return _free_intervals(window_start, window_end, blocked)


def _open_subtasks_by_work(db):
    out = defaultdict(list)
    for wid, title in db.execute(
        'SELECT work_id, title FROM subtasks WHERE work_id IS NOT NULL AND done = 0 ORDER BY id ASC'
    ):
        if title:
            out[wid].append(title)
    return out


def _session_totals(db, upper_ts, today_start_ts, bedtime_ts=None):
    """Batch-load elapsed seconds per work item, today total, and pre-bedtime total."""
    rows = db.execute(
        """SELECT s.work_id, s.start, s.finish, b.paused, b.resumed
           FROM sessions s LEFT JOIN timer_breaks b ON b.session=s.start
           WHERE coalesce(s.outcome, '') != ? AND s.start < ?""",
        ("Didn't start", upper_ts),
    ).fetchall()
    gaps = defaultdict(list)
    for offset in range(0, len(rows), 500):
        starts = [r[1] for r in rows[offset:offset + 500]]
        places = ','.join('?' for _ in starts)
        for session, begin, end in db.execute(
            f'SELECT session, paused, resumed FROM focus_pauses WHERE session IN ({places})', starts
        ):
            gaps[session].append((begin, end))
    spent_by_work = defaultdict(int)
    today_sec = early_sec = 0
    for wid, start, finish, paused, resumed in rows:
        spans = list(worklog._active_intervals(
            start, finish, paused, resumed, start, upper_ts, list(gaps.get(start, ()))
        ))
        if wid is not None:
            spent_by_work[wid] += sum(b - a for a, b in spans)
        if finish is None or finish > today_start_ts:
            today_sec += sum(max(0, min(b, upper_ts) - max(a, today_start_ts)) for a, b in spans)
            if bedtime_ts is not None:
                early_sec += sum(max(0, min(b, bedtime_ts) - max(a, today_start_ts)) for a, b in spans)
    return spent_by_work, today_sec, early_sec


def _item_effort(db, item, ctx):
    """Return (needed_minutes, deadline_dt, estimated, topics) for one Next Up item."""
    wid = item.get('work_id')
    aid = item.get('assessment_id')
    cid = item.get('course_id')
    w = ctx['work_by_id'].get(wid) if wid is not None else None
    a = ctx['assess_by_id'].get(aid) if aid is not None else None

    stamp = academics.effective_deadline(w or {}, a) if (w or a) else item.get('due_at')
    deadline = dt.datetime.fromtimestamp(stamp) if stamp is not None else None

    has_estimate = bool(w and (w.get('estimate_minutes') or 0) > 0)
    topics = []
    if aid is not None and cid is not None and (ctx.get('load_topics') or not has_estimate):
        if cid not in ctx['topics_cache']:
            ctx['topics_cache'][cid] = academics.unfinished_topics(db, cid, limit=3)
        topics = ctx['topics_cache'][cid]

    if has_estimate:
        spent_sec = worklog.logged_seconds(w, ctx['spent_by_work'].get(wid, 0))
        needed = max(0, w['estimate_minutes'] - spent_sec // 60)
        estimated = False
    elif aid is not None:
        needed = max(1, len(topics)) * ctx['block_minutes']
        estimated = True
    else:
        needed = ctx['block_minutes']
        estimated = True

    if item.get('remaining_minutes') and item.get('kind') == 'goal':
        needed = min(needed, item['remaining_minutes'])
        if needed == item['remaining_minutes']:
            estimated = False
    return needed, deadline, estimated, topics


def _take_slot(free_list, day_budget, chunk, deadline, rest):
    """Consume the earliest free slot of `chunk` minutes within budget and deadline."""
    if day_budget < chunk:
        return None
    for idx, (f_start, f_end) in enumerate(free_list):
        limit_end = min(f_end, deadline) if deadline is not None else f_end
        avail = int((limit_end - f_start).total_seconds() // 60)
        if avail >= chunk:
            slot_end = f_start + dt.timedelta(minutes=chunk)
            if slot_end + rest < f_end:
                free_list[idx] = (slot_end + rest, f_end)
            else:
                free_list.pop(idx)
            return f_start, slot_end
    return None


def options_from_config(cfg):
    """Return shared planning keyword arguments from app configuration."""
    return {
        'minutes': cfg['minutes'],
        'daily_minutes': cfg['daily_goal_minutes'],
        'break_minutes': cfg['break_minutes'],
        'schedule': cfg['schedule'],
        'meals': cfg.get('meals'),
        'routine': cfg.get('routine'),
    }


def build_context(db, now=None, minutes=25, daily_minutes=120, schedule=(), break_minutes=5,
                  meals=None, routine=None, *, work_items=None, assessments=None,
                  include_calendar=True, load_topics=True, load_spent=True):
    """Prefetch shared planning state for Study Plan and Next Up shortfall tie-breaking."""
    block_minutes = int(minutes)
    if block_minutes <= 0:
        raise ValueError('minutes must be positive.')
    daily_cap = max(0, int(daily_minutes))

    now_dt = _coerce_now(now)
    now_ts = int(now_dt.timestamp())
    today = now_dt.date()
    today_str = today.isoformat()
    today_start_ts = int(dt.datetime.combine(today, dt.time.min).timestamp())
    days = [today + dt.timedelta(days=i) for i in range(_PLAN_DAYS)]
    horizon_end = dt.datetime.combine(today + dt.timedelta(days=_PLAN_DAYS), dt.time.min)

    work_items = worklog.list_work(db) if work_items is None else work_items
    assessments = academics.list_assessments(db) if assessments is None else assessments

    bedtime = bedtime_ts = None
    if routine and include_calendar:
        # Match calendar-day totals in Goals and report early timer work before bedtime.
        yesterday = today - routines.DAY
        _, bed = routines.awake(yesterday, routines.profile(routine, yesterday))
        if bed.date() == today and bed.time() > dt.time():
            bedtime = bed
            bedtime_ts = min(now_ts, int(bed.timestamp()))

    if include_calendar or load_spent:
        spent_by_work, timer_today_sec, early_sec = _session_totals(db, now_ts, today_start_ts, bedtime_ts)
    else:
        spent_by_work, timer_today_sec, early_sec = {}, 0, 0

    manual_today_min = sum(
        w['manual_minutes']
        for w in work_items
        if w.get('manual_minutes') and w.get('manual_day') == today_str and w.get('outcome') != "Didn't start"
    )
    done_today_min = timer_today_sec // 60 + manual_today_min
    day_budgets = [max(0, daily_cap - done_today_min)] + [daily_cap] * (_PLAN_DAYS - 1)
    budget = dict(limit=daily_cap, logged=done_today_min, remaining=day_budgets[0])
    if bedtime is not None:
        budget.update(bedtime=bedtime, before_bed=early_sec // 60)

    schedule = list(schedule or ())
    appts_by_day = _pending_appointments_by_day(db, days[0], days[-1], block_minutes) if include_calendar else {}
    day_free = [
        _day_free_intervals(db, day, now_dt, block_minutes, schedule, appts_by_day, meals, routine)
        for day in days
    ] if include_calendar else [[] for _ in days]

    # Capture availability before clipping day 0 to the default 08:00 start.
    free_now = next((int((end - now_dt).total_seconds() // 60)
                     for start, end in day_free[0] if start == now_dt), 0)
    if include_calendar:
        morning = dt.datetime.combine(today, dt.time() if routine else _DAY_START)
        day_free[0] = [(max(start, morning), end) for start, end in day_free[0] if end > morning]

    return {
        'now_dt': now_dt, 'now_ts': now_ts, 'days': days, 'horizon_end': horizon_end,
        'block_minutes': block_minutes, 'daily_cap': daily_cap,
        'rest': dt.timedelta(minutes=max(0, break_minutes)),
        'schedule': schedule, 'meals': meals, 'routine': routine,
        'work_items': work_items, 'work_by_id': {w['id']: w for w in work_items},
        'assessments': assessments, 'assess_by_id': {a['id']: a for a in assessments},
        'spent_by_work': spent_by_work, 'topics_cache': {}, 'load_topics': load_topics,
        'appts_by_day': appts_by_day, 'bounds_by_day': {}, 'day_free': day_free,
        'day_budgets': day_budgets, 'free_minutes': free_now, 'budget': budget,
    }


def allocate_item(db, ctx, item, day_free, day_budgets, reserved, *, reserved_slots=None):
    """Allocate one item into mutable day_free/day_budgets under current constraints."""
    needed, deadline, estimated, topics = _item_effort(db, item, ctx)
    if not needed or (deadline is not None and deadline <= ctx['now_dt']):
        return [], needed, needed, estimated, deadline, topics
    days = ctx['days']
    block_minutes = ctx['block_minutes']
    daily_cap = ctx['daily_cap']
    rest = ctx['rest']
    remaining = needed
    # One block per day first, then fill gaps before the deadline.
    slots = []
    earliest = dt.datetime.fromtimestamp(item['not_before']) if item.get('not_before') else None
    if earliest and earliest.date() in days and earliest not in reserved:
        # Reserve the reminder's own first block once without ignoring constraints.
        idx = days.index(earliest.date())
        if idx not in ctx['bounds_by_day']:
            ctx['bounds_by_day'][idx] = _day_free_intervals(
                db, earliest.date(), ctx['now_dt'], block_minutes, ctx['schedule'], {}, ctx['meals'], ctx['routine']
            )
        end = next((b for a, b in ctx['bounds_by_day'][idx] if a <= earliest < b), earliest)
        spans = ctx['appts_by_day'].get(earliest.date(), ())
        if any(a < earliest < b for a, b in spans):
            end = earliest
        other = [a for a, b in spans if a > earliest]
        until = min(t for t in (end, deadline, *other) if t is not None)
        duration = (ctx['work_by_id'].get(item.get('work_id')) or {}).get('reminder_minutes') or block_minutes
        size = min(remaining, duration, day_budgets[idx], int((until - earliest).total_seconds() // 60))
        if size > 0 and (ctx['routine'] or earliest.time() >= _DAY_START):
            reserved.add(earliest)
            occupied = earliest + dt.timedelta(minutes=size)
            slots.append((earliest, occupied, size))
            if reserved_slots is not None:
                reserved_slots.add((earliest, occupied, size))
            day_free[idx] = [(max(a, occupied + rest) if a >= earliest else a, b)
                             for a, b in day_free[idx] if a < earliest or b > occupied + rest]
            day_budgets[idx] -= size
            remaining -= size
    for spread in (True, False):
        for idx, free in enumerate(day_free):
            if earliest and days[idx] < earliest.date():
                continue
            if earliest and days[idx] == earliest.date():
                free = [span for span in free if span[0] >= earliest]
            while remaining and day_budgets[idx]:
                size = min(remaining, block_minutes, daily_cap)
                slot = _take_slot(free, day_budgets[idx], size, deadline, rest)
                if not slot and deadline and not spread:
                    # Rescue usable gaps before a deadline, leaving tiny gaps free.
                    gap = max((int((min(end, deadline) - start).total_seconds() // 60)
                               for start, end in free), default=0)
                    size = min(size, day_budgets[idx], gap)
                    if size >= 10:
                        slot = _take_slot(free, day_budgets[idx], size, deadline, rest)
                if not slot:
                    break
                day_budgets[idx] -= size
                remaining -= size
                slots.append((*slot, size))
                if spread:
                    break
            if earliest and days[idx] == earliest.date():
                day_free[idx] = [span for span in day_free[idx] if span[0] < earliest] + free
    return slots, needed, remaining, estimated, deadline, topics


def item_shortfall(db, ctx, item, day_free, day_budgets, reserved):
    """Return shortfall minutes within the 7-day plan horizon for one candidate."""
    _, _, remaining, _, deadline, _ = allocate_item(db, ctx, item, day_free, day_budgets, reserved)
    return remaining if remaining and deadline is not None and deadline <= ctx['horizon_end'] else 0


def build_plan(db, now=None, minutes=25, daily_minutes=120, schedule=(), break_minutes=5, meals=None, routine=None):
    """Build a read-only 7-day study plan from Next Up, timetable, goals, and constraints."""
    ctx = build_context(db, now=now, minutes=minutes, daily_minutes=daily_minutes,
                        schedule=schedule, break_minutes=break_minutes, meals=meals, routine=routine)
    subtasks_by_work = _open_subtasks_by_work(db)
    queue = worklog.next_up(db, now=ctx['now_dt'], ready_only=True, limit=None, respect_order=False,
                            planning=True, minutes=minutes, daily_minutes=daily_minutes,
                            schedule=schedule, break_minutes=break_minutes, meals=meals, routine=routine,
                            plan_context=ctx)
    day_free = ctx['day_free']
    day_budgets = ctx['day_budgets']
    horizon_end = ctx['horizon_end']
    blocks = []
    reservations = []
    shortfalls = []
    reserved = set()
    for item in queue:
        item_reserved = set()
        slots, needed, remaining, estimated, deadline, topics = allocate_item(
            db, ctx, item, day_free, day_budgets, reserved, reserved_slots=item_reserved
        )
        wid = item.get('work_id')
        w = ctx['work_by_id'].get(wid) if wid is not None else None
        # Put the saved next action and checklist ahead of topic suggestions.
        steps = list(dict.fromkeys(
            step for step in [(w or {}).get('action', ''), *subtasks_by_work.get(wid, []),
                              *(topic['title'] for topic in topics)] if step
        ))
        fallback = item.get('action') or worklog.smaller_step(item['title'])
        for idx, (start, end, size) in enumerate(sorted(slots)):
            block = {
                'start': start, 'end': end, 'minutes': size, 'item': item,
                'step': steps[idx] if idx < len(steps) else fallback,
            }
            blocks.append(block)
            if (start, end, size) in item_reserved:
                reservations.append(block)
        if remaining and deadline is not None and deadline <= horizon_end:
            shortfalls.append({
                'title': item['title'], 'minutes': remaining,
                'remaining_minutes': needed, 'free_minutes': needed - remaining,
                'estimated': estimated, 'deadline': deadline,
                'work_id': wid, 'assessment_id': item.get('assessment_id'),
            })

    blocks.sort(key=lambda b: (b['start'], b['end']))
    reservations.sort(key=lambda b: (b['start'], b['end']))
    return {
        'blocks': blocks,
        'reservations': reservations,
        'shortfalls': shortfalls,
        'free_minutes': ctx['free_minutes'],
        'budget': ctx['budget'],
    }


def _make_group(day, key, blocks, now_dt, *, include_start, available, has_current_non_res, window, plan_data):
    ordered = sorted(blocks, key=lambda b: (_aware_dt(b['start']), _aware_dt(b['end'])))
    first = ordered[0]
    item = first.get('item') or {}
    title = str(item.get('title') or 'Untitled task')
    step = next((str(b.get('step') or '').strip() for b in ordered if str(b.get('step') or '').strip()), '')
    total_minutes = sum(_block_minutes(b, _local_dt(b['start']), _local_dt(b['end'])) for b in ordered)
    is_future_reminder = bool(item.get('not_before'))

    start_block = None
    start_minutes = 0
    start_active = False
    start_reason = ''
    if include_start and not is_future_reminder:
        candidate = next((b for b in ordered if _aware_dt(b['end']) > _aware_dt(now_dt)), None)
        if candidate is not None:
            is_act = _is_active(candidate['start'], candidate['end'], now_dt)
            blk_mins = _block_minutes(candidate, _local_dt(candidate['start']), _local_dt(candidate['end']))
            now_local = _local_dt(now_dt)
            offered, start_reason = worklog.suggestion_fit(item, window, blk_mins, now_local)
            if offered > 0:
                break_notice = plan_data.get('break_notice')
                free_minutes = plan_data.get('free_minutes')
                if break_notice:
                    cap = plan_data.get('manual_minutes') if window is not None else available
                elif is_act:
                    cap = available if available > 0 else blk_mins
                    if free_minutes is not None:
                        cap = min(cap, free_minutes)
                else:
                    cap = free_minutes
                    if cap is None and (window is None or has_current_non_res):
                        cap = available
                if cap is not None and cap < offered:
                    if cap <= 0 or ((not is_act or break_notice) and cap < 10):
                        offered = 0
                    else:
                        offered = cap
                    start_reason = ''
            if offered > 0:
                start_block = candidate
                start_minutes = offered
                start_active = is_act

    return {
        'day': day,
        'key': key,
        'item': item,
        'title': title,
        'step': step,
        'blocks': ordered,
        'count': len(ordered),
        'total_minutes': total_minutes,
        'is_future_reminder': is_future_reminder,
        'start_block': start_block,
        'start_minutes': start_minutes,
        'start_active': start_active,
        'start_reason': start_reason,
        'due_at': item.get('due_at'),
    }


def present_plan(plan, now=None, appointments=None, *, window=None):
    """Transform a raw study plan into separated booked links and grouped optional suggestions.

    Excludes reminder reservation rows and suppresses extra suggestions for any work ID
    that already has a pending reminder on that local date. Groups remaining ideas by
    (local_date, candidate_key) — never by title — keeping individual ranges distinct.
    """
    now_dt = now if isinstance(now, dt.datetime) else _coerce_now(now)
    today_date = _local_dt(now_dt).date()
    plan_data = plan or {}
    appts = appointments or {}
    res_keys = _reservation_keys(plan_data)
    raw_blocks = sorted(
        list(plan_data.get('blocks') or ()),
        key=lambda b: (_aware_dt(b['start']), _aware_dt(b['end'])),
    )

    current_non_res = None
    for idx, block in enumerate(raw_blocks):
        item = block.get('item') or {}
        ck = _group_candidate_key(item, idx)
        is_res = bool(block.get('reserved')) or (_aware_dt(block['start']), _aware_dt(block['end']), ck) in res_keys
        if not is_res and _is_active(block['start'], block['end'], now_dt):
            current_non_res = block
            break

    if plan_data.get('break_notice'):
        available = plan_data.get('manual_minutes', MAX_FOCUS_MINUTES)
    elif current_non_res is not None:
        available = _block_minutes(
            current_non_res, _local_dt(current_non_res['start']), _local_dt(current_non_res['end'])
        )
    else:
        available = plan_data.get('free_minutes', 0)

    booked_by_key = {}
    for (wid, day), entries in appts.items():
        if day == today_date:
            for entry in entries:
                booked_by_key[(entry['key'], day)] = entry

    today_buckets = defaultdict(list)
    future_buckets = defaultdict(lambda: defaultdict(list))
    for idx, block in enumerate(raw_blocks):
        item = block.get('item') or {}
        ck = _group_candidate_key(item, idx)
        is_res = bool(block.get('reserved')) or (_aware_dt(block['start']), _aware_dt(block['end']), ck) in res_keys
        active = _is_active(block['start'], block['end'], now_dt)
        day = _local_dt(block['start']).date()
        wid = item.get('work_id')

        day_bookings = appts.get((wid, day)) if wid is not None else None
        if not day_bookings and wid is not None and day < today_date and active:
            day_bookings = appts.get((wid, today_date))
        if day_bookings:
            if day == today_date or (day < today_date and active):
                for entry in day_bookings:
                    booked_by_key[(entry['key'], today_date)] = entry
            continue
        if is_res:
            continue

        if day == today_date or (day < today_date and active):
            today_buckets[ck].append(block)
        elif day > today_date:
            future_buckets[day][ck].append(block)

    has_current_non_res = current_non_res is not None
    today_groups = [
        _make_group(today_date, key, blocks, now_dt, include_start=True,
                    available=available, has_current_non_res=has_current_non_res,
                    window=window, plan_data=plan_data)
        for key, blocks in today_buckets.items()
    ]
    today_groups.sort(key=lambda g: (_aware_dt(g['blocks'][0]['start']),
                                     _aware_dt(g['blocks'][0]['end']), str(g['key'])))

    future_days = {}
    for day in sorted(future_buckets):
        groups = [
            _make_group(day, key, blocks, now_dt, include_start=False,
                        available=0, has_current_non_res=False,
                        window=None, plan_data=plan_data)
            for key, blocks in future_buckets[day].items()
        ]
        groups.sort(key=lambda g: (_aware_dt(g['blocks'][0]['start']),
                                   _aware_dt(g['blocks'][0]['end']), str(g['key'])))
        future_days[day] = groups

    booked = sorted(booked_by_key.values(), key=lambda b: (_aware_dt(b['start']), b['key']))
    return {
        'today_groups': today_groups,
        'future_days': future_days,
        'booked': booked,
        'shortfalls': list(plan_data.get('shortfalls') or ()),
        'budget': plan_data.get('budget'),
        'free_minutes': plan_data.get('free_minutes', 0),
        'break_notice': plan_data.get('break_notice'),
        'manual_minutes': plan_data.get('manual_minutes'),
    }


def weekly_review(db, now=None):
    """Summarize logged course minutes, neglected courses, research time, and Done items since Monday."""
    now_dt = _coerce_now(now)
    now_ts = int(now_dt.timestamp())
    today = now_dt.date()
    monday = today - dt.timedelta(days=today.weekday())
    monday_str = monday.isoformat()
    today_str = today.isoformat()
    week_start_ts = int(dt.datetime.combine(monday, dt.time.min).timestamp())

    course_seconds = defaultdict(int)
    research_seconds = 0
    for _, cid, profile, sec in elapsed_sessions(db, week_start_ts, now_ts):
        if cid is not None:
            course_seconds[cid] += sec
        if profile == 'research':
            research_seconds += sec

    results = 0
    for w in worklog.list_work(db):
        if w.get('manual_minutes') and monday_str <= (w.get('manual_day') or '') <= today_str:
            if w.get('outcome') != "Didn't start":
                if w.get('course_id') is not None:
                    course_seconds[w['course_id']] += w['manual_minutes'] * 60
                if w.get('profile') == 'research':
                    research_seconds += w['manual_minutes'] * 60
        if w.get('outcome') == 'Done':
            done_day = w.get('done_on') or dt.date.fromtimestamp(w['updated']).isoformat()
            if monday_str <= done_day <= today_str:
                results += 1

    courses = []
    for course in academics.all_courses(db, include_archived=False):
        start_day = course.get('start_day') or ''
        end_day = course.get('end_day') or ''
        is_current = (not start_day or start_day <= today_str) and (not end_day or end_day >= today_str)
        logged_sec = course_seconds.get(course['id'], 0)
        if not is_current and logged_sec == 0:
            continue
        courses.append({
            'id': course['id'],
            'label': academics.course_label(course),
            'minutes': logged_sec // 60,
            'neglected': bool(is_current and logged_sec == 0),
        })

    return {
        'since': monday,
        'courses': courses,
        'research_minutes': research_seconds // 60,
        'results': results,
    }
