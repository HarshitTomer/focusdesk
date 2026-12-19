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


def _elapsed_sessions(db, lower_ts, upper_ts):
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
              AND w.archived=0 AND w.outcome != 'Done'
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


def _upcoming_slots(db, day, schedule):
    # A materialized slot is represented by its appointment (including snoozes).
    seen = {row[0] for row in db.execute(
        "SELECT key FROM appointments WHERE key LIKE ? UNION SELECT key FROM slots WHERE key LIKE ?",
        (f'{day}/%', f'{day}/%'))}
    for slot in list(schedule or ()) + agenda.focus_slots(db, day):
        if (slot.get('enabled', True) and day.weekday() in slot.get('days', ())
                and slot.get('time') and f'{day}/{slot_identifier(slot)}' not in seen):
            yield dt.datetime.combine(day, dt.time.fromisoformat(slot['time'])), slot


def manual_window(db, now, cfg):
    """Return the fitted window and an advisory when a break would prevent starting."""
    now = _coerce_now(now)
    args = (db, now, cfg.get('schedule', ()), cfg.get('meals'), cfg.get('routine'))
    window = suggestion_window(*args)
    if not window or window['suggested_minutes'] or window['in_class']:
        return window, ''
    if window.get('in_meal'):
        notice = f"{window['label']} until {window['ends_at']}"
    elif window.get('boundary') in ('meal', 'break'):
        notice = f"{window['next_label']} at {window['next_time']}"
    else:
        return window, ''
    # Recheck commitments hidden by the break, including overlapping classes.
    fitted = suggestion_window(*args, ignore_breaks=True)
    return fitted, notice if not fitted or fitted['suggested_minutes'] else ''


def suggestion_window(db, now, schedule=(), meals=None, routine=None, *, ignore_breaks=False):
    """Fit a suggested start around classes, meals and upcoming appointments."""
    now = _coerce_now(now)
    window = academics.suggestion_window(db, now, meals={'Lunch': None, 'Snacks': None} if routine or ignore_breaks else meals)
    if window and (window['in_class'] or window.get('in_meal')):
        return window
    day = now.date()
    upcoming, names, breaks = [], {}, set()
    last = day + routines.DAY if routine and now.hour >= 18 else day
    appointments = _pending_appointments_by_day(db, day, last, 1)
    for date in dict.fromkeys((day, last)):
        check = now if date == day else agenda.at(date, '00:00')
        slots = list(schedule) + goals.reminder_slots(db, check)
        upcoming.extend(start for start, _ in _upcoming_slots(db, date, slots) if start > now)
        upcoming.extend(start for start, _ in appointments[date] if start > now)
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
        spent_sec = ctx['spent_by_work'].get(wid, 0)
        if w.get('manual_minutes') and w.get('outcome') != "Didn't start":
            spent_sec += w['manual_minutes'] * 60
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


def allocate_item(db, ctx, item, day_free, day_budgets, reserved):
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
    shortfalls = []
    reserved = set()
    for item in queue:
        slots, needed, remaining, estimated, deadline, topics = allocate_item(
            db, ctx, item, day_free, day_budgets, reserved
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
            blocks.append({
                'start': start, 'end': end, 'minutes': size, 'item': item,
                'step': steps[idx] if idx < len(steps) else fallback,
            })
        if remaining and deadline is not None and deadline <= horizon_end:
            shortfalls.append({
                'title': item['title'], 'minutes': remaining,
                'remaining_minutes': needed, 'free_minutes': needed - remaining,
                'estimated': estimated, 'deadline': deadline,
                'work_id': wid, 'assessment_id': item.get('assessment_id'),
            })

    blocks.sort(key=lambda b: (b['start'], b['end']))
    return {'blocks': blocks, 'shortfalls': shortfalls, 'free_minutes': ctx['free_minutes'], 'budget': ctx['budget']}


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
    for _, cid, profile, sec in _elapsed_sessions(db, week_start_ts, now_ts):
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
