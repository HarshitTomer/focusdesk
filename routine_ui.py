"""Shared routine editor for Settings and Day."""
import datetime as dt

from gi.repository import Gtk

import routines
from date_time_ui import TimePicker
from goal_ui import button, label, wrap_dialog_content


class Hours(Gtk.Box):
    def __init__(self, data, override=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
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


def edit(win, day=None, *, just_day=False):
    day = day or dt.date.today()
    cfg = win.app.cfg
    saved = cfg.get('routine', {})
    usual = saved.get('usual') or routines.initial(cfg['meals'])
    dialog = Gtk.Dialog(title='Daily routine', transient_for=win, modal=True)
    dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save routine', Gtk.ResponseType.OK)
    area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=16)
    wrap_dialog_content(dialog, area, max_height=680)
    area.add(label('Sleep and breaks keep time free. Reminders during them stay in the log.'))
    book = Gtk.Notebook()
    area.add(book)
    date = day.isoformat()
    pages = {}
    for key, title in [('usual', 'Usual'), ('weekend', 'Sat & Sun'), (date, f'Only {day:%a %d %b}')]:
        parent = 'weekend' if key == date and day.weekday() >= 5 else 'usual'
        page = Hours(saved.get(key, saved.get(parent, usual)), None if key == 'usual' else key in saved)
        pages[key] = page
        book.append_page(page, Gtk.Label(label=title))
        if page.enabled:
            def sync(toggle, section=page, base=parent):
                if toggle.get_active() and not section.content.get_visible():
                    # Copy the latest usual hours when first creating an override.
                    source = pages[base]
                    if source.enabled and not source.enabled.get_active():
                        source = pages['usual']
                    if not section.initialized:
                        section.wake.set_text(source.wake.get_text())
                        section.bed.set_text(source.bed.get_text())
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
            page.initialized = key in saved
            page.enabled.connect('toggled', sync)
    error = label('', 'fd-badge-warn')
    dialog.get_content_area().add(error)
    dialog.show_all()
    error.hide()
    for page in pages.values():
        if page.enabled:
            page.content.set_visible(page.enabled.get_active())
    if just_day:
        book.set_current_page(2)
        pages[date].enabled.set_active(True)
    elif day.weekday() >= 5 and 'weekend' in saved:
        book.set_current_page(1)
    keys = list(pages)
    try:
        while dialog.run() == Gtk.ResponseType.OK:
            try:
                result = saved.copy()
                for i, (key, page) in enumerate(pages.items()):
                    if page.enabled and not page.enabled.get_active():
                        result.pop(key, None)
                        continue
                    result[key] = page.values()
                    routines.validate({'usual': result[key]})
                routines.validate(result)
            except ValueError as exc:
                tab = i
                if isinstance(exc, routines.RoutineConflictError):
                    tab = keys.index(next((k for k in (date, 'weekend', 'usual')
                                          if k in exc.keys and k in result), 'usual'))
                book.set_current_page(tab)
                error.set_text(str(exc))
                error.show()
                continue
            if win.app.update_config(lambda data: data.update(routine=result)):
                win.refresh_all()
                win.feedback('Routine saved', 'See your available time in Day.')
                return
            error.set_text('Could not save the routine. Check your settings.')
            error.show()
    finally:
        dialog.destroy()
