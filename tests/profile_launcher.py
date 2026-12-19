"""Measure a selected task moving from the second to the 280th search result."""
from pathlib import Path
import statistics
import sys
import time
from types import SimpleNamespace

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import launcher
from test_ui_smoke import _find_widgets


def settle():
    # Give GTK frame ticks time to allocate rows outside the timed section.
    for _ in range(5):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(.01)


def sample():
    items = [dict(kind='work', title=f'Report {i}', work_id=i, kind_label='Task',
                  subtitle='Next step') for i in range(300)]
    app = SimpleNamespace(state={}, db=SimpleNamespace(total_changes=1))
    dlg = launcher.open_palette_dialog(
        None, app, collect_items=lambda *a, **kw: [dict(item) for item in items],
        open_uri=print, execute_item=print, styled=lambda widget, style: widget,
        clear_children=lambda box: [box.remove(row) for row in box.get_children()])
    try:
        box = _find_widgets(dlg, Gtk.ListBox)[0]
        entry = _find_widgets(dlg, Gtk.Entry)[0]
        adj = _find_widgets(dlg, Gtk.ScrolledWindow)[0].get_vadjustment()
        entry.set_text('Report')
        box.select_row(box.get_row_at_index(1))
        settle()
        item = items.pop(1)
        item['title'] = 'Report moved'
        items.insert(279, item)
        app.db.total_changes += 1
        key = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        key.keyval = Gdk.KEY_Return
        key.state = 0
        start = time.perf_counter()
        entry.emit('key-press-event', key)
        ms = (time.perf_counter() - start) * 1000
        settle()
        row = box.get_selected_row()
        bounds = row.get_allocation()
        selected = item['title'] in [label.get_text() for label in _find_widgets(row, Gtk.Label)]
        visible = adj.get_value() <= bounds.y and bounds.y + bounds.height <= adj.get_value() + adj.get_page_size()
        return ms, len(box.get_children()), selected and visible
    finally:
        dlg.destroy()


if __name__ == '__main__':
    times, rows, visible = zip(*(sample() for _ in range(5)))
    print(f'Median {statistics.median(times):.2f} ms, {statistics.median(rows)} rows, '
          f'selected task visible {sum(visible)}/{len(visible)}')
