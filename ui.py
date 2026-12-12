"""GTK3 dashboard, rule editors, and anchored overlays for Focusdesk."""
import datetime as dt
import time
import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, GLib, Gdk, Gio

from core import (
    CONF,
    completed_sessions_today,
    event_counts,
    export_history,
    format_duration,
    friendly_app,
    guard,
    latest_idle_stretch,
    latest_note_for_task,
    list_park_items,
    list_subtasks,
    matches,
    metrics,
    recent_sessions,
    relabel_idle_stretch,
    seven_day_rhythm,
    slot_identifier,
    system_domains,
    task_suggestions,
    timeline_blocks,
)

APP_CSS = b"""
window, .fd-root {
    background-color: #111d1a;
    color: #ebf4ea;
}
label {
    color: #ebf4ea;
}
.fd-muted {
    color: #9cb5ab;
    font-size: 12px;
}
.fd-title {
    font-size: 20px;
    font-weight: 700;
    color: #ebf4ea;
}
.fd-section {
    font-size: 14px;
    font-weight: 700;
    color: #cde3d9;
}
.fd-card {
    background-color: #182824;
    border: 1px solid #28423b;
    border-radius: 10px;
    padding: 14px;
}
.fd-hero-focus {
    background-color: #152d25;
    border: 1px solid #2eb886;
    border-radius: 12px;
    padding: 16px;
}
.fd-hero-break {
    background-color: #162638;
    border: 1px solid #3c82d6;
    border-radius: 12px;
    padding: 16px;
}
.fd-hero-ready {
    background-color: #182824;
    border: 1px solid #2d4c43;
    border-radius: 12px;
    padding: 16px;
}
.fd-toast {
    background-color: #162622;
    border: 1px solid #2eb886;
    border-radius: 10px;
    padding: 14px;
}
.fd-timer {
    font-family: monospace;
    font-size: 36px;
    font-weight: 700;
    color: #ffffff;
}
.fd-kpi-value {
    font-size: 20px;
    font-weight: 700;
    color: #7ee4be;
}
.fd-badge {
    background-color: #20352f;
    border: 1px solid #315249;
    border-radius: 999px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
    color: #cde3d9;
}
.fd-badge-focus {
    background-color: #1b4b39;
    border: 1px solid #2eb886;
    color: #9bf3d1;
}
.fd-badge-break {
    background-color: #1c3a5c;
    border: 1px solid #3c82d6;
    color: #a9d1ff;
}
.fd-badge-warn {
    background-color: #422c19;
    border: 1px solid #c9863b;
    color: #ffd39b;
}
.fd-note-box {
    background-color: #13211d;
    border-left: 3px solid #2eb886;
    border-radius: 6px;
    padding: 8px 12px;
}
.fd-row {
    background-color: #14221e;
    border: 1px solid #233a33;
    border-radius: 8px;
    padding: 8px 10px;
}
button {
    background-image: none;
    background-color: #213731;
    color: #ebf4ea;
    border: 1px solid #325249;
    border-radius: 7px;
    padding: 6px 12px;
}
button:hover {
    background-color: #29443d;
}
button.suggested-action {
    background-color: #2eb886;
    border-color: #2eb886;
    color: #0b1914;
    font-weight: 700;
}
button.suggested-action label {
    color: #0b1914;
}
button.suggested-action:hover {
    background-color: #39cb95;
}
button.destructive-action {
    background-color: #8f3030;
    border-color: #b54242;
    color: #fff2f2;
    font-weight: 600;
}
button.destructive-action:hover {
    background-color: #a63a3a;
}
button.fd-pill {
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 12px;
}
button.fd-pill-active {
    background-color: #2eb886;
    border-color: #2eb886;
    color: #0b1914;
    font-weight: 700;
}
button.fd-pill-active label {
    color: #0b1914;
}
button.fd-mini {
    padding: 3px 8px;
    font-size: 11px;
}
entry, spinbutton, textview {
    background-color: #101c19;
    color: #ebf4ea;
    border: 1px solid #304e46;
    border-radius: 6px;
    padding: 5px 8px;
    caret-color: #7ee4be;
}
combobox button {
    background-color: #101c19;
    border: 1px solid #304e46;
    color: #ebf4ea;
}
notebook > header {
    background-color: #14221e;
    border-bottom: 1px solid #28423b;
}
notebook > header tab {
    background-color: #14221e;
    color: #9cb5ab;
    padding: 8px 14px;
    border: none;
}
notebook > header tab:checked {
    background-color: #1d332d;
    color: #7ee4be;
    border-bottom: 2px solid #2eb886;
}
notebook > stack {
    background-color: #111d1a;
}
progressbar trough {
    background-color: #0f1b18;
    border-radius: 999px;
    min-height: 8px;
}
progressbar progress {
    background-color: #2eb886;
    border-radius: 999px;
    min-height: 8px;
}
.fd-hero-break progressbar progress {
    background-color: #3c82d6;
}
"""

DAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']


def make_button(text, fn, style_class=None):
    btn = Gtk.Button(label=text)
    if style_class:
        btn.get_style_context().add_class(style_class)
    btn.connect('clicked', lambda _: fn())
    return btn


def clear_children(container):
    for child in list(container.get_children()):
        container.remove(child)


def overlay(title, message, actions=(), duration=7):
    w = Gtk.Window(title='Focusdesk')
    w.set_decorated(False)
    w.set_keep_above(True)
    w.get_style_context().add_class('fd-toast')
    try:
        gi.require_version('GtkLayerShell', '0.1')
        from gi.repository import GtkLayerShell as Layer

        if Layer.is_supported():
            Layer.init_for_window(w)
            Layer.set_layer(w, Layer.Layer.OVERLAY)
            Layer.set_anchor(w, Layer.Edge.TOP, True)
            Layer.set_anchor(w, Layer.Edge.RIGHT, True)
            Layer.set_margin(w, Layer.Edge.TOP, 16)
            Layer.set_margin(w, Layer.Edge.RIGHT, 16)
            Layer.set_keyboard_mode(w, Layer.KeyboardMode.NONE)
    except (ValueError, ImportError):
        pass

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.set_border_width(16)
    w.add(box)

    top_row = Gtk.Box(spacing=10)
    head = Gtk.Label(xalign=0)
    head.set_markup('<span size="large" weight="bold">' + GLib.markup_escape_text(title) + '</span>')
    top_row.pack_start(head, True, True, 0)
    close_btn = make_button('×', w.destroy, 'fd-mini')
    top_row.pack_end(close_btn, False, False, 0)
    box.pack_start(top_row, False, False, 0)

    body = Gtk.Label(label=message, xalign=0, wrap=True, max_width_chars=46)
    box.pack_start(body, False, False, 0)

    if actions:
        row = Gtk.Box(spacing=8)
        box.pack_start(row, False, False, 0)
        for caption, fn in actions:
            def click(_fn=fn):
                w.destroy()
                _fn()

            row.pack_start(make_button(caption, click), True, True, 0)

    w.show_all()
    if duration:
        GLib.timeout_add_seconds(duration, lambda: (w.destroy(), False)[1])
    return w


class DashboardWindow(Gtk.Window):
    """Persistent, single-instance Focusdesk dashboard window."""

    def __init__(self, app):
        super().__init__(title='Focusdesk')
        self.app = app
        self.set_default_size(760, 720)
        self.get_style_context().add_class('fd-root')

        self.insights_days = 7
        self.timeline_yesterday = False
        self.timeline_grouped = True
        self.selected_minutes = app.cfg['minutes']
        self.selected_profile = app.cfg['profile']
        self._last_mode = None
        self._last_task_text = ''
        self._stop_cooldown_until = 0.0

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_border_width(14)
        self.add(root)

        self._build_header(root)
        self.notebook = Gtk.Notebook()
        self.notebook.connect('switch-page', self._on_tab_switch)
        root.pack_start(self.notebook, True, True, 0)

        self.notebook.append_page(self._build_focus_tab(), Gtk.Label(label='Focus'))
        self.notebook.append_page(self._build_rules_tab(), Gtk.Label(label='Rules & Schedule'))
        self.notebook.append_page(self._build_insights_tab(), Gtk.Label(label='Insights'))
        self.notebook.append_page(self._build_timeline_tab(), Gtk.Label(label='Timeline'))
        self.notebook.append_page(self._build_setup_tab(), Gtk.Label(label='Setup & Health'))

        self.show_all()
        self.refresh_all()

    def _build_header(self, root):
        bar = Gtk.Box(spacing=10)
        root.pack_start(bar, False, False, 0)

        left = Gtk.Box(spacing=8)
        title = Gtk.Label(label='Focusdesk')
        title.get_style_context().add_class('fd-title')
        left.pack_start(title, False, False, 0)
        self.phase_badge = Gtk.Label(label='Ready')
        self.phase_badge.get_style_context().add_class('fd-badge')
        left.pack_start(self.phase_badge, False, False, 0)
        bar.pack_start(left, True, True, 0)

        right = Gtk.Box(spacing=6)
        self.cosmic_pill = Gtk.Label(label='COSMIC: —')
        self.cosmic_pill.get_style_context().add_class('fd-badge')
        right.pack_start(self.cosmic_pill, False, False, 0)

        self.browser_pill = Gtk.Label(label='Browsers: 0')
        self.browser_pill.get_style_context().add_class('fd-badge')
        right.pack_start(self.browser_pill, False, False, 0)

        self.pause_btn = make_button('Pause tracking', self.app.toggle_pause, 'fd-pill')
        right.pack_start(self.pause_btn, False, False, 0)
        bar.pack_end(right, False, False, 0)

    def _scrolled_tab(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)
        scroll.add(box)
        return scroll, box

    def _build_focus_tab(self):
        scroll, box = self._scrolled_tab()

        # 0. Daily Momentum Strip
        mom_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        mom_card.get_style_context().add_class('fd-card')
        self.momentum_label = Gtk.Label(xalign=0, wrap=True)
        mom_card.pack_start(self.momentum_label, False, False, 0)
        self.momentum_progress = Gtk.ProgressBar()
        mom_card.pack_start(self.momentum_progress, False, False, 0)
        box.pack_start(mom_card, False, False, 0)

        # 1. Ready Hero Box
        self.ready_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.ready_box.get_style_context().add_class('fd-hero-ready')
        box.pack_start(self.ready_box, False, False, 0)

        ready_head = Gtk.Label(label='Start a focus block', xalign=0)
        ready_head.get_style_context().add_class('fd-section')
        self.ready_box.pack_start(ready_head, False, False, 0)

        self.goal_entry = Gtk.Entry(text=self.app.cfg['task'], placeholder_text='What is your focus goal?')
        self.goal_entry.connect('changed', lambda *_: (self._refresh_carry_preview(), self._refresh_steps()))
        self.ready_box.pack_start(self.goal_entry, False, False, 0)

        self.recent_goals_box = Gtk.Box(spacing=6)
        self.ready_box.pack_start(self.recent_goals_box, False, False, 0)

        self.ready_note_label = Gtk.Label(xalign=0, wrap=True)
        self.ready_note_label.get_style_context().add_class('fd-note-box')
        self.ready_box.pack_start(self.ready_note_label, False, False, 0)

        # Duration presets + custom spin
        dur_row = Gtk.Box(spacing=6)
        dur_row.pack_start(Gtk.Label(label='Duration:', xalign=0), False, False, 0)
        self.preset_btns = {}
        for mins, caption in ((10, '10m Starter'), (25, '25m'), (45, '45m'), (50, '50m'), (90, '90m')):
            btn = make_button(caption, lambda m=mins: self._set_duration(m), 'fd-pill')
            self.preset_btns[mins] = btn
            dur_row.pack_start(btn, False, False, 0)
        self.minutes_spin = Gtk.SpinButton.new_with_range(1, 120, 1)
        self.minutes_spin.set_value(self.app.cfg['minutes'])
        self.minutes_spin.connect('value-changed', self._on_minutes_spin)
        dur_row.pack_start(self.minutes_spin, False, False, 0)
        dur_row.pack_start(Gtk.Label(label='Break:', xalign=0), False, False, 0)
        self.break_spin = Gtk.SpinButton.new_with_range(1, 120, 1)
        self.break_spin.set_value(self.app.cfg['break_minutes'])
        self.break_spin.connect('value-changed', self._on_break_spin)
        dur_row.pack_start(self.break_spin, False, False, 0)
        self.ready_box.pack_start(dur_row, False, False, 0)

        # Profile selector
        prof_row = Gtk.Box(spacing=8)
        prof_row.pack_start(Gtk.Label(label='Mode:', xalign=0), False, False, 0)
        self.prof_btns = {}
        for key, label in (('research', 'Research'), ('closed', 'Closed work')):
            btn = make_button(label, lambda p=key: self._set_profile(p), 'fd-pill')
            self.prof_btns[key] = btn
            prof_row.pack_start(btn, False, False, 0)
        self.prof_desc = Gtk.Label(xalign=0, wrap=True)
        self.prof_desc.get_style_context().add_class('fd-muted')
        prof_row.pack_start(self.prof_desc, True, True, 0)
        self.ready_box.pack_start(prof_row, False, False, 0)

        start_row = Gtk.Box(spacing=8)
        self.start_btn = make_button('Start Focus Session', self._on_start_clicked, 'suggested-action')
        start_row.pack_start(self.start_btn, True, True, 0)
        shortcut_hint = Gtk.Label(label='Shortcut: Super+Shift+F')
        shortcut_hint.get_style_context().add_class('fd-muted')
        start_row.pack_end(shortcut_hint, False, False, 0)
        self.ready_box.pack_start(start_row, False, False, 0)

        # 2. Active Focus Hero Box
        self.active_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.active_box.get_style_context().add_class('fd-hero-focus')
        box.pack_start(self.active_box, False, False, 0)

        top_active = Gtk.Box(spacing=10)
        self.active_timer = Gtk.Label(label='25:00', xalign=0)
        self.active_timer.get_style_context().add_class('fd-timer')
        top_active.pack_start(self.active_timer, False, False, 0)

        active_meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.active_profile_label = Gtk.Label(xalign=0)
        self.active_profile_label.get_style_context().add_class('fd-badge')
        active_meta.pack_start(self.active_profile_label, False, False, 0)
        self.active_end_label = Gtk.Label(xalign=0)
        self.active_end_label.get_style_context().add_class('fd-muted')
        active_meta.pack_start(self.active_end_label, False, False, 0)
        top_active.pack_end(active_meta, False, False, 0)
        self.active_box.pack_start(top_active, False, False, 0)

        self.active_progress = Gtk.ProgressBar()
        self.active_box.pack_start(self.active_progress, False, False, 0)

        self.active_task_label = Gtk.Label(xalign=0, wrap=True)
        self.active_task_label.get_style_context().add_class('fd-section')
        self.active_box.pack_start(self.active_task_label, False, False, 0)

        self.active_carry_label = Gtk.Label(xalign=0, wrap=True)
        self.active_carry_label.get_style_context().add_class('fd-note-box')
        self.active_box.pack_start(self.active_carry_label, False, False, 0)

        note_row = Gtk.Box(spacing=6)
        self.active_note_entry = Gtk.Entry(placeholder_text='Jot a next step or thought for when you return…')
        note_row.pack_start(self.active_note_entry, True, True, 0)
        note_row.pack_end(make_button('Save note', self._save_active_note), False, False, 0)
        self.active_box.pack_start(note_row, False, False, 0)

        self.active_rules_label = Gtk.Label(xalign=0, wrap=True)
        self.active_rules_label.get_style_context().add_class('fd-muted')
        self.active_box.pack_start(self.active_rules_label, False, False, 0)

        active_btns = Gtk.Box(spacing=8)
        active_btns.pack_start(make_button('+5 min', lambda: self.app.extend_focus(5)), False, False, 0)
        active_btns.pack_start(make_button('Finish & Log', self.app.finish_early, 'suggested-action'), True, True, 0)
        self.stop_btn = make_button('Emergency Stop', self._request_stop, 'destructive-action')
        active_btns.pack_end(self.stop_btn, False, False, 0)
        self.active_box.pack_start(active_btns, False, False, 0)

        self.stop_cooldown_box = Gtk.Box(spacing=8)
        self.stop_cooldown_box.get_style_context().add_class('fd-row')
        self.stop_cooldown_label = Gtk.Label(label='Pause — take a breath before releasing.', xalign=0, wrap=True)
        self.stop_cooldown_box.pack_start(self.stop_cooldown_label, True, True, 0)
        self.stop_keep_btn = make_button('Keep Focusing', self._cancel_stop, 'suggested-action')
        self.stop_cooldown_box.pack_end(self.stop_keep_btn, False, False, 0)
        self.stop_confirm_btn = make_button('Confirm Release', self._confirm_stop, 'destructive-action')
        self.stop_cooldown_box.pack_end(self.stop_confirm_btn, False, False, 0)
        self.active_box.pack_start(self.stop_cooldown_box, False, False, 0)

        # 3. Break Hero Box
        self.break_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.break_box.get_style_context().add_class('fd-hero-break')
        box.pack_start(self.break_box, False, False, 0)

        break_top = Gtk.Box(spacing=10)
        self.break_timer = Gtk.Label(label='05:00', xalign=0)
        self.break_timer.get_style_context().add_class('fd-timer')
        break_top.pack_start(self.break_timer, False, False, 0)
        self.break_kind_label = Gtk.Label(label='Break — step away & rest your eyes', xalign=0, wrap=True)
        break_top.pack_start(self.break_kind_label, True, True, 0)
        self.break_box.pack_start(break_top, False, False, 0)

        self.break_progress = Gtk.ProgressBar()
        self.break_box.pack_start(self.break_progress, False, False, 0)

        # Inline reflection form during break
        ref_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        ref_card.get_style_context().add_class('fd-card')
        self.break_task_heading = Gtk.Label(label='Reflect on your session', xalign=0, wrap=True)
        self.break_task_heading.get_style_context().add_class('fd-section')
        ref_card.pack_start(self.break_task_heading, False, False, 0)

        ref_combos = Gtk.Box(spacing=8)
        self.break_outcome = Gtk.ComboBoxText()
        for choice in ('Reached target', 'Made progress', 'Blocked'):
            self.break_outcome.append_text(choice)
        self.break_outcome.set_active(1)
        ref_combos.pack_start(self.break_outcome, True, True, 0)

        self.break_fatigue = Gtk.ComboBoxText()
        for label in ('Energy · skip', 'Fresh', 'Okay', 'Drained'):
            self.break_fatigue.append_text(label)
        self.break_fatigue.set_active(0)
        ref_combos.pack_start(self.break_fatigue, True, True, 0)
        ref_card.pack_start(ref_combos, False, False, 0)

        ref_note_row = Gtk.Box(spacing=6)
        self.break_note = Gtk.Entry(placeholder_text='Next step when you resume this task…')
        ref_note_row.pack_start(self.break_note, True, True, 0)
        ref_note_row.pack_end(make_button('Save reflection', self._save_break_reflection, 'suggested-action'), False, False, 0)
        ref_card.pack_start(ref_note_row, False, False, 0)
        self.break_box.pack_start(ref_card, False, False, 0)

        break_btns = Gtk.Box(spacing=8)
        self.break_extend_btn = make_button('Finish step · +5m', self.app.extend)
        break_btns.pack_start(self.break_extend_btn, False, False, 0)
        break_btns.pack_start(make_button('Start Next Focus', self.app.start_after_break, 'suggested-action'), True, True, 0)
        break_btns.pack_end(make_button('End Break', self.app.skip_break), False, False, 0)
        self.break_box.pack_start(break_btns, False, False, 0)

        # 4. Tiny Steps Checklist (anti-overwhelm micro-steps)
        steps_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        steps_card.get_style_context().add_class('fd-card')
        steps_top = Gtk.Box(spacing=8)
        self.steps_heading = Gtk.Label(label='Tiny next steps', xalign=0)
        self.steps_heading.get_style_context().add_class('fd-section')
        steps_top.pack_start(self.steps_heading, True, True, 0)
        self.steps_clear_btn = make_button('Clear done', self._clear_done_steps, 'fd-mini')
        steps_top.pack_end(self.steps_clear_btn, False, False, 0)
        steps_card.pack_start(steps_top, False, False, 0)
        self.steps_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        steps_card.pack_start(self.steps_list_box, False, False, 0)
        step_add_row = Gtk.Box(spacing=6)
        self.step_entry = Gtk.Entry(placeholder_text='Break goal into a tiny 5-min step…')
        self.step_entry.connect('activate', lambda *_: self._add_step())
        step_add_row.pack_start(self.step_entry, True, True, 0)
        step_add_row.pack_end(make_button('+ Step', self._add_step, 'fd-mini'), False, False, 0)
        steps_card.pack_start(step_add_row, False, False, 0)
        box.pack_start(steps_card, False, False, 0)

        # 5. Thought Parking Lot (ADHD brain dump)
        park_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        park_card.get_style_context().add_class('fd-card')
        park_head = Gtk.Label(label='Thought Parking Lot (dump side-quests without switching tabs)', xalign=0, wrap=True)
        park_head.get_style_context().add_class('fd-section')
        park_card.pack_start(park_head, False, False, 0)
        park_add_row = Gtk.Box(spacing=6)
        self.park_entry = Gtk.Entry(placeholder_text='Capture idea / reminder / search for later…')
        self.park_entry.connect('activate', lambda *_: self._add_park())
        park_add_row.pack_start(self.park_entry, True, True, 0)
        park_add_row.pack_end(make_button('Park', self._add_park, 'fd-mini'), False, False, 0)
        park_card.pack_start(park_add_row, False, False, 0)
        self.park_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        park_card.pack_start(self.park_list_box, False, False, 0)
        box.pack_start(park_card, False, False, 0)

        # 6. Today summary card
        today_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        today_card.get_style_context().add_class('fd-card')
        today_head = Gtk.Label(label='Today at a glance', xalign=0)
        today_head.get_style_context().add_class('fd-section')
        today_card.pack_start(today_head, False, False, 0)
        self.today_summary_label = Gtk.Label(xalign=0, wrap=True)
        today_card.pack_start(self.today_summary_label, False, False, 0)
        self.today_slot_box = Gtk.Box(spacing=8)
        today_card.pack_start(self.today_slot_box, False, False, 0)
        box.pack_start(today_card, False, False, 0)

        return scroll

    def _build_rules_tab(self):
        scroll, box = self._scrolled_tab()

        fg_card = Gtk.Box(spacing=8)
        fg_card.get_style_context().add_class('fd-card')
        self.rules_fg_label = Gtk.Label(label='Observed foreground app: —', xalign=0, wrap=True)
        fg_card.pack_start(self.rules_fg_label, True, True, 0)
        fg_card.pack_end(make_button('+ Allow in Closed', lambda: self._add_fg_rule('allowed_apps'), 'fd-mini'), False, False, 0)
        fg_card.pack_end(make_button('+ Block in Research', lambda: self._add_fg_rule('blocked_apps'), 'fd-mini'), False, False, 0)
        box.pack_start(fg_card, False, False, 0)

        self.rules_lists_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.pack_start(self.rules_lists_box, False, False, 0)

        # Schedule section
        sched_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sched_card.get_style_context().add_class('fd-card')
        sched_head = Gtk.Label(label='Recurring Schedules', xalign=0)
        sched_head.get_style_context().add_class('fd-section')
        sched_card.pack_start(sched_head, False, False, 0)
        self.schedule_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sched_card.pack_start(self.schedule_list_box, False, False, 0)

        # Add schedule builder
        add_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_box.get_style_context().add_class('fd-row')
        days_row = Gtk.Box(spacing=4)
        self.sched_day_checks = []
        for idx, name in enumerate(DAY_LABELS):
            chk = Gtk.ToggleButton(label=name)
            chk.set_active(idx < 5)
            chk.get_style_context().add_class('fd-mini')
            self.sched_day_checks.append(chk)
            days_row.pack_start(chk, True, True, 0)
        add_box.pack_start(days_row, False, False, 0)

        fields_row = Gtk.Box(spacing=6)
        self.sched_time_entry = Gtk.Entry(text='09:30', placeholder_text='HH:MM')
        self.sched_time_entry.set_width_chars(6)
        fields_row.pack_start(self.sched_time_entry, False, False, 0)
        self.sched_prof_combo = Gtk.ComboBoxText()
        self.sched_prof_combo.append_text('research')
        self.sched_prof_combo.append_text('closed')
        self.sched_prof_combo.set_active(0)
        fields_row.pack_start(self.sched_prof_combo, False, False, 0)
        self.sched_task_entry = Gtk.Entry(placeholder_text='Scheduled focus task')
        fields_row.pack_start(self.sched_task_entry, True, True, 0)
        fields_row.pack_end(make_button('+ Add Slot', self._add_schedule_slot, 'suggested-action'), False, False, 0)
        add_box.pack_start(fields_row, False, False, 0)
        sched_card.pack_start(add_box, False, False, 0)
        box.pack_start(sched_card, False, False, 0)

        # Preferences footer
        adv_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        adv_card.get_style_context().add_class('fd-card')
        adv_head = Gtk.Label(label='Focus Psychology, Nudges & Defaults', xalign=0)
        adv_head.get_style_context().add_class('fd-section')
        adv_card.pack_start(adv_head, False, False, 0)

        num_row = Gtk.Box(spacing=10)
        num_row.pack_start(Gtk.Label(label='Idle (min):', xalign=0), False, False, 0)
        self.idle_spin = Gtk.SpinButton.new_with_range(1, 30, 1)
        self.idle_spin.set_value(self.app.cfg.get('idle_minutes', 3))
        num_row.pack_start(self.idle_spin, False, False, 0)

        num_row.pack_start(Gtk.Label(label='Daily goal (min):', xalign=0), False, False, 0)
        self.daily_goal_spin = Gtk.SpinButton.new_with_range(15, 600, 15)
        self.daily_goal_spin.set_value(self.app.cfg.get('daily_goal_minutes', 120))
        num_row.pack_start(self.daily_goal_spin, False, False, 0)

        num_row.pack_start(Gtk.Label(label='Stop cool-down (s):', xalign=0), False, False, 0)
        self.cooldown_spin = Gtk.SpinButton.new_with_range(0, 30, 1)
        self.cooldown_spin.set_value(self.app.cfg.get('stop_cooldown_seconds', 8))
        num_row.pack_start(self.cooldown_spin, False, False, 0)
        adv_card.pack_start(num_row, False, False, 0)

        nudge_row = Gtk.Box(spacing=10)
        self.halfway_chk = Gtk.CheckButton(label='Halfway checkpoint')
        self.halfway_chk.set_active(self.app.cfg.get('halfway_nudge', True))
        self.winddown_chk = Gtk.CheckButton(label='5m wind-down')
        self.winddown_chk.set_active(self.app.cfg.get('winddown_nudge', True))
        self.drift_chk = Gtk.CheckButton(label='Rapid-switching drift alerts')
        self.drift_chk.set_active(self.app.cfg.get('drift_alerts', True))
        for chk in (self.halfway_chk, self.winddown_chk, self.drift_chk):
            nudge_row.pack_start(chk, False, False, 0)
        adv_card.pack_start(nudge_row, False, False, 0)

        btn_row = Gtk.Box(spacing=8)
        btn_row.pack_start(make_button('Save Behavior Settings', self._save_behavior_settings, 'suggested-action'), False, False, 0)
        btn_row.pack_end(make_button('Open settings.json', self._open_settings_json), False, False, 0)
        adv_card.pack_start(btn_row, False, False, 0)
        box.pack_start(adv_card, False, False, 0)

        return scroll

    def _build_insights_tab(self):
        scroll, box = self._scrolled_tab()

        top_bar = Gtk.Box(spacing=8)
        self.period_btns = {}
        for days, label in ((1, 'Today'), (7, '7 Days'), (30, '30 Days')):
            btn = make_button(label, lambda d=days: self._set_insights_days(d), 'fd-pill')
            self.period_btns[days] = btn
            top_bar.pack_start(btn, False, False, 0)
        top_bar.pack_end(make_button('Delete History…', self._confirm_erase, 'destructive-action'), False, False, 0)
        top_bar.pack_end(make_button('Export JSON', self._export_json), False, False, 0)
        box.pack_start(top_bar, False, False, 0)

        kpi_grid = Gtk.Box(spacing=8, homogeneous=True)
        self.kpi_labels = {}
        for key, title in (
            ('focus', 'Focus Time'),
            ('sessions', 'Sessions Done'),
            ('saves', 'Impulses Caught'),
            ('active', 'Active Screen'),
            ('paper', 'Paper / Idle'),
        ):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.get_style_context().add_class('fd-card')
            val = Gtk.Label(label='—', xalign=0)
            val.get_style_context().add_class('fd-kpi-value')
            lbl = Gtk.Label(label=title, xalign=0)
            lbl.get_style_context().add_class('fd-muted')
            card.pack_start(val, False, False, 0)
            card.pack_start(lbl, False, False, 0)
            self.kpi_labels[key] = val
            kpi_grid.pack_start(card, True, True, 0)
        box.pack_start(kpi_grid, False, False, 0)

        self.rhythm_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.rhythm_card.get_style_context().add_class('fd-card')
        box.pack_start(self.rhythm_card, False, False, 0)

        self.coaching_label = Gtk.Label(xalign=0, wrap=True)
        self.coaching_label.get_style_context().add_class('fd-note-box')
        box.pack_start(self.coaching_label, False, False, 0)

        self.apps_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.apps_card.get_style_context().add_class('fd-card')
        box.pack_start(self.apps_card, False, False, 0)

        self.sites_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.sites_card.get_style_context().add_class('fd-card')
        box.pack_start(self.sites_card, False, False, 0)

        self.sessions_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.sessions_card.get_style_context().add_class('fd-card')
        box.pack_start(self.sessions_card, False, False, 0)

        return scroll

    def _build_timeline_tab(self):
        scroll, box = self._scrolled_tab()

        controls = Gtk.Box(spacing=8)
        self.tl_today_btn = make_button('Today', lambda: self._set_tl_day(False), 'fd-pill')
        self.tl_yest_btn = make_button('Yesterday', lambda: self._set_tl_day(True), 'fd-pill')
        controls.pack_start(self.tl_today_btn, False, False, 0)
        controls.pack_start(self.tl_yest_btn, False, False, 0)

        self.tl_group_btn = make_button('Grouped blocks', self._toggle_tl_grouped, 'fd-pill')
        controls.pack_end(self.tl_group_btn, False, False, 0)
        box.pack_start(controls, False, False, 0)

        paper_card = Gtk.Box(spacing=8)
        paper_card.get_style_context().add_class('fd-card')
        self.paper_preview_label = Gtk.Label(xalign=0, wrap=True)
        paper_card.pack_start(self.paper_preview_label, True, True, 0)
        self.paper_btn = make_button('Mark as Paper / Whiteboard', self._mark_latest_paper, 'suggested-action')
        paper_card.pack_end(self.paper_btn, False, False, 0)
        box.pack_start(paper_card, False, False, 0)

        self.timeline_rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        box.pack_start(self.timeline_rows_box, False, False, 0)

        return scroll

    def _build_setup_tab(self):
        scroll, box = self._scrolled_tab()
        self.setup_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.pack_start(self.setup_box, False, False, 0)
        return scroll

    # ------------------------------------------------------------------
    # Refresh & live tick updates
    # ------------------------------------------------------------------
    def _on_tab_switch(self, _notebook, _page, page_num):
        if page_num == 1:
            self._refresh_rules()
        elif page_num == 2:
            self._refresh_insights()
        elif page_num == 3:
            self._refresh_timeline()
        elif page_num == 4:
            self._refresh_setup()

    def tick_update(self):
        self._refresh_header()
        self._refresh_hero_dynamic()

    def refresh_all(self):
        self._refresh_header()
        self._refresh_momentum()
        self._refresh_hero_static()
        self._refresh_hero_dynamic()
        self._refresh_steps()
        self._refresh_parking()
        self._refresh_today_card()
        page = self.notebook.get_current_page()
        if page == 1:
            self._refresh_rules()
        elif page == 2:
            self._refresh_insights()
        elif page == 3:
            self._refresh_timeline()
        elif page == 4:
            self._refresh_setup()

    def _refresh_header(self):
        phase = self.app.state.get('phase', 'ready')
        ctx = self.phase_badge.get_style_context()
        for cls in ('fd-badge-focus', 'fd-badge-break', 'fd-badge-warn'):
            ctx.remove_class(cls)
        if phase == 'focus':
            self.phase_badge.set_text('Focusing')
            ctx.add_class('fd-badge-focus')
        elif phase == 'break':
            self.phase_badge.set_text('Break')
            ctx.add_class('fd-badge-break')
        else:
            self.phase_badge.set_text('Ready')

        if self.app.desktop and self.app.desktop.ready:
            fg = self.app.desktop.app
            fg_label = f' · {friendly_app(fg)}' if fg else ''
            self.cosmic_pill.set_text('COSMIC: OK' + fg_label)
        else:
            self.cosmic_pill.set_text('COSMIC: Unavailable')

        clients = self.app.clients()
        self.browser_pill.set_text(f'Browsers: {len(clients)}')

        paused = self.app.settings.get('paused', False)
        self.pause_btn.set_label('Resume tracking' if paused else 'Pause tracking')

    def _refresh_hero_static(self):
        phase = self.app.state.get('phase', 'ready')
        self.ready_box.set_visible(phase == 'ready')
        self.active_box.set_visible(phase == 'focus')
        self.break_box.set_visible(phase == 'break')

        if phase == 'ready':
            if self._last_mode != 'ready':
                self.selected_minutes = self.app.cfg['minutes']
                self.selected_profile = self.app.cfg['profile']
                self.minutes_spin.set_value(self.selected_minutes)
                self.break_spin.set_value(self.app.cfg['break_minutes'])
                if not self.goal_entry.get_text().strip():
                    self.goal_entry.set_text(self.app.cfg['task'])
            self._sync_ready_pills()
            self._refresh_recent_goals()
            self._refresh_carry_preview()
        elif phase == 'focus':
            task = self.app.state.get('task', self.app.cfg['task'])
            self.active_task_label.set_text(task)
            prof = self.app.state.get('profile', 'research')
            self.active_profile_label.set_text('Closed work' if prof == 'closed' else 'Research mode')
            carry = self.app.state.get('carry_note', '')
            if carry:
                self.active_carry_label.set_text('Next step from last time: ' + carry)
                self.active_carry_label.set_visible(True)
            else:
                self.active_carry_label.set_visible(False)
            if prof == 'closed':
                self.active_rules_label.set_text(
                    f"Allowlist active · {len(self.app.cfg['allowed_sites'])} sites · {len(self.app.cfg['allowed_apps'])} apps"
                )
            else:
                sys_cnt = len(self.app.state.get('domains', []))
                usr_cnt = len(self.app.cfg.get('blocked_sites', []))
                app_cnt = len(self.app.cfg.get('blocked_apps', []))
                self.active_rules_label.set_text(
                    f'Blocking {sys_cnt} system hostnames, {usr_cnt} browser sites, {app_cnt} apps'
                )
            if self._last_mode != 'focus':
                self.active_note_entry.set_text('')
                self._stop_cooldown_until = 0.0
            self.stop_cooldown_box.set_visible(self._stop_cooldown_until > 0)
            self.stop_btn.set_visible(self._stop_cooldown_until == 0)
        elif phase == 'break':
            task = self.app.state.get('task', self.app.cfg['task'])
            self.break_task_heading.set_text(f'Reflect on: {task}')
            self.break_extend_btn.set_visible(not self.app.state.get('extended', False))
            if self._last_mode != 'break':
                self.break_note.set_text('')
        self._last_mode = phase

    def _refresh_hero_dynamic(self):
        now = dt.datetime.now().timestamp()
        phase = self.app.state.get('phase', 'ready')
        if phase == 'focus':
            end = self.app.state.get('end', 0)
            start = self.app.state.get('start', now)
            rem = max(0, int(end - now + 0.99))
            total = max(1, end - start)
            self.active_timer.set_text(f'{rem // 60:02d}:{rem % 60:02d}')
            self.active_progress.set_fraction(min(1.0, max(0.0, (now - start) / total)))
            end_str = dt.datetime.fromtimestamp(end).strftime('%H:%M') if end else '—'
            self.active_end_label.set_text(f'Ends at {end_str}')
            if self._stop_cooldown_until > 0:
                wait = max(0, int(self._stop_cooldown_until - time.time() + 0.99))
                if wait > 0:
                    self.stop_cooldown_label.set_text(f'Take a slow breath — impulse check ({wait}s)')
                    self.stop_confirm_btn.set_sensitive(False)
                else:
                    self.stop_cooldown_label.set_text('Still want to end early? Release rules below.')
                    self.stop_confirm_btn.set_sensitive(True)
        elif phase == 'break':
            end = self.app.state.get('end', 0)
            total = max(1, self.app.state.get('break_total', self.app.cfg['break_minutes'] * 60))
            rem = max(0, int(end - now + 0.99))
            self.break_timer.set_text(f'{rem // 60:02d}:{rem % 60:02d}')
            self.break_progress.set_fraction(min(1.0, max(0.0, 1.0 - rem / total)))
            if self.app.state.get('long_break'):
                self.break_kind_label.set_text('Long break (4th focus session) — step away & recharge')
            else:
                self.break_kind_label.set_text('Break — step away & rest your eyes')

    def _refresh_recent_goals(self):
        clear_children(self.recent_goals_box)
        tasks = task_suggestions(self.app.db, limit=4)
        if not tasks:
            return
        lbl = Gtk.Label(label='Recent:')
        lbl.get_style_context().add_class('fd-muted')
        self.recent_goals_box.pack_start(lbl, False, False, 0)
        for task in tasks:
            short = task if len(task) <= 28 else task[:27] + '…'
            btn = make_button(short, lambda t=task: self.goal_entry.set_text(t), 'fd-mini')
            btn.set_tooltip_text(task)
            self.recent_goals_box.pack_start(btn, False, False, 0)
        self.recent_goals_box.show_all()

    def _refresh_carry_preview(self):
        task = self.goal_entry.get_text().strip()
        if not task:
            self.ready_note_label.set_visible(False)
            return
        note = latest_note_for_task(self.app.db, task)
        if note:
            self.ready_note_label.set_text('Saved next step: ' + note)
            self.ready_note_label.set_visible(True)
        else:
            self.ready_note_label.set_visible(False)

    def _sync_ready_pills(self):
        for mins, btn in self.preset_btns.items():
            ctx = btn.get_style_context()
            if mins == self.selected_minutes:
                ctx.add_class('fd-pill-active')
            else:
                ctx.remove_class('fd-pill-active')
        for key, btn in self.prof_btns.items():
            ctx = btn.get_style_context()
            if key == self.selected_profile:
                ctx.add_class('fd-pill-active')
            else:
                ctx.remove_class('fd-pill-active')
        if self.selected_profile == 'closed':
            self.prof_desc.set_text('Allowlist-only websites and apps')
        else:
            self.prof_desc.set_text('Blocks distracting sites & apps')

    def _set_duration(self, mins):
        self.selected_minutes = mins
        self.minutes_spin.set_value(mins)
        self._sync_ready_pills()

    def _on_minutes_spin(self, spin):
        self.selected_minutes = spin.get_value_as_int()
        self._sync_ready_pills()

    def _on_break_spin(self, spin):
        val = spin.get_value_as_int()
        if val != self.app.cfg['break_minutes']:
            self.app.update_config(lambda d: d.update(break_minutes=val))

    def _set_profile(self, profile):
        self.selected_profile = profile
        self._sync_ready_pills()

    def _request_stop(self):
        cooldown = self.app.cfg.get('stop_cooldown_seconds', 8)
        if cooldown <= 0:
            self.app.stop()
            return
        self._stop_cooldown_until = time.time() + cooldown
        self.stop_btn.set_visible(False)
        self.stop_cooldown_box.set_visible(True)
        self._refresh_hero_dynamic()

    def _cancel_stop(self):
        self._stop_cooldown_until = 0.0
        self.stop_cooldown_box.set_visible(False)
        self.stop_btn.set_visible(True)

    def _confirm_stop(self):
        self._stop_cooldown_until = 0.0
        self.app.stop()

    def _current_task_name(self):
        if self.app.state.get('phase') in ('focus', 'break'):
            return self.app.state.get('task', self.app.cfg['task'])
        return self.goal_entry.get_text().strip() or self.app.cfg['task']

    def _refresh_momentum(self):
        count, secs = completed_sessions_today(self.app.db)
        goal_sec = max(60, self.app.cfg.get('daily_goal_minutes', 120) * 60)
        today_start = int(dt.datetime.combine(dt.date.today(), dt.time.min).timestamp())
        saves = event_counts(self.app.db, today_start)['total_saves']
        pct = min(100, int(round((secs / goal_sec) * 100)))
        self.momentum_label.set_text(
            f"Today's momentum: {format_duration(secs)} / {self.app.cfg.get('daily_goal_minutes', 120)}m ({pct}%)  ·  {count} blocks  ·  {saves} impulses caught"
        )
        self.momentum_progress.set_fraction(min(1.0, secs / goal_sec))

    def _refresh_steps(self):
        task = self._current_task_name()
        items = list_subtasks(self.app.db, task=task)
        done_cnt = sum(1 for x in items if x['done'])
        self.steps_heading.set_text(
            f'Tiny next steps ({done_cnt}/{len(items)})' if items else 'Tiny next steps (beat task paralysis)'
        )
        self.steps_clear_btn.set_sensitive(done_cnt > 0)
        clear_children(self.steps_list_box)
        if not items:
            hint = Gtk.Label(label='Break your goal into 1–3 tiny concrete steps (e.g. "Open script & check shape").', xalign=0, wrap=True)
            hint.get_style_context().add_class('fd-muted')
            self.steps_list_box.pack_start(hint, False, False, 0)
        else:
            for item in items:
                row = Gtk.Box(spacing=6)
                row.get_style_context().add_class('fd-row')
                chk = Gtk.CheckButton(label=item['title'])
                chk.set_active(item['done'])
                chk.connect('toggled', lambda _w, sid=item['id']: self.app.toggle_step(sid))
                row.pack_start(chk, True, True, 0)
                row.pack_end(
                    make_button('×', lambda sid=item['id']: self.app.delete_step(sid), 'fd-mini'),
                    False,
                    False,
                    0,
                )
                self.steps_list_box.pack_start(row, False, False, 0)
        self.steps_list_box.show_all()

    def _add_step(self):
        title = self.step_entry.get_text().strip()
        if not title:
            return
        self.app.add_step(self._current_task_name(), title)
        self.step_entry.set_text('')

    def _clear_done_steps(self):
        self.app.clear_done_steps(self._current_task_name())

    def _refresh_parking(self):
        items = list_park_items(self.app.db, include_done=False, limit=12)
        clear_children(self.park_list_box)
        if not items:
            hint = Gtk.Label(label='Parking lot clear — dump sudden ideas or lookups here instead of opening a tab.', xalign=0, wrap=True)
            hint.get_style_context().add_class('fd-muted')
            self.park_list_box.pack_start(hint, False, False, 0)
        else:
            for item in items:
                row = Gtk.Box(spacing=6)
                row.get_style_context().add_class('fd-row')
                src = f"[{item['source']}] " if item['source'] != 'desktop' else ''
                lbl = Gtk.Label(label=src + item['text'], xalign=0, wrap=True)
                row.pack_start(lbl, True, True, 0)
                if self.app.state.get('phase', 'ready') == 'ready':
                    row.pack_end(
                        make_button('Use Goal', lambda it=item: self._use_park_as_goal(it), 'fd-mini'),
                        False,
                        False,
                        0,
                    )
                row.pack_end(
                    make_button('Done', lambda iid=item['id']: self.app.toggle_park(iid), 'fd-mini'),
                    False,
                    False,
                    0,
                )
                row.pack_end(
                    make_button('×', lambda iid=item['id']: self.app.delete_park(iid), 'fd-mini'),
                    False,
                    False,
                    0,
                )
                self.park_list_box.pack_start(row, False, False, 0)
        self.park_list_box.show_all()

    def _add_park(self):
        text = self.park_entry.get_text().strip()
        if not text:
            return
        self.app.park_thought(text, source='desktop')
        self.park_entry.set_text('')

    def _use_park_as_goal(self, item):
        self.goal_entry.set_text(item['text'])
        self.app.toggle_park(item['id'])

    def _on_start_clicked(self):
        task = self.goal_entry.get_text().strip() or self.app.cfg['task']
        minutes = self.minutes_spin.get_value_as_int()
        break_minutes = self.break_spin.get_value_as_int()
        profile = self.selected_profile
        self.app.update_config(
            lambda d: d.update(task=task, minutes=minutes, break_minutes=break_minutes, profile=profile)
        )
        self.app.start(overrides={'task': task, 'minutes': minutes, 'profile': profile})

    def _save_active_note(self):
        start = self.app.state.get('start')
        note = self.active_note_entry.get_text().strip()
        if start and note:
            self.app.update_session(start, note=note)
            self.app.state['carry_note'] = note
            self.app.save()
            self._refresh_hero_static()

    def _save_break_reflection(self):
        start = self.app.state.get('start')
        if not start:
            rows = recent_sessions(self.app.db, limit=1)
            if not rows:
                return
            start = rows[0]['start']
        self.app.update_session(
            start,
            outcome=self.break_outcome.get_active_text(),
            note=self.break_note.get_text().strip(),
            fatigue=self.break_fatigue.get_active(),
        )
        overlay('Reflection saved', 'Your progress and next step are stored locally.', duration=4)

    def _refresh_today_card(self):
        count, secs = completed_sessions_today(self.app.db)
        self.today_summary_label.set_text(
            f'Completed sessions: {count}   ·   Deep work today: {format_duration(secs)}'
        )
        clear_children(self.today_slot_box)
        now = dt.datetime.now()
        today = now.date()
        upcoming = []
        for slot in self.app.cfg['schedule']:
            if not slot.get('enabled', True):
                continue
            if today.weekday() not in slot['days']:
                continue
            t = dt.time.fromisoformat(slot['time'])
            if (t.hour, t.minute) > (now.hour, now.minute):
                key = self.app.slot_key(today, slot)
                skipped = bool(self.app.db.execute('SELECT 1 FROM slots WHERE key=?', (key,)).fetchone())
                upcoming.append((slot['time'], slot, key, skipped))
        if upcoming:
            upcoming.sort(key=lambda x: x[0])
            time_str, slot, key, skipped = upcoming[0]
            task = slot.get('task') or self.app.cfg['task']
            status = ' (skipped today)' if skipped else ''
            lbl = Gtk.Label(label=f'Next slot: {time_str} · {task}{status}', xalign=0, wrap=True)
            lbl.get_style_context().add_class('fd-muted')
            self.today_slot_box.pack_start(lbl, True, True, 0)
            if not skipped:
                self.today_slot_box.pack_end(
                    make_button('Skip today', lambda k=key: (self.app.skip(k), self._refresh_today_card()), 'fd-mini'),
                    False,
                    False,
                    0,
                )
                self.today_slot_box.pack_end(
                    make_button('Start now', lambda k=key, s=slot: (self.app.skip(k), self.app.start(s)), 'fd-mini'),
                    False,
                    False,
                    0,
                )
        self.today_slot_box.show_all()

    # ------------------------------------------------------------------
    # Rules & Schedule Tab
    # ------------------------------------------------------------------
    def _refresh_rules(self):
        fg = self.app.desktop.app if self.app.desktop else ''
        if fg:
            self.rules_fg_label.set_text(f'Observed foreground app: {friendly_app(fg)} ({fg})')
        else:
            self.rules_fg_label.set_text('Observed foreground app: none (switch to any app to inspect its ID)')

        clear_children(self.rules_lists_box)
        sections = [
            ('blocked_sites', 'Research Blocked Sites (Browser)', 'Blocked immediately in connected browsers during Research mode (e.g. reddit.com).', 'domain.com'),
            ('allowed_sites', 'Closed Work Allowed Sites', 'Only these domains and subdomains remain accessible in Closed work.', 'arxiv.org'),
            ('blocked_apps', 'Research Blocked Apps', 'App IDs automatically minimized during Research mode.', 'app-id'),
            ('allowed_apps', 'Closed Work Allowed Apps', 'Only these app IDs stay visible during Closed work.', 'app-id'),
            ('excluded_sites', 'Excluded Sites (Privacy)', 'Hostnames omitted from your local activity timeline.', 'domain.com'),
        ]
        for key, title, subtitle, placeholder in sections:
            card = self._make_rule_editor(key, title, subtitle, placeholder)
            self.rules_lists_box.pack_start(card, False, False, 0)

        # Read-only display of root-owned system domains
        sys_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sys_card.get_style_context().add_class('fd-card')
        sys_head = Gtk.Label(label='System Hostname Blocks (/etc/focusdesk/domains — root-owned)', xalign=0)
        sys_head.get_style_context().add_class('fd-section')
        sys_card.pack_start(sys_head, False, False, 0)
        domains = system_domains()
        sys_text = ', '.join(domains) if domains else 'No active system domains (run sudoedit /etc/focusdesk/domains to add)'
        sys_lbl = Gtk.Label(label=sys_text, xalign=0, wrap=True, selectable=True)
        sys_lbl.get_style_context().add_class('fd-muted')
        sys_card.pack_start(sys_lbl, False, False, 0)
        self.rules_lists_box.pack_start(sys_card, False, False, 0)
        self.rules_lists_box.show_all()

        # Schedule list
        clear_children(self.schedule_list_box)
        slots = self.app.cfg.get('schedule', [])
        if not slots:
            empty = Gtk.Label(label='No recurring schedules configured.', xalign=0)
            empty.get_style_context().add_class('fd-muted')
            self.schedule_list_box.pack_start(empty, False, False, 0)
        for idx, slot in enumerate(slots):
            row = Gtk.Box(spacing=8)
            row.get_style_context().add_class('fd-row')
            days_txt = ', '.join(DAY_LABELS[d] for d in slot['days']) if slot['days'] else 'No days'
            prof = slot.get('profile', self.app.cfg['profile'])
            task = slot.get('task') or self.app.cfg['task']
            enabled = slot.get('enabled', True)
            lbl = Gtk.Label(label=f"{slot['time']} · {days_txt} · {prof} · {task}", xalign=0, wrap=True)
            if not enabled:
                lbl.get_style_context().add_class('fd-muted')
            row.pack_start(lbl, True, True, 0)
            row.pack_end(make_button('Remove', lambda i=idx: self._remove_schedule_slot(i), 'fd-mini'), False, False, 0)
            toggle_lbl = 'Disable' if enabled else 'Enable'
            row.pack_end(make_button(toggle_lbl, lambda i=idx: self._toggle_schedule_slot(i), 'fd-mini'), False, False, 0)
            self.schedule_list_box.pack_start(row, False, False, 0)
        self.schedule_list_box.show_all()
        self.idle_spin.set_value(self.app.cfg.get('idle_minutes', 3))
        self.daily_goal_spin.set_value(self.app.cfg.get('daily_goal_minutes', 120))
        self.cooldown_spin.set_value(self.app.cfg.get('stop_cooldown_seconds', 8))
        self.halfway_chk.set_active(self.app.cfg.get('halfway_nudge', True))
        self.winddown_chk.set_active(self.app.cfg.get('winddown_nudge', True))
        self.drift_chk.set_active(self.app.cfg.get('drift_alerts', True))

    def _make_rule_editor(self, key, title, subtitle, placeholder):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.get_style_context().add_class('fd-card')
        head = Gtk.Label(label=title, xalign=0)
        head.get_style_context().add_class('fd-section')
        card.pack_start(head, False, False, 0)
        sub = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        sub.get_style_context().add_class('fd-muted')
        card.pack_start(sub, False, False, 0)

        items = self.app.cfg.get(key, [])
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(6)
        flow.set_row_spacing(4)
        flow.set_column_spacing(6)
        for item in items:
            chip = Gtk.Box(spacing=4)
            chip.get_style_context().add_class('fd-badge')
            lbl = Gtk.Label(label=item)
            chip.pack_start(lbl, False, False, 0)
            rm = make_button('×', lambda v=item, k=key: self.app.modify_list_rule(k, v, remove=True), 'fd-mini')
            chip.pack_end(rm, False, False, 0)
            flow.add(chip)
        if not items:
            none_lbl = Gtk.Label(label='None configured', xalign=0)
            none_lbl.get_style_context().add_class('fd-muted')
            card.pack_start(none_lbl, False, False, 0)
        else:
            card.pack_start(flow, False, False, 0)

        add_row = Gtk.Box(spacing=6)
        entry = Gtk.Entry(placeholder_text=placeholder)
        def do_add(*_):
            val = entry.get_text().strip()
            if val:
                if 'sites' in key:
                    val = val.lower().removeprefix('https://').removeprefix('http://').split('/')[0]
                self.app.modify_list_rule(key, val, remove=False)
                entry.set_text('')

        entry.connect('activate', do_add)
        add_row.pack_start(entry, True, True, 0)
        add_row.pack_end(make_button('Add', do_add, 'fd-mini'), False, False, 0)
        card.pack_start(add_row, False, False, 0)
        return card

    def _add_fg_rule(self, key):
        fg = self.app.desktop.app if self.app.desktop else ''
        if fg and not matches(fg, ['focusdesk', 'desk.py', 'org.focusdesk.desktop']):
            self.app.modify_list_rule(key, fg, remove=False)
        else:
            overlay('No target window', 'Switch briefly to the app you want to add, or enter its app ID below.')

    def _add_schedule_slot(self):
        days = [i for i, chk in enumerate(self.sched_day_checks) if chk.get_active()]
        if not days:
            overlay('Select days', 'Pick at least one weekday for the recurring schedule.')
            return
        raw_time = self.sched_time_entry.get_text().strip()
        try:
            norm_time = dt.datetime.strptime(raw_time, '%H:%M').strftime('%H:%M')
        except ValueError:
            overlay('Invalid time', 'Enter time in 24-hour HH:MM format, e.g. 09:30.')
            return
        prof = self.sched_prof_combo.get_active_text() or 'research'
        task = self.sched_task_entry.get_text().strip() or self.app.cfg['task']
        slot = {'days': days, 'time': norm_time, 'profile': prof, 'task': task, 'enabled': True}
        self.app.update_config(lambda d: d['schedule'].append(slot))
        self.sched_task_entry.set_text('')

    def _remove_schedule_slot(self, idx):
        def rm(d):
            if 0 <= idx < len(d['schedule']):
                d['schedule'].pop(idx)

        self.app.update_config(rm)

    def _toggle_schedule_slot(self, idx):
        def tog(d):
            if 0 <= idx < len(d['schedule']):
                d['schedule'][idx]['enabled'] = not d['schedule'][idx].get('enabled', True)

        self.app.update_config(tog)

    def _save_behavior_settings(self):
        idle_val = self.idle_spin.get_value_as_int()
        goal_val = self.daily_goal_spin.get_value_as_int()
        cool_val = self.cooldown_spin.get_value_as_int()
        half = self.halfway_chk.get_active()
        wind = self.winddown_chk.get_active()
        drift = self.drift_chk.get_active()
        old_idle = self.app.cfg.get('idle_minutes', 3)
        self.app.update_config(
            lambda d: d.update(
                idle_minutes=idle_val,
                daily_goal_minutes=goal_val,
                stop_cooldown_seconds=cool_val,
                halfway_nudge=half,
                winddown_nudge=wind,
                drift_alerts=drift,
            )
        )
        if idle_val != old_idle:
            self.app.reconnect_desktop()
        overlay('Settings saved', 'Updated focus behavior and nudge preferences.', duration=4)

    def _open_settings_json(self):
        editor = Gio.AppInfo.get_default_for_type('text/plain', False)
        if editor:
            editor.launch([Gio.File.new_for_path(str(CONF / 'settings.json'))], None)
        else:
            overlay('Open settings file', str(CONF / 'settings.json'))

    # ------------------------------------------------------------------
    # Insights Tab
    # ------------------------------------------------------------------
    def _set_insights_days(self, days):
        self.insights_days = days
        self._refresh_insights()

    def _refresh_insights(self):
        for d, btn in self.period_btns.items():
            ctx = btn.get_style_context()
            if d == self.insights_days:
                ctx.add_class('fd-pill-active')
            else:
                ctx.remove_class('fd-pill-active')

        data = metrics(self.app.db, days=self.insights_days)
        self.kpi_labels['focus'].set_text(format_duration(data['focus_seconds']))
        self.kpi_labels['sessions'].set_text(f"{data['completed_sessions']} / {data['total_sessions']}")
        self.kpi_labels['saves'].set_text(str(data['saves_count']))
        self.kpi_labels['active'].set_text(format_duration(data['active_seconds']))
        self.kpi_labels['paper'].set_text(
            f"{format_duration(data['paper_seconds'])} / {format_duration(data['idle_seconds'])}"
        )

        # 7-Day Focus Rhythm (non-punitive consistency bars)
        clear_children(self.rhythm_card)
        rhythm_head = Gtk.Label(label='7-day focus rhythm (consistency without punitive streak resets)', xalign=0)
        rhythm_head.get_style_context().add_class('fd-section')
        self.rhythm_card.pack_start(rhythm_head, False, False, 0)
        rhythm = seven_day_rhythm(self.app.db)
        goal_sec = max(60, self.app.cfg.get('daily_goal_minutes', 120) * 60)
        rhythm_grid = Gtk.Box(spacing=8, homogeneous=True)
        for day_info in rhythm:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            col.get_style_context().add_class('fd-row')
            col.pack_start(Gtk.Label(label=day_info['label'], xalign=0.5), False, False, 0)
            bar = Gtk.ProgressBar()
            bar.set_fraction(min(1.0, day_info['focus_seconds'] / goal_sec))
            col.pack_start(bar, False, False, 0)
            dur = format_duration(day_info['focus_seconds']) if day_info['focus_seconds'] else '0m'
            sub = Gtk.Label(label=f"{dur} ({day_info['sessions']})", xalign=0.5)
            sub.get_style_context().add_class('fd-muted')
            col.pack_start(sub, False, False, 0)
            rhythm_grid.pack_start(col, True, True, 0)
        self.rhythm_card.pack_start(rhythm_grid, False, False, 0)
        self.rhythm_card.show_all()

        notes = []
        if data['best_hour']:
            notes.append(
                f"Best focus window: {data['best_hour'][0]}:00 ({data['best_hour'][1]} targets reached)."
            )
        if data['drained_count']:
            notes.append(
                f"Drained sessions: {data['drained_count']}. Consider longer breaks or shorter blocks."
            )
        if self.insights_days >= 7 and data['sites']:
            notes.append(f"Top site: {data['sites'][0][0]} — check whether it supports your goal.")
        if notes:
            self.coaching_label.set_text('  ·  '.join(notes))
            self.coaching_label.set_visible(True)
        else:
            self.coaching_label.set_visible(False)

        # Top Apps
        clear_children(self.apps_card)
        apps_head = Gtk.Label(label='Foreground apps', xalign=0)
        apps_head.get_style_context().add_class('fd-section')
        self.apps_card.pack_start(apps_head, False, False, 0)
        if not data['apps']:
            self.apps_card.pack_start(Gtk.Label(label='No app samples recorded in this period.', xalign=0), False, False, 0)
        else:
            top_sec = max(s for _, s in data['apps']) or 1
            for app_id, sec in data['apps'][:8]:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class('fd-row')
                name = friendly_app(app_id)
                label_txt = name if name == app_id else f'{name} ({app_id})'
                lbl = Gtk.Label(label=label_txt, xalign=0)
                lbl.set_width_chars(24)
                row.pack_start(lbl, False, False, 0)
                bar = Gtk.ProgressBar()
                bar.set_fraction(sec / top_sec)
                row.pack_start(bar, True, True, 0)
                dur_lbl = Gtk.Label(label=format_duration(sec), xalign=1)
                dur_lbl.set_width_chars(8)
                row.pack_start(dur_lbl, False, False, 0)
                if app_id not in ('Paper / whiteboard', 'focusdesk', 'desk.py'):
                    is_blk = matches(app_id, self.app.cfg['blocked_apps'])
                    blk_btn = make_button(
                        'Unblock' if is_blk else 'Block',
                        lambda a=app_id, b=is_blk: self.app.modify_list_rule('blocked_apps', a, remove=b),
                        'fd-mini',
                    )
                    row.pack_end(blk_btn, False, False, 0)
                    is_alw = matches(app_id, self.app.cfg['allowed_apps'])
                    alw_btn = make_button(
                        'Allowed' if is_alw else 'Allow',
                        lambda a=app_id, b=is_alw: self.app.modify_list_rule('allowed_apps', a, remove=b),
                        'fd-mini',
                    )
                    row.pack_end(alw_btn, False, False, 0)
                self.apps_card.pack_start(row, False, False, 0)
        self.apps_card.show_all()

        # Top Sites
        clear_children(self.sites_card)
        sites_head = Gtk.Label(label='Websites within browser time', xalign=0)
        sites_head.get_style_context().add_class('fd-section')
        self.sites_card.pack_start(sites_head, False, False, 0)
        if not data['sites']:
            self.sites_card.pack_start(Gtk.Label(label='No website activity recorded yet.', xalign=0), False, False, 0)
        else:
            top_sec = max(s for _, s in data['sites']) or 1
            for host, sec in data['sites'][:8]:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class('fd-row')
                lbl = Gtk.Label(label=host, xalign=0)
                lbl.set_width_chars(24)
                row.pack_start(lbl, False, False, 0)
                bar = Gtk.ProgressBar()
                bar.set_fraction(sec / top_sec)
                row.pack_start(bar, True, True, 0)
                dur_lbl = Gtk.Label(label=format_duration(sec), xalign=1)
                dur_lbl.set_width_chars(8)
                row.pack_start(dur_lbl, False, False, 0)
                is_blk = host in self.app.cfg.get('blocked_sites', [])
                row.pack_end(
                    make_button(
                        'Unblock' if is_blk else 'Block',
                        lambda h=host, b=is_blk: self.app.modify_list_rule('blocked_sites', h, remove=b),
                        'fd-mini',
                    ),
                    False,
                    False,
                    0,
                )
                is_alw = host in self.app.cfg.get('allowed_sites', [])
                row.pack_end(
                    make_button(
                        'Allowed' if is_alw else 'Allow',
                        lambda h=host, b=is_alw: self.app.modify_list_rule('allowed_sites', h, remove=b),
                        'fd-mini',
                    ),
                    False,
                    False,
                    0,
                )
                self.sites_card.pack_start(row, False, False, 0)
        self.sites_card.show_all()

        # Recent Sessions
        clear_children(self.sessions_card)
        sess_head = Gtk.Label(label='Recent focus sessions', xalign=0)
        sess_head.get_style_context().add_class('fd-section')
        self.sessions_card.pack_start(sess_head, False, False, 0)
        sessions = recent_sessions(self.app.db, limit=12)
        if not sessions:
            self.sessions_card.pack_start(Gtk.Label(label='No focus sessions yet.', xalign=0), False, False, 0)
        else:
            energy_names = {0: '', 1: 'Fresh', 2: 'Okay', 3: 'Drained'}
            for sess in sessions:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class('fd-row')
                when = dt.datetime.fromtimestamp(sess['start']).strftime('%b %d %H:%M')
                parts = [
                    when,
                    format_duration(sess['duration_sec']),
                    sess['profile'],
                    sess['status'],
                ]
                if sess['outcome']:
                    parts.append(sess['outcome'])
                if sess['fatigue']:
                    parts.append(energy_names.get(sess['fatigue'], ''))
                meta = ' · '.join(p for p in parts if p)
                text = f"{sess['task'] or 'Untitled'}\n{meta}"
                if sess['note']:
                    text += f"\nNext step: {sess['note']}"
                lbl = Gtk.Label(label=text, xalign=0, wrap=True)
                row.pack_start(lbl, True, True, 0)
                row.pack_end(make_button('Edit', lambda s=sess: self._edit_session_dialog(s), 'fd-mini'), False, False, 0)
                self.sessions_card.pack_start(row, False, False, 0)
        self.sessions_card.show_all()

    def _edit_session_dialog(self, sess):
        dlg = Gtk.Dialog(title='Edit session log', transient_for=self, modal=True)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dlg.get_style_context().add_class('fd-root')
        area = dlg.get_content_area()
        area.set_spacing(8)
        area.set_border_width(16)

        area.pack_start(Gtk.Label(label=sess['task'] or 'Untitled', xalign=0, wrap=True), False, False, 0)
        outcome_cb = Gtk.ComboBoxText()
        choices = ['Reached target', 'Made progress', 'Blocked']
        for c in choices:
            outcome_cb.append_text(c)
        outcome_cb.set_active(choices.index(sess['outcome']) if sess['outcome'] in choices else 1)
        area.pack_start(outcome_cb, False, False, 0)

        note_entry = Gtk.Entry(text=sess['note'], placeholder_text='Next step when you return')
        area.pack_start(note_entry, False, False, 0)

        fatigue_cb = Gtk.ComboBoxText()
        for f in ('Energy · skip', 'Fresh', 'Okay', 'Drained'):
            fatigue_cb.append_text(f)
        fatigue_cb.set_active(sess['fatigue'] if 0 <= sess['fatigue'] <= 3 else 0)
        area.pack_start(fatigue_cb, False, False, 0)

        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            self.app.update_session(
                sess['start'],
                outcome=outcome_cb.get_active_text(),
                note=note_entry.get_text().strip(),
                fatigue=fatigue_cb.get_active(),
            )
            self._refresh_insights()
        dlg.destroy()

    def _export_json(self):
        chooser = Gtk.FileChooserDialog(
            title='Export Focusdesk History',
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        chooser.set_current_name(f'focusdesk-export-{dt.date.today().isoformat()}.json')
        if chooser.run() == Gtk.ResponseType.OK:
            dest = chooser.get_filename()
            export_history(self.app.db, dest)
            overlay('Export complete', dest, duration=5)
        chooser.destroy()

    def _confirm_erase(self):
        dlg = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text='Delete saved local activity and session history?',
        )
        dlg.format_secondary_text('This clears your recorded timeline, session outcomes, and notes. Your settings.json rules are preserved.')
        dlg.add_buttons('Keep History', Gtk.ResponseType.CANCEL, 'Delete History', Gtk.ResponseType.OK)
        if dlg.run() == Gtk.ResponseType.OK:
            self.app.db.executescript('DELETE FROM activity; DELETE FROM sessions; VACUUM;')
            self.refresh_all()
        dlg.destroy()

    # ------------------------------------------------------------------
    # Timeline Tab
    # ------------------------------------------------------------------
    def _set_tl_day(self, yesterday):
        self.timeline_yesterday = yesterday
        self._refresh_timeline()

    def _toggle_tl_grouped(self):
        self.timeline_grouped = not self.timeline_grouped
        self._refresh_timeline()

    def _mark_latest_paper(self):
        day = dt.date.today() - dt.timedelta(days=1 if self.timeline_yesterday else 0)
        stretch = latest_idle_stretch(self.app.db, day_date=day)
        if not stretch:
            overlay('No idle stretch', 'No recorded idle stretch found for that day.')
            return
        relabel_idle_stretch(self.app.db, stretch['rowids'])
        self.refresh_all()

    def _refresh_timeline(self):
        for btn, active in (
            (self.tl_today_btn, not self.timeline_yesterday),
            (self.tl_yest_btn, self.timeline_yesterday),
            (self.tl_group_btn, self.timeline_grouped),
        ):
            ctx = btn.get_style_context()
            if active:
                ctx.add_class('fd-pill-active')
            else:
                ctx.remove_class('fd-pill-active')
        self.tl_group_btn.set_label('Grouped blocks' if self.timeline_grouped else 'Detailed stream')

        day = dt.date.today() - dt.timedelta(days=1 if self.timeline_yesterday else 0)
        stretch = latest_idle_stretch(self.app.db, day_date=day)
        if stretch:
            s_t = dt.datetime.fromtimestamp(stretch['start']).strftime('%H:%M')
            e_t = dt.datetime.fromtimestamp(stretch['end']).strftime('%H:%M')
            self.paper_preview_label.set_text(
                f"Latest idle stretch: {s_t}–{e_t} ({format_duration(stretch['seconds'])})"
            )
            self.paper_btn.set_sensitive(True)
        else:
            self.paper_preview_label.set_text('No recorded idle stretch found for this day.')
            self.paper_btn.set_sensitive(False)

        clear_children(self.timeline_rows_box)
        blocks = timeline_blocks(self.app.db, day_date=day, grouped=self.timeline_grouped)
        if not blocks:
            lbl = Gtk.Label(label='Your timeline will appear here as you use the laptop.', xalign=0)
            lbl.get_style_context().add_class('fd-muted')
            self.timeline_rows_box.pack_start(lbl, False, False, 0)
        else:
            for b in blocks[:200]:
                row = Gtk.Box(spacing=10)
                row.get_style_context().add_class('fd-row')
                s_t = dt.datetime.fromtimestamp(b['start']).strftime('%H:%M')
                e_t = dt.datetime.fromtimestamp(b['end']).strftime('%H:%M')
                time_lbl = Gtk.Label(label=f'{s_t}–{e_t}', xalign=0)
                time_lbl.set_width_chars(12)
                row.pack_start(time_lbl, False, False, 0)

                dur_lbl = Gtk.Label(label=format_duration(b['seconds']), xalign=0)
                dur_lbl.get_style_context().add_class('fd-badge')
                row.pack_start(dur_lbl, False, False, 0)

                app_txt = friendly_app(b['app'])
                if b['domain']:
                    app_txt += f" · {b['domain']}"
                row.pack_start(Gtk.Label(label=app_txt, xalign=0, wrap=True), True, True, 0)
                self.timeline_rows_box.pack_start(row, False, False, 0)
        self.timeline_rows_box.show_all()

    # ------------------------------------------------------------------
    # Setup & Health Tab
    # ------------------------------------------------------------------
    def _copy_text(self, text, label='Copied'):
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clip.set_text(text, -1)
        overlay(label, text, duration=3)

    def _refresh_setup(self):
        clear_children(self.setup_box)

        # 1. COSMIC Desktop
        cosmic_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        cosmic_card.get_style_context().add_class('fd-card')
        cosmic_head = Gtk.Label(label='COSMIC Wayland Integration', xalign=0)
        cosmic_head.get_style_context().add_class('fd-section')
        cosmic_card.pack_start(cosmic_head, False, False, 0)
        if self.app.desktop:
            caps = self.app.desktop.capabilities()
            lines = [
                f"Wayland connection: Active (tracking {caps['windows']} windows)",
                f"App ID events (zcosmic_toplevel_info_v1): {'Yes' if caps['toplevel_info'] else 'No'}",
                f"Window minimization (zcosmic_toplevel_manager_v1): {'Yes' if caps['can_minimize'] else 'No'}",
                f"Idle detection (ext_idle_notifier_v1): {'Yes' if caps['idle_notifier'] else 'No'}",
                f"Current active app: {caps['active_app'] or 'none'}",
            ]
        else:
            err = self.app.cosmic_error or 'Waiting to connect to Wayland compositor'
            lines = [f'Wayland connection: Unavailable ({err})']
        cosmic_card.pack_start(Gtk.Label(label='\n'.join(lines), xalign=0, wrap=True), False, False, 0)
        self.setup_box.pack_start(cosmic_card, False, False, 0)

        # 2. Guard Service
        guard_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        guard_card.get_style_context().add_class('fd-card')
        guard_head = Gtk.Label(label='System Guard Service (/run/focusdesk/control)', xalign=0)
        guard_head.get_style_context().add_class('fd-section')
        guard_card.pack_start(guard_head, False, False, 0)
        try:
            st = guard('status')
            end_desc = dt.datetime.fromtimestamp(st['end']).strftime('%H:%M:%S') if st.get('end') else 'inactive'
            g_text = f"Status: Connected · Active lease: {end_desc} · System domains: {len(system_domains())}"
        except (OSError, ValueError) as e:
            g_text = f'Status: Unavailable ({e})\nCheck: systemctl status focusdesk-guard'
        guard_card.pack_start(Gtk.Label(label=g_text, xalign=0, wrap=True), False, False, 0)
        self.setup_box.pack_start(guard_card, False, False, 0)

        # 3. Browser Companion
        br_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        br_card.get_style_context().add_class('fd-card')
        br_head = Gtk.Label(label='Browser Companion Extension', xalign=0)
        br_head.get_style_context().add_class('fd-section')
        br_card.pack_start(br_head, False, False, 0)
        clients = self.app.clients()
        if clients:
            desc = ', '.join(f"{c.get('family', 'browser')} (host: {c.get('host') or 'idle'})" for c in clients)
            br_card.pack_start(Gtk.Label(label=f'Connected ({len(clients)}): {desc}', xalign=0, wrap=True), False, False, 0)
        else:
            br_card.pack_start(
                Gtk.Label(
                    label='No browser companion connected right now. Load the extension in Chromium/Chrome/Brave or Firefox:',
                    xalign=0,
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        for label, path in (
            ('Chromium / Chrome / Brave (Load unpacked):', '/usr/local/lib/focusdesk/extension'),
            ('Firefox (about:debugging -> Temporary Add-on):', '/usr/local/lib/focusdesk/firefox/manifest.json'),
        ):
            row = Gtk.Box(spacing=8)
            row.get_style_context().add_class('fd-row')
            row.pack_start(Gtk.Label(label=f'{label}\n{path}', xalign=0, wrap=True), True, True, 0)
            row.pack_end(make_button('Copy Path', lambda p=path: self._copy_text(p), 'fd-mini'), False, False, 0)
            br_card.pack_start(row, False, False, 0)

        self.setup_box.pack_start(br_card, False, False, 0)
        self.setup_box.show_all()
