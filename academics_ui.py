"""Timetable, attendance check-ins, course progress, and assignment tasks UI."""
from collections import defaultdict, deque
from copy import deepcopy
import datetime as dt
import time

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

import academics
import agenda
import core
import goal_ui
from goal_ui import action_menu, wrap_dialog_content
import goals
import worklog
from core import format_duration
from date_time_ui import DatePicker, TimePicker


KIND_LABELS = {
    '': 'Task',
    'study': 'Study',
    'assignment': 'Assignment',
    'lab': 'Lab',
    'reading': 'Reading',
    'exam_prep': 'Exam prep',
    'admin': 'Admin',
}


def label(text, style='fd-muted', max_chars=None):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    if max_chars:
        widget.set_max_width_chars(max_chars)
    widget.get_style_context().add_class(style)
    return widget


def button(text, callback, style='fd-plain'):
    widget = Gtk.Button(label=text)
    widget.get_style_context().add_class(style)
    widget.connect('clicked', lambda *_: callback())
    return widget


def starting(app, event):
    return bool(event and getattr(app, 'is_starting_key', lambda key: False)(agenda.event_key(event)))


def review_booking(win, row):
    """Return an action only after GTK releases the modal grab."""
    event = row['event']
    appt = event['appointment']
    now = dt.datetime.now()
    view = agenda.day_view(win.app.db, event['start'].date(), win.app.cfg, now, win.app.state)
    mins = agenda.remaining_booking_minutes(event, now, view=view)
    current = event['start'] <= now < event['until']
    dialog = Gtk.Dialog(title='Review booking', transient_for=win, modal=True)
    body = dialog.get_content_area()
    body.set_border_width(16)
    body.set_spacing(8)
    body.add(label(row['title'], 'fd-section', 40))
    body.add(label(f"{row['start_text']}–{row['end_text']} · Reminder {appt['decision']}"))
    if current and not mins:
        body.add(label('Under 1 min left'))
    dialog.add_button('Close', Gtk.ResponseType.CANCEL)
    if not row.get('continued'):
        if starting(win.app, event):
            dialog.add_button('Starting…', 1).set_sensitive(False)
        else:
            if current and mins and not win.app.state:
                dialog.add_button(f'Start remaining ({mins} min)', 1)
            if row.get('movable'):
                dialog.add_button('Move…', 2)
            dialog.add_button('Skip occurrence', 3)
    dialog.show_all()
    try:
        return dialog.run(), mins
    finally:
        dialog.destroy()


def course_choices(combo, db, selected=None, include_none=True):
    items = [c for c in academics.all_courses(db, include_archived=True)
             if not c['archived'] or c['id'] == selected]
    combo.remove_all()
    if include_none:
        combo.append('0', 'No course')
    for c in items:
        text = academics.course_label(c)
        combo.append(str(c['id']), text if len(text) <= 34 else text[:33] + '…')
    if not combo.set_active_id(str(selected or 0)):
        combo.set_active(0)
    return items


def selected_course_id(combo):
    return int(combo.get_active_id() or 0) or None


def due_text(due_at, now=None):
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


def short_minutes(minutes):
    minutes = max(0, int(minutes))
    hours, rem = divmod(minutes, 60)
    if hours and rem:
        return f'{hours}h {rem}m'
    if hours:
        return f'{hours}h'
    return f'{rem}m'


def human_minutes(seconds):
    """Format duration as '35 min', '2 h', '1 h 15 min', '0 min'."""
    total = max(0, int(seconds))
    if 0 < total < 60:
        return '< 1 min'
    mins = total // 60
    hours, rem = divmod(mins, 60)
    if hours and rem:
        return f'{hours} h {rem} min'
    if hours:
        return f'{hours} h'
    return f'{rem} min'


def lifetime_effort_text(item):
    """Whole-task lifetime effort. Zero estimate means unknown."""
    seconds = worklog.logged_seconds(item)
    est = item.get('estimate_minutes') or 0
    if not est:
        return f'Logged {human_minutes(seconds)}' if seconds > 0 else ''
    return f'Logged {human_minutes(seconds)} of {human_minutes(est * 60)} estimated'


def effort_text(item):
    """Use the task estimate, never a reminder or a single timer's duration."""
    planned = item.get('estimate_minutes')
    if not planned:
        return ''
    seconds = worklog.logged_seconds(item)
    actual = format_duration(seconds) if seconds else '0m'
    text = f'Task total · {short_minutes(planned)} planned · {actual} logged'
    delta = int((seconds - planned * 60) / 60)
    if delta > 0:
        text += f' · {short_minutes(delta)} over estimate'
    elif seconds and delta < 0 and item.get('outcome') == 'Done':
        text += f' · {short_minutes(-delta)} under estimate'
    return text


def attendance_line(stats):
    if stats['held'] == 0:
        base = f"No held classes yet · Target {stats['target']}% (only Present counts)"
    else:
        base = f"{stats['attended']} / {stats['held']} attended ({stats['percentage']:.1f}%) · Target {stats['target']}%"
    extras = []
    if stats['excused']:
        extras.append(f"{stats['excused']} excused")
    if stats['cancelled']:
        extras.append(f"{stats['cancelled']} cancelled")
    if stats['unmarked']:
        extras.append(f"{stats['unmarked']} unmarked")
    return base + (' · ' + ' · '.join(extras) if extras else '')


def attendance_margin(stats):
    if stats['held'] == 0:
        return 'Mark Present, Absent, or Cancelled as classes happen.'
    if stats['met']:
        if stats['can_miss']:
            noun = 'class' if stats['can_miss'] == 1 else 'classes'
            text = f"Buffer · Can miss {stats['can_miss']} more {noun} and stay ≥ {stats['target']}%"
        else:
            text = f"On the {stats['target']}% line · attend the next class to stay above target"
    elif stats['need_attend'] is None:
        text = 'Cannot reach 100% after missing a class'
    else:
        noun = 'class' if stats['need_attend'] == 1 else 'classes'
        text = f"Attend next {stats['need_attend']} {noun} in a row to reach {stats['target']}%"
        if not stats['feasible']:
            text += ' · Not enough scheduled classes left this term'
    if stats['remaining'] is not None:
        text += f" · {stats['remaining']} scheduled left"
    return text


class TimetablePage(Gtk.ScrolledWindow):
    def __init__(self, window):
        super().__init__()
        self.win = window
        self.app = window.app
        self.db = self.app.db
        self.week_offset = 0
        self.unmarked_expanded = False
        self._review_buttons = []
        self._review_index = None
        self._focus_target = None
        self._undo_mark = None
        self.view_mode = 'grid'
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.box.set_border_width(18)
        self.add(self.box)
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

    def _ref_day(self):
        return dt.date.today() + dt.timedelta(weeks=self.week_offset)

    def refresh(self):
        scroll = self.get_vadjustment().get_value()
        focus = self.win.get_focus()
        focused_tile = getattr(focus, '_occurrence', None)
        grid_x = self._grid_scroll.get_hadjustment().get_value() if getattr(self, '_grid_scroll', None) else 0
        self._grid_scroll = None
        self._tiles = {}
        if self._review_index is None and focus in self._review_buttons:
            self._review_index = self._review_buttons.index(focus)
        self._review_buttons = []
        for child in self.box.get_children():
            child.destroy()

        today = dt.date.today()
        ref_day = self._ref_day()
        monday = ref_day - dt.timedelta(days=ref_day.weekday())
        sunday = monday + dt.timedelta(days=6)
        courses = academics.all_courses(self.db, include_archived=False)

        top = Gtk.Box(spacing=6)
        top.pack_start(label('Timetable', 'fd-title'), True, True, 0)
        previous = button('‹', lambda: self._shift_week(-1), 'fd-pill')
        previous.set_tooltip_text('Previous week')
        top.pack_start(previous, False, False, 0)
        week_caption = 'This week' if self.week_offset == 0 else f"{monday.strftime('%d %b')}–{sunday.strftime('%d %b')}"
        top.pack_start(button(week_caption, lambda: self._shift_week(0, reset=True), 'fd-pill'), False, False, 0)
        following = button('›', lambda: self._shift_week(1), 'fd-pill')
        following.set_tooltip_text('Next week')
        top.pack_start(following, False, False, 0)
        if courses:
            top.pack_end(button('+ Add class', lambda: self.edit_slot(), 'suggested-action'), False, False, 0)
            top.pack_end(action_menu('More…', [
                ('New course by slot', lambda: self.win.courses_page.edit_course()),
                ('Add extra class', self._extra_dialog),
                ('Mark day holiday', self._holiday_dialog),
            ], description='Course and calendar options'), False, False, 0)
        self.box.pack_start(top, False, False, 0)

        if not courses:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            empty.get_style_context().add_class('fd-card')
            empty.add(label('Keep your class timetable and attendance here', 'fd-section'))
            empty.add(label(
                'Choose an IITB slot when you add a course, or enter your own class times.'
            ))
            actions = Gtk.Box(spacing=8)
            actions.pack_start(button('+ Add first course', lambda: self.win.courses_page.edit_course(), 'suggested-action'), False, False, 0)
            empty.pack_start(actions, False, False, 0)
            self.box.pack_start(empty, False, False, 0)
            self.box.show_all()
            return

        now = dt.datetime.now()
        if self.week_offset == 0:
            overview = academics.next_class_overview(
                self.db,
                now=now,
                buffer_minutes=self.app.cfg.get('class_buffer_minutes', academics.CLASS_BUFFER_MINUTES),
            )
            if overview['next_class'] or overview['relevant_assessment']:
                summary_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                summary_card.get_style_context().add_class('fd-card')
                summary_card.get_style_context().add_class('fd-compact')
                nxt = overview['next_class']
                if nxt:
                    occ_day = dt.date.fromisoformat(nxt['day'])
                    day_lbl = 'Today' if occ_day == today else ('Tomorrow' if occ_day == today + dt.timedelta(days=1) else occ_day.strftime('%a %d %b'))
                    room = f" · {nxt['room']}" if nxt.get('room') else ''
                    leave_txt = ''
                    if overview['leave_by'] is not None:
                        leave_txt = f" · Leave by {overview['leave_by'].strftime('%H:%M')} ({overview['travel_minutes']}m travel)"
                    summary_card.pack_start(
                        label(f"Next class · {day_lbl} {nxt['start_time']}–{nxt['end_time']} · {nxt['label']}{room}{leave_txt}", 'fd-goal-line'),
                        False, False, 0,
                    )
                rel = overview['relevant_assessment']
                if rel:
                    assess_row = Gtk.Box(spacing=8)
                    due_txt = rel['due_day'] + (f" {rel['due_time']}" if rel.get('due_time') else '')
                    assess_row.pack_start(
                        label(f"Upcoming assessment · {rel['course_short']} · {rel['title']} · Due {due_txt}", 'fd-muted'),
                        True, True, 0,
                    )
                    if rel.get('work_id'):
                        prep_btn = button('Open prep', lambda wid=rel['work_id']: self.win.tasks_page.reveal_task(wid), 'fd-mini')
                        prep_btn.get_accessible().set_name(f"Open prep task for {rel['title']}")
                        assess_row.pack_end(prep_btn, False, False, 0)
                    summary_card.pack_start(assess_row, False, False, 0)
                self.box.pack_start(summary_card, False, False, 0)
            unmarked = academics.unmarked_classes(self.db, now=now)
            self._outstanding = {self._occ_key(o): i for i, o in enumerate(unmarked)}
            if unmarked:
                self._render_unmarked_card(unmarked)

        undo = None
        if self._undo_mark:
            occ, status = self._undo_mark[:2]
            caption = f"Undo {status or 'clear'} · {occ['day']} {occ['start_time']}   Ctrl+Z"
            undo = button(caption, self.undo_attendance, 'fd-plain')
            undo.set_tooltip_text(occ['label'])
            self.box.pack_start(undo, False, False, 0)

        grid_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        grid_card.get_style_context().add_class('fd-card')
        grid_head = Gtk.Box(spacing=8)
        grid_head.pack_start(label(f"Week of {monday.strftime('%d %b %Y')}", 'fd-section'), True, True, 0)
        mode_box = Gtk.Box(spacing=4)
        for mode_key, mode_cap in (('grid', 'Grid'), ('list', 'List')):
            btn = button(mode_cap, lambda m=mode_key: self._set_view_mode(m), 'fd-pill')
            if self.view_mode == mode_key:
                btn.get_style_context().add_class('fd-pill-active')
            mode_box.pack_start(btn, False, False, 0)
        grid_head.pack_end(mode_box, False, False, 0)
        lead = self.app.cfg.get('class_reminder_minutes', 30)
        quiet_txt = 'Auto-focus paused in class' if self.app.cfg.get('pause_auto_during_classes', True) else 'Auto-focus unchanged'
        rem_txt = f'Remind {lead}m before class block' if lead else 'Class reminders off'
        timing = label(f'{rem_txt} · {quiet_txt}')
        timing.set_tooltip_text('Change this in Settings → Rules & schedule')
        grid_head.pack_end(timing, False, False, 0)
        grid_card.pack_start(grid_head, False, False, 0)

        if self.view_mode == 'list':
            self._render_list_schedule(grid_card, ref_day, today, now)
        else:
            self._render_time_grid(grid_card, ref_day, today, now)
        self.box.pack_start(grid_card, False, False, 0)
        self.box.show_all()
        index, self._review_index = self._review_index, None
        focus_target, self._focus_target = self._focus_target, None
        restore_scroll = focus_target is None
        if focus_target is not None:
            target = self._tiles.get(focus_target)
        elif index is not None:
            buttons = self._review_buttons
            target = buttons[min(index, len(buttons) - 1)] if buttons else undo
        else:
            target = self._tiles.get(focused_tile)

        def restore():
            if self.get_mapped():
                if target and target.get_mapped():
                    target.grab_focus()
                    if restore_scroll:
                        self.get_vadjustment().set_value(scroll)
                if restore_scroll and grid_x and self._grid_scroll:
                    self._grid_scroll.get_hadjustment().set_value(grid_x)
            return False

        if target or (restore_scroll and grid_x):
            GLib.idle_add(restore)

    @staticmethod
    def _occ_key(occ):
        return academics.occurrence_key(occ)

    def _resolve_occurrence(self, target):
        if isinstance(target, dict):
            try:
                key = self._occ_key(target)
            except (KeyError, TypeError):
                return None, None
            expect_active = not target.get('cancelled', False)
        elif isinstance(target, (tuple, list)) and len(target) == 6:
            key = tuple(target)
            expect_active = True
        else:
            return None, None
        day_str = key[0]
        if not isinstance(day_str, str):
            return None, None
        try:
            day_obj = dt.date.fromisoformat(day_str)
        except ValueError:
            return None, None
        live = next(
            (o for o in academics.day_classes(self.db, day_obj, include_cancelled=True)
             if self._occ_key(o) == key),
            None,
        )
        if not live or (expect_active and live['cancelled']):
            return None, None
        return live, key

    def focus_occurrence(self, target, *, open_dialog=False):
        live, key = self._resolve_occurrence(target)
        if not live:
            self.win.feedback('Class unavailable', 'That class was changed or removed.')
            return False
        today = dt.date.today()
        today_monday = today - dt.timedelta(days=today.weekday())
        target_day = dt.date.fromisoformat(live['day'])
        target_monday = target_day - dt.timedelta(days=target_day.weekday())
        self.week_offset = (target_monday - today_monday).days // 7
        self._review_index = None
        self._focus_target = key
        if self.win.notebook.get_current_page() == 6:
            self.refresh()
        else:
            self.win._dirty_pages.add(6)
            self.win.notebook.set_current_page(6)
        if open_dialog:
            self._occurrence_dialog(live)
        return True

    def review_unmarked(self):
        self.week_offset = 0
        self.unmarked_expanded = True
        self._review_index = 0
        self._focus_target = None
        self.get_vadjustment().set_value(0)
        self.win._dirty_pages.add(6)
        self.win.notebook.set_current_page(6)

    def _set_view_mode(self, mode):
        self.view_mode = mode
        self.refresh()

    def _render_list_schedule(self, grid_card, ref_day, today, now):
        week = academics.week_schedule(self.db, ref_day=ref_day, now=now)
        show_days = 7 if any(classes for _, classes in week[5:]) else 5
        for day_obj, items in week[:show_days]:
            day = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            day.get_style_context().add_class('fd-day')
            if day_obj == today:
                day.get_style_context().add_class('fd-day-met')
            heading = day_obj.strftime('%A %d %b')
            day.add(label(heading if items else heading + ' · No classes', 'fd-goal-line'))
            for occ in items:
                day.add(self._tile(occ))
            grid_card.add(day)

    def _render_time_grid(self, grid_card, ref_day, today, now):
        grid_data = academics.timetable_grid(self.db, ref_day=ref_day, now=now)
        days = grid_data['days']
        grid = Gtk.Grid(column_spacing=6, row_spacing=6)
        grid.set_column_homogeneous(False)

        corner = label('Time', 'fd-tt-time')
        corner.set_xalign(1.0)
        grid.attach(corner, 0, 0, 1, 1)

        for day_idx, day_obj in enumerate(days):
            hdr = Gtk.Label(label=day_obj.strftime('%a %d %b'), xalign=0.5)
            hdr_box = Gtk.Box()
            hdr_box.set_hexpand(True)
            hdr_box.get_style_context().add_class('fd-day')
            if day_obj == today:
                hdr_box.get_style_context().add_class('fd-day-met')
            hdr_box.pack_start(hdr, True, True, 0)
            grid.attach(hdr_box, day_idx + 1, 0, 1, 1)

        today_str = today.isoformat()
        now_ts = now.timestamp()
        next_start_ts = None
        if self.week_offset == 0:
            upcoming_today = [
                occ['start_ts']
                for row in grid_data['rows']
                for items in row['cells'].values()
                for occ in items
                if occ.get('day') == today_str and not occ.get('cancelled') and occ['start_ts'] > now_ts
            ]
            if upcoming_today:
                next_start_ts = min(upcoming_today)

        def make_tile(occ):
            active_today = (
                self.week_offset == 0
                and occ.get('day') == today_str
                and not occ.get('cancelled')
            )
            is_now = active_today and occ['start_ts'] <= now_ts < occ['end_ts']
            next_mins = (
                max(1, int((occ['start_ts'] - now_ts) // 60))
                if active_today and next_start_ts is not None and occ['start_ts'] == next_start_ts
                else None
            )
            tile = self._grid_tile(occ, is_now=is_now, next_mins=next_mins)
            tile.set_hexpand(True)
            return tile

        covered = set()
        for row_idx, row in enumerate(grid_data['rows'], start=1):
            if row['kind'] == 'lunch':
                lunch_lbl = Gtk.Label(label='Campus lunch recess · 12:30–14:00', xalign=0.5)
                lunch_lbl.set_hexpand(True)
                lunch_lbl.get_style_context().add_class('fd-tt-lunch')
                grid.attach(lunch_lbl, 0, row_idx, len(days) + 1, 1)
                continue

            time_lbl = Gtk.Label(label=row['label'], xalign=1.0, valign=Gtk.Align.CENTER)
            time_lbl.get_style_context().add_class('fd-tt-time')
            grid.attach(time_lbl, 0, row_idx, 1, 1)

            for day_idx, day_obj in enumerate(days):
                if (row_idx, day_idx) in covered:
                    continue
                cell_items = row['cells'].get(day_idx, [])
                if not cell_items:
                    empty_btn = Gtk.Button(label='+')
                    empty_btn.set_hexpand(True)
                    empty_btn.set_tooltip_text('Add class in this slot')
                    empty_btn.get_style_context().add_class('fd-tt-empty')
                    empty_btn.connect(
                        'clicked',
                        lambda *_, wd=day_obj.weekday(), st=row['start'], en=row['end']: self.edit_slot(
                            default_weekday=wd, default_start=st, default_end=en
                        ),
                    )
                    grid.attach(empty_btn, day_idx + 1, row_idx, 1, 1)
                elif len(cell_items) == 1:
                    occ = cell_items[0]
                    span = occ.get('rowspan', 1)
                    tile = make_tile(occ)
                    if span > 1:
                        for extra in range(1, span):
                            covered.add((row_idx + extra, day_idx))
                    grid.attach(tile, day_idx + 1, row_idx, 1, span)
                else:
                    stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                    stack.set_hexpand(True)
                    for occ in cell_items:
                        stack.pack_start(make_tile(occ), False, False, 0)
                    grid.attach(stack, day_idx + 1, row_idx, 1, 1)

        # Scroll just the columns so the List switch and week controls stay in reach.
        self._grid_scroll = Gtk.ScrolledWindow()
        self._grid_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self._grid_scroll.add(grid)
        grid_card.pack_start(self._grid_scroll, False, False, 0)

    def _render_unmarked_card(self, items):
        exp = Gtk.Expander(label=f'Review unmarked classes · {len(items)}')
        exp.set_expanded(self.unmarked_expanded)
        exp.connect('notify::expanded', lambda widget, *_: setattr(self, 'unmarked_expanded', widget.get_expanded()))
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.get_style_context().add_class('fd-card')
        for occ in items:
            inner.pack_start(self._attendance_row(occ), False, False, 0)
        exp.add(inner)
        self.box.pack_start(exp, False, False, 0)

    def _attendance_row(self, occ):
        row = Gtk.Box(spacing=6)
        row.get_style_context().add_class('fd-row')
        when = f"{occ['day']} · "
        meta = [f"{when}{occ['start_time']}–{occ['end_time']}", occ['label'], occ['kind']]
        if occ['room']:
            meta.append(occ['room'])
        if occ['extra']:
            meta.append('Extra')
        if occ['conflict']:
            meta.append('Overlap')
        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        txt.pack_start(label(' · '.join(meta), 'fd-goal-line'), False, False, 0)
        if occ['attendance_note'] or occ['cancel_note']:
            txt.pack_start(label(occ['attendance_note'] or occ['cancel_note']), False, False, 0)
        row.pack_start(txt, True, True, 0)
        present = button('Present', lambda: self._toggle_status(occ, 'Present'), 'fd-mini')
        present._occurrence = self._occ_key(occ)
        self._review_buttons.append(present)
        row.add(present)
        row.add(action_menu('More…', [
            ('Absent', lambda: self._toggle_status(occ, 'Absent')),
            ('Excused', lambda: self._toggle_status(occ, 'Excused')),
            ('No class', lambda: self._toggle_status(occ, 'Cancelled')),
            ('Details', lambda: self._occurrence_dialog(occ)),
        ], description='Other attendance options'))
        return row

    def _tile(self, occ):
        lines = [f"{occ['start_time']}–{occ['end_time']}", f"{occ['label']} · {occ['kind']}"]
        tags = []
        if occ['room']:
            tags.append(occ['room'])
        if occ['cancelled']:
            tags.append('Cancelled')
        elif occ['attendance_status']:
            tags.append(occ['attendance_status'])
        if occ['extra']:
            tags.append('Extra')
        if occ['conflict']:
            tags.append('Overlap')
        if tags:
            lines.append(' · '.join(tags))
        btn = Gtk.Button()
        lbl = Gtk.Label(label='\n'.join(lines), xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        btn.add(lbl)
        btn._occurrence = self._occ_key(occ)
        self._tiles[btn._occurrence] = btn
        btn.connect('popup-menu', lambda widget: self._attendance_menu(widget, None, occ))
        btn.connect('button-press-event', self._attendance_menu, occ)
        btn.get_style_context().add_class('fd-plain')
        if occ['attendance_status'] == 'Present':
            btn.get_style_context().add_class('fd-pill-active')
        elif occ['cancelled']:
            btn.get_style_context().add_class('fd-muted')
        btn.connect('clicked', lambda *_, o=occ: self._occurrence_dialog(o))
        return btn

    def _grid_tile(self, occ, is_now=False, next_mins=None):
        course_name = occ.get('short') or occ['label']
        line1 = f"{course_name} · Slot {occ['slot_code']}" if occ.get('slot_code') else course_name
        meta = [f"{occ['start_time']}–{occ['end_time']}"]
        if occ.get('room'):
            meta.append(occ['room'])
        kind = occ.get('kind', 'Lecture')
        if kind != 'Lecture':
            meta.append({'Lab': 'Lab', 'Tutorial': 'Tut', 'Seminar': 'Sem'}.get(kind, kind))
        if occ.get('extra'):
            meta.append('Extra')
        lines = [line1, ' · '.join(meta)]

        status_parts = []
        if occ.get('cancelled'):
            status_parts.append('Cancelled')
        else:
            att = occ.get('attendance_status', '')
            if att == 'Present':
                status_parts.append('✓ Present')
            elif att == 'Absent':
                status_parts.append('✗ Absent')
            elif att == 'Excused':
                status_parts.append('Excused')
            elif occ.get('state') == 'ended':
                status_parts.append('○ Unmarked')
            elif occ.get('state') == 'ongoing' and not is_now:
                status_parts.append('In class')
            if is_now:
                status_parts.append('● Now')
            elif next_mins is not None:
                status_parts.append(f'Next · {short_minutes(next_mins)}')
            if occ.get('conflict'):
                status_parts.append('Overlap')
        if status_parts:
            lines.append(' · '.join(status_parts))

        btn = Gtk.Button()
        # Keep each explicit line in its own paragraph. A wrapping button
        # in a spanning Gtk.Grid row can be allocated only its unwrapped height.
        lbl = Gtk.Label(label='\n'.join(lines), xalign=0, yalign=0.5,
                        ellipsize=Pango.EllipsizeMode.END, width_chars=12, max_width_chars=18)
        lbl.set_margin_top(3)
        lbl.set_margin_bottom(3)
        btn.add(lbl)
        ctx = btn.get_style_context()
        btn._occurrence = self._occ_key(occ)
        self._tiles[btn._occurrence] = btn
        ctx.add_class('fd-tt-cell')
        ctx.add_class(f"fd-course-{occ['course_id'] % 6}")
        if occ.get('cancelled'):
            ctx.add_class('fd-tt-cancelled')
        if is_now:
            ctx.add_class('fd-tt-now')
        hint = 'Click for details · Right-click for attendance'
        if not occ.get('cancelled'):
            hint += ' · Shift+click for Present'
        btn.set_tooltip_text('\n'.join([*lines, hint]))
        btn.connect('clicked', lambda _: self._grid_clicked(occ))
        btn.connect('button-press-event', self._attendance_menu, occ)
        btn.connect('popup-menu', lambda widget: self._attendance_menu(widget, None, occ))
        return btn

    def _attendance_menu(self, widget, event, occ):
        if event and event.button != 3:
            return False
        menu = Gtk.Menu()
        for status in academics.ATTENDANCE_STATUSES:
            caption = 'No class' if status == 'Cancelled' else status
            if occ['attendance_status'] == status or (status == 'Cancelled' and occ['cancelled']):
                caption = 'Clear ' + caption.lower()
            item = Gtk.MenuItem(label=caption)
            item.connect('activate', lambda _, value=status: self._toggle_status(occ, value))
            menu.append(item)
        menu.attach_to_widget(widget, None)
        menu.connect('selection-done', lambda popup: popup.destroy())
        menu.show_all()
        if event:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(widget, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)
        return True

    def _grid_clicked(self, occ):
        event = Gtk.get_current_event()
        if (event and event.type == Gdk.EventType.BUTTON_RELEASE and event.get_button()[1] == 1
                and event.get_state()[1] & Gdk.ModifierType.SHIFT_MASK and not occ.get('cancelled')):
            if occ.get('attendance_status') != 'Present':
                self.win._forget_undo()
                self._undo_mark = (occ, 'Present', (occ.get('attendance_note', '') or '').strip())
            self.app.mark_class_attendance(occ, 'Present', note=occ.get('attendance_note', ''))
        else:
            self._occurrence_dialog(occ)

    def _shift_week(self, delta, reset=False):
        self.week_offset = 0 if reset else self.week_offset + delta
        self.refresh()

    def _toggle_status(self, occ, status):
        if occ['attendance_status'] == status or (status == 'Cancelled' and occ['cancelled']):
            status = ''
        if self.week_offset == 0 and self.unmarked_expanded:
            self._review_index = self._outstanding.get(self._occ_key(occ))
        self.win._forget_undo()
        self._undo_mark = (occ, status, '')
        self._apply_mark(occ, status)

    def _apply_mark(self, occ, status):
        if status:
            note = occ.get('attendance_note', '')
            if status == 'Cancelled' and not note:
                note = occ.get('cancel_note', '')
            if self._undo_mark and self._undo_mark[:2] == (occ, status):
                self._undo_mark = (occ, status, (note or '').strip())
            self.app.mark_class_attendance(occ, status, note=note)
        else:
            if self._undo_mark and self._undo_mark[:2] == (occ, status):
                self._undo_mark = (occ, status, '')
            academics.clear_attendance(
                self.db, occ['course_id'], occ['day'], occ['start_time'], kind=occ['kind'],
                slot_id=occ.get('slot_id'), override_id=occ.get('override_id'))
            self.win.refresh_all()

    def undo_attendance(self):
        if not self._undo_mark:
            return False
        occ, status = self._undo_mark[:2]
        written_note = self._undo_mark[2] if len(self._undo_mark) > 2 else occ.get('attendance_note', '')
        self._undo_mark = None
        day = dt.date.fromisoformat(occ['day'])
        latest = next((o for o in academics.day_classes(self.db, day, include_cancelled=True)
                       if self._occ_key(o) == self._occ_key(occ)), None)
        if (not latest or latest['attendance_status'] != status
                or (status and latest['attendance_note'] != written_note)):
            self.refresh()
            self.win.feedback('Attendance changed', 'Kept the newer entry.')
        else:
            self._apply_mark(occ, occ['attendance_status'])
        return True

    def _occurrence_dialog(self, occ):
        dlg = Gtk.Dialog(title=f"{occ['label']} · {occ['day']}", transient_for=self.win, modal=True)
        dlg.set_default_size(460, -1)
        if occ.get('slot_id'):
            dlg.add_button('Edit weekly slot', 2)
        elif occ.get('override_id'):
            dlg.add_button('Delete extra class', 3)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        area.set_border_width(16)
        area.add(label(f"{occ['course_name']}\n{occ['kind']} · {occ['start_time']}–{occ['end_time']}"
                       + (f" · {occ['room']}" if occ['room'] else ''), 'fd-section'))
        status_combo = Gtk.ComboBoxText()
        status_combo.append('', 'Unmarked')
        for s in academics.ATTENDANCE_STATUSES:
            status_combo.append(s, 'Cancelled / No class' if s == 'Cancelled' else s)
        status_combo.set_active_id('Cancelled' if occ['cancelled'] else occ['attendance_status'])
        area.add(label('Attendance'))
        area.add(status_combo)
        note_entry = Gtk.Entry(text=occ['attendance_note'] or occ['cancel_note'], placeholder_text='Topics covered or cancellation reason…')
        area.add(label('Note (optional)'))
        area.add(note_entry)
        quick = Gtk.Box(spacing=8)
        if not self.app.state:
            quick.pack_start(button('Start 10 min study', lambda: dlg.response(4), 'fd-pill'), False, False, 0)
        if occ.get('resource'):
            quick.pack_start(button('Open course folder/link', lambda: self._open_uri(occ['resource']), 'fd-pill'), False, False, 0)
        if quick.get_children():
            area.add(quick)
        wrap_dialog_content(dlg, area)
        dlg.show_all()
        res = dlg.run()
        chosen = status_combo.get_active_id() or ''
        note = note_entry.get_text().strip()
        dlg.destroy()
        if res == 4:
            course = academics.get_course(self.db, occ['course_id'])
            self.win.start_course_work(
                f"{occ['label']} · Review {occ['day']}",
                course=course,
                action=f"Review notes from {occ['kind']} ({occ['day']})",
                minutes=10,
            )
            return
        if res == 2 and occ.get('slot_id'):
            self.edit_slot(academics.get_slot(self.db, occ['slot_id']))
            return
        if res == 3 and occ.get('override_id'):
            self.win.reversible('Extra class removed', ('class_overrides', 'attendance_log'),
                                lambda: academics.remove_override(self.db, occ['override_id']))
            self.win.refresh_all()
            return
        if res == Gtk.ResponseType.OK:
            def save_mark():
                if not chosen:
                    academics.clear_attendance(
                        self.db, occ['course_id'], occ['day'], occ['start_time'],
                        kind=occ['kind'], slot_id=occ.get('slot_id'), override_id=occ.get('override_id'))
                else:
                    academics.mark_attendance(
                        self.db, occ['course_id'], occ['day'], occ['start_time'], occ['end_time'],
                        kind=occ['kind'], status=chosen, note=note,
                        slot_id=occ.get('slot_id'), override_id=occ.get('override_id'))
            self.win.reversible('Attendance updated', ('attendance_log', 'class_overrides'), save_mark)
            self.win.refresh_all()

    def _open_uri(self, raw):
        try:
            Gio.AppInfo.launch_default_for_uri(worklog.resource_uri(raw), None)
        except Exception as exc:
            self.win.feedback('Could not open resource', str(exc))

    def edit_slot(self, slot=None, course_id=None, default_weekday=None, default_start=None, default_end=None):
        slot = slot or {}
        sid = slot.get('id')
        dlg = Gtk.Dialog(title='Edit class slot' if sid else 'Add class slot', transient_for=self.win, modal=True)
        dlg.set_default_size(480, -1)
        if sid:
            dlg.add_button('Delete slot', 1)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save slot', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        grid = Gtk.Grid(column_spacing=12, row_spacing=10, margin=18)
        wrap_dialog_content(dlg, grid)

        def field(row, title, widget):
            lbl = label(title)
            lbl.set_line_wrap(False)
            grid.attach(lbl, 0, row, 1, 1)
            widget.set_hexpand(True)
            grid.attach(widget, 1, row, 1, 1)
            return widget

        course_combo = Gtk.ComboBoxText()
        course_choices(course_combo, self.db, slot.get('course_id', course_id), include_none=False)
        field(0, 'Course', course_combo)

        kind_combo = Gtk.ComboBoxText()
        for k in academics.SLOT_KINDS:
            kind_combo.append(k, k)
        kind_combo.set_active_id(slot.get('kind', 'Lecture'))
        field(1, 'Type', kind_combo)

        day_combo = Gtk.ComboBoxText()
        for idx, name in enumerate(('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')):
            day_combo.append(str(idx), name)
        day_combo.set_active_id(str(slot.get('weekday', 0 if default_weekday is None else default_weekday)))
        field(2, 'Weekday', day_combo)

        time_row = Gtk.Box(spacing=6)
        start_e = TimePicker(slot.get('start_time', default_start or '09:30'), name='Start time')
        end_e = TimePicker(slot.get('end_time', default_end or '10:30'), name='End time')
        time_row.pack_start(start_e, True, True, 0)
        time_row.pack_start(Gtk.Label(label='to'), False, False, 0)
        time_row.pack_start(end_e, True, True, 0)
        field(3, 'Time', time_row)

        room_e = field(4, 'Room', Gtk.Entry(text=slot.get('room', ''), placeholder_text='Optional override e.g. LH 102'))
        eff_row = Gtk.Box(spacing=6)
        from_e = DatePicker(slot.get('effective_from', ''), optional=True, name='From date')
        until_e = DatePicker(slot.get('effective_until', ''), optional=True, name='Until date')
        eff_row.pack_start(from_e, True, True, 0)
        eff_row.pack_start(until_e, True, True, 0)
        field(5, 'Dates (opt.)', eff_row)

        error = label('')
        grid.attach(error, 0, 6, 2, 1)
        dlg.show_all()
        while True:
            resp = dlg.run()
            if resp == 1 and sid:
                self.win.reversible('Class slot removed', ('class_slots', 'class_overrides', 'attendance_log'),
                                    lambda: academics.remove_slot(self.db, sid))
                break
            if resp != Gtk.ResponseType.OK:
                dlg.destroy()
                return
            try:
                academics.save_slot(
                    self.db,
                    selected_course_id(course_combo),
                    int(day_combo.get_active_id()),
                    start_e.get_text(),
                    end_e.get_text(),
                    kind=kind_combo.get_active_id(),
                    room=room_e.get_text(),
                    effective_from=from_e.get_text(),
                    effective_until=until_e.get_text(),
                    sid=sid,
                )
                break
            except ValueError as exc:
                error.set_text(str(exc))
        dlg.destroy()
        self.win.refresh_all()

    def _extra_dialog(self):
        dlg = Gtk.Dialog(title='Add extra / make-up class', transient_for=self.win, modal=True)
        dlg.set_default_size(440, -1)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Add class', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        grid = Gtk.Grid(column_spacing=12, row_spacing=10, margin=18)
        wrap_dialog_content(dlg, grid)

        def field(row, title, widget):
            grid.attach(label(title), 0, row, 1, 1)
            widget.set_hexpand(True)
            grid.attach(widget, 1, row, 1, 1)
            return widget

        course_combo = Gtk.ComboBoxText()
        course_choices(course_combo, self.db, include_none=False)
        field(0, 'Course', course_combo)
        kind_combo = Gtk.ComboBoxText()
        for k in academics.SLOT_KINDS:
            kind_combo.append(k, k)
        kind_combo.set_active_id('Lecture')
        field(1, 'Type', kind_combo)
        day_e = field(2, 'Date', DatePicker(dt.date.today().isoformat()))
        time_row = Gtk.Box(spacing=6)
        start_e = TimePicker('14:00', name='Start time')
        end_e = TimePicker('15:00', name='End time')
        time_row.pack_start(start_e, True, True, 0)
        time_row.pack_start(Gtk.Label(label='to'), False, False, 0)
        time_row.pack_start(end_e, True, True, 0)
        field(3, 'Time', time_row)
        room_e = field(4, 'Room', Gtk.Entry(placeholder_text='Optional'))
        note_e = field(5, 'Note', Gtk.Entry(placeholder_text='Make-up lecture…'))
        error = label('')
        grid.attach(error, 0, 6, 2, 1)
        dlg.show_all()
        while dlg.run() == Gtk.ResponseType.OK:
            try:
                academics.add_extra_class(
                    self.db,
                    selected_course_id(course_combo),
                    day_e.get_text(),
                    start_e.get_text(),
                    end_e.get_text(),
                    kind=kind_combo.get_active_id(),
                    room=room_e.get_text(),
                    note=note_e.get_text(),
                )
                break
            except ValueError as exc:
                error.set_text(str(exc))
        dlg.destroy()
        self.win.refresh_all()

    def _holiday_dialog(self):
        dlg = Gtk.Dialog(title='Mark day as holiday / no classes', transient_for=self.win, modal=True)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Mark holiday', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=16)
        wrap_dialog_content(dlg, area)
        day_e = DatePicker(dt.date.today().isoformat())
        note_e = Gtk.Entry(text='Holiday', placeholder_text='Reason (optional)')
        error = label('')
        for w in (label('Date'), day_e, label('Reason'), note_e,
                  label('Only unmarked classes will change. Saved attendance and notes are kept.'), error):
            area.add(w)
        dlg.show_all()
        while dlg.run() == Gtk.ResponseType.OK:
            try:
                day = dt.date.fromisoformat(day_e.get_text().strip())
                classes = academics.day_classes(self.db, day, include_cancelled=False)
                count = sum(not o['attendance_status'] and not o['attendance_note'] for o in classes)
                if count:
                    self.win.reversible(f'Holiday · {count} classes cancelled on {day}',
                                        ('attendance_log', 'class_overrides'),
                                        lambda: academics.cancel_day(self.db, day, note_e.get_text().strip() or 'Holiday'))
                else:
                    self.win.feedback('No changes', 'No unmarked classes on this day.')
                break
            except ValueError:
                error.set_text('Choose a valid date.')
        dlg.destroy()
        self.win.refresh_all()


class CoursesPage(Gtk.ScrolledWindow):
    def __init__(self, window):
        super().__init__()
        self.win = window
        self.app = window.app
        self.db = self.app.db
        self.show_archived = False
        self.expanded_topics = set()
        self.expanded_assessments = set()
        self.course_cards = {}
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.box.set_border_width(18)
        self.add(self.box)
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

    def refresh(self):
        for child in self.box.get_children():
            child.destroy()
        reports = academics.course_reports(self.db)
        active = [c for c in reports if not c['archived']]
        past = [c for c in reports if c['archived']]

        top = Gtk.Box(spacing=8)
        top.pack_start(label('Courses', 'fd-title'), True, True, 0)
        if past:
            top.pack_start(
                button('Active courses' if self.show_archived else f'Past courses · {len(past)}', self._toggle_past),
                False,
                False,
                0,
            )
        else:
            self.show_archived = False
        top.pack_end(button('+ New course', self.edit_course, 'suggested-action'), False, False, 0)
        self.box.pack_start(top, False, False, 0)

        if active and not self.show_archived:
            low = [c for c in active if c['attendance']['held'] > 0 and not c['attendance']['met']]
            unmarked = sum(c['attendance']['unmarked'] for c in active)
            behind = sum(c['topic_summary']['behind'] for c in active)
            parts = [f'{len(active)} active course{"s" if len(active) != 1 else ""}']
            if low:
                parts.append('Below attendance target: ' + ', '.join(c['short'] for c in low))
            elif any(c['attendance']['held'] for c in active):
                parts.append('Attendance on target')
            if unmarked:
                parts.append(f'{unmarked} unmarked class{"es" if unmarked != 1 else ""}')
            if behind:
                parts.append(f'{behind} topic{"s" if behind != 1 else ""} behind lecture')
            self.box.pack_start(label(' · '.join(parts), 'fd-summary'), False, False, 0)

        items = past if self.show_archived else active
        prep_tasks = {} if self.show_archived else academics.course_prep_tasks(self.db)
        if not items:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            empty.get_style_context().add_class('fd-card')
            empty.add(label('No courses yet' if not self.show_archived else 'No archived courses', 'fd-section'))
            empty.add(label('Add your first course to plan classes, assessments and study time.'))
            self.box.pack_start(empty, False, False, 0)
        self.course_cards = {}
        for c in items:
            card = self._card(c, prep_task=prep_tasks.get(c['id']))
            self.course_cards[c['id']] = card
            self.box.pack_start(card, False, False, 0)
        self.box.show_all()

    def focus_course(self, course_id):
        self.show_archived = False
        self.expanded_topics.add(course_id)
        self.refresh()
        card = self.course_cards.get(course_id)
        if card is not None:
            def scroll_to():
                alloc = card.get_allocation()
                if alloc.height > 0:
                    self.get_vadjustment().set_value(max(0, alloc.y - 12))
                return False
            GLib.idle_add(scroll_to)

    def _toggle_past(self):
        self.show_archived = not self.show_archived
        self.refresh()

    def _card(self, c, prep_task=None):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.get_style_context().add_class('fd-card')
        top = Gtk.Box(spacing=8)
        buttons = Gtk.Box(spacing=8)
        title_box = Gtk.Box(spacing=8)
        title_box.pack_start(label(c['label'], 'fd-section'), True, True, 0)
        if c.get('slot_code'):
            badge = Gtk.Label(label=f"Slot {c['slot_code']}", valign=Gtk.Align.CENTER)
            badge.get_style_context().add_class('fd-palette-kind')
            title_box.pack_start(badge, False, False, 0)
        top.pack_start(title_box, True, True, 0)
        actions = [('Edit course', lambda: self.edit_course(c))]
        if not c['archived']:
            actions.append(('Add class', lambda: self._add_slot_for(c)))
        if c['resource']:
            actions.append(('Open course resource', lambda: self._open_uri(c['resource'])))
        if len(actions) > 1:
            buttons.pack_end(action_menu('…', actions, description=f"Actions for {c['short']}"), False, False, 0)
        else:
            buttons.pack_end(button('Edit course', actions[0][1]), False, False, 0)
        if not c['archived']:
            if prep_task:
                prep_btn = button('Open prep task', lambda wid=prep_task['id']: self.win.tasks_page.reveal_task(wid), 'fd-mini')
                prep_btn.get_accessible().set_name(f"Open prep task {prep_task['task']} for {c['short']}")
                buttons.pack_end(prep_btn, False, False, 0)
            if not self.app.state:
                nxt = c['topic_summary']['next_topic']
                mins = self.win.selected_minutes if nxt else 10
                mode = 'Closed work' if self.win.selected_profile == 'closed' else 'Research'
                cap = f'Study · {mins} min'
                study_btn = button(cap, lambda x=c, t=nxt: self._start_study(x, t), 'fd-pill-active')
                step = f"Review {nxt['title']}" if nxt else f"Open latest lecture notes for {c['short']}"
                study_btn.set_tooltip_text(f"{c['short']} · {step} · {mode} · {mins} min")
                study_btn.get_accessible().set_name(f"{c['short']} · {step} · {mins} min")
                buttons.pack_end(study_btn, False, False, 0)
        top.add(buttons)
        top.connect('size-allocate', lambda w, a: w.set_orientation(
            Gtk.Orientation.VERTICAL if a.width < 760 else Gtk.Orientation.HORIZONTAL))
        card.pack_start(top, False, False, 0)

        meta = [m for m in (c['instructor'], c['room'], c['term']) if m]
        if c['start_day'] or c['end_day']:
            meta.append(f"{c['start_day'] or '…'} → {c['end_day'] or '…'}")
        if meta:
            card.add(label(' · '.join(meta)))
        if not c['archived'] and c['topic_summary']['next_topic']:
            card.add(label(f"Next topic · {c['topic_summary']['next_topic']['title']}", 'fd-muted'))

        att = c['attendance']
        card.add(label(attendance_line(att), 'fd-goal-line'))
        bar = Gtk.ProgressBar(fraction=min(1.0, (att['percentage'] or 0.0) / 100.0))
        if att['met']:
            bar.get_style_context().add_class('fd-met')
        if att['held']:
            card.add(bar)
            card.add(label(attendance_margin(att)))

        if c['slots']:
            slot_txt = ' · '.join(
                f"{academics.DAY_NAMES[s['weekday']]} {s['start_time']}–{s['end_time']} {s['kind']}"
                + (f" ({s['room']})" if s['room'] else '')
                for s in c['slots']
            )
            card.add(label(slot_txt))

        goal_row = Gtk.Box(spacing=8)
        if c['goal']:
            g = c['goal']
            goal_row.pack_start(
                label(f"Weekly study goal · {goal_ui.duration(g['progress'])} of {goal_ui.duration(g['required'])} · {goal_ui.remaining(g)}", 'fd-goal-line'),
                True,
                True,
                0,
            )
            goal_row.pack_end(button('Log work', lambda gl=g: self.win._work_dialog(goal=gl), 'fd-mini'), False, False, 0)
        else:
            goal_row.pack_start(label('No weekly study goal linked yet'), True, True, 0)
            goal_row.pack_end(
                button('+ Add 3h/wk study goal', lambda cid=c['id']: self._attach_goal(cid), 'fd-mini'),
                False,
                False,
                0,
            )
        if not c['archived']:
            counts = f"Tasks · {c['open_tasks']} open · {c['done_tasks']} done"
            goal_row.pack_end(button(counts, lambda: self.win.tasks_page.show_course(c['id']), 'fd-mini'),
                              False, False, 0)
        card.add(goal_row)

        ts = c['topic_summary']
        t_lbl = f"Syllabus · Covered {ts['covered']}/{ts['total']} · Reviewed {ts['reviewed']}/{ts['total']}"
        if ts['behind']:
            t_lbl += f" · {ts['behind']} behind lecture"
        topics_exp = Gtk.Expander(label=t_lbl)
        topics_exp.connect('notify::expanded', self._on_topics_expand, c)
        card.add(topics_exp)
        if c['id'] in self.expanded_topics:
            topics_exp.set_expanded(True)

        a_lbl = f"Exams & assessments · {len(c['assessments'])}"
        assess_exp = Gtk.Expander(label=a_lbl)
        assess_exp.connect('notify::expanded', self._on_assess_expand, c)
        card.add(assess_exp)
        if c['id'] in self.expanded_assessments:
            assess_exp.set_expanded(True)
        return card

    def _add_slot_for(self, course):
        self.win.notebook.set_current_page(6)
        self.win.timetable_page.edit_slot(course_id=course['id'])

    def _attach_goal(self, cid):
        academics.ensure_course_goal(self.db, cid)
        self.win.refresh_all()

    def _start_study(self, course, topic=None, minutes=None):
        task = f"{course['short']} · {topic['title']}" if topic else f"{course['short']} · Study"
        action = f"Review {topic['title']}" if topic else f"Open latest lecture notes for {course['short']}"
        self.win.start_course_work(
            task,
            course=course,
            action=action,
            resource=(topic['resource'] if topic else '') or course['resource'],
            kind='study',
            minutes=minutes if topic else 10,
        )

    def _open_uri(self, raw):
        try:
            Gio.AppInfo.launch_default_for_uri(worklog.resource_uri(raw), None)
        except Exception as exc:
            self.win.feedback('Could not open resource', str(exc))

    def _on_topics_expand(self, expander, _spec, course):
        cid = course['id']
        if not expander.get_expanded():
            self.expanded_topics.discard(cid)
            if expander.get_child():
                expander.get_child().destroy()
            return
        self.expanded_topics.add(cid)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_row = Gtk.Box(spacing=6)
        entry = Gtk.Entry(placeholder_text='Add syllabus module or lecture topic…')
        def add_one(*_):
            txt = entry.get_text().strip()
            if not txt:
                return
            academics.add_topic(self.db, cid, txt)
            self.win.refresh_all()
        entry.connect('activate', add_one)
        add_row.pack_start(entry, True, True, 0)
        add_row.pack_start(button('+ Topic', add_one, 'fd-mini'), False, False, 0)
        add_row.pack_end(button('Paste syllabus…', lambda: self._bulk_topics_dialog(cid), 'fd-mini'), False, False, 0)
        box.add(add_row)
        for t in course['topics']:
            row = Gtk.Box(spacing=6)
            row.get_style_context().add_class('fd-row')
            st = academics.TOPIC_LABELS[t['status']]
            st_btn = button(st, lambda tid=t['id']: self._cycle_topic(tid), 'fd-mini')
            if t['status'] in ('reviewed', 'mastered'):
                st_btn.get_style_context().add_class('fd-pill-active')
            row.pack_start(st_btn, False, False, 0)
            row.pack_start(label(t['title'], 'fd-goal-line' if t['status'] == 'in_class' else 'fd-muted'), True, True, 0)
            if not self.app.state and not course['archived']:
                mode = 'Closed work' if self.win.selected_profile == 'closed' else 'Research'
                topic_btn = button('Start 10m', lambda c=course, top=t: self._start_study(c, top, minutes=10), 'fd-mini')
                topic_btn.set_tooltip_text(f"{course['short']} · {t['title']} · Review {t['title']} · {mode} · 10 min")
                row.pack_end(topic_btn, False, False, 0)
            row.pack_end(button('×', lambda tid=t['id']: self._delete_topic(tid), 'fd-mini'), False, False, 0)
            box.add(row)
        expander.add(box)
        box.show_all()

    def _cycle_topic(self, tid):
        academics.cycle_topic_status(self.db, tid)
        self.win.refresh_all()

    def _delete_topic(self, tid):
        self.win.reversible('Topic removed', ('course_topics',), lambda: academics.delete_topic(self.db, tid))
        self.win.refresh_all()

    def _bulk_topics_dialog(self, cid):
        dlg = Gtk.Dialog(title='Paste syllabus topics', transient_for=self.win, modal=True)
        dlg.set_default_size(460, 320)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Add topics', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        area = dlg.get_content_area()
        area.set_border_width(16)
        area.set_spacing(8)
        area.add(label('Paste one topic or module per line.'))
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(180)
        tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll.add(tv)
        area.pack_start(scroll, True, True, 0)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            buf = tv.get_buffer()
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            if text.strip():
                academics.add_topics_bulk(self.db, cid, text)
        dlg.destroy()
        self.win.refresh_all()

    def _on_assess_expand(self, expander, _spec, course):
        cid = course['id']
        if not expander.get_expanded():
            self.expanded_assessments.discard(cid)
            if expander.get_child():
                expander.get_child().destroy()
            return
        self.expanded_assessments.add(cid)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top = Gtk.Box(spacing=6)
        top.pack_end(button('+ Add exam / assessment', lambda: self._edit_assessment(cid), 'fd-mini'), False, False, 0)
        box.add(top)
        for a in course['assessments']:
            row = Gtk.Box(spacing=6)
            row.get_style_context().add_class('fd-row')
            parts = [a['title'], a['kind']]
            if a['due_day']:
                parts.append(a['due_day'] + (f" {a['due_time']}" if a['due_time'] else ''))
            if a['weight'] is not None:
                parts.append(f"{a['weight']:g}%")
            if a['score'] is not None:
                parts.append(f"Score {a['score']:g}" + (f"/{a['max_score']:g}" if a['max_score'] else ''))
            row.pack_start(label(' · '.join(parts), 'fd-goal-line'), True, True, 0)
            prep_lbl = 'Open prep' if a['work_id'] else 'Create prep task'
            row.pack_end(button(prep_lbl, lambda aid=a['id']: self._prep_assessment(aid), 'fd-mini'), False, False, 0)
            row.pack_end(button('Edit', lambda item=a: self._edit_assessment(cid, item), 'fd-mini'), False, False, 0)
            box.add(row)
        expander.add(box)
        box.show_all()

    def _prep_assessment(self, aid):
        wid = academics.create_prep_task(self.db, aid, profile=self.win.selected_profile)
        self.win.refresh_all()
        self.win.edit_work(wid)

    def _edit_assessment(self, cid=None, item=None):
        if cid is None and not academics.all_courses(self.db, include_archived=False):
            self.win.feedback('Add a course first', 'An assessment needs a course.')
            self.edit_course()
            if not academics.all_courses(self.db, include_archived=False):
                return
        item = item or {}
        aid = item.get('id')
        dlg = Gtk.Dialog(title='Edit assessment' if aid else 'Add exam / assessment', transient_for=self.win, modal=True)
        dlg.set_default_size(460, -1)
        if aid:
            dlg.add_button('Delete', 1)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        grid = Gtk.Grid(column_spacing=12, row_spacing=10, margin=18)
        wrap_dialog_content(dlg, grid)

        def field(row, title, widget):
            grid.attach(label(title), 0, row, 1, 1)
            widget.set_hexpand(True)
            grid.attach(widget, 1, row, 1, 1)
            return widget

        title_e = field(0, 'Title', Gtk.Entry(text=item.get('title', ''), placeholder_text='Midsem, Quiz 1…'))
        kind_c = Gtk.ComboBoxText()
        for k in academics.ASSESSMENT_KINDS:
            kind_c.append(k, k)
        kind_c.set_active_id(item.get('kind', 'Exam'))
        field(1, 'Type', kind_c)
        when_row = Gtk.Box(spacing=6)
        day_e = DatePicker(item.get('due_day', ''), optional=True)
        time_e = TimePicker(item.get('due_time', ''), optional=True)
        when_row.pack_start(day_e, True, True, 0)
        when_row.pack_start(time_e, True, True, 0)
        field(2, 'Date & time', when_row)
        wt_e = field(3, 'Weight %', Gtk.Entry(text='' if item.get('weight') is None else f"{item['weight']:g}", placeholder_text='Optional'))
        score_row = Gtk.Box(spacing=6)
        sc_e = Gtk.Entry(text='' if item.get('score') is None else f"{item['score']:g}", placeholder_text='Score')
        mx_e = Gtk.Entry(text='' if item.get('max_score') is None else f"{item['max_score']:g}", placeholder_text='Max')
        score_row.pack_start(sc_e, True, True, 0)
        score_row.pack_start(Gtk.Label(label='/'), False, False, 0)
        score_row.pack_start(mx_e, True, True, 0)
        field(4, 'Marks (opt.)', score_row)
        notes_e = field(5, 'Notes', Gtk.Entry(text=item.get('notes', ''), placeholder_text='Syllabus, room, or remarks…'))
        if cid is None:
            course = field(6, 'Course', Gtk.ComboBoxText())
            course_choices(course, self.db, include_none=False)
        error = label('')
        grid.attach(error, 0, 7, 2, 1)
        dlg.show_all()

        def opt_float(txt):
            s = txt.strip()
            return None if not s else float(s)

        while True:
            resp = dlg.run()
            if aid and resp in (1, Gtk.ResponseType.OK):
                rows = worklog.rows(self.db, 'SELECT * FROM assessments WHERE id=?', (aid,))
                if not rows or any(item.get(k) != v for k, v in rows[0].items()):
                    self.win.feedback('Assessment changed', 'Reopen it to edit the latest version.')
                    break
            if resp == 1 and aid:
                self.win.reversible('Assessment removed', ('assessments',),
                                    lambda: academics.delete_assessment(self.db, aid))
                break
            if resp != Gtk.ResponseType.OK:
                dlg.destroy()
                return
            try:
                academics.save_assessment(
                    self.db,
                    cid if cid is not None else selected_course_id(course),
                    title_e.get_text(),
                    kind=kind_c.get_active_id(),
                    due_day=day_e.get_text(),
                    due_time=time_e.get_text(),
                    weight=opt_float(wt_e.get_text()),
                    max_score=opt_float(mx_e.get_text()),
                    score=opt_float(sc_e.get_text()),
                    notes=notes_e.get_text(),
                    aid=aid,
                )
                break
            except ValueError as exc:
                error.set_text(str(exc))
        dlg.destroy()
        self.win.refresh_all()

    def edit_course(self, item=None):
        item = item or {}
        cid = item.get('id')
        dlg = Gtk.Dialog(title='Edit course' if cid else 'New course', transient_for=self.win, modal=True)
        dlg.set_default_size(540, -1)
        if cid:
            dlg.add_button('Restore' if item['archived'] else 'Archive', 1)
            dlg.add_button('Delete', 2)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save course', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        grid = Gtk.Grid(column_spacing=12, row_spacing=10, margin=18)
        wrap_dialog_content(dlg, grid)

        def field(row, title, widget):
            lbl = label(title)
            lbl.set_line_wrap(False)
            grid.attach(lbl, 0, row, 1, 1)
            widget.set_hexpand(True)
            grid.attach(widget, 1, row, 1, 1)
            return widget

        code_e = field(0, 'Course code', Gtk.Entry(text=item.get('code', ''), placeholder_text='e.g. CS 747 (optional)', max_length=24))
        name_e = field(1, 'Course name', Gtk.Entry(text=item.get('name', ''), placeholder_text='Reinforcement Learning', max_length=80))
        meta_row = Gtk.Box(spacing=6)
        inst_e = Gtk.Entry(text=item.get('instructor', ''), placeholder_text='Instructor')
        room_e = Gtk.Entry(text=item.get('room', ''), placeholder_text='Default room')
        term_e = Gtk.Entry(text=item.get('term', ''), placeholder_text='Term')
        for w in (inst_e, room_e, term_e):
            w.set_width_chars(10)
            meta_row.pack_start(w, True, True, 0)
        field(2, 'Details (opt.)', meta_row)

        slot_combo = Gtk.ComboBoxText()
        slot_combo.append('', 'Custom / None')
        for code, info in academics.IITB_SLOTS.items():
            summary = academics.slot_summary(code).replace(' · ', ' ')
            slot_combo.append(code, f"{info['label']} · {summary}")
        prev_slot = item.get('slot_code', '') or ''
        if not slot_combo.set_active_id(prev_slot):
            slot_combo.set_active_id('')
        field(3, 'IITB Slot', slot_combo)

        slot_preview = label('')
        slot_preview.set_no_show_all(True)
        grid.attach(slot_preview, 1, 4, 1, 1)

        def update_slot_preview(*_args):
            code = slot_combo.get_active_id() or ''
            summary = academics.slot_summary(code)
            if not summary:
                slot_preview.set_text('')
                slot_preview.set_visible(False)
                return
            clashes = academics.slot_clashes(self.db, code, exclude_course_id=cid)
            if clashes:
                slot_preview.get_style_context().add_class('fd-badge-warn')
                warn = f"Clashes with: {', '.join(clashes)}"
                slot_preview.set_markup(
                    f"{GLib.markup_escape_text(summary)}\n"
                    f"<span weight=\"600\">{GLib.markup_escape_text(warn)}</span>"
                )
            else:
                slot_preview.get_style_context().remove_class('fd-badge-warn')
                slot_preview.set_text(summary)
            slot_preview.set_visible(True)

        slot_combo.connect('changed', update_slot_preview)

        target_spin = Gtk.SpinButton.new_with_range(1, 100, 1)
        target_spin.set_value(item.get('target_attendance', 75))
        field(5, 'Attendance goal %', target_spin)

        dates_row = Gtk.Box(spacing=6)
        start_e = DatePicker(item.get('start_day', ''), optional=True, name='Start date')
        end_e = DatePicker(item.get('end_day', ''), optional=True, name='End date')
        dates_row.pack_start(start_e, True, True, 0)
        dates_row.pack_start(end_e, True, True, 0)
        field(6, 'Term dates (opt.)', dates_row)

        goal_combo = Gtk.ComboBoxText()
        goal_ui.choices(goal_combo, self.db, item.get('goal_id'))
        goal_combo.set_visible(True)
        field(7, 'Study goal', goal_combo)

        res_e = field(8, 'Folder or link', Gtk.Entry(text=item.get('resource', ''), placeholder_text='Absolute path or https://…'))
        create_goal_chk = None
        if not cid:
            create_goal_chk = Gtk.CheckButton(label='Also create a 3h/week self-study goal if none selected')
            grid.attach(create_goal_chk, 1, 9, 1, 1)
        error = label('')
        grid.attach(error, 0, 10, 2, 1)
        dlg.show_all()
        update_slot_preview()

        while True:
            resp = dlg.run()
            if cid and resp in (1, 2, Gtk.ResponseType.OK):
                latest = academics.get_course(self.db, cid)
                if not latest or any(item.get(k) != v for k, v in latest.items()):
                    self.win.feedback('Course changed', 'Reopen it to edit the latest version.')
                    break
            if resp == 1 and cid:
                academics.archive_course(self.db, cid, not item['archived'])
                self.show_archived = False
                break
            if resp == 2 and cid:
                confirm = Gtk.MessageDialog(transient_for=dlg, modal=True, message_type=Gtk.MessageType.WARNING,
                                            text=f"Delete {item['name']}?")
                counts = [self.db.execute(f'SELECT count(*) FROM {table} WHERE course_id=?', (cid,)).fetchone()[0]
                          for table in ('attendance_log', 'course_topics', 'assessments', 'class_slots')]
                confirm.format_secondary_text(
                    f'Remove {counts[0]} attendance records, {counts[1]} topics, {counts[2]} assessments '
                    f'and {counts[3]} slots. Tasks will be unlinked. Archive to keep course data.')
                confirm.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Delete course', Gtk.ResponseType.OK)
                confirm.set_default_response(Gtk.ResponseType.CANCEL)
                confirmed = confirm.run() == Gtk.ResponseType.OK
                confirm.destroy()
                if not confirmed:
                    continue
                if academics.get_course(self.db, cid) != latest:
                    self.win.feedback('Course changed', 'Review the course before deleting it.')
                    break
                self.win.reversible('Course removed', ('courses', 'class_slots', 'class_overrides', 'attendance_log',
                                                       'course_topics', 'assessments', 'work_items'),
                                    lambda: academics.delete_course(self.db, cid))
                break
            if resp != Gtk.ResponseType.OK:
                dlg.destroy()
                return
            try:
                saved_id = academics.save_course(
                    self.db,
                    name_e.get_text(),
                    code=code_e.get_text(),
                    term=term_e.get_text(),
                    instructor=inst_e.get_text(),
                    room=room_e.get_text(),
                    target_attendance=target_spin.get_value_as_int(),
                    start_day=start_e.get_text(),
                    end_day=end_e.get_text(),
                    goal_id=goal_ui.goal_id(goal_combo),
                    resource=res_e.get_text(),
                    cid=cid,
                )
                selected_slot = slot_combo.get_active_id() or ''
                new_room = room_e.get_text().strip()
                if selected_slot != prev_slot or (not cid and selected_slot):
                    academics.apply_iitb_slot(
                        self.db,
                        saved_id,
                        selected_slot,
                        room=new_room,
                    )
                elif cid and selected_slot and new_room != (item.get('room') or '').strip():
                    with self.db:
                        self.db.execute(
                            'UPDATE class_slots SET room=? WHERE course_id=? AND slot_code=?',
                            (new_room, saved_id, selected_slot),
                        )
                if create_goal_chk and create_goal_chk.get_active() and not goal_ui.goal_id(goal_combo):
                    academics.ensure_course_goal(self.db, saved_id)
                if not cid:
                    self.show_archived = False
                break
            except ValueError as exc:
                error.set_text(str(exc))
        dlg.destroy()
        self.win.refresh_all()


VIEW_LABELS = {
    'today': 'Today',
    'open': 'Open',
    'done': 'Done',
    'all': 'All',
    'archived': 'Archived',
    'trash': 'Trash',
}


def _task_title_line(item, fallback=''):
    course_tag = item.get('course_code') or item.get('course_name') or ''
    kind_code = item.get('kind') or ''
    kind_tag = KIND_LABELS.get(kind_code, '') if kind_code else ''
    title = item.get('task') or fallback
    return ' · '.join(part for part in (course_tag, kind_tag, title) if part)


def _booking_date_label(when, today):
    diff = (when.date() - today).days
    if diff == 0:
        return f'Today {when:%H:%M}'
    if diff == 1:
        return f'Tomorrow {when:%H:%M}'
    if diff == -1:
        return f'Yesterday {when:%H:%M}'
    return f'{when:%a %d %b, %H:%M}'


class TasksPage(Gtk.ScrolledWindow):
    def __init__(self, window):
        super().__init__()
        self.win = window
        self.app = window.app
        self.db = self.app.db
        self.filter_course = None
        self.filter_status = 'today'
        self._page_limit = 40
        self._earlier_expanded = False
        self._not_started_expanded = False
        self._previous_view = None
        self._rendered_tasks = None
        self._rendered_mode = None
        self._task_cards = {}
        self._task_rows = {}
        self._today_cards = {}
        self._next_change_at = None
        self._today_rows = {}
        self._courses_key = None
        self._syncing_courses = False
        self._syncing_filters = False
        self._filters = None

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        content.set_border_width(18)

        # Persistent header and view bar so focus, menus and scroll survive refreshes.
        header = Gtk.Box(spacing=8)
        header.pack_start(label('Tasks', 'fd-title'), True, True, 0)
        self.new_task_btn = button('+ New task', lambda: self._task_dialog(), 'suggested-action')
        self.new_task_btn.set_tooltip_text('New task · Ctrl+N')
        header.pack_end(self.new_task_btn, False, False, 0)
        content.add(header)

        views_bar = Gtk.Box(spacing=6)
        self.view_buttons = {}
        for key in ('today', 'open', 'done', 'all'):
            btn = button(VIEW_LABELS[key], lambda s=key: self._set_status(s), 'fd-pill')
            views_bar.pack_start(btn, False, False, 0)
            self.view_buttons[key] = btn

        self.more_views_btn = Gtk.MenuButton(label='More views ▾')
        self.more_views_btn.get_accessible().set_name('More task views')
        self.more_views_btn.get_style_context().add_class('fd-pill')
        more_pop = Gtk.Popover()
        more_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=6)
        more_pop.add(more_box)

        def pick_more(status):
            self.more_views_btn.set_active(False)
            self._set_status(status)

        for key in ('archived', 'trash'):
            item_btn = button(VIEW_LABELS[key], lambda s=key: pick_more(s))
            item_btn.get_child().set_xalign(0)
            more_box.add(item_btn)
        more_box.show_all()
        self.more_views_btn.set_popover(more_pop)
        views_bar.pack_start(self.more_views_btn, False, False, 0)
        content.add(views_bar)

        self.back_bar = Gtk.Box(spacing=8)
        self.back_bar.get_style_context().add_class('fd-today-banner')
        self.back_bar.set_no_show_all(True)
        self.back_btn = button('← Back', self._restore_previous_view, 'fd-mini')
        self.back_label = label('', 'fd-muted')
        self.back_bar.pack_start(self.back_btn, False, False, 0)
        self.back_bar.pack_start(self.back_label, True, True, 0)
        content.add(self.back_bar)

        filter_bar = Gtk.Box(spacing=8)
        self.search = Gtk.SearchEntry(placeholder_text='Search tasks, courses or next steps…')
        self.search.connect('search-changed', self._on_search_changed)
        filter_bar.pack_start(self.search, True, True, 0)
        self.course_filter = Gtk.ComboBoxText()
        self.course_filter.get_accessible().set_name('Filter tasks by course')
        self.course_filter.connect('changed', self._on_course_changed)
        self.course_filter.set_no_show_all(True)
        filter_bar.pack_end(self.course_filter, False, False, 0)
        content.add(filter_bar)

        self.hidden_current_bar = Gtk.Box(spacing=8)
        self.hidden_current_bar.get_style_context().add_class('fd-focus-alert')
        self.hidden_current_bar.set_no_show_all(True)
        self.hidden_current_label = label('', 'fd-goal-line')
        self.hidden_current_bar.pack_start(self.hidden_current_label, True, True, 0)
        clear_hidden_btn = button('Clear filters', self._clear_filters, 'fd-mini')
        self.hidden_current_bar.pack_end(clear_hidden_btn, False, False, 0)
        content.add(self.hidden_current_bar)

        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.add(self.box)

        self.not_started_expander = Gtk.Expander(label='Not started · 0')
        self.not_started_expander.set_expanded(False)
        self.not_started_expander.set_no_show_all(True)
        self.not_started_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.not_started_expander.add(self.not_started_box)
        self.not_started_expander.connect('notify::expanded', self._on_not_started_toggled)
        content.add(self.not_started_expander)

        self.earlier_expander = Gtk.Expander(label='Earlier today · 0')
        self.earlier_expander.set_expanded(False)
        self.earlier_expander.set_no_show_all(True)
        self.earlier_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.earlier_expander.add(self.earlier_box)
        self.earlier_expander.connect('notify::expanded', self._on_earlier_toggled)
        content.add(self.earlier_expander)

        self.today_footer = Gtk.Box(spacing=8)
        self.today_footer.set_no_show_all(True)
        self.overdue_btn = button('', self._open_overdue, 'fd-warn')
        self.overdue_btn.set_no_show_all(True)
        self.browse_open_btn = button('Browse open tasks', lambda: self._set_status('open', save_previous=False), 'fd-pill')
        self.today_footer.pack_start(self.overdue_btn, False, False, 0)
        self.today_footer.pack_end(self.browse_open_btn, False, False, 0)
        content.add(self.today_footer)

        self.load_more = button('', self._more_tasks, 'fd-pill')
        self.load_more.set_no_show_all(True)
        content.add(self.load_more)
        self.add(content)
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

    def reset_view(self):
        self._rendered_tasks = None
        self._rendered_mode = None
        self._task_cards = {}
        self._task_rows = {}
        self._today_cards = {}
        self._today_rows = {}
        self._previous_view = None
        self._earlier_expanded = False
        self._not_started_expanded = False
        self.not_started_expander.set_expanded(False)
        self.not_started_expander.hide()
        self.hidden_current_bar.hide()
        self.earlier_expander.set_expanded(False)

    def _on_search_changed(self, *_):
        if not self._syncing_filters:
            self.refresh()

    def _on_course_changed(self, combo):
        if not self._syncing_courses and not self._syncing_filters:
            self._set_course(selected_course_id(combo))

    def _on_earlier_toggled(self, widget, *_):
        expanded = widget.get_expanded()
        if expanded != self._earlier_expanded:
            self._earlier_expanded = expanded
            self.refresh()

    def _on_not_started_toggled(self, widget, *_):
        expanded = widget.get_expanded()
        if expanded != self._not_started_expanded:
            self._not_started_expanded = expanded
            self.refresh()

    def _open_overdue(self):
        self._previous_view = (self.filter_status, self.filter_course, self.search.get_text())
        self.filter_status = 'open'
        self.refresh()
        self.get_vadjustment().set_value(0)

    def _restore_previous_view(self):
        prev = self._previous_view
        if not prev:
            return
        self._previous_view = None
        status, course_id, query = prev
        self._syncing_filters = True
        try:
            self.filter_status = status
            self.filter_course = course_id
            self.search.set_text(query)
        finally:
            self._syncing_filters = False
        self.refresh()
        self.get_vadjustment().set_value(0)

    def _sync_view_controls(self, courses):
        for key, btn in self.view_buttons.items():
            ctx = btn.get_style_context()
            if self.filter_status == key:
                ctx.add_class('fd-pill-active')
            else:
                ctx.remove_class('fd-pill-active')
        more_ctx = self.more_views_btn.get_style_context()
        if self.filter_status in ('archived', 'trash'):
            self.more_views_btn.set_label(f'More views · {VIEW_LABELS[self.filter_status]} ▾')
            more_ctx.add_class('fd-pill-active')
        else:
            self.more_views_btn.set_label('More views ▾')
            more_ctx.remove_class('fd-pill-active')

        if self._previous_view is not None:
            prev_status, _prev_course, prev_query = self._previous_view
            self.back_btn.set_label(f'← Back to {VIEW_LABELS.get(prev_status, "previous")}')
            note = f'Previous search: “{prev_query.strip()}”' if prev_query.strip() else ''
            self.back_label.set_text(note)
            self.back_btn.show()
            self.back_label.set_visible(bool(note))
            self.back_bar.show()
        else:
            self.back_bar.hide()

        courses_key = tuple((c['id'], academics.course_label(c)) for c in courses)
        if courses_key != self._courses_key:
            self._courses_key = courses_key
            self._syncing_courses = True
            try:
                self.course_filter.remove_all()
                self.course_filter.append('0', 'All courses')
                for course in courses:
                    caption = academics.course_label(course)
                    self.course_filter.append(
                        str(course['id']),
                        caption if len(caption) <= 30 else caption[:29] + '…',
                    )
            finally:
                self._syncing_courses = False
        self.course_filter.set_visible(bool(courses))
        if courses:
            self._syncing_courses = True
            try:
                target_id = str(self.filter_course or 0)
                if self.course_filter.get_active_id() != target_id:
                    self.course_filter.set_active_id(target_id)
            finally:
                self._syncing_courses = False

    def _clear_filters(self):
        self._syncing_filters = True
        try:
            self.filter_course = None
            self.search.set_text('')
        finally:
            self._syncing_filters = False
        self.refresh()

    def _more_tasks(self):
        if self.filter_status == 'today':
            old = set(self._today_rows)
            self._page_limit += 40
            self.refresh()
            for key, (_, row) in self._today_rows.items():
                if key not in old:
                    row.child_focus(Gtk.DirectionType.TAB_FORWARD)
                    break
            return
        old = set(self._task_rows)
        self._page_limit += 40
        self.refresh()
        for wid, (_, row) in self._task_rows.items():
            if wid not in old:
                row.child_focus(Gtk.DirectionType.TAB_FORWARD)
                break

    def _clear_box(self):
        self._task_cards = {}
        self._task_rows = {}
        self._today_cards = {}
        self._today_rows = {}
        for child in self.box.get_children():
            child.destroy()
        for child in self.not_started_box.get_children():
            child.destroy()
        for child in self.earlier_box.get_children():
            child.destroy()

    def refresh(self):
        courses = academics.all_courses(self.db, include_archived=False)
        if self.filter_course not in {course['id'] for course in courses}:
            self.filter_course = None
        query = self.search.get_text().strip()
        self._sync_view_controls(courses)

        filters = (query.casefold(), self.filter_status, self.filter_course)
        if filters != self._filters:
            self._page_limit = 40
            self._filters = filters
            self.get_vadjustment().set_value(0)

        if self.filter_status == 'today':
            self._refresh_today(courses, query)
            return

        if self._rendered_mode == 'today':
            self._clear_box()
        self._rendered_mode = 'list'
        self.new_task_btn.show()
        self.hidden_current_bar.hide()
        self.not_started_expander.hide()
        self.earlier_expander.hide()
        self.today_footer.hide()

        items = academics.list_tasks(
            self.db, course_id=self.filter_course, include_done=True,
            archived=self.filter_status == 'archived', trash=self.filter_status == 'trash',
        )
        query_cf = query.casefold()
        if query_cf:
            id_query = agenda._parse_task_id_query(query_cf)
            fields = ('task', 'course_code', 'course_name', 'action', 'waiting_on')
            items = [
                i for i in items
                if (id_query is not None and i['id'] == id_query)
                or query_cf in ' '.join(i.get(k) or '' for k in fields).casefold()
            ]
        if self.filter_status == 'open':
            items = [i for i in items if i['outcome'] != 'Done']
        elif self.filter_status == 'done':
            items = [i for i in items if i['outcome'] == 'Done']

        remaining = len(items) - self._page_limit
        self.load_more.set_visible(remaining > 0)
        if remaining > 0:
            self.load_more.set_label(f'Show {min(40, remaining)} more · {remaining} remaining')
            items = items[:self._page_limit]
        now = int(time.time())
        today = dt.date.fromtimestamp(now)
        soon = now + 48 * 3600
        counts = {wid: (done, total) for wid, done, total in self.db.execute(
            'SELECT work_id,sum(done),count(*) FROM subtasks WHERE work_id IS NOT NULL GROUP BY work_id')}
        for item in items:
            item['step_counts'] = counts.get(item['id'], (0, 0))
        deadlines = {i['id']: (due_text(i['effective_due'], now), i['effective_due'] <= soon)
                     for i in items if i['effective_due']}
        controls = (self.filter_status, self.filter_course, courses)
        mode = (today, self.win.selected_minutes, self.win.selected_profile, bool(self.app.state),
                self.app.state.get('phase'), self.app.state.get('work_id'))
        self._next_change_at = None
        now_dt = dt.datetime.fromtimestamp(now)
        views = {}
        for item in items:
            if item.get('reminder_due') and item['decision'] in worklog.PENDING_DECISIONS:
                day = dt.date.fromtimestamp(item['reminder_due'])
                if day not in views:
                    view = agenda.day_view(self.db, day, self.app.cfg, now_dt, self.app.state)
                    views[day] = {agenda.event_key(r['event']): dict(r, day=day)
                                  for r in view['rows'] if r['kind'] == 'focus'}
                    if day == today:
                        self._next_change_at = agenda.snapshot_from_view(view, now_dt)['next_change_at']
                booked = views[day].get(item['appointment'])
                if booked:
                    item['booking_row'] = booked
                    item['starting'] = starting(self.app, booked['event'])
        snapshot = ('list', controls, query_cf, mode, items, deadlines)
        if snapshot == self._rendered_tasks:
            return
        focus = self.win.get_focus()
        focused = getattr(focus, '_task_control', None)
        prior_order = list(self._task_rows)
        replacement = None
        if not items or not self._task_cards or not self._rendered_tasks or self._rendered_tasks[0] != 'list' or self._rendered_tasks[1] != controls:
            self._clear_box()

        self._rendered_tasks = snapshot
        if not items:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            empty.get_style_context().add_class('fd-card')
            if focused:
                self.search.grab_focus()
            if query_cf or self.filter_course is not None:
                empty.add(label('No matching tasks', 'fd-section'))
                empty.add(button('Clear filters', self._clear_filters, 'fd-pill-active'))
            elif self.filter_status == 'trash':
                empty.add(label('Trash is empty', 'fd-section'))
            elif self.filter_status == 'archived':
                empty.add(label('No archived tasks', 'fd-section'))
            elif self.filter_status == 'done':
                empty.add(label('No completed tasks yet', 'fd-section'))
                empty.add(label('Mark a result Done in Tasks or during a break.'))
            else:
                empty.add(label('No open tasks' if self.filter_status == 'open' else 'No tasks yet', 'fd-section'))
                empty.add(label('Press Ctrl+N and name one thing to finish. A title is enough.'))
            self.box.pack_start(empty, False, False, 0)
            self.box.show_all()
            return

        groups = [
            ('Overdue & due within 48h', [i for i in items if i['outcome'] != 'Done' and i['effective_due'] and i['effective_due'] <= soon]),
            ('Upcoming', [i for i in items if i['outcome'] != 'Done' and i['effective_due'] and i['effective_due'] > soon]),
            ('Backlog', [i for i in items if i['outcome'] != 'Done' and not i['effective_due']]),
            ('Completed', [i for i in items if i['outcome'] == 'Done']),
        ]
        previous, self._task_rows = self._task_rows, {}
        for heading, group in groups:
            if not group:
                if heading in self._task_cards:
                    self._task_cards.pop(heading)[0].destroy()
                continue
            if heading not in self._task_cards:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                card.get_style_context().add_class('fd-card')
                caption = label('', 'fd-section')
                card.add(caption)
                self.box.pack_start(card, False, False, 0)
                self._task_cards[heading] = (card, caption)
            card, caption = self._task_cards[heading]
            self.box.reorder_child(card, -1)
            caption.set_text(f'{heading} · {len(group)}')
            for item in group:
                wid = item['id']
                rem_due = item.get('reminder_due')
                rem_future = bool(rem_due and rem_due > now) if item.get('decision') in worklog.PENDING_DECISIONS else None
                signature = (heading, today, mode, item, deadlines.get(wid), rem_future)
                if wid in previous and previous[wid][0] == signature:
                    self._task_rows[wid] = previous.pop(wid)
                    continue
                row = self._task_row(item, now)
                for control in row.get_children():
                    if isinstance(control, Gtk.Button):
                        control._task_control = (wid, control.get_label())
                        if control._task_control == focused:
                            replacement = control
                card.pack_start(row, False, False, 0)
                self._task_rows[wid] = (signature, row)
        for _, row in previous.values():
            row.destroy()
        for heading, group in groups:
            if not group:
                continue
            card = self._task_cards[heading][0]
            actual = card.get_children()
            for index, item in enumerate(group, 1):
                row = self._task_rows[item['id']][1]
                if actual[index] != row:
                    card.reorder_child(row, index)
                    actual.insert(index, actual.pop(actual.index(row)))
        self.box.show_all()
        if replacement:
            replacement.grab_focus()
        elif focused and focused[0] in prior_order and self.win.get_focus() != focus:
            self._focus_successor(self._task_rows, prior_order.index(focused[0]))

    def _focus_successor(self, rows, index):
        visible = [widget for _, widget in rows.values() if widget.get_mapped()]
        if not visible:
            heading = next(iter(self.box.get_children()), self.search)
            heading.set_can_focus(True)
            heading.grab_focus()
            if heading != self.search:
                heading.connect('focus-out-event', lambda w, *_: w.set_can_focus(False))
            return
        target = visible[min(index, len(visible) - 1)]
        target.set_can_focus(True)
        target.grab_focus()
        target.connect('focus-out-event', lambda w, *_: w.set_can_focus(False))

    def _refresh_today(self, courses, query):
        if self._rendered_mode != 'today':
            self._clear_box()
        self._rendered_mode = 'today'
        now = dt.datetime.fromtimestamp(time.time())
        day = now.date()
        cfg = getattr(self.app, 'cfg', None) or {'schedule': [], 'minutes': 25, 'profile': 'research', 'task': ''}
        data = agenda.today_tasks_view(
            self.db, day, cfg, now, self.app.state,
            query=query, course_id=self.filter_course,
        )
        mode = (
            day,
            self.win.selected_minutes,
            self.win.selected_profile,
            bool(self.app.state),
            self.app.state.get('phase'),
            self.app.state.get('work_id'),
        )
        counts = data['counts']
        self._next_change_at = data['next_change_at']
        hidden_cur = data.get('hidden_current_count', 0)
        if hidden_cur > 0:
            noun = 'current booking' if hidden_cur == 1 else 'current bookings'
            self.hidden_current_label.set_text(f'{hidden_cur} {noun} hidden')
            self.hidden_current_bar.show()
            for control in self.hidden_current_bar.get_children():
                control.show_all()
        else:
            self.hidden_current_bar.hide()

        snapshot = ('today', self.filter_course, query.casefold(), mode, self._page_limit,
                    self._not_started_expanded, self._earlier_expanded, data)
        if snapshot == self._rendered_tasks:
            return
        focus = self.win.get_focus()
        focused = getattr(focus, '_task_control', None)
        prior_order = list(self._today_rows)
        replacement = None

        # Active and reserved_now rows are always pinned outside the 40-row page budget.
        budget = self._page_limit
        pinned_specs = [
            ('active', 'Active now', data['active']),
            ('reserved_now', 'Reserved now', data.get('reserved_now') or []),
        ]
        paged_specs = [
            ('attention', 'Needs attention', data['attention']),
            ('scheduled', 'Scheduled today', data['scheduled']),
            ('due_today', 'Due today · no time booked', data['due_today']),
        ]
        paged_sections = []
        shown_paged = 0
        for key, heading, full_rows in pinned_specs:
            paged_sections.append((key, heading, full_rows, len(full_rows)))
        for key, heading, full_rows in paged_specs:
            if not full_rows or budget <= 0:
                paged_sections.append((key, heading, [], len(full_rows)))
                continue
            sliced = full_rows[:budget]
            budget -= len(sliced)
            shown_paged += len(sliced)
            paged_sections.append((key, heading, sliced, len(full_rows)))

        paged_total = counts['attention'] + counts['scheduled'] + counts['due_today']
        remaining_main = paged_total - shown_paged
        self.load_more.set_visible(remaining_main > 0)
        if remaining_main > 0:
            self.load_more.set_label(f'Show {min(40, remaining_main)} more · {remaining_main} remaining')

        if counts.get('not_started'):
            self.not_started_expander.set_label(f"Not started · {counts['not_started']}")
            self.not_started_expander.set_expanded(self._not_started_expanded)
            self.not_started_expander.show()
        else:
            self.not_started_expander.hide()

        if counts['earlier']:
            self.earlier_expander.set_label(f"Earlier today · {counts['earlier']}")
            self.earlier_expander.set_expanded(self._earlier_expanded)
            self.earlier_expander.show()
        else:
            self.earlier_expander.hide()

        if data['overdue_count'] > 0:
            self.overdue_btn.set_label(f"Overdue ({data['overdue_count']})")
            self.overdue_btn.show()
        else:
            self.overdue_btn.hide()
        self.new_task_btn.set_visible(bool(counts['total'] or query or self.filter_course is not None))
        show_browse = bool(counts['main_total'] or query or self.filter_course is not None)
        self.browse_open_btn.set_visible(show_browse)
        self.today_footer.set_visible(show_browse or self.overdue_btn.get_visible())

        if (self._rendered_tasks is None or self._rendered_tasks[0] != 'today'
                or counts['main_total'] == 0 or not self._today_cards):
            self._clear_box()
        self._rendered_tasks = snapshot

        previous, self._today_rows = self._today_rows, {}
        now_ts = int(now.timestamp())

        def sync_group_rows(container, rows_list, header_offset=0):
            nonlocal replacement
            for row_data in rows_list:
                rkey = row_data['key']
                signature = (
                    row_data['group'],
                    day,
                    now.date(),
                    mode,
                    row_data['start'],
                    row_data['end'],
                    row_data['until'],
                    row_data['continued'],
                    row_data['conflict'],
                    row_data['is_current'],
                    row_data['is_future'],
                    row_data['can_start'],
                    row_data['needs_review'],
                    row_data.get('timing'),
                    row_data.get('remaining_minutes'),
                    starting(self.app, row_data.get('event')),
                    row_data['label'],
                    row_data['mode_label'],
                    row_data['title'],
                    row_data['course_id'],
                    row_data['course_code'],
                    row_data['course_name'],
                    row_data['effective_due'],
                    row_data['assessment_due'],
                    row_data['other_booking'],
                    tuple(row_data['boundary_notes']),
                    row_data['goal_name'],
                    row_data['work'],
                )
                if rkey in previous and previous[rkey][0] == signature:
                    row_widget = previous.pop(rkey)[1]
                    if row_widget.get_parent() is not container:
                        row_widget.get_parent().remove(row_widget)
                        container.pack_start(row_widget, False, False, 0)
                    self._today_rows[rkey] = (signature, row_widget)
                    continue
                row_widget = self._today_row(row_data, now_ts)
                row_widget._row_key = rkey
                for control in row_widget.get_children():
                    if isinstance(control, Gtk.Button):
                        control._task_control = (rkey, control.get_label())
                        if control._task_control == focused:
                            replacement = control
                container.pack_start(row_widget, False, False, 0)
                self._today_rows[rkey] = (signature, row_widget)
            actual = container.get_children()
            for index, row_data in enumerate(rows_list, header_offset):
                row_widget = self._today_rows[row_data['key']][1]
                if actual[index] != row_widget:
                    container.reorder_child(row_widget, index)
                    actual.insert(index, actual.pop(actual.index(row_widget)))

        if counts['main_total'] == 0:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            empty.get_style_context().add_class('fd-card')
            if counts['total'] == 0:
                if query or self.filter_course is not None:
                    empty.add(label('No matching tasks today', 'fd-section'))
                    btn_row = Gtk.Box(spacing=8)
                    if not hidden_cur:
                        btn_row.add(button('Clear filters', self._clear_filters, 'fd-pill-active'))
                    empty.add(btn_row)
                else:
                    empty.add(label('Nothing scheduled or due today', 'fd-section'))
                    btn_row = Gtk.Box(spacing=8)
                    btn_row.add(button('New task', lambda: self._task_dialog(), 'suggested-action'))
                    btn_row.add(button('Browse open tasks', lambda: self._set_status('open'), 'fd-plain'))
                    empty.add(btn_row)
            else:
                empty.add(label('No remaining tasks scheduled or due today', 'fd-section'))
                btn_row = Gtk.Box(spacing=8)
                btn_row.add(button('Browse open tasks', lambda: self._set_status('open'), 'fd-pill-active'))
                empty.add(btn_row)
            self.box.pack_start(empty, False, False, 0)
        else:
            for key, heading, sliced, full_count in paged_sections:
                if not sliced:
                    if key in self._today_cards:
                        self._today_cards.pop(key)[0].destroy()
                    continue
                if key not in self._today_cards:
                    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                    card.get_style_context().add_class('fd-card')
                    head = Gtk.Box(spacing=8)
                    caption = label('', 'fd-section')
                    head.pack_start(caption, True, True, 0)
                    if key == 'scheduled':
                        head.pack_end(button('Open Day', lambda: self._open_day(dt.date.fromtimestamp(time.time())), 'fd-mini'), False, False, 0)
                    card.pack_start(head, False, False, 0)
                    self.box.pack_start(card, False, False, 0)
                    self._today_cards[key] = (card, caption)
                card, caption = self._today_cards[key]
                self.box.reorder_child(card, -1)
                caption.set_text(f'{heading} · {full_count}')
                sync_group_rows(card, sliced, header_offset=1)

        if counts.get('not_started') and self._not_started_expanded:
            sync_group_rows(self.not_started_box, data['not_started'][:self._page_limit], header_offset=0)
            self.not_started_box.show_all()
        else:
            for child in self.not_started_box.get_children():
                child.destroy()

        if counts['earlier'] and self._earlier_expanded:
            sync_group_rows(self.earlier_box, data['earlier'][:self._page_limit], header_offset=0)
            self.earlier_box.show_all()
        else:
            for child in self.earlier_box.get_children():
                child.destroy()

        for _, row_widget in previous.values():
            if row_widget.get_parent() is not None:
                row_widget.destroy()

        self.box.show_all()
        if replacement:
            replacement.grab_focus()
        elif focused and focused[0] in prior_order and self.win.get_focus() != focus:
            self._focus_successor(self._today_rows, prior_order.index(focused[0]))

    def _open_day(self, day=None):
        if not hasattr(self.win, 'day_page'):
            return
        if day is not None and self.win.day_page.day != day:
            self.win.day_page.navigate((day - self.win.day_page.day).days)
        self.win.notebook.set_current_page(9)

    def _review_occurrence(self, row_data):
        """Open an anchored review dialog for one specific occurrence key (never the general log)."""
        event = row_data.get('event')
        row_day = row_data['day']
        appt = (event or {}).get('appointment')
        if not event or not appt:
            return
        response, minutes = review_booking(self.win, row_data)
        if response == 1:
            self._start_booked_event(event, row_day, allow_review=True, minutes=minutes)
        elif response == 2:
            self._move_event(event, row_day)
        elif response == 3:
            self._skip_event(event, row_day)

    def _open_review(self):
        if hasattr(self.win, 'day_page') and hasattr(self.win.day_page, '_open_review'):
            self.win.day_page._open_review()
        else:
            self.win.notebook.set_current_page(0)

    def _start_booked_event(self, event, day, *, allow_review=False, minutes=None):
        if not event or not hasattr(self.win, 'day_page'):
            return False
        return self.win.day_page.act(event, 'requested', day=day, allow_review=allow_review, minutes=minutes)

    def _move_event(self, event, day):
        if event and hasattr(self.win, 'day_page'):
            self.win.day_page.move(event, day=day)

    def _skip_event(self, event, day):
        if event and hasattr(self.win, 'day_page'):
            self.win.day_page.act(event, 'skipped', day=day)

    def _today_row(self, row_data, now_ts):
        group = row_data['group']
        row_day = row_data['day']
        event = row_data.get('event')
        item = row_data.get('work')
        wid = row_data.get('work_id')

        row = Gtk.Box(spacing=12)
        ctx = row.get_style_context()
        ctx.add_class('fd-task-row')
        if group in ('active', 'reserved_now') or row_data.get('is_current'):
            ctx.add_class('fd-task-current')
        elif group == 'attention' or row_data.get('conflict'):
            ctx.add_class('fd-task-warn')

        # Fixed aligned time column.
        clock = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        clock.get_style_context().add_class('fd-time-col')
        clock.set_size_request(96, -1)
        clock.set_valign(Gtk.Align.START)
        if group == 'due_today':
            top_time = row_data['start_text']
            sub_time = 'Overdue' if row_data['effective_due'] and row_data['effective_due'] < now_ts else ''
        else:
            top_time = f"{row_data['start_text']}–{row_data['end_text']}"
            mins = row_data['duration_minutes'] if row_data['kind'] == 'focus' else row_data['display_minutes']
            sub_time = f'{mins} min' if mins else ''
        time_lbl = Gtk.Label(label=top_time, xalign=0)
        time_lbl.get_style_context().add_class('fd-goal-line')
        clock.add(time_lbl)
        if sub_time:
            sub_lbl = Gtk.Label(label=sub_time, xalign=0)
            sub_lbl.get_style_context().add_class('fd-badge-warn' if sub_time == 'Overdue' else 'fd-muted')
            clock.add(sub_lbl)
        row.pack_start(clock, False, False, 0)

        # Content column: title first, one state line, optional next step.
        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        title_text = _task_title_line(item, row_data['title']) if item else row_data['title']
        txt.pack_start(label(title_text, 'fd-item-title'), False, False, 0)

        meta = list(row_data.get('boundary_notes') or ())
        if row_data.get('conflict'):
            meta.append('Overlaps')
        if row_data['kind'] == 'focus':
            appt = (event or {}).get('appointment')
            slot = (event or {}).get('slot')
            source = appt or slot or {}
            prof = source.get('profile') or (item or {}).get('profile') or self.win.selected_profile
            meta.append(row_data['label'])
            if not appt:
                meta.append(row_data['mode_label'])
            elif row_data['needs_review']:
                meta.append('Reminder held' if appt['decision'] == 'held' else 'Reminder missed')
                if group == 'reserved_now':
                    meta.append('Not started')
            elif group in ('reserved_now', 'not_started'):
                meta.append('Not started')
            elif appt['decision'] == 'snoozed':
                meta.append('Snoozed')
            meta.append('Closed work' if prof == 'closed' else 'Research')
            if row_data.get('goal_name'):
                meta.append('Goal · ' + row_data['goal_name'])
            if row_data.get('effective_due'):
                meta.append(due_text(row_data['effective_due'], now=now_ts))
            if item and item.get('assessment_due') and item.get('personal_due') and item['assessment_due'] != item['personal_due']:
                meta.append('Assessment')
        elif row_data['kind'] == 'due':
            meta.append(due_text(row_data['effective_due'], now=now_ts))
            if item and item.get('assessment_due') and item.get('personal_due') and item['assessment_due'] != item['personal_due']:
                meta.append('Assessment')
            if row_data.get('other_booking'):
                ob = row_data['other_booking']
                meta.append(f"Booked {_booking_date_label(ob['dt'], row_day)}")
            if item and item.get('waiting_on'):
                meta.append('Waiting on ' + item['waiting_on'])
            elif item and item.get('outcome') and item['outcome'] != 'Done':
                meta.append(item['outcome'])
        elif row_data['kind'] == 'live':
            meta.append(row_data['label'])
        elif row_data['kind'] == 'logged':
            meta.append(row_data['label'])
            if event and event.get('status') == 'active':
                meta.append('Active attempt so far')

        state_style = 'fd-badge-warn' if (row_data.get('conflict') or group == 'attention') else 'fd-muted'
        state_lbl = label(' · '.join(dict.fromkeys(filter(None, meta))), state_style)
        if item and item.get('assessment_due') and item.get('personal_due') and item['assessment_due'] != item['personal_due']:
            state_lbl.set_tooltip_text(
                f"Personal due {due_text(item['personal_due'], now=now_ts)} · "
                f"Assessment due {due_text(item['assessment_due'], now=now_ts)}"
            )
        if state_lbl.get_text():
            txt.pack_start(state_lbl, False, False, 0)

        if item and item.get('action') and not item.get('waiting_on') and item.get('outcome') != 'Done' and group != 'earlier':
            txt.pack_start(label('Next · ' + item['action'], 'fd-muted'), False, False, 0)
        row.pack_start(txt, True, True, 0)

        # Secondary actions menu + at most one primary next action.
        more = []
        appt = (event or {}).get('appointment')
        block = (event or {}).get('block')
        movable = row_data['kind'] == 'focus' and bool(block or (appt and '/' not in appt['key']))
        primary_btn = None

        if group == 'active':
            primary_btn = button('Open timer', lambda: self.win.notebook.set_current_page(0), 'fd-pill-active')
        elif group == 'reserved_now':
            mins = row_data['remaining_minutes']
            if not mins:
                txt.add(label('Under 1 min left'))
            if row_data.get('needs_review') and not row_data['continued']:
                primary_btn = button('Review', lambda rd=row_data: self._review_occurrence(rd), 'fd-pill-active')
            elif row_data['can_start'] and not self.app.state and mins >= 1:
                primary_btn = button(
                    f'Start {mins} min',
                    lambda e=event, d=row_day, m=mins: self._start_booked_event(e, d, minutes=m),
                    'fd-pill-active',
                )
            elif row_data['continued']:
                orig = (row_data.get('raw_start') or (row_data['start'] - dt.timedelta(days=1))).date()
                primary_btn = button('Open original day', lambda d=orig: self._open_day(d), 'fd-mini')
            elif movable:
                primary_btn = button('Move…', lambda e=event, d=row_day: self._move_event(e, d), 'fd-pill')
            if item and wid and not row_data['continued'] and not self.app.state and not item.get('waiting_on'):
                more.append((
                    f'Quick start · {self.win.selected_minutes} min',
                    lambda i=item: self.win.start_course_work(
                        i['task'], work_id=i['id'], minutes=self.win.selected_minutes
                    ),
                ))
            if movable and not row_data['continued'] and (primary_btn is None or primary_btn.get_label() != 'Move…'):
                more.append(('Move…', lambda e=event, d=row_day: self._move_event(e, d)))
            if event and not row_data['continued']:
                more.append(('Skip occurrence', lambda e=event, d=row_day: self._skip_event(e, d)))
        elif group == 'not_started':
            if item and not self.app.state and not item.get('waiting_on') and not row_data['continued']:
                primary_btn = button(f'Start now · {self.win.selected_minutes} min',
                                     lambda: self.win.start_course_work(item['task'], work_id=wid,
                                                                       minutes=self.win.selected_minutes), 'fd-pill')
                if movable:
                    more.append(('Move…', lambda: self._move_event(event, row_day)))
            elif movable and not row_data['continued']:
                primary_btn = button('Move…', lambda e=event, d=row_day: self._move_event(e, d), 'fd-pill')
            elif item:
                primary_btn = button('Schedule…', lambda i=item: self.win._work_dialog(i, plan=True), 'fd-pill')
            if event and not row_data['continued']:
                more.append(('Skip occurrence', lambda e=event, d=row_day: self._skip_event(e, d)))
        elif group == 'attention':
            primary_btn = button('Review', lambda rd=row_data: self._review_occurrence(rd), 'fd-pill-active')
            if movable and not row_data['continued']:
                more.append(('Move…', lambda e=event, d=row_day: self._move_event(e, d)))
            if event and not row_data['continued']:
                more.append(('Skip occurrence', lambda e=event, d=row_day: self._skip_event(e, d)))
        elif group == 'scheduled':
            if row_data['can_start'] and not self.app.state:
                mins = row_data['duration_minutes']
                if row_data['is_future']:
                    prof_label = 'closed work' if ((appt or (event or {}).get('slot') or {}).get('profile') == 'closed') else 'research'
                    primary_btn = button(
                        f'Start early · {mins} min',
                        lambda e=event, d=row_day, m=mins: self._start_booked_event(e, d, minutes=m),
                        'fd-pill-active',
                    )
                    primary_btn.set_tooltip_text(
                        f"Starts a {mins}-minute {prof_label} session now and closes the {row_data['start_text']} booking."
                    )
                else:
                    primary_btn = button(
                        f'Start {mins} min',
                        lambda e=event, d=row_day, m=mins: self._start_booked_event(e, d, minutes=m),
                        'fd-pill-active',
                    )
            elif row_data['continued']:
                primary_btn = button('Open Day', lambda d=row_day: self._open_day(d), 'fd-mini')
            elif movable:
                primary_btn = button('Move…', lambda e=event, d=row_day: self._move_event(e, d), 'fd-pill')

            if item and wid and not row_data['continued'] and not self.app.state and not item.get('waiting_on'):
                more.append((
                    f'Quick start · {self.win.selected_minutes} min',
                    lambda i=item: self.win.start_course_work(
                        i['task'], work_id=i['id'], minutes=self.win.selected_minutes
                    ),
                ))
            if movable and not row_data['continued'] and (primary_btn is None or primary_btn.get_label() != 'Move…'):
                more.append(('Move…', lambda e=event, d=row_day: self._move_event(e, d)))
            if event and not row_data['continued']:
                more.append(('Skip occurrence', lambda e=event, d=row_day: self._skip_event(e, d)))
        elif group == 'due_today':
            if item and item.get('waiting_on'):
                primary_btn = button('Unblock', lambda w=wid: self.win._unblock_work(w), 'fd-pill-active')
            elif row_data.get('other_booking'):
                ob = row_data['other_booking']
                if ob.get('key') and '/' not in ob['key']:
                    primary_btn = button('Move…', lambda i=item: self.win._reminder_dialog(i), 'fd-pill')
                else:
                    primary_btn = button('Open Day', lambda d=ob['dt'].date(): self._open_day(d), 'fd-mini')
            else:
                primary_btn = button('Schedule…', lambda i=item: self.win._work_dialog(i, plan=True), 'fd-pill')
            if item and not item.get('waiting_on') and not self.app.state:
                more.append((
                    f'Quick start · {self.win.selected_minutes} min',
                    lambda i=item: self.win.start_course_work(
                        i['task'], work_id=i['id'], minutes=self.win.selected_minutes
                    ),
                ))

        if item and wid:
            more.append(('Details', lambda i=item: self._details_dialog(i)))
            more.append(('Edit task', lambda i=item: self._task_dialog(i)))
            more.append(('Steps', lambda i=item: self._steps_dialog(i)))
            if item.get('outcome') != 'Done':
                more.append(('Done', lambda w=wid: self.win.complete_task(w)))
                if group != 'earlier':
                    more.append(('Edit blocker' if item.get('waiting_on') else 'Waiting on…',
                                 lambda w=wid: self.win._prompt_waiting_on(w)))
            else:
                more.append(('Reopen', lambda w=wid: self.app.update_work(w, outcome='')))
            if self.app.state.get('work_id') != wid and not item.get('archived'):
                more.append(('Archive', lambda w=wid: self.win.archive_task(w)))
                if item.get('source') != 'study':
                    more.append(('Move to Trash', lambda w=wid: self._trash_task(w)))
        if row_data['kind'] == 'focus' and not row_data.get('continued'):
            more.append(('Open Day', lambda d=row_day: self._open_day(d)))

        if more:
            row.pack_end(action_menu('•••', more, description=f"More actions for {title_text}"), False, False, 0)
        if starting(self.app, event):
            primary_btn = Gtk.Button(label='Starting…', sensitive=False)
        if primary_btn is not None:
            row.pack_end(primary_btn, False, False, 0)
        return row

    def show_today(self):
        """Switch Tasks to Today view (page 8), preserving a back route if changing filters."""
        if self.filter_status != 'today' or self.filter_course is not None or self.search.get_text():
            self._previous_view = (self.filter_status, self.filter_course, self.search.get_text())
        self._syncing_filters = True
        try:
            self.search.set_text('')
            self.filter_course = None
            self.filter_status = 'today'
        finally:
            self._syncing_filters = False
        self.win.notebook.set_current_page(8)
        self.refresh()
        self.get_vadjustment().set_value(0)

    def show_course(self, course_id):
        self._previous_view = (self.filter_status, self.filter_course, self.search.get_text())
        self._syncing_filters = True
        try:
            self.search.set_text('')
            self.filter_course = course_id
            self.filter_status = 'all'
        finally:
            self._syncing_filters = False
        self.win.notebook.set_current_page(8)
        self.refresh()
        self.get_vadjustment().set_value(0)

    def reveal_task(self, work_id):
        """Switch views if needed to reveal a specific task, keeping a route back."""
        item = worklog.get(self.db, work_id)
        if not item:
            return False
        self._previous_view = (self.filter_status, self.filter_course, self.search.get_text())
        self._syncing_filters = True
        try:
            if item.get('trashed_at'):
                self.filter_status = 'trash'
            elif item.get('archived'):
                self.filter_status = 'archived'
            elif item.get('outcome') == 'Done':
                self.filter_status = 'done'
            elif self.filter_status in ('done', 'archived', 'trash'):
                self.filter_status = 'open'
            if self.filter_course is not None and item.get('course_id') != self.filter_course:
                self.filter_course = None
            self.search.set_text(f'#{work_id}')
        finally:
            self._syncing_filters = False
        self.win.notebook.set_current_page(8)
        self.refresh()
        self.get_vadjustment().set_value(0)
        return True

    def _set_status(self, status, *, save_previous=False):
        if save_previous:
            self._previous_view = (self.filter_status, self.filter_course, self.search.get_text())
        else:
            self._previous_view = None
        self.filter_status = status
        self.refresh()

    def _set_course(self, cid):
        self.filter_course = cid
        self.refresh()

    def _details_dialog(self, item):
        wid = item['id']
        latest = worklog.get(self.db, wid) or item
        merged = dict(item)
        merged.update(latest)
        merged['timer_seconds'] = item.get('timer_seconds', 0)
        dlg = Gtk.Dialog(title=f"Details · {merged['task']}", transient_for=self.win, modal=True)
        dlg.set_default_size(460, -1)
        dlg.add_button('Close', Gtk.ResponseType.CLOSE)
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=16)
        wrap_dialog_content(dlg, area)

        area.add(label(_task_title_line(merged), 'fd-section'))
        effort = lifetime_effort_text(merged)
        area.add(label(effort or 'Estimate unknown', 'fd-goal-line'))

        now_ts = int(time.time())
        if merged.get('personal_due') and merged.get('assessment_due') and merged['personal_due'] != merged['assessment_due']:
            area.add(label(f"Personal deadline · {due_text(merged['personal_due'], now=now_ts)}"))
            area.add(label(f"Assessment deadline · {due_text(merged['assessment_due'], now=now_ts)}"))
        elif merged.get('effective_due'):
            area.add(label(due_text(merged['effective_due'], now=now_ts)))

        if merged.get('action'):
            area.add(label('Next step · ' + merged['action']))
        if merged.get('waiting_on'):
            area.add(label('Waiting on · ' + merged['waiting_on'], 'fd-badge-warn'))
        if merged.get('outcome'):
            area.add(label('Outcome · ' + merged['outcome']))
        if merged.get('result'):
            area.add(label('Findings · ' + merged['result']))

        steps = core.list_subtasks(self.db, merged['task'], only_open=False, work_id=wid)
        if steps:
            done_n = sum(bool(s['done']) for s in steps)
            area.add(label(f'Steps · {done_n}/{len(steps)}', 'fd-goal-line'))
            for s in steps[:8]:
                mark = '✓' if s['done'] else '○'
                area.add(label(f"  {mark} {s['title']}"))

        resources = [r for r in [merged.get('resource') or ''] + (merged.get('workspace_extra') or '').splitlines() if r.strip()]
        if resources:
            area.add(label('Resources', 'fd-goal-line'))
            for res in resources:
                rline = Gtk.Box(spacing=6)
                rline.pack_start(label(res.strip(), 'fd-muted'), True, True, 0)
                if hasattr(self.win, '_open_uri'):
                    rline.pack_end(button('Open', lambda r=res.strip(): self.win._open_uri(r), 'fd-mini'), False, False, 0)
                area.add(rline)

        actions = Gtk.Box(spacing=8)
        actions.add(button('Edit task', lambda: (dlg.response(Gtk.ResponseType.CLOSE), self._task_dialog(merged)), 'fd-pill'))
        actions.add(button('Steps', lambda: (dlg.response(Gtk.ResponseType.CLOSE), self._steps_dialog(merged)), 'fd-pill'))
        if merged.get('outcome') != 'Done' and not merged.get('archived'):
            actions.add(button('Done', lambda: (dlg.response(Gtk.ResponseType.CLOSE), self.win.complete_task(wid)), 'fd-mini'))
        elif merged.get('outcome') == 'Done':
            actions.add(button('Reopen', lambda: (dlg.response(Gtk.ResponseType.CLOSE), self.app.update_work(wid, outcome='')), 'fd-mini'))
        area.add(actions)

        dlg.show_all()
        dlg.run()
        dlg.destroy()

    def _task_row(self, item, now):
        row = Gtk.Box(spacing=8)
        row.get_style_context().add_class('fd-row')
        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        title_line = _task_title_line(item)
        txt.pack_start(label(title_line, 'fd-item-title'), False, False, 0)
        done_steps, step_count = item.get('step_counts', (0, 0))
        meta = []
        if item['profile'] != self.win.selected_profile and not item['archived'] and item['outcome'] != 'Done':
            meta.append('Closed work' if item['profile'] == 'closed' else 'Research')
        if item.get('effective_due'):
            meta.append(due_text(item['effective_due'], now=now))
        pending = bool(item.get('reminder_due') and item.get('decision') in worklog.PENDING_DECISIONS)
        rem_dt = dt.datetime.fromtimestamp(item['reminder_due']) if pending else None
        if pending:
            mode = 'Auto-start' if item['automatic'] else 'Reminder'
            meta.append(f'{mode} {rem_dt:%a %d %b, %H:%M}')
        effort = effort_text(item)
        if effort:
            meta.append(effort)
        if step_count:
            meta.append(f'Steps {done_steps}/{step_count}')
        if not effort and item['timer_seconds']:
            meta.append(f"{format_duration(item['timer_seconds'])} on timer")
        if not effort and item['manual_minutes'] and item['outcome'] != "Didn't start":
            meta.append(f"{item['manual_minutes']}m logged")
        if item['outcome'] and item['outcome'] != 'Done':
            meta.append(item['outcome'])
        if item.get('waiting_on') and item['outcome'] != 'Done':
            meta.append('Waiting on ' + item['waiting_on'])
        elif item['action'] and item['outcome'] != 'Done':
            meta.append('Next · ' + item['action'])
        if meta:
            txt.pack_start(label(' · '.join(meta)), False, False, 0)
        row.pack_start(txt, True, True, 0)

        if item.get('archived'):
            if item['trashed_at']:
                row.pack_end(button('Delete forever', lambda: self._purge_task(item), 'fd-mini'), False, False, 0)
            row.pack_end(button('Restore', lambda: self.win.archive_task(item['id'], False), 'fd-pill'),
                         False, False, 0)
            return row
        more = [('Details', lambda i=item: self._details_dialog(i)),
                ('Edit task', lambda i=item: self._task_dialog(i)),
                ('Steps', lambda i=item: self._steps_dialog(i))]
        if item['outcome'] != 'Done':
            more.append(('Edit blocker' if item.get('waiting_on') else 'Waiting on…',
                         lambda w=item['id']: self.win._prompt_waiting_on(w)))
        if self.app.state.get('work_id') != item['id']:
            more.append(('Archive', lambda w=item['id']: self.win.archive_task(w)))
            if item['source'] != 'study':
                more.append(('Move to Trash', lambda w=item['id']: self._trash_task(w)))
        if item['outcome'] != 'Done' and not item.get('waiting_on'):
            if pending and item.get('appointment'):
                if not self.app.state and item.get('decision') not in ('held', 'missed'):
                    more.append((
                        f'Quick start · {self.win.selected_minutes} min',
                        lambda i=item: self.win.start_course_work(
                            i['task'], work_id=i['id'], minutes=self.win.selected_minutes
                        ),
                    ))
                more.append(('Move reminder…', lambda i=item: self.win._work_dialog(i, plan=True)))
            else:
                more.append(('Set reminder', lambda i=item: self.win._work_dialog(i, plan=True)))
        row.pack_end(action_menu('•••', more, description=f"More actions for {item['task']}"), False, False, 0)
        if item['outcome'] != 'Done':
            if item.get('waiting_on'):
                row.pack_end(button('Unblock', lambda w=item['id']: self.win._unblock_work(w), 'fd-pill-active'), False, False, 0)
            elif pending:
                booked = item.get('booking_row')
                if item.get('starting'):
                    row.add(Gtk.Button(label='Starting…', sensitive=False))
                elif booked and booked['needs_review']:
                    row.add(button('Review', lambda: self._review_occurrence(booked), 'fd-pill-active'))
                elif booked and booked['can_start'] and booked['remaining_minutes']:
                    mins = booked['remaining_minutes']
                    verb = 'Start early ·' if item['reminder_due'] > now else 'Start'
                    row.add(button(f'{verb} {mins} min', lambda: self._start_booked_event(
                        booked['event'], booked['day'], minutes=mins), 'fd-pill-active'))
                elif booked and booked['movable']:
                    if booked['timing'] == 'current' and not booked['remaining_minutes']:
                        txt.add(label('Under 1 min left'))
                    row.add(button('Move…', lambda: self._move_event(booked['event'], booked['day']), 'fd-pill'))
                else:
                    row.add(button('Open Day', lambda: self._open_day(rem_dt.date()), 'fd-mini'))
            elif not self.app.state:
                row.pack_end(
                    button(
                        f'Quick start · {self.win.selected_minutes} min',
                        lambda i=item: self.win.start_course_work(
                            i['task'], work_id=i['id'], minutes=self.win.selected_minutes
                        ),
                        'fd-pill-active',
                    ),
                    False,
                    False,
                    0,
                )
            row.pack_end(
                button('Done', lambda w=item['id']: self.win.complete_task(w), 'fd-mini'),
                False,
                False,
                0,
            )
        else:
            row.pack_end(button('Reopen', lambda w=item['id']: self.app.update_work(w, outcome=''), 'fd-mini'),
                         False, False, 0)
        return row

    def _trash_task(self, wid):
        if self.app.starting or self.app.state.get('work_id') == wid:
            self.win.feedback('Timer active', 'Finish this timer before removing the task.')
            return
        self.win.reversible('Moved to Trash · reminders cancelled', {
            'work_items': ('id=?', (wid,)), 'appointments': ('work_id=?', (wid,))},
            lambda: worklog.trash_task(self.db, wid))

    def _purge_task(self, item):
        dialog = Gtk.MessageDialog(transient_for=self.win, modal=True, message_type=Gtk.MessageType.WARNING,
                                   text='Delete this task forever?')
        dialog.format_secondary_text(item['task'] + '\nSteps, drafts and reminders will be removed. '
                                     'Session history stays. This cannot be undone.')
        dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Delete forever', Gtk.ResponseType.OK)
        confirmed = dialog.run() == Gtk.ResponseType.OK
        dialog.destroy()
        if confirmed:
            latest = worklog.get(self.db, item['id'])
            if (not latest or latest['trashed_at'] != item['trashed_at'] or self.app.starting
                    or self.app.state.get('work_id') == item['id']):
                self.win.feedback('Task changed', 'Nothing was deleted.')
                return
            worklog.purge_task(self.db, item['id'])
            self.win.refresh_all()

    def _steps_dialog(self, item):
        dlg = Gtk.Dialog(title=f"Steps · {item['task']}", transient_for=self.win, modal=True)
        dlg.set_default_size(460, 340)
        dlg.add_button('Close', Gtk.ResponseType.CLOSE)
        area = dlg.get_content_area()
        area.set_border_width(16)
        area.set_spacing(8)
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(list_box)
        area.pack_start(scroll, True, True, 0)
        entry = Gtk.Entry(placeholder_text='Add a tiny step…')
        add_row = Gtk.Box(spacing=6)
        add_row.pack_start(entry, True, True, 0)

        def render():
            for c in list_box.get_children():
                c.destroy()
            for s in core.list_subtasks(self.db, item['task'], only_open=False, work_id=item['id']):
                r = Gtk.Box(spacing=6)
                chk = Gtk.CheckButton(active=s['done'])
                chk.add(label(s['title'], 'fd-body', max_chars=42))
                chk.connect('toggled', lambda _, sid=s['id']: (self.app.toggle_step(sid), render()))
                r.pack_start(chk, True, True, 0)
                r.pack_end(button('×', lambda sid=s['id']: (self.win.reversible('Step removed', ('subtasks',), lambda: self.app.delete_step(sid)), render()), 'fd-mini'), False, False, 0)
                list_box.pack_start(r, False, False, 0)
            list_box.show_all()

        def add_step(*_):
            txt = entry.get_text().strip()
            if txt:
                self.app.add_step(item['task'], txt, work_id=item['id'])
                entry.set_text('')
                render()

        entry.connect('activate', add_step)
        add_row.pack_end(button('+ Step', add_step, 'suggested-action'), False, False, 0)
        area.pack_start(add_row, False, False, 0)
        render()
        dlg.show_all()
        dlg.run()
        dlg.destroy()
        self.win.refresh_all()

    def _task_dialog(self, item=None, *, parked=None):
        item = dict(task=parked['text'], course_id=None, kind='') if parked else (item or {})
        wid = item.get('id')
        created_id = None
        updated = False
        dlg = Gtk.Dialog(title='Edit task' if wid else 'New task', transient_for=self.win, modal=True)
        dlg.set_default_size(500, -1)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save task', Gtk.ResponseType.OK)
        save_btn = dlg.get_widget_for_response(Gtk.ResponseType.OK)
        save_btn.get_style_context().add_class('suggested-action')
        save_btn.set_can_default(True)
        dlg.set_default_response(Gtk.ResponseType.OK)
        grid = Gtk.Grid(column_spacing=12, row_spacing=10, margin=18)
        wrap_dialog_content(dlg, grid)

        def field(row, title, widget, target=grid):
            lbl = label(title)
            lbl.set_line_wrap(False)
            target.attach(lbl, 0, row, 1, 1)
            widget.set_hexpand(True)
            target.attach(widget, 1, row, 1, 1)
            return widget

        title_e = field(
            0,
            'Result',
            Gtk.Entry(
                activates_default=True,
                text=item.get('task', ''),
                placeholder_text='What do you want to finish?',
            ),
        )
        action_e = field(
            1,
            'First step',
            Gtk.Entry(
                activates_default=True,
                text=item.get('action', ''),
                placeholder_text='Optional tiny step to begin',
            ),
        )

        due_row = Gtk.Box(spacing=6)
        due_day = ''
        due_clock = ''
        if item.get('due_at'):
            d = dt.datetime.fromtimestamp(item['due_at'])
            due_day, due_clock = d.date().isoformat(), d.strftime('%H:%M')
        day_e = DatePicker(due_day, optional=True, activates_default=True)
        time_e = TimePicker(due_clock, optional=True, activates_default=True)
        due_row.pack_start(day_e, True, True, 0)
        due_row.pack_start(time_e, True, True, 0)
        field(2, 'Due (opt.)', due_row)

        course_c = Gtk.ComboBoxText()
        default_course = self.filter_course if self.get_mapped() else None
        course_choices(course_c, self.db, item.get('course_id', default_course))
        field(3, 'Course', course_c)

        details = Gtk.Expander(label='Type, estimate & workspace')
        details.set_expanded(False)
        details_grid = Gtk.Grid(column_spacing=12, row_spacing=10, margin_top=8)
        details.add(details_grid)
        grid.attach(details, 0, 4, 2, 1)

        kind_c = Gtk.ComboBoxText()
        for k, cap in KIND_LABELS.items():
            kind_c.append(k, cap)
        if not kind_c.set_active_id(item.get('kind') or ''):
            kind_c.set_active_id('')
        field(0, 'Type', kind_c, details_grid)

        est_spin = Gtk.SpinButton.new_with_range(0, 1440, 5)
        est_spin.set_value(item.get('estimate_minutes', 0) or 0)
        field(1, 'Est. minutes', est_spin, details_grid)

        res_e = field(
            2,
            'Folder / link',
            Gtk.Entry(
                text=item.get('resource', '') or '',
                placeholder_text='Primary absolute path or https://…',
            ),
            details_grid,
        )

        extra_scroll = Gtk.ScrolledWindow()
        extra_scroll.set_shadow_type(Gtk.ShadowType.IN)
        extra_scroll.set_min_content_height(54)
        extra_tv = Gtk.TextView()
        extra_tv.set_accepts_tab(False)
        extra_tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        extra_tv.get_buffer().set_text(item.get('workspace_extra', '') or '')
        extra_scroll.add(extra_tv)
        extra_tv.set_tooltip_text('Up to two more files, folders or links, one per line')
        field(3, 'Extra paths or links', extra_scroll, details_grid)

        open_chk = Gtk.CheckButton(
            label='Open workspace on manual start',
            active=bool(item.get('open_on_start')),
        )
        details_grid.attach(open_chk, 1, 4, 1, 1)

        error = label('', 'fd-error')
        error.set_no_show_all(True)
        grid.attach(error, 0, 5, 2, 1)
        dlg.show_all()
        title_e.grab_focus()

        while dlg.run() == Gtk.ResponseType.OK:
            in_details = False
            try:
                task_name = title_e.get_text().strip()
                if not task_name:
                    raise ValueError('Enter a task title.')
                d_txt = day_e.get_text().strip()
                t_txt = time_e.get_text().strip()
                due_at = None
                if d_txt:
                    d_obj = dt.date.fromisoformat(d_txt)
                    clock = dt.datetime.strptime(t_txt or '23:59', '%H:%M').time()
                    due_at = int(dt.datetime.combine(d_obj, clock).timestamp())
                elif t_txt:
                    raise ValueError('Enter a due date with the time.')
                cid = selected_course_id(course_c)
                kind = kind_c.get_active_id()
                if kind is None:
                    kind = ''
                est_spin.update()
                est = est_spin.get_value_as_int()
                res = res_e.get_text().strip()
                buf = extra_tv.get_buffer()
                extra = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
                open_on_start = open_chk.get_active()
                in_details = True
                if res and res != item.get('resource'):
                    worklog.resource_uri(res)
                if wid:
                    latest = worklog.get(self.db, wid)
                    if not latest or latest['archived'] or any(
                            latest[k] != item[k] for k in (
                                'task', 'course_id', 'kind', 'due_at', 'estimate_minutes', 'action',
                                'resource', 'workspace_extra', 'open_on_start', 'outcome', 'waiting_on')):
                        self.win.feedback('Task changed', 'Reopen the task to edit the latest version.')
                        break
                    updates = dict(
                        task=task_name,
                        course_id=cid,
                        kind=kind,
                        due_at=due_at,
                        estimate_minutes=est,
                        action=action_e.get_text().strip(),
                    )
                    if (res != item.get('resource') or extra != item.get('workspace_extra', '')
                            or open_on_start != bool(item.get('open_on_start'))):
                        updates.update(
                            resource=res,
                            workspace_extra=extra,
                            open_on_start=open_on_start,
                        )
                    self.app.update_work(wid, **updates)
                    updated = True
                else:
                    created_id = worklog.create(
                        self.db,
                        task_name,
                        self.win.selected_profile,
                        source='course',
                        parked_id=parked['id'] if parked else None,
                        action=action_e.get_text().strip(),
                        resource=res,
                        course_id=cid,
                        kind=kind,
                        due_at=due_at,
                        estimate_minutes=est,
                        workspace_extra=extra,
                        open_on_start=open_on_start,
                    )
                break
            except (ValueError, OSError) as exc:
                if in_details:
                    details.set_expanded(True)
                error.set_text(str(exc))
                error.show()
                error.set_can_focus(True)
                error.grab_focus()
        dlg.destroy()
        if not updated:
            self.win.refresh_all()
        return created_id
