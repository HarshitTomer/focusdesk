"""Anchored overlays, floating timer pill, and Closed Work pause prompt."""
import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, Gtk, Pango

import goal_ui


def styled(widget, name):
    widget.get_style_context().add_class(name)
    return widget


def make_button(text, fn, style_class=None):
    btn = Gtk.Button(label=text, valign=Gtk.Align.CENTER)
    if style_class:
        btn.get_style_context().add_class(style_class)
    btn.connect('clicked', lambda _: fn())
    return btn


def _place_overlay(w, *, center=False, transition=False, pill=False, fullscreen=False):
    """Layer shell positions surfaces on Wayland. Keep ordinary notices passive."""
    w.set_decorated(False)
    w.set_resizable(fullscreen)
    w.set_accept_focus(center)
    w.set_focus_on_map(transition)
    w.set_skip_taskbar_hint(True)
    w.set_skip_pager_hint(True)
    w.set_keep_above(True)
    if center:
        w.set_position(Gtk.WindowPosition.CENTER)
    else:
        w.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
    try:
        gi.require_version('GtkLayerShell', '0.1')
        from gi.repository import GtkLayerShell as Layer
    except (ValueError, ImportError):
        return
    if not Layer.is_supported():
        return
    Layer.init_for_window(w)
    Layer.set_layer(w, Layer.Layer.TOP if pill else Layer.Layer.OVERLAY)
    if fullscreen:
        for edge in (Layer.Edge.TOP, Layer.Edge.RIGHT, Layer.Edge.BOTTOM, Layer.Edge.LEFT):
            Layer.set_anchor(w, edge, True)
        Layer.set_exclusive_zone(w, -1)
    elif not center:
        Layer.set_anchor(w, Layer.Edge.TOP, True)
        Layer.set_margin(w, Layer.Edge.TOP, 12)
        if not pill:
            Layer.set_anchor(w, Layer.Edge.RIGHT, True)
            Layer.set_margin(w, Layer.Edge.RIGHT, 14)
    # Center and transition overlays use on-demand focus so typing in the active
    # editor/terminal is never intercepted or blocked.
    mode = Layer.KeyboardMode.NONE
    if center or transition:
        mode = getattr(Layer.KeyboardMode, 'ON_DEMAND', mode)
    Layer.set_keyboard_mode(w, mode)
    return True


class MiniTimer(Gtk.Window):
    def __init__(self, show_focus, hide_timer, toggle_pause=None, end_break=None):
        super().__init__(title='Focusdesk timer')
        _place_overlay(self, pill=True)
        self.get_style_context().add_class('fd-mini-timer')
        row = Gtk.Box(spacing=3, margin=4)
        self.add(row)
        self.timer = Gtk.Button()
        self.timer.connect('clicked', lambda *_: show_focus())
        content = Gtk.Box(spacing=8)
        self.timer.add(content)
        self.phase = styled(Gtk.Label(), 'fd-mini-phase')
        self.clock = styled(Gtk.Label(), 'fd-mini-clock')
        self.phase.set_width_chars(6)
        self.clock.set_width_chars(6)
        self.task = styled(Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=24,
                                     single_line_mode=True), 'fd-mini-task')
        for child in (self.phase, self.clock, self.task):
            content.add(child)
        row.add(self.timer)
        self.toggle = make_button('', toggle_pause, 'fd-mini-toggle') if toggle_pause else None
        if self.toggle:
            row.add(self.toggle)
        self.end_break = make_button('End break', end_break, 'fd-mini-toggle') if end_break else None
        if self.end_break:
            row.add(self.end_break)
        close = make_button('×', hide_timer, 'fd-mini-hide')
        close.set_tooltip_text('Hide floating timer')
        close.get_accessible().set_name('Hide floating timer')
        row.add(close)
        row.show_all()
        self._context = None
        self.connect('delete-event', lambda *_: hide_timer() or True)

    def update_time(self, text, task='', phase='focus'):
        task = ' '.join(task.split())
        self.clock.set_text(text.split()[-1])
        self.timer.get_accessible().set_name(f'Open Focusdesk · {text} · {task}')
        if self._context == (phase, task) and self.get_visible():
            return
        self._context = (phase, task)
        self.phase.set_text(phase.title())
        self.task.set_text(task)
        self.timer.set_tooltip_text(task or 'Open Focusdesk')
        ctx = self.get_style_context()
        if phase == 'break':
            ctx.add_class('resting')
        else:
            ctx.remove_class('resting')
        if phase == 'paused':
            ctx.add_class('held')
        else:
            ctx.remove_class('held')
        if self.toggle:
            self.toggle.set_label('Resume' if phase == 'paused' else 'Pause')
        self.task.set_visible(bool(task))
        if self.toggle:
            self.toggle.set_visible(phase != 'break')
        if self.end_break:
            self.end_break.set_visible(phase == 'break')
        if not self.get_visible():
            self.show()


def distraction_overlay(app, app_name):
    """A held timer owns this prompt independently of transient notifications."""
    w = Gtk.Window(title='Focus paused')
    layer_backed = _place_overlay(w, center=True, transition=True)
    w.get_style_context().add_class('fd-toast')
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=22)
    w.add(box)
    box.add(styled(Gtk.Label(label='CLOSED WORK   ·   PAUSED', xalign=0), 'fd-eyebrow'))
    box.add(styled(Gtk.Label(label=app.state['task'], xalign=0, wrap=True, max_width_chars=32,
                             wrap_mode=Pango.WrapMode.WORD_CHAR, lines=3, ellipsize=Pango.EllipsizeMode.END), 'fd-title'))
    detail = goal_ui.label(f'{app_name} is outside your allowed apps. Blocking is off until you resume.')
    detail.set_max_width_chars(48)
    box.add(detail)
    capture = Gtk.Box(spacing=6)
    entry = Gtk.Entry(placeholder_text='Save a thought for later…', max_length=240)
    entry.get_accessible().set_name('Thought for later')
    capture.pack_start(entry, True, True, 0)
    hint = goal_ui.label('Enter to return   ·   Esc to stay paused' if not layer_backed else '')
    hint.set_no_show_all(bool(layer_backed))

    def save():
        text = entry.get_text().strip()
        if not text:
            return True
        if not app.park_thought(text):
            hint.set_text('Could not save. Copy your thought or try again.')
            hint.show()
            return False
        entry.set_text('')
        hint.set_text('Saved for later.' if layer_backed else 'Saved for later. Press Enter to return.')
        hint.show()
        return True

    def resume():
        if save() and not app.resume_focus():
            hint.set_text('Still paused. Check Setup in Focusdesk.')
            hint.show()

    def leave(adjust=False):
        if save():
            w.destroy()
            if adjust:
                app._show_focus()

    save_btn = make_button('Save', save)
    save_btn.set_sensitive(False)

    def changed(e):
        writing = bool(e.get_text().strip())
        save_btn.set_sensitive(writing)
        if not layer_backed:
            hint.set_text('Enter to save   ·   Ctrl+Enter to save and return' if writing else
                          'Enter to return   ·   Esc to stay paused')

    entry.connect('changed', changed)
    entry.connect('activate', lambda e: save() if e.get_text().strip() else resume())
    capture.add(save_btn)
    box.add(capture)
    box.add(hint)
    row = Gtk.Box(spacing=6)
    row.add(make_button('Return to work', resume, 'suggested-action'))
    row.add(make_button('Adjust…', lambda: leave(True)))
    row.add(make_button('Stay paused', leave, 'fd-plain'))
    box.add(row)

    def keypress(_, event):
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and event.state & Gdk.ModifierType.CONTROL_MASK:
            resume()
            return True
        if event.keyval == Gdk.KEY_Escape:
            leave()
            return True
        return False

    w.connect('key-press-event', keypress)
    w.connect('delete-event', lambda *_: leave() or True)
    w.connect('destroy', lambda *_: setattr(app, 'intervention', None))
    w.show_all()
    entry.grab_focus()
    return w
