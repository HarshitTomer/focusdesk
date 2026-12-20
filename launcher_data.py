"""Pure-data Quick Launcher (Ctrl+K) catalog, matching/scoring, filtering and hints."""
from collections import OrderedDict
import datetime as dt
import time

import academics
import agenda
import goals
import worklog


_MAX_RECENT_SELECTIONS = 200
_RECENT_SELECTIONS = OrderedDict()
_SELECTION_SEQ = 0

KIND_LABELS = {
    '': 'Task',
    'study': 'Study',
    'assignment': 'Assignment',
    'lab': 'Lab',
    'reading': 'Reading',
    'exam_prep': 'Exam prep',
    'admin': 'Admin',
}

PALETTE_TABS = (
    (0, 'Focus', 'Focus timer, ready plan, and today'),
    (6, 'Timetable', 'Weekly class schedule and attendance'),
    (7, 'Courses', 'Courses, syllabus topics, and assessments'),
    (8, 'Tasks', 'Assignments, labs, readings, and deadlines'),
    (5, 'Goals', 'Long-term study and habit goals'),
    (2, 'Insights', 'Focus analytics and study comparisons'),
    (3, 'Timeline', 'Activity log and daily timeline'),
    (1, 'Rules', 'Blocked/allowed sites, apps, and behavior'),
    (4, 'Setup', 'Build info, Wayland, guard, and browser status'),
    (9, 'Day', 'Plan your day, repeating routines and open time'),
)


def due_text(due_at, now=None):
    """Format an effective deadline timestamp relative to local now (GTK-free)."""
    if not due_at:
        return 'No deadline'
    stamp = int(time.time() if now is None else now)
    when = dt.datetime.fromtimestamp(due_at)
    diff = due_at - stamp
    if diff < 0:
        late = -diff
        if late < 3600:
            return f'Overdue {max(1, late // 60)}m'
        if late < 86400:
            return f'Overdue {late // 3600}h'
        return f'Overdue {late // 86400}d · {when.strftime("%d %b")}'
    if when.date() == dt.date.fromtimestamp(stamp):
        return f'Due today {when.strftime("%H:%M")}'
    if when.date() == dt.date.fromtimestamp(stamp) + dt.timedelta(days=1):
        return f'Due tomorrow {when.strftime("%H:%M")}'
    return f'Due {when.strftime("%a %d %b · %H:%M")}'


def _item_key(item):
    """Return a stable identity key for a palette item, or None if unidentifiable."""
    kind = item.get('kind')
    if kind == 'work' and item.get('work_id') is not None:
        return ('work', item['work_id'])
    if kind == 'assessment' and item.get('assessment_id') is not None:
        return ('assessment', item['assessment_id'])
    if kind == 'goal' and item.get('goal_id') is not None:
        return ('goal', item['goal_id'])
    if kind == 'course' and item.get('course_id') is not None:
        return ('course', item['course_id'])
    if kind == 'command' and item.get('command') is not None:
        return ('command', item['command'], item.get('page'))
    ids = (
        item.get('work_id'),
        item.get('assessment_id'),
        item.get('goal_id'),
        item.get('course_id'),
        item.get('command'),
        item.get('page'),
    )
    if any(v is not None for v in ids):
        return (kind,) + ids
    return None


def _record_selection(item):
    """Record an explicit palette selection in memory to break equal-score ties."""
    global _SELECTION_SEQ
    key = _item_key(item)
    if key is None:
        return
    # Derive next sequence from the dict so clearing _RECENT_SELECTIONS always resets order.
    _SELECTION_SEQ = max(_SELECTION_SEQ, max(_RECENT_SELECTIONS.values(), default=0)) + 1
    _RECENT_SELECTIONS[key] = _SELECTION_SEQ
    _RECENT_SELECTIONS.move_to_end(key)
    while len(_RECENT_SELECTIONS) > _MAX_RECENT_SELECTIONS:
        _RECENT_SELECTIONS.popitem(last=False)


def _selection_recency(item):
    key = _item_key(item)
    if key is None:
        return 0
    return _RECENT_SELECTIONS.get(key, 0)


class _Catalog(list):
    next_change_at = None


def _format_reminder_meta(appt, now_dt, default_minutes, studies=None, view=None):
    """Format a pending appointment into concise time-first metadata without SQL."""
    start = dt.datetime.fromtimestamp(appt['due'])
    minutes = agenda.resolve_occurrence_minutes(default_minutes, appt=appt, study_minutes_by_work=studies)
    end = start + dt.timedelta(minutes=minutes)
    today = now_dt.date()
    clock = agenda.format_clock_range(start, end, today=today, include_day=False)
    if start.date() == today:
        day_part = 'today '
    elif start.date() == today + dt.timedelta(days=1):
        day_part = 'tomorrow '
    else:
        day_part = f'{start:%a %d %b} '
    decision = appt.get('decision')
    if decision in ('held', 'missed'):
        kind_part = 'Needs review'
    elif appt.get('automatic'):
        kind_part = 'Auto-start'
    else:
        kind_part = 'Reminder'
    reason = None
    if now_dt < start:
        timing = 'future'
        remaining_minutes = minutes
    elif now_dt < end:
        timing = 'current' if start.date() == today else 'continued'
        remaining_minutes, reason = agenda.booking_window(dict(start=start, end=end), now_dt, view=view)
    else:
        timing = 'elapsed'
        remaining_minutes = 0
    is_current = bool(timing == 'current' and decision not in ('held', 'missed'))
    label = f'{kind_part} {day_part}{clock} · {minutes} min'
    return dict(
        reminder_key=appt['key'],
        reminder_due=appt['due'],
        reminder_minutes=minutes,
        reminder_remaining_minutes=remaining_minutes,
        reminder_timing=timing,
        reminder_reason=reason,
        reminder_automatic=bool(appt.get('automatic')),
        reminder_decision=decision,
        reminder_day=start.date().isoformat(),
        reminder_label=label,
        reminder_is_current=is_current,
    )


def _empty_reminder_meta():
    return dict(
        reminder_key=None,
        reminder_due=None,
        reminder_minutes=None,
        reminder_remaining_minutes=None,
        reminder_timing=None,
        reminder_reason=None,
        reminder_automatic=False,
        reminder_decision=None,
        reminder_day=None,
        reminder_label='',
        reminder_is_current=False,
    )


def _batch_pending_appointments(db):
    """Load the single most relevant pending appointment per work ID in one query."""
    pending = {}
    for appt in worklog.rows(
        db,
        f"""SELECT * FROM appointments WHERE decision IN {worklog.PENDING_SQL}
            ORDER BY CASE WHEN decision IN ('planned','snoozed','offered') THEN 0 ELSE 1 END,
                     due, key""",
        (*worklog.PENDING_DECISIONS,),
    ):
        pending.setdefault(appt['work_id'], appt)
    return pending


def enter_hint(item, *, phase=None, active_work_id=None):
    """Describe what pressing Enter will do for the selected item (pure, zero SQL)."""
    if not item:
        return 'start / run'
    kind = item.get('kind')
    if kind == 'command':
        cmd = item.get('command')
        if cmd == 'today_tasks':
            return "open Today's tasks"
        if cmd == 'open_today_day':
            return 'open today in Day'
        if cmd == 'switch_tab':
            return f"open {item['title'].removeprefix('Switch to ')}"
        return item.get('title') or 'run command'
    if kind == 'course':
        return 'open course'
    if kind == 'work':
        if phase in ('focus', 'paused'):
            if active_work_id is not None and item.get('work_id') == active_work_id:
                return 'return to active task'
            return 'switch task'
        if item.get('waiting_on'):
            return 'view waiting item'
        if item.get('reminder_key'):
            if item.get('reminder_timing') == 'continued':
                return 'open original day'
            if item.get('reminder_decision') in ('held', 'missed'):
                return 'review reminder'
            timing = item.get('reminder_timing')
            mins = item.get('reminder_minutes')
            rem_mins = item.get('reminder_remaining_minutes')
            if timing == 'current' or item.get('reminder_is_current'):
                use_mins = rem_mins if type(rem_mins) is int else mins
                if type(use_mins) is int and use_mins >= 1:
                    return f'start {use_mins} min reminder'
                return item.get('reminder_reason') or 'open booking'
            if timing == 'elapsed':
                return 'not started · open booking'
            return f'start early · {mins} min'
        return 'start timer'
    if kind == 'assessment':
        if phase in ('focus', 'paused'):
            return 'finish or switch first'
        return 'start prep timer'
    if kind == 'goal':
        if phase in ('focus', 'paused'):
            return 'finish or switch first'
        return 'start goal timer'
    return 'start / run'


def _disambiguate_duplicates(items, work_meta):
    """Surface course, reminder time, due date, next step, and ID when titles collide."""
    groups = {}
    for idx, item in enumerate(items):
        title_key = (item.get('title') or '').strip().casefold()
        if title_key:
            groups.setdefault(title_key, []).append(idx)
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        for idx in idxs:
            if idx in work_meta:
                (
                    course_tag, reminder_label, due_label, action_label,
                    profile_text, goal_label, wait_label, outcome_label,
                ) = work_meta[idx]
                ordered = (
                    course_tag, reminder_label, due_label, action_label,
                    profile_text, goal_label, wait_label, outcome_label,
                )
                items[idx]['subtitle'] = ' · '.join(p for p in ordered if p)
        by_sub = {}
        for idx in idxs:
            sub_key = (items[idx].get('subtitle') or '').strip().casefold()
            by_sub.setdefault(sub_key, []).append(idx)
        for sub_idxs in by_sub.values():
            if len(sub_idxs) < 2:
                continue
            for idx in sub_idxs:
                item = items[idx]
                item_id = (
                    item.get('work_id')
                    if item.get('kind') == 'work'
                    else item.get('assessment_id')
                    if item.get('kind') == 'assessment'
                    else item.get('goal_id')
                    if item.get('kind') == 'goal'
                    else item.get('course_id')
                    if item.get('kind') == 'course'
                    else None
                )
                if item_id is not None:
                    sub = (item.get('subtitle') or '').strip()
                    item['subtitle'] = f'{sub} · #{item_id}' if sub else f'#{item_id}'


def _palette_match_score(item, q, tokens):
    """Return a sort rank for a palette item against query tokens, or None if unmatched."""
    if not tokens:
        return 0
    q_norm = (q or '').strip().casefold()
    q_compact = ''.join(tokens)
    title = (item.get('title') or '').casefold()
    label = (item.get('label') or '').casefold()
    kind = item.get('kind') or ''
    if 'course_code' in item:
        code = (item.get('course_code') or '').strip().casefold()
    else:
        code = label.split(' · ', 1)[0].strip() if label else ''
    code_exact = bool(code and (code == q_norm or code.replace(' ', '') == q_compact))
    if title == q_norm:
        return -2
    if kind == 'course' and (code_exact or (label and label == q_norm)):
        return -1
    kind_text = f"{kind} {item.get('kind_label') or ''}".casefold()
    haystack = ' '.join(part for part in (title, label, code, kind_text) if part)
    if code_exact:
        if title.startswith(q_norm):
            return 0
        if q_norm in title:
            return 1
        if all(tok in title for tok in tokens):
            return 2
        return 3
    if all(tok in haystack for tok in tokens):
        if title.startswith(q_norm):
            return 4
        if q_norm in title:
            return 5
        if all(tok in title for tok in tokens):
            return 6
        return 7
    if len(tokens) == 1 and tokens[0] in haystack.replace(' ', ''):
        return 8
    return None


def palette_items(db, query='', phase=None, extended=False, *, cfg=None, now=None):
    """Collect and fuzzy-filter Quick Launcher items across tasks, assessments, goals, courses, and commands."""
    items = []
    work_meta = {}
    now_dt = now or dt.datetime.now()
    now_ts = int(now_dt.timestamp())
    today_str = now_dt.date().isoformat()
    default_minutes = int((cfg or {}).get('minutes') or 25)
    courses = academics.all_courses(db, include_archived=False)
    courses_by_id = {c['id']: c for c in courses}
    course_by_goal = {}
    for c in courses:
        if c.get('goal_id') and c['goal_id'] not in course_by_goal:
            course_by_goal[c['goal_id']] = c

    assessments = academics.list_assessments(db)
    prep_by_id = {a['work_id']: a for a in assessments if a.get('work_id')}
    pending_by_work = _batch_pending_appointments(db)
    studies = agenda._study_minutes_map(db, [wid for wid, a in pending_by_work.items() if not a.get('minutes')])
    config = dict(dict(schedule=[], task='', minutes=default_minutes), **(cfg or {}))
    view = agenda.day_view(db, now_dt.date(), config, now_dt) if pending_by_work else None
    listed_work = set()
    for w in worklog.list_work(db):
        if w['archived']:
            listed_work.add(w['id'])
            continue
        if w.get('outcome') == 'Done' or worklog.dismissed_occurrence(w):
            continue
        if w['course_id'] and w['course_id'] not in courses_by_id:
            continue
        if w.get('routine') and (w['routine'] == 'Usual routine' or w['study_date'] > today_str):
            continue
        listed_work.add(w['id'])
        course = courses_by_id.get(w.get('course_id'))
        course_tag = (
            w.get('course_code')
            or w.get('course_name')
            or (academics.short_course(course) if course else '')
            or ''
        )
        course_code = (w.get('course_code') or (course.get('code') if course else '') or '').strip()
        goal_name = w.get('goal_name') or ''
        label = ' · '.join(p for p in (course_tag, goal_name) if p and p != w['task'])
        profile_text = 'Closed work' if w['profile'] == 'closed' else 'Research'
        appt = pending_by_work.get(w['id'])
        rem_meta = _format_reminder_meta(appt, now_dt, default_minutes, studies, view) if appt else _empty_reminder_meta()
        reminder_label = rem_meta['reminder_label']
        deadline = academics.effective_deadline(w, prep_by_id.get(w['id']))
        due_label = due_text(deadline, now=now_ts) if deadline else ''
        goal_label = goal_name if goal_name != w['task'] else ''
        wait_label = f"Waiting on · {w['waiting_on']}" if w.get('waiting_on') else ''
        outcome_label = w.get('outcome') or ''
        action_label = w.get('action') or ''
        # Next actual reminder time always precedes due metadata.
        sub_parts = [p for p in (
            reminder_label,
            due_label,
            profile_text,
            course_tag,
            goal_label,
            wait_label,
            outcome_label,
            action_label,
        ) if p]
        resource = (w.get('resource') or '').strip()
        if not resource and course:
            resource = (course.get('resource') or '').strip()
        kind_code = w.get('kind') or ''
        kind_label = KIND_LABELS.get(kind_code, 'Task')
        if w['id'] in prep_by_id:
            kind_label = 'Assessment prep'
        work_meta[len(items)] = (
            course_tag, reminder_label, due_label, action_label,
            profile_text, goal_label, wait_label, outcome_label,
        )
        item = {
            'kind': 'work',
            'kind_label': kind_label,
            'title': w['task'],
            'label': label,
            'course_code': course_code,
            'subtitle': ' · '.join(sub_parts),
            'resource': resource,
            'profile': w.get('profile') or 'research',
            'action': w.get('action') or '',
            'waiting_on': (w.get('waiting_on') or '').strip(),
            'work_id': w['id'],
            'assessment_id': None,
            'goal_id': w.get('goal_id'),
            'course_id': w.get('course_id'),
            'command': None,
            'page': None,
        }
        item.update(rem_meta)
        item['enter_hint'] = enter_hint(item, phase=phase)
        items.append(item)

    for a in assessments:
        if a.get('work_id') in listed_work or a.get('score') is not None or a.get('work_outcome') == 'Done':
            continue
        if a.get('course_id') not in courses_by_id:
            continue
        if a.get('due_day') and a['due_day'] < today_str:
            continue
        course = courses_by_id[a['course_id']]
        course_tag = a.get('course_code') or a.get('course_name') or academics.short_course(course)
        title = f"{course_tag} · {a['title']}" if course_tag else a['title']
        due_str = f"{a['due_day']} {a['due_time']}".strip() if a.get('due_day') else 'No date'
        item = {
            'kind': 'assessment',
            'kind_label': 'Assessment',
            'title': title,
            'label': academics.course_label(course),
            'course_code': (a.get('course_code') or course.get('code') or '').strip(),
            'subtitle': ' · '.join(p for p in (a.get('kind') or 'Assessment', due_str, course_tag) if p),
            'resource': (course.get('resource') or '').strip(),
            'profile': 'research',
            'action': f"Review syllabus and solve one past problem for {a['title']}",
            'work_id': None,
            'assessment_id': a['id'],
            'goal_id': course.get('goal_id'),
            'course_id': a['course_id'],
            'command': None,
            'page': None,
        }
        item['enter_hint'] = enter_hint(item, phase=phase)
        items.append(item)

    for g in goals.all_goals(db):
        if g.get('archived'):
            continue
        course = course_by_goal.get(g['id'])
        label = academics.course_label(course) if course else f"{g['period'].title()} goal"
        sub_parts = [f"{g['period'].title()} · {g['target']} {g['unit']}"]
        if g.get('action'):
            sub_parts.append(g['action'])
        item = {
            'kind': 'goal',
            'kind_label': 'Goal',
            'title': g['name'],
            'label': label,
            'course_code': (course.get('code') or '').strip() if course else '',
            'subtitle': ' · '.join(sub_parts),
            'resource': (course.get('resource') or '').strip() if course else '',
            'profile': 'research',
            'action': g.get('action') or '',
            'work_id': None,
            'assessment_id': None,
            'goal_id': g['id'],
            'course_id': course['id'] if course else None,
            'command': None,
            'page': None,
        }
        item['enter_hint'] = enter_hint(item, phase=phase)
        items.append(item)

    for c in courses:
        label = academics.short_course(c)
        sub_parts = [p for p in (c.get('term'), c.get('instructor'), c.get('room')) if p]
        sub_parts.append('Jump to course')
        item = {
            'kind': 'course',
            'kind_label': 'Course',
            'title': academics.course_label(c),
            'label': label,
            'course_code': (c.get('code') or '').strip(),
            'subtitle': ' · '.join(sub_parts),
            'resource': (c.get('resource') or '').strip(),
            'profile': 'research',
            'action': '',
            'work_id': None,
            'assessment_id': None,
            'goal_id': c.get('goal_id'),
            'course_id': c['id'],
            'command': None,
            'page': None,
        }
        item['enter_hint'] = enter_hint(item, phase=phase)
        items.append(item)

    commands = [
        ("Today's tasks", 'Open scheduled and due tasks for today', 'today_tasks', 8),
        ('Open today in Day', "Jump to today's timeline in Day", 'open_today_day', 9),
        ('New task', 'Capture a task  ·  Ctrl+N', 'new_task', None),
        ('New assessment', 'Add a quiz, exam or assessment', 'new_assessment', None),
        ('New course by slot', 'Choose an IITB timetable slot', 'new_course', None),
    ]
    if phase in (None, 'ready'):
        commands.append(('Start focus', 'Start the featured task or open the custom timer', 'start_focus', None))
    if phase in (None, 'ready', 'break'):
        commands.append(('Start Next Up', 'Fit before class  ·  Ctrl+Shift+Enter', 'start_next', None))
    if phase == 'focus' or (phase == 'break' and not extended):
        desc = 'Add 5 minutes to the active focus session' if phase == 'focus' else 'Extend focus by 5 minutes from break'
        commands.append(('Extend +5 min', desc, 'extend_5', None))
    if phase in ('focus', 'paused'):
        caption = 'Resume focus' if phase == 'paused' else 'Pause focus'
        commands.append((caption, 'Timer and blocking  ·  Ctrl+Space', 'toggle_focus', None))
        commands.append(('End session early', 'Release focus rules and end the session', 'end_early', None))
    if phase in ('focus', 'paused'):
        commands.extend([('Switch task', 'Save elapsed time and start another task', 'switch_task', None),
                         ('Make it smaller', 'Edit your next action', 'smaller', None)])
    elif phase == 'break':
        commands.append(('End break', 'Return to Focus', 'end_break', None))
    commands.append(('Park a thought', 'Save an idea for later without switching tasks', 'park_thought', None))
    for page_idx, tab_name, tab_desc in PALETTE_TABS:
        commands.append((f'Switch to {tab_name}', tab_desc, 'switch_tab', page_idx))

    for title, subtitle, cmd, page_idx in commands:
        item = {
            'kind': 'command',
            'kind_label': 'Command',
            'title': title,
            'label': '',
            'course_code': '',
            'subtitle': subtitle,
            'resource': '',
            'profile': 'research',
            'action': '',
            'work_id': None,
            'assessment_id': None,
            'goal_id': None,
            'course_id': None,
            'command': cmd,
            'page': page_idx,
        }
        item['enter_hint'] = enter_hint(item, phase=phase)
        items.append(item)

    _disambiguate_duplicates(items, work_meta)
    catalog = _Catalog(_filter_palette(items, query))
    if view:
        catalog.next_change_at = agenda.snapshot_from_view(view, now_dt, cfg=config)['next_change_at']
    return catalog


def _filter_palette(items, query):
    q = (query or '').strip().casefold()
    tokens = q.split()
    if not tokens:
        return items
    scored = []
    for idx, item in enumerate(items):
        score = _palette_match_score(item, q, tokens)
        if score is not None:
            scored.append((score, -_selection_recency(item), idx, item))
    scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[3] for entry in scored]
