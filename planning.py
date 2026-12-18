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


def suggestion_window(db, now, schedule=(), meals=None, routine=None):
    """Fit a suggested start around classes, meals and upcoming appointments."""
    now = _coerce_now(now)
    window = academics.suggestion_window(db, now, meals={'Lunch': None, 'Snacks': None} if routine else meals)
    if window and (window['in_class'] or window.get('in_meal')):
        return window
    day = now.date()
    upcoming, names = [], {}
    last = day + routines.DAY if routine and now.hour >= 18 else day
    appointments = _pending_appointments_by_day(db, day, last, 1)
    for date in dict.fromkeys((day, last)):
        check = now if date == day else agenda.at(date, '00:00')
        slots = list(schedule) + goals.reminder_slots(db, check)
        upcoming.extend(start for start, _ in _upcoming_slots(db, date, slots) if start > now)
        upcoming.extend(start for start, _ in appointments[date] if start > now)
        quiet = [(a, b, block['title']) for a, b, block in agenda.quiet_blocks(db, date)]
        quiet.extend((a, b, label) for a, b, label, _ in routines.windows(routine, date))
        for start, end, label in quiet:
            if start <= now < end:
                return dict(in_class=False, in_meal=True, label=label, ends_at=end.strftime('%H:%M'),
                            available_minutes=0, suggested_minutes=0)
            if start > now:
                upcoming.append(start)
                names[start] = label
    if not upcoming:
        return window
    next_time = min(upcoming)
    gap = int((next_time - now).total_seconds() // 60)
    if window and window['available_minutes'] <= gap:
        return window
    return dict(in_class=False, next_time=next_time.strftime('%H:%M'), next_label=names.get(next_time, 'Reminder'),
                boundary='reminder', gap_minutes=gap, available_minutes=gap,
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


def _item_plan_spec(db, item, work_by_id, assess_by_id, spent_by_work, topics_cache, subtasks_by_work, block_minutes):
    """Determine (needed_minutes, deadline_dt, steps, fallback) for one Next Up item."""
    wid = item.get('work_id')
    aid = item.get('assessment_id')
    cid = item.get('course_id')
    w = work_by_id.get(wid) if wid is not None else None
    a = assess_by_id.get(aid) if aid is not None else None

    stamp = academics.effective_deadline(w or {}, a)
    deadline = dt.datetime.fromtimestamp(stamp) if stamp is not None else None

    topics = []
    if aid is not None and cid is not None:
        if cid not in topics_cache:
            topics_cache[cid] = academics.unfinished_topics(db, cid, limit=3)
        topics = topics_cache[cid]

    if w and (w.get('estimate_minutes') or 0) > 0:
        spent_sec = spent_by_work.get(wid, 0)
        if w.get('manual_minutes') and w.get('outcome') != "Didn't start":
            spent_sec += w['manual_minutes'] * 60
        needed = max(0, w['estimate_minutes'] - spent_sec // 60)
    elif aid is not None:
        needed = max(1, len(topics)) * block_minutes
    else:
        needed = block_minutes

    # Put the saved next action and checklist ahead of topic suggestions.
    steps = [(w or {}).get('action', ''), *subtasks_by_work.get(wid, [])]
    steps.extend(topic['title'] for topic in topics)
    steps = list(dict.fromkeys(step for step in steps if step))
    fallback = item.get('action') or worklog.smaller_step(item['title'])
    if item.get('remaining_minutes') and item['kind'] == 'goal':
        needed = min(needed, item['remaining_minutes'])
    return needed, deadline, steps, fallback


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


def build_plan(db, now=None, minutes=25, daily_minutes=120, schedule=(), break_minutes=5, meals=None, routine=None):
    """Build a read-only 7-day study plan from Next Up, timetable, goals, and constraints."""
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

    work_items = worklog.list_work(db)
    work_by_id = {w['id']: w for w in work_items}
    assess_by_id = {a['id']: a for a in academics.list_assessments(db)}
    subtasks_by_work = _open_subtasks_by_work(db)

    timer_today_sec = sum(sec for _, _, _, sec in _elapsed_sessions(db, today_start_ts, now_ts))
    manual_today_min = sum(
        w['manual_minutes']
        for w in work_items
        if w.get('manual_minutes') and w.get('manual_day') == today_str and w.get('outcome') != "Didn't start"
    )
    done_today_min = timer_today_sec // 60 + manual_today_min
    day_budgets = [max(0, daily_cap - done_today_min)] + [daily_cap] * (_PLAN_DAYS - 1)

    # A routine can straddle midnight. Match the calendar-day totals in
    # Goals and explain the early part of today's total without charging it twice.
    budget = dict(limit=daily_cap, logged=done_today_min, remaining=day_budgets[0])
    if routine:
        yesterday = today - routines.DAY
        _, bedtime = routines.awake(yesterday, routines.profile(routine, yesterday))
        if bedtime.date() == today and bedtime.time() > dt.time():
            until = min(now_ts, int(bedtime.timestamp()))
            early = sum(sec for *_, sec in _elapsed_sessions(db, today_start_ts, until))
            budget.update(bedtime=bedtime, before_bed=early // 60)

    spent_by_work = defaultdict(int)
    for wid, _, _, sec in _elapsed_sessions(db, None, now_ts):
        if wid is not None:
            spent_by_work[wid] += sec

    schedule = list(schedule or ())
    appts_by_day = _pending_appointments_by_day(db, days[0], days[-1], block_minutes)
    day_free = [
        _day_free_intervals(db, day, now_dt, block_minutes, schedule, appts_by_day, meals, routine)
        for day in days
    ]

    # Capture availability before the planner consumes slots. Suggestions
    # use the default 08:00 limit until a routine is configured.
    free_now = next((int((end - now_dt).total_seconds() // 60)
                     for start, end in day_free[0] if start == now_dt), 0)
    morning = dt.datetime.combine(today, dt.time() if routine else _DAY_START)
    day_free[0] = [(max(start, morning), end) for start, end in day_free[0] if end > morning]

    queue = worklog.next_up(db, now=now_dt, ready_only=True, limit=None, respect_order=False, planning=True)
    topics_cache = {}
    blocks = []
    shortfalls = []

    rest = dt.timedelta(minutes=max(0, break_minutes))
    reserved = set()
    for item in queue:
        remaining, deadline, steps, fallback = _item_plan_spec(
            db, item, work_by_id, assess_by_id, spent_by_work, topics_cache, subtasks_by_work, block_minutes
        )
        # One block per day first, then fill gaps before the deadline.
        # Bound the search by available time even for very large estimates.
        slots = []
        earliest = dt.datetime.fromtimestamp(item['not_before']) if item.get('not_before') else None
        if earliest and earliest.date() in days and earliest not in reserved:
            # Reserve the reminder's own first block once. Never count time
            # during classes/meals, after the deadline or beyond the daily cap.
            idx = days.index(earliest.date())
            bounds = _day_free_intervals(db, earliest.date(), now_dt, block_minutes, schedule, {}, meals, routine)
            end = next((b for a, b in bounds if a <= earliest < b), earliest)
            spans = appts_by_day[earliest.date()]
            if any(a < earliest < b for a, b in spans):
                end = earliest
            other = [a for a, b in spans if a > earliest]
            until = min(t for t in (end, deadline, *other) if t is not None)
            duration = work_by_id[item['work_id']]['reminder_minutes'] or block_minutes
            size = min(remaining, duration, day_budgets[idx],
                       int((until - earliest).total_seconds() // 60))
            if size > 0 and (routine or earliest.time() >= _DAY_START):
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
                    # Existing appointments already split these free intervals.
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

        for idx, (start, end, size) in enumerate(sorted(slots)):
            blocks.append({
                'start': start, 'end': end, 'minutes': size, 'item': item,
                'step': steps[idx] if idx < len(steps) else fallback,
            })
        if remaining and deadline is not None and deadline <= horizon_end:
            shortfalls.append({
                'title': item['title'], 'minutes': remaining, 'deadline': deadline,
                'work_id': item.get('work_id'), 'assessment_id': item.get('assessment_id'),
            })

    blocks.sort(key=lambda b: (b['start'], b['end']))
    return {'blocks': blocks, 'shortfalls': shortfalls, 'free_minutes': free_now, 'budget': budget}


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
