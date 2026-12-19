"""Compact GTK3 view helpers for optional study suggestions and weekly summaries."""
import datetime as dt

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

from academics_ui import button, label, short_minutes

MAX_PLAN_HEIGHT = 320
INITIAL_GROUP_LIMIT = 3
SUGGESTIONS_INTRO = 'Ideas for free time. Nothing here is booked or starts automatically.'


def _coerce_now(now):
    if now is None:
        return dt.datetime.now()
    if isinstance(now, dt.datetime):
        return now
    if isinstance(now, (int, float)):
        return dt.datetime.fromtimestamp(now)
    raise TypeError(f'Unsupported now value: {type(now).__name__}')


def _local_dt(value):
    return value.astimezone() if value.tzinfo is not None else value


def _clear_box(box):
    for child in list(box.get_children()):
        box.remove(child)
        child.destroy()


def _collect_opened_expanders(widget, opened):
    if isinstance(widget, Gtk.Expander):
        if widget.get_expanded() and widget.get_name():
            opened.add(widget.get_name())
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            _collect_opened_expanders(child, opened)


def _day_heading(day, today_date):
    if day == today_date:
        return 'Today'
    if day == today_date + dt.timedelta(days=1):
        return 'Tomorrow'
    return day.strftime('%a %d %b')


def _block_minutes(block, start_local, end_local):
    minutes = block.get('minutes')
    if minutes is not None:
        return max(0, int(minutes))
    return max(0, int((end_local - start_local).total_seconds() // 60))


def _format_range(block):
    start_local = _local_dt(block['start'])
    end_local = _local_dt(block['end'])
    minutes = _block_minutes(block, start_local, end_local)
    return f"{start_local.strftime('%H:%M')}–{end_local.strftime('%H:%M')} · {short_minutes(minutes)}"


def _format_deadline(due_value, today_date):
    if isinstance(due_value, (int, float)):
        dl = dt.datetime.fromtimestamp(due_value)
    else:
        dl = _local_dt(due_value)
    fmt = '%a %H:%M' if 0 <= (dl.date() - today_date).days < 7 else '%a %d %b, %H:%M'
    return dl.strftime(fmt)


def _expander_key(prefix, day, group_key):
    if isinstance(group_key, tuple) and len(group_key) == 2:
        return f'{prefix}:{day.isoformat()}:{group_key[0]}:{group_key[1]}'
    return f'{prefix}:{day.isoformat()}:{group_key}'


def _booked_row(booking, today_date, on_open_booking, on_edit):
    title = str(booking.get('title') or 'Untitled task')
    start_local = _local_dt(booking['start'])
    end_local = _local_dt(booking['end'])
    minutes = max(0, int(booking.get('minutes') or 0))
    needs_review = bool(booking.get('needs_review') or booking.get('decision') in ('held', 'missed'))
    status = 'Needs review' if needs_review else ('Auto-start' if booking.get('automatic') else 'Booked')

    row = Gtk.Box(spacing=8)
    row.get_style_context().add_class('fd-row')

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    text_box.pack_start(label(title, 'fd-goal-line', max_chars=52), False, False, 0)

    range_text = (
        f"{start_local.strftime('%H:%M')}–{end_local.strftime('%H:%M')}"
        f" · {short_minutes(minutes)} · {status}"
    )
    text_box.pack_start(label(range_text, 'fd-badge-focus' if needs_review else 'fd-muted', max_chars=56),
                        False, False, 0)

    rem_est = booking.get('remaining_estimate')
    if rem_est is not None:
        text_box.pack_start(
            label(
                f"{short_minutes(rem_est)} remaining estimate · {short_minutes(minutes)} booked",
                'fd-muted', max_chars=56,
            ),
            False, False, 0,
        )

    due_at = booking.get('due_at')
    if due_at is not None:
        text_box.pack_start(
            label(f"Due {_format_deadline(due_at, today_date)}", 'fd-muted', max_chars=56),
            False, False, 0,
        )

    row.pack_start(text_box, True, True, 0)
    wid = booking.get('work_id')
    if on_open_booking is not None:
        caption = 'Review' if needs_review else 'Open booking'
        row.pack_end(button(caption, lambda b=booking: on_open_booking(b), 'fd-mini'), False, False, 0)
    elif on_edit is not None and wid is not None:
        caption = 'Review' if needs_review else 'Open booking'
        row.pack_end(button(caption, lambda i=wid: on_edit('work', i), 'fd-mini'), False, False, 0)
    return row


def _group_row(group, on_start, opened, *, allow_start=False, break_notice=None, today_date=None):
    blocks = list(group.get('blocks') or ())
    if not blocks:
        return None
    title = str(group.get('title') or (group.get('item') or {}).get('title') or 'Untitled task')
    step = str(group.get('step') or '').strip()
    count = len(blocks)
    total_mins = int(group.get('total_minutes') or 0)
    is_future_reminder = bool(group.get('is_future_reminder'))
    start_minutes = int(group.get('start_minutes') or 0)
    start_active = bool(group.get('start_active'))

    container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    row = Gtk.Box(spacing=8)
    row.get_style_context().add_class('fd-row')

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    text_box.pack_start(label(title, 'fd-goal-line', max_chars=52), False, False, 0)

    first_range = _format_range(blocks[0])
    if count > 1:
        time_text = f"{first_range} · +{count - 1} more ({short_minutes(total_mins)} total) · Suggested"
    else:
        time_text = f"{first_range} · Suggested"
    time_style = 'fd-badge-focus' if start_active else 'fd-muted'
    text_box.pack_start(label(time_text, time_style, max_chars=60), False, False, 0)

    if step:
        text_box.pack_start(label(f'Next · {step}', 'fd-muted', max_chars=52), False, False, 0)

    due_at = group.get('due_at')
    if due_at is not None and today_date is not None:
        text_box.pack_start(
            label(f"Due {_format_deadline(due_at, today_date)}", 'fd-muted', max_chars=52),
            False, False, 0,
        )

    reason = str(group.get('start_reason') or '').strip()
    if reason and allow_start and start_minutes > 0:
        text_box.pack_start(label(reason, 'fd-muted', max_chars=52), False, False, 0)

    row.pack_start(text_box, True, True, 0)
    if (allow_start and on_start is not None and not is_future_reminder
            and start_minutes > 0 and group.get('start_block') is not None):
        btn_style = 'fd-pill-active' if start_active else 'fd-plain'
        prefix = 'Start anyway' if break_notice else 'Start now'
        caption = f'{prefix} · {start_minutes} min'
        row.pack_end(button(caption, lambda g=group: on_start(g), btn_style), False, False, 0)
    container.pack_start(row, False, False, 0)

    if count > 1:
        exp_name = _expander_key('times', group['day'], group['key'])
        exp = Gtk.Expander(label=f'View suggested times ({count})')
        exp.set_name(exp_name)
        exp.set_expanded(exp_name in opened)
        exp.set_margin_start(12)
        times_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for blk in blocks:
            times_box.pack_start(label(f'{_format_range(blk)} · Suggested', 'fd-muted', max_chars=56),
                                 False, False, 0)
        exp.add(times_box)
        container.pack_start(exp, False, False, 0)

    return container


def render_plan(box, plan, on_start, now=None, *, on_edit=None, on_open_booking=None):
    """Clear and populate a vertical Gtk.Box from a presented study-suggestions dict."""
    opened = set()
    for child in box.get_children():
        _collect_opened_expanders(child, opened)
    _clear_box(box)
    now_dt = _coerce_now(now)
    today_date = _local_dt(now_dt).date()

    plan_data = plan or {}
    today_groups = list(plan_data.get('today_groups') or ())
    future_days = dict(plan_data.get('future_days') or {})
    booked = list(plan_data.get('booked') or ())
    shortfalls = list(plan_data.get('shortfalls') or ())
    break_notice = plan_data.get('break_notice')

    box.pack_start(label(SUGGESTIONS_INTRO, 'fd-muted'), False, False, 0)

    budget = plan_data.get('budget')
    if budget:
        summary = (f"Today · {short_minutes(budget['logged'])} of {short_minutes(budget['limit'])} logged"
                   f" · {short_minutes(budget['remaining'])} left · Resets at midnight")
        box.add(label(summary, 'fd-goal-line'))
        if budget.get('before_bed'):
            box.add(label(f"Includes {short_minutes(budget['before_bed'])} on the timer between midnight "
                          f"and bedtime ({budget['bedtime']:%H:%M})."))
        elif budget.get('bedtime') and _local_dt(now_dt).time() < budget['bedtime'].time():
            box.add(label(f"Work before bedtime ({budget['bedtime']:%H:%M}) counts toward today."))

    if not today_groups and not future_days and not booked and not shortfalls:
        box.pack_start(label('No optional suggestions right now.', 'fd-muted'), False, False, 0)
        box.show_all()
        return

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

    if booked:
        bk_head = label('Already booked today', 'fd-eyebrow')
        content.pack_start(bk_head, False, False, 0)
        for booking in booked:
            content.pack_start(_booked_row(booking, today_date, on_open_booking, on_edit), False, False, 0)

    if today_groups or future_days:
        sug_head = label('Suggested for today', 'fd-eyebrow')
        if booked:
            sug_head.set_margin_top(6)
        content.pack_start(sug_head, False, False, 0)
        if today_groups:
            if break_notice:
                content.add(label(break_notice))
            any_startable = any(g.get('start_minutes', 0) > 0 for g in today_groups)
            if not any_startable and any(not g.get('is_future_reminder') for g in today_groups):
                content.add(label('Start now becomes available in a free gap of at least 10 minutes.'))

            visible_groups = today_groups[:INITIAL_GROUP_LIMIT]
            extra_groups = today_groups[INITIAL_GROUP_LIMIT:]
            for group in visible_groups:
                widget = _group_row(group, on_start, opened, allow_start=True,
                                    break_notice=break_notice, today_date=today_date)
                if widget is not None:
                    content.pack_start(widget, False, False, 0)
            if extra_groups:
                more_name = '__more_today__'
                more_exp = Gtk.Expander(label=f'Show more ({len(extra_groups)})')
                more_exp.set_name(more_name)
                more_exp.set_expanded(more_name in opened)
                more_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                for group in extra_groups:
                    widget = _group_row(group, on_start, opened, allow_start=True,
                                        break_notice=break_notice, today_date=today_date)
                    if widget is not None:
                        more_box.pack_start(widget, False, False, 0)
                more_exp.add(more_box)
                content.pack_start(more_exp, False, False, 0)
        else:
            content.pack_start(label('No optional suggestions left today.', 'fd-muted'), False, False, 0)

        for day, groups in future_days.items():
            total_blocks = sum(len(g.get('blocks') or ()) for g in groups)
            total_mins = sum(int(g.get('total_minutes') or 0) for g in groups)
            noun = 'block' if total_blocks == 1 else 'blocks'
            heading = f'{_day_heading(day, today_date)} · {total_blocks} {noun} · {short_minutes(total_mins)}'
            exp = Gtk.Expander(label=heading)
            exp.set_name(day.isoformat())
            exp.set_expanded(day.isoformat() in opened)
            day_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            for group in groups:
                widget = _group_row(group, on_start, opened, allow_start=False, today_date=today_date)
                if widget is not None:
                    day_box.pack_start(widget, False, False, 0)
            exp.add(day_box)
            content.pack_start(exp, False, False, 0)
    else:
        content.pack_start(label('No optional suggestions right now.', 'fd-muted'), False, False, 0)

    if shortfalls:
        sf_head = label('Unscheduled work', 'fd-eyebrow')
        sf_head.set_margin_top(6)
        content.pack_start(sf_head, False, False, 0)
        for sf in shortfalls:
            sf_title = str(sf.get('title') or 'Untitled task')
            sf_mins = max(0, int(sf.get('minutes') or 0))
            row = Gtk.Box(spacing=8)
            row.get_style_context().add_class('fd-row')
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.pack_start(label(sf_title, 'fd-goal-line', max_chars=44), False, False, 0)
            if 'remaining_minutes' in sf and 'free_minutes' in sf:
                rem = max(0, int(sf['remaining_minutes']))
                free = max(0, int(sf['free_minutes']))
                est = ' (estimated)' if sf.get('estimated') else ''
                before = f" before {_format_deadline(sf['deadline'], today_date)}" if sf.get('deadline') else ''
                detail = f'{rem} min remaining{est} · {free} min free{before} · {sf_mins} min short'
            else:
                detail = f'{short_minutes(sf_mins)} left'
                if sf.get('deadline'):
                    detail += f" · Due {_local_dt(sf['deadline']):%a %d %b, %H:%M}"
            text.pack_start(label(detail, 'fd-muted'), False, False, 0)
            row.pack_start(text, True, True, 0)
            if on_edit:
                for kind, caption in (('work', 'Edit task'), ('assessment', 'Edit assessment')):
                    ident = sf.get(kind + '_id')
                    if ident:
                        edit = button(caption, lambda k=kind, i=ident: on_edit(k, i), 'fd-mini')
                        row.pack_start(edit, False, False, 0)
            content.pack_start(row, False, False, 0)

    total_rows = len(today_groups) + len(booked) + len(shortfalls)
    if total_rows > 8:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(MAX_PLAN_HEIGHT)
        scroll.add(content)
        box.pack_start(scroll, False, False, 0)
    else:
        box.pack_start(content, False, False, 0)
    box.show_all()


def _format_since(since):
    if isinstance(since, dt.datetime):
        since = since.date()
    if isinstance(since, dt.date):
        return since.strftime('%a %d %b')
    if since:
        return str(since)
    return 'Monday'


def render_week(box, review, open_course):
    """Append a compact weekly research and neglected-course summary to a radar Gtk.Box."""
    if not review:
        return

    since_text = _format_since(review.get('since'))
    research_minutes = max(0, int(review.get('research_minutes') or 0))
    results = max(0, int(review.get('results') or 0))
    result_word = 'result' if results == 1 else 'results'

    head = Gtk.Box(spacing=8)
    head.set_margin_top(6)
    head.pack_start(label('This week', 'fd-eyebrow'), True, True, 0)

    summary_row = Gtk.Box(spacing=8)
    summary_row.get_style_context().add_class('fd-row')
    summary_text = (
        f'Research mode · {short_minutes(research_minutes)} · '
        f'{results} {result_word} since {since_text}'
    )
    summary_row.pack_start(label(summary_text, 'fd-goal-line', max_chars=56), True, True, 0)

    added = [head, summary_row]
    neglected = [c for c in (review.get('courses') or ()) if c.get('neglected')]
    if neglected:
        neg_head = Gtk.Box(spacing=8)
        neg_head.set_margin_top(4)
        neg_head.pack_start(label('No study time logged yet', 'fd-eyebrow'), True, True, 0)
        added.append(neg_head)
        for course in neglected:
            cid = course.get('id')
            cname = str(course.get('label') or 'Course')
            cmins = max(0, int(course.get('minutes') or 0))
            row = Gtk.Box(spacing=8)
            row.get_style_context().add_class('fd-row')
            row.pack_start(label(f'{cname} · {short_minutes(cmins)}', 'fd-muted', max_chars=44), True, True, 0)
            if open_course is not None:
                btn = button('Open', lambda course_id=cid: open_course(course_id), 'fd-mini')
                btn.set_tooltip_text(f'Open {cname}')
                row.pack_end(btn, False, False, 0)
            added.append(row)

    for widget in added:
        widget.show_all()
        box.pack_start(widget, False, False, 0)
