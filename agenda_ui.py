"""GTK day planner. Scheduled focus uses the normal reminder and guard paths."""
from collections import defaultdict, deque
from copy import deepcopy
import datetime as dt

from gi.repository import Gtk, Pango

import academics
import agenda
import goals
import planner
import routine_ui
import routines
import worklog
from academics_ui import action_menu, short_minutes
from date_time_ui import DatePicker, TimePicker
from goal_ui import button, label, wrap_dialog_content


def stack(spacing=6):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def compact(text, style='fd-muted'):
    widget = label(text, style)
    widget.set_ellipsize(Pango.EllipsizeMode.END)
    widget.set_single_line_mode(True)
    return widget


def options(entries, selected):
    combo = Gtk.ComboBoxText()
    for key, title in entries:
        combo.append(key, title)
    combo.set_active_id(selected)
    return combo


class DayPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.win, self.app, self.db = win, win.app, win.app.db
        self.selected = None  # None follows the date through midnight.
        self.set_border_width(16)
        nav = Gtk.Box(spacing=6)
        self.caption = compact('', 'fd-title')
        jump = Gtk.MenuButton()
        jump.get_style_context().add_class('fd-date')
        jump.add(self.caption)
        jump.set_tooltip_text('Jump to date')
        calendar = Gtk.Calendar()
        pop = Gtk.Popover()
        picker = stack()
        picker.set_border_width(8)
        picker.add(calendar)

        def select_day(*_):
            year, month, number = calendar.get_date()
            target = dt.date(year, month+1, number)
            pop.popdown()
            if target != self.day:
                self.navigate((target-self.day).days)

        def sync_date(*_):
            calendar.select_month(self.day.month-1, self.day.year)
            calendar.select_day(self.day.day)

        calendar.connect('day-selected-double-click', select_day)
        picker.add(button('Go to date', select_day, 'suggested-action'))
        pop.add(picker)
        picker.show_all()
        pop.connect('show', sync_date)
        jump.set_popover(pop)
        nav.pack_start(jump, True, True, 0)
        jump.set_halign(Gtk.Align.START)
        for caption, offset in [('‹', -1), ('Today', 0), ('›', 1)]:
            btn = button(caption, lambda n=offset: self.navigate(n), 'fd-pill')
            action = {-1: 'Previous day', 0: 'Today', 1: 'Next day'}[offset]
            btn.set_tooltip_text(action)
            btn.get_accessible().set_name(action)
            nav.add(btn)
        nav.add(button('Daily routine', lambda: routine_ui.edit(win, self.day), 'fd-pill'))
        nav.add(button('+ Plan time', self.edit, 'suggested-action'))
        self.add(nav)
        self.suggestion = stack()
        self.suggestion.set_no_show_all(True)
        self.add(self.suggestion)
        self.summary = label('', 'fd-summary')
        self.add(self.summary)
        self.now_line = label('', 'fd-goal-line')
        self.add(self.now_line)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.flow = stack(6)
        self.scroll.add(self.flow)
        self.pack_start(self.scroll, True, True, 0)
        self.earlier = False
        self._past = stack(4)
        self._expander = Gtk.Expander()
        self._expander.add(self._past)
        self._expander.connect('notify::expanded', lambda w, *_: setattr(self, 'earlier', w.get_expanded()))
        self._empty = label('')
        self.gaps = []
        self._render_key = None
        self._next_change_at = None

    @property
    def day(self):
        return self.selected or dt.date.today()

    def _render_fingerprint(self, day, now):
        st = self.app.state or {}
        cfg = self.app.cfg or {}
        state_key = (st.get('phase'), st.get('start'), st.get('end'),
                     st.get('paused_at'), st.get('task'), st.get('work_id'))
        cfg_key = (cfg.get('minutes'), cfg.get('profile'), cfg.get('daily_goal_minutes'),
                   repr(cfg.get('routine')), repr(cfg.get('meals')), repr(cfg.get('schedule')))
        return (self.db.total_changes, day, now.date(), int(now.timestamp() // 60), state_key, cfg_key)

    def is_stale(self, now=None):
        now = now or dt.datetime.now()
        today = now.date()
        if self._next_change_at is not None and now >= self._next_change_at:
            return True
        return self._render_key != self._render_fingerprint(self.selected or today, now)

    def navigate(self, offset):
        day = self.day + dt.timedelta(days=offset) if offset else dt.date.today()
        self.selected = None if day == dt.date.today() else day
        self.earlier = False
        self.refresh()
        self.scroll.get_vadjustment().set_value(0)

    def _review_routine(self):
        self.suggestion.hide()
        for child in self.suggestion.get_children():
            child.destroy()
        item = planner.routine_proposal(self.db, self.app.cfg)
        if not item or item['status'] != 'pending':
            return
        pid = item.pop('id')
        item.pop('status')
        _, lines = planner._proposal_changes(self.app.cfg, item)
        scope = {'usual': 'Usual schedule', 'weekend': 'Every weekend',
                 'meals': 'Daily meals'}.get(item['profile'], item['profile'])
        card = stack(5)
        card.get_style_context().add_class('fd-card')
        card.add(label(f'Routine suggestion · {scope}', 'fd-section'))
        card.add(label('\n'.join(lines), 'fd-goal-line'))
        card.add(label('Connected planner reason · ' + item['reason']))

        def decide(approve):
            if planner.decide_routine(self.app, pid, approve):
                self.win.feedback('Routine updated' if approve else 'Suggestion rejected',
                                  'Saved in Daily routine.' if approve else 'Your schedule is unchanged.')
            else:
                self.win.feedback('Could not apply suggestion', 'Review your latest routine.')
            self.refresh()

        actions = Gtk.Box(spacing=8)
        actions.add(button('Approve', lambda: decide(True), 'suggested-action'))
        actions.add(button('Reject', lambda: decide(False), 'fd-pill'))
        card.add(actions)
        self.suggestion.add(card)
        card.show_all()
        self.suggestion.show()

    def refresh(self):
        self._review_routine()
        now, day = dt.datetime.now(), self.day
        view = agenda.day_view(self.db, day, self.app.cfg, now, self.app.state)
        events = view['events']
        projected = view['rows']
        self.gaps = view['gaps']
        totals = view['totals']
        routine = self.app.cfg.get('routine')
        hours = '08:00–22:00'
        if routine:
            wake, bed = routines.awake(day, routines.profile(routine, day))
            hours = f'Wake {wake:%H:%M} · Bed {bed:%H:%M}'
        prefix = {0: 'Today', 1: 'Tomorrow', -1: 'Yesterday'}.get((day-now.date()).days, day.strftime('%A'))
        self.caption.set_text(f'{prefix} · {day:%d %b} ▾')
        logged_label = 'Logged today' if day == now.date() else f'Logged {day:%d %b}'
        summary_parts = [
            f"{logged_label} {short_minutes(int(totals['logged_seconds'] // 60))}",
            f"Remaining {short_minutes(int(totals['remaining_booked_seconds'] // 60))}",
            f"Open {short_minutes(int(totals['open_seconds'] // 60))}",
            f"Target {short_minutes(totals['target_minutes'])}",
        ]
        if totals['live_phase']:
            live_left = short_minutes(int((totals['live_remaining_seconds'] + 59) // 60))
            phase_label = {'focus': 'Focusing', 'paused': 'Paused', 'break': 'On break'}[totals['live_phase']]
            live_note = f'{phase_label} {live_left} left'
            if totals['live_phase'] != 'break':
                live_note += ' (elapsed counted)'
            summary_parts.append(live_note)
        if totals['has_conflict']:
            summary_parts.append('Overlaps')
        summary_parts.append(hours)
        self.summary.set_text('  ·  '.join(summary_parts))
        booked = [e for e in events if e['kind'] != 'logged']
        active = [e['title'] for e in booked if e['start'] <= now < e['end'] and e.get('phase') != 'paused']
        if self.app.state.get('phase') == 'paused':
            active.append('Paused · ' + self.app.state['task'])
        if any(e.get('reserve_from', e['start']) <= now < e['start'] for e in booked):
            active.append('Travel to class')
        upcoming = next((e for e in booked if e['start'] > now), None)
        parts = []
        if day == now.date():
            parts.append(f"Now {now:%H:%M} · " + (', '.join(active) or 'Open time'))
        if upcoming:
            parts.append(f"Next {upcoming['start']:%H:%M} · {upcoming['title']}")
        self.now_line.set_text('   ·   '.join(parts))
        self.now_line.set_visible(bool(parts))
        focused = getattr(self.win.get_focus(), '_day_control', None)
        timeline = list(projected)
        timeline.extend(
            dict(id=f'gap:{a.isoformat()}:{b.isoformat()}', kind='gap', start=a, end=b, until=b,
                 start_text=f'{a:%H:%M}', end_text='24:00' if b.date() > a.date() and b.time() == dt.time(0, 0) else f'{b:%H:%M}',
                 is_current=a <= now < b, event=None)
            for a, b in self.gaps
        )
        timeline.sort(key=lambda r: r['start'])
        past = [r for r in timeline if day == now.date() and r['end'] <= now]
        upcoming = [r for r in timeline if day != now.date() or r['end'] > now]
        self._expander.set_label(f'Earlier today · {len(past)}')
        self._expander.set_expanded(self.earlier)
        if past and not self._expander.get_parent():
            self.flow.add(self._expander)
            self.flow.reorder_child(self._expander, 0)
        elif not past and self._expander.get_parent():
            self.flow.remove(self._expander)
        if self._empty.get_parent():
            self.flow.remove(self._empty)
        past_focus = self._sync_rows(self._past, past, now, focused)
        next_focus = self._sync_rows(self.flow, upcoming, now, focused, offset=int(bool(past)))
        replacement = past_focus or next_focus
        if not timeline or (not booked and self.gaps):
            self._empty.set_text('Choose an open time to add a task, class or repeating break.'
                                 if timeline else 'No entries for this day.')
            self.flow.add(self._empty)
        self.flow.show_all()
        if replacement:
            replacement.grab_focus()
        self._render_key = self._render_fingerprint(day, now)
        snap = agenda.snapshot_from_view(view, now, cfg=self.app.cfg)
        self._next_change_at = snap['next_change_at']

    def _sync_rows(self, container, rows, now, focused, offset=0):
        # Keep widgets and callbacks together. A changed booking must never use
        # the previous booking's actions, even when the visible title is identical.
        # Keying by row['id'] preserves identity when a slot preview becomes an appointment.
        previous = defaultdict(deque)
        for row in container.get_children()[offset:]:
            previous[row._day_key].append(row)
        replacement = None
        for index, row_data in enumerate(rows):
            current = row_data.get('is_current', row_data['start'] <= now < row_data['end'])
            mode = (bool(self.app.state), self.app.cfg['profile']) if row_data['kind'] == 'focus' else None
            context = (now.date(), current, mode)
            key = (self.day, row_data['id'])
            row = previous[key].popleft() if previous[key] else None
            if row is not None and row._day_snapshot != (row_data, context):
                row.destroy()
                row = None
            if row is None:
                row = self.row(row_data, now)
                row._day_key = key
                row._day_snapshot = (deepcopy(row_data), context)
                for position, control in enumerate(row.get_children()):
                    if isinstance(control, Gtk.Button):
                        control._day_control = (key, position)
                        if focused == control._day_control:
                            replacement = control
                container.add(row)
            if container.child_get_property(row, 'position') != index + offset:
                container.reorder_child(row, index + offset)
        for remaining in previous.values():
            for row in remaining:
                row.destroy()
        return replacement

    def review_occurrence(self, row_data):
        """Open an anchored review dialog for one specific occurrence key (never the general log)."""
        event = row_data.get('event')
        appt = (event or {}).get('appointment')
        if not event or not appt:
            self._open_review()
            return
        decision = appt.get('decision', '')
        status_text = 'Reminder held' if decision == 'held' else ('Reminder missed' if decision == 'missed' else 'Needs review')
        secs_left = max(0, int(row_data.get('seconds_left') or 0))
        mins_left = secs_left // 60
        is_current = row_data.get('timing') == 'current' or row_data.get('is_current')
        row_day = self.day
        dialog = Gtk.Dialog(title='Review booking', transient_for=self.win, flags=Gtk.DialogFlags.MODAL)
        dialog.add_button('Close', Gtk.ResponseType.CANCEL)
        body = dialog.get_content_area()
        body.set_spacing(10)
        body.set_margin_start(16)
        body.set_margin_end(16)
        body.set_margin_top(14)
        body.set_margin_bottom(10)
        body.add(label(row_data['title'], 'fd-section'))
        body.add(label(f"{row_data['start_text']}–{row_data['end_text']} · {status_text}", 'fd-muted'))
        actions = Gtk.Box(spacing=8)
        if is_current and mins_left >= 1 and not row_data.get('continued') and not self.app.state:
            start_btn = button(f'Start remaining ({mins_left} min)', None, 'suggested-action')
            def do_start(_b):
                dialog.response(Gtk.ResponseType.CLOSE)
                self.act(event, 'requested', day=row_day, allow_review=True, minutes=mins_left)
            start_btn.connect('clicked', do_start)
            actions.pack_start(start_btn, False, False, 0)
        if row_data.get('movable') and not row_data.get('continued'):
            move_btn = button('Move…', None)
            def do_move(_b):
                dialog.response(Gtk.ResponseType.CLOSE)
                self.move(event, day=row_day)
            move_btn.connect('clicked', do_move)
            actions.pack_start(move_btn, False, False, 0)
        if not row_data.get('continued'):
            skip_btn = button('Skip occurrence', None)
            def do_skip(_b):
                dialog.response(Gtk.ResponseType.CLOSE)
                self.act(event, 'skipped', day=row_day)
            skip_btn.connect('clicked', do_skip)
            actions.pack_start(skip_btn, False, False, 0)
        body.add(actions)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def _open_review(self):
        self.win.notebook.set_current_page(0)
        if hasattr(self.win, 'log_expand'):
            self.win.log_expand.set_expanded(True)
            self.win.log_expand.grab_focus()

    def row(self, row_data, now):
        start, end, kind = row_data['start'], row_data['end'], row_data['kind']
        current = row_data.get('is_current', start <= now < end)
        row_day = self.day
        row = Gtk.Box(spacing=12)
        row.get_style_context().add_class('fd-day-gap' if kind == 'gap' else 'fd-day-item')
        if current:
            row.get_style_context().add_class('fd-day-current')
        clock = stack(2)
        clock.get_style_context().add_class('fd-day-time')
        clock.set_size_request(68, -1)
        clock.set_valign(Gtk.Align.START)
        start_lbl = Gtk.Label(label=row_data['start_text'], xalign=0)
        start_lbl.get_style_context().add_class('fd-goal-line')
        end_lbl = Gtk.Label(label=row_data['end_text'], xalign=0)
        end_lbl.get_style_context().add_class('fd-muted')
        clock.add(start_lbl)
        clock.add(end_lbl)
        if current and kind != 'gap':
            now_badge = Gtk.Label(label='Now', xalign=0)
            now_badge.get_style_context().add_class('fd-goal-line')
            clock.add(now_badge)
        row.pack_start(clock, False, False, 0)
        text = stack(3)
        row.pack_start(text, True, True, 0)
        if kind == 'gap':
            size = int((end-start).total_seconds()//60)
            text.add(label(f'Open · {short_minutes(size)}'))
            row.add(button('+ Plan', lambda: self.edit(start=start, size=size), 'fd-mini'))
            return row
        event = row_data['event']
        block, appt, slot = event.get('block'), event.get('appointment'), event.get('slot')
        title = label(row_data['title'], 'fd-item-title')
        title.set_tooltip_text(row_data['title'])
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        text.add(title)
        meta = []
        meta.extend(row_data['boundary_notes'])
        if row_data['conflict']:
            meta.append(row_data.get('conflict_text') or 'Overlaps')
        if row_data.get('planner_owned'):
            meta.append('Connected planner')
        if kind == 'class':
            occ = event['occurrence']
            if row_data.get('travel_text'):
                meta.append(row_data['travel_text'])
            meta.extend([row_data['label'], occ['kind'], occ['room']])
            if row_data['leave_by'] is not None:
                meta.append(f"Leave by {row_data['leave_by']:%H:%M}")
            row.add(button('Classes', lambda: self.show_classes(start.date()), 'fd-mini'))
        elif kind in ('meal', 'sleep'):
            if kind == 'sleep' and row_data['label'] != row_data['title']:
                meta.append(row_data['label'])
            meta.append('Quiet time')
            if kind == 'sleep' and event['owner'] < self.day:
                meta.append(f"Wake up at {end:%H:%M}")
            target = event.get('owner', self.day) if kind == 'meal' else self.day
            row.add(button('Edit', lambda: routine_ui.edit(self.win, target, just_day=bool(self.app.cfg.get('routine'))),
                           'fd-mini'))
        elif kind == 'live':
            meta.append(row_data['label'])
            row.add(button('Timer', lambda: self.win.notebook.set_current_page(0), 'fd-mini'))
        elif kind == 'logged':
            meta.append(row_data['label'])
            if event.get('status') == 'active':
                meta.append('Active attempt so far')
        elif kind == 'focus':
            source = appt or slot
            mode = source.get('profile', self.app.cfg['profile'])
            meta.append(row_data['label'])
            if not appt:
                meta.append(row_data['mode_label'])
            elif row_data['needs_review']:
                meta.append('Reminder held' if appt['decision'] == 'held' else 'Reminder missed')
                if current:
                    meta.append('Not started')
            elif row_data.get('timing') == 'elapsed':
                meta.append('Not started')
            elif appt['decision'] == 'snoozed':
                meta.append('Snoozed')
            meta.extend([f"{row_data['duration_minutes']} min",
                         'Closed work' if mode == 'closed' else 'Research'])
            if row_data.get('goal_name'):
                meta.append('Goal · ' + row_data['goal_name'])
            if row_data['needs_review']:
                row.add(button('Review', lambda rd=row_data: self.review_occurrence(rd), 'fd-mini'))
            elif current and row_data['can_start']:
                rem_mins = agenda.remaining_booking_minutes(event, now, cfg_minutes=self.app.cfg['minutes'])
                if rem_mins >= 1:
                    row.add(button(f'Start {rem_mins} min',
                                   lambda m=rem_mins: self.act(event, 'requested', day=row_day, minutes=m),
                                   'fd-pill-active'))
                elif row_data.get('movable') and not row_data['continued']:
                    row.add(button('Move…', lambda: self.move(event, day=row_day), 'fd-mini'))
            elif not current and row_data.get('movable') and start.date() >= now.date() and not row_data['continued']:
                row.add(button('Move…', lambda: self.move(event, day=row_day), 'fd-mini'))
            elif row_data['can_start']:
                row.add(button(f"Start {row_data['duration_minutes']} min",
                               lambda m=row_data['duration_minutes']: self.act(event, 'requested', day=row_day, minutes=m),
                               'fd-pill-active'))
        else:
            meta.append(row_data['label'])
        if block and block['weekdays']:
            meta.append('Daily' if len(block['weekdays']) == 7 else 'Repeats')
        elif slot:
            meta.append('Repeats')
        details = ' · '.join(dict.fromkeys(part for part in meta if part and part != row_data['title']))
        if details:
            text.add(label(details, 'fd-badge-warn' if row_data['conflict'] else 'fd-muted'))
        actions = []
        if row_data['continued'] and kind in ('focus', 'fixed', 'break'):
            orig_day = (row_data.get('raw_start') or (start - dt.timedelta(days=1))).date()
            offset = (orig_day - self.day).days
            row.add(button('Open original day', lambda o=offset: self.navigate(o), 'fd-mini'))
        if start.date() >= now.date() and not row_data['continued']:
            movable = bool(row_data.get('movable'))
            has_primary_move = bool(kind == 'focus' and not row_data['needs_review'] and not current and movable)
            if block:
                repeating = bool(block['weekdays'])
                if kind == 'focus' and not current and row_data['can_start']:
                    actions.append((f"Start early · {row_data['duration_minutes']} min",
                                    lambda: self.act(event, 'requested', day=row_day)))
                if repeating:
                    actions.append(('Edit this day only', lambda: self.edit(block=block, single=True)))
                if movable and not has_primary_move:
                    actions.append(('Move…', lambda: self.move(event, day=row_day)))
                actions.append(('Edit future repeats' if repeating else 'Edit', lambda: self.edit(block=block)))
                if repeating:
                    actions.append(('Skip this occurrence', lambda: self.remove(block, start.date(), False)))
                actions.append(('End from this day' if repeating else 'Remove',
                                lambda: self.remove(block, start.date(), True)))
            elif kind == 'focus':
                if not current and row_data['can_start']:
                    actions.append((f"Start early · {row_data['duration_minutes']} min",
                                    lambda: self.act(event, 'requested', day=row_day)))
                if appt and '/' not in appt['key']:
                    actions.append(('Reschedule…', lambda: self.reschedule(event, day=row_day)))
                    if movable and not has_primary_move:
                        actions.append(('Move…', lambda: self.move(event, day=row_day)))
                actions.append(('Skip this occurrence', lambda: self.act(event, 'skipped', day=row_day)))
        if actions:
            row.add(action_menu('•••', actions, description=f"Options for {row_data['title']}"))
        return row

    def _jump_to_day(self, target_day):
        self.win.notebook.set_current_page(9)
        self.selected = None if target_day == dt.date.today() else target_day
        self.refresh()

    def _stale(self, message='Check the updated times before continuing.'):
        self.refresh()
        self.win.feedback('Plan changed', message)

    def _live_event(self, event, now, day=None):
        target_day = day if day is not None else self.day
        return agenda.validate_live_event(self.db, event, target_day, self.app.cfg, now, self.app.state)

    def move(self, event, *, day=None):
        now = dt.datetime.now()
        target_day = day if day is not None else event['start'].date()
        if target_day != self.day:
            self.selected = None if target_day == dt.date.today() else target_day
            self.refresh()
        live = self._live_event(event, now, day=target_day)
        if not live:
            self._stale()
            return
        options = agenda.move_options(self.db, self.app.cfg, self.app.state, live, now)
        duration = live['until'] - live['start']
        minutes = int(duration.total_seconds() // 60)
        origin = live['start'].date()
        dlg = Gtk.Dialog(title='Move time', transient_for=self.win, modal=True)
        dlg.set_default_size(400, -1)
        dlg.add_button('Cancel', Gtk.ResponseType.CANCEL)
        manual = dlg.add_button('Choose manually…', Gtk.ResponseType.APPLY)
        area = stack(8)
        area.set_border_width(16)
        wrap_dialog_content(dlg, area)
        area.add(label(f"{live['title']} · {short_minutes(minutes)}", 'fd-goal-line'))
        if options and options[0].date() > origin:
            prompt = f'No {short_minutes(minutes)} opening on {origin:%a %d %b}. Choose a time on {options[0]:%a %d %b}:'
        elif options:
            prompt = f'Choose a {short_minutes(minutes)} opening on {origin:%a %d %b}:'
        else:
            prompt = f'No {short_minutes(minutes)} opening in the next 7 days. Choose a time manually or cancel.'
        area.add(label(prompt))
        first = None
        for index, choice in enumerate(options):
            end = choice + duration
            end_text = '24:00' if end.date() > choice.date() else f'{end:%H:%M}'
            btn = button(f'{choice:%a %d %b · %H:%M}–{end_text}', lambda i=index + 1: dlg.response(i),
                         'fd-pill-active' if index == 0 else 'fd-pill')
            btn.get_child().set_xalign(0)
            area.add(btn)
            if first is None:
                first = btn
        dlg.show_all()
        (first or manual).grab_focus()
        try:
            response = dlg.run()
        finally:
            dlg.destroy()
        if 1 <= response <= len(options):
            suggested = options[response - 1]
        elif response == Gtk.ResponseType.APPLY:
            suggested = None
        else:
            return
        self.reschedule(live, suggested, day=target_day)

    def reschedule(self, event, suggested=None, *, day=None):
        # The reminder may have changed while the menu or time chooser was open.
        target_day = day if day is not None else event['start'].date()
        live = self._live_event(event, dt.datetime.now(), day=target_day)
        if not live:
            self._stale('This booking changed. Review the new time.')
            return
        if live.get('block'):
            self.edit(block=live['block'], single=True, start=suggested, moving=live)
        else:
            item = worklog.get(self.db, live['appointment']['work_id'])
            if not item:
                self._stale('This booking changed. Review the new time.')
                return
            saved = self.win._reminder_dialog(item, suggested=suggested)
            if saved:
                if saved.date() != self.day:
                    self.navigate((saved.date() - self.day).days)
                self.win.feedback(
                    'Reminder saved',
                    f'{saved:%a %d %b · %H:%M}',
                    action_label='View day',
                    action=lambda d=saved.date(): self._jump_to_day(d),
                )

    def show_classes(self, day):
        today = dt.date.today()
        page = self.win.timetable_page
        page.week_offset = ((day-today).days + today.weekday()) // 7
        self.win.notebook.set_current_page(6)
        page.refresh()

    def act(self, event, decision, *, day=None, allow_review=False, minutes=None):
        target_day = day if day is not None else event['start'].date()
        if hasattr(self.app, 'act_on_event'):
            ok, reason = self.app.act_on_event(
                event, target_day, decision, allow_review=allow_review, minutes=minutes,
            )
        else:
            live, reason = agenda.validate_schedule_action(
                self.db, event, target_day, decision, self.app.cfg, dt.datetime.now(), self.app.state,
                starting=bool(getattr(self.app, 'starting', False)),
                allow_review=allow_review,
            )
            ok = bool(live)
            if ok:
                self.app.schedule_action(agenda.event_key(live), decision, live.get('slot'), minutes=minutes)
        if ok:
            return True
        if reason == 'busy':
            self.refresh()
            self.win.feedback('Finish or pause first', 'A timer or queued start is already active.')
        elif reason == 'needs_review':
            self.refresh()
            now_dt = dt.datetime.now()
            proj = agenda.project_event(event, target_day, self.app.cfg, now_dt, state=self.app.state)
            self.review_occurrence(proj)
        else:
            self._stale()
        return False

    def remove(self, block, day, series):
        def apply():
            with self.db:
                agenda.remove_block(self.db, block['id'], day, series=series)
        self.win.reversible('Plan updated', ('day_blocks', 'day_skips', 'appointments'), apply)

    def edit(self, *, start=None, size=None, block=None, single=False, moving=None):
        now, original = dt.datetime.now(), self.day
        if block:
            start = start or agenda.at(self.day, block['clock'])
        elif not start:
            if self.gaps:
                start = self.gaps[0][0]
                size = int((self.gaps[0][1]-start).total_seconds()//60)
            elif self.day <= now.date():
                start = (now + dt.timedelta(minutes=5 - now.minute % 5)).replace(second=0, microsecond=0)
                if self.app.cfg.get('routine'):
                    tomorrow = start.date() + routines.DAY
                    start = routines.awake(tomorrow, routines.profile(self.app.cfg['routine'], tomorrow))[0]
                elif start.hour >= 22:
                    start = agenda.at(start.date() + dt.timedelta(days=1), '08:00')
            else:
                start = agenda.at(self.day, '09:00')
        heading = 'Edit this day only' if single else 'Edit plan' if block else 'Plan time'
        dialog = Gtk.Dialog(title=heading, transient_for=self.win, modal=True)
        dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
        save_btn = dialog.add_button('Save plan', Gtk.ResponseType.OK)
        save_btn.get_style_context().add_class('suggested-action')
        dialog.set_default_response(Gtk.ResponseType.OK)
        area = stack(10)
        area.set_border_width(16)
        wrap_dialog_content(dialog, area)
        task_choices = agenda.plan_task_choices(self.db) if not block else []
        tasks = {w['id']: w for w in task_choices}
        pending_snapshots = {w['id']: w.get('pending') for w in task_choices}
        if block:
            mode_entries = [('focus', 'Focus task · reminder only'),
                            ('fixed', 'Fixed commitment · no timer'),
                            ('break', 'Break · no timer')]
            default_mode = block['kind']
        else:
            mode_entries = []
            if task_choices:
                mode_entries.append(('existing', 'Existing task'))
            mode_entries.extend([
                ('focus', 'New task · reminder only'),
                ('fixed', 'Fixed commitment · no timer'),
                ('break', 'Break · no timer'),
            ])
            default_mode = 'existing' if (size is not None and task_choices) else 'focus'
        kind = options(mode_entries, default_mode)
        area.add(kind)
        title = Gtk.Entry(placeholder_text='e.g. CP practice, lab meeting or snacks', activates_default=True)
        title.set_text(block['title'] if block else '')
        area.add(title)
        def task_caption(w):
            base = ' · '.join(filter(None, (f"#{w['id']}", w['course_code'], w['task'], w['action'])))[:50]
            pend = pending_snapshots.get(w['id'])
            if pend:
                when_p = dt.datetime.fromtimestamp(pend['due'])
                return f'{base} (booked {when_p:%d %b %H:%M})'
            return base
        link = options([(str(w['id']), task_caption(w)) for w in task_choices],
                       str(task_choices[0]['id']) if task_choices else '0')
        area.add(link)
        booking_note = label('', 'fd-goal-line')
        area.add(booking_note)
        date = DatePicker(start.date().isoformat())
        clock = TimePicker(start.strftime('%H:%M'))
        length = Gtk.SpinButton.new_with_range(1, 1440, 5)
        length.set_value(block['minutes'] if block else min(size or 1440, self.win.selected_minutes))
        line = Gtk.Box(spacing=8)
        for w in (date, clock, length, Gtk.Label(label='min')):
            line.add(w)
        area.add(line)
        pattern = block['weekdays'] if block and not single else ''
        repeat = options([('once', 'Once'), ('daily', 'Every day'), ('weekdays', 'Weekdays'),
                          ('custom', 'Choose weekdays')], {'': 'once', '0123456': 'daily', '01234': 'weekdays'}.get(pattern, 'custom'))
        area.add(repeat)
        days = Gtk.Box(spacing=3, homogeneous=True)
        checks = []
        for i, name in enumerate(('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')):
            chk = Gtk.ToggleButton(label=name)
            chk.set_active(str(i) in block['weekdays'] if block else i == start.weekday())
            checks.append(chk)
            days.add(chk)
        area.add(days)
        profile = options([('research', 'Research'), ('closed', 'Closed work')],
                          block['profile'] if block else self.win.selected_profile)
        area.add(profile)
        active_goals = {g['id']: g for g in goals.all_goals(self.db) if goals.current(g, self.day)}
        goal = options([('0', 'Link to goal (optional)')] +
                       [(str(gid), 'Goal · ' + g['name'][:44]) for gid, g in active_goals.items()],
                       str((block or {}).get('goal_id') or 0))
        area.add(goal)
        hint = label('')
        area.add(hint)
        error = label('', 'fd-badge-warn')
        area.add(error)
        suggestions_box = stack(4)
        area.add(suggestions_box)

        def clear_suggestions():
            for child in suggestions_box.get_children():
                child.destroy()
            suggestions_box.hide()

        def show_suggestions(suggested_times, mins):
            clear_suggestions()
            if not suggested_times:
                return
            suggestions_box.add(label('Suggested openings:', 'fd-muted'))
            for choice in suggested_times:
                end_opt = choice + dt.timedelta(minutes=mins)
                end_text = '24:00' if end_opt.date() > choice.date() else f'{end_opt:%H:%M}'

                def apply_choice(c=choice):
                    date.set_text(c.date().isoformat())
                    clock.set_text(c.strftime('%H:%M'))
                    error.set_text('')
                    clear_suggestions()

                btn = button(f'{choice:%a %d %b · %H:%M}–{end_text}', apply_choice, 'fd-pill')
                btn.get_child().set_xalign(0)
                suggestions_box.add(btn)
            suggestions_box.show_all()

        def selected_existing():
            if block or kind.get_active_id() != 'existing':
                return None
            raw = link.get_active_id()
            return tasks.get(int(raw)) if raw and raw.isdigit() else None

        def sync(*_):
            raw_kind = kind.get_active_id()
            existing = raw_kind == 'existing'
            focus = raw_kind in ('focus', 'existing')
            once = existing or repeat.get_active_id() == 'once'
            repeat.set_visible(not single and not existing)
            days.set_visible(not existing and repeat.get_active_id() == 'custom')
            link.set_visible(existing and bool(tasks))
            linked = selected_existing()
            title.set_visible(not existing)
            profile.set_visible(raw_kind == 'focus')
            goal.set_visible(raw_kind == 'focus' and bool(active_goals))
            booking_note.hide()
            save_btn.set_label('Save plan')
            if linked:
                pend = pending_snapshots.get(linked['id'])
                mode = 'Closed work' if linked['profile'] == 'closed' else 'Research'
                if pend:
                    p_start = dt.datetime.fromtimestamp(pend['due'])
                    p_mins = pend['minutes'] or self.app.cfg['minutes']
                    p_range = agenda.format_clock_range(p_start, p_start + dt.timedelta(minutes=p_mins),
                                                        today=dt.date.today(), include_day=False)
                    if '/' in pend['key']:
                        booking_note.set_text(
                            f'Repeating/routine booking on {p_start:%a %d %b} · {p_range} · edit it on Day instead.')
                        save_btn.set_label('Save plan')
                    else:
                        booking_note.set_text(f'Currently booked {p_start:%a %d %b} · {p_range} · {p_mins} min')
                        save_btn.set_label('Move existing reminder')
                    booking_note.show()
                hint.set_text(f"{mode} · {linked['action'] or linked['task']}")
            elif goal.get_visible() and goal.get_active_id() != '0':
                hint.set_text('Counts toward this goal. Replaces its reminder on planned days and stays quiet once met.')
            elif focus:
                hint.set_text('Reminds you at the start. Choose when to turn on protection.')
            else:
                hint.set_text('Reserves time in Next Up and Study plan. No timer or alert.')
            error.set_text('')
            clear_suggestions()

        for control in (kind, repeat, link, goal):
            control.connect('changed', sync)
        dialog.show_all()
        sync()
        (link if kind.get_active_id() == 'existing' else title).grab_focus()
        confirmed = None
        try:
            while dialog.run() == Gtk.ResponseType.OK:
                try:
                    day = dt.date.fromisoformat(date.get_text())
                    if day.year > 9998:
                        raise ValueError('Choose a date before 9999.')
                    try:
                        dt.datetime.strptime(clock.get_text(), '%H:%M')
                    except ValueError:
                        raise ValueError('Enter a start time such as 09:30.') from None
                    when = agenda.at(day, clock.get_text())
                    minutes = length.get_value_as_int()
                    end = when + dt.timedelta(minutes=minutes)
                    raw_kind = kind.get_active_id()
                    linked = selected_existing()
                    category = 'focus' if raw_kind in ('focus', 'existing') else raw_kind
                    key = 'once' if raw_kind == 'existing' else repeat.get_active_id()
                    weekdays = {'daily': list(range(7)), 'weekdays': list(range(5)),
                                'once': [], 'custom': [i for i, c in enumerate(checks) if c.get_active()]}[key]
                    gid = (int(goal.get_active_id() or 0) or None) if goal.get_visible() else None
                    name = linked['task'] if linked else title.get_text().strip()
                    if gid and not name:
                        name = active_goals[gid]['name']
                    mode = linked['profile'] if linked else profile.get_active_id()
                    if not name:
                        raise ValueError('Enter a name for this time.')
                    if day < dt.date.today() or (block and day < original):
                        raise ValueError('Choose this day or a later date.')
                    if key != 'once' and not weekdays:
                        raise ValueError('Choose at least one weekday.')
                    if weekdays:
                        if category == 'focus' and when <= dt.datetime.now():
                            day += dt.timedelta(days=1)
                        day += dt.timedelta(days=min((d - day.weekday()) % 7 for d in weekdays))
                        date.set_text(day.isoformat())
                        when = agenda.at(day, clock.get_text())
                        end = when + dt.timedelta(minutes=minutes)
                    if category == 'focus' and when <= dt.datetime.now():
                        raise ValueError('Choose a future time for a reminder.')
                    if category == 'focus' and minutes > 360:
                        raise ValueError('Focus timers can last up to 360 minutes.')
                    old_pending = None
                    if linked:
                        if not self.app._eligible_work(linked['id']):
                            raise ValueError('This booking changed. Review the new time.')
                        old_pending = pending_snapshots.get(linked['id'])
                        cur_pending = worklog.pending_for(self.db, linked['id'])
                        if cur_pending != old_pending:
                            pending_snapshots[linked['id']] = cur_pending
                            sync()
                            error.set_text('This booking changed. Review the new time.')
                            continue
                        if old_pending and '/' in old_pending['key']:
                            raise ValueError('Repeating/routine bookings must be edited on Day to keep the series intact.')
                    fit = agenda.gap_fit_suggestions(
                        self.db, self.app.cfg, self.app.state, when, minutes,
                        weekdays=weekdays,
                        ignore_block=block and block['id'],
                        single_day=original if single else None,
                        goal_id=gid,
                        ignore_key=old_pending['key'] if old_pending else None,
                    )
                    if not fit['fits']:
                        conflict = fit['conflict']
                        signature = (when, minutes, name, category, tuple(weekdays), conflict['title'], conflict['start'])
                        if confirmed != signature:
                            confirmed = signature
                            note = ''
                            if category == 'focus' and conflict['kind'] in ('sleep', 'meal', 'fixed', 'break', 'class'):
                                note = 'Reminders during quiet time stay in the log. '
                            error.set_text(f"{fit['conflict_text']}. "
                                           f'{note}Adjust the time, pick an opening below, or save again to keep both.')
                            show_suggestions(fit['options'], minutes)
                            continue
                    if moving and not self._live_event(moving, dt.datetime.now()):
                        self._stale('This booking changed. Review the new time.')
                        return
                    with self.db:
                        if block:
                            agenda.remove_block(self.db, block['id'], original, series=not single)
                        if category == 'focus' and not weekdays and not gid:
                            wid = linked['id'] if linked else worklog.create(self.db, name, mode, source='plan')
                            auto = bool(old_pending['automatic']) if old_pending else False
                            worklog.book(self.db, wid, int(when.timestamp()), auto, minutes=minutes, commit=False)
                        else:
                            agenda.save_block(self.db, day, name, clock.get_text(), minutes, category, weekdays, mode, gid, commit=False)
                    self.selected = day if day != dt.date.today() else None
                    self.win.refresh_all()
                    title_msg = 'Reminder moved' if old_pending else 'Plan saved'
                    self.win.feedback(
                        title_msg,
                        f'{day:%a %d %b} · {when:%H:%M}–{end:%H:%M}',
                        action_label='View day',
                        action=lambda d=day: self._jump_to_day(d),
                    )
                    return
                except (ValueError, OverflowError) as exc:
                    error.set_text(str(exc) if 'isoformat' not in str(exc) else 'Check the date and start time.')
        finally:
            dialog.destroy()
