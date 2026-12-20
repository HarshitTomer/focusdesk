"""Goal cards, progress and editing. Timers and manual work use the same work log."""
import datetime as dt
import time

from gi.repository import Gdk, GLib, Gtk, Pango

import goals
import worklog
from core import format_duration
from date_time_ui import DatePicker, TimePicker


def on_layout(widget, apply):
    """Change child layout after GTK finishes allocating the current frame."""
    pending = None

    def update():
        nonlocal pending
        pending = None
        apply(widget, widget.get_allocated_width())
        return GLib.SOURCE_REMOVE

    def schedule(*_):
        nonlocal pending
        if pending is None:
            pending = GLib.idle_add(update)

    def cancel(*_):
        nonlocal pending
        if pending is not None:
            GLib.source_remove(pending)
            pending = None

    widget.connect('size-allocate', schedule)
    widget.connect('destroy', cancel)


class PageContent(Gtk.Box):
    """Center wide pages without making the gutters part of GTK's minimum width."""
    MAX_WIDTH = 1080

    def __init__(self, spacing=12):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
        self.set_border_width(18)

    def do_get_preferred_height_for_width(self, width):
        return Gtk.Box.do_get_preferred_height_for_width(self, min(width, self.MAX_WIDTH))

    def do_size_allocate(self, allocation):
        if allocation.width > self.MAX_WIDTH:
            allocation = allocation.copy()
            allocation.x += (allocation.width - self.MAX_WIDTH) // 2
            allocation.width = self.MAX_WIDTH
        Gtk.Box.do_size_allocate(self, allocation)


def wrap_dialog_content(dialog, widget, max_height=580):
    # A wrapped label can have a minimum width of one character. Give the
    # viewport a readable width before GTK measures its height for that width.
    width_limit, limit = 760, max_height
    display = Gdk.Display.get_default()
    if display is not None:
        win = dialog.get_transient_for()
        gdk_win = win.get_window() if win is not None else None
        monitor = (
            display.get_monitor_at_window(gdk_win)
            if gdk_win is not None
            else display.get_primary_monitor() or (display.get_monitor(0) if display.get_n_monitors() > 0 else None)
        )
        if monitor is not None:
            geom = monitor.get_workarea()
            if geom.width > 0:
                width_limit = min(width_limit, max(200, geom.width - 64))
            if geom.height > 0:
                limit = min(limit, max(100, geom.height - 180))
    width, _ = dialog.get_default_size()
    width = min(width_limit, width if width > 0 else 540)
    dialog.set_default_size(-1, -1)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_width(width)
    scroll.set_max_content_width(width_limit)
    scroll.set_propagate_natural_width(True)
    scroll.set_overlay_scrolling(False)
    widget.set_hexpand(True)
    scroll.set_shadow_type(Gtk.ShadowType.NONE)
    scroll.set_propagate_natural_height(True)
    scroll.set_max_content_height(limit)
    scroll.add(widget)
    dialog.get_content_area().pack_start(scroll, True, True, 0)
    return scroll


def label(text, style='fd-muted'):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    widget.get_style_context().add_class(style)
    return widget


def button(text, callback, style='fd-plain'):
    widget = Gtk.Button(label=text, valign=Gtk.Align.CENTER)
    widget.get_style_context().add_class(style)
    widget.connect('clicked', lambda *_: callback())
    return widget


def action_menu(caption, actions, *, description):
    """A keyboard-accessible list of secondary actions that closes before opening dialogs."""
    menu = Gtk.MenuButton(label=caption, valign=Gtk.Align.CENTER)
    menu.get_accessible().set_name(description)
    menu.set_tooltip_text(description)
    menu.get_style_context().add_class('fd-plain')
    popover = Gtk.Popover()
    menu.set_popover(popover)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=6)
    popover.add(box)

    def activate(callback):
        menu.set_active(False)
        callback()

    for name, callback in actions:
        item = button(name, lambda fn=callback: activate(fn))
        item.get_child().set_xalign(0)
        box.add(item)
    box.show_all()
    return menu


def goal_id(combo):
    return int(combo.get_active_id() or 0) or None


def choices(combo, db, selected):
    options = [(str(g['id']), g['name']) for g in goals.all_goals(db)
               if goals.current(g, dt.date.today()) or g['id'] == selected]
    combo.remove_all()
    combo.append('0', 'No goal')
    for gid, name in options:
        combo.append(gid, name if len(name) <= 26 else name[:25] + '…')
    if not combo.set_active_id(str(selected or 0)):
        combo.set_active(0)
    combo.set_visible(bool(options))


def duration(value):
    return format_duration(value) if value else '0m'


def remaining(g):
    if g['met']:
        return 'Target met'
    diff = g['required'] - g['progress']
    when = 'today' if g['period'] == 'daily' else 'this week'
    amount = duration(((diff + 59) // 60) * 60) if g['unit'] == 'minutes' else f"{diff} result{'s' if diff != 1 else ''}"
    return f'{amount} left {when}'


def next_goal(reports):
    candidates = [g for g in reports if g['due'] and not g['met']]
    return min(candidates, key=lambda g: (g['reminder'] or '24:00', g['period'] != 'daily',
                                          g['progress'] / g['required']), default=None)


class GoalsPage(Gtk.ScrolledWindow):
    def __init__(self, window):
        super().__init__()
        self.win = window
        self.app = window.app
        self.db = self.app.db
        self.last_update = 0
        self.show_archived = False
        self.show_templates = False
        self.expanded = set()
        self.box = PageContent()
        self.add(self.box)
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

    def refresh(self):
        self.last_update = time.time()
        for child in self.box.get_children():
            child.destroy()
        try:
            reports = goals.reports(self.db)
            active = [g for g in reports if g['current']]
            past = [g for g in reports if not g['current']]
            next_tasks = goals.next_linked_tasks(self.db, [g['id'] for g in active])
        except Exception as exc:
            err = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            err.get_style_context().add_class('fd-error-card')
            err.add(label(f'Could not load goals: {exc}', 'fd-error'))
            err.pack_start(button('Retry', self.refresh, 'fd-pill'), False, False, 0)
            self.box.pack_start(err, False, False, 0)
            self.box.show_all()
            return
        top = Gtk.Box(spacing=8)
        top.pack_start(label('Goals', 'fd-title'), True, True, 0)
        if past:
            top.pack_start(button('Active goals' if self.show_archived else f'Past goals  ·  {len(past)}',
                                  self._toggle_past), False, False, 0)
        else:
            self.show_archived = False
        if active and not self.show_archived:
            caption = 'Hide templates' if self.show_templates else 'Templates'
            top.pack_start(button(caption, self._toggle_templates), False, False, 0)
        top.pack_end(button('+ New goal', self.edit, 'suggested-action'), False, False, 0)
        self.box.pack_start(top, False, False, 0)
        if (not active or self.show_templates) and not self.show_archived:
            intro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            intro.get_style_context().add_class('fd-card')
            intro.add(label('Goal templates', 'fd-section'))
            intro.add(label('Adjust the target and days before saving.'))
            for title, name, period, unit, target, action in (
                ('CP practice   ·   30 min daily', 'CP practice', 'daily', 'minutes', 30, 'Open one problem and write a brute-force solution'),
                ('Semester course   ·   3 hours weekly', '', 'weekly', 'minutes', 180, 'Open the last lecture and solve one example'),
                ('Daily habit   ·   1 result', '', 'daily', 'results', 1, ''),
            ):
                template = dict(name=name, period=period, unit=unit, target=target, action=action)
                intro.add(button(title, lambda t=template: self.edit(t), 'fd-template'))
            self.box.pack_start(intro, False, False, 0)
        if len(active) > 1 and not self.show_archived:
            first = next_goal(active)
            caption = (f"Up next   ·   {first['name']}   ·   {remaining(first)}" if first else
                       'No targets left for today. Extra work still counts.')
            self.box.pack_start(label(caption, 'fd-summary'), False, False, 0)
        for g in (past if self.show_archived else active):
            self.box.pack_start(self.card(g, next_task=next_tasks.get(g['id'])), False, False, 0)
        self.box.show_all()

    def _toggle_past(self):
        self.show_archived = not self.show_archived
        self.refresh()

    def _toggle_templates(self):
        self.show_templates = not self.show_templates
        self.refresh()

    def card(self, g, next_task=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.get_style_context().add_class('fd-card')
        top = Gtk.Box(spacing=8)
        buttons = Gtk.Box(spacing=8)
        top.pack_start(label(g['name'], 'fd-section'), True, True, 0)
        if g['current']:
            actions = [
                ('Edit goal', lambda: self.edit(g)),
            ]
            buttons.pack_end(action_menu('…', actions, description=f"Actions for {g['name']}"), False, False, 0)
            log_btn = button('Log work', lambda: self.win._work_dialog(goal=g), 'fd-mini')
            log_btn.get_accessible().set_name(f"Log work for {g['name']}")
            buttons.pack_end(log_btn, False, False, 0)
            if not self.app.state:
                can_finish = g['unit'] == 'results' and not g['met']
                if can_finish:
                    done_btn = button('Mark done', lambda: self.check_in(g), 'fd-pill-active')
                    done_btn.get_accessible().set_name(f"Mark goal {g['name']} done")
                    buttons.pack_end(done_btn, False, False, 0)
                start_btn = button('Start 10 min', lambda: self.win.start_goal(g),
                                   'fd-plain' if can_finish else 'fd-pill-active')
                start_btn.get_accessible().set_name(f"Start 10 min for {g['name']}")
                buttons.pack_end(start_btn, False, False, 0)
        else:
            edit_btn = button('Edit', lambda: self.edit(g))
            edit_btn.get_accessible().set_name(f"Edit goal {g['name']}")
            buttons.pack_end(edit_btn, False, False, 0)
        top.add(buttons)
        on_layout(top, lambda w, width: w.set_orientation(
            Gtk.Orientation.VERTICAL if width < 760 else Gtk.Orientation.HORIZONTAL))
        box.pack_start(top, False, False, 0)
        daily = g['period'] == 'daily'
        result_unit = 'result' if g['target'] == 1 else 'results'
        target = (f"{duration(g['progress'])} of {duration(g['required'])}" if g['unit'] == 'minutes'
                  else f"{g['progress']} of {g['target']} {result_unit}")
        status = remaining(g) if g['due'] or g['met'] else 'Rest day'
        if not g['current']:
            status = 'Archived' if g['archived'] else 'Ended'
        schedule = 'Every day' if g['weekdays'] == '0123456' else ' '.join(
            ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[int(i)] for i in g['weekdays'])
        if g['reminder']:
            schedule += ('   ·   Auto ' if g['automatic'] else '   ·   Remind ') + g['reminder']
        if g['until_day']:
            schedule += '   ·   Until ' + g['until_day']
        progress = Gtk.Box(spacing=10)
        progress.pack_start(label(f"{g['period'].title()}   ·   {target}", 'fd-goal-line'), True, True, 0)
        badge = label(status, 'fd-badge')
        if g['met']:
            badge.get_style_context().add_class('fd-badge-break')
        progress.pack_end(badge, False, False, 0)
        box.add(progress)
        bar = Gtk.ProgressBar(fraction=min(1, g['progress'] / g['required']))
        if g['met']:
            bar.get_style_context().add_class('fd-met')
        box.add(bar)
        grid = Gtk.Box(spacing=6, homogeneous=True)
        for d in g['week_days']:
            day = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            day.get_style_context().add_class('fd-day')
            if d['met']:
                day.get_style_context().add_class('fd-day-met')
            value = duration(d['seconds']) if g['unit'] == 'minutes' else str(d['done'])
            day.add(Gtk.Label(label=d['day'].strftime('%a %d')))
            day.add(Gtk.Label(label=value if d['due'] or d['seconds'] or d['done'] else '–'))
            day.set_tooltip_text(f"{d['day']}   ·   {duration(d['seconds'])}   ·   {d['done']} done")
            grid.pack_start(day, True, True, 0)
        box.add(grid)
        box.add(label(schedule))
        if next_task:
            task_row = Gtk.Box(spacing=8)
            task_row.get_style_context().add_class('fd-row')
            meta = f"Next task · {next_task['task']}"
            if next_task.get('next_due'):
                when = dt.datetime.fromtimestamp(next_task['next_due']).strftime('%a %d %b, %H:%M')
                meta += f' · Scheduled {when}'
            elif next_task.get('due_at'):
                when = dt.datetime.fromtimestamp(next_task['due_at']).strftime('%a %d %b')
                meta += f' · Due {when}'
            if (next_task.get('waiting_on') or '').strip():
                meta += f" · Waiting on {next_task['waiting_on']}"
            task_row.pack_start(label(meta, 'fd-goal-line'), True, True, 0)
            open_btn = button('Open task', lambda wid=next_task['id']: self.win.tasks_page.reveal_task(wid), 'fd-mini')
            open_btn.get_accessible().set_name(f"Open task {next_task['task']} for goal {g['name']}")
            task_row.pack_end(open_btn, False, False, 0)
            box.add(task_row)
        history = Gtk.Expander(label='History and unfinished work')
        history.connect('notify::expanded', self._history, g)
        box.add(history)
        if g['id'] in self.expanded:
            history.set_expanded(True)
        return box

    def check_in(self, goal):
        appt = goals.pending_today(self.db, goal['id'])
        if appt:
            self.win.complete_task(appt['work_id'])
            return

        def check_in():
            wid = worklog.create(self.db, goal['name'], 'research', source='manual log', goal_id=goal['id'])
            self.app.update_work(wid, outcome='Done')

        self.win.reversible('Goal checked in', {'work_items': ('goal_id=?', (goal['id'],))}, check_in)

    def _history(self, expander, _spec, goal):
        if not expander.get_expanded():
            self.expanded.discard(goal['id'])
            if expander.get_child():
                expander.get_child().destroy()
            return
        self.expanded.add(goal['id'])
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        content.add(label(f"Today {duration(goal['today'])}   ·   Week {duration(goal['week'])}   ·   "
                          f"Month {duration(goal['month'])}   ·   All time {duration(goal['total'])}   ·   "
                          f"{goal['done']} done"))
        if goal['period'] == 'daily' and goal['current']:
            due = [day for day in goal['week_days'] if day['due']]
            if due:
                content.add(label(f"{sum(day['met'] for day in due)}/{len(due)} days met"))
        content.add(label(f"All time   ·   Timer {duration(goal['total'] - goal['manual'])}   ·   Manual {duration(goal['manual'])}"))
        weeks = Gtk.Box(spacing=6, homogeneous=True)
        for week in goal['weeks']:
            title = week['start'].strftime('Week of %d %b')
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            column.add(label(title))
            column.add(label(f"{duration(week['seconds'])}   ·   {week['done']} done", 'fd-goal-line'))
            weeks.add(column)
        content.add(weeks)
        records = worklog.list_work(self.db, goal_id=goal['id'])
        log = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.win._render_work(log, records[:12], history=True)
        content.add(log)
        if len(records) > 12:
            def show_all():
                self.win._render_work(log, records, history=True)
                more.hide()
            more = button(f'Show all {len(records)} items', show_all)
            content.add(more)
        expander.add(content)
        content.show_all()

    def edit(self, item=None):
        item = item or {}
        gid = item.get('id')
        dlg = Gtk.Dialog(title='Edit goal' if gid else 'New goal', transient_for=self.win, modal=True)
        dlg.set_default_size(540, -1)
        if gid:
            dlg.add_button('Restore' if item['archived'] else 'Archive', 1)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save goal', Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        grid = Gtk.Grid(column_spacing=12, row_spacing=10, margin=18)
        wrap_dialog_content(dlg, grid)

        def field(row, title, widget):
            caption = label(title)
            caption.set_line_wrap(False)
            grid.attach(caption, 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
            return widget

        name = field(0, 'Goal', Gtk.Entry(text=item.get('name',''), placeholder_text='CP practice, CS 747…', max_length=70))
        name.set_hexpand(True)
        action = field(1, 'First step', Gtk.Entry(text=item.get('action',''), placeholder_text='One easy action to start'))
        line = Gtk.Box(spacing=6)
        amount = Gtk.SpinButton.new_with_range(1, 10080, 1)
        amount.set_value(item.get('target', 30))
        line.add(amount)
        unit, period = Gtk.ComboBoxText(), Gtk.ComboBoxText()
        for combo, opts, key in ((unit, [('minutes', 'min'), ('results', 'results')], 'unit'),
                                 (period, [('daily', 'per day'), ('weekly', 'per week')], 'period')):
            for code, title in opts:
                combo.append(code, title)
            combo.set_active_id(item.get(key, opts[0][0]))
            line.add(combo)
        field(2, 'Target', line)
        days = Gtk.Box(spacing=2, homogeneous=True)
        for i, day in enumerate(('Mo','Tu','We','Th','Fr','Sa','Su')):
            btn = Gtk.ToggleButton(label=day, active=str(i) in item.get('weekdays', '0123456'))
            btn.get_style_context().add_class('fd-mini')
            days.add(btn)
        field(3, 'Days', days)
        reminder = field(4, 'Reminder', TimePicker(item.get('reminder', ''), optional=True))
        auto = Gtk.CheckButton(label='Start 10 min of Research automatically', active=bool(item.get('automatic')))
        grid.attach(auto, 1, 5, 1, 1)
        end = field(6, 'End date', DatePicker(item.get('until_day', ''), optional=True))
        hint = label('Mark work Done to count a result.\nReminders stop when you meet the target.')
        hint.set_line_wrap(False)
        grid.attach(hint, 0, 7, 2, 1)
        error = label('')
        grid.attach(error, 0, 8, 2, 1)
        dlg.show_all()
        while True:
            response = dlg.run()
            if gid and response in (1, Gtk.ResponseType.OK):
                latest = goals.get(self.db, gid)
                if not latest or any(item.get(k) != v for k, v in latest.items()):
                    self.win.feedback('Goal changed', 'Reopen it to edit the latest version.')
                    break
            if response == 1 and gid:
                goals.archive(self.db, gid, not item['archived'])
                self.show_archived = False
                break
            if response != Gtk.ResponseType.OK:
                dlg.destroy()
                return
            try:
                goals.save(self.db, name.get_text(), period.get_active_id(), unit.get_active_id(),
                           amount.get_value_as_int(),
                           ''.join(str(i) for i,b in enumerate(days.get_children()) if b.get_active()),
                           action.get_text(), reminder.get_text(), auto.get_active(), end.get_text(), gid)
                self.show_templates = False
                if not gid:
                    self.show_archived = False
                break
            except ValueError as exc:
                error.set_text(str(exc))
        dlg.destroy()
        self.win.refresh_all()
