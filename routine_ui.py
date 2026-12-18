"""Shared routine editor for Settings and Day."""
import datetime as dt

from gi.repository import Gtk

import routines
from date_time_ui import TimePicker
from goal_ui import button, label, wrap_dialog_content


class Hours(Gtk.Box):
    def __init__(self, data, override=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
        self.baseline = data
        self.enabled = Gtk.CheckButton(label='Use different hours and breaks') if override is not None else None
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        if self.enabled:
            self.enabled.set_active(override)
            self.add(self.enabled)
        self.add(self.content)
        row = Gtk.Box(spacing=8)
        self.wake = TimePicker(data['wake'], name='Wake up')
        self.bed = TimePicker(data['bed'], name='Bedtime')
        for title, picker in [('Wake up', self.wake), ('Bedtime', self.bed)]:
            row.add(label(title, 'fd-goal-line'))
            row.add(picker)
        self.content.add(row)
        self.duration = label('')
        self.content.add(self.duration)
        for picker in (self.wake, self.bed):
            picker.entry.connect('changed', self.preview)
        self.preview()
        self.content.add(label('Meals and personal time', 'fd-section'))
        self.rows = []
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.content.add(self.list)
        spans = data['breaks']
        for name, default in routines.DEFAULT_BREAKS.items():
            self.add_row(name, spans.get(name, default), name in spans)
        for name, pair in spans.items():
            if name not in routines.DEFAULT_BREAKS:
                self.add_row(name, pair, True, custom=True)
        self.content.add(button('+ Add a routine', lambda: self.add_row('', ['16:00', '16:30'], True, custom=True),
                                'fd-pill'))

    def preview(self, *_):
        try:
            a, b = routines.awake(dt.date.today(), {'wake': self.wake.get_text(), 'bed': self.bed.get_text()})
            minutes = int((b-a).total_seconds() // 60)
            suffix = ' · Bedtime is the following morning' if b.date() > a.date() else ''
            self.duration.set_text(f'{minutes//60}h {minutes%60:02d}m awake{suffix}')
        except ValueError as exc:
            self.duration.set_text(str(exc))

    def add_row(self, name, times, active, custom=False):
        row = Gtk.Box(spacing=6)
        check = Gtk.CheckButton(active=active)
        row.add(check)
        if custom:
            title = Gtk.Entry(text=name, placeholder_text='Gym, commute…', width_chars=12)
            row.pack_start(title, True, True, 0)
        else:
            check.set_label(name)
            check.set_hexpand(True)
            title = None
        start, end = (TimePicker(t, name=f'{name or "Routine"} {key}')
                      for t, key in zip(times, ('start', 'end')))
        row.add(start)
        row.add(label('to'))
        row.add(end)

        def toggle(*_):
            for control in (start, end, title):
                if control:
                    control.set_sensitive(check.get_active())
        check.connect('toggled', toggle)
        toggle()
        self.rows.append((check, title, start, end))
        self.list.add(row)
        row.show_all()
        if custom and not name:
            title.grab_focus()

    def values(self):
        spans = {}
        for check, title, start, end in self.rows:
            if check.get_active():
                name = title.get_text().strip() if title else check.get_label()
                if not name or name.casefold() in {'sleep', *(k.casefold() for k in spans)}:
                    raise ValueError('Give each routine a distinct name. Sleep is already included.')
                spans[name] = [start.get_text(), end.get_text()]
        return dict(wake=self.wake.get_text(), bed=self.bed.get_text(), breaks=spans)


def _range_text(wake, bed):
    try:
        a, b = routines.awake(dt.date(2025, 1, 6), {'wake': wake, 'bed': bed})
        suffix = ' (+1)' if b.date() > a.date() else ''
    except ValueError:
        suffix = ''
    return f'{wake}–{bed}{suffix}'


def _preview_shifts(parent, plans):
    preview = Gtk.Dialog(title='Review break times', transient_for=parent, modal=True)
    preview.add_buttons('Cancel', Gtk.ResponseType.CANCEL,
                        'Keep times', Gtk.ResponseType.NO,
                        'Apply and save', Gtk.ResponseType.OK)
    preview.set_default_response(Gtk.ResponseType.OK)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=16)
    wrap_dialog_content(preview, body, max_height=420)
    body.add(label('These active breaks no longer fit your new awake hours. '
                   'Review the proposed moves before saving.'))
    for title, plan in plans:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.get_style_context().add_class('fd-card')
        card.add(label(f"{title} · {_range_text(plan['old_wake'], plan['old_bed'])} → "
                       f"{_range_text(plan['new_wake'], plan['new_bed'])}", 'fd-section'))
        for change in plan['changes']:
            row = Gtk.Box(spacing=8)
            row.pack_start(label(change['name'], 'fd-goal-line'), True, True, 0)
            span = Gtk.Label(label=f"{'–'.join(change['old'])} → {'–'.join(change['new'])}", xalign=1)
            span.get_style_context().add_class('fd-goal-line')
            row.pack_end(span, False, False, 0)
            card.add(row)
        if plan['unchanged']:
            card.add(label('Left unchanged: ' + ', '.join(plan['unchanged'])))
        body.add(card)
    body.add(label('Order and durations stay the same. Choose Keep times to adjust invalid breaks manually.'))
    preview.show_all()
    try:
        return preview.run()
    finally:
        preview.destroy()


def edit(win, day=None, *, just_day=False):
    now = dt.datetime.now()
    day = day or now.date()
    cfg = win.app.cfg
    saved = cfg.get('routine', {})
    usual = saved.get('usual') or routines.initial(cfg['meals'])
    dialog = Gtk.Dialog(title='Daily routine', transient_for=win, modal=True)
    dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save routine', Gtk.ResponseType.OK)
    area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=16)
    wrap_dialog_content(dialog, area, max_height=680)
    area.add(label('Sleep and breaks keep time free. Reminders during them stay in the log.'))
    book = Gtk.Notebook()
    book.set_scrollable(True)
    area.add(book)
    date = day.isoformat()
    pages = {}
    titles = {'usual': 'Usual', 'weekend': 'Sat & Sun', date: f'Only {day:%a %d %b}'}
    entries = routines.exceptions(saved, now)
    staged_resets = set()
    exc_rows = []
    syncing = False
    exc_summary = label('', 'fd-goal-line')
    exc_summary.set_hexpand(True)

    def set_date_active(active):
        nonlocal syncing
        if date in saved and pages[date].enabled.get_active() != active:
            syncing = True
            try:
                pages[date].enabled.set_active(active)
            finally:
                syncing = False

    def update_exceptions():
        has_weekend = pages['weekend'].enabled.get_active()
        if not entries:
            exc_summary.set_text('No one-date exceptions saved.')
        else:
            counts = [(sum(item['status'] == s for item in entries), text)
                      for s, text in (('today', 'today'), ('upcoming', 'upcoming'), ('past', 'past'))]
            parts = [f'{n} {text}' for n, text in counts if n]
            if staged_resets:
                parts.append(f'{len(staged_resets)} will reset')
            exc_summary.set_text(' · '.join(parts))
        cleanable = sum(item['cleanable'] and item['key'] not in staged_resets for item in entries)
        clear_btn.set_label(f'Clear past ({cleanable})')
        clear_btn.set_visible(bool(cleanable))
        for item, title_lbl, detail_lbl, btn in exc_rows:
            key = item['key']
            staged = key in staged_resets
            fallback = 'Sat & Sun' if item['day'].weekday() >= 5 and has_weekend else 'Usual'
            status = {'today': 'Today', 'upcoming': 'Upcoming', 'past': 'Past'}[item['status']]
            if item['active_until']:
                status += f" · Active until {item['active_until']:%H:%M}"
            if staged:
                title_lbl.set_text(f"{item['day']:%a %d %b %Y} · {status} · Will reset")
                detail_lbl.set_text(f"Will reset to {fallback} on save · was {item['summary']}")
            else:
                title_lbl.set_text(f"{item['day']:%a %d %b %Y} · {status}")
                detail_lbl.set_text(f"{item['summary']} · Resets to {fallback}")
            btn.set_label('Undo' if staged else 'Reset')
            btn.get_accessible().set_name(f"{'Undo reset for' if staged else 'Reset'} {key}")

    def toggle_reset(key):
        if key in staged_resets:
            staged_resets.discard(key)
        else:
            staged_resets.add(key)
        if key == date:
            set_date_active(key not in staged_resets)
        update_exceptions()

    def clear_past():
        staged_resets.update(item['key'] for item in entries if item['cleanable'])
        if date in staged_resets:
            set_date_active(False)
        update_exceptions()

    clear_btn = button('Clear past', clear_past, 'fd-pill')

    for key, title in titles.items():
        parent = 'weekend' if key == date and day.weekday() >= 5 else 'usual'
        page = Hours(saved.get(key, saved.get(parent, usual)), None if key == 'usual' else key in saved)
        pages[key] = page
        book.append_page(page, Gtk.Label(label=title))
        if page.enabled:
            def sync(toggle, section=page, base=parent, tab_key=key):
                if toggle.get_active() and not section.content.get_visible():
                    # Copy the latest usual hours when first creating an override.
                    source = pages[base]
                    if source.enabled and not source.enabled.get_active():
                        source = pages['usual']
                    if not section.initialized:
                        section.wake.set_text(source.wake.get_text())
                        section.bed.set_text(source.bed.get_text())
                        section.baseline = source.baseline
                        for original, target in zip(source.rows, section.rows):
                            target[0].set_active(original[0].get_active())
                            if original[1] and target[1]:
                                target[1].set_text(original[1].get_text())
                            for i in (2, 3):
                                target[i].set_text(original[i].get_text())
                        for check, title, a, b in source.rows[len(section.rows):]:
                            section.add_row(title.get_text(), [a.get_text(), b.get_text()], check.get_active(), True)
                    section.initialized = True
                section.content.set_visible(toggle.get_active())
                if not syncing:
                    if tab_key == date and tab_key in saved:
                        if toggle.get_active():
                            staged_resets.discard(tab_key)
                        else:
                            staged_resets.add(tab_key)
                        update_exceptions()
                    elif tab_key == 'weekend':
                        update_exceptions()
            page.initialized = key in saved
            page.enabled.connect('toggled', sync)

    exc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
    top = Gtk.Box(spacing=8)
    top.pack_start(exc_summary, True, True, 0)
    clear_btn.set_valign(Gtk.Align.CENTER)
    top.pack_end(clear_btn, False, False, 0)
    exc_box.add(top)
    exc_box.add(label('Resets apply only when you save. Past dates stay until you reset them.'))
    for item in entries:
        row = Gtk.Box(spacing=8)
        row.get_style_context().add_class('fd-row')
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        info.set_hexpand(True)
        title_lbl, detail_lbl = label('', 'fd-goal-line'), label('')
        info.add(title_lbl)
        info.add(detail_lbl)
        btn = button('Reset', lambda k=item['key']: toggle_reset(k), 'fd-pill')
        btn.set_valign(Gtk.Align.CENTER)
        row.pack_start(info, True, True, 0)
        row.pack_end(btn, False, False, 0)
        exc_box.add(row)
        exc_rows.append((item, title_lbl, detail_lbl, btn))
    if not entries:
        exc_box.add(label('Use the Only … tab to set different hours for a single date.'))
    book.append_page(exc_box, Gtk.Label(label=f'Exceptions ({len(entries)})' if entries else 'Exceptions'))
    error = label('', 'fd-badge-warn')
    dialog.get_content_area().add(error)
    dialog.show_all()
    error.hide()
    for page in pages.values():
        if page.enabled:
            page.content.set_visible(page.enabled.get_active())
    update_exceptions()
    if just_day:
        book.set_current_page(2)
        pages[date].enabled.set_active(True)
    elif day.weekday() >= 5 and 'weekend' in saved:
        book.set_current_page(1)
    keys = list(pages)
    try:
        while dialog.run() == Gtk.ResponseType.OK:
            error_tab = 0
            try:
                result = {k: v for k, v in saved.items() if k not in staged_resets}
                plans = {}
                for i, (key, page) in enumerate(pages.items()):
                    error_tab = i
                    if page.enabled and not page.enabled.get_active():
                        result.pop(key, None)
                        continue
                    value = page.values()
                    plan = routines.plan_break_shifts(day, page.baseline, value)
                    if plan:
                        plans[key] = plan
                        value['breaks'] = plan['breaks']
                    routines.validate({'usual': value})
                    result[key] = value
                routines.validate(result)
                if plans:
                    choice = _preview_shifts(dialog, [(titles[k], plan) for k, plan in plans.items()])
                    if choice == Gtk.ResponseType.NO:
                        key = next(iter(plans))
                        book.set_current_page(keys.index(key))
                        names = ', '.join(change['name'] for change in plans[key]['changes'])
                        error.set_text(f'Adjust or turn off these breaks before saving · {names}')
                        error.show()
                    if choice != Gtk.ResponseType.OK:
                        continue
            except ValueError as exc:
                tab = error_tab
                message = str(exc)
                if isinstance(exc, routines.RoutineConflictError):
                    visible = next((k for k in (date, 'weekend', 'usual')
                                    if k in exc.keys and k in result), None)
                    tab = keys.index(visible) if visible else 3
                    extra = [k for k in exc.keys if k not in (date, 'weekend', 'usual')]
                    if extra:
                        message = f'{exc} (Check exception {", ".join(extra)}.)'
                book.set_current_page(tab)
                error.set_text(message)
                error.show()
                continue
            if win.app.update_config(lambda data: data.update(routine=result)):
                win.refresh_all()
                detail = (f"Removed {len(staged_resets)} date exception{'s' if len(staged_resets) != 1 else ''}."
                          if staged_resets else 'See your available time in Day.')
                win.feedback('Routine saved', detail)
                return
            error.set_text('Could not save the routine. Check your settings.')
            error.show()
    finally:
        dialog.destroy()
