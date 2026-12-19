"""Quick Launcher (Ctrl+K) catalog, matching/scoring, filtering, and GTK3 dialog."""
from collections import OrderedDict
import datetime as dt
import time

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, Gtk, Pango

import academics
import academics_ui
import goals
import worklog


_MAX_RECENT_SELECTIONS = 200
_RECENT_SELECTIONS = OrderedDict()
_SELECTION_SEQ = 0


def _item_key(item):
    """Return a stable identity key for a palette item, or None if unidentifiable."""
    kind = item.get('kind')
    if kind == 'work' and item.get('work_id') is not None:
        return ('work', item['work_id'])
    if kind == 'assessment' and item.get('assessment_id') is not None:
        return ('assessment', item['assessment_id'])
    if kind == 'goal' and item.get('goal_id') is not None:
        return ('goal', item['goal_id'])
    if kind == 'course' and item.get('course_id') is not None:
        return ('course', item['course_id'])
    if kind == 'command' and item.get('command') is not None:
        return ('command', item['command'], item.get('page'))
    ids = (
        item.get('work_id'),
        item.get('assessment_id'),
        item.get('goal_id'),
        item.get('course_id'),
        item.get('command'),
        item.get('page'),
    )
    if any(v is not None for v in ids):
        return (kind,) + ids
    return None


def _record_selection(item):
    """Record an explicit palette selection in memory to break equal-score ties."""
    global _SELECTION_SEQ
    key = _item_key(item)
    if key is None:
        return
    _SELECTION_SEQ += 1
    _RECENT_SELECTIONS[key] = _SELECTION_SEQ
    _RECENT_SELECTIONS.move_to_end(key)
    while len(_RECENT_SELECTIONS) > _MAX_RECENT_SELECTIONS:
        _RECENT_SELECTIONS.popitem(last=False)


def _selection_recency(item):
    key = _item_key(item)
    if key is None:
        return 0
    return _RECENT_SELECTIONS.get(key, 0)


def _disambiguate_duplicates(items, work_meta):
    """Surface course, due date, next step, and ID when titles collide."""
    groups = {}
    for idx, item in enumerate(items):
        title_key = (item.get('title') or '').strip().casefold()
        if title_key:
            groups.setdefault(title_key, []).append(idx)
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        for idx in idxs:
            if idx in work_meta:
                course_tag, due_label, action_label, profile_text, goal_label, wait_label, outcome_label = work_meta[idx]
                ordered = (course_tag, due_label, action_label, profile_text, goal_label, wait_label, outcome_label)
                items[idx]['subtitle'] = ' · '.join(p for p in ordered if p)
        by_sub = {}
        for idx in idxs:
            sub_key = (items[idx].get('subtitle') or '').strip().casefold()
            by_sub.setdefault(sub_key, []).append(idx)
        for sub_idxs in by_sub.values():
            if len(sub_idxs) < 2:
                continue
            for idx in sub_idxs:
                item = items[idx]
                item_id = (
                    item.get('work_id')
                    if item.get('kind') == 'work'
                    else item.get('assessment_id')
                    if item.get('kind') == 'assessment'
                    else item.get('goal_id')
                    if item.get('kind') == 'goal'
                    else item.get('course_id')
                    if item.get('kind') == 'course'
                    else None
                )
                if item_id is not None:
                    sub = (item.get('subtitle') or '').strip()
                    item['subtitle'] = f'{sub} · #{item_id}' if sub else f'#{item_id}'


PALETTE_TABS = (
    (0, 'Focus', 'Focus timer, ready plan, and today'),
    (6, 'Timetable', 'Weekly class schedule and attendance'),
    (7, 'Courses', 'Courses, syllabus topics, and assessments'),
    (8, 'Tasks', 'Assignments, labs, readings, and deadlines'),
    (5, 'Goals', 'Long-term study and habit goals'),
    (2, 'Insights', 'Focus analytics and study comparisons'),
    (3, 'Timeline', 'Activity log and daily timeline'),
    (1, 'Rules', 'Blocked/allowed sites, apps, and behavior'),
    (4, 'Setup', 'Build info, Wayland, guard, and browser status'),
    (9, 'Day', 'Plan your day, repeating routines and open time'),
)


def _palette_match_score(item, q, tokens):
    """Return a sort rank for a palette item against query tokens, or None if unmatched."""
    if not tokens:
        return 0
    q_norm = (q or '').strip().casefold()
    q_compact = ''.join(tokens)
    title = (item.get('title') or '').casefold()
    label = (item.get('label') or '').casefold()
    kind = item.get('kind') or ''
    if 'course_code' in item:
        code = (item.get('course_code') or '').strip().casefold()
    else:
        code = label.split(' · ', 1)[0].strip() if label else ''
    code_exact = bool(code and (code == q_norm or code.replace(' ', '') == q_compact))
    if title == q_norm:
        return -2
    if kind == 'course' and (code_exact or (label and label == q_norm)):
        return -1
    kind_text = f"{kind} {item.get('kind_label') or ''}".casefold()
    haystack = ' '.join(part for part in (title, label, code, kind_text) if part)
    if code_exact:
        if title.startswith(q_norm):
            return 0
        if q_norm in title:
            return 1
        if all(tok in title for tok in tokens):
            return 2
        return 3
    if all(tok in haystack for tok in tokens):
        if title.startswith(q_norm):
            return 4
        if q_norm in title:
            return 5
        if all(tok in title for tok in tokens):
            return 6
        return 7
    if len(tokens) == 1 and tokens[0] in haystack.replace(' ', ''):
        return 8
    return None


def palette_items(db, query='', phase=None, extended=False):
    """Collect and fuzzy-filter Quick Launcher items across tasks, assessments, goals, courses, and commands."""
    items = []
    work_meta = {}
    today_str = dt.date.today().isoformat()
    courses = academics.all_courses(db, include_archived=False)
    courses_by_id = {c['id']: c for c in courses}
    course_by_goal = {}
    for c in courses:
        if c.get('goal_id') and c['goal_id'] not in course_by_goal:
            course_by_goal[c['goal_id']] = c

    assessments = academics.list_assessments(db)
    prep_by_id = {a['work_id']: a for a in assessments if a.get('work_id')}
    listed_work = set()
    for w in worklog.list_work(db):
        if w['archived']:
            listed_work.add(w['id'])
            continue
        if w.get('outcome') == 'Done' or worklog.dismissed_occurrence(w):
            continue
        if w['course_id'] and w['course_id'] not in courses_by_id:
            continue
        if w.get('routine') and (w['routine'] == 'Usual routine' or w['study_date'] > today_str):
            continue
        listed_work.add(w['id'])
        course = courses_by_id.get(w.get('course_id'))
        course_tag = (
            w.get('course_code')
            or w.get('course_name')
            or (academics.short_course(course) if course else '')
            or ''
        )
        course_code = (w.get('course_code') or (course.get('code') if course else '') or '').strip()
        goal_name = w.get('goal_name') or ''
        label = ' · '.join(p for p in (course_tag, goal_name) if p and p != w['task'])
        profile_text = 'Closed work' if w['profile'] == 'closed' else 'Research'
        deadline = academics.effective_deadline(w, prep_by_id.get(w['id']))
        due_label = academics_ui.due_text(deadline) if deadline else ''
        goal_label = goal_name if goal_name != w['task'] else ''
        wait_label = f"Waiting on · {w['waiting_on']}" if w.get('waiting_on') else ''
        outcome_label = w.get('outcome') or ''
        action_label = w.get('action') or ''
        sub_parts = [p for p in (
            profile_text,
            due_label,
            course_tag,
            goal_label,
            wait_label,
            outcome_label,
            action_label,
        ) if p]
        resource = (w.get('resource') or '').strip()
        if not resource and course:
            resource = (course.get('resource') or '').strip()
        kind_code = w.get('kind') or ''
        kind_label = academics_ui.KIND_LABELS.get(kind_code, 'Task')
        if w['id'] in prep_by_id:
            kind_label = 'Assessment prep'
        work_meta[len(items)] = (
            course_tag, due_label, action_label, profile_text, goal_label, wait_label, outcome_label,
        )
        items.append({
            'kind': 'work',
            'kind_label': kind_label,
            'title': w['task'],
            'label': label,
            'course_code': course_code,
            'subtitle': ' · '.join(sub_parts),
            'resource': resource,
            'profile': w.get('profile') or 'research',
            'action': w.get('action') or '',
            'work_id': w['id'],
            'assessment_id': None,
            'goal_id': w.get('goal_id'),
            'course_id': w.get('course_id'),
            'command': None,
            'page': None,
        })

    for a in assessments:
        if a.get('work_id') in listed_work or a.get('score') is not None or a.get('work_outcome') == 'Done':
            continue
        if a.get('course_id') not in courses_by_id:
            continue
        if a.get('due_day') and a['due_day'] < today_str:
            continue
        course = courses_by_id[a['course_id']]
        course_tag = a.get('course_code') or a.get('course_name') or academics.short_course(course)
        title = f"{course_tag} · {a['title']}" if course_tag else a['title']
        due_str = f"{a['due_day']} {a['due_time']}".strip() if a.get('due_day') else 'No date'
        items.append({
            'kind': 'assessment',
            'kind_label': 'Assessment',
            'title': title,
            'label': academics.course_label(course),
            'course_code': (a.get('course_code') or course.get('code') or '').strip(),
            'subtitle': ' · '.join(p for p in (a.get('kind') or 'Assessment', due_str, course_tag) if p),
            'resource': (course.get('resource') or '').strip(),
            'profile': 'research',
            'action': f"Review syllabus and solve one past problem for {a['title']}",
            'work_id': None,
            'assessment_id': a['id'],
            'goal_id': course.get('goal_id'),
            'course_id': a['course_id'],
            'command': None,
            'page': None,
        })

    for g in goals.all_goals(db):
        if g.get('archived'):
            continue
        course = course_by_goal.get(g['id'])
        label = academics.course_label(course) if course else f"{g['period'].title()} goal"
        sub_parts = [f"{g['period'].title()} · {g['target']} {g['unit']}"]
        if g.get('action'):
            sub_parts.append(g['action'])
        items.append({
            'kind': 'goal',
            'kind_label': 'Goal',
            'title': g['name'],
            'label': label,
            'course_code': (course.get('code') or '').strip() if course else '',
            'subtitle': ' · '.join(sub_parts),
            'resource': (course.get('resource') or '').strip() if course else '',
            'profile': 'research',
            'action': g.get('action') or '',
            'work_id': None,
            'assessment_id': None,
            'goal_id': g['id'],
            'course_id': course['id'] if course else None,
            'command': None,
            'page': None,
        })

    for c in courses:
        label = academics.short_course(c)
        sub_parts = [p for p in (c.get('term'), c.get('instructor'), c.get('room')) if p]
        sub_parts.append('Jump to course')
        items.append({
            'kind': 'course',
            'kind_label': 'Course',
            'title': academics.course_label(c),
            'label': label,
            'course_code': (c.get('code') or '').strip(),
            'subtitle': ' · '.join(sub_parts),
            'resource': (c.get('resource') or '').strip(),
            'profile': 'research',
            'action': '',
            'work_id': None,
            'assessment_id': None,
            'goal_id': c.get('goal_id'),
            'course_id': c['id'],
            'command': None,
            'page': None,
        })

    commands = [
        ('New task', 'Capture a task  ·  Ctrl+N', 'new_task', None),
        ('New assessment', 'Add a quiz, exam or assessment', 'new_assessment', None),
        ('New course by slot', 'Choose an IITB timetable slot', 'new_course', None),
    ]
    if phase in (None, 'ready'):
        commands.append(('Start focus', 'Start a focus session with the current task', 'start_focus', None))
    if phase in (None, 'ready', 'break'):
        commands.append(('Start Next Up', 'Fit before class  ·  Ctrl+Shift+Enter', 'start_next', None))
    if phase == 'focus' or (phase == 'break' and not extended):
        desc = 'Add 5 minutes to the active focus session' if phase == 'focus' else 'Extend focus by 5 minutes from break'
        commands.append(('Extend +5 min', desc, 'extend_5', None))
    if phase in ('focus', 'paused'):
        caption = 'Resume focus' if phase == 'paused' else 'Pause focus'
        commands.append((caption, 'Timer and blocking  ·  Ctrl+Space', 'toggle_focus', None))
        commands.append(('End session early', 'Release focus rules and end the session', 'end_early', None))
    if phase in ('focus', 'paused'):
        commands.extend([('Switch task', 'Save elapsed time and start another task', 'switch_task', None),
                         ('Make it smaller', 'Edit your next action', 'smaller', None)])
    elif phase == 'break':
        commands.append(('End break', 'Return to Focus', 'end_break', None))
    commands.append(('Park a thought', 'Save an idea for later without switching tasks', 'park_thought', None))
    for page_idx, tab_name, tab_desc in PALETTE_TABS:
        commands.append((f'Switch to {tab_name}', tab_desc, 'switch_tab', page_idx))

    for title, subtitle, cmd, page_idx in commands:
        items.append({
            'kind': 'command',
            'kind_label': 'Command',
            'title': title,
            'label': '',
            'course_code': '',
            'subtitle': subtitle,
            'resource': '',
            'profile': 'research',
            'action': '',
            'work_id': None,
            'assessment_id': None,
            'goal_id': None,
            'course_id': None,
            'command': cmd,
            'page': page_idx,
        })

    _disambiguate_duplicates(items, work_meta)
    return _filter_palette(items, query)


def _filter_palette(items, query):
    q = (query or '').strip().casefold()
    tokens = q.split()
    if not tokens:
        return items
    scored = []
    for idx, item in enumerate(items):
        score = _palette_match_score(item, q, tokens)
        if score is not None:
            scored.append((score, -_selection_recency(item), idx, item))
    scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[3] for entry in scored]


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
):
    """Build, populate, and display the Quick Launcher dialog; return it."""
    prior_focus = parent.get_focus() if parent is not None else None
    dlg = Gtk.Dialog(title='Quick Launcher', transient_for=parent, modal=True)
    dlg.set_default_size(580, 420)
    dlg.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)

    area = dlg.get_content_area()
    area.set_spacing(10)
    area.set_border_width(14)

    search_entry = Gtk.Entry(placeholder_text='Search tasks, assessments, goals, courses, or commands…')
    search_entry.get_style_context().add_class('fd-goal')
    area.pack_start(search_entry, False, False, 0)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(280)
    listbox = Gtk.ListBox()
    listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
    listbox.set_activate_on_single_click(True)
    listbox.get_style_context().add_class('fd-palette-list')
    scroll.add(listbox)
    area.pack_start(scroll, True, True, 0)

    hint = styled(
        Gtk.Label(label='Enter: start / run  ·  Shift+Enter: open link  ·  ↑↓: move  ·  Esc: close', xalign=0),
        'fd-muted',
    )
    area.pack_start(hint, False, False, 0)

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
        return (state.get('phase', 'ready'), bool(state.get('extended')), state.get('start'),
                app.db.total_changes, int(time.time() // 60))

    def populate(*, preserve_selection=False):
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
        if current_revision() != revision:
            revision = current_revision()
            catalog = collect_items(app.db, phase=revision[0], extended=revision[1])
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
            vbox.pack_start(title_lbl, False, False, 0)
            if item.get('subtitle'):
                sub_lbl = styled(
                    Gtk.Label(label=item['subtitle'], xalign=0, ellipsize=Pango.EllipsizeMode.END),
                    'fd-muted',
                )
                vbox.pack_start(sub_lbl, False, False, 0)
            hbox.pack_start(vbox, True, True, 0)
            if item.get('resource'):
                hbox.pack_end(styled(Gtk.Label(label='Link', valign=Gtk.Align.CENTER), 'fd-palette-kind'), False, False, 0)
            hbox.pack_end(
                styled(Gtk.Label(label=item['kind_label'], valign=Gtk.Align.CENTER), 'fd-palette-kind'),
                False, False, 0,
            )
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

    closed_for_action = False
    focus_restored = False

    def restore_focus():
        nonlocal focus_restored
        if focus_restored or closed_for_action:
            return
        focus_restored = True
        if prior_focus is not None and not (hasattr(prior_focus, 'in_destruction') and prior_focus.in_destruction()) and prior_focus.get_mapped():
            prior_focus.grab_focus()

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
        if current_revision() != revision:
            latest = current_revision()
            candidates = collect_items(app.db, phase=latest[0], extended=latest[1])
            # A timer may have changed under the open dialog. Never apply an
            # old command to a new attempt or launch a different search hit.
            if revision[:3] != latest[:3] or item not in candidates:
                populate(preserve_selection=True)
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
        if keyval in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down):
            row = listbox.get_selected_row()
            if row:
                height = max(1, row.get_allocated_height())
                step = min(batch, max(1, int(scroll.get_vadjustment().get_page_size() / height)))
                move_selection(-step if keyval == Gdk.KEY_Page_Up else step)
            return True
        if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            move_selection(1)
            search_entry.grab_focus()
            return True
        if keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
            move_selection(-1)
            search_entry.grab_focus()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            run_selected(open_resource=bool(mods & Gdk.ModifierType.SHIFT_MASK))
            return True
        return False

    search_entry.connect('changed', lambda *_: populate())
    search_entry.connect('key-press-event', on_key)
    dlg.connect('key-press-event', on_key)
    dlg.connect('response', on_response)
    listbox.connect('row-activated', on_row_activated)

    populate()
    dlg.show_all()
    search_entry.grab_focus()
    return dlg
