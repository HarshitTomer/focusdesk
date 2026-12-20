"""GTK3 Quick Launcher (Ctrl+K) dialog; pure catalog and matching live in launcher_data.py."""
import time

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GLib, Gtk, Pango

from launcher_data import (
    KIND_LABELS,
    PALETTE_TABS,
    _MAX_RECENT_SELECTIONS,
    _RECENT_SELECTIONS,
    _SELECTION_SEQ,
    _disambiguate_duplicates,
    _filter_palette,
    _item_key,
    _palette_match_score,
    _record_selection,
    _selection_recency,
    due_text,
    enter_hint,
    palette_items,
)


def _enclosing_scroll(widget):
    """Return the nearest ancestor Gtk.ScrolledWindow, or None."""
    node = widget
    while node is not None:
        if isinstance(node, Gtk.ScrolledWindow):
            return node
        node = node.get_parent()
    return None


def _capture_focus_state(parent):
    """Snapshot focused widget, editable selection/cursor, and enclosing scroll position."""
    prior_focus = parent.get_focus() if parent is not None else None
    if prior_focus is None:
        return None
    editable_state = None
    if isinstance(prior_focus, Gtk.Editable):
        try:
            bounds = prior_focus.get_selection_bounds()
        except Exception:
            bounds = ()
        try:
            cursor = prior_focus.get_position()
        except Exception:
            cursor = None
        editable_state = (bounds, cursor)
    scroll = _enclosing_scroll(prior_focus)
    scroll_pos = scroll.get_vadjustment().get_value() if scroll is not None else None
    return (prior_focus, editable_state, scroll, scroll_pos)


def _restore_focus_state(snapshot):
    if not snapshot:
        return
    prior_focus, editable_state, scroll, scroll_pos = snapshot
    if hasattr(prior_focus, 'in_destruction') and prior_focus.in_destruction():
        return
    if not prior_focus.get_mapped():
        return
    prior_focus.grab_focus()
    if editable_state is not None and isinstance(prior_focus, Gtk.Editable):
        bounds, cursor = editable_state
        if bounds and len(bounds) == 2:
            prior_focus.select_region(*(bounds[::-1] if cursor == bounds[0] else bounds))
        elif cursor is not None:
            prior_focus.set_position(cursor)
    if scroll is not None and scroll_pos is not None:
        scroll.get_vadjustment().set_value(scroll_pos)


def open_palette_dialog(
    parent,
    app,
    *,
    collect_items=palette_items,
    filter_items=_filter_palette,
    open_uri,
    execute_item,
    styled,
    clear_children,
    external_revision=lambda: None,
):
    """Build, populate, and display the Quick Launcher dialog; return it."""
    focus_snapshot = _capture_focus_state(parent)
    dlg = Gtk.Dialog(title='Quick Launcher', transient_for=parent, modal=True)
    dlg.set_default_size(580, 420)
    dlg.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)

    area = dlg.get_content_area()
    area.set_spacing(10)
    area.set_border_width(14)

    search_entry = Gtk.Entry(placeholder_text='Search tasks, courses, goals or commands…')
    search_entry.get_accessible().set_name('Search Focusdesk')
    search_entry.get_style_context().add_class('fd-search')
    area.pack_start(search_entry, False, False, 0)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.get_style_context().add_class('fd-palette-frame')
    scroll.set_min_content_height(280)
    listbox = Gtk.ListBox()
    listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
    listbox.set_activate_on_single_click(True)
    listbox.get_style_context().add_class('fd-palette-list')
    scroll.add(listbox)
    area.pack_start(scroll, True, True, 0)

    footer = Gtk.Box(spacing=12)
    hint = styled(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END), 'fd-item-title')
    footer.pack_start(hint, True, True, 0)
    keys = styled(Gtk.Label(label='↑↓ Move   ·   Esc Close'), 'fd-muted')
    footer.pack_end(keys, False, False, 0)
    area.pack_start(footer, False, False, 0)

    batch = 40
    first = 0
    pending_scroll = None
    rendered_items = []
    matches = []
    catalog = []
    revision = None
    automatic_row = None

    def current_revision():
        state = app.state
        boundary = getattr(catalog, 'next_change_at', None)
        return (state.get('phase', 'ready'), bool(state.get('extended')), state.get('start'),
                state.get('work_id'), app.db.total_changes, external_revision(),
                int(time.time() // 60), bool(boundary and time.time() >= boundary.timestamp()))

    def update_hint(item=None):
        if item is None:
            idx = selected_index()
            item = rendered_items[idx] if 0 <= idx < len(rendered_items) else None
        keys.set_text('↑↓ Move   ·   Esc Close' if item else 'Esc Close')
        if item is None:
            hint.set_text('Try another search')
            return
        action = enter_hint(item, phase=app.state.get('phase'), active_work_id=app.state.get('work_id'))
        hint.set_text(f'Enter: {action}')
        if item.get('resource'):
            hint.set_text(f'Enter: {action}   ·   Shift+Enter: open link')

    def populate(*, preserve_selection=False, filtering=False):
        nonlocal catalog, revision, automatic_row, first, pending_scroll
        pending_scroll = None
        first = 0
        # Follow the best match while typing unless the user picked a row.
        prev_row = listbox.get_selected_row()
        explicit = prev_row is not None and prev_row is not automatic_row
        automatic_row = None
        if not explicit and not preserve_selection:
            prev_row = None
        prev_item = (rendered_items[prev_row.get_index()]
                     if prev_row is not None and 0 <= prev_row.get_index() < len(rendered_items)
                     else None)
        matches.clear()
        rendered_items.clear()
        clear_children(listbox)
        latest = revision if filtering else current_revision()
        if latest != revision:
            catalog = collect_items(app.db, phase=latest[0], extended=latest[1])
            revision = current_revision()
        matches.extend(filter_items(catalog, search_entry.get_text()))
        if not matches:
            scroll.get_vadjustment().set_value(0)
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            row.set_can_focus(False)
            empty = styled(Gtk.Label(label='No matching items', xalign=0), 'fd-muted')
            empty.set_margin_top(12)
            empty.set_margin_bottom(12)
            empty.set_margin_start(12)
            row.add(empty)
            listbox.add(row)
            listbox.show_all()
            update_hint(None)
            return
        target_idx = None
        if prev_item is not None:
            prev_key = _item_key(prev_item)
            if prev_key is not None:
                target_idx = next(
                    (i for i, it in enumerate(matches) if _item_key(it) == prev_key),
                    None,
                )
            elif prev_item in matches:
                target_idx = matches.index(prev_item)
        restored = target_idx is not None and explicit
        target_idx = target_idx or 0
        # Start around a deep match instead of constructing every preceding row.
        first = min(max(0, target_idx - batch // 2), max(0, len(matches) - batch))
        render_more()
        row = listbox.get_row_at_index(target_idx - first)
        if not restored:
            automatic_row = row
        select(row)
        update_hint(matches[target_idx])

    def render_more(*, backwards=False):
        nonlocal first
        if backwards:
            start, stop = max(0, first - batch), first
            first = start
        else:
            start = first + len(rendered_items)
            stop = start + batch
        for index, item in enumerate(matches[start:stop]):
            row = Gtk.ListBoxRow()
            row.set_can_focus(False)
            row.get_style_context().add_class('fd-palette-row')
            hbox = Gtk.Box(spacing=10)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            title_lbl = Gtk.Label(label=item['title'], xalign=0, ellipsize=Pango.EllipsizeMode.END)
            styled(title_lbl, 'fd-palette-title')
            vbox.pack_start(title_lbl, False, False, 0)
            subtitle = (item.get('subtitle') or '').removeprefix(item['kind_label'] + ' · ')
            if subtitle and subtitle != item['kind_label']:
                sub_lbl = styled(
                    Gtk.Label(label=subtitle, xalign=0, ellipsize=Pango.EllipsizeMode.END),
                    'fd-muted',
                )
                vbox.pack_start(sub_lbl, False, False, 0)
            hbox.pack_start(vbox, True, True, 0)
            kind = item['kind_label'] + ('  ↗' if item.get('resource') else '')
            hbox.pack_end(styled(Gtk.Label(label=kind), 'fd-palette-kind'), False, False, 0)
            row.add(hbox)
            if backwards:
                listbox.insert(row, index)
                rendered_items.insert(index, item)
            else:
                listbox.add(row)
                rendered_items.append(item)
        listbox.show_all()

    def reveal(row, _allocation=None):
        nonlocal pending_scroll
        if pending_scroll is None or pending_scroll[0] is not row:
            return
        _, anchor = pending_scroll
        pending_scroll = None
        adj = scroll.get_vadjustment()
        bounds = row.get_allocation()
        if anchor is None:
            adj.clamp_page(bounds.y, bounds.y + bounds.height)
        else:
            adj.set_value(bounds.y - anchor)

    def select(row):
        nonlocal pending_scroll
        listbox.select_row(row)
        pending_scroll = (row, None)
        if row.get_allocated_height() > 1:
            reveal(row)
        else:
            # GTK knows the new row's position only after layout.
            row.connect('size-allocate', reveal)

    def on_scroll(adj):
        nonlocal pending_scroll
        if pending_scroll or not rendered_items or not adj.get_page_size():
            return
        if first and adj.get_value() < 100:
            # Prepending must keep the visible rows at the same screen position.
            anchor = listbox.get_row_at_index(0)
            pending_scroll = (anchor, anchor.get_allocation().y - adj.get_value())
            anchor.connect('size-allocate', reveal)
            render_more(backwards=True)
        elif (first + len(rendered_items) < len(matches)
              and adj.get_value() + adj.get_page_size() >= adj.get_upper() - 100):
            render_more()

    scroll.get_vadjustment().connect('value-changed', on_scroll)

    def selected_index():
        row = listbox.get_selected_row()
        if row is None:
            return 0 if rendered_items else -1
        return row.get_index()

    def move_selection(delta):
        if not rendered_items:
            return
        target = max(0, min(len(matches) - 1, first + selected_index() + delta))
        if target < first:
            render_more(backwards=True)
        elif target >= first + len(rendered_items):
            render_more()
        select(listbox.get_row_at_index(target - first))
        update_hint(matches[target])

    def on_row_selected(_lb, row):
        if row is None:
            update_hint(None)
            return
        idx = row.get_index()
        update_hint(rendered_items[idx] if 0 <= idx < len(rendered_items) else None)

    closed_for_action = False
    focus_restored = False

    def restore_focus():
        nonlocal focus_restored
        if focus_restored or closed_for_action:
            return
        focus_restored = True
        _restore_focus_state(focus_snapshot)

    def cancel_dialog():
        dlg.destroy()
        restore_focus()

    def on_response(_dlg, response_id):
        if response_id in (Gtk.ResponseType.DELETE_EVENT, Gtk.ResponseType.CANCEL, Gtk.ResponseType.CLOSE):
            restore_focus()

    def run_selected(open_resource=False, idx=None):
        nonlocal closed_for_action
        if idx is None:
            idx = selected_index()
        if idx < 0 or idx >= len(rendered_items):
            return
        item = rendered_items[idx]
        latest = current_revision()
        if latest != revision:
            candidates = collect_items(app.db, phase=latest[0], extended=latest[1])
            # A timer may have changed under the open dialog. Never apply an
            # old command to a new attempt or launch a different search hit.
            if revision[:4] != latest[:4] or item not in candidates:
                populate(preserve_selection=True)
                keys.set_text('Esc Close')
                hint.set_text('Results changed. Check the selection and press Enter again.')
                return
        if open_resource:
            raw = (item.get('resource') or '').strip()
            if raw:
                _record_selection(item)
                open_uri(raw)
            return
        _record_selection(item)
        closed_for_action = True
        dlg.destroy()
        execute_item(item)

    def on_row_activated(_lb, row):
        run_selected(idx=row.get_index())

    def on_key(_widget, event):
        keyval = event.keyval
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        if keyval == Gdk.KEY_Escape:
            cancel_dialog()
            return True
        if mods == Gdk.ModifierType.CONTROL_MASK and keyval == Gdk.KEY_k:
            search_entry.grab_focus()
            search_entry.select_region(0, -1)
            return True
        if mods and not (mods == Gdk.ModifierType.SHIFT_MASK and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)):
            return False
        if keyval in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down):
            row = listbox.get_selected_row()
            if row:
                height = max(1, row.get_allocated_height())
                step = min(batch, max(1, int(scroll.get_vadjustment().get_page_size() / height)))
                move_selection(-step if keyval == Gdk.KEY_Page_Up else step)
            return True
        if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down, Gdk.KEY_Up, Gdk.KEY_KP_Up):
            move_selection(1 if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down) else -1)
            if not search_entry.has_focus():
                search_entry.grab_focus_without_selecting()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            run_selected(open_resource=bool(mods & Gdk.ModifierType.SHIFT_MASK))
            return True
        return False

    def refresh_time():
        boundary = getattr(catalog, 'next_change_at', None)
        now = time.time()
        if int(now // 60) != revision[-2] or (boundary and now >= boundary.timestamp() and not revision[-1]):
            populate(preserve_selection=True)
        return True

    search_entry.connect('changed', lambda *_: populate(filtering=True))
    search_entry.connect('key-press-event', on_key)
    dlg.connect('key-press-event', on_key)
    dlg.connect('response', on_response)
    listbox.connect('row-activated', on_row_activated)
    listbox.connect('row-selected', on_row_selected)

    populate()
    timer = GLib.timeout_add(500, refresh_time)
    dlg.connect('destroy', lambda *_: GLib.source_remove(timer))
    dlg.show_all()
    search_entry.grab_focus()
    return dlg
