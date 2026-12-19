"""Compact GTK3 view helpers for adaptive study plans and weekly summaries."""
import datetime as dt

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

from academics_ui import button, label, short_minutes

MAX_PLAN_HEIGHT = 320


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


def _aware_dt(value):
    return value.astimezone()


def _is_eligible(start, end, now_dt):
    if (start.tzinfo is None) == (end.tzinfo is None) == (now_dt.tzinfo is None):
        return start <= now_dt < end
    return _aware_dt(start) <= _aware_dt(now_dt) < _aware_dt(end)


def _clear_box(box):
    for child in list(box.get_children()):
        box.remove(child)
        child.destroy()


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


def _block_row(block, eligible, on_start, *, can_start_early=False, early_label='Start early'):
    start_local = _local_dt(block['start'])
    end_local = _local_dt(block['end'])
    minutes = _block_minutes(block, start_local, end_local)
    item = block.get('item') or {}
    title = str(item.get('title') or 'Untitled task')
    step = str(block.get('step') or '').strip()

    row = Gtk.Box(spacing=8)
    row.get_style_context().add_class('fd-row')

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    text_box.pack_start(label(title, 'fd-goal-line', max_chars=52), False, False, 0)

    time_text = f"{start_local.strftime('%H:%M')}–{end_local.strftime('%H:%M')} · {short_minutes(minutes)}"
    time_style = 'fd-badge-focus' if eligible else 'fd-muted'
    text_box.pack_start(label(time_text, time_style, max_chars=52), False, False, 0)

    if step:
        text_box.pack_start(label(f'Next · {step}', 'fd-muted', max_chars=52), False, False, 0)

    row.pack_start(text_box, True, True, 0)
    if (eligible or can_start_early) and on_start is not None and not item.get('not_before'):
        btn_style = 'fd-pill-active' if eligible else 'fd-plain'
        caption = 'Start' if eligible else early_label
        row.pack_end(button(caption, lambda: on_start(block), btn_style), False, False, 0)
    return row


def render_plan(box, plan, on_start, now=None, *, on_edit=None):
    """Clear and populate a vertical Gtk.Box from a read-only study plan dict."""
    # A minute tick refreshes the plan. Keep the day being inspected open.
    opened = set()
    for child in box.get_children():
        if isinstance(child, Gtk.ScrolledWindow):
            child = child.get_child().get_child()
        if isinstance(child, Gtk.Expander) and child.get_expanded():
            opened.add(child.get_name())
        elif isinstance(child, Gtk.Container):
            for row in child.get_children():
                if isinstance(row, Gtk.Expander) and row.get_expanded():
                    opened.add(row.get_name())
    _clear_box(box)
    now_dt = _coerce_now(now)
    today_date = _local_dt(now_dt).date()

    plan_data = plan or {}
    raw_blocks = list(plan_data.get('blocks') or ())
    shortfalls = list(plan_data.get('shortfalls') or ())

    ordered = sorted(raw_blocks, key=lambda b: (_aware_dt(b['start']), _aware_dt(b['end'])))
    today_blocks = []
    future_days = {}
    for block in ordered:
        eligible = _is_eligible(block['start'], block['end'], now_dt)
        day = _local_dt(block['start']).date()
        if day == today_date or (day < today_date and eligible):
            today_blocks.append((block, eligible))
        elif day > today_date:
            future_days.setdefault(day, []).append((block, False))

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

    if not today_blocks and not future_days and not shortfalls:
        box.pack_start(label('No study blocks planned yet.', 'fd-muted'), False, False, 0)
        box.show_all()
        return

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

    if today_blocks or future_days:
        content.pack_start(label('Today', 'fd-eyebrow'), False, False, 0)
        if today_blocks:
            notice = plan_data.get('break_notice')
            if notice:
                content.add(label(notice))
            free_now = bool(notice) or plan_data.get('free_minutes', 0) >= 10 or any(active for _, active in today_blocks)
            if not free_now and any(_aware_dt(b['start']) > _aware_dt(now_dt) for b, _ in today_blocks):
                content.add(label('Start early becomes available in a free gap of at least 10 minutes.'))
            for block, eligible in today_blocks:
                later = _aware_dt(block['start']) > _aware_dt(now_dt)
                row = _block_row(block, eligible, on_start, can_start_early=free_now and later,
                                 early_label='Start anyway' if notice else 'Start early')
                content.pack_start(row, False, False, 0)
        else:
            content.pack_start(label('No study blocks left today.', 'fd-muted'), False, False, 0)

        for day, entries in future_days.items():
            total_mins = sum(
                _block_minutes(b, _local_dt(b['start']), _local_dt(b['end']))
                for b, _ in entries
            )
            count = len(entries)
            noun = 'block' if count == 1 else 'blocks'
            heading = f'{_day_heading(day, today_date)} · {count} {noun} · {short_minutes(total_mins)}'
            exp = Gtk.Expander(label=heading)
            exp.set_name(day.isoformat())
            exp.set_expanded(day.isoformat() in opened)
            day_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            for block, eligible in entries:
                day_box.pack_start(_block_row(block, eligible, on_start), False, False, 0)
            exp.add(day_box)
            content.pack_start(exp, False, False, 0)
    else:
        content.pack_start(label('No open study slots right now.', 'fd-muted'), False, False, 0)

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
                before = ''
                if sf.get('deadline'):
                    dl = _local_dt(sf['deadline'])
                    fmt = '%a %H:%M' if 0 <= (dl.date() - today_date).days < 7 else '%a %d %b, %H:%M'
                    before = f' before {dl:{fmt}}'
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

    if len(today_blocks) > 8:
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
