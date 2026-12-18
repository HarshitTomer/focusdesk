"""Compact GTK3 pickers that keep dates and times in storage format."""

import datetime as dt

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GLib, Gtk


class _Picker(Gtk.Box):
    def __init__(self, text, activates_default, name, placeholder, icon, width):
        super().__init__(spacing=4)
        self.entry = Gtk.Entry(activates_default=activates_default, width_chars=width)
        self.entry.set_placeholder_text(placeholder)
        self.entry.get_accessible().set_name(name)
        self.pack_start(self.entry, True, True, 0)
        self.menu = Gtk.MenuButton()
        self.menu.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
        self.menu.set_tooltip_text(f'Choose {name.lower()}')
        self.menu.get_accessible().set_name(f'Choose {name.lower()}')
        self.pack_start(self.menu, False, False, 0)
        self.popover = Gtk.Popover()
        self.menu.set_popover(self.popover)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        self.popover.add(self.content)
        self.set_text(text)
        self.entry.connect('focus-out-event', self._format_entry)

    def _format_entry(self, _entry, _event):
        self.set_text(self.get_text())
        return False

    def get_text(self):
        text = self.entry.get_text().strip()
        try:
            return self._canonical(text)
        except ValueError:
            return text

    def set_text(self, text):
        self.entry.set_text(text or '')

    def grab_focus(self):
        self.entry.grab_focus()

    def _select(self, text):
        self.set_text(text)
        self.popover.hide()
        self.menu.grab_focus()

    def _shortcuts(self, options):
        row = Gtk.Box(spacing=4, homogeneous=True)
        for caption, value in options:
            button = Gtk.Button(label=caption)
            button.connect('clicked', lambda _, get_value=value: self._select(get_value()))
            row.pack_start(button, True, True, 0)
        self.content.pack_start(row, False, False, 0)


class DatePicker(_Picker):
    """A local calendar date, exposed as YYYY-MM-DD."""

    DISPLAY_FORMAT = '%d %b %Y'

    def __init__(self, text='', *, optional=False, activates_default=False, name='Date'):
        super().__init__(text, activates_default, name,
                         f'{name} (optional)' if optional else name,
                         'x-office-calendar-symbolic', 12)
        self.entry.set_tooltip_text('Type a date or open the calendar')
        self.calendar = Gtk.Calendar()
        self.content.pack_start(self.calendar, False, False, 0)
        self._clicked_month = None
        self.calendar.connect('button-press-event', self._remember_clicked_month)
        self.calendar.connect('day-selected', self._select_clicked_day)
        self.calendar.connect('key-press-event', self._calendar_key)
        self.popover.connect('show', self._sync_calendar)
        choose = Gtk.Button(label='Use selected date')
        choose.connect('clicked', lambda *_: self._use_calendar())
        self.content.pack_start(choose, False, False, 0)
        shortcuts = [
            ('Today', lambda: dt.date.today().isoformat()),
            ('Tomorrow', lambda: (dt.date.today() + dt.timedelta(days=1)).isoformat()),
        ]
        if optional:
            shortcuts.append(('Clear', lambda: ''))
        self._shortcuts(shortcuts)
        self.content.show_all()

    @classmethod
    def _canonical(cls, text):
        try:
            return dt.date.fromisoformat(text).isoformat()
        except ValueError:
            return dt.datetime.strptime(text, cls.DISPLAY_FORMAT).date().isoformat()

    def set_text(self, text):
        try:
            text = dt.date.fromisoformat(text).strftime(self.DISPLAY_FORMAT)
        except (ValueError, TypeError):
            pass
        super().set_text(text)

    def _sync_calendar(self, _popover):
        try:
            date = dt.date.fromisoformat(self.get_text())
        except ValueError:
            date = dt.date.today()
        self.calendar.select_month(date.month - 1, date.year)
        self.calendar.select_day(date.day)
        self.calendar.grab_focus()

    def _remember_clicked_month(self, _calendar, event):
        if event.button == Gdk.BUTTON_PRIMARY:
            self._clicked_month = self.calendar.get_date()[:2]
            GLib.idle_add(self._finish_calendar_click)
        return False

    def _finish_calendar_click(self):
        self._clicked_month = None
        return GLib.SOURCE_REMOVE

    def _select_clicked_day(self, _calendar):
        # Month arrows emit day-selected too. Keep the popover open when paging.
        if self._clicked_month == self.calendar.get_date()[:2]:
            self._clicked_month = None
            self._use_calendar()

    def _use_calendar(self):
        year, month, day = self.calendar.get_date()
        self._select(dt.date(year, month + 1, day).isoformat())

    def _calendar_key(self, _calendar, event):
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._use_calendar()
            return True
        return False


class TimePicker(_Picker):
    """A directly editable local 24-hour time, exposed as HH:MM."""

    def __init__(self, text='', *, optional=False, activates_default=False, name='Time'):
        super().__init__(text, activates_default, name,
                         'Optional' if optional else 'HH:MM',
                         'preferences-system-time-symbolic', 6)
        self.entry.set_tooltip_text('Type a 24-hour time, e.g. 09:30')
        self.hour = Gtk.SpinButton.new_with_range(0, 23, 1)
        self.minute = Gtk.SpinButton.new_with_range(0, 59, 1)
        for spin, label, tip in (
            (self.hour, f'{name} hour', 'Hour (0–23)'),
            (self.minute, f'{name} minute', 'Minute (0–59)'),
        ):
            spin.set_numeric(True)
            spin.set_wrap(True)
            spin.set_width_chars(2)
            spin.set_tooltip_text(tip)
            spin.get_accessible().set_name(label)
            spin.connect('output', self._pad_spin)
            spin.connect('activate', lambda *_: self._use_time())
            self._pad_spin(spin)
        spin_row = Gtk.Box(spacing=4)
        spin_row.pack_start(self.hour, True, True, 0)
        spin_row.pack_start(Gtk.Label(label=':'), False, False, 0)
        spin_row.pack_start(self.minute, True, True, 0)
        self.content.pack_start(spin_row, False, False, 0)
        choose = Gtk.Button(label='Use selected time')
        choose.connect('clicked', lambda *_: self._use_time())
        self.content.pack_start(choose, False, False, 0)
        self.popover.connect('show', lambda *_: self._sync_time())
        self._sync_time(focus=False)
        for clocks in (('08:00', '09:30', '12:00'), ('14:00', '17:00', '20:00')):
            self._shortcuts([(clock, lambda value=clock: value) for clock in clocks])
        if optional:
            self._shortcuts([('Clear', lambda: '')])
        self.content.show_all()

    @staticmethod
    def _canonical(text):
        return dt.datetime.strptime(text, '%H:%M').strftime('%H:%M')

    @staticmethod
    def _pad_spin(spin):
        spin.set_text(f'{spin.get_value_as_int():02d}')
        return True

    def _sync_time(self, *, focus=True):
        try:
            parsed = dt.datetime.strptime(self.get_text(), '%H:%M').time()
        except ValueError:
            parsed = dt.datetime.now().time()
        self.hour.set_value(parsed.hour)
        self.minute.set_value(parsed.minute)
        if focus:
            self.hour.grab_focus()

    def _use_time(self):
        self.hour.update()
        self.minute.update()
        self._select(f'{self.hour.get_value_as_int():02d}:{self.minute.get_value_as_int():02d}')
