"""GTK3 dashboard, rule editors, and anchored overlays for Focusdesk."""
import datetime as dt
import sqlite3
import time
import math
import version
import gi
import worklog
import study
import planning
import planner
import planning_ui

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, GLib, Gdk, GdkPixbuf, Gio, Pango
import core
import goals
import goal_ui
import academics
import academics_ui
import agenda
import agenda_ui
import routine_ui
import routines
import launcher
from launcher import PALETTE_TABS, _filter_palette, _palette_match_score, palette_items
from date_time_ui import DatePicker, TimePicker
from overlays import (
    MiniTimer,
    _place_overlay,
    distraction_overlay,
    make_button,
    styled,
)

from core import (
    domain_match,
    export_history,
    format_duration,
    friendly_app,
    is_focusdesk,
    latest_idle_stretch,
    list_park_items,
    list_subtasks,
    matches,
    metrics,
    recent_sessions,
    relabel_idle_stretch,
    seven_day_rhythm,
    slot_identifier,
    system_domains,
    timeline_blocks,
)

_COLORS = {
    # GTK role, light and dark variants
    'page': ('#f6f7f9', '#191b20'),
    'surface': ('#ffffff', '#23262d'),
    'text': ('#232731', '#edf0f5'),
    'muted': ('#555e70', '#b8c0cf'),
    'line': ('#dde1e8', '#404550'),
    'edge': ('#7d809c', '#757b99'),
    'field': ('#fafbfc', '#1b1e24'),
    'soft': ('#edf0f5', '#303540'),
    'tint': ('#ececfc', '#393858'),
    'accent': ('#493da4', '#d5cfff'),
    'warning': ('#80450e', '#ffd898'),
    'warning_bg': ('#fff1da', '#543921'),
    'danger': ('#99273e', '#ffc1ce'),
    'danger_bg': ('#ffe8e7', '#542b40'),
    'danger_edge': ('#bd687b', '#a56681'),
    'rest': ('#106656', '#94ebcc'),
    'rest_bg': ('#e1f5ef', '#193f3c'),
    'rest_edge': ('#5b9687', '#42887b'),
    'track': ('#e5e5f5', '#414761'),
    'ring': ('#5645bd', '#bcb1ff'),
    'selection': ('#594aca', '#594aca'),
    'disabled': ('#656b83', '#abb1cd'),
    'disabled_bg': ('#f0f1f5', '#303447'),
    'tile0': ('#ececfc', '#403866'),
    'ink0': ('#2e2678', '#ded8ff'),
    'tile1': ('#e2f5f0', '#19443e'),
    'ink1': ('#145c4b', '#a6f4dd'),
    'tile2': ('#fef3dc', '#513b20'),
    'ink2': ('#6f4b0c', '#ffdc9f'),
    'tile3': ('#fde8ee', '#532c42'),
    'ink3': ('#7a223a', '#ffc7d8'),
    'tile4': ('#e4f1fe', '#203f60'),
    'ink4': ('#1b4d82', '#bedfff'),
    'tile5': ('#eaf4e4', '#2c452b'),
    'ink5': ('#2c5920', '#cff6b9'),
}


def _palette_css(dark):
    return ''.join(f'@define-color fd_{role} {pair[dark]};\n'
                   for role, pair in _COLORS.items()).encode()


_RULES = b"""
@define-color placeholder_text_color @fd_muted;
window.fd-root, .fd-root > box, dialog, dialog > box, notebook, notebook > stack,
scrolledwindow, viewport { background-color: @fd_page; color: @fd_text; }
.fd-root, .fd-toast, dialog { font-family: "Fira Sans", sans-serif; font-size: 14px; }
label { color: @fd_text; text-shadow: none; }
.fd-muted, .fd-muted label { color: @fd_muted; font-size: 13px; }
.fd-title { color: @fd_text; font-size: 24px; font-weight: 700; }
.fd-section { color: @fd_text; font-size: 16px; font-weight: 600; }
.fd-eyebrow { color: @fd_accent; font-size: 12px; font-weight: 700; letter-spacing: 1.2px; }
.fd-brand { color: @fd_text; font-size: 18px; font-weight: 700; }
.fd-card, .fd-hero-focus, .fd-hero-ready, .fd-hero-break {
    background-color: @fd_surface;
    border: 1px solid @fd_line;
    border-radius: 12px;
    padding: 16px;
}
.fd-hero-ready { padding: 14px 16px; }
.fd-ready-controls flowboxchild { padding: 0; border: none; background: transparent; }
.fd-hero-focus { padding: 22px; }
.fd-hero-break { padding: 22px; }
.fd-hero-break .fd-section { color: @fd_rest; }
.fd-hero-break button.fd-pill-active { color: @fd_rest; background: @fd_rest_bg; border-color: @fd_rest_edge; }
.fd-summary { background: @fd_soft; padding: 9px 12px; border-radius: 10px; }
.fd-compact { padding: 12px 14px; }
.fd-section-row { border-top: 1px solid @fd_line; padding: 3px 0; }
.fd-row { padding: 9px 4px; border-top: 1px solid @fd_line; }
.fd-note-box { background-color: @fd_tint; border-radius: 10px; padding: 12px; color: @fd_accent; }
.fd-timer { font-family: "Fira Mono", monospace; font-size: 30px; color: @fd_text; font-weight: 500;
    font-feature-settings: "tnum"; }
.fd-kpi-value { font-size: 21px; font-weight: 600; color: @fd_accent; font-feature-settings: "tnum"; }
.fd-badge { font-size: 12px; color: @fd_muted; font-weight: 600; padding: 4px 9px;
    background: @fd_soft; border-radius: 9px; }
.fd-badge.fd-badge-focus { background: @fd_tint; }
.fd-badge.fd-badge-warn { background: @fd_warning_bg; color: @fd_warning; }
.fd-badge.fd-badge-break { background: @fd_rest_bg; }
.fd-badge-focus { color: @fd_accent; }
.fd-badge-break { color: @fd_rest; }
.fd-footer { background: @fd_surface; border-top: 1px solid @fd_line; padding: 5px 12px; }
.fd-nav { padding: 3px; margin: 5px 0; background: @fd_soft; border-radius: 11px; }
.fd-subnav { padding: 10px 8px 0; }
button, button.text-button {
    border: 1px solid @fd_edge;
    background: @fd_surface;
    color: @fd_text;
    border-radius: 9px;
    padding: 6px 13px;
    min-height: 24px;
    font-size: 14px;
    font-weight: 500;
    text-shadow: none;
    box-shadow: none;
}
button label { color: inherit; }
button:hover, button.text-button:hover { background: @fd_soft; color: @fd_accent; border-color: @fd_accent; }
button:active { background: @fd_tint; }
button:disabled { color: @fd_disabled; background: @fd_disabled_bg; border-color: @fd_line; }
button:focus, checkbutton:focus, expander:focus, notebook tab:focus,
combobox button:focus, menubutton:focus, list row:focus, listbox row:focus {
    outline: 2px solid @fd_ring; outline-offset: -3px;
}
button.suggested-action:focus { outline-color: white; }
button.fd-pill, button.fd-mini, button.fd-plain, button.fd-nav-item {
    border: 1px solid transparent;
    background: transparent;
    color: @fd_muted;
    padding: 4px 10px;
    min-height: 21px;
    font-size: 13px;
}
button.fd-pill { border-color: @fd_line; }
.linked.horizontal > button { border-radius: 0; }
.linked.horizontal > button:first-child { border-radius: 9px 0 0 9px; }
.linked.horizontal > button:last-child { border-radius: 0 9px 9px 0; }
.linked.horizontal > button + button { margin-left: -1px; }
button.fd-mini { padding: 3px 8px; color: @fd_accent; }
button.fd-emergency { padding: 4px 6px; }
button.fd-nav-item { padding: 4px 6px; min-width: 0; font-size: 13px; border-radius: 8px; }
button.fd-options { background: @fd_soft; border-color: @fd_edge; color: @fd_accent; }
button.fd-options:hover, button.fd-options:checked { background: @fd_tint; border-color: @fd_edge; }
.fd-dayline { background: @fd_soft; border-radius: 8px; padding: 2px 8px; margin-bottom: 4px; }
.fd-focus-summary { padding: 2px 0; }
.fd-focus-summary .fd-focus-clock { color: @fd_muted; font-weight: 400; }
.fd-item-title { font-weight: 600; color: @fd_text; }
.fd-tools { background: @fd_surface; border: 1px solid @fd_line; border-radius: 12px; padding: 0 14px; }
.fd-tools .fd-section-row { padding: 9px 0; }
.fd-tools .fd-card, .fd-tools .fd-hero-ready { border: none; padding: 6px 0; }
.fd-tools .fd-section-row > title > label { color: @fd_text; font-weight: 500; }
.fd-tools .fd-section-row > title:hover > label { color: @fd_accent; }
.fd-section-row:first-child, .fd-row:first-child, .fd-focus-later-row:first-child { border-top: none; }
.fd-action-row { border-top: 1px solid @fd_line; padding-top: 12px; }
.fd-focus-clock { font-family: "Fira Mono", monospace; font-size: 14px; font-weight: 600; color: @fd_text;
    font-feature-settings: "tnum"; }
.fd-focus-primary .fd-goal-line { color: @fd_muted; }
.fd-focus-title { color: @fd_text; font-size: 20px; font-weight: 700; }
.fd-focus-alert { background: @fd_warning_bg; border: 1px solid @fd_warning; border-radius: 10px; padding: 8px 12px; }
.fd-focus-alert label { color: @fd_warning; }
.fd-focus-later-row { padding: 5px 2px; border-top: 1px solid @fd_line; }
.fd-suggestions .fd-row { padding: 7px 4px; }
.fd-suggestions .fd-row .fd-goal-line { color: @fd_text; font-weight: 600; }
.fd-hero-break button:disabled { background: transparent; color: @fd_muted; border-color: transparent; }
.fd-error { color: @fd_danger; font-size: 13px; }
.fd-error-card { background: @fd_danger_bg; border: 1px solid @fd_danger_edge; border-radius: 10px; padding: 12px; }
.fd-error-card label { color: @fd_danger; }
.fd-goal-line { color: @fd_accent; font-weight: 500; }
.fd-day-item { background: @fd_surface; border: 1px solid @fd_line; border-left: 4px solid @fd_edge;
               border-radius: 10px; padding: 10px 12px; }
button.fd-date { background: transparent; border-color: transparent; padding: 3px 4px; }
button.fd-date:hover { background: @fd_soft; }
.fd-day-current { background: @fd_rest_bg; border-left-color: @fd_rest_edge; }
.fd-day-gap { border: 1px dashed @fd_edge; border-radius: 10px; padding: 6px 12px; }
.fd-day-time .fd-goal-line { color: @fd_text; font-weight: 600; }
.fd-day-time { min-width: 68px; font-feature-settings: "tnum"; }
.fd-task-row { padding: 9px 6px; border-top: 1px solid @fd_line; }
.fd-time-col { min-width: 96px; font-feature-settings: "tnum"; }
.fd-time-col .fd-goal-line { color: @fd_text; font-weight: 600; font-size: 13px; }
.fd-task-current, .fd-task-warn {
    border: 1px solid @fd_line; border-left-width: 4px; border-radius: 10px; padding: 10px 12px;
}
.fd-task-current { background: @fd_rest_bg; border-left-color: @fd_rest_edge; }
.fd-task-warn { background: @fd_warning_bg; border-left-color: @fd_warning; }
.fd-today-banner { background: @fd_soft; border-radius: 8px; padding: 5px 10px; }
.fd-day { background: @fd_soft; border-radius: 8px; padding: 7px 1px; }
.fd-day label { color: @fd_muted; font-size: 13px; }
.fd-day-met { background: @fd_rest_bg; }
.fd-day-met label { color: @fd_rest; font-weight: 600; }
.fd-met progress { background: #1b927c; }
button.fd-nav-item.fd-current { background: @fd_surface; color: @fd_accent; border-color: @fd_line; box-shadow: 0 1px 2px rgba(50,43,100,0.08); }
button.fd-pill:hover, button.fd-plain:hover, button.fd-mini:hover, button.fd-nav-item:hover {
    color: @fd_accent; background: @fd_tint;
}
button.fd-version { color: @fd_muted; background: @fd_soft; font-size: 12px; padding: 1px 7px; min-height: 18px; border-radius: 6px; }
.fd-root headerbar button.titlebutton { padding: 2px; min-width: 22px; min-height: 22px;
    background: transparent; border-color: transparent; }
.fd-root headerbar button.titlebutton:hover { background: @fd_soft; }
.fd-root headerbar button.titlebutton.close:hover { color: @fd_danger; background: @fd_danger_bg; }
.fd-root headerbar button.fd-version { padding: 3px 8px; min-height: 24px; color: @fd_accent; }
button.fd-template { color: @fd_accent; background: @fd_soft; border-color: @fd_line; padding: 10px; }
button.fd-warn { color: @fd_warning; background: @fd_warning_bg; }
button.fd-pill-active, button:checked { color: @fd_accent; background: @fd_tint; border-color: @fd_edge; }
button.suggested-action, button.suggested-action label {
    background: @fd_selection; color: white; border-color: @fd_selection; font-weight: 600;
}
button.suggested-action:hover, button.suggested-action:hover label { background: #4739b1; border-color: #4739b1; color: white; }
button.suggested-action:disabled, button.suggested-action:disabled label {
    background: @fd_disabled_bg; color: @fd_disabled; border-color: @fd_line;
}
button.destructive-action { background: @fd_danger_bg; color: @fd_danger; border-color: @fd_danger_edge; }
button.destructive-action:hover { background: @fd_danger_bg; color: @fd_danger; }
button.destructive-action:disabled { color: @fd_disabled; background: @fd_disabled_bg; border-color: @fd_line; }
entry, spinbutton, textview, combobox button {
    background: @fd_field; color: @fd_text; border: 1px solid @fd_edge;
    border-radius: 9px; padding: 6px 10px; min-height: 27px;
    caret-color: @fd_ring; box-shadow: none;
}
entry:disabled, spinbutton:disabled, textview:disabled, textview:disabled text, combobox button:disabled {
    color: @fd_disabled; background-color: @fd_disabled_bg; border-color: @fd_line;
}
entry:disabled placeholder { color: @fd_disabled; }
textview text, combobox box, combobox cellview, combobox button label, combobox arrow { color: inherit; }
combobox button:disabled label, combobox button:disabled arrow { color: @fd_disabled; }
spinbutton text { color: inherit; background: transparent; }
textview text { background: @fd_field; }
.fd-badge-warn { color: @fd_warning; }
entry.fd-goal { font-size: 17px; font-weight: 500; padding: 8px 12px; background: @fd_surface; }
entry:focus, spinbutton:focus { border-color: @fd_ring; box-shadow: 0 0 0 2px @fd_tint; }
entry placeholder { color: @fd_muted; font-weight: 400; }
entry selection, label selection, textview text selection { color: white; background-color: @fd_selection; }
spinbutton { padding: 0; }
spinbutton entry, spinbutton entry:focus { border: none; padding: 4px 8px; box-shadow: none; }
spinbutton.horizontal entry { border-radius: 8px 0 0 8px; }
spinbutton.horizontal button:last-child { border-radius: 0 8px 8px 0; }
spinbutton button { padding: 0 6px; min-height: 22px; border: none;
    border-left: 1px solid @fd_line; border-radius: 0; background: @fd_soft; }
checkbutton check, radiobutton radio {
    background-color: @fd_field; border: 1px solid @fd_edge; color: @fd_accent;
}
checkbutton check:checked, radiobutton radio:checked {
    background-color: @fd_selection; border-color: @fd_selection; color: white;
}
checkbutton:disabled check, radiobutton:disabled radio {
    background-color: @fd_disabled_bg; border-color: @fd_line; color: @fd_disabled;
}
checkbutton:disabled label, radiobutton:disabled label { color: @fd_disabled; }
.fd-segmented button { border-radius: 0; margin-left: -1px; }
.fd-segmented button:first-child { border-top-left-radius: 9px; border-bottom-left-radius: 9px; margin-left: 0; }
.fd-segmented button:last-child { border-top-right-radius: 9px; border-bottom-right-radius: 9px; }
.fd-segmented button:checked { background: @fd_tint; color: @fd_accent; border-color: @fd_edge; }
expander title { padding: 6px 0; color: @fd_muted; }
expander title label { color: @fd_muted; font-weight: 500; }
expander arrow, expander expander { color: @fd_muted; }
notebook { border: none; }
progressbar trough { background: @fd_track; border: none; border-radius: 5px; min-height: 5px; }
progressbar progress { background: @fd_ring; border: none; border-radius: 5px; min-height: 5px; }
.fd-hero-break progressbar progress { background: #229884; }
.fd-hero-break .fd-timer { color: @fd_rest; }
.fd-stage {
    background: radial-gradient(ellipse at center, #36365f, #151728);
    font-family: "Fira Sans", sans-serif;
}
.fd-invitation {
    background: @fd_surface; border: 1px solid @fd_line; border-radius: 20px;
    padding: 32px; box-shadow: 0 12px 32px rgba(7, 8, 22, 0.25);
}
.fd-invitation .fd-title { font-size: 30px; }
.fd-invitation .fd-section { color: @fd_accent; font-size: 16px; }
.fd-invitation .fd-note-box { font-size: 16px; }
.fd-invitation button.fd-plain { border-color: @fd_line; color: @fd_text; }
.fd-invitation button.fd-close { border-color: transparent; font-size: 20px; padding: 2px 8px; }
.fd-toast { background: @fd_surface; border: 1px solid @fd_line; border-radius: 15px; }
.fd-curtain { background: @fd_page; border: 2px solid @fd_edge; }
.fd-curtain .fd-note-box { font-size: 17px; }
.fd-mini-timer { background: @fd_surface; border: 1px solid @fd_edge; border-radius: 22px; }
.fd-mini-timer button, .fd-mini-timer button.text-button {
    background: transparent; border: none; border-radius: 17px; color: @fd_text;
    font-size: 13px; min-height: 26px; min-width: 16px; padding: 2px 9px; }
.fd-mini-timer .fd-mini-clock { color: @fd_text; font-family: monospace; font-weight: bold; font-size: 16px; }
.fd-mini-timer .fd-mini-phase { color: @fd_accent; font-weight: 600; font-size: 12px; }
.fd-mini-timer .fd-mini-task { color: @fd_muted; font-size: 13px; }
.fd-mini-timer button.fd-mini-hide { color: @fd_muted; font-size: 17px; padding: 2px 6px; }
.fd-mini-timer.held .fd-mini-phase { color: @fd_warning; }
.fd-mini-timer.resting .fd-mini-phase { color: @fd_rest; }
.fd-mini-timer button.fd-mini-toggle { background: @fd_soft; color: @fd_text; min-width: 56px; padding: 2px 10px; }
.fd-mini-timer button:hover, .fd-mini-timer button.text-button:hover { background: @fd_tint; color: @fd_accent; }
.fd-toast button { font-size: 13px; padding: 4px 10px; }
.fd-toast button.fd-close { padding: 0; font-size: 19px; min-height: 20px; min-width: 24px; }
.fd-toast .fd-section { font-size: 16px; }
.fd-toast .fd-body { color: @fd_muted; font-size: 14px; }
.fd-inline { background-color: @fd_tint; padding: 6px 15px; }
dialog headerbar, .fd-root headerbar { background: @fd_surface; color: @fd_text; box-shadow: none; border: none; }
dialog .dialog-action-area { background-color: @fd_page; padding: 6px 12px 12px; }
tooltip, tooltip label { color: white; background: #262943; }
menu, menuitem, popover, popover > box { background-color: @fd_surface; color: @fd_text; }
popover { border: 1px solid @fd_line; }
menuitem label, menuitem arrow { color: inherit; }
menuitem:hover, menuitem:hover label { background-color: @fd_soft; color: @fd_text; }
menuitem:disabled, menuitem:disabled label { color: @fd_disabled; }
menu separator { background-color: @fd_line; min-height: 1px; }
calendar { background-color: @fd_field; color: @fd_text; border: 1px solid @fd_line; }
calendar.header { background-color: @fd_soft; color: @fd_text; border-bottom: 1px solid @fd_line; }
calendar.button { color: @fd_accent; background: transparent; border: none; }
calendar:selected { background-color: @fd_selection; color: white; border-radius: 6px; }
calendar:indeterminate { color: @fd_muted; }
list, listbox { background-color: @fd_surface; color: @fd_text; }
entry.fd-search { font-size: 16px; padding: 8px 12px; }
.fd-palette-frame { background: @fd_surface; border: 1px solid @fd_line; border-radius: 10px; padding: 4px; }
.fd-palette-frame viewport, .fd-palette-list { background: @fd_surface; }
.fd-palette-row { border-radius: 6px; padding: 7px 9px; border-left: 3px solid transparent; }
.fd-palette-row:hover { background: @fd_soft; }
.fd-palette-row:selected { background: @fd_tint; border-left-color: @fd_ring; }
.fd-palette-row:selected label { color: @fd_text; }
.fd-palette-kind { color: @fd_muted; font-size: 12px; }
.fd-palette-row:selected .fd-palette-kind { color: @fd_accent; }
.fd-palette-row:selected .fd-muted { color: @fd_muted; }
.fd-palette-title { font-weight: 600; }
.fd-tt-time { font-size: 12px; color: @fd_muted; padding: 6px; font-feature-settings: "tnum"; }
.fd-tt-lunch { background: @fd_warning_bg; border-radius: 8px; padding: 6px 10px; color: @fd_warning; font-weight: 600; }
button.fd-tt-empty { background: @fd_field; border: 1px dashed @fd_line; border-radius: 8px; min-height: 60px; color: @fd_muted; }
button.fd-tt-empty:hover { background: @fd_soft; border-color: @fd_edge; color: @fd_accent; }
button.fd-tt-cell, .fd-tt-cell { border-radius: 8px; padding: 6px 8px; border-width: 1px; border-style: solid; min-height: 54px; }
button.fd-tt-cell.fd-course-0, .fd-course-0 { background: @fd_tile0; color: @fd_ink0; }
button.fd-tt-cell.fd-course-1, .fd-course-1 { background: @fd_tile1; color: @fd_ink1; }
button.fd-tt-cell.fd-course-2, .fd-course-2 { background: @fd_tile2; color: @fd_ink2; }
button.fd-tt-cell.fd-course-3, .fd-course-3 { background: @fd_tile3; color: @fd_ink3; }
button.fd-tt-cell.fd-course-4, .fd-course-4 { background: @fd_tile4; color: @fd_ink4; }
button.fd-tt-cell.fd-course-5, .fd-course-5 { background: @fd_tile5; color: @fd_ink5; }
button.fd-tt-cell { border-color: alpha(currentColor, 0.32); }
button.fd-tt-cell:hover { border-color: currentColor; }
button.fd-tt-cell.fd-tt-cancelled { border-style: dashed; }
button.fd-tt-cell.fd-tt-now, button.fd-tt-cell.fd-tt-now:hover, .fd-tt-cell.fd-tt-now, .fd-tt-now {
    border-color: @fd_ring;
    border-width: 2px;
    border-style: solid;
}
"""
APP_CSS = _palette_css(False) + _RULES
_style_provider = None
_style_settings = None
_style_screen = None
_style_handlers = ()
_theme_choice = 'system'
_resolved_dark = None


def _system_is_dark(settings=None):
    settings = settings or Gtk.Settings.get_default()
    if settings is None:
        return False
    # Query GTK's own base, independent of the app's surface colors.
    known, bg = Gtk.Label().get_style_context().lookup_color('theme_bg_color')
    dark = bool(settings.get_property('gtk-application-prefer-dark-theme'))
    # A named dark variant may be reported before GTK updates its colors.
    name = (settings.get_property('gtk-theme-name') or '').casefold()
    if name.endswith(('-dark', ':dark', '_dark')):
        return True
    if known:
        dark = dark or (bg.red * .21 + bg.green * .72 + bg.blue * .07 < .5)
    return dark


def resolve_dark(theme=None, settings=None):
    choice = core.normalize_theme(_theme_choice if theme is None else theme)
    if choice == 'dark':
        return True
    if choice == 'light':
        return False
    return _system_is_dark(settings)


def theme_is_dark():
    if _resolved_dark is None:
        return resolve_dark(_theme_choice, _style_settings)
    return _resolved_dark


def refresh_style(theme=None, *, force=False):
    """Apply the selected theme choice, reloading CSS only when the resolved palette changes."""
    global _theme_choice, _resolved_dark
    if theme is not None:
        _theme_choice = core.normalize_theme(theme)
    if _style_provider is None:
        return resolve_dark(_theme_choice, _style_settings)
    dark = resolve_dark(_theme_choice, _style_settings)
    changed = force or _resolved_dark is None or dark != _resolved_dark
    if changed:
        _resolved_dark = dark
        _style_provider.load_from_data(_palette_css(True) + _RULES if dark else APP_CSS)
    for win in Gtk.Window.list_toplevels():
        if changed:
            win.queue_draw()
        if isinstance(win, DashboardWindow):
            win._sync_theme()
    return dark


def _on_gtk_theme_changed(*_):
    refresh_style()


def install_style(theme=None):
    """Register the single app CSS provider once and apply `theme` (system/light/dark)."""
    global _style_provider, _style_settings, _style_screen, _style_handlers, _theme_choice
    if theme is not None:
        _theme_choice = core.normalize_theme(theme)
    screen = Gdk.Screen.get_default()
    if screen is None:
        return None
    if _style_provider is None:
        _style_settings = Gtk.Settings.get_default()
        _style_screen = screen
        _style_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            screen, _style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        if _style_settings is not None:
            _style_handlers = (
                _style_settings.connect('notify::gtk-theme-name', _on_gtk_theme_changed),
                _style_settings.connect('notify::gtk-application-prefer-dark-theme', _on_gtk_theme_changed),
            )
    elif screen is not _style_screen:
        _style_screen = screen
        Gtk.StyleContext.add_provider_for_screen(
            screen, _style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return refresh_style(_theme_choice)


def _paint(widget, cr, role):
    _, color = widget.get_style_context().lookup_color('fd_' + role)
    cr.set_source_rgb(color.red, color.green, color.blue)


def logo(size=28):
    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(version.ICON), size, size, True)
    return Gtk.Image.new_from_pixbuf(pixbuf)


class Countdown(Gtk.Overlay):
    """Use a GTK label for readable time and a separate Cairo arc for time left."""
    def __init__(self):
        super().__init__()
        self.fraction = 0
        self.ring = Gtk.DrawingArea()
        self.ring.set_size_request(152, 152)
        self.ring.connect('draw', self._draw)
        self.add(self.ring)
        self.label = styled(Gtk.Label(label='25:00'), 'fd-timer')
        self.add_overlay(self.label)

    def set_fraction(self, value):
        self.fraction = value
        self.ring.queue_draw()

    def _draw(self, widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        cr.translate(w / 2, h / 2)
        radius = min(w, h) / 2 - 7
        cr.set_line_width(7)
        cr.set_line_cap(1)
        _paint(widget, cr, 'track')
        cr.arc(0, 0, radius, 0, math.tau)
        cr.stroke()
        if self.fraction < 1:
            _paint(widget, cr, 'ring')
            cr.arc(0, 0, radius, -math.pi / 2, math.tau * (.75 - self.fraction))
            cr.stroke()


DAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']


def clear_children(container):
    for child in list(container.get_children()):
        container.remove(child)


_current_popup = None


def dismiss_popup():
    if _current_popup is not None:
        _current_popup.destroy()


def overlay(title, message, actions=(), duration=7, *, detail='', center=False,
            transition=False, step='', warning='', shortcuts=(), fullscreen=False):
    """One bounded prompt at a time. No modal loop or persistent keyboard grab."""
    global _current_popup
    dismiss_popup()
    w = Gtk.Window(title='Focusdesk')
    _current_popup = w
    center = center or fullscreen
    layer_backed = _place_overlay(w, center=center, transition=center and transition, fullscreen=fullscreen)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14 if center else 9)
    if fullscreen:
        if not layer_backed:
            w.fullscreen()
        styled(w, 'fd-stage')
        styled(box, 'fd-invitation')
        box.set_size_request(480, -1)
        reveal = Gtk.Revealer(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                              transition_type=Gtk.RevealerTransitionType.CROSSFADE,
                              transition_duration=420 if w.get_settings().get_property('gtk-enable-animations') else 0)
        reveal.add(box)
        w.add(reveal)
    else:
        box.set_border_width(26 if center else 15)
        w.set_size_request(510 if center else 370, -1)
        styled(w, 'fd-toast')
        if center:
            styled(w, 'fd-curtain')
        w.add(box)
    top = Gtk.Box(spacing=9)
    top.pack_start(logo(23), False, False, 0)
    head = styled(Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END,
                            max_width_chars=40 if center else 33), 'fd-section')
    top.pack_start(head, True, True, 0)
    close = make_button('×', w.destroy, 'fd-plain')
    close.get_style_context().add_class('fd-close')
    close.set_tooltip_text('Dismiss')
    close.get_accessible().set_name('Dismiss notification')
    top.pack_end(close, False, False, 0)
    box.add(top)

    def line(text, style, width=40, lines=2):
        if text:
            box.add(styled(Gtk.Label(label=' '.join(text.split()), xalign=0, wrap=True,
                                     max_width_chars=width, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                     lines=lines, ellipsize=Pango.EllipsizeMode.END), style))

    if fullscreen:
        line('Take a breath. One thing at a time.', 'fd-eyebrow')
    line(message, 'fd-title' if center else 'fd-body', 26 if fullscreen else 32 if center else 40, 3 if center else 4)
    line(step, 'fd-note-box' if center else 'fd-body', 46 if center else 40)
    line(warning, 'fd-body', 50, 3)
    line(detail, 'fd-muted', 54 if center else 40)
    keys = {}
    if center:
        keys = {Gdk.KEY_1 + i: fn for i, (_, fn) in enumerate(shortcuts or actions[:3])}
        if not layer_backed:
            hint = 'Enter or Esc to dismiss' if transition or not actions else (
                'Enter · ' + actions[0][0] + '     Esc · Dismiss')
            line(hint, 'fd-muted', 54)

    def invoke(callback):
        w.destroy()
        if callback:
            callback()

    def keypress(_, event):
        if event.state & Gtk.accelerator_get_default_mod_mask():
            return False
        key = event.keyval
        if Gdk.KEY_KP_1 <= key <= Gdk.KEY_KP_3:
            key = Gdk.KEY_1 + key - Gdk.KEY_KP_1
        if key == Gdk.KEY_Escape:
            w.destroy()
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not layer_backed:
            invoke(None if transition or not actions else actions[0][1])
        elif key in keys:
            invoke(keys[key])
        else:
            return False
        return True

    if center:
        w.connect('key-press-event', keypress)
    rows = []
    if center and shortcuts:
        rows.append(shortcuts)
    if actions:
        rows.extend([actions] if len(actions) <= 3 else [actions[:2], actions[2:]])
    for chunk in rows:
        row = Gtk.Box(spacing=6)
        box.add(row)
        for caption, fn in chunk:
            number = next((key - Gdk.KEY_1 + 1 for key, cb in keys.items() if cb is fn), None)
            if number and not layer_backed:
                caption = f'{number}  {caption}'
            style = 'suggested-action' if actions and fn is actions[0][1] else 'fd-plain'
            row.add(make_button(caption, lambda cb=fn: invoke(cb), style))

    timeout = None
    hovered = False
    closed = False
    timeout_sec = max(duration, 12) if duration and transition and (actions or shortcuts) else duration

    def cancel_timer():
        nonlocal timeout
        if timeout:
            GLib.source_remove(timeout)
            timeout = None

    def cleanup(_window):
        global _current_popup
        nonlocal closed
        closed = True
        if _current_popup is w:
            _current_popup = None
        cancel_timer()

    def expire():
        nonlocal timeout
        timeout = None
        w.destroy()
        return GLib.SOURCE_REMOVE

    def sync_timer(*_args):
        nonlocal timeout
        cancel_timer()
        if timeout_sec and not closed and not hovered and not w.is_active():
            timeout = GLib.timeout_add(timeout_sec * 1000, expire)

    def pointer_crossing(_window, event):
        nonlocal hovered
        if event.detail != Gdk.NotifyType.INFERIOR:
            hovered = event.type == Gdk.EventType.ENTER_NOTIFY
            sync_timer()
        return False

    # A full-screen surface is always under the pointer. Keep a bounded lifetime.
    if not fullscreen:
        w.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        w.connect('enter-notify-event', pointer_crossing)
        w.connect('leave-notify-event', pointer_crossing)
        w.connect('notify::is-active', sync_timer)
    w.connect('destroy', cleanup)
    w.show_all()
    if fullscreen:
        reveal.set_reveal_child(True)
        if timeout_sec:
            timeout = GLib.timeout_add(timeout_sec * 1000, expire)
    else:
        sync_timer()
    return w


NAV_TAB_ORDER = tuple(page for page, _, _ in PALETTE_TABS if page != 9)
TASK_PAGES = (0, 2, 5, 7, 8, 9)


class DashboardWindow(Gtk.Window):
    """Persistent, single-instance Focusdesk dashboard window."""

    def __init__(self, app):
        super().__init__(title=f'Focusdesk   ·   v{version.VERSION}')
        self.app = app
        self.set_default_size(904, 655)
        self.selected_work = None
        self._selected_title = ''
        self._selected_snapshot = None
        self._explicit_selection = False
        self._form_touched = False
        self._task_conflict = False
        self._original_goal_id = None
        self._original_form = ('', '')
        self._original_action = ''
        self._keep_draft = False
        self._dismissed_resume = None
        self._draft_timeout = None
        self._draft_pending = None
        self._draft_id = None
        self._filling_form = False
        self._day = dt.date.today()
        self._display_minute = int(time.time() // 60)
        self._next_change_at = None
        self._dirty_pages = set()
        self._unmarked_cache = None
        self._clients_due = 0
        self._next_up_drag_key = None
        self.get_style_context().add_class('fd-root')

        self.insights_days = 7
        self.timeline_yesterday = False
        self.timeline_grouped = True
        self.selected_minutes = app.cfg['minutes']
        self.selected_profile = app.cfg['profile']
        self._temporary_fit = None
        self._applying_fit = False
        self._last_mode = None
        self._active_start = None
        self._active_work_id = None
        self._step_work_id = None
        self._step_action = None
        self._break_start = None
        self._stop_cooldown_until = 0.0
        self._palette_dialog = None
        self._erase_dialog = None
        self._reset_epoch = 0
        self._saved_focus_entry = None
        self._syncing_theme = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)

        self._build_header(root)
        self.notebook = Gtk.Notebook()
        self.notebook.set_show_tabs(False)
        self.notebook.set_show_border(False)
        self.notebook.connect('switch-page', self._on_tab_switch)
        self.notebook.connect_after('switch-page', self._after_tab_switch)
        root.pack_start(self.notebook, True, True, 0)
        for page in (self._build_focus_tab, self._build_rules_tab, self._build_insights_tab,
                     self._build_timeline_tab, self._build_setup_tab):
            self.notebook.append_page(page(), None)
        self.goals_page = goal_ui.GoalsPage(self)
        self.notebook.append_page(self.goals_page, None)
        self.timetable_page = academics_ui.TimetablePage(self)
        self.courses_page = academics_ui.CoursesPage(self)
        self.tasks_page = academics_ui.TasksPage(self)
        self.day_page = agenda_ui.DayPage(self)
        for page_widget in (self.timetable_page, self.courses_page, self.tasks_page, self.day_page):
            self.notebook.append_page(page_widget, None)
        self._build_footer(root)
        self.connect('delete-event', lambda *_: self.save_pending_break_notes())
        self.connect('key-press-event', self._on_key_press)
        self.show_all()
        self.inline.hide()
        self._select_nav(0)
        self.refresh_all()
        for widget in (self.goal_entry, self.first_entry, self.goal_choice):
            widget.connect('changed', self._queue_draft)
        self.minutes_spin.connect('value-changed', self._queue_draft)
        self.connect('hide', lambda *_: self._flush_draft())
        self.connect('destroy', lambda *_: self._flush_draft())
        self._offer_draft()
        if (not self.app.state and not self._has_active_user_draft()
                and not self.goal_entry.get_text()):
            self.goal_entry.grab_focus()

    def _build_header(self, root):
        titlebar = Gtk.HeaderBar(show_close_button=True, has_subtitle=False)
        self.set_titlebar(titlebar)
        bar = Gtk.Box(spacing=8)
        titlebar.pack_start(bar)
        self.brand = logo(26)
        bar.pack_start(self.brand, False, False, 0)
        self.version_btn = make_button(f'v{version.VERSION}', self._show_version, 'fd-version')
        self.version_btn.set_tooltip_text(version.LABEL + ' · View build details')
        self.version_btn.set_valign(Gtk.Align.CENTER)

        nav = styled(Gtk.Box(spacing=2), 'fd-nav')
        self.nav_buttons = {}
        for page, title in ((0, 'Focus'), (9, 'Day'), (8, 'Tasks'), (6, 'Classes'), (5, 'Goals'), (2, 'Review'), (1, 'Settings')):
            button = make_button(title, lambda p=page: self.notebook.set_current_page(p), 'fd-nav-item')
            shortcut = 0 if page == 9 else NAV_TAB_ORDER.index(page) + 1
            button.set_tooltip_text(f'{title} · Alt+{shortcut}')
            nav.pack_start(button, False, False, 0)
            self.nav_buttons[page] = button
        secondary = (5, 2, 1)
        more = academics_ui.action_menu('More', [
            (self.nav_buttons[p].get_label(), self.nav_buttons[p].clicked) for p in secondary
        ], description='Goals, Review and Settings')
        more.get_style_context().add_class('fd-nav-item')
        nav.add(more)

        def fit_header(_, width):
            compact = width < 760
            more.set_visible(compact)
            for page in secondary:
                self.nav_buttons[page].set_visible(not compact)

        goal_ui.on_layout(self, fit_header)
        self.more_nav = more
        titlebar.set_custom_title(nav)
        self.emergency_btn = make_button('Emergency stop', self.app.stop, 'destructive-action')
        self.emergency_btn.get_style_context().add_class('fd-emergency')
        self.emergency_btn.set_tooltip_text('Alt+E to focus this button · Activate to release protection immediately')
        titlebar.pack_end(self.emergency_btn)
        self.palette_btn = make_button('', self.open_palette, 'fd-version')
        self.palette_btn.set_image(Gtk.Image.new_from_icon_name('system-search-symbolic', Gtk.IconSize.MENU))
        self.palette_btn.set_always_show_image(True)
        self.palette_btn.get_accessible().set_name('Quick launcher')
        self.palette_btn.set_tooltip_text('Find a task, course or command · Ctrl+K')
        self.palette_btn.set_valign(Gtk.Align.CENTER)
        titlebar.pack_end(self.palette_btn)
        self.subnav = styled(Gtk.Box(spacing=4, halign=Gtk.Align.CENTER), 'fd-subnav')
        root.pack_start(self.subnav, False, False, 0)
        self.inline = styled(Gtk.Box(spacing=12), 'fd-inline')
        self.inline_text = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                     lines=3, ellipsize=Pango.EllipsizeMode.END)
        self.inline.pack_start(self.inline_text, True, True, 0)
        self._inline_action_cb = None
        self.inline_action = make_button('', self._run_inline_action, 'fd-pill-active')
        self.inline_action.set_no_show_all(True)
        self.inline.pack_end(make_button('Dismiss', self.inline.hide, 'fd-mini'), False, False, 0)
        self.inline.pack_end(self.inline_action, False, False, 0)
        root.pack_start(self.inline, False, False, 0)
        self.undo_row = styled(Gtk.Box(spacing=8), 'fd-inline')
        self.undo_row.set_no_show_all(True)
        self.undo_text = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.undo_row.pack_start(self.undo_text, True, True, 0)
        self.undo_button = make_button('Undo', self.undo_edit, 'fd-pill-active')
        self.undo_row.add(self.undo_button)
        self.undo_row.add(make_button('Dismiss', self._forget_undo, 'fd-mini'))
        for child in self.undo_row.get_children():
            child.show_all()
        self._undo = None
        root.pack_start(self.undo_row, False, False, 0)
        self._inline_timeout = None
        self.connect('destroy', self._cancel_feedback)

    def _forget_undo(self):
        self._undo = None
        self.undo_row.hide()

    def offer_follow_up(self, appointment):
        wid = appointment['work_id']
        key = appointment['key']

        def restore():
            item = worklog.get(self.app.db, wid)
            if not item or item['archived'] or item['outcome'] == 'Done' or item['waiting_on']:
                return False
            # Never displace a later booking, even if it was subsequently cleared.
            latest = self.app.db.execute('SELECT key FROM appointments WHERE work_id=? ORDER BY rowid DESC LIMIT 1',
                                         (wid,)).fetchone()
            if latest != (key,) or worklog.appointment(self.app.db, key) != dict(appointment, decision='protected'):
                return False
            decision = appointment['decision'] if appointment['due'] > time.time() else 'held'
            worklog.decide(self.app.db, key, decision)
            return True

        clock = dt.datetime.fromtimestamp(appointment['due']).strftime('%a %d %b, %H:%M')
        mode = 'auto-start' if appointment['automatic'] else 'reminder'
        self.offer_undo(f'Started early · {clock} {mode} cleared', restore, button=f'Restore {mode}')

    def offer_undo(self, caption, undo, *, button='Undo'):
        if undo:
            self.timetable_page._undo_mark = None
            self._undo = undo
            self.undo_text.set_text(caption)
            self.undo_button.set_label(button)
            self.undo_row.show()

    def reversible(self, caption, tables, action):
        self.offer_undo(caption, worklog.reversible(self.app.db, tables, action))
        self.refresh_all()

    def undo_edit(self):
        undo = self._undo
        self._forget_undo()
        if not undo:
            return False
        if not undo():
            self.feedback('Could not undo', 'A newer change was kept.')
        else:
            self.app.publish()
            self.refresh_all()
        return True

    def record_outcome(self, start, outcome, **fields):
        row = self.app.db.execute('SELECT work_id FROM sessions WHERE start=?', (start,)).fetchone()
        if not row:
            return
        if outcome != 'Done':
            self.app.update_session(start, outcome=outcome, **fields)
            return
        # Undo completion independently of text typed before clicking Done.
        if any(value is not None for value in fields.values()):
            self.app.update_session(start, **fields)
        self.reversible('Task completed', {
            'work_items': ('id=?', row), 'appointments': ('work_id=?', row),
            'sessions': ('start=?', (start,))},
            lambda: self.app.update_session(start, outcome='Done'))

    def archive_task(self, wid, archive=True):
        if self.app.state.get('work_id') == wid:
            self.feedback('Timer active', 'Finish this timer before archiving the task.')
            return
        item = worklog.get(self.app.db, wid)
        if not item or bool(item['archived']) == archive:
            return
        caption = 'Task restored' if not archive else 'Task archived'
        if archive and worklog.pending_for(self.app.db, wid):
            caption += ' · reminder cancelled'
        self.reversible(caption, {'work_items': ('id=?', (wid,)), 'appointments': ('work_id=?', (wid,))},
                        lambda: self.app.update_work(wid, archived=archive))

    def complete_task(self, wid):
        if self.app.state.get('work_id') == wid:
            start = self.app.state['start']
            if self.app.state['phase'] == 'break':
                self.save_pending_break_notes()
            elif not self.app._end_attempt('completed'):
                return
            if self.app.state['phase'] != 'break':
                self.app.state = {}
                self.app.save()
                dismiss_popup()
            self.record_outcome(start, 'Done')
        else:
            self.reversible('Task completed', {
                'work_items': ('id=?', (wid,)), 'appointments': ('work_id=?', (wid,))},
                lambda: self.app.update_work(wid, outcome='Done'))

    def _cancel_feedback(self, *_):
        if self._inline_timeout:
            GLib.source_remove(self._inline_timeout)
            self._inline_timeout = None
        self._inline_action_cb = None

    def _build_footer(self, root):
        bar = styled(Gtk.Box(spacing=8), 'fd-footer')
        root.pack_end(bar, False, False, 0)
        self.phase_badge = styled(Gtk.Label(label='Ready'), 'fd-badge')
        bar.pack_start(self.phase_badge, False, False, 0)
        self.coverage = make_button('Check setup', lambda: self.notebook.set_current_page(4), 'fd-warn')
        self.coverage.get_style_context().add_class('fd-pill')
        bar.pack_start(self.coverage, False, False, 0)
        self.pause_btn = make_button('Pause tracking', self.app.toggle_pause, 'fd-plain')
        self.pause_btn.set_tooltip_text('Pause activity sampling only. The timer and restrictions stay on.')
        bar.pack_end(self.version_btn, False, False, 0)
        bar.pack_end(self.pause_btn, False, False, 0)
        bar.pack_end(make_button('Quick guide', self._quick_guide, 'fd-plain'), False, False, 0)

    def _quick_guide(self):
        dialog = Gtk.Dialog(title='Quick guide', transient_for=self, modal=True)
        dialog.add_button('Close', Gtk.ResponseType.CLOSE)
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        area.set_border_width(20)
        for title, description in (
            ('Start immediately  ·  Enter', 'Type a task on Focus and press Enter to start. Leaving it blank starts an untitled timer without renaming saved work. Presets (10 one-shot, 25, 60), minutes, and mode stay visible; open Options ▾ for 120/240/360, default duration, break, goal and browser settings.'),
            ('Save a task  ·  Ctrl+N', 'Name one result and press Enter. On Focus, the new task is bound and ready to start or schedule. Choose New task to clear the binding.'),
            ('Day  ·  Alt+0', 'Set sleep and meals in Daily routine. Pick an open gap for a task or repeating commitment. Unstarted bookings hold their full remaining interval until end, move or skip.'),
            ('Reminder & late starts', 'Choose Set reminder to schedule a date and time. Starting late offers whole remaining minutes (floor) clamped to the next hard boundary. Dismissing a popup never skips or deletes the task.'),
            ('During a booking', 'Typing different work shows an inline choice: Start mine anyway (leaves the reservation intact) or Move booking. Held or missed reminders open anchored review for that occurrence.'),
            ('Focus  ·  Ctrl+Enter', 'Runs your typed/selected form first. With untouched blank input and one current eligible booking, starts that booking. Never starts a suggestion or future booking implicitly.'),
            ('Next Up  ·  Ctrl+Shift+Enter', 'Drag handles to reorder ready items (or Alt+Up / Alt+Down). The first eligible item starts and can shorten before class, travel or a booking.'),
            ('Pause or resume  ·  Ctrl+Space', 'Pause or resume focus and blocking. Alt+E focuses Emergency stop; press Space to release. Use Stuck? to shrink the next step directly, or Waiting on… to record a blocker.'),
            ('Break', 'Done, Progress and Blocked are optional (1, 2 or 3 outside text fields); extra notes, topics and reminders sit under Details. Rest suppresses repeated suggestions; use Choose another (Ctrl+K) to pick work. On Wayland, click a transition prompt to interact with it.'),
            ('Classes & Goals', 'Start prep creates a linked assessment task once. Goals show Start 10 min, Mark done (when applicable) and direct Log work.'),
            ('Study suggestions', 'Expand under Next Up for optional free-time ideas. Nothing here is booked or starts automatically.'),
            ('Saved thoughts  ·  Ctrl+P', 'Capture an interruption without losing focus. Use Make task later if it needs action.'),
            ('Review', 'Separates unresolved plans from actual work. Check coverage, attendance and deadlines; log offline work from Today’s log.'),
        ):
            area.add(styled(Gtk.Label(label=title, xalign=0), 'fd-section'))
            area.add(styled(Gtk.Label(label=description, xalign=0, wrap=True, max_width_chars=52), 'fd-muted'))
        academics_ui.wrap_dialog_content(dialog, area)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    @staticmethod
    def _mark_selected(button, selected):
        ctx = button.get_style_context()
        if selected:
            ctx.add_class('fd-current')
        else:
            ctx.remove_class('fd-current')

    def _select_nav(self, page):
        section = {3: 2, 4: 1, 7: 6}.get(page, page)
        secondary = section in (5, 2, 1)
        self.more_nav.set_label(self.nav_buttons[section].get_label() if secondary else 'More')
        for target, button in self.nav_buttons.items():
            self._mark_selected(button, target == section)
        self._mark_selected(self.more_nav, secondary)
        clear_children(self.subnav)
        if section in (0, 5, 8, 9):
            self.subnav.hide()
            return
        if section == 6:
            options = ((6, 'Timetable'), (7, 'Courses'))
        elif section == 2:
            options = ((2, 'Insights'), (3, 'Timeline'))
        else:
            options = ((1, 'Rules & schedule'), (4, 'Setup & version'))
        for target, label in options:
            btn = make_button(label, lambda p=target: self.notebook.set_current_page(p), 'fd-pill')
            if target == page:
                btn.get_style_context().add_class('fd-pill-active')
            self.subnav.pack_start(btn, False, False, 0)
        self.subnav.show_all()

    def _run_inline_action(self):
        cb = self._inline_action_cb
        self._cancel_feedback()
        self.inline.hide()
        if cb:
            cb()

    def feedback(self, title, message, duration=6, *, action_label=None, action=None):
        self._cancel_feedback()
        self.inline_text.set_text(f'{title}   ·   {message}')
        self._inline_action_cb = action if (action_label and action) else None
        if self._inline_action_cb:
            self.inline_action.set_label(action_label)
            self.inline_action.show()
        else:
            self.inline_action.hide()
        self.inline.show()

        def hide():
            self._inline_timeout = None
            self._inline_action_cb = None
            self.inline.hide()
            return False

        self._inline_timeout = GLib.timeout_add_seconds(duration, hide)

    def _scrolled_tab(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        box = goal_ui.PageContent()
        scroll.add(box)
        return scroll, box

    def _build_focus_tab(self):
        scroll, box = self._scrolled_tab()

        self.focus_scroll = scroll

        def center_content(_, width):
            wide = width > 1000
            paired = wide and self.focus_booking_box.get_visible()
            self.focus_split.set_orientation(Gtk.Orientation.HORIZONTAL if wide else Gtk.Orientation.VERTICAL)
            parent = self.focus_split if paired else self.focus_dashboard_box
            later = self.focus_later_box
            if later.get_parent() != parent:
                focused = self.get_focus()
                restore = focused and focused.is_ancestor(later)
                later.get_parent().remove(later)
                parent.pack_start(later, False, True, 0)
                if restore:
                    focused.grab_focus()
            later.set_size_request(320 if paired else -1, -1)
            later.set_hexpand(not paired)
            for group, limit in responsive:
                horizontal = width > limit
                group.set_orientation(Gtk.Orientation.HORIZONTAL if horizontal else Gtk.Orientation.VERTICAL)

        responsive = []
        goal_ui.on_layout(scroll, center_content)

        # Keep secondary controls together below the start composer.
        self.focus_tools = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), 'fd-tools')
        self.ready_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.ready_box.get_style_context().add_class('fd-hero-ready')

        self.finish_row = styled(Gtk.Box(spacing=5), 'fd-note-box')
        box.pack_start(self.finish_row, False, False, 0)
        box.reorder_child(self.finish_row, 0)

        # Idle overview and persistent immediate-start composer.
        self.focus_dashboard_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self.focus_summary_row = styled(Gtk.Box(spacing=8), 'fd-focus-summary')
        responsive.append((self.focus_summary_row, 760))
        summary = Gtk.Box(spacing=8)
        header_actions = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.focus_summary_row.pack_start(summary, True, True, 0)
        self.focus_summary_row.add(header_actions)
        self.focus_date_label = styled(Gtk.Label(label='Today', xalign=0), 'fd-section')
        self.focus_clock_label = styled(Gtk.Label(label='--:--', xalign=0.5), 'fd-focus-clock')
        self.focus_summary_label = styled(Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR), 'fd-muted')
        summary.pack_start(self.focus_date_label, False, False, 0)
        summary.pack_start(self.focus_clock_label, False, False, 0)
        summary.pack_start(self.focus_summary_label, True, True, 6)
        self.focus_dashboard_box.pack_start(self.focus_summary_row, False, False, 0)

        self.focus_alert_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.focus_alert_box.set_no_show_all(True)
        self.focus_dashboard_box.pack_start(self.focus_alert_box, False, False, 0)

        # Current booking card sits above the composer when a booking is active now.
        self.focus_booking_box = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), 'fd-card')
        self.focus_booking_box.get_style_context().add_class('fd-focus-primary')
        self.focus_booking_box.set_no_show_all(True)
        self.focus_split = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self.focus_split.pack_start(self.focus_booking_box, True, True, 0)
        self.focus_dashboard_box.add(self.focus_split)

        # Persistent start composer: never inside an expander, never below Later today.
        self.focus_dashboard_box.pack_start(self.ready_box, False, False, 0)

        self.class_banner = styled(Gtk.Box(spacing=8), 'fd-dayline')
        self.class_banner.set_no_show_all(True)
        self.focus_dashboard_box.pack_start(self.class_banner, False, False, 0)

        self.draft_row = styled(Gtk.Box(spacing=8), 'fd-note-box')
        self.draft_row.set_no_show_all(True)
        self.focus_dashboard_box.pack_start(self.draft_row, False, False, 0)

        self.focus_primary_box = styled(Gtk.Box(spacing=8), 'fd-dayline')
        self.focus_primary_box.set_no_show_all(True)
        self.focus_dashboard_box.add(self.focus_primary_box)

        self.focus_later_box = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), 'fd-card')
        self.focus_later_box.get_style_context().add_class('fd-compact')
        self.focus_later_box.set_valign(Gtk.Align.START)
        self.focus_dashboard_box.add(self.focus_later_box)
        header_actions.add(make_button('Plan time', lambda: self.day_page.edit(), 'fd-pill'))
        self.focus_new_btn = make_button('+ New task…', self._capture_task, 'fd-pill')
        self.focus_new_btn.set_tooltip_text('Save a new task · Ctrl+N')
        self.focus_log_btn = make_button('Log work', lambda: self._work_dialog(), 'fd-pill')
        self.focus_log_btn.set_tooltip_text('Record offline work')
        header_actions.pack_end(self.focus_new_btn, False, False, 0)
        header_actions.pack_end(self.focus_log_btn, False, False, 0)
        self._focus_controls = {}
        box.pack_start(self.focus_dashboard_box, False, False, 0)
        box.reorder_child(self.focus_dashboard_box, 1)

        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.ready_heading = styled(Gtk.Label(xalign=0), 'fd-section')
        self.ready_heading.set_no_show_all(True)
        form.add(self.ready_heading)
        self.recovery_row = styled(Gtk.Box(spacing=8), 'fd-note-box')
        self.recovery_row.set_no_show_all(True)
        form.add(self.recovery_row)
        self.task_conflict_row = styled(Gtk.Box(spacing=8), 'fd-focus-alert')
        self.task_conflict_row.set_no_show_all(True)
        self.task_conflict_label = styled(Gtk.Label(label='Task changed · Review', xalign=0, wrap=True), 'fd-goal-line')
        self.task_conflict_row.pack_start(self.task_conflict_label, True, True, 0)
        self.task_review = make_button('Review', self._review_selected_conflict, 'fd-mini')
        self.task_conflict_row.add(self.task_review)
        form.add(self.task_conflict_row)
        self.booking_conflict_row = styled(Gtk.Box(spacing=8), 'fd-focus-alert')
        self.booking_conflict_row.set_no_show_all(True)
        self.booking_conflict_label = styled(Gtk.Label(label='', xalign=0, wrap=True), 'fd-goal-line')
        self.booking_conflict_row.pack_start(self.booking_conflict_label, True, True, 0)
        self.booking_move_btn = make_button('Move booking', self._move_active_booking_from_form, 'fd-mini')
        self.booking_override_btn = make_button('Start mine anyway', lambda: self._submit_ready_form(override_booking=True), 'fd-mini')
        self.booking_conflict_row.pack_end(self.booking_move_btn, False, False, 0)
        self.booking_conflict_row.pack_end(self.booking_override_btn, False, False, 0)
        form.add(self.booking_conflict_row)

        self.ready_box.pack_start(form, False, False, 0)
        self.goal_entry = styled(Gtk.Entry(text='', placeholder_text='What will you work on?'), 'fd-goal')
        self.goal_entry.get_accessible().set_name('What will you work on?')
        self.goal_entry.connect('changed', self._goal_changed)
        self.goal_entry.connect('activate', lambda *_: self._submit_ready_form())
        self.goal_entry.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, 'document-edit-symbolic')
        title_row = Gtk.Box(spacing=8)
        responsive.append((title_row, 640))
        title_actions = Gtk.Box(spacing=8)
        title_row.pack_start(self.goal_entry, True, True, 0)
        self.new_result = make_button('New task', self._new_result, 'fd-plain')
        self.new_result.set_tooltip_text('Clear the bound task and start a fresh timer')
        self.new_result.set_no_show_all(True)
        title_actions.pack_start(self.new_result, False, False, 0)
        self.start_btn = make_button('Start · 25 min', lambda: self._submit_ready_form(), 'suggested-action')
        self.start_btn.set_size_request(-1, 38)
        self.start_btn.set_tooltip_text('Start the visible timer · Enter / Ctrl+Enter')
        title_row.add(title_actions)
        title_actions.pack_end(self.start_btn, False, False, 0)
        form.pack_start(title_row, False, False, 0)

        self.plan_details = Gtk.MenuButton()
        self.plan_details.get_style_context().add_class('fd-options')
        self.plan_details.set_tooltip_text('Long presets, default duration, break, goal and browser options')
        settings = Gtk.Popover()
        self.plan_details.set_popover(settings)
        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=14)
        options_scroll = Gtk.ScrolledWindow()
        options_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        options_scroll.set_propagate_natural_height(True)
        options_scroll.set_max_content_height(360)
        options_scroll.add(options)
        settings.add(options_scroll)

        # Inline presets (10 one-shot, 25, 60) + custom spin directly in the composer.
        dur_group = Gtk.Box(spacing=4)
        self.preset_btns = {}
        for mins, caption in ((10, '10'), (25, '25'), (60, '60')):
            handler = self._apply_one_shot_10 if mins == 10 else (lambda m=mins: self._set_duration(m))
            btn = make_button(caption, handler, 'fd-pill')
            if mins == 10:
                btn.set_tooltip_text('One-shot 10 min timer (keeps your usual duration)')
            self.preset_btns[mins] = btn
            dur_group.pack_start(btn, False, False, 0)
        self.minutes_spin = Gtk.SpinButton.new_with_range(1, core.MAX_FOCUS_MINUTES, 1)
        self.minutes_spin.set_value(self.app.cfg['minutes'])
        self.minutes_spin.connect('value-changed', self._on_minutes_spin)
        self.minutes_spin.get_accessible().set_name('Focus minutes')
        dur_group.pack_start(self.minutes_spin, False, False, 0)
        dur_group.add(Gtk.Label(label='min'))

        # Long presets, default duration save, break, goal, and Closed work options in popover.
        options.add(styled(Gtk.Label(label='Longer presets', xalign=0), 'fd-section'))
        long_dur_row = Gtk.Box(spacing=6)
        for mins, caption in ((120, '120'), (240, '240'), (360, '360')):
            btn = make_button(caption, lambda m=mins: self._set_duration(m), 'fd-pill')
            self.preset_btns[mins] = btn
            long_dur_row.pack_start(btn, False, False, 0)
        options.pack_start(long_dur_row, False, False, 0)
        save_default_btn = make_button('Save current duration as default', self._save_default_duration, 'fd-plain')
        save_default_btn.set_tooltip_text('Keep this focus length as your usual default')
        options.pack_start(save_default_btn, False, False, 0)

        rest_row = Gtk.Box(spacing=6)
        rest_row.add(Gtk.Label(label='Break minutes', xalign=0))
        self.break_spin = Gtk.SpinButton.new_with_range(1, core.MAX_BREAK_MINUTES, 1)
        self.break_spin.set_value(self.app.cfg['break_minutes'])
        self.break_spin.connect('value-changed', self._on_break_spin)
        self.break_spin.get_accessible().set_name('Break minutes')
        rest_row.pack_end(self.break_spin, False, False, 0)
        options.add(rest_row)
        options.add(Gtk.Separator())

        # Mode selector and Options button directly on the composer controls row.
        mode_group = Gtk.Box(spacing=6)
        modes = styled(Gtk.Box(homogeneous=True), 'linked')
        self.prof_btns = {}
        self._syncing_mode = False
        for key, label in (('research', 'Research'), ('closed', 'Closed work')):
            btn = Gtk.ToggleButton(label=label)
            btn.get_style_context().add_class('fd-pill')
            btn.connect('toggled', self._mode_changed, key)
            self.prof_btns[key] = btn
            modes.add(btn)
        mode_group.pack_start(modes, False, False, 0)
        mode_group.pack_start(self.plan_details, False, False, 0)

        controls = styled(Gtk.Box(spacing=8), 'fd-ready-controls')
        controls.add(dur_group)
        controls.add(mode_group)
        responsive.append((controls, 700))
        form.add(controls)

        hint_row = Gtk.Box(spacing=8)
        self.mode_hint = styled(Gtk.Label(xalign=0, wrap=True, max_width_chars=44), 'fd-muted')
        self.mode_hint.set_no_show_all(True)
        hint_row.pack_start(self.mode_hint, True, True, 0)
        self.mode_setup = make_button('Set up', self.app._open_setup, 'fd-mini')
        self.mode_setup.set_no_show_all(True)
        hint_row.pack_end(self.mode_setup, False, False, 0)
        form.pack_start(hint_row, False, False, 0)

        step_row = Gtk.Box(spacing=8)
        self.first_entry = Gtk.Entry(placeholder_text='First step (optional)')
        self.first_entry.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, 'go-next-symbolic')
        self.first_entry.get_accessible().set_name('First step (optional)')
        self.first_entry.connect('activate', lambda *_: self._submit_ready_form())
        self._preedit = {}
        for entry in (self.goal_entry, self.first_entry):
            entry.connect('preedit-changed', lambda w, text: self._preedit.update({w: bool(text)}))
        self.first_entry.connect('changed', lambda *_: self._sync_ready_pills())
        step_row.pack_start(self.first_entry, True, True, 0)
        step_row.pack_end(make_button('Set reminder', self._plan_ready, 'fd-plain'), False, False, 0)
        form.pack_start(step_row, False, False, 0)

        self.ready_checkpoint = self._checkpoint_label()
        form.pack_start(self.ready_checkpoint, False, False, 0)

        self.min_browsers_toggle = Gtk.CheckButton(label='Minimize browsers')
        self.min_browsers_toggle.set_tooltip_text('Minimize browsers during Closed work')
        self.min_browsers_toggle.set_active(self.app.cfg.get('minimize_browsers_in_closed', core.BASE['minimize_browsers_in_closed']))
        self.min_browsers_toggle.connect('toggled', self._on_focus_min_browsers_toggled)
        options.add(self.min_browsers_toggle)
        self._goal_name = ''
        self.goal_choice = Gtk.ComboBoxText()
        self.goal_choice.connect('changed', self._cache_goal_name)
        self._initial_break = self.app.cfg['break_minutes']
        self.goal_choice.get_accessible().set_name('Linked goal')
        self.goal_choice.set_tooltip_text('Count this work toward a long-term goal')
        options.pack_start(self.goal_choice, False, False, 0)
        options_scroll.show_all()
        if not self.app.settings.get('dismissed_tab_tip'):
            tip = Gtk.Box(spacing=4)
            tip.pack_start(goal_ui.label('Save edits before starting. Blocked tabs will redirect.'),
                           True, True, 0)
            def dismiss_tip():
                self.app.settings['dismissed_tab_tip'] = True
                core.write(self.app.conf_dir / 'preferences.json', self.app.settings)
                tip.destroy()
            close = make_button('Got it', dismiss_tip, 'fd-mini')
            tip.add(close)
            self.ready_box.add(tip)

        # 2. Active Focus Hero Box
        self.active_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.active_box.get_style_context().add_class('fd-hero-focus')
        box.pack_start(self.active_box, False, False, 0)

        top_active = Gtk.Box(spacing=16)
        self.active_progress = Countdown()
        self.active_timer = self.active_progress.label
        top_active.pack_start(self.active_progress, False, False, 0)
        context = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER)
        self.active_end_label = styled(Gtk.Label(xalign=0), 'fd-eyebrow')
        context.pack_start(self.active_end_label, False, False, 0)
        self.active_task_label = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=46)
        self.active_task_label.set_lines(2)
        self.active_task_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.active_task_label.get_style_context().add_class('fd-muted')
        task_line = Gtk.Box(spacing=8)
        task_line.pack_start(self.active_task_label, True, True, 0)
        self.name_task_btn = make_button('Name task', self._name_task, 'fd-mini')
        task_line.add(self.name_task_btn)
        context.add(task_line)
        self.active_carry_label = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=46)
        self.active_carry_label.set_lines(2)
        self.active_carry_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.active_carry_label.get_style_context().add_class('fd-title')
        context.pack_start(self.active_carry_label, False, False, 0)
        self.active_checkpoint = self._checkpoint_label()
        context.pack_start(self.active_checkpoint, False, False, 0)
        self.active_checkpoint_feedback = styled(Gtk.Label(xalign=0, wrap=True, max_width_chars=46), 'fd-goal-line')
        self.active_checkpoint_feedback.set_no_show_all(True)
        context.pack_start(self.active_checkpoint_feedback, False, False, 0)
        top_active.pack_start(context, True, True, 0)
        self.active_box.pack_start(top_active, False, False, 0)
        step_actions = Gtk.Box(spacing=6)
        self.advance_btn = make_button('Step done', self.app.advance, 'fd-pill-active')
        self.open_btn = make_button('Open work', lambda: self.app.open_resource(self.app.state['work_id']))
        self.started_btn = make_button('I’ve started', self._confirm_start, 'fd-plain')
        self.stuck_btn = make_button('Stuck?', self.make_smaller, 'fd-plain')
        self.stuck_btn.set_tooltip_text('Shrink the next step without restarting the timer')
        self.stuck_btn.get_accessible().set_name('Stuck? Make next step smaller')
        self.waiting_btn = make_button('Waiting on…', self._prompt_waiting_on, 'fd-plain')
        self.waiting_btn.set_tooltip_text('Record a blocker and unblock later')
        for btn in (self.advance_btn, self.open_btn, self.started_btn):
            step_actions.pack_start(btn, False, False, 0)
        self.checkpoint_btn = make_button('Checkpoint', self._save_checkpoint, 'fd-mini')
        self.checkpoint_btn.set_tooltip_text('Record a finding and where to resume without ending the timer')
        step_actions_extra = Gtk.Box(spacing=8)
        step_actions_wrap = Gtk.Box(spacing=8)
        step_actions_wrap.pack_start(step_actions, True, True, 0)
        step_actions_wrap.add(step_actions_extra)
        responsive.append((step_actions_wrap, 760))
        step_actions_extra.pack_end(self.waiting_btn, False, False, 0)
        step_actions_extra.pack_end(self.stuck_btn, False, False, 0)
        step_actions_extra.pack_end(self.checkpoint_btn, False, False, 0)
        self.active_box.pack_start(step_actions_wrap, False, False, 0)
        self.note_row = Gtk.Box(spacing=6)
        note_row = self.note_row
        self.active_note_entry = Gtk.Entry(placeholder_text='e.g. Run one failed trial')
        note_row.pack_start(self.active_note_entry, True, True, 0)
        self.active_note_entry.get_accessible().set_name('Smaller next action')
        self.active_note_entry.connect('activate', lambda *_: self._save_active_note())
        note_row.pack_end(make_button('Set action', self._save_active_note), False, False, 0)
        note_row.pack_end(make_button('Cancel', self._cancel_smaller, 'fd-plain'), False, False, 0)
        self.active_box.pack_start(note_row, False, False, 0)

        self.active_rules_label = Gtk.Label(xalign=0, wrap=True)
        self.active_rules_label.get_style_context().add_class('fd-muted')

        active_btns = Gtk.Box(spacing=8)
        self.focus_pause_btn = make_button('Pause focus', self.app.toggle_focus_pause, 'fd-options')
        self.focus_pause_btn.set_tooltip_text('Pause or resume the timer and blocking · Ctrl+Space')
        active_btns.add(self.focus_pause_btn)
        self.add_time_btn = make_button('+5 min', self.app.extend_focus, 'fd-plain')
        active_btns.add(self.add_time_btn)
        self.switch_btn = make_button('Switch task', self._switch_task, 'fd-plain')
        active_btns.add(self.switch_btn)
        self.finish_btn = make_button('Finish', self.app.finish_early, 'suggested-action')
        self.finish_btn.set_tooltip_text(
            f'Save elapsed time. Under {core.BREAK_THRESHOLD_MINUTES} active minutes returns directly to Focus without a break.')
        active_btns_extra = Gtk.Box(spacing=8)
        active_btns_wrap = Gtk.Box(spacing=8)
        active_btns_wrap.pack_start(active_btns, True, True, 0)
        active_btns_wrap.add(active_btns_extra)
        responsive.append((active_btns_wrap, 640))
        active_btns_extra.pack_end(self.finish_btn, False, False, 0)
        self.stop_btn = make_button('Stop', self._request_stop, 'fd-plain')
        self.stop_btn.set_tooltip_text('Stop without a break (uses cooldown if enabled). Elapsed time stays in history.')
        active_btns_extra.pack_end(self.stop_btn, False, False, 0)
        active_btns_wrap.get_style_context().add_class('fd-action-row')
        self.active_box.pack_start(active_btns_wrap, False, False, 0)
        self.active_box.add(goal_ui.label(
            f'Finish saves time and gives a break after {core.BREAK_THRESHOLD_MINUTES} active minutes. '
            'Stop skips the break and uses cooldown if enabled.', 'fd-muted'))
        context.add(self.active_rules_label)

        self.stop_cooldown_box = Gtk.Box(spacing=8)
        self.stop_cooldown_box.get_style_context().add_class('fd-row')
        self.stop_cooldown_label = Gtk.Label(label='Pause — take a breath before releasing.', xalign=0, wrap=True)
        self.stop_cooldown_box.pack_start(self.stop_cooldown_label, True, True, 0)
        self.stop_keep_btn = make_button('Keep focusing', self._cancel_stop, 'suggested-action')
        self.stop_cooldown_box.pack_end(self.stop_keep_btn, False, False, 0)
        self.stop_confirm_btn = make_button('Stop focus', self._confirm_stop, 'destructive-action')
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
        self.break_kind_label = Gtk.Label(xalign=0, wrap=True)
        break_top.pack_start(self.break_kind_label, True, True, 0)
        self.end_break_btn = make_button('End break', self.app.skip_break, 'fd-plain')
        break_top.pack_end(self.end_break_btn, False, False, 0)
        self.break_kind_label.get_style_context().add_class('fd-section')
        self.break_box.pack_start(break_top, False, False, 0)

        self.break_progress = Gtk.ProgressBar()
        self.break_box.pack_start(self.break_progress, False, False, 0)

        # Minimal optional reflection during break: Done/Progress/Blocked + Next step.
        ref_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.break_task_heading = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.break_task_heading.set_lines(2)
        self.break_task_heading.set_ellipsize(Pango.EllipsizeMode.END)
        self.break_task_heading.get_style_context().add_class('fd-title')
        ref_card.pack_start(self.break_task_heading, False, False, 0)

        self.break_result = Gtk.Entry(placeholder_text='What changed or got in the way? (optional)')
        self.break_note = Gtk.Entry(placeholder_text='Next step or tomorrow’s cue (optional)')
        outcomes = Gtk.Box(spacing=6, homogeneous=True)
        self.outcome_buttons = {}
        extra_outcomes = Gtk.Box(spacing=6)
        for idx, choice in enumerate(worklog.OUTCOMES):
            btn = make_button(choice, lambda c=choice: self._save_break_reflection(c),
                              'fd-pill' if idx >= 3 else '')
            self.outcome_buttons[choice] = btn
            if idx < 3:
                outcomes.pack_start(btn, True, True, 0)
            else:
                extra_outcomes.pack_start(btn, False, False, 0)
        ref_card.pack_start(outcomes, False, False, 0)
        note_line = Gtk.Box(spacing=10)
        note_label = styled(Gtk.Label(label='Next step', xalign=0, width_chars=9), 'fd-muted')
        note_label.set_mnemonic_widget(self.break_note)
        self.break_note.get_accessible().set_name('Next step')
        note_line.pack_start(note_label, False, False, 0)
        note_line.pack_start(self.break_note, True, True, 0)
        self.break_note.connect('activate', lambda *_: self._save_break_reflection())
        ref_card.pack_start(note_line, False, False, 0)

        self.break_feedback = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.break_feedback.get_style_context().add_class('fd-muted')
        ref_card.pack_start(self.break_feedback, False, False, 0)

        # Secondary notes, topics, reminders and extra outcomes stay folded during rest.
        self.break_details_expand = Gtk.Expander(label='Details')
        self.break_details_expand.get_style_context().add_class('fd-section-row')
        details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6)
        if len(worklog.OUTCOMES) > 3:
            details_box.pack_start(extra_outcomes, False, False, 0)
        res_line = Gtk.Box(spacing=10)
        res_label = styled(Gtk.Label(label='Result', xalign=0, width_chars=9), 'fd-muted')
        res_label.set_mnemonic_widget(self.break_result)
        self.break_result.get_accessible().set_name('Result')
        res_line.pack_start(res_label, False, False, 0)
        res_line.pack_start(self.break_result, True, True, 0)
        self.break_result.connect('activate', lambda *_: self._save_break_reflection())
        details_box.pack_start(res_line, False, False, 0)
        self.break_topics_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        details_box.pack_start(self.break_topics_box, False, False, 0)
        save_row = Gtk.Box(spacing=8)
        self.break_waiting_btn = make_button('Waiting on…', self._break_waiting, 'fd-plain')
        save_row.pack_start(self.break_waiting_btn, False, False, 0)
        self.plan_next_btn = make_button('Set reminder', self._plan_break, 'fd-plain')
        save_row.pack_end(self.plan_next_btn, False, False, 0)
        save_row.pack_end(make_button('Save notes', self._save_break_reflection), False, False, 0)
        details_box.pack_start(save_row, False, False, 0)
        self.break_details_expand.add(details_box)
        ref_card.pack_start(self.break_details_expand, False, False, 0)
        self.break_box.pack_start(ref_card, False, False, 0)

        break_btns = styled(Gtk.Box(spacing=8), 'fd-action-row')
        self.break_extend_btn = make_button('+5 min focus', self.app.extend, 'fd-plain')
        self.break_extend_btn.set_tooltip_text('Opt-in extension of the just-finished session')
        break_btns.pack_start(self.break_extend_btn, False, False, 0)
        self.continue_btn = make_button('Continue work', self._break_handoff, 'suggested-action')
        self.break_next_btn = make_button('Choose another', self.open_palette, 'fd-plain')
        self.break_next_btn.set_tooltip_text('Pick another task without leaving rest notes unsaved · Ctrl+K')
        break_btns.pack_start(self.continue_btn, False, False, 0)
        break_btns.pack_end(self.break_next_btn, False, False, 0)
        self.break_box.pack_start(break_btns, False, False, 0)

        # Checklist
        steps_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        steps_card.get_style_context().add_class('fd-card')
        steps_top = Gtk.Box(spacing=8)
        self.steps_heading = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.steps_heading.get_style_context().add_class('fd-item-title')
        steps_top.pack_start(self.steps_heading, True, True, 0)
        self.steps_clear_btn = make_button('Clear done', self._clear_done_steps, 'fd-mini')
        steps_top.pack_end(self.steps_clear_btn, False, False, 0)
        steps_card.pack_start(steps_top, False, False, 0)
        self.steps_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        steps_card.pack_start(self.steps_list_box, False, False, 0)
        step_add_row = Gtk.Box(spacing=6)
        self.step_entry = Gtk.Entry(placeholder_text='Write one next action…')
        self.step_entry.connect('activate', lambda *_: self._add_step())
        step_add_row.pack_start(self.step_entry, True, True, 0)
        step_add_row.pack_end(make_button('+ Step', self._add_step, 'fd-mini'), False, False, 0)
        steps_card.pack_start(step_add_row, False, False, 0)
        self.steps_expand = Gtk.Expander(label='Steps')
        self.steps_expand.add(steps_card)
        self.steps_expand.connect('notify::expanded', lambda w, *_: self._refresh_steps() if w.get_expanded() else None)

        # Quick capture
        self.park_expand = Gtk.Expander(label='Save a thought')
        park_add_row = Gtk.Box(spacing=6)
        self.park_entry = Gtk.Entry(placeholder_text='Save an idea without switching tasks…', max_length=240)
        self.park_entry.connect('activate', lambda *_: self._add_park())
        park_add_row.pack_start(self.park_entry, True, True, 0)
        park_add_row.pack_end(make_button('Save for later', self._add_park), False, False, 0)

        self.park_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        self.today_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        suggestions = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4), 'fd-card')
        suggestions.get_style_context().add_class('fd-compact')
        self.next_up_box = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2), 'fd-suggestions')
        self.next_goal = self.next_up_box
        suggestions.add(self.next_up_box)
        self.queue_expand = Gtk.Expander(label='Next Up')
        self.queue_expand.get_style_context().add_class('fd-section-row')
        self.queue_expand.add(suggestions)
        self.today_card.pack_start(self.queue_expand, False, False, 0)
        self.plan_expand = Gtk.Expander(label='Study suggestions · optional')
        self.plan_box = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), 'fd-card')
        self.plan_expand.add(self.plan_box)
        self.plan_expand.connect('notify::expanded', lambda *_: self._refresh_plan())
        self.today_card.pack_start(self.plan_expand, False, False, 0)
        self.waiting_expand = Gtk.Expander(label='Waiting on (0)')
        self.waiting_list_box = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), 'fd-card')
        self.waiting_expand.add(self.waiting_list_box)
        self.today_card.pack_start(self.waiting_expand, False, False, 0)
        self.log_expand = Gtk.Expander(label='Today’s log')
        log_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.log_expand.add(log_box)
        self.today_card.pack_start(self.log_expand, False, False, 0)
        self.today_slot_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        log_box.add(self.today_slot_box)
        self.capture_row = park_add_row
        self.saved_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.saved_box.pack_start(self.capture_row, False, False, 0)
        self.saved_box.pack_start(self.park_list_box, False, False, 0)
        self.park_expand.add(self.saved_box)
        for section in (self.plan_expand, self.waiting_expand, self.log_expand,
                        self.steps_expand, self.park_expand):
            section.get_style_context().add_class('fd-section-row')
        for area in (self.today_card, self.steps_expand, self.park_expand):
            self.focus_tools.pack_start(area, False, False, 0)
        box.pack_start(self.focus_tools, False, False, 0)

        return scroll

    def _build_rules_tab(self):
        scroll, box = self._scrolled_tab()

        def section(title, content):
            row = styled(Gtk.Expander(label=title), 'fd-section-row')
            content.set_margin_top(10)
            row.add(content)
            return row

        tools = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), 'fd-tools')
        apps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        apps.add(styled(Gtk.Label(label='Research minimizes blocked apps. Closed work keeps only allowed apps visible.',
                                  xalign=0, wrap=True), 'fd-muted'))
        self.open_apps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._app_rules = None
        apps.pack_start(self.open_apps, False, False, 0)
        tools.add(section('Open apps', apps))

        self.rules_lists_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        tools.add(section('Site restrictions, app rules and privacy', self.rules_lists_box))

        # Schedule section
        sched_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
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
        self.sched_time_entry = TimePicker('09:30')
        fields_row.pack_start(self.sched_time_entry, False, False, 0)
        self.sched_prof_combo = Gtk.ComboBoxText()
        self.sched_prof_combo.append_text('research')
        self.sched_prof_combo.append_text('closed')
        self.sched_prof_combo.set_active(0)
        fields_row.pack_start(self.sched_prof_combo, False, False, 0)
        self.sched_task_entry = Gtk.Entry(placeholder_text='Scheduled focus task')
        fields_row.pack_start(self.sched_task_entry, True, True, 0)
        fields_row.pack_end(make_button('+ Add slot', self._add_schedule_slot, 'suggested-action'), False, False, 0)
        add_box.pack_start(fields_row, False, False, 0)
        self.sched_action = Gtk.Entry(placeholder_text='First action (optional)')
        self.sched_resource = Gtk.Entry(placeholder_text='Pinned document, folder or https link (optional)')
        self.sched_auto = Gtk.CheckButton(label='Apply protection automatically at this time')
        for widget in (self.sched_action, self.sched_resource, self.sched_auto):
            add_box.pack_start(widget, False, False, 0)
        sched_card.pack_start(add_box, False, False, 0)
        tools.add(section('Recurring schedules', sched_card))
        tools.add(section('Advanced', make_button('Open settings.json', self._open_settings_json, 'fd-plain')))

        adv_card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10), 'fd-card')
        adv_card.add(styled(Gtk.Label(label='Daily preferences', xalign=0), 'fd-section'))
        daily = Gtk.Box(spacing=10)
        adv_card.add(daily)
        behavior = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        num_row = Gtk.Box(spacing=18)
        self.idle_spin = Gtk.SpinButton.new_with_range(1, 30, 1)
        self.idle_spin.set_value(self.app.cfg.get('idle_minutes', 3))
        self.idle_spin.get_accessible().set_name('Idle minutes')
        idle_box = Gtk.Box(spacing=6)
        idle_box.pack_start(Gtk.Label(label='Idle (min)', xalign=0), False, False, 0)
        idle_box.pack_start(self.idle_spin, False, False, 0)
        num_row.add(idle_box)

        self.daily_goal_spin = Gtk.SpinButton.new_with_range(15, 600, 15)
        self.daily_goal_spin.set_value(self.app.cfg.get('daily_goal_minutes', 120))
        self.daily_goal_spin.get_accessible().set_name('Daily goal minutes')
        goal_box = Gtk.Box(spacing=6)
        goal_box.pack_start(Gtk.Label(label='Daily goal (min)', xalign=0), False, False, 0)
        goal_box.pack_start(self.daily_goal_spin, False, False, 0)
        daily.pack_start(goal_box, False, False, 0)
        daily.pack_end(make_button('Daily routine', lambda: routine_ui.edit(self), 'fd-pill'), False, False, 0)

        self.cooldown_spin = Gtk.SpinButton.new_with_range(0, 30, 1)
        self.cooldown_spin.set_value(self.app.cfg.get('stop_cooldown_seconds', core.BASE['stop_cooldown_seconds']))
        self.cooldown_spin.get_accessible().set_name('Early exit delay seconds')
        cool_box = Gtk.Box(spacing=6)
        cool_box.pack_start(Gtk.Label(label='Early exit delay (s)', xalign=0), False, False, 0)
        cool_box.pack_start(self.cooldown_spin, False, False, 0)
        num_row.add(cool_box)
        behavior.add(num_row)

        nudge_row = Gtk.FlowBox()
        nudge_row.set_selection_mode(Gtk.SelectionMode.NONE)
        nudge_row.set_max_children_per_line(3)
        nudge_row.set_min_children_per_line(1)
        nudge_row.set_column_spacing(10)
        nudge_row.set_row_spacing(4)
        self.halfway_chk = Gtk.CheckButton(label='Halfway checkpoint')
        self.halfway_chk.set_active(self.app.cfg.get('halfway_nudge', core.BASE['halfway_nudge']))
        self.winddown_chk = Gtk.CheckButton(label='5m wind-down')
        self.winddown_chk.set_active(self.app.cfg.get('winddown_nudge', core.BASE['winddown_nudge']))
        self.drift_chk = Gtk.CheckButton(label='Rapid-switching drift alerts')
        self.drift_chk.set_active(self.app.cfg.get('drift_alerts', core.BASE['drift_alerts']))
        for chk in (self.halfway_chk, self.winddown_chk, self.drift_chk):
            nudge_row.add(chk)
            chk.get_parent().set_can_focus(False)
        behavior.add(nudge_row)
        self.overlay_chk = Gtk.CheckButton(label='Full-screen reminders and centered timer alerts')
        behavior.add(self.overlay_chk)
        self.quiet_chk = Gtk.CheckButton(label='Quiet popups')
        self.overlay_chk.set_active(self.app.cfg.get('focus_overlays', core.BASE['focus_overlays']))
        self.quiet_chk.set_active(self.app.cfg.get('quiet_popups', core.BASE['quiet_popups']))
        adv_card.pack_start(self.quiet_chk, False, False, 0)
        self.quiet_chk.set_tooltip_text('Silence routine confirmations. Keep schedules, timer endings and warnings.')
        self.hide_on_focus_chk = Gtk.CheckButton(label='Hide Focusdesk when focus starts')
        self.hide_on_focus_chk.set_active(self.app.cfg.get('hide_on_focus_start', core.BASE['hide_on_focus_start']))
        adv_card.pack_start(self.hide_on_focus_chk, False, False, 0)
        self.minimize_browsers_chk = Gtk.CheckButton(label='Minimize browsers during Closed work')
        self.minimize_browsers_chk.set_active(self.app.cfg.get('minimize_browsers_in_closed', core.BASE['minimize_browsers_in_closed']))
        behavior.add(self.minimize_browsers_chk)

        cls_row = Gtk.Box(spacing=10)
        cls_row.pack_start(Gtk.Label(label='Class reminder (min before)', xalign=0), False, False, 0)
        self.class_remind_spin = Gtk.SpinButton.new_with_range(0, 120, 5)
        self.class_remind_spin.set_value(self.app.cfg.get('class_reminder_minutes', 30))
        cls_row.pack_start(self.class_remind_spin, False, False, 0)
        self.class_pause_chk = Gtk.CheckButton(label='Pause auto-starts during classes')
        self.class_pause_chk.set_active(self.app.cfg.get('pause_auto_during_classes', True))
        cls_row.pack_start(self.class_pause_chk, False, False, 0)
        adv_card.pack_start(cls_row, False, False, 0)

        self.meal_shortcuts = Gtk.Expander(label='Quick settings for lunch and snacks')
        self.meal_shortcuts.set_no_show_all(True)
        quick = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.meal_shortcuts.add(quick)
        adv_card.add(self.meal_shortcuts)
        self.meal_controls = {}
        self._saved_meals = {}
        for name, defaults in core.BASE['meals'].items():
            line = Gtk.Box(spacing=8)
            enabled = Gtk.CheckButton(label=name)
            enabled.set_size_request(100, -1)
            start = TimePicker(defaults[0], name=f'{name} starts')
            end = TimePicker(defaults[1], name=f'{name} ends')
            enabled.connect('toggled', lambda chk, a=start, b=end: (
                a.set_sensitive(chk.get_active()), b.set_sensitive(chk.get_active())))
            line.add(enabled)
            line.add(start)
            line.add(Gtk.Label(label='to'))
            line.add(end)
            quick.add(line)
            self.meal_controls[name] = (enabled, start, end)
        quick.show_all()
        self._sync_meals()

        btn_row = Gtk.Box(spacing=8)
        btn_row.pack_start(make_button('Save preferences', self._save_behavior_settings, 'suggested-action'), False, False, 0)
        btn_row.pack_start(make_button('Preview popup', self._preview_popup, 'fd-plain'), False, False, 0)
        adv_card.add(section('Timer behavior and alerts', behavior))
        adv_card.pack_start(btn_row, False, False, 0)
        box.pack_start(adv_card, False, False, 0)
        box.pack_start(tools, False, False, 0)

        appearance_card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), 'fd-card')
        theme_row = Gtk.Box(spacing=10)
        theme_lbl = styled(Gtk.Label(label='Theme', xalign=0), 'fd-section')
        theme_row.pack_start(theme_lbl, False, False, 0)
        seg_box = styled(Gtk.Box(spacing=0), 'fd-segmented')
        seg_box.get_style_context().add_class('linked')
        self.theme_buttons = {}
        group = None
        for key, caption in (('system', 'System'), ('light', 'Light'), ('dark', 'Dark')):
            btn = Gtk.RadioButton.new_with_label_from_widget(group, caption)
            btn.set_mode(False)
            btn.get_accessible().set_name(f'Theme: {caption}')
            if group is None:
                group = btn
            self.theme_buttons[key] = btn
            seg_box.pack_start(btn, False, False, 0)
        theme_lbl.set_mnemonic_widget(self.theme_buttons[core.normalize_theme(self.app.cfg.get('theme'))])
        theme_row.pack_start(seg_box, False, False, 0)
        self.theme_status_label = styled(Gtk.Label(label='', xalign=0), 'fd-muted')
        self.theme_status_label.set_no_show_all(True)
        theme_row.pack_start(self.theme_status_label, False, False, 0)
        appearance_card.pack_start(theme_row, False, False, 0)
        self.theme_error_label = styled(Gtk.Label(label='', xalign=0, wrap=True), 'fd-error')
        self.theme_error_label.set_no_show_all(True)
        appearance_card.pack_start(self.theme_error_label, False, False, 0)
        self._sync_theme()
        for key, btn in self.theme_buttons.items():
            btn.connect('toggled', lambda b, choice=key: self._on_theme_toggled(choice, b))
        box.pack_start(appearance_card, False, False, 0)
        box.reorder_child(appearance_card, 0)

        return scroll

    def _preview_popup(self):
        if _current_popup is not None:
            self.feedback('Popup already visible', 'Dismiss it before previewing another one.')
            return
        overlay('Focus in two minutes', 'Save a plot comparing two baselines.',
                [('Dismiss preview', lambda: None)], detail='Preview  ·  No timer will start')

    def _build_insights_tab(self):
        scroll, box = self._scrolled_tab()

        self.insights_error = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), 'fd-error-card')
        self.insights_error.set_no_show_all(True)
        box.pack_start(self.insights_error, False, False, 0)

        top_bar = Gtk.Box(spacing=8)
        top_bar.pack_start(styled(Gtk.Label(label='Review', xalign=0), 'fd-title'), True, True, 0)
        self.period_btns = {}
        for days, label in ((1, 'Today'), (7, '7 Days'), (30, '30 Days')):
            btn = make_button(label, lambda d=days: self._set_insights_days(d), 'fd-pill')
            btn.get_accessible().set_name(f'Review period: {label}')
            self.period_btns[days] = btn
            top_bar.pack_start(btn, False, False, 0)
        box.pack_start(top_bar, False, False, 0)

        kpi_grid = Gtk.FlowBox()
        kpi_grid.set_selection_mode(Gtk.SelectionMode.NONE)
        kpi_grid.set_homogeneous(True)
        kpi_grid.set_min_children_per_line(2)
        kpi_grid.set_max_children_per_line(5)
        kpi_grid.set_column_spacing(8)
        kpi_grid.set_row_spacing(8)
        self.kpi_labels = {}
        for key, title in (
            ('results', 'Results done'),
            ('focus', 'Timer time'),
            ('sessions', 'Timers ended'),
            ('active', 'Active Screen'),
            ('paper', 'Paper / Idle'),
        ):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.get_style_context().add_class('fd-card')
            card.get_style_context().add_class('fd-compact')
            val = Gtk.Label(label='—', xalign=0, wrap=True)
            val.get_style_context().add_class('fd-kpi-value')
            lbl = Gtk.Label(label=title, xalign=0, wrap=True)
            lbl.get_style_context().add_class('fd-muted')
            card.pack_start(val, False, False, 0)
            card.pack_start(lbl, False, False, 0)
            self.kpi_labels[key] = val
            kpi_grid.add(card)
        box.pack_start(kpi_grid, False, False, 0)

        results_head = Gtk.Box(spacing=8)
        results_head.pack_start(styled(Gtk.Label(label='Work results', xalign=0), 'fd-section'), True, True, 0)
        results_head.pack_end(make_button('Open log', lambda: self.notebook.set_current_page(3), 'fd-mini'), False, False, 0)
        box.pack_start(results_head, False, False, 0)

        self.outcome_summary = Gtk.Label(xalign=0, wrap=True)
        self.outcome_summary.get_style_context().add_class('fd-note-box')
        box.pack_start(self.outcome_summary, False, False, 0)
        self.radar_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.radar_card.get_style_context().add_class('fd-card')
        box.pack_start(self.radar_card, False, False, 0)
        self._next_deadline = None
        self.study_expand = Gtk.Expander(label='Compare study days')
        self.study_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.study_box.get_style_context().add_class('fd-card')
        self.study_expand.add(self.study_box)
        box.pack_start(self.study_expand, False, False, 0)
        self.history_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        history = Gtk.Expander(label='Work log')
        history.add(self.history_box)
        box.pack_start(history, False, False, 0)

        box.pack_start(styled(Gtk.Label(label='Time & rhythm', xalign=0), 'fd-section'), False, False, 0)
        self.rhythm_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.rhythm_card.get_style_context().add_class('fd-card')
        box.pack_start(self.rhythm_card, False, False, 0)

        self.coaching_label = Gtk.Label(xalign=0, wrap=True)
        self.coaching_label.get_style_context().add_class('fd-note-box')
        box.pack_start(self.coaching_label, False, False, 0)

        box.pack_start(styled(Gtk.Label(label='Activity', xalign=0), 'fd-section'), False, False, 0)
        self.apps_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.apps_card.get_style_context().add_class('fd-card')
        breakdown = Gtk.Expander(label='Apps and websites')
        activity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        breakdown.add(activity)
        box.pack_start(breakdown, False, False, 0)
        activity.pack_start(self.apps_card, False, False, 0)

        self.sites_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.sites_card.get_style_context().add_class('fd-card')
        activity.pack_start(self.sites_card, False, False, 0)

        self.sessions_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.sessions_card.get_style_context().add_class('fd-card')
        sessions = Gtk.Expander(label='Session history')
        sessions.add(self.sessions_card)
        box.pack_start(sessions, False, False, 0)
        data_actions = Gtk.Box(spacing=8)
        export_btn = make_button('Export JSON', self._export_json)
        export_btn.get_accessible().set_name('Export work history JSON')
        data_actions.pack_start(export_btn, False, False, 0)
        box.pack_start(data_actions, False, False, 0)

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

        self.data_privacy_expander = Gtk.Expander(label='Data & privacy')
        self.data_privacy_expander.set_expanded(False)
        privacy_card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10), 'fd-card')
        export_row = Gtk.Box(spacing=8)
        export_text = Gtk.Label(
            label='Export saves a partial JSON snapshot (up to 10,000 sessions and 50,000 activity rows).',
            xalign=0,
            wrap=True,
        )
        export_row.pack_start(styled(export_text, 'fd-muted'), True, True, 0)
        self.setup_export_button = make_button('Export JSON', self._export_json)
        export_row.pack_end(self.setup_export_button, False, False, 0)
        privacy_card.pack_start(export_row, False, False, 0)

        privacy_card.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        reset_row = Gtk.Box(spacing=8)
        reset_text = Gtk.Label(
            label='Resetting permanently erases local work data and disconnects paired planners. '
                  'Settings, protection rules and your class timetable are kept.',
            xalign=0,
            wrap=True,
        )
        reset_row.pack_start(styled(reset_text, 'fd-muted'), True, True, 0)
        self.reset_data_button = make_button('Reset local work data…', self._confirm_erase, 'destructive-action')
        reset_row.pack_end(self.reset_data_button, False, False, 0)
        privacy_card.pack_start(reset_row, False, False, 0)

        self.data_privacy_expander.add(privacy_card)
        box.pack_start(self.data_privacy_expander, False, False, 0)
        return scroll

    # ------------------------------------------------------------------
    # Refresh & live tick updates
    # ------------------------------------------------------------------
    def _on_tab_switch(self, _notebook, _page, page_num):
        if self.notebook.get_current_page() == 0 and page_num != 0:
            focus = self.get_focus()
            if isinstance(focus, Gtk.Entry):
                self._saved_focus_entry = (focus, focus.get_text(), focus.get_position(), focus.get_selection_bounds())
            else:
                self._saved_focus_entry = None
        self.inline.hide()
        self._select_nav(page_num)
        if page_num == 9:
            now_dt = dt.datetime.now()
            display_minute = int(now_dt.timestamp() // 60)
            if now_dt.date() != self._day:
                self._dirty_pages.update((*NAV_TAB_ORDER, 9))
            elif display_minute != self._display_minute:
                self._display_minute = display_minute
                self._dirty_pages.update((0, 2, 3, 5, 6, 7, 8, 9))
            elif self.day_page.is_stale(now_dt):
                self._dirty_pages.add(9)
        owner = self.tasks_page if page_num == 8 else self if page_num == 0 else None
        boundary = getattr(owner, '_next_change_at', None)
        if boundary and dt.datetime.fromtimestamp(time.time()) >= boundary:
            self._dirty_pages.add(page_num)
        if page_num in self._dirty_pages:
            self._refresh_page(page_num)
        elif page_num == 0:
            self._refresh_hero_dynamic()

    def _after_tab_switch(self, _notebook, _page, page_num):
        saved = self._saved_focus_entry
        if page_num != 0 or not saved:
            return
        self._saved_focus_entry = None
        entry, text, pos, bounds = saved
        if (self.get_focus() is entry and entry.get_visible() and entry.get_sensitive()
                and entry.get_text() == text):
            if bounds:
                start, end = bounds
                entry.select_region(end, start) if pos == start else entry.select_region(start, end)
            else:
                entry.set_position(pos)

    def _refresh_page(self, page):
        if page == 0:
            self._refresh_hero_static()
            self._refresh_hero_dynamic()
            self._refresh_steps()
            self._refresh_parking()
            if not self.app.state:
                self._refresh_today_card()
        else:
            refresh = (self._refresh_rules, self._refresh_insights, self._refresh_timeline,
                       self._refresh_setup, self.goals_page.refresh, self.timetable_page.refresh,
                       self.courses_page.refresh, self.tasks_page.refresh, self.day_page.refresh)
            refresh[page - 1]()
        self._dirty_pages.discard(page)

    def _menu_open(self, widget):
        if isinstance(widget, Gtk.MenuButton):
            return widget.get_active()
        return isinstance(widget, Gtk.Container) and any(self._menu_open(c) for c in widget.get_children())

    def tick_update(self):
        page = self.notebook.get_current_page()
        now = time.time()
        now_dt = dt.datetime.fromtimestamp(now)
        if self._day != now_dt.date() and (Gtk.grab_get_current() or self._menu_open(self.notebook.get_nth_page(page))):
            self._refresh_hero_dynamic()
            return
        if self._day != now_dt.date():
            self._day = now_dt.date()
            self._next_change_at = None
            self.refresh_all()
            return
        owner = {0: self, 8: self.tasks_page, 9: self.day_page}.get(page)
        boundary = getattr(owner, '_next_change_at', None)
        changed = boundary is not None and now_dt >= boundary
        minute = int(now // 60) != self._display_minute
        if minute:
            self._display_minute = int(now // 60)
            self._dirty_pages.update((0, 2, 3, 5, 6, 7, 8, 9))
        refresh = (changed or minute or getattr(self, '_deferred_page', None) == page)
        if refresh and page in (0, 2, 3, 6, 8, 9):
            if self.app.state.get('phase') in ('focus', 'paused') and page == 0:
                self._next_change_at = None
            elif Gtk.grab_get_current() or self.plan_details.get_active() or self._menu_open(self.notebook.get_nth_page(page)):
                self._deferred_page = page
            else:
                self._deferred_page = None
                if page == 0 and not self.app.state:
                    self._refresh_today_card()
                else:
                    self._refresh_page(page)
        if page == 1:
            self._refresh_open_apps()
        if (page == 5 and now - self.goals_page.last_update >= 15 and self.app.state
                and not Gtk.grab_get_current() and not self._menu_open(self.goals_page)):
            self.goals_page.refresh()
        if page == 2 and self._next_deadline and self._next_deadline <= now and not refresh:
            self._refresh_study()
        if time.monotonic() >= self._clients_due:
            self._tick_clients = self.app.clients()
            if not self.app.state and self.selected_profile == 'closed':
                self._sync_mode_hint()
            self._clients_due = time.monotonic() + 4
        if page == 4:
            self._refresh_browser_status(self._tick_clients)
        self._refresh_header(self._tick_clients)
        if page == 0:
            self._refresh_hero_dynamic()

    def refresh_all(self, *, work_only=False):
        self._clients_due = 0
        if not work_only:
            self._unmarked_cache = None
        self._refresh_header()
        self._dirty_pages.update(TASK_PAGES if work_only else (*NAV_TAB_ORDER, 9))
        page = self.notebook.get_current_page()
        if page != 0 and self._last_mode != self.app.state.get('phase', 'ready'):
            # A whole timer can pass while another page is visible.
            self._last_mode = 'hidden'
        if page in self._dirty_pages:
            self._refresh_page(page)

    def _refresh_header(self, clients=None):
        phase = self.app.state.get('phase', 'ready')
        ctx = self.phase_badge.get_style_context()
        for cls in ('fd-badge-focus', 'fd-badge-break', 'fd-badge-warn'):
            ctx.remove_class(cls)
        if phase == 'focus':
            self.phase_badge.set_text('Focusing')
            ctx.add_class('fd-badge-focus')
        elif phase == 'paused':
            self.phase_badge.set_text('Paused')
            ctx.add_class('fd-badge-warn')
        elif phase == 'break':
            self.phase_badge.set_text('Break')
            ctx.add_class('fd-badge-break')
        else:
            self.phase_badge.set_text('Ready')

        self.brand.set_visible(phase not in ('focus', 'paused'))
        self.emergency_btn.set_visible(phase in ('focus', 'paused'))
        if clients is None:
            clients = self.app.clients()
        missing = []
        if not clients:
            missing.append('Browser offline')
        if not self.app.desktop or not self.app.desktop.ready or not self.app.desktop.can_minimize:
            missing.append('App control offline')
        if phase in ('focus', 'paused') and not self.app.guard_ok:
            missing.insert(0, 'Check blocking service')
        self.coverage.set_visible(bool(missing))
        if missing:
            self.coverage.set_label(missing[0] + ('  +' + str(len(missing) - 1) if len(missing) > 1 else '') + '  → Setup')
            self.coverage.set_tooltip_text(' · '.join(missing) + ' · Open Setup')

        paused = self.app.settings.get('paused', False)
        self.pause_btn.set_label('Resume tracking' if paused else 'Pause tracking')

    def _name_task(self):
        wid = self.app.state.get('work_id')
        dlg = Gtk.Dialog(title='Name task', transient_for=self, modal=True)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        entry = Gtk.Entry(margin=16, activates_default=True)
        dlg.set_default_response(Gtk.ResponseType.OK)
        dlg.get_content_area().add(entry)
        dlg.show_all()
        accepted = dlg.run() == Gtk.ResponseType.OK
        name = entry.get_text().strip()
        dlg.destroy()
        if accepted and name and wid and wid == self.app.state.get('work_id'):
            self.app.update_work(wid, task=name)

    def _break_handoff(self):
        if self.app.state.get('phase') != 'break':
            return
        row = self._break_booking
        if row:
            ok, _ = self.app.act_on_event(row['event'], row['start'].date(), 'requested',
                                          replace_break=True, minutes=row['remaining_minutes'])
            if not ok:
                self._refresh_hero_static()
        else:
            self.app.start_after_break(minutes=self.selected_minutes)

    def _refresh_hero_static(self):
        phase = self.app.state.get('phase', 'ready')
        self.focus_dashboard_box.set_visible(phase == 'ready')
        self.ready_box.set_visible(phase == 'ready')
        self._refresh_finish_row()
        in_session = phase in ('focus', 'paused')
        if in_session:
            self._dismissed_resume = None
        self.active_box.set_visible(in_session)
        self.focus_pause_btn.set_label('Resume focus' if phase == 'paused' else 'Pause focus')
        self.add_time_btn.set_visible(phase == 'focus')
        self.break_box.set_visible(phase == 'break')

        self.today_card.set_visible(phase == 'ready')
        self.focus_tools.set_visible(phase != 'break')
        self.steps_expand.set_visible(phase != 'break')
        self.park_expand.set_visible(phase == 'ready')
        # Keep capture visible while working and fold it into Saved otherwise.
        target = self.capture_row.get_parent()
        if in_session and target == self.saved_box:
            self.saved_box.remove(self.capture_row)
            box = self.active_box.get_parent()
            box.pack_start(self.capture_row, False, False, 0)
            box.reorder_child(self.capture_row, box.get_children().index(self.focus_tools))
        elif not in_session and target != self.saved_box:
            target.remove(self.capture_row)
            self.saved_box.pack_start(self.capture_row, False, False, 0)
            self.saved_box.reorder_child(self.capture_row, 0)
        if self._last_mode != phase and not (in_session and self._last_mode in ('focus', 'paused')):
            self.focus_scroll.get_vadjustment().set_value(0)
            self.steps_expand.set_expanded(False)
            self.park_expand.set_expanded(False)
        item = worklog.get(self.app.db, self.app.state.get('work_id'))
        if phase == 'ready':
            self.recovery_row.hide()
            if (self._last_mode != 'ready' and not self._keep_draft
                    and not (self._last_mode == 'hidden' and self._has_ready_draft())):
                self._select_work(None)
            elif self.selected_work:
                selected = worklog.get(self.app.db, self.selected_work)
                if not selected or selected['archived'] or selected['outcome'] == 'Done' or selected['waiting_on']:
                    self._select_work(None)
                else:
                    snap = self._selected_snapshot
                    base_title = snap[1] if snap else self._selected_title
                    base_action = snap[2] if snap else self._original_action
                    base_goal = snap[3] if snap else self._original_goal_id
                    if (selected['task'], selected['action'], selected.get('goal_id')) != (base_title, base_action, base_goal):
                        # Merge edits from elsewhere one untouched field at a time.
                        # Preserve user edits and flag a conflict when both changed.
                        cur_title = self.goal_entry.get_text()
                        cur_action = self.first_entry.get_text()
                        cur_goal = goal_ui.goal_id(self.goal_choice)
                        title_dirty = cur_title != base_title
                        action_dirty = cur_action != base_action
                        goal_dirty = cur_goal != base_goal
                        conflict = (
                            (selected['task'] != base_title and title_dirty)
                            or (selected['action'] != base_action and action_dirty)
                            or (selected.get('goal_id') != base_goal and goal_dirty)
                        )
                        self._filling_form = True
                        try:
                            if selected['task'] != base_title and not title_dirty:
                                self.goal_entry.set_text(selected['task'])
                                self._selected_title = selected['task']
                                base_title = selected['task']
                            if selected['action'] != base_action and not action_dirty:
                                self.first_entry.set_text(selected['action'])
                                self._original_action = selected['action']
                                base_action = selected['action']
                            if selected.get('goal_id') != base_goal and not goal_dirty:
                                goal_ui.choices(self.goal_choice, self.app.db, selected.get('goal_id'))
                                self._original_goal_id = selected.get('goal_id')
                                base_goal = selected.get('goal_id')
                            self._original_form = (base_title, base_action)
                            if not conflict:
                                self._selected_snapshot = (selected['id'], selected['task'], selected['action'],
                                                           selected.get('goal_id'), selected['profile'])
                                self._task_conflict = False
                            else:
                                self._task_conflict = True
                        finally:
                            self._filling_form = False
                        self._queue_draft()
                if self.selected_work:
                    self._show_checkpoint(self.ready_checkpoint, selected)
            self._keep_draft = False
            self._sync_ready_pills()
        elif in_session:
            goal = goals.get(self.app.db, item['goal_id']) if item and item['goal_id'] else None
            task = self.app.state.get('task', '')
            cue = self.app.cue()
            context = [goal['name']] if goal else []
            if task != cue and task not in context:
                context.append(task)
            self.name_task_btn.set_visible(bool(item and task == 'Focus session'))
            self.active_task_label.set_text('   ·   '.join(context))
            self.active_task_label.set_tooltip_text(' · '.join(context) or None)
            self.active_carry_label.set_text(cue)
            self.active_carry_label.set_tooltip_text(cue or None)
            self.checkpoint_btn.set_visible(bool(item and not item['archived']))
            self._show_checkpoint(self.active_checkpoint, item)
            self.active_task_label.set_visible(bool(context) and context != [cue])
            self.advance_btn.set_visible(bool(self.app.state.get('carry_note') or list_subtasks(
                self.app.db, self.app.state['task'], True, self.app.state.get('work_id'))))
            self.open_btn.set_visible(bool(item and item['resource']))
            self.waiting_btn.set_visible(bool(item and not item['archived']))
            self.started_btn.set_visible(phase == 'focus' and bool(item and not item['first_work']))
            prof = self.app.state.get('profile')
            if phase == 'paused':
                blocking = 'Blocking off' if self.app.guard_ok else 'Check system blocking in Setup'
                self.active_rules_label.set_text(f'Timer frozen · {blocking}')
            elif prof == 'closed':
                self.active_rules_label.set_text(
                    f"Allowlist active · {len(self.app.cfg['allowed_sites'])} sites · {len(self.app.cfg['allowed_apps'])} apps"
                )
            else:
                sys_cnt = len(self.app.state.get('domains', []))
                usr_cnt = len(self.app.cfg.get('blocked_sites', []))
                app_cnt = len(self.app.cfg.get('blocked_apps', []))
                self.active_rules_label.set_text(
                    f'Research   ·   {sys_cnt + usr_cnt + app_cnt} rules'
                )
            if (self._active_work_id != self.app.state.get('work_id')
                    or self._active_start != self.app.state['start'] or self._last_mode == 'break'):
                self._active_work_id = self.app.state.get('work_id')
                self._active_start = self.app.state['start']
                self._waiting_retry = None
                self.active_note_entry.set_text('')
                self.note_row.hide()
                self.active_checkpoint_feedback.set_text('')
                self.active_checkpoint_feedback.hide()
                self._stop_cooldown_until = 0.0
            self.stop_cooldown_box.set_visible(self._stop_cooldown_until > 0)
            self.stop_btn.set_visible(self._stop_cooldown_until == 0)
        elif phase == 'break':
            task = self.app.state.get('task', self.app.cfg['task'])
            self.break_task_heading.set_text(task)
            done = bool(item and item['outcome'] == 'Done')
            can_continue = bool(item and not done and not item['waiting_on'])
            self.break_extend_btn.set_visible(can_continue and not self.app.state.get('extended', False))
            now = dt.datetime.now()
            window, notice = planning.manual_window(self.app.db, now, self.app.cfg)
            minutes = academics.fit_focus_minutes(window, self.selected_minutes)
            can_continue = bool(can_continue and self.app._continuable(item['id'], now.timestamp()))
            self.continue_btn.set_visible(bool(minutes and can_continue))
            self.continue_btn.set_label(f'Continue · {minutes} min')
            view = agenda.day_view(self.app.db, now.date(), self.app.cfg, now)
            snap = agenda.snapshot_from_view(view, now, cfg=self.app.cfg)
            self._next_change_at = snap['next_change_at']
            bookings = snap['current_bookings']
            self._break_booking = None
            if len(bookings) == 1:
                row = bookings[0]
                if row['remaining_minutes'] and not row['needs_review'] and not row['continued']:
                    self._break_booking = row
                    self.continue_btn.set_label(f"Start booking · {row['remaining_minutes']} min")
                    self.continue_btn.set_visible(True)
            # Suppress repeated next-up suggestions during rest; offer a quiet picker instead.
            self._break_candidate = None
            show_next = False
            next_minutes, next_reason = 0, ''
            self.break_next_btn.set_visible(True)
            self.break_next_btn.set_sensitive(True)
            self.break_next_btn.set_label('Choose another')
            end_style = self.end_break_btn.get_style_context()
            if self.continue_btn.get_visible():
                end_style.remove_class('suggested-action')
            else:
                end_style.add_class('suggested-action')
            self.plan_next_btn.set_visible(bool(item and not done and not item['waiting_on']))
            self._refresh_break_topics(item)
            start = self.app.state['start']
            outcome, result = self.app.db.execute(
                'SELECT outcome, result FROM sessions WHERE start=?', (start,)
            ).fetchone() or ('', '')
            if self._break_start != start or self._last_mode in ('focus', 'paused'):
                self._break_start = start
                self._saved_note = self.app.state.get('carry_note', '')
                self._saved_result = result or ''
                self.break_note.set_text(self._saved_note)
                self.break_result.set_text(self._saved_result)
            self.break_waiting_btn.set_visible(bool(item and not done))
            self.break_waiting_btn.set_label('Unblock' if item and item['waiting_on'] else 'Waiting on…')
            waiting = item and item.get('waiting_on')
            message = f'Saved · {outcome}' if outcome else 'Choose a result or skip'
            if notice:
                message += f'   ·   {notice}'
            if not minutes:
                boundary = (f"{window['label']} until {window['ends_at']}" if window.get('ends_at')
                            else f"{window['next_label']} at {window['next_time']}")
                message = f'{message}   ·   {boundary}'
            if minutes and minutes < self.selected_minutes and can_continue:
                _, reason = worklog.suggestion_fit({}, window, self.selected_minutes, now)
                message += f' · {reason}'
            elif show_next and next_reason and minutes:
                message += f' · {next_reason}'
            self.break_feedback.set_text(f'Waiting on · {waiting}' if waiting else message)
            for name, button in self.outcome_buttons.items():
                style = button.get_style_context()
                if name == outcome:
                    style.add_class('fd-pill-active')
                else:
                    style.remove_class('fd-pill-active')
        self._last_mode = phase

    def _refresh_hero_dynamic(self):
        phase = self.app.state.get('phase', 'ready')
        if phase in ('focus', 'paused'):
            end = self.app.state['end']
            start = self.app.state.get('clock_start', self.app.state['start'])
            rem = self.app.remaining_seconds()
            total = max(1, end - start)
            self.active_timer.set_text(f'{rem // 60:02d}:{rem % 60:02d}')
            self.active_progress.set_fraction(min(1.0, max(0.0, 1.0 - rem / total)))
            end_str = dt.datetime.fromtimestamp(end).strftime('%H:%M') if end else '—'
            self.active_end_label.set_text('PAUSED' if phase == 'paused' else f'FOCUS   ·   UNTIL {end_str}')
            if self._stop_cooldown_until > 0:
                wait = max(0, int(self._stop_cooldown_until - time.time() + 0.99))
                if wait > 0:
                    self.stop_cooldown_label.set_text(f'End early in {wait}s')
                    self.stop_confirm_btn.set_sensitive(False)
                else:
                    self.stop_cooldown_label.set_text('End the session now?')
                    self.stop_confirm_btn.set_sensitive(True)
        elif phase == 'break':
            total = max(1, self.app.state.get('break_total', self.app.cfg['break_minutes'] * 60))
            rem = self.app.remaining_seconds()
            self.break_timer.set_text(f'{rem // 60:02d}:{rem % 60:02d}')
            self.break_progress.set_fraction(min(1.0, max(0.0, 1.0 - rem / total)))
            kind = 'Long break' if self.app.state.get('long_break') else 'Break'
            end = dt.datetime.fromtimestamp(self.app.state['end'])
            self.break_kind_label.set_text(f'{kind} until {end:%H:%M}')

    def _offer_draft(self):
        with self.app.db:
            self.app.db.execute('DELETE FROM focus_draft WHERE saved < ?', (int(time.time()) - 7 * 86400,))
        if not hasattr(self, 'draft_choice'):
            self.draft_choice = Gtk.ComboBoxText()
            self.draft_choice.get_accessible().set_name('Unfinished drafts')
            cell = self.draft_choice.get_cells()[0]
            cell.set_property('ellipsize', Pango.EllipsizeMode.END)
            cell.set_property('max-width-chars', 40)
            self.draft_row.pack_start(self.draft_choice, True, True, 0)
            self.draft_row.add(make_button('Restore', self._restore_draft, 'fd-mini'))
            self.draft_row.add(make_button('Discard', self._discard_choice, 'fd-mini'))
            for child in self.draft_row.get_children():
                child.show_all()
        rows = worklog.rows(self.app.db, 'SELECT * FROM focus_draft WHERE id IS NOT ? ORDER BY saved DESC,id DESC',
                            (self._draft_id,))
        self.draft_choice.remove_all()
        for draft in rows:
            caption = ' · '.join(filter(None, (draft['title'], draft['action'])))
            self.draft_choice.append(str(draft['id']), f"Draft {draft['id']} · {caption}")
        self.draft_choice.set_active(0)
        self.draft_row.set_visible(bool(rows))

    def _discard_choice(self):
        with self.app.db:
            self.app.db.execute('DELETE FROM focus_draft WHERE id=?', (self.draft_choice.get_active_id(),))
        self._offer_draft()

    def _restore_draft(self):
        rows = worklog.rows(self.app.db, 'SELECT * FROM focus_draft WHERE id=?', (self.draft_choice.get_active_id(),))
        if not rows:
            self._offer_draft()
            return
        draft = rows[0]
        item = worklog.get(self.app.db, draft['work_id']) if draft['work_id'] else None
        if draft['work_id'] and (not item or item['archived'] or item['waiting_on'] or item['outcome'] == 'Done'
                                 or item['task'] != draft['original_title'] or item['action'] != draft['original_action']):
            self.feedback('Original task changed', 'Draft restored separately to keep the latest task intact.')
            item = None
        self._select_work(item, draft_id=draft['id'])
        self._filling_form = True
        self.goal_entry.set_text(draft['title'])
        self.first_entry.set_text(draft['action'])
        self._set_duration(draft['minutes'])
        self._set_profile(draft['profile'])
        goal_ui.choices(self.goal_choice, self.app.db, draft['goal_id'])
        self._filling_form = False
        self._form_touched = True
        self._queue_draft()
        self.goal_entry.grab_focus()

    def _queue_draft(self, *_):
        if self._filling_form or self._applying_fit or self.app.state or not hasattr(self, '_original_form'):
            return
        self._has_active_user_draft()
        title, action = self.goal_entry.get_text(), self.first_entry.get_text()
        gid = goal_ui.goal_id(self.goal_choice)
        self.new_result.set_visible(bool(self.selected_work or title or action or gid))
        if not (title.strip() or action.strip()) or ((title, action) == self._original_form and gid == self._original_goal_id):
            self._discard_draft()
            return
        self._draft_pending = (int(time.time()), self.selected_work, title, action, self._ordinary_minutes(),
                               self.selected_profile, gid,
                               self._selected_title, self._original_action)
        if self._draft_timeout is not None:
            GLib.source_remove(self._draft_timeout)
        self._draft_timeout = GLib.timeout_add(300, self._save_draft)

    def _save_draft(self):
        self._draft_timeout = None
        if self._draft_pending:
            with self.app.db:
                self._draft_id = self.app.db.execute(
                    'INSERT OR REPLACE INTO focus_draft VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (self._draft_id, *self._draft_pending)).lastrowid
            self._draft_pending = None
        return False

    def _flush_draft(self):
        if self._draft_timeout is not None:
            GLib.source_remove(self._draft_timeout)
            self._save_draft()

    def _discard_draft(self):
        self._draft_pending = None
        self._flush_draft()
        if self._draft_id is not None:
            with self.app.db:
                self.app.db.execute('DELETE FROM focus_draft WHERE id=?', (self._draft_id,))
            self._draft_id = None

    def _new_result(self):
        self._select_work_keeping_duration(None)
        self.goal_entry.grab_focus()

    def _goal_changed(self, *_):
        key = self.selected_work, self._current_task_name()
        if self.steps_expand.get_expanded() and key != getattr(self, '_steps_key', None):
            self._refresh_steps()
        self._sync_ready_pills()

    def _ordinary_minutes(self):
        return self._temporary_fit if self._temporary_fit is not None else self.selected_minutes

    def _apply_temporary_fit(self, mins):
        if self._temporary_fit is None:
            self._temporary_fit = self.selected_minutes
        if mins != self.selected_minutes:
            self.selected_minutes = mins
            self._dirty_pages.update((7, 8))
        self._applying_fit = True
        try:
            self.minutes_spin.set_value(mins)
        finally:
            self._applying_fit = False
        self._sync_ready_pills()

    def _apply_one_shot_10(self):
        if self.app.cfg['minutes'] == 10:
            self._set_duration(10)
            return
        self._form_touched = True
        self._apply_temporary_fit(10)

    def _save_default_duration(self):
        val = self.minutes_spin.get_value_as_int()
        self._temporary_fit = None
        self.selected_minutes = val
        self.app.update_config(lambda d: d.update(minutes=val))
        self._sync_ready_pills()
        self.feedback('Default duration saved', f'New timers will start at {val} min.')

    def _review_selected_conflict(self):
        if not self.selected_work:
            return
        item = worklog.get(self.app.db, self.selected_work)
        if item and hasattr(self, 'tasks_page'):
            self.tasks_page._task_dialog(item)
        elif item:
            self._work_dialog(item)

    def _move_active_booking_from_form(self):
        dash = getattr(self, '_focus_dashboard', None) or {}
        feat = dash.get('featured')
        if feat and feat.get('kind') == 'due_booking' and hasattr(self, 'day_page'):
            self.day_page.move(feat['event'], day=feat['day'])

    def _has_ready_draft(self):
        if not hasattr(self, '_original_form'):
            return False
        if self._has_active_user_draft():
            return True
        if self.selected_work:
            selected = worklog.get(self.app.db, self.selected_work)
            if selected and not selected['archived'] and selected['outcome'] != 'Done' and not selected['waiting_on']:
                return True
        return False

    def preserve_ready_form(self, submitted):
        if submitted:
            self._discard_draft()
        else:
            self._flush_draft()
        if self._temporary_fit is not None:
            ordinary = self._temporary_fit
            self._temporary_fit = None
            self.selected_minutes = ordinary
            self._applying_fit = True
            try:
                self.minutes_spin.set_value(ordinary)
            finally:
                self._applying_fit = False
            self._dirty_pages.update((7, 8))
            self._sync_ready_pills()
        if self._last_mode == 'ready':
            self._keep_draft = not submitted and bool(
                self._has_active_user_draft()
                or self.selected_minutes != self.app.cfg['minutes'])

    def _refresh_finish_row(self):
        recent = self.app.recent_finish
        self.finish_row.hide()
        clear_children(self.finish_row)
        if not recent or self.app.state:
            return
        start = recent['start']
        def dismiss():
            self.app.recent_finish = None
            self.finish_row.hide()

        def record(outcome):
            if self.app.recent_finish is recent and not self.app.state:
                dismiss()
                self.record_outcome(start, outcome)

        caption = Gtk.Label(label=f"{format_duration(recent['elapsed'])} · {recent['task']}",
                            xalign=0, ellipsize=Pango.EllipsizeMode.END)
        caption.set_tooltip_text(recent['task'])
        self.finish_row.pack_start(caption, True, True, 0)
        for outcome in worklog.OUTCOMES[:3]:
            self.finish_row.add(make_button(outcome, lambda value=outcome: record(value), 'fd-mini'))
        self.finish_row.add(make_button('Take a break', self.app.take_recent_break, 'fd-mini'))
        close = make_button('×', dismiss, 'fd-mini')
        close.get_accessible().set_name('Dismiss finished session')
        self.finish_row.add(close)
        self.finish_row.show_all()

    @staticmethod
    def _checkpoint_label():
        label = styled(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=46), 'fd-muted')
        label.set_no_show_all(True)
        return label

    @staticmethod
    def _show_checkpoint(label, item):
        result = (item or {}).get('result', '').strip()
        label.set_text('Checkpoint · ' + ' '.join(result.split()) if result else '')
        label.set_tooltip_text(result or None)
        label.set_visible(bool(result))

    def _save_checkpoint(self):
        state = self.app.state
        if state.get('phase') not in ('focus', 'paused'):
            return
        item = worklog.get(self.app.db, state.get('work_id'))
        if item and not item['archived']:
            self._edit_session_dialog(dict(start=state['start'], task=item['task'], result=item['result'],
                                           note=item['action']), checkpoint=item)

    def _select_work(self, item, draft_id=None):
        self._flush_draft()
        self._draft_id = draft_id
        self._offer_draft()
        self._filling_form = True
        self._temporary_fit = None
        prev_mode = (self.selected_minutes, self.selected_profile)
        self.selected_minutes = self.app.cfg['minutes']
        self.selected_profile = item['profile'] if item else self.app.cfg['profile']
        if (self.selected_minutes, self.selected_profile) != prev_mode:
            self._dirty_pages.update((7, 8))
        self.minutes_spin.set_value(self.selected_minutes)
        self.break_spin.set_value(self.app.cfg['break_minutes'])
        self.selected_work = item['id'] if item else None
        self._explicit_selection = item is not None
        self._form_touched = False
        self._task_conflict = False
        self._show_checkpoint(self.ready_checkpoint, item)
        self._selected_title = item['task'] if item else ''
        self.goal_entry.set_text(self._selected_title)
        gid = item['goal_id'] if item else None
        goal_ui.choices(self.goal_choice, self.app.db, gid)
        self._original_goal_id = gid
        self._original_action = item['action'] if item else ''
        self.first_entry.set_text(self._original_action)
        self._original_form = (self._selected_title, self._original_action)
        self._selected_snapshot = (item['id'], item['task'], item['action'], gid, item['profile']) if item else None
        self._filling_form = False
        self._refresh_steps()
        self._sync_ready_pills()

    def _select_work_keeping_duration(self, item):
        minutes = self._ordinary_minutes()
        temp_fit = self._temporary_fit
        self._select_work(item)
        if temp_fit is not None and minutes == 10:
            self._apply_temporary_fit(minutes)
        else:
            self._set_duration(minutes)
        self._form_touched = False

    def _sync_suggestion_buttons(self):
        if not getattr(self, '_suggestion_buttons', None):
            return
        now = dt.datetime.now()
        for button, item in zip(self._suggestion_buttons, self._suggestion_candidates):
            minutes, reason = worklog.suggestion_fit(item, self._suggestion_window, self.selected_minutes, now)
            profile = item.get('profile', 'research')
            mode = 'Closed work' if profile == 'closed' else 'Research'
            step = (item.get('action') or '').strip()
            step_part = f'Next · {step}' if step and f'Next · {step}' not in (item.get('subtitle') or '') else ''
            meta = ' · '.join(filter(None, [step_part, mode, reason]))
            button.set_tooltip_text(meta or 'Start this task')
            if hasattr(button, '_fit_reason'):
                button._fit_reason.set_text(meta)
                button._fit_reason.set_visible(bool(meta))
            action = 'Start anyway' if getattr(self, '_break_notice', '') else 'Start'
            button.set_label(f'{action} · {minutes} min' if minutes else 'Later')
            button.set_sensitive(bool(minutes))
            button.set_visible(bool(minutes))

    def _sync_booking_conflict_row(self):
        if not hasattr(self, 'booking_conflict_row'):
            return
        dash = getattr(self, '_focus_dashboard', None) or {}
        feat = dash.get('featured')
        show = bool(
            not self.app.state
            and feat
            and feat.get('kind') == 'due_booking'
            and self._has_active_user_draft()
            and (not self.selected_work or self.selected_work != feat.get('work_id'))
        )
        if show:
            end_dt = feat['event'].get('until', feat['event']['end'])
            end_text = '24:00' if end_dt.date() > dash.get('day', dt.date.today()) and end_dt.time() == dt.time(0, 0) else f'{end_dt:%H:%M}'
            rows = dash['current_bookings']
            multiple = len(rows) > 1
            caption = (f'{len(rows)} overlapping bookings' if multiple else
                       f"Reserved for {feat['title']} until {end_text}")
            self.booking_conflict_label.set_text(caption)
            self.booking_conflict_label.set_ellipsize(Pango.EllipsizeMode.END)
            self.booking_conflict_label.set_tooltip_text(caption)
            self.booking_conflict_row.set_visible(True)
            for child in self.booking_conflict_row.get_children():
                child.show_all()
            self.booking_move_btn.set_visible(not multiple and rows[0]['movable'])
        else:
            self.booking_conflict_row.hide()

    def _cache_goal_name(self, combo):
        gid = goal_ui.goal_id(combo)
        goal = goals.get(self.app.db, gid) if gid else None
        self._goal_name = goal['name'] if goal else ''
        if not self._filling_form:
            self._sync_ready_pills()

    def _sync_ready_pills(self):
        self._sync_suggestion_buttons()
        self._sync_booking_conflict_row()
        # Keep the featured timer's label, fit explanation and callback in sync.
        dash = getattr(self, '_focus_dashboard', None)
        if (dash and not self.app.state and not self._filling_form
                and self._featured_minutes != self.selected_minutes):
            self._render_focus_dashboard(dash, self._suggestion_window, self._break_notice)
        if dash and not self.app.state:
            feat = dash.get('featured')
            booking_primary = bool(feat and feat['kind'] == 'due_booking' and not self._has_active_user_draft())
            s_ctx = self.start_btn.get_style_context()
            if booking_primary:
                s_ctx.remove_class('suggested-action')
                s_ctx.add_class('fd-options')
            else:
                s_ctx.remove_class('fd-options')
                s_ctx.add_class('suggested-action')
            if feat and feat['kind'] == 'due_booking' and len(dash['current_bookings']) == 1:
                pbtn = self._focus_controls.get(('primary_start', feat['key']))
                if pbtn:
                    p_ctx = pbtn.get_style_context()
                    if booking_primary:
                        p_ctx.remove_class('fd-options')
                        p_ctx.add_class('suggested-action')
                    else:
                        p_ctx.remove_class('suggested-action')
                        p_ctx.add_class('fd-options')
        title_txt = self.goal_entry.get_text().strip()
        action_txt = self.first_entry.get_text().strip()
        gid = goal_ui.goal_id(self.goal_choice)
        self.new_result.set_visible(bool(self.selected_work or title_txt or action_txt or gid))
        changed = bool(self.selected_work and title_txt != self._selected_title)
        self.task_conflict_row.set_visible(bool(self._task_conflict and self.selected_work))
        self.task_review.show()
        self.task_conflict_label.show()
        if self._task_conflict and self.selected_work:
            self.ready_heading.set_text('Task changed · Review')
            self.ready_heading.set_visible(True)
        elif changed:
            self.ready_heading.set_text('Rename this task')
            self.ready_heading.set_visible(True)
        elif self.selected_work:
            self.ready_heading.set_text('Bound task')
            self.ready_heading.set_visible(True)
        elif gid and not title_txt:
            gname = self._goal_name or 'goal'
            self.ready_heading.set_text(f'Goal · {gname}')
            self.ready_heading.set_visible(True)
        else:
            self.ready_heading.set_visible(False)
        if changed:
            verb = 'Rename & start'
        elif self.selected_work:
            verb = 'Continue'
        elif gid and not title_txt:
            name = self._goal_name
            verb = 'Start ' + (name[:12] + '…' if len(name) > 13 else name)
        elif not title_txt:
            verb = 'Start untitled'
        else:
            verb = 'Start'
        self.start_btn.set_label(f'{verb} · {self.selected_minutes} min')
        if self._temporary_fit is not None:
            self.start_btn.set_tooltip_text(
                f'Temporary {self.selected_minutes} min timer · usual timer stays {self._temporary_fit} min')
        else:
            self.start_btn.set_tooltip_text('Start the visible timer · Enter / Ctrl+Enter')
        mode = 'Research' if self.selected_profile == 'research' else 'Closed work'
        rest = self.break_spin.get_value_as_int()
        full = f'Start {self._goal_name}' if gid and not title_txt else verb
        self.start_btn.get_accessible().set_name(f'{full} · {self.selected_minutes} min')
        if gid and not title_txt:
            self.start_btn.set_tooltip_text(full)
        overrides = []
        if rest != self._initial_break:
            overrides.append(f'{rest}m break')
        if gid:
            overrides.append(self._goal_name[:10] + ('…' if len(self._goal_name) > 10 else ''))
        self.plan_details.set_label(' · '.join(['Options'] + overrides) + ' ▾')
        self.plan_details.get_accessible().set_name(
            f'Options, {self.selected_minutes} minutes, {mode}, {rest} minute break')
        for mins, btn in self.preset_btns.items():
            ctx = btn.get_style_context()
            if mins == self.selected_minutes:
                ctx.add_class('fd-pill-active')
            else:
                ctx.remove_class('fd-pill-active')
        self._syncing_mode = True
        for key, button in self.prof_btns.items():
            button.set_active(key == self.selected_profile)
        self._syncing_mode = False
        for key, label in (('research', 'Research'), ('closed', 'Closed work')):
            self.prof_btns[key].set_label(('✓ ' if key == self.selected_profile else '') + label)
        if getattr(self, '_hint_profile', None) != self.selected_profile:
            self._sync_mode_hint()
        min_browsers = self.app.cfg.get('minimize_browsers_in_closed', core.BASE['minimize_browsers_in_closed'])
        if self.min_browsers_toggle.get_active() != min_browsers:
            self.min_browsers_toggle.set_active(min_browsers)
        self.min_browsers_toggle.set_visible(self.selected_profile == 'closed')

    def _set_duration(self, mins):
        self._temporary_fit = None
        if not self._filling_form and not self._applying_fit:
            self._form_touched = True
        if mins != self.selected_minutes:
            self.selected_minutes = mins
            self._dirty_pages.update((7, 8))  # Task start buttons display the chosen duration.
        self.minutes_spin.set_value(mins)
        self._sync_ready_pills()

    def _on_minutes_spin(self, spin):
        if self._applying_fit:
            return
        self._temporary_fit = None
        if not self._filling_form:
            self._form_touched = True
        val = spin.get_value_as_int()
        if val != self.selected_minutes:
            self.selected_minutes = val
            self._dirty_pages.update((7, 8))  # Task start buttons display the chosen duration.
        self._sync_ready_pills()

    def _on_break_spin(self, spin):
        self._sync_ready_pills()
        val = spin.get_value_as_int()
        if val != self.app.cfg['break_minutes']:
            self.app.update_config(lambda d: d.update(break_minutes=val))

    def _mode_changed(self, button, profile):
        if not self._syncing_mode:
            self._set_profile(profile, remember=True)

    def _sync_mode_hint(self):
        self._hint_profile = self.selected_profile
        closed = self.selected_profile == 'closed'
        needs_setup = closed and not self.app._closed_ready()
        self.mode_setup.set_visible(needs_setup)
        self.mode_hint.set_visible(needs_setup)
        if needs_setup:
            hint = 'Connect your browser and desktop first.'
        elif closed:
            hint = 'Only approved sites and apps.'
        else:
            hint = 'Block only listed distractions.'
        self.mode_hint.set_text(hint)

    def _set_profile(self, profile, *, remember=False):
        if profile != self.selected_profile:
            self.selected_profile = profile
            self._dirty_pages.update((7, 8))
        if remember:
            self._queue_draft()
        if remember and profile != self.app.cfg['profile']:
            self.app.update_config(lambda cfg: cfg.update(profile=profile))
        self._sync_ready_pills()

    def _on_focus_min_browsers_toggled(self, chk):
        val = chk.get_active()
        if val != self.app.cfg.get('minimize_browsers_in_closed', core.BASE['minimize_browsers_in_closed']):
            self.app.update_config(lambda d: d.update(minimize_browsers_in_closed=val))

    def _request_stop(self):
        cooldown = self.app.cfg.get('stop_cooldown_seconds', core.BASE['stop_cooldown_seconds'])
        if cooldown <= 0:
            self.app.stop()
            return
        self._stop_cooldown_until = time.time() + cooldown
        self.stop_btn.set_visible(False)
        self.stop_cooldown_box.set_visible(True)
        self.stop_keep_btn.grab_focus()
        self._refresh_hero_dynamic()

    def _cancel_stop(self):
        self._stop_cooldown_until = 0.0
        self.stop_cooldown_box.set_visible(False)
        self.stop_btn.set_visible(True)

    def _confirm_stop(self):
        self._stop_cooldown_until = 0.0
        self.app.stop()

    def _current_task_name(self):
        if self.app.state.get('phase') in ('focus', 'paused', 'break'):
            return self.app.state.get('task', self.app.cfg['task'])
        return self.goal_entry.get_text().strip()

    def _work_id(self):
        if self.app.state.get('phase'):
            return self.app.state.get('work_id')
        return self.selected_work

    def _refresh_steps(self):
        task = self._current_task_name()
        self._steps_key = self.selected_work, task
        items = list_subtasks(self.app.db, task=task, work_id=self._work_id())
        done_cnt = sum(1 for x in items if x['done'])
        self.steps_heading.set_text(task)
        self.steps_heading.set_visible(bool(task))
        self.steps_heading.set_tooltip_text(task)
        self.steps_expand.set_label(f'Steps  ·  {done_cnt} of {len(items)}' if items else 'Add steps')
        self.steps_clear_btn.set_visible(done_cnt > 0)
        clear_children(self.steps_list_box)
        if not items:
            hint = Gtk.Label(label='The first unfinished step appears on your focus screen.', xalign=0, wrap=True)
            hint.get_style_context().add_class('fd-muted')
            self.steps_list_box.pack_start(hint, False, False, 0)
        else:
            for item in items:
                row = Gtk.Box(spacing=6)
                row.get_style_context().add_class('fd-row')
                chk = Gtk.CheckButton()
                chk.add(Gtk.Label(label=item['title'], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, max_width_chars=46))
                chk.set_active(item['done'])
                chk.connect('toggled', lambda _w, sid=item['id']: self.app.toggle_step(sid))
                row.pack_start(chk, True, True, 0)
                row.pack_end(
                    make_button('×', lambda sid=item['id']: self.reversible('Step removed', ('subtasks',), lambda: self.app.delete_step(sid)), 'fd-mini'),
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
        self.app.add_step(self._current_task_name(), title, self._work_id())
        self.step_entry.set_text('')

    def _clear_done_steps(self):
        self.reversible('Completed steps removed', ('subtasks',),
                        lambda: self.app.clear_done_steps(self._current_task_name(), self._work_id()))

    def _refresh_parking(self):
        items = list_park_items(self.app.db, include_done=False, limit=12)
        self.park_expand.set_label(f'Saved for later  ·  {len(items)}' if items else 'Save a thought')
        clear_children(self.park_list_box)
        if not items:
            hint = Gtk.Label(label='Ideas saved here stay out of the way while you work.', xalign=0, wrap=True)
            hint.get_style_context().add_class('fd-muted')
            self.park_list_box.pack_start(hint, False, False, 0)
        else:
            for item in items:
                row = Gtk.Box(spacing=6)
                row.get_style_context().add_class('fd-row')
                src = f"[{item['source']}] " if item['source'] != 'desktop' else ''
                lbl = Gtk.Label(label=src + item['text'], xalign=0, wrap=True)
                row.pack_start(lbl, True, True, 0)
                row.pack_end(make_button('Make task', lambda it=item: self.tasks_page._task_dialog(
                    parked=it), 'fd-mini'), False, False, 0)
                if self.app.state.get('phase', 'ready') == 'ready':
                    row.pack_end(
                        make_button('Use now', lambda it=item: self._use_park_as_goal(it), 'fd-mini'),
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
                    make_button('×', lambda iid=item['id']: self.reversible('Thought removed', ('parking_lot',), lambda: self.app.delete_park(iid)), 'fd-mini'),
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
        if self.app.park_thought(text, source='desktop'):
            self.park_entry.set_text('')
            self.park_entry.set_placeholder_text('Saved for later')

    def _use_park_as_goal(self, item):
        if self.app.state.get('phase'):
            return
        self._new_result()
        self.goal_entry.set_text(item['text'])
        self.first_entry.set_text('')
        self.goal_choice.set_active_id('0')
        self.focus_scroll.get_vadjustment().set_value(0)
        self.first_entry.grab_focus()
        self.app.toggle_park(item['id'])

    def _submit_ready_form(self, minutes=None, *, override_booking=False):
        if self.app.state or self.app.starting or any(self._preedit.values()):
            return
        if self.selected_profile == 'closed' and not self.app._closed_ready():
            self._sync_mode_hint()
            self.feedback('Closed work needs setup', 'Connect the browser and desktop, or choose Research.')
            return
        dash = getattr(self, '_focus_dashboard', None) or {}
        feat = dash.get('featured')
        if (not override_booking and feat and feat.get('kind') == 'due_booking'
                and self._has_active_user_draft()
                and (not self.selected_work or self.selected_work != feat.get('work_id'))):
            self._sync_booking_conflict_row()
            self.booking_override_btn.grab_focus()
            return
        raw_title = self.goal_entry.get_text().strip()
        action = self.first_entry.get_text().strip()
        gid = goal_ui.goal_id(self.goal_choice)
        if self.selected_work:
            if not raw_title:
                self.feedback('Enter a task name', 'Choose New task to start something else.')
                return
            latest = worklog.get(self.app.db, self.selected_work)
            if not latest or latest['archived'] or latest['outcome'] == 'Done' or latest['waiting_on']:
                self._task_conflict = True
                self._sync_ready_pills()
                self.feedback('Task changed · Review', 'This task is no longer available. Review or choose New task.')
                return
            snap = self._selected_snapshot
            base_title = snap[1] if snap else self._selected_title
            base_action = snap[2] if snap else self._original_action
            base_goal = snap[3] if snap else self._original_goal_id
            conflict = (
                (raw_title != base_title and latest['task'] != base_title)
                or (action != base_action and latest['action'] != base_action)
                or (gid != base_goal and latest.get('goal_id') != base_goal)
            )
            if conflict:
                self._task_conflict = True
                self._sync_ready_pills()
                self.feedback('Task changed · Review', 'Your unsaved input is kept. Review the latest task before starting.')
                return
            changes = {}
            if raw_title != base_title and raw_title != latest['task']:
                changes['task'] = raw_title
            if action != base_action and action != latest['action']:
                changes['action'] = action
            if gid != base_goal and gid != latest.get('goal_id'):
                changes['goal_id'] = gid
            if changes:
                self.app.update_work(self.selected_work, **changes)
            task = changes.get('task', latest['task'])
            action = changes.get('action', latest['action'])
            gid = changes.get('goal_id', latest.get('goal_id'))
            self._task_conflict = False
        elif gid and not raw_title:
            goal = goals.get(self.app.db, gid)
            if not goal:
                self.feedback('Goal unavailable', 'Choose another goal or clear the selection.')
                return
            task, action = goal['name'], action or goal['action']
        elif not raw_title:
            # Neutral session title; never reuse a previous task or overwrite cfg['task'].
            task = 'Focus session'
            gid = None
        else:
            task = raw_title
        start_mins = minutes if minutes is not None else self.selected_minutes
        self.app.start(overrides={'task': task, 'minutes': start_mins,
                                  'profile': self.selected_profile, 'action': action,
                                  'work_id': self.selected_work, 'goal_id': gid, 'from_form': True})

    def _on_start_clicked(self, minutes=None):
        if self.app.state or self.app.starting:
            return
        if minutes is not None:
            self._submit_ready_form(minutes=minutes)
            return
        if self._task_conflict:
            self.task_review.grab_focus()
            return
        rows = (self._focus_dashboard or {}).get('current_bookings', [])
        if rows and not self._has_active_user_draft():
            for row in rows:
                for action in ('primary_start', 'review', 'primary_move', 'original'):
                    button = self._focus_controls.get((action, row['id']))
                    if button and button.get_sensitive():
                        if len(rows) == 1 and action == 'primary_start':
                            button.clicked()
                        else:
                            button.grab_focus()
                        return
            return
        self._submit_ready_form()

    def start_goal(self, goal, minutes=10, profile=None):
        if self.app.state.get('phase') in ('focus', 'paused') or self.app.starting:
            return
        self.notebook.set_current_page(0)
        mins = self.selected_minutes if minutes is None else minutes
        prof = profile or self.selected_profile
        appt = goals.pending_today(self.app.db, goal['id'])
        if appt:
            # A linked Day occurrence may have its own longer timer.
            overrides = {'work_id': appt['work_id'], 'minutes': mins}
            if profile:
                overrides['profile'] = profile
            self.app.start(overrides=overrides)
            return
        self.app.start(overrides={'task': goal['name'], 'action': goal['action'],
                                  'minutes': mins, 'goal_id': goal['id'], 'profile': prof})

    def start_course_work(self, task, course=None, action='', resource='', work_id=None, kind='', due_at=None, minutes=None):
        if self.app.state or self.app.starting:
            return
        self.notebook.set_current_page(0)
        mins = self.selected_minutes if minutes is None else minutes
        if work_id:
            item = worklog.get(self.app.db, work_id)
            if item:
                self.app.start(overrides={'work_id': work_id, 'minutes': mins,
                                          'profile': item['profile']})
                return
        self.app.start(overrides={
            'task': task,
            'action': action,
            'resource': resource or (course['resource'] if course else ''),
            'minutes': mins,
            'profile': self.selected_profile,
            'goal_id': course['goal_id'] if course else None,
            'course_id': course['id'] if course else None,
            'kind': kind,
            'due_at': due_at,
        })

    def _open_uri(self, raw):
        try:
            Gio.AppInfo.launch_default_for_uri(worklog.resource_uri(raw), None)
        except Exception as exc:
            self.feedback('Could not open resource', str(exc))

    def _start_next_up(self, item, *, manual=False):
        if self.app.state.get('phase') in ('focus', 'paused') or self.app.starting:
            return
        self.notebook.set_current_page(0)
        now = dt.datetime.now()
        window = None if manual else planning.manual_window(self.app.db, now, self.app.cfg)[0]
        if window and window.get('in_booking'):
            self.feedback('Booked now',
                          f"Reserved for {window['label']} until {window['ends_at']}. Open or review the booking first.")
            return
        selected = self.selected_minutes
        mins = selected if manual else worklog.suggestion_minutes(item, window, selected, now)
        if not mins:
            self.feedback('Keep this gap free', 'Check the timetable or choose your own timer in Focus.')
            return
        profile = item.get('profile') or self.selected_profile
        action = item.get('action') or ''
        kind = item.get('kind')
        wid = item.get('work_id')
        if kind == 'assessment' and item.get('assessment_id'):
            wid = academics.create_prep_task(self.app.db, item['assessment_id'], profile=profile)
        if wid and kind in ('work', 'assessment'):
            work = worklog.get(self.app.db, wid)
            if work:
                if action and not work.get('action'):
                    worklog.update(self.app.db, wid, action=action)
                    work = worklog.get(self.app.db, wid)
                self.app.start(overrides={'work_id': wid, 'minutes': mins,
                                          'profile': profile, 'action': action or work['action']})
            return
        if kind == 'goal' and item.get('goal_id'):
            goal = goals.get(self.app.db, item['goal_id'])
            if goal:
                if action and not goal.get('action'):
                    goal = dict(goal, action=action)
                self.start_goal(goal, minutes=mins, profile=profile)

    def _focus_park_entry(self):
        self.notebook.set_current_page(0)
        if self.park_expand.get_visible():
            self.park_expand.set_expanded(True)
        self.park_entry.grab_focus()

    def _capture_task(self):
        wid = self.tasks_page._task_dialog()
        if wid and not self.app.state and self.notebook.get_current_page() == 0:
            self._select_work_keeping_duration(worklog.get(self.app.db, wid))
            self.start_btn.grab_focus()

    def _on_key_press(self, _widget, event):
        keyval = Gdk.keyval_to_lower(event.keyval)
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        ctrl = mods == Gdk.ModifierType.CONTROL_MASK
        alt = mods == Gdk.ModifierType.MOD1_MASK
        plain = mods == 0
        focus = self.get_focus()
        in_text = isinstance(focus, (Gtk.Entry, Gtk.TextView, Gtk.SpinButton))

        if any(self._preedit.values()):
            return False
        if ctrl and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if (Gtk.grab_get_current() or self.plan_details.get_active()
                    or (focus and focus not in (self.goal_entry, self.first_entry, self.start_btn))
                    or any(w.get_visible() and w.get_modal() for w in Gtk.Window.list_toplevels() if w != self)):
                return False
        if ctrl and keyval == Gdk.KEY_z and not in_text:
            if self._undo:
                return self.undo_edit()
            if self.notebook.get_current_page() == 6:
                return self.timetable_page.undo_attendance()
        if ctrl and keyval == Gdk.KEY_n:
            self._capture_task()
            return True
        if ctrl and keyval == Gdk.KEY_space and self.app.state.get('phase') in ('focus', 'paused'):
            self.app.toggle_focus_pause()
            return True
        if ctrl and keyval == Gdk.KEY_k:
            self.open_palette()
            return True
        if ctrl and keyval == Gdk.KEY_p:
            self._focus_park_entry()
            return True
        if alt and keyval == Gdk.KEY_e and self.emergency_btn.get_visible():
            self.emergency_btn.grab_focus()
            return True
        if alt and keyval == Gdk.KEY_0:
            self.notebook.set_current_page(9)
            return True
        if alt and Gdk.KEY_1 <= keyval <= Gdk.KEY_9:
            self.notebook.set_current_page(NAV_TAB_ORDER[keyval - Gdk.KEY_1])
            return True
        if (mods == (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
                and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)):
            self.app.start_next(minutes=self.selected_minutes)
            return True
        if ctrl and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            phase = self.app.state.get('phase', 'ready')
            if phase == 'ready' and self.notebook.get_current_page() == 0:
                self._on_start_clicked()
                return True
            if phase == 'break' and self.notebook.get_current_page() == 0 and self.break_extend_btn.get_visible():
                self.app.extend()
                return True
            return False
        if (plain and keyval == Gdk.KEY_Escape and self.app.state.get('phase') in ('focus', 'paused')
                and self.notebook.get_current_page() == 0 and self.stop_cooldown_box.get_visible()):
            self._cancel_stop()
            self.stop_btn.grab_focus()
            return True
        if (plain and keyval == Gdk.KEY_Escape and self.app.state.get('phase') in ('focus', 'paused')
                and self.note_row.get_visible() and self.notebook.get_current_page() == 0):
            self._cancel_smaller()
            return True
        if plain and keyval == Gdk.KEY_Escape and _current_popup is not None:
            dismiss_popup()
            return True
        if (plain and not in_text and self.app.state.get('phase') == 'break'
                and self.notebook.get_current_page() == 0):
            if Gdk.KEY_KP_1 <= keyval <= Gdk.KEY_KP_3:
                keyval = Gdk.KEY_1 + keyval - Gdk.KEY_KP_1
            if keyval in (Gdk.KEY_1, Gdk.KEY_2, Gdk.KEY_3):
                idx = keyval - Gdk.KEY_1
                buttons = list(self.outcome_buttons.values())
                if idx < len(buttons):
                    buttons[idx].clicked()
                    return True
        return False

    def open_palette(self):
        if self._palette_dialog is not None:
            self._palette_dialog.present()
            return
        dlg = launcher.open_palette_dialog(
            self,
            self.app,
            collect_items=lambda db, phase=None, extended=False: palette_items(
                db, phase=phase, extended=extended, cfg=self.app.cfg
            ),
            filter_items=_filter_palette,
            open_uri=self._open_uri,
            execute_item=self._execute_palette_item,
            styled=styled,
            clear_children=clear_children,
            external_revision=lambda: (self.app.cfgstamp, self.app.db.execute('PRAGMA data_version').fetchone()[0]),
        )
        self._palette_dialog = dlg
        dlg.connect('destroy', lambda *_: setattr(self, '_palette_dialog', None))

    def _start_palette_booking(self, item):
        """Start a booked launcher work item via C's shared validated schedule action."""
        key = item.get('reminder_key')
        if not key:
            return False
        on_break = self.app.state.get('phase') == 'break'
        now = dt.datetime.now()
        rem_day = (dt.date.fromisoformat(item['reminder_day'])
                   if item.get('reminder_day')
                   else dt.datetime.fromtimestamp(item['reminder_due']).date())
        view = agenda.day_view(self.app.db, rem_day, self.app.cfg, now, {} if on_break else self.app.state)
        events = view['events']
        event = next((e for e in events if e['kind'] == 'focus' and agenda.event_key(e) == key), None)
        appt = (event or {}).get('appointment') or {}
        minutes = agenda.appointment_minutes(self.app.db, appt, self.app.cfg['minutes']) if appt else 0
        if (not event or not appt
                or appt.get('due') != item.get('reminder_due')
                or appt.get('work_id') != item.get('work_id')
                or minutes != item.get('reminder_minutes')
                or bool(appt.get('automatic')) != bool(item.get('reminder_automatic'))):
            self.feedback('Booking changed', 'This booking changed. Review the new time.')
            return True
        if rem_day < now.date() and now < event['until']:
            self.day_page._jump_to_day(rem_day)
            return True
        if appt['decision'] in ('held', 'missed') or item.get('reminder_decision') in ('held', 'missed'):
            self.day_page.review_occurrence(next(row for row in view['rows'] if row['event'] is event))
            return True
        raw_start = event.get('raw_start', event['start'])
        until = event.get('until', event['end'])
        if now >= until:
            self.feedback('Booking ended', 'This booking has ended. Move it or start a fresh timer.')
            return True
        run_mins, reason = agenda.booking_window(event, now, view=view)
        if raw_start <= now < until and run_mins < 1:
            self.feedback(reason, 'Open Day to review this booking.')
            return True
        ok, reason = self.app.act_on_event(
            event, rem_day, 'requested', replace_break=on_break, minutes=run_mins,
        )
        if ok:
            return True
        if reason == 'wrong_day':
            self.day_page._jump_to_day(rem_day)
            return True
        if reason == 'start_failed':
            return True  # start() already displayed the setup prompt.
        if reason == 'busy':
            self.feedback('Timer busy', 'Finish the current timer before starting this reminder.')
        elif reason == 'needs_review':
            if hasattr(self, 'day_page'):
                proj = agenda.project_event(event, rem_day, self.app.cfg, now, state=self.app.state)
                self.day_page.review_occurrence(proj)
        else:
            self.feedback('Booking changed', 'This booking changed. Review the new time.')
        return True

    def _execute_palette_item(self, item):
        kind = item.get('kind')
        if kind in ('work', 'assessment', 'goal'):
            if self.app.starting:
                self.feedback('Timer starting', 'Wait for the current start to finish.')
                return
            if self.app.state.get('phase') in ('focus', 'paused'):
                if kind == 'work' and item['work_id'] == self.app.state.get('work_id'):
                    self.notebook.set_current_page(0)
                elif kind == 'work' and self.app._eligible_work(item['work_id']):
                    self._switch_task(selected_id=item['work_id'])
                else:
                    self.feedback('Focus in progress', 'Choose an available task to switch, or finish first.')
                return
            if kind == 'work':
                work = worklog.get(self.app.db, item['work_id'])
                if work and work['waiting_on']:
                    self.notebook.set_current_page(0)
                    self.waiting_expand.set_expanded(True)
                    self.waiting_expand.grab_focus()
                    self.feedback('Waiting on', work['waiting_on'])
                    return
                if self.app.state.get('phase') == 'break':
                    self.save_pending_break_notes()
                if item.get('reminder_key'):
                    self._start_palette_booking(item)
                    return
            self._start_next_up(item, manual=True)
        elif kind == 'course':
            self.notebook.set_current_page(7)
            if item.get('course_id') is not None:
                self.courses_page.focus_course(item['course_id'])
        elif kind == 'command':
            cmd = item.get('command')
            if cmd == 'today_tasks':
                self.tasks_page.show_today()
            elif cmd == 'open_today_day':
                self.notebook.set_current_page(9)
                self.day_page.navigate(0)
            elif cmd == 'new_task':
                self._capture_task()
            elif cmd == 'new_assessment':
                self.courses_page._edit_assessment()
            elif cmd == 'new_course':
                self.courses_page.edit_course()
            elif cmd == 'start_next':
                self.app.start_next(minutes=self.selected_minutes)
            elif cmd == 'start_focus':
                if not self.app.state and not self.app.starting:
                    self.notebook.set_current_page(0)
                    self._on_start_clicked()
            elif cmd == 'smaller':
                self.make_smaller()
            elif cmd == 'switch_task':
                self._switch_task()
            elif cmd == 'end_break':
                self.app.skip_break()
            elif cmd == 'toggle_focus':
                self.app.toggle_focus_pause()
            elif cmd == 'extend_5':
                phase = self.app.state.get('phase')
                if phase == 'focus':
                    self.app.extend_focus(5)
                elif phase == 'break' and not self.app.state.get('extended'):
                    self.app.extend()
            elif cmd == 'end_early':
                if self.app.state.get('phase') in ('focus', 'paused'):
                    self.notebook.set_current_page(0)
                    self._request_stop()
            elif cmd == 'park_thought':
                self._focus_park_entry()
            elif cmd == 'switch_tab':
                self.notebook.set_current_page(item['page'])

    def _switch_task(self, selected_id=None):
        start = self.app.state.get('start')
        current_wid = self.app.state.get('work_id')
        if self.app.state.get('phase') not in ('focus', 'paused'):
            return
        courses = {c['id'] for c in academics.all_courses(self.app.db, include_archived=False)}
        choices = [w for w in worklog.list_work(self.app.db)
                   if not w['archived'] and w['id'] != self.app.state['work_id'] and not w['routine'] and w['source'] != 'study'
                   and (not w['course_id'] or w['course_id'] in courses)
                   and w['outcome'] != 'Done' and not w['waiting_on'] and not worklog.dismissed_occurrence(w)]
        dialog = Gtk.Dialog(title='Switch task', transient_for=self, modal=True)
        dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Switch task', Gtk.ResponseType.OK)
        dialog.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        dialog.set_default_response(Gtk.ResponseType.OK)
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=16)
        dialog.get_content_area().add(area)
        area.add(Gtk.Label(label='Save elapsed time and continue without a break.', xalign=0))
        search = Gtk.SearchEntry(placeholder_text='Search tasks, courses or next steps')
        search.set_activates_default(True)
        area.add(search)
        select = Gtk.ComboBoxText()
        select.get_accessible().set_name('Switch to task')
        area.add(select)
        details = goal_ui.label('')
        details.set_max_width_chars(50)
        area.add(details)
        entry = Gtk.Entry(placeholder_text='New task name', activates_default=True)
        area.add(entry)
        catalog = {}
        assessments = {row['work_id']: row for row in academics.list_assessments(self.app.db)}
        for item in choices:
            course = item['course_code'] or item['course_name']
            mode = 'Closed work' if item['profile'] == 'closed' else 'Research'
            deadline = academics.effective_deadline(item, assessments.get(item['id']))
            due = academics_ui.due_text(deadline) if deadline else ''
            key = str(item['id'])
            tag = f'#{key}'
            title = ' · '.join(filter(None, (course, item['task'])))
            detail = ' · '.join(filter(None, (mode, due, item['action'] or 'No next step')))
            words = ' '.join(filter(None, (title, item['course_name'], tag, detail))).casefold()
            catalog[key] = (f'{tag}   {title[:48]}', title + '\n' + detail, words)

        def describe(*_):
            key = select.get_active_id()
            entry.set_visible(key == '0')
            details.set_visible(key != '0')
            details.set_text(catalog[key][1] if key in catalog else 'No match. Try a shorter search.')
            dialog.set_response_sensitive(Gtk.ResponseType.OK, key is not None)

        def filter_choices(*_):
            previous = select.get_active_id()
            terms = search.get_text().casefold().split()
            select.remove_all()
            if not terms:
                select.append('0', 'New task…')
            for key, (caption, _, words) in catalog.items():
                if all(term in words for term in terms):
                    select.append(key, caption)
            if not previous or not select.set_active_id(previous):
                select.set_active(0 if terms or not catalog else 1)
            describe()

        select.connect('changed', describe)
        search.connect('changed', filter_choices)
        filter_choices()
        if selected_id is not None and not select.set_active_id(str(selected_id)):
            dialog.destroy()
            self.feedback('Task unavailable', 'Choose another task.')
            return
        carry = Gtk.CheckButton(label='Keep remaining time', active=True)
        area.add(carry)
        return_entry = Gtk.Entry(placeholder_text='When I return… (optional checkpoint)')
        return_entry.get_accessible().set_name('When I return checkpoint (optional)')
        return_entry.set_activates_default(True)
        area.add(return_entry)
        duration = Gtk.SpinButton.new_with_range(1, core.MAX_FOCUS_MINUTES, 1)
        duration.set_value(self.selected_minutes)
        duration.get_accessible().set_name('New timer in minutes')

        line = Gtk.Box(spacing=6)
        line.add(Gtk.Label(label='New timer (minutes)'))
        line.add(duration)
        area.add(line)
        error = styled(Gtk.Label(xalign=0), 'fd-error')
        area.add(error)
        dialog.show_all()
        carry.connect('toggled', lambda *_: line.set_visible(not carry.get_active()))
        line.hide()
        describe()
        (search if choices else entry).grab_focus()
        try:
            while dialog.run() == Gtk.ResponseType.OK:
                if ((self.app.state.get('work_id'), self.app.state.get('start')) != (current_wid, start)
                        or self.app.state.get('phase') not in ('focus', 'paused')):
                    self.feedback('Timer changed', 'Switch cancelled.')
                    return
                if self.app.starting or not self.app.remaining_seconds():
                    self.feedback('Timer changed', 'Switch cancelled.')
                    return
                if select.get_active_id() is None:
                    continue
                wid = int(select.get_active_id())
                new_name = entry.get_text().strip()
                if not wid and not new_name:
                    error.set_text('Enter a task name.')
                    continue
                minutes = None if carry.get_active() else duration.get_value_as_int()
                return_note = return_entry.get_text().strip()
                if not self.app.switch_task(
                    wid or None, start, minutes,
                    new_task=new_name if not wid else None,
                    checkpoint=return_note or None,
                ):
                    error.set_text('Switch cancelled. Check the task and current timer.')
                    continue
                return
        finally:
            dialog.destroy()

    def _confirm_start(self):
        self.app.update_work(self.app.state['work_id'], first_work=int(time.time()))

    def _cancel_smaller(self):
        self.note_row.hide()
        self.active_note_entry.set_text('')
        prior = getattr(self, '_smaller_return_focus', None)
        self._smaller_return_focus = None
        if prior and prior.get_visible() and prior.get_sensitive():
            prior.grab_focus()
        else:
            self.stuck_btn.grab_focus()

    def make_smaller(self):
        if self.app.state.get('phase') not in ('focus', 'paused'):
            return
        self.notebook.set_current_page(0)
        if self.note_row.get_visible():
            self.active_note_entry.grab_focus()
            return
        self._smaller_return_focus = self.get_focus()
        self._step_start = self.app.state['start']
        self._step_work_id = self.app.state.get('work_id')
        self._step_original = self.app.state.get('carry_note', '')
        self._step_action = (worklog.get(self.app.db, self._step_work_id) or {}).get('action')
        cue = self.app.cue()
        suggestion = worklog.smaller_step(cue)
        if suggestion == worklog.smaller_step('') and cue != self._current_task_name():
            suggestion = worklog.smaller_step(self._current_task_name())
        if suggestion == self._step_original:
            suggestion = 'Spend two minutes on one example'
        self.active_note_entry.set_text(suggestion)
        self.active_note_entry.set_tooltip_text('Edit this suggestion. Only Set action changes the task.')
        self.note_row.show()
        self.active_note_entry.grab_focus()
        self.active_note_entry.select_region(0, -1)

    def _prompt_waiting_on(self, task_id=None):
        wid = task_id or self._work_id()
        item = worklog.get(self.app.db, wid)
        if not item or item['archived'] or item['outcome'] == 'Done':
            return
        session = self.app.state.get('work_id') == wid
        phase = self.app.state.get('phase') if session else None
        start = self.app.state.get('start') if session else None
        if not task_id and not session:
            return
        dlg = Gtk.Dialog(title='Waiting on…', transient_for=self, modal=True)
        dlg.set_default_size(420, -1)
        action = 'Save and stop focus' if phase in ('focus', 'paused') else 'Save blocker'
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, action, Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        dlg.set_default_response(Gtk.ResponseType.OK)
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        area.set_border_width(16)
        academics_ui.wrap_dialog_content(dlg, area)
        area.add(goal_ui.label(item['task'], 'fd-section'))
        area.add(Gtk.Label(label='What or who are you waiting on?', xalign=0, wrap=True))
        area.add(goal_ui.label('Reminders stop and the task leaves Next Up until you unblock it. Logged time is kept.'))
        entry = Gtk.Entry(placeholder_text='e.g. Feedback from advisor, dataset access…')
        if item.get('waiting_on'):
            entry.set_text(item['waiting_on'])
        entry.connect('activate', lambda *_: dlg.response(Gtk.ResponseType.OK))
        area.pack_start(entry, False, False, 0)
        area.add(Gtk.Label(label='When you return (optional)', xalign=0))
        next_step = Gtk.Entry(placeholder_text='First step when unblocked', activates_default=True)
        shown_break = phase == 'break' and self._break_start == start
        next_step.set_text(self.break_note.get_text() if shown_break else item['action'])
        area.add(next_step)
        retry = getattr(self, '_waiting_retry', None)
        if retry and retry[:2] == (wid, start):
            entry.set_text(retry[2])
            next_step.set_text(retry[3])
        self._waiting_retry = None
        err = Gtk.Label(xalign=0)
        err.get_style_context().add_class('fd-muted')
        area.pack_start(err, False, False, 0)
        dlg.show_all()
        entry.grab_focus()
        reason = None
        while dlg.run() == Gtk.ResponseType.OK:
            text = entry.get_text().strip()
            if not text:
                err.set_text('Enter what or who you are waiting on.')
                continue
            reason = text
            step = next_step.get_text().strip()
            break
        dlg.destroy()
        if reason:
            # Gtk.Dialog.run runs the timer loop too. Never stop a subsequent session.
            state = self.app.state
            if ((session and (state.get('work_id'), state.get('start'), state.get('phase')) != (wid, start, phase))
                    or (not session and state.get('work_id') == wid)
                    or worklog.get(self.app.db, wid) != item):
                self.feedback('Timer changed', 'Waiting reason was not saved.')
                return
            if phase == 'break':
                self.save_pending_break_notes()
            elif session:
                if not self.app._end_attempt('stopped'):
                    self._waiting_retry = (wid, start, reason, step)
                    self.feedback('Focus is still running', 'Open Waiting on again to retry with the same text.')
                    return
                self.app.state = {}
                self.app.save()
                dismiss_popup()

            def mark_waiting():
                if session:
                    self.app.update_session(start, outcome='Blocked', note=step)
                self.app.update_work(wid, waiting_on=reason, outcome='Blocked', action=step)

            tables = {'work_items': ('id=?', (wid,)), 'appointments': ('work_id=?', (wid,))}
            if session:
                tables['sessions'] = ('start=?', (start,))
            undo = worklog.reversible(self.app.db, tables, mark_waiting)
            if shown_break:
                self._saved_note = step
                self.break_note.set_text(step)

            def restore():
                if not undo():
                    return False
                if phase == 'break' and self.app.state.get('start') == start:
                    original = worklog.get(self.app.db, wid)['action']
                    self.app.state['carry_note'] = original
                    if self.break_note.get_text() == step:
                        self._saved_note = original
                        self.break_note.set_text(original)
                    self.app.save()
                return True

            if undo:
                self.offer_undo(f'Waiting on · {reason}', restore)

    def _break_waiting(self):
        if self.app.state.get('phase') == 'break':
            item = worklog.get(self.app.db, self._work_id())
            if item and item['waiting_on']:
                self._unblock_work(item['id'])
            else:
                self._prompt_waiting_on()

    def _unblock_work(self, work_id, *, select=False):
        updates = {'waiting_on': ''}
        item = worklog.get(self.app.db, work_id)
        if item and item.get('outcome') == 'Blocked':
            updates['outcome'] = ''
        self.app.update_work(work_id, **updates)
        if select and not self.app.state:
            self._select_work_keeping_duration(worklog.get(self.app.db, work_id))
            self.start_btn.grab_focus()

    def _refresh_break_topics(self, item=None):
        clear_children(self.break_topics_box)
        if item is None:
            item = worklog.get(self.app.db, self.app.state.get('work_id'))
        course_id = item.get('course_id') if item else None
        topics = academics.unfinished_topics(self.app.db, course_id, limit=4) if course_id else []
        if not topics:
            self.break_topics_box.set_visible(False)
            return
        self.break_topics_box.pack_start(styled(Gtk.Label(label='Course topics', xalign=0), 'fd-muted'), False, False, 0)
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(4)
        flow.set_row_spacing(6)
        flow.set_column_spacing(6)
        for topic in topics:
            icon = academics.TOPIC_ICONS.get(topic['status'], '○')
            title = topic['title'] if len(topic['title']) <= 36 else topic['title'][:33] + '…'
            btn = make_button(f'{icon} {title}', lambda tid=topic['id']: self._cycle_break_topic(tid), 'fd-pill')
            if topic['status'] in ('in_class', 'reviewed'):
                btn.get_style_context().add_class('fd-pill-active')
            btn.set_tooltip_text(
                f"{topic['title']} · {academics.TOPIC_LABELS.get(topic['status'], topic['status'])} (click to advance)"
            )
            flow.add(btn)
            btn.get_parent().set_can_focus(False)
        self.break_topics_box.pack_start(flow, False, False, 0)
        self.break_topics_box.set_visible(True)
        self.break_topics_box.show_all()

    def _cycle_break_topic(self, topic_id):
        new_status = academics.cycle_topic_status(self.app.db, topic_id)
        if new_status:
            label = academics.TOPIC_LABELS.get(new_status, new_status)
            self.break_feedback.set_text(f'Topic updated · {label}')
        self._refresh_break_topics()

    def _save_active_note(self):
        note = self.active_note_entry.get_text().strip()
        if not note:
            self.feedback('Enter a next action', 'Or press Escape to keep your current step.')
            return
        state = self.app.state
        if (state.get('phase') not in ('focus', 'paused') or state['start'] != self._step_start
                or state.get('work_id') != self._step_work_id
                or state.get('carry_note', '') != self._step_original
                or (worklog.get(self.app.db, self._step_work_id) or {}).get('action') != self._step_action):
            self.feedback('Step changed', 'Kept the latest step. Cancel to start again.')
            return
        start, wid = state['start'], state['work_id']
        self._cancel_smaller()
        undo = worklog.reversible(self.app.db, {
            'sessions': ('start=?', (start,)), 'work_items': ('id=?', (wid,))},
            lambda: self.app.update_session(start, note=note))

        def restore():
            if self.app.state.get('start') != start or not undo():
                return False
            self.app.state['carry_note'] = worklog.get(self.app.db, wid)['action']
            self.app.save()
            return True

        if undo:
            self.offer_undo('Next action updated', restore)

    def save_pending_break_notes(self):
        if self._break_start == self.app.state.get('start') and self.app.state.get('phase') == 'break' and (
            self.break_note.get_text().strip() != self._saved_note or
            self.break_result.get_text().strip() != self._saved_result
        ):
            self._save_break_reflection()

    def _save_break_reflection(self, outcome=None):
        if self.app.state.get('phase') != 'break':
            return
        note = self.break_note.get_text().strip()
        result = self.break_result.get_text().strip()
        self.record_outcome(self.app.state['start'], outcome,
                                note=note if note != self._saved_note else None,
                                result=result if result != self._saved_result else None)
        self._saved_note, self._saved_result = note, result
        if outcome == 'Blocked':
            self.break_details_expand.set_expanded(True)
        if not outcome:
            self.break_feedback.set_text('Notes saved')

    def _plan_ready(self):
        self._reminder_dialog(worklog.get(self.app.db, self.selected_work), from_focus=True)

    def _plan_break(self):
        self._save_break_reflection()
        self._work_dialog(worklog.get(self.app.db, self._work_id()), plan=True)

    def edit_work(self, work_id):
        item = worklog.get(self.app.db, work_id)
        if item:
            self._work_dialog(item)

    def _reminder_dialog(self, item, *, from_focus=False, suggested=None):
        """Return the saved local time, or None if cleared or cancelled."""
        saved = None
        now = dt.datetime.now()
        open_state = (self.app.state.get('work_id'), self.app.state.get('start'), self.app.state.get('phase'))
        current = worklog.pending_for(self.app.db, item['id']) if item else None
        selected = suggested or (dt.datetime.fromtimestamp(current['due']) if current else
                    (now + dt.timedelta(minutes=30)).replace(second=0, microsecond=0))
        dlg = Gtk.Dialog(title='Set reminder', transient_for=self, modal=True)
        # GTK confines popovers to the dialog on X11. Leave room beside the date button.
        dlg.set_default_size(540, -1)
        dlg.add_button('Cancel', Gtk.ResponseType.CANCEL)
        if current:
            dlg.add_button('Clear reminder', Gtk.ResponseType.REJECT)
        save = dlg.add_button('Save reminder', Gtk.ResponseType.OK)
        save.get_style_context().add_class('suggested-action')
        dlg.set_default_response(Gtk.ResponseType.OK)
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=16)
        academics_ui.wrap_dialog_content(dlg, area)
        name = self.goal_entry.get_text().strip() if from_focus or not item else item['task']
        wid = item['id'] if item else None
        title = Gtk.Entry(text=name, placeholder_text='What do you want to finish?', activates_default=True)
        if item:
            area.add(styled(Gtk.Label(label=name, xalign=0, wrap=True, max_width_chars=46), 'fd-goal-line'))
        else:
            title.get_accessible().set_name('Intended result')
            area.add(title)

        date = DatePicker(selected.date().isoformat(), activates_default=True)
        clock = TimePicker(selected.strftime('%H:%M'), activates_default=True)
        fields = Gtk.Box(spacing=8, homogeneous=True)
        fields.pack_start(date, True, True, 0)
        fields.pack_start(clock, True, True, 0)
        area.add(fields)
        presets = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        area.add(presets)
        error = styled(Gtk.Label(xalign=0, wrap=True, max_width_chars=46), 'fd-error')
        error.set_no_show_all(True)
        error.connect('notify::label', lambda label, *_: label.set_visible(bool(label.get_text())))

        def later_today(at):
            return min(at.replace(hour=23, minute=59),
                       max(at.replace(hour=18, minute=0), at + dt.timedelta(hours=2)))

        def tomorrow_morning(at):
            return dt.datetime.combine(at.date() + dt.timedelta(days=1), dt.time(9))

        shortcuts = (
            ('In 30 min', lambda at: at + dt.timedelta(minutes=30)),
            ('In 1 hr', lambda at: at + dt.timedelta(hours=1)),
            ('Later today', later_today),
            ('Tomorrow morning', tomorrow_morning),
        )
        confirmed_quiet = None
        for index, (caption, resolve) in enumerate(shortcuts):
            def pick(resolve_time=resolve):
                nonlocal confirmed_quiet
                confirmed_quiet = None
                clicked_at = dt.datetime.now()
                value = resolve_time(clicked_at).replace(second=0, microsecond=0)
                if value <= clicked_at:
                    error.set_text('Today is almost over. Choose tomorrow morning or set a date and time.')
                    return
                error.set_text('')
                date.set_text(value.date().isoformat())
                clock.set_text(value.strftime('%H:%M'))

            button = make_button(caption, pick, 'fd-pill')
            presets.attach(button, index % 2, index // 2, 1, 1)
        automatic = Gtk.CheckButton(label='Start focus automatically',
                                    active=bool(current and current['automatic']))
        duration = Gtk.SpinButton.new_with_range(1, core.MAX_FOCUS_MINUTES, 1)
        duration.set_value((current and current['minutes']) or self._ordinary_minutes())
        duration.get_accessible().set_name('Reminder focus minutes')
        line = Gtk.Box(spacing=8)
        line.add(Gtk.Label(label='Focus minutes'))
        line.add(duration)
        area.add(line)
        area.add(automatic)
        area.add(error)
        dlg.show_all()
        (date if name else title).grab_focus()
        try:
            while True:
                response = dlg.run()
                if response == Gtk.ResponseType.REJECT and current:
                    if worklog.pending_for(self.app.db, wid) != current:
                        self.feedback('Booking changed', 'This booking changed. Review the new time.')
                        return
                    self.reversible('Reminder removed', {'appointments': ('work_id=?', (wid,))},
                                    lambda: worklog.clear_reminder(self.app.db, wid))
                    break
                if response != Gtk.ResponseType.OK:
                    return
                try:
                    name = title.get_text().strip()
                    if not name:
                        raise ValueError('Enter an intended result.')
                    try:
                        day = dt.date.fromisoformat(date.get_text())
                    except ValueError as exc:
                        raise ValueError('Choose a valid reminder date.') from exc
                    planned = worklog.next_time(clock.get_text(), day=day)
                    when = dt.datetime.fromtimestamp(planned)
                    routine = self.app.cfg.get('routine')
                    minutes = duration.get_value_as_int()
                    quiet = agenda.quiet_at(self.app.db, when, routine)
                    protected = automatic.get_active() and routines.overlaps(routine, when, minutes)
                    signature = (planned, minutes, automatic.get_active(), quiet)
                    if (quiet or protected) and confirmed_quiet != signature:
                        confirmed_quiet = signature
                        reason = f'During {quiet}' if quiet else 'Overlaps sleep or a break'
                        error.set_text(f'{reason}. This reminder will stay in the log. '
                                       'Choose another time or save again to keep it.')
                        continue
                    if wid and worklog.pending_for(self.app.db, wid) != current:
                        self.feedback('Booking changed', 'This booking changed. Review the new time.')
                        return
                    now_state = (self.app.state.get('work_id'), self.app.state.get('start'), self.app.state.get('phase'))
                    if from_focus and now_state != open_state:
                        self.feedback('Timer changed', 'Reminder was not saved.')
                        return
                    if wid is not None:
                        latest = worklog.get(self.app.db, wid)
                        if (not latest or latest['archived'] or latest['waiting_on'] or latest['outcome'] == 'Done'
                                or (from_focus and any(latest[k] != item[k] for k in
                                                       ('task', 'action', 'goal_id', 'profile')))):
                            self.feedback('Task changed', 'Reopen the task before setting a reminder.')
                            return
                    if wid is None:
                        wid = worklog.create(self.app.db, name, self.selected_profile, source='plan',
                                             action=self.first_entry.get_text().strip() if from_focus else '',
                                             goal_id=goal_ui.goal_id(self.goal_choice) if from_focus else None)
                    elif from_focus:
                        worklog.update(self.app.db, wid, task=name, action=self.first_entry.get_text().strip(),
                                       goal_id=goal_ui.goal_id(self.goal_choice), profile=self.selected_profile)
                    worklog.book(self.app.db, wid, planned, automatic.get_active(),
                                 minutes=duration.get_value_as_int())
                    saved = when
                    if from_focus and not self.app.state:
                        self._discard_draft()
                        self._select_work_keeping_duration(worklog.get(self.app.db, wid))
                    break
                except (ValueError, OSError) as exc:
                    error.set_text(str(exc))
        finally:
            dlg.destroy()
        self.app.refresh_dashboard()
        return saved

    def _work_dialog(self, item=None, plan=False, goal=None, *, tomorrow=False):
        if plan and not tomorrow:
            return self._reminder_dialog(item)
        target_day = dt.date.today() + dt.timedelta(days=1)
        open_state = (self.app.state.get('work_id'), self.app.state.get('start'), self.app.state.get('phase'))
        plan_minutes = self._ordinary_minutes()
        pending = worklog.pending_for(self.app.db, item['id']) if (plan and item) else None
        title = 'Plan tomorrow' if plan else ('Edit work' if item else 'Log work')
        dlg = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dlg.set_default_size(480, -1)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        area.set_border_width(16)
        academics_ui.wrap_dialog_content(dlg, area)

        def field(label, widget, parent=area):
            caption = Gtk.Label(label=label, xalign=0)
            caption.get_style_context().add_class('fd-muted')
            parent.pack_start(caption, False, False, 0)
            parent.pack_start(widget, False, False, 0)
            return widget

        initial_task = item['task'] if item else self._current_task_name() if plan else goal['name'] if goal else ''
        task = field('Intended result', Gtk.Entry(text=initial_task))
        task.set_editable(not item)
        choice = Gtk.ComboBoxText()
        selected = item['goal_id'] if item else goal['id'] if goal else None
        from_focus = plan and not self.app.state and (not item or item['id'] == self.selected_work)
        if from_focus:
            selected = goal_ui.goal_id(self.goal_choice)
        goal_ui.choices(choice, self.app.db, selected)
        if choice.get_visible():
            field('Long-term goal', choice)
        course_choice = Gtk.ComboBoxText()
        has_courses = bool(academics_ui.course_choices(course_choice, self.app.db, item.get('course_id') if item else None))
        due_day_entry = DatePicker(optional=True)
        due_time_entry = TimePicker(optional=True)
        kind_choice = Gtk.ComboBoxText()
        for k, cap in academics_ui.KIND_LABELS.items():
            kind_choice.append(k, cap)
        kind_choice.set_active_id((item.get('kind') if item else '') or '')
        if item and item.get('due_at'):
            d = dt.datetime.fromtimestamp(item['due_at'])
            due_day_entry.set_text(d.date().isoformat())
            due_time_entry.set_text(d.strftime('%H:%M'))
        if has_courses or (item and (item.get('course_id') or item.get('due_at'))):
            c_fold = Gtk.Expander(label='Course & deadline')
            c_fold.set_expanded(bool(item and (item.get('course_id') or item.get('due_at'))))
            c_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            c_fold.add(c_box)
            field('Course', course_choice, c_box)
            field('Task type', kind_choice, c_box)
            due_row = Gtk.Box(spacing=6)
            due_row.pack_start(due_day_entry, True, True, 0)
            due_row.pack_start(due_time_entry, True, True, 0)
            field('Deadline (opt.)', due_row, c_box)
            area.pack_start(c_fold, False, False, 0)
        manual = not plan and (not item or item['source'] == 'manual log')
        if manual:
            line = Gtk.Box(spacing=8)
            date = DatePicker((item and item['manual_day']) or
                              (dt.date.fromtimestamp(item['created']) if item else dt.date.today()).isoformat())
            minutes = Gtk.SpinButton.new_with_range(0, 1440, 1)
            minutes.set_value(item['manual_minutes'] if item else 0)
            line.pack_start(date, True, True, 0)
            line.pack_start(minutes, False, False, 0)
            line.pack_start(Gtk.Label(label='min'), False, False, 0)
            field('Date and extra time outside timers', line)
        outcome = Gtk.ComboBoxText()
        for value in ('Unknown', *worklog.OUTCOMES):
            outcome.append_text(value)
        outcome.set_active(worklog.OUTCOMES.index(item['outcome']) + 1 if item and item['outcome'] else 0)
        if not plan:
            field('Outcome', outcome)
            result = field('Result or blocker', Gtk.Entry(text=item['result'] if item else ''))
        initial = item['action'] if item else ''
        if from_focus:
            initial = self.first_entry.get_text()
        extras = area
        if not plan:
            fold = Gtk.Expander(label='Next action, pinned work and estimate')
            fold.set_expanded(bool(initial or (item and (item['resource'] or item['estimate_minutes']))))
            extras = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            fold.add(extras)
            area.pack_start(fold, False, False, 0)
            estimate = Gtk.SpinButton.new_with_range(0, 1440, 1)
            estimate.set_value(item['estimate_minutes'] if item else 0)
            field('Whole task estimate · minutes (0 if unknown)', estimate, extras)
        action = field('Next action', Gtk.Entry(text=initial), extras)
        pin = field('Pinned work · absolute path or web link', Gtk.Entry(text=item['resource'] if item else ''), extras)
        if plan:
            if pending:
                at = dt.datetime.fromtimestamp(pending['due']).strftime('%a %d %b, %H:%M')
                kind_label = 'Automatic' if pending['automatic'] else 'Reminder'
                dur_label = f" · {pending['minutes']} min" if pending.get('minutes') else ''
                existing = styled(Gtk.Label(
                    label=f'Existing reminder · {at} · {kind_label}{dur_label}\nSaving a new date and time replaces it.',
                    xalign=0, wrap=True, max_width_chars=48), 'fd-note-box')
                area.pack_start(existing, False, False, 0)
            day = field('Reminder date', DatePicker(target_day.isoformat(), optional=True))
            when = field('Reminder time', TimePicker('09:30', optional=True, activates_default=True))
            auto = Gtk.CheckButton(label=f'Start {plan_minutes} min automatically', active=False)
            area.pack_start(auto, False, False, 0)
        error = Gtk.Label(xalign=0, wrap=True)
        area.pack_start(error, False, False, 0)
        dlg.show_all()
        if tomorrow:
            action.grab_focus()
            action.select_region(0, -1)
            action.connect('activate', lambda *_: when.grab_focus())
        while dlg.run() == Gtk.ResponseType.OK:
            name = task.get_text().strip()
            resource = pin.get_text().strip()
            if not name:
                error.set_text('Enter an intended result.')
                continue
            try:
                if manual:
                    worklog.validate_log(date.get_text().strip(), minutes.get_value_as_int())
                if resource and (not item or item['resource'] != resource):
                    worklog.resource_uri(resource)
                planned = None
                if plan and (day.get_text() or when.get_text()):
                    if not day.get_text() or not when.get_text():
                        raise ValueError('Choose both a reminder date and time, or clear both.')
                    planned = worklog.next_time(when.get_text(), day=dt.date.fromisoformat(day.get_text()))
                due_at_val = None
                d_txt, t_txt = due_day_entry.get_text().strip(), due_time_entry.get_text().strip()
                if d_txt:
                    d_obj = dt.date.fromisoformat(d_txt)
                    t_obj = dt.datetime.strptime(t_txt or '23:59', '%H:%M').time()
                    due_at_val = int(dt.datetime.combine(d_obj, t_obj).timestamp())
                elif t_txt:
                    raise ValueError('Enter a deadline date with the time.')
            except (OSError, ValueError) as exc:
                error.set_text(str(exc))
                continue
            cid_val = academics_ui.selected_course_id(course_choice) if has_courses or (item and item.get('course_id')) else None
            kind_val = kind_choice.get_active_id() or ''
            now_state = (self.app.state.get('work_id'), self.app.state.get('start'), self.app.state.get('phase'))
            if item:
                current_item = worklog.get(self.app.db, item['id'])
                if (not current_item or current_item['archived']
                        or (plan and (current_item['outcome'] == 'Done' or current_item['waiting_on']))):
                    self.feedback('Task changed', 'Changes were not saved.')
                    break
                fields = ('task', 'action', 'goal_id', 'course_id', 'kind', 'due_at', 'resource', 'profile')
                if not plan:
                    fields += ('result', 'outcome', 'estimate_minutes', 'manual_day', 'manual_minutes')
                if any(current_item[k] != item.get(k) for k in fields):
                    self.feedback('Work log changed', 'Kept the newer entry. Reopen it to make changes.')
                    break
                if plan and planned and worklog.pending_for(self.app.db, item['id']) != pending:
                    self.feedback('Reminder changed', 'Kept the newer reminder.')
                    break
            if (from_focus or open_state[2] is not None) and now_state != open_state:
                self.feedback('Timer changed', 'Changes were not saved.')
                break
            wid = item['id'] if item else worklog.create(self.app.db, name, self.selected_profile,
                                                         'plan' if plan else 'manual log',
                                                         course_id=cid_val, kind=kind_val, due_at=due_at_val)
            updates = dict(action=action.get_text().strip(), goal_id=goal_ui.goal_id(choice))
            if not item or item['resource'] != resource:
                updates['resource'] = resource
            if has_courses or (item and (item.get('course_id') or item.get('due_at'))):
                updates.update(course_id=cid_val, kind=kind_val, due_at=due_at_val)
            if manual:
                updates.update(manual_day=date.get_text().strip(), manual_minutes=minutes.get_value_as_int())
            if plan:
                if from_focus:
                    updates['profile'] = self.selected_profile
            else:
                if not item or estimate.get_value_as_int() != item['estimate_minutes']:
                    updates['estimate_minutes'] = estimate.get_value_as_int()
                updates.update(result=result.get_text().strip(), outcome=outcome.get_active_text() if outcome.get_active() else '')
            if plan and not item:
                self.app.db.execute('UPDATE subtasks SET work_id=? WHERE task=? AND work_id IS NULL', (wid, name))
            try:
                if updates.get('outcome') == 'Done' and item and item['outcome'] != 'Done':
                    updates.pop('outcome')
                    self.app.update_work(wid, **updates)
                    self.complete_task(wid)
                    updates['outcome'] = worklog.get(self.app.db, wid)['outcome']
                else:
                    self.app.update_work(wid, **updates)
                if plan and planned:
                    worklog.book(self.app.db, wid, planned, auto.get_active(), minutes=plan_minutes)
                    self.app.refresh_dashboard()
            except (ValueError, OSError) as exc:
                error.set_text(str(exc))
                continue
            if plan and not planned:
                self.app.resume_id = wid
            if not self.app.state and (from_focus or wid == self.selected_work):
                self._select_work(None if updates.get('outcome') == 'Done' else worklog.get(self.app.db, wid))
            if open_state[2] == 'break' and now_state == open_state and wid == self._work_id():
                self._saved_note = updates['action']
                self.break_note.set_text(self._saved_note)
            break
        dlg.destroy()

    def _render_work(self, box, items, history=False, *, view=None):
        clear_children(box)
        views = {view['day']: view} if view else {}
        now = view['now'] if view else dt.datetime.now()
        if history and not items:
            box.add(goal_ui.label('No work logged in this period.'))
        for item in items:
            row = Gtk.Box(spacing=6)
            row.get_style_context().add_class('fd-row')
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            status = item['outcome'] or 'Open'
            if item['decision'] in ('planned', 'snoozed') and not item['outcome']:
                status = 'Upcoming' if (item.get('reminder_due') or 0) > time.time() else 'Planned'
            label = Gtk.Label(label=f"{status}   ·   {item['task']}", xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48)
            text.pack_start(label, False, False, 0)
            lines = []
            if item.get('course_code') or item.get('course_name'):
                lines.append('Course · ' + (item.get('course_code') or item.get('course_name')))
            if item.get('due_at') and status != 'Done':
                lines.append(academics_ui.due_text(item['due_at']))
            if item.get('goal_name') and item['goal_name'] != item['task']:
                lines.append('Goal · ' + item['goal_name'])
            effort = academics_ui.effort_text(item)
            if effort:
                lines.append(effort)
            times = []
            if item['timer_seconds']:
                times.append(f"{format_duration(item['timer_seconds'])} on timer")
            if item['manual_minutes'] and item['outcome'] != "Didn't start":
                times.append(f"{item['manual_minutes']} min outside timers")
            if times:
                lines.append('   ·   '.join(times))
            if item['result']:
                lines.append('Checkpoint · ' + item['result'])
            if item['outcome']:
                lines.append('Outcome · ' + item['outcome'])
            if item['action'] and status != 'Done':
                lines.append('Next · ' + item['action'])
            if item.get('waiting_on') and status != 'Done':
                lines.append('Waiting on · ' + item['waiting_on'])
            if item['routine']:
                start = dt.datetime.fromtimestamp(item['study_start']).strftime('%d %b %H:%M')
                end = dt.datetime.fromtimestamp(item['deadline']).strftime('%H:%M')
                lines.append(f"{item['routine']} · {start}–{end}")
            if item['planned'] and item['decision'] != 'cleared':
                date = dt.datetime.fromtimestamp(item['reminder_due'] or item['planned']).strftime('%a %H:%M')
                mode = 'Automatic' if item['automatic'] else 'Reminder'
                decision = {'held': 'kept in log', 'offered': 'prompt shown'}.get(item['decision'], item['decision'])
                lines.append(f"{date} · {mode} · {decision}")
            if history:
                stamp = item['manual_day'] or dt.datetime.fromtimestamp(item['updated']).strftime('%d %b')
                lines.append(f"{stamp} · {item['timers']} timers · {item['source']}")
                if item['first_work']:
                    lines.append('Started work · ' + dt.datetime.fromtimestamp(item['first_work']).strftime('%d %b %H:%M'))
            if lines:
                detail = Gtk.Label(label='\n'.join(lines), xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48)
                detail.get_style_context().add_class('fd-muted')
                text.pack_start(detail, False, False, 0)
            row.pack_start(text, True, True, 0)
            row.pack_end(make_button('Edit', lambda w=item: self._work_dialog(w), 'fd-mini'), False, False, 0)
            if item['decision'] in worklog.PENDING_DECISIONS:
                row.pack_end(make_button('Skip', lambda k=item['appointment']: self.app.schedule_action(k, 'skipped'),
                                         'fd-mini'), False, False, 0)
            study_ready = not item['routine'] or (
                item['routine'] == 'Focusdesk' and item['study_date'] <= dt.date.today().isoformat()
            )
            if not item['archived'] and status != 'Done' and not item.get('waiting_on') and not self.app.state and study_ready:
                if not history and not item['routine'] and (
                        item['decision'] not in worklog.PENDING_DECISIONS or (item.get('reminder_due') or 0) <= time.time()):
                    tomorrow = make_button('Tomorrow', lambda w=item: self._work_dialog(
                        w, plan=True, tomorrow=True), 'fd-mini')
                    tomorrow.set_tooltip_text('Set the first action and a reminder for tomorrow')
                    row.pack_end(tomorrow, False, False, 0)
                if item['decision'] in worklog.PENDING_DECISIONS:
                    key = item['appointment']
                    day = dt.datetime.fromtimestamp(item['reminder_due'] or item['planned']).date()
                    if day not in views:
                        views[day] = agenda.day_view(self.app.db, day, self.app.cfg, now)
                    source = views[day]
                    booked = next((r for r in source['rows'] if r['kind'] == 'focus'
                                   and agenda.event_key(r['event']) == key), None)
                    if booked:
                        ev = booked['event']
                        mins = booked['remaining_minutes']
                        if booked['movable']:
                            row.add(make_button('Move…', lambda e=ev, d=day: self.day_page.move(e, day=d), 'fd-mini'))
                        if self.app.is_starting_key(key):
                            btn = make_button('Starting…', lambda: None)
                            btn.set_sensitive(False)
                            row.add(btn)
                        elif booked['needs_review']:
                            row.add(make_button('Review', lambda rd=booked: self.day_page.review_occurrence(rd)))
                        elif mins and day == now.date():
                            row.add(make_button(f'Start · {mins} min', lambda e=ev, d=day, m=mins:
                                                self._act_on_focus_event(e, d, 'requested', minutes=m), 'fd-pill'))
                        elif not mins and now < booked['until']:
                            text.add(goal_ui.label(booked['booking_reason']))
                else:
                    row.pack_end(make_button('Continue', lambda w=item: self._resume(w), 'fd-pill'), False, False, 0)
            box.pack_start(row, False, False, 0)
        box.show_all()

    def _resume(self, item):
        self.start_course_work(item['task'], work_id=item['id'], minutes=self.selected_minutes)

    def _study_plan(self, now):
        plan = planning.build_plan(self.app.db, now=now, **planning.options_from_config(self.app.cfg))
        if plan['free_minutes'] < 10:
            window, notice = planning.manual_window(self.app.db, now, self.app.cfg)
            if notice:
                plan['break_notice'] = notice
                plan['manual_minutes'] = window['available_minutes'] if window else core.MAX_FOCUS_MINUTES
        return plan

    def _present_plan(self, raw_plan, now):
        today = now.date()
        last_day = today + dt.timedelta(days=planning._PLAN_DAYS - 1)
        appointments = planning.pending_appointments_by_work_day(
            self.app.db, today, last_day, self.app.cfg['minutes'], now=now
        )
        window, _ = planning.manual_window(self.app.db, now, self.app.cfg)
        return planning.present_plan(raw_plan, now=now, appointments=appointments, window=window)

    def _refresh_plan(self):
        if not self.app.state and self.plan_expand.get_expanded():
            now = dt.datetime.now()
            presented = self._present_plan(self._study_plan(now), now)
            planning_ui.render_plan(
                self.plan_box, presented, self._start_block,
                now=now, on_edit=self._edit_shortfall, on_open_booking=self._open_booking,
            )

    def _open_booking(self, booking):
        wid = booking.get('work_id')
        item = worklog.get(self.app.db, wid) if wid is not None else None
        if not item:
            self.refresh_all()
            self.feedback('Suggestions refreshed', 'This booking is no longer available.')
            return
        if booking.get('needs_review') or booking.get('decision') in ('held', 'missed'):
            self._work_dialog(item)
        else:
            self._reminder_dialog(item)

    def _edit_shortfall(self, kind, ident):
        if kind == 'work':
            item = worklog.get(self.app.db, ident)
            if item:
                self.tasks_page._task_dialog(item)
                return
        elif kind == 'assessment':
            item = next((a for a in academics.list_assessments(self.app.db) if a['id'] == ident), None)
            if item:
                self.courses_page._edit_assessment(item['course_id'], item)
                return
        self.refresh_all()
        self.feedback('Plan refreshed', 'This item is no longer available.')

    _SUGGESTION_GROUP_FIELDS = ('key', 'day', 'due_at', 'start_block', 'start_minutes', 'blocks')

    def _start_block(self, target):
        if self.app.state or self.app.starting:
            return
        now = dt.datetime.now()
        # Recompute the visible group, deadline and permitted duration at click time.
        raw_plan = self._study_plan(now)
        presented = self._present_plan(raw_plan, now)
        is_group = (
            isinstance(target, dict)
            and all(field in target for field in self._SUGGESTION_GROUP_FIELDS)
            and not target.get('is_future_reminder')
        )
        matched = (
            next((g for g in presented['today_groups'] if g['key'] == target['key']), None)
            if is_group else None
        )
        if (
            matched
            and not matched['is_future_reminder']
            and matched['start_minutes'] > 0
            and matched['day'] == target['day']
            and matched['due_at'] == target['due_at']
            and matched['start_minutes'] == target['start_minutes']
            and planning.same_interval(target['start_block'], matched['start_block'])
        ):
            self.app.start_next(candidate=matched['item'], minutes=matched['start_minutes'])
            return
        planning_ui.render_plan(
            self.plan_box, presented, self._start_block, now=now,
            on_edit=self._edit_shortfall, on_open_booking=self._open_booking,
        )
        self.feedback('Suggestions refreshed', 'The task, time or available duration changed. Choose again to start.')

    def _move_next_up(self, key, target):
        if self.app.state or self.app.starting or key == target:
            return False
        ready = {worklog.candidate_key(item) for item in
                 worklog.next_up(self.app.db, limit=None, ready_only=True,
                                 **planning.options_from_config(self.app.cfg))}
        keys = [worklog.candidate_key(item) for item in self._suggestion_candidates]
        keys = [item_key for item_key in keys if item_key in ready]
        if key not in keys or target not in keys:
            return False
        position = keys.index(target)
        keys.remove(key)
        keys.insert(position, key)
        worklog.set_next_up_order(self.app.db, keys)
        return True

    def _next_up_drag_handle(self, row, item, index, targets):
        key = worklog.candidate_key(item)
        handle = styled(Gtk.Button(label='⠿', valign=Gtk.Align.CENTER), 'fd-mini')
        handle.set_tooltip_text('Drag to reorder · Alt+Up / Alt+Down')
        handle.get_accessible().set_name(f'Reorder {item["title"]}')
        handle.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, targets, Gdk.DragAction.MOVE)
        row.drag_dest_set(Gtk.DestDefaults.MOTION | Gtk.DestDefaults.HIGHLIGHT,
                          targets, Gdk.DragAction.MOVE)

        def begin(_handle, _context):
            self._next_up_drag_key = key

        def end(_handle, _context):
            self._next_up_drag_key = None
            # The refresh replaces the GTK source and target widgets.
            GLib.idle_add(self._refresh_today_card)

        def drop(widget, context, _x, _y, timestamp):
            target = widget.drag_dest_find_target(context, None)
            if self._next_up_drag_key is None or target is None:
                return False
            widget.drag_get_data(context, target, timestamp)
            return True

        def receive(_row, context, _x, _y, _data, _info, timestamp):
            source = self._next_up_drag_key
            moved = source is not None and self._move_next_up(source, key)
            Gtk.drag_finish(context, moved, False, timestamp)

        def press(_handle, event):
            modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
            if modifiers != Gdk.ModifierType.MOD1_MASK:
                return False
            if event.keyval not in (Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_KP_Up, Gdk.KEY_KP_Down):
                return False
            offset = -1 if event.keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up) else 1
            adjacent = index + offset
            if 0 <= adjacent < len(self._suggestion_candidates):
                target = worklog.candidate_key(self._suggestion_candidates[adjacent])
                if self._move_next_up(key, target):
                    self._refresh_today_card()
            return True

        handle.connect('drag-begin', begin)
        handle.connect('drag-data-get', lambda _w, _c, data, _i, _t: data.set(data.get_target(), 8, b'move'))
        handle.connect('drag-end', end)
        handle.connect('key-press-event', press)
        row.connect('drag-drop', drop)
        row.connect('drag-data-received', receive)
        return handle

    def _unmarked_count(self, now_dt):
        db = self.app.db
        today = now_dt.date()
        stamp = now_dt.timestamp()
        gmtoff = time.localtime(stamp).tm_gmtoff
        data_version = db.execute('PRAGMA data_version').fetchone()[0]
        key = (db, db.total_changes, data_version, today, gmtoff)
        cached = self._unmarked_cache
        if cached is not None:
            cached_key, cached_stamp, next_end_ts, count = cached
            if cached_key == key and stamp >= cached_stamp and (next_end_ts is None or stamp < next_end_ts):
                return count
        count = len(academics.unmarked_classes(db, now_dt))
        next_end_ts = None
        courses = {c['id']: c for c in academics.all_courses(db, include_archived=False)}
        if courses:
            today_str = today.isoformat()
            for occ in academics.day_classes(db, today, now=now_dt, include_cancelled=False):
                course = courses.get(occ['course_id'])
                if not course or occ['attendance_status']:
                    continue
                if today_str < (course['start_day'] or course['created']):
                    continue
                if not occ.get('override_id') and course.get('end_day') and today_str > course['end_day']:
                    continue
                if occ['end_ts'] > stamp and (next_end_ts is None or occ['end_ts'] < next_end_ts):
                    next_end_ts = occ['end_ts']
        self._unmarked_cache = (key, stamp, next_end_ts, count)
        return count

    def _open_today_in_day(self):
        today = dt.date.today()
        if hasattr(self, 'day_page') and self.day_page.day != today:
            self.day_page.navigate((today - self.day_page.day).days)
        self.notebook.set_current_page(9)
        if hasattr(self, 'day_page'):
            self.day_page.refresh()

    def _open_today_tasks(self):
        if hasattr(self, 'tasks_page') and hasattr(self.tasks_page, 'show_today'):
            self.tasks_page.show_today()
        else:
            self.notebook.set_current_page(8)

    def _act_on_focus_event(self, event, day, decision, *, allow_review=False, minutes=None):
        if hasattr(self, 'day_page'):
            return self.day_page.act(event, decision, day=day, allow_review=allow_review, minutes=minutes)
        return False

    def _open_focus_work_details(self, wid):
        if not wid:
            return
        item = worklog.get(self.app.db, wid)
        if item and hasattr(self, 'tasks_page'):
            self.tasks_page._task_dialog(item)
        elif item:
            self._work_dialog(item)

    def _has_active_user_draft(self):
        if not hasattr(self, '_original_form'):
            return False
        fields = self.goal_entry.get_text(), self.first_entry.get_text()
        self._form_touched = (fields != self._original_form or
                              goal_ui.goal_id(self.goal_choice) != self._original_goal_id)
        return self._explicit_selection or self._form_touched

    def _render_focus_dashboard(self, dash, fw, notice, *, focus_key=None):
        self._featured_minutes = self.selected_minutes
        self.focus_date_label.set_text(dash['date_label'])
        self.focus_clock_label.set_text(dash['clock_label'])
        self.focus_summary_label.set_text(dash['summary_label'])
        self.focus_summary_label.set_tooltip_text(dash['summary_label'])

        controls = {}
        clear_children(self.focus_alert_box)
        alert_items = []
        has_draft = self._has_active_user_draft()
        feat = dash.get('featured')
        due_rows = dash.get('due_rows') or []
        self.focus_new_btn.show()
        review_rows = [r for r in dash['needs_review'] if r not in due_rows]
        if review_rows:
            count = len(review_rows)
            noun = 'reminder needs' if count == 1 else 'reminders need'
            bar = styled(Gtk.Box(spacing=8), 'fd-focus-alert')
            bar.pack_start(
                styled(Gtk.Label(label=f'{count} {noun} review', xalign=0, wrap=True), 'fd-goal-line'),
                True, True, 0,
            )
            def open_rev():
                if hasattr(self, 'day_page') and count == 1:
                    self.day_page.review_occurrence(review_rows[0])
                elif hasattr(self, 'day_page'):
                    self.day_page._open_review()
                else:
                    self._open_today_in_day()
            rev_btn = make_button('Review', open_rev, 'fd-mini')
            controls[('alert_review', None)] = rev_btn
            bar.pack_end(rev_btn, False, False, 0)
            alert_items.append(bar)

        prot = dash.get('protected_now')
        if prot and not due_rows:
            bar = styled(Gtk.Box(spacing=8), 'fd-dayline')
            description = (prot['label'] if prot['kind'] == 'travel' else
                           ' · '.join(dict.fromkeys((prot['label'], prot['title']))))
            bar.pack_start(
                styled(Gtk.Label(
                    label=f"Now · {description} until {prot['end_text']}",
                    xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                ), 'fd-muted'),
                True, True, 0,
            )
            day_btn = make_button('Full day', self._open_today_in_day, 'fd-mini')
            controls[('alert_day', None)] = day_btn
            bar.pack_end(day_btn, False, False, 0)
            alert_items.append(bar)

        for bar in alert_items:
            bar.show_all()
            self.focus_alert_box.pack_start(bar, False, False, 0)
        self.focus_alert_box.set_visible(bool(alert_items))

        card = self.focus_booking_box
        strip = self.focus_primary_box
        clear_children(card)
        clear_children(strip)
        is_current_booking = bool(due_rows)
        card.set_visible(is_current_booking)
        self.focus_split.set_visible(is_current_booking)
        self.focus_split.queue_resize()
        if due_rows and prot:
            name = prot['label'] if prot['kind'] == 'travel' else prot['title']
            card.add(goal_ui.label(f"Overlaps {name} · {prot['range_text']} · Move to start later"))
        day = dash['day']
        for row in due_rows:
            event, ident = row['event'], row['id']
            mins = row['remaining_minutes']
            key = agenda.event_key(event)
            status = 'Booked'
            if row['continued']:
                status = 'From yesterday'
            elif row['needs_review']:
                status = 'Reminder ' + event['appointment']['decision']
            time_left = f'{mins} min left' if mins else row['booking_reason']
            card.add(goal_ui.label(f"{status} {row['range_text']} · {time_left}", 'fd-muted'))
            title = styled(Gtk.Label(label=row['title'], xalign=0, wrap=True, max_width_chars=32, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                     lines=2, ellipsize=Pango.EllipsizeMode.END), 'fd-focus-title')
            title.set_tooltip_text(row['title'])
            card.add(title)
            action = (row.get('work') or {}).get('action')
            if action:
                card.add(goal_ui.label('Next · ' + action))
            if row.get('work') and row['work']['profile'] == 'closed':
                title.set_tooltip_text(row['title'] + ' · Closed work')
            actions = Gtk.Box(spacing=8)
            card.add(actions)
            if row['continued']:
                original = row['raw_start'].date()
                btn = make_button('Open original day', lambda d=original: self.day_page._jump_to_day(d))
                controls['original', ident] = btn
                actions.add(btn)
                continue
            starting = self.app.is_starting_key(key)
            if row['needs_review'] and not starting:
                btn = make_button('Review', lambda rd=row: self.day_page.review_occurrence(rd))
                controls['review', ident] = btn
                actions.add(btn)
            elif mins or starting:
                primary = len(due_rows) == 1 and not has_draft
                btn = make_button('Starting…' if starting else f'Start · {mins} min',
                                  lambda e=event, m=mins: self._act_on_focus_event(e, day, 'requested', minutes=m),
                                  'suggested-action' if primary else 'fd-options')
                btn.get_accessible().set_name(f"{btn.get_label()}, {row['title']}")
                btn.set_sensitive(not starting)
                controls['primary_start', ident] = btn
                actions.add(btn)
            if row['movable']:
                move = make_button('Move…', lambda e=event: self.day_page.move(e, day=day), 'fd-mini')
                controls['primary_move', ident] = move
                actions.add(move)
            actions.add(make_button('Skip', lambda e=event: self._act_on_focus_event(e, day, 'skipped'), 'fd-mini'))
            if mins and not row['needs_review'] and len(due_rows) == 1:
                options = [('Open Day', self._open_today_in_day)]
                if row.get('work_id'):
                    options.append(('Task details', lambda w=row['work_id']: self._open_focus_work_details(w)))
                more = academics_ui.action_menu('More', options, description=f"More actions for {row['title']}")
                controls['primary_more', ident] = more
                actions.add(more)
            actions.set_sensitive(not starting)
        if not due_rows and not prot and feat and feat['kind'] in ('ready_next', 'recovery'):
            cand = feat.get('candidate')
            if cand:
                mins, _ = worklog.suggestion_fit(cand, fw, self.selected_minutes, dash['now'])
                verb = 'Next Up'
                callback = lambda: self.app.start_next(candidate=cand, minutes=self.selected_minutes)
            else:
                wid = feat['work_id']
                mins = self.selected_minutes
                verb = 'Resume' if self.app.recovered_id == wid else 'Continue'
                callback = lambda: self.app.start(overrides={'work_id': wid, 'minutes': mins})
            if mins:
                label = Gtk.Label(label=f"{verb} · {feat['title']}", xalign=0, ellipsize=Pango.EllipsizeMode.END)
                label.set_tooltip_text(feat['title'])
                strip.pack_start(label, True, True, 0)
                btn = make_button(f'Start · {mins} min', callback, 'fd-mini')
                controls['primary_start', feat['key']] = btn
                strip.add(btn)
                if not cand:
                    def dismiss():
                        self._dismissed_resume = wid
                        self.app.dismiss_recovery()
                    dismiss_btn = make_button('Dismiss', dismiss, 'fd-plain')
                    controls['primary_dismiss', feat['key']] = dismiss_btn
                    strip.add(dismiss_btn)
        strip.set_visible(bool(strip.get_children()))
        for child in card.get_children() + strip.get_children():
            child.show_all()
        # One filled primary button: current booking if eligible and form untouched, otherwise manual Start.
        booking_is_primary = bool(is_current_booking and not has_draft)
        start_ctx = self.start_btn.get_style_context()
        if booking_is_primary:
            start_ctx.remove_class('suggested-action')
            start_ctx.add_class('fd-options')
        else:
            start_ctx.remove_class('fd-options')
            start_ctx.add_class('suggested-action')

        # Later today card: next two real commitments of any kind, Full day, All today's tasks.
        clear_children(self.focus_later_box)
        later_head = Gtk.Box(spacing=8)
        later_title = 'Later today'
        later_head.pack_start(styled(Gtk.Label(label=later_title, xalign=0, wrap=True), 'fd-section'), True, True, 0)
        full_day_btn = make_button('Full day', self._open_today_in_day, 'fd-mini')
        controls[('later_full_day', None)] = full_day_btn
        later_head.pack_end(full_day_btn, False, False, 0)
        self.focus_later_box.pack_start(later_head, False, False, 0)

        later_rows = dash.get('later_rows') or []
        if later_rows:
            for lr in later_rows:
                row = styled(Gtk.Box(spacing=10), 'fd-focus-later-row')
                time_lbl = styled(Gtk.Label(label=lr['range_text'], xalign=0), 'fd-focus-clock')
                time_lbl.set_size_request(96, -1)
                row.pack_start(time_lbl, False, False, 0)
                desc = lr['title']
                if lr['kind'] == 'focus':
                    desc += f" · {lr['label']}"
                elif lr['kind'] in ('class', 'fixed', 'break') and lr['label'] != lr['title']:
                    desc += f" · {lr['label']}"
                if lr.get('boundary_notes'):
                    desc += ' · ' + ', '.join(lr['boundary_notes'])
                if lr.get('conflict'):
                    desc += ' · Overlap'
                row.pack_start(
                    styled(Gtk.Label(
                        label=desc, xalign=0, wrap=True,
                        wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48,
                    ), 'fd-badge-warn' if lr.get('conflict') else 'fd-muted'),
                    True, True, 0,
                )
                self.focus_later_box.pack_start(row, False, False, 0)
        else:
            empty_txt = 'No more bookings today.'
            self.focus_later_box.pack_start(styled(Gtk.Label(label=empty_txt, xalign=0), 'fd-muted'), False, False, 0)

        later_foot = Gtk.Box(spacing=8)
        if dash.get('more_count'):
            more_lbl = styled(Gtk.Label(label=f"{dash['more_count']} more", xalign=0), 'fd-muted')
            later_foot.pack_start(more_lbl, True, True, 0)
        all_tasks_btn = make_button("All today's tasks", self._open_today_tasks, 'fd-mini')
        controls[('later_all_tasks', None)] = all_tasks_btn
        later_foot.pack_end(all_tasks_btn, False, False, 0)
        self.focus_later_box.pack_start(later_foot, False, False, 0)
        self.focus_later_box.show_all()
        full_day_btn.set_visible(not prot or bool(due_rows))
        all_tasks_btn.set_visible(('primary_tasks', None) not in controls)
        later_foot.set_visible(bool(dash.get('more_count') or all_tasks_btn.get_visible()))

        self._focus_controls = controls
        if focus_key and focus_key not in controls:
            move_key = ('primary_move', focus_key[1])
            if move_key in controls:
                focus_key = move_key
        if focus_key is not None and focus_key in controls:
            btn = controls[focus_key]
            if btn.get_visible() and btn.get_sensitive():
                btn.grab_focus()

    def _refresh_today_card(self):
        if self._next_up_drag_key is not None:
            return
        gid = goal_ui.goal_id(self.goal_choice)
        if not self.selected_work and gid:
            selected = goals.get(self.app.db, gid)
            if not selected or not goals.current(selected, dt.date.today()):
                gid = None
        self._filling_form = True
        goal_ui.choices(self.goal_choice, self.app.db, gid)
        self._filling_form = False
        focused = self.get_focus()
        previous_controls = getattr(self, '_next_up_controls', {})
        focus_key = next((key for key, button in previous_controls.items() if button == focused), None)
        previous_focus_controls = getattr(self, '_focus_controls', {})
        dash_focus_key = next((key for key, button in previous_focus_controls.items() if button == focused), None)
        clear_children(self.next_up_box)
        self._suggestion_buttons = []
        self._suggestion_candidates = []
        self._next_up_controls = {}
        clear_children(self.class_banner)
        self.class_banner.hide()
        day_items = None
        if not self.app.state:
            now_dt = dt.datetime.now()
            view = agenda.day_view(self.app.db, now_dt.date(), self.app.cfg, now_dt, self.app.state,
                                   include_deadlines=False)
            fw, notice = planning.manual_window(self.app.db, now_dt, self.app.cfg, view=view)
            queue = worklog.next_up(self.app.db, now=now_dt, limit=None, ready_only=True,
                                    **planning.options_from_config(self.app.cfg))
            dash = agenda.focus_dashboard_view(
                self.app.db, self.app.cfg, now=now_dt, state=self.app.state,
                recovered_id=self.app.recovered_id,
                resume_id=self.app.resume_id if self.app.resume_id != self._dismissed_resume else None,
                ready_queue=queue, view=view, future_limit=2,
            )
            unmarked_count = self._unmarked_count(now_dt)
            self._break_notice = notice
            parts = [notice] if notice else []
            fit_mins = None
            open_info = dash.get('open_until')
            if dash['protected_now'] or dash['current_bookings']:
                parts = []
            elif open_info and not notice:
                boundary = open_info.get('boundary')
                if boundary:
                    b_label = boundary.get('label') or boundary.get('title') or 'Next commitment'
                    if b_label == 'Leave for class':
                        parts.append(f"Class travel in {open_info['minutes']} min")
                    elif open_info['minutes'] >= 10:
                        parts.append(f"Open until {open_info['end_text']} · {b_label}")
                        if fw and 10 <= fw['suggested_minutes'] < core.MAX_FOCUS_MINUTES:
                            fit_mins = fw['suggested_minutes']
                    else:
                        parts.append(f"{b_label} in {open_info['minutes']} min")
            if parts or unmarked_count:
                if parts:
                    self.class_banner.pack_start(goal_ui.label('   ·   '.join(parts), 'fd-goal-line'), True, True, 0)
                if unmarked_count:
                    caption = f"{unmarked_count} unmarked class{'es' if unmarked_count != 1 else ''}"
                    review = make_button(caption, self.timetable_page.review_unmarked, 'fd-mini')
                    self.class_banner.pack_start(review, False, False, 0)
                elif fw and not fw.get('in_booking') and (fw.get('in_class') or fw.get('boundary') == 'class'):
                    self.class_banner.pack_end(make_button('Open Classes', lambda: self.notebook.set_current_page(6),
                                                            'fd-mini'), False, False, 0)
                if fit_mins is not None:
                    self.class_banner.pack_end(
                        make_button(f'Use {fit_mins} min', lambda m=fit_mins: self._apply_temporary_fit(m), 'fd-mini'),
                        False, False, 0,
                    )
                for child in self.class_banner.get_children():
                    child.show_all()
                self.class_banner.show()
            self._suggestion_window = fw
            self._focus_dashboard = dash
            self._next_change_at = (dash.get('snapshot') or {}).get('next_change_at')
            self._render_focus_dashboard(dash, fw, notice, focus_key=dash_focus_key)
            self._sync_booking_conflict_row()
            candidates = queue[:3]
            urgent = next((item for item in queue[3:] if item['urgency'] == 'high'), None)
            if urgent:
                alert = Gtk.Box(spacing=8)
                alert.pack_start(goal_ui.label(f"{urgent['title']} · {urgent['subtitle']}", 'fd-badge-focus'),
                                 True, True, 0)
                alert.add(make_button('View', lambda: self._edit_shortfall(
                    'work' if urgent['work_id'] else 'assessment',
                    urgent['work_id'] or urgent['assessment_id']), 'fd-mini'))
                self.next_up_box.add(alert)
            self.queue_expand.set_label(f'Next Up · {len(candidates)}')
            self.queue_expand.set_visible(bool(candidates))
            self.queue_expand.set_tooltip_text('Start the first suggestion · Ctrl+Shift+Enter')
            if candidates:
                targets = [Gtk.TargetEntry.new('application/x-focusdesk-next-up', 0, 0)]
                for index, item in enumerate(candidates):
                    key = worklog.candidate_key(item)
                    row = styled(Gtk.Box(spacing=8), 'fd-row')
                    if len(candidates) > 1:
                        handle = self._next_up_drag_handle(row, item, index, targets)
                        self._next_up_controls[('reorder', key)] = handle
                        row.pack_start(handle, False, False, 0)
                    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    text.pack_start(
                        styled(Gtk.Label(label=item['title'], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48), 'fd-goal-line'),
                        False, False, 0,
                    )
                    if item.get('subtitle'):
                        sub_cls = 'fd-badge-focus' if item.get('urgency') == 'high' else 'fd-muted'
                        text.pack_start(
                            styled(Gtk.Label(label=item['subtitle'], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48), sub_cls),
                            False, False, 0,
                        )
                    row.pack_start(text, True, True, 0)
                    start_cls = 'fd-pill-active' if index == 0 else 'fd-plain'
                    button = make_button('Start', lambda it=item: self.app.start_next(
                        candidate=it, minutes=self.selected_minutes), start_cls)
                    button.set_no_show_all(True)
                    button._fit_reason = goal_ui.label('', 'fd-muted')
                    button._fit_reason.set_no_show_all(True)
                    text.pack_start(button._fit_reason, False, False, 0)
                    self._suggestion_buttons.append(button)
                    self._suggestion_candidates.append(item)
                    self._next_up_controls[('start', key)] = button
                    row.pack_end(button, False, False, 0)
                    if item.get('resource'):
                        open_button = make_button('Open', lambda r=item['resource']: self._open_uri(r), 'fd-mini')
                        self._next_up_controls[('open', key)] = open_button
                        row.pack_end(open_button, False, False, 0)
                    self.next_up_box.pack_start(row, False, False, 0)
                self._sync_suggestion_buttons()
            day_items = [w for w in worklog.list_work(
                self.app.db, int(dt.datetime.combine(now_dt.date(), dt.time.min).timestamp()),
                today=now_dt.date().isoformat()) if not w['archived']]
        self.next_up_box.show_all()
        if focus_key is not None:
            button = self._next_up_controls.get(focus_key)
            if button is None or not button.get_visible() or not button.get_sensitive():
                button = self.queue_expand if self.queue_expand.get_visible() else self.goal_entry
            button.grab_focus()
        self._refresh_plan()
        clear_children(self.waiting_list_box)
        waiting_items = worklog.list_waiting(self.app.db) if not self.app.state else []
        if waiting_items:
            self.waiting_expand.set_label(f'Waiting on ({len(waiting_items)})')
            for item in waiting_items:
                row = styled(Gtk.Box(spacing=8), 'fd-row')
                text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                text.pack_start(
                    styled(Gtk.Label(label=item['task'], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48), 'fd-goal-line'),
                    False, False, 0,
                )
                text.pack_start(
                    styled(Gtk.Label(label=f"Waiting on · {item['waiting_on']}", xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48), 'fd-muted'),
                    False, False, 0,
                )
                row.pack_start(text, True, True, 0)
                row.pack_end(make_button('Edit', lambda w=item['id']: self._prompt_waiting_on(w), 'fd-mini'),
                             False, False, 0)
                row.pack_end(make_button('Unblock & select', lambda wid=item['id']: self._unblock_work(
                    wid, select=True), 'fd-mini'), False, False, 0)
                self.waiting_list_box.pack_start(row, False, False, 0)
            self.waiting_list_box.show_all()
            self.waiting_expand.set_visible(True)
        else:
            self.waiting_expand.set_expanded(False)
            self.waiting_expand.set_visible(False)
        if day_items is not None:
            items = list(day_items)
        else:
            start = int(dt.datetime.combine(dt.date.today(), dt.time.min).timestamp())
            items = [w for w in worklog.list_work(self.app.db, start, today=dt.date.today().isoformat())
                     if not w['archived']]
        done = sum(w['outcome'] == 'Done' for w in items)
        self.log_expand.set_label(f'Today’s log · {done} done' if done else 'Today’s log')
        items.sort(key=lambda i: i['decision'] not in worklog.PENDING_DECISIONS)
        pending_items = [i for i in items if i['decision'] in worklog.PENDING_DECISIONS]
        logged_items = [i for i in items if i['decision'] not in worklog.PENDING_DECISIONS]
        clear_children(self.today_slot_box)
        if items:
            for heading, group in [('Unresolved plans', pending_items), ('Actual work', logged_items)]:
                self.today_slot_box.add(styled(Gtk.Label(label=heading, xalign=0), 'fd-section'))
                rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                self._render_work(rows, group, view=view if day_items is not None else None)
                self.today_slot_box.add(rows)
        else:
            empty = styled(Gtk.Label(label='Your first result will appear here.', xalign=0), 'fd-muted')
            self.today_slot_box.pack_start(empty, False, False, 0)
        self.today_slot_box.show_all()
        if pending_items:
            held = any(w['decision'] == 'held' for w in items)
            self.log_expand.set_label('Today’s log · Held reminders' if held else 'Today’s log · Reminders')

    # ------------------------------------------------------------------
    # Rules & Schedule Tab
    # ------------------------------------------------------------------
    def _refresh_open_apps(self):
        desktop = self.app.desktop
        ids = {w['app'] for w in getattr(desktop, 'windows', {}).values() if w.get('app')}
        if desktop and desktop.app:
            ids.add(desktop.app)
        rows = sorted((a, matches(a, self.app.cfg['blocked_apps']), matches(a, self.app.cfg['allowed_apps']))
                      for a in ids if not is_focusdesk(a))
        if rows == self._app_rules:
            return
        self._app_rules = rows
        clear_children(self.open_apps)
        if not rows:
            self.open_apps.add(Gtk.Label(label='Open an app to see it here, or enter its ID below.', xalign=0))
        for app_id, blocked, allowed in rows:
            row = styled(Gtk.Box(spacing=6), 'fd-row')
            name = friendly_app(app_id)
            label = name if name == app_id else f'{name}  ·  {app_id}'
            row.pack_start(Gtk.Label(label=label, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR), True, True, 0)
            for key, selected, caption in (
                ('blocked_apps', blocked, '✓ Blocked in Research' if blocked else 'Block in Research'),
                ('allowed_apps', allowed, '✓ Allowed in Closed' if allowed else 'Allow in Closed'),
            ):
                btn = make_button(caption, lambda k=key, a=app_id, remove=selected:
                                  self.app.modify_list_rule(k, a, remove=remove), 'fd-pill')
                if selected:
                    btn.get_style_context().add_class('fd-pill-active')
                btn.set_tooltip_text(('Remove rule for ' if selected else 'Add rule for ') + app_id)
                row.pack_start(btn, False, False, 0)
            self.open_apps.pack_start(row, False, False, 0)
        self.open_apps.show_all()

    def _sync_theme(self):
        if not hasattr(self, 'theme_buttons'):
            return
        choice = core.normalize_theme(self.app.cfg.get('theme'))
        dark = resolve_dark(choice, _style_settings)
        self._syncing_theme = True
        try:
            btn = self.theme_buttons.get(choice, self.theme_buttons['system'])
            if not btn.get_active():
                btn.set_active(True)
            for key, opt in self.theme_buttons.items():
                ctx = opt.get_style_context()
                if key == choice:
                    ctx.add_class('fd-pill-active')
                else:
                    ctx.remove_class('fd-pill-active')
            if choice == 'system':
                self.theme_status_label.set_text('Currently dark' if dark else 'Currently light')
                self.theme_status_label.show()
            else:
                self.theme_status_label.set_text('')
                self.theme_status_label.hide()
        finally:
            self._syncing_theme = False

    def _on_theme_toggled(self, choice, btn):
        if self._syncing_theme or not btn.get_active():
            return
        if choice == core.normalize_theme(self.app.cfg.get('theme')):
            self.theme_error_label.set_text('')
            self.theme_error_label.hide()
            self._sync_theme()
            return
        saved = self.app.update_config(lambda d: d.update(theme=choice))
        if saved:
            self.theme_error_label.set_text('')
            self.theme_error_label.hide()
            self._sync_theme()
        else:
            reason = getattr(self.app, 'last_config_error', '') or 'Check settings.json and try again.'
            self.app.style()
            self._sync_theme()
            self.theme_error_label.set_text(f'Could not save theme: {reason}')
            self.theme_error_label.show()

    def _refresh_rules(self):
        self._sync_theme()
        self._sync_meals()
        self._refresh_open_apps()
        focused = self.get_focus()
        editing = next((key for key, entry in getattr(self, '_rule_entries', {}).items()
                        if entry is focused), None)
        if editing:
            cursor, bounds = focused.get_position(), focused.get_selection_bounds()
        self._rule_drafts = {key: entry.get_text() for key, entry in getattr(self, '_rule_entries', {}).items()}
        self._rule_entries = {}
        clear_children(self.rules_lists_box)
        sections = [
            ('blocked_sites', 'Research · blocked sites', 'Blocked in connected browsers during focus.', 'domain.com'),
            ('allowed_sites', 'Closed work · allowed sites', 'Only these domains and subdomains remain accessible in Closed work.', 'arxiv.org'),
            ('blocked_apps', 'Research · blocked apps', 'App IDs automatically minimized during Research mode.', 'app-id'),
            ('allowed_apps', 'Closed work · allowed apps', 'Only these app IDs stay visible during Closed work.', 'app-id'),
            ('excluded_sites', 'Privacy · excluded sites', 'Hostnames omitted from your local activity timeline.', 'domain.com'),
        ]
        for key, title, subtitle, placeholder in sections:
            card = self._make_rule_editor(key, title, subtitle, placeholder)
            self.rules_lists_box.pack_start(card, False, False, 0)

        # Read-only display of root-owned system domains
        sys_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sys_card.get_style_context().add_class('fd-card')
        sys_head = Gtk.Label(label='System blocks · /etc/focusdesk/domains', xalign=0)
        sys_head.get_style_context().add_class('fd-section')
        sys_card.pack_start(sys_head, False, False, 0)
        domains = system_domains()
        sys_text = ', '.join(domains) if domains else 'No active system domains (run sudoedit /etc/focusdesk/domains to add)'
        sys_lbl = Gtk.Label(label=sys_text, xalign=0, wrap=True, selectable=True)
        sys_lbl.get_style_context().add_class('fd-muted')
        sys_card.pack_start(sys_lbl, False, False, 0)
        self.rules_lists_box.pack_start(sys_card, False, False, 0)
        self.rules_lists_box.show_all()
        if editing:
            entry = self._rule_entries[editing]
            entry.grab_focus()
            if bounds:
                entry.select_region(*(bounds[::-1] if cursor == bounds[0] else bounds))
            else:
                entry.set_position(cursor)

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
            mode = 'Auto' if slot.get('automatic', True) else 'Remind'
            row.pack_end(make_button(mode, lambda i=idx: self._toggle_automatic(i), 'fd-mini'), False, False, 0)
            toggle_lbl = 'Disable' if enabled else 'Enable'
            row.pack_end(make_button(toggle_lbl, lambda i=idx: self._toggle_schedule_slot(i), 'fd-mini'), False, False, 0)
            self.schedule_list_box.pack_start(row, False, False, 0)
        self.schedule_list_box.show_all()
        # An unrelated schedule or rule edit must not discard pending preferences.
        previous = getattr(self, '_preference_values', {})
        controls = {
            'idle_minutes': self.idle_spin, 'daily_goal_minutes': self.daily_goal_spin,
            'stop_cooldown_seconds': self.cooldown_spin, 'halfway_nudge': self.halfway_chk,
            'winddown_nudge': self.winddown_chk, 'drift_alerts': self.drift_chk,
            'focus_overlays': self.overlay_chk, 'quiet_popups': self.quiet_chk,
            'hide_on_focus_start': self.hide_on_focus_chk,
            'minimize_browsers_in_closed': self.minimize_browsers_chk,
            'class_reminder_minutes': self.class_remind_spin, 'pause_auto_during_classes': self.class_pause_chk,
        }
        self._preference_values = {}
        for key, control in controls.items():
            saved = self.app.cfg.get(key, core.BASE[key])
            self._preference_values[key] = saved
            if isinstance(control, Gtk.SpinButton):
                if key not in previous or control.get_value_as_int() == previous[key]:
                    control.set_value(saved)
            elif key not in previous or control.get_active() == previous[key]:
                control.set_active(saved)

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
            rm.get_accessible().set_name(f'Remove {item}')
            rm.set_tooltip_text(f'Remove {item}')
            chip.pack_end(rm, False, False, 0)
            flow.add(chip)
            chip.get_parent().set_can_focus(False)
        if not items:
            none_lbl = Gtk.Label(label='None configured', xalign=0)
            none_lbl.get_style_context().add_class('fd-muted')
            card.pack_start(none_lbl, False, False, 0)
        else:
            card.pack_start(flow, False, False, 0)

        add_row = Gtk.Box(spacing=6)
        entry = Gtk.Entry(placeholder_text=placeholder)
        entry.get_accessible().set_name(title)
        entry.set_text(self._rule_drafts.get(key, ''))
        self._rule_entries[key] = entry

        def do_add(*_):
            val = entry.get_text().strip()
            if val:
                if 'sites' in key:
                    val = val.lower().removeprefix('https://').removeprefix('http://').split('/')[0]
                if self.app.modify_list_rule(key, val, remove=False):
                    self._rule_entries[key].set_text('')

        entry.connect('activate', do_add)
        add_row.pack_start(entry, True, True, 0)
        add_row.pack_end(make_button('Add', do_add, 'fd-mini'), False, False, 0)
        card.pack_start(add_row, False, False, 0)
        return card

    def _add_schedule_slot(self):
        days = [i for i, chk in enumerate(self.sched_day_checks) if chk.get_active()]
        if not days:
            self.feedback('Select days', 'Pick at least one weekday for the recurring schedule.')
            return
        raw_time = self.sched_time_entry.get_text().strip()
        try:
            norm_time = dt.datetime.strptime(raw_time, '%H:%M').strftime('%H:%M')
        except ValueError:
            self.feedback('Invalid time', 'Enter time in 24-hour HH:MM format, e.g. 09:30.')
            return
        prof = self.sched_prof_combo.get_active_text() or 'research'
        task = self.sched_task_entry.get_text().strip() or self.app.cfg['task']
        slot = {'days': days, 'time': norm_time, 'profile': prof, 'task': task, 'enabled': True}
        slot.update(automatic=self.sched_auto.get_active(), action=self.sched_action.get_text().strip(),
                    resource=self.sched_resource.get_text().strip())
        if slot['resource']:
            try:
                worklog.resource_uri(slot['resource'])
            except (ValueError, OSError) as exc:
                self.feedback('Check pinned work', str(exc))
                return
        if any(slot_identifier(s) == slot_identifier(slot) for s in self.app.cfg['schedule']):
            self.feedback('Already scheduled', 'Choose a different time or task.')
            return
        def append_slot(data):
            if any(slot_identifier(s) == slot_identifier(slot) for s in data['schedule']):
                raise ValueError('This time and task are already scheduled.')
            data['schedule'].append(slot)

        if not self.app.update_config(append_slot):
            return
        self.sched_action.set_text('')
        self.sched_resource.set_text('')
        self.sched_task_entry.set_text('')
        self.sched_auto.set_active(False)

    def _remove_schedule_slot(self, idx):
        old = self.app.cfg['schedule'][:]
        if self._edit_schedule(idx, lambda slots: slots.pop(idx)):
            after = self.app.cfg['schedule'][:]
            def restore():
                if core.config(self.app.conf_dir)['schedule'] != after:
                    return False
                return self.app.update_config(lambda data: data.update(schedule=old))
            self.offer_undo('Schedule removed', restore)

    def _edit_schedule(self, idx, edit):
        expected = self.app.cfg['schedule']
        if not 0 <= idx < len(expected):
            return False

        def apply(data):
            if data['schedule'] != expected:
                raise ValueError('Schedule changed. Review the latest times and try again.')
            edit(data['schedule'])

        return self.app.update_config(apply)

    def _toggle_automatic(self, idx):
        def toggle(slots):
            slots[idx]['automatic'] = not slots[idx].get('automatic', True)
        self._edit_schedule(idx, toggle)

    def _toggle_schedule_slot(self, idx):
        def toggle(slots):
            slots[idx]['enabled'] = not slots[idx].get('enabled', True)
        self._edit_schedule(idx, toggle)

    def _meal_values(self):
        return {name: [a.get_text(), b.get_text()] if on.get_active() else None
                for name, (on, a, b) in self.meal_controls.items()}

    def _sync_meals(self):
        self.meal_shortcuts.set_visible(not self.app.cfg.get('routine'))
        current = self._meal_values()
        settings = self.app.cfg.get('meals', core.BASE['meals'])
        for name, (on, a, b) in self.meal_controls.items():
            if name in self._saved_meals and current[name] != self._saved_meals[name]:
                continue
            span = settings[name]
            on.set_active(bool(span))
            a.set_sensitive(bool(span))
            b.set_sensitive(bool(span))
            if span:
                a.set_text(span[0])
                b.set_text(span[1])
        self._saved_meals = settings.copy()

    def _save_behavior_settings(self):
        meals = self.app.cfg['meals'] if self.app.cfg.get('routine') else self._meal_values()
        try:
            academics.meal_windows(meals)
        except ValueError as exc:
            self.feedback('Check break times', str(exc))
            return
        idle_val = self.idle_spin.get_value_as_int()
        goal_val = self.daily_goal_spin.get_value_as_int()
        cool_val = self.cooldown_spin.get_value_as_int()
        half = self.halfway_chk.get_active()
        wind = self.winddown_chk.get_active()
        drift = self.drift_chk.get_active()
        old_idle = self.app.cfg.get('idle_minutes', 3)
        saved = self.app.update_config(
            lambda d: d.update(
                meals=meals, idle_minutes=idle_val,
                daily_goal_minutes=goal_val,
                stop_cooldown_seconds=cool_val,
                halfway_nudge=half,
                winddown_nudge=wind,
                drift_alerts=drift,
                quiet_popups=self.quiet_chk.get_active(),
                focus_overlays=self.overlay_chk.get_active(),
                hide_on_focus_start=self.hide_on_focus_chk.get_active(),
                minimize_browsers_in_closed=self.minimize_browsers_chk.get_active(),
                class_reminder_minutes=self.class_remind_spin.get_value_as_int(),
                pause_auto_during_classes=self.class_pause_chk.get_active(),
            )
        )
        if not saved:
            self.feedback('Could not save preferences', 'Check the settings error and try again.')
            return
        if idle_val != old_idle:
            self.app.reconnect_desktop()
        self.feedback('Saved', 'Your reminder preferences are up to date.', duration=4)

    def _open_settings_json(self):
        editor = Gio.AppInfo.get_default_for_type('text/plain', False)
        if editor:
            editor.launch([Gio.File.new_for_path(str(self.app.conf_dir / 'settings.json'))], None)
        else:
            self.feedback('Open settings file', str(self.app.conf_dir / 'settings.json'))

    # ------------------------------------------------------------------
    # Insights Tab
    # ------------------------------------------------------------------
    def _refresh_study(self):
        clear_children(self.study_box)
        entries = study.days(self.app.db)
        now = int(time.time())
        self._next_deadline = min((d['deadline'] for d in entries if d['deadline'] > now), default=None)
        pending = sum(d['deadline'] <= now and not d['outcome'] for d in entries)
        title = 'Compare study days'
        if pending:
            title += f'   ·   {pending} awaiting review'
        self.study_expand.set_label(title)
        header = Gtk.Box(spacing=12)
        description = Gtk.Label(label='Compare similar work with your usual routine and with Focusdesk.',
                                xalign=0, wrap=True, max_width_chars=50)
        header.pack_start(description, True, True, 0)
        header.pack_end(make_button('Plan two days', self._plan_study, 'suggested-action'), False, False, 0)
        self.study_box.pack_start(header, False, False, 0)

        totals = study.compare(entries, now)
        if totals[study.ROUTINES[0]]['days']:
            grid = Gtk.Grid(column_spacing=16, row_spacing=6, column_homogeneous=True)
            for index, routine in enumerate(study.ROUTINES, start=1):
                values = totals[routine]
                delay = '—' if not values['starts'] else (
                    f"{values['median_delay']:g} min · {values['starts']}/{values['days']} days"
                )
                interruptions = '—' if not values['interruption_reports'] else (
                    f"{values['interruptions']} total · {values['interruption_reports']}/{values['days']} days"
                )
                cells = [
                    ('All study pairs', routine),
                    ('Done on time', f"{values['on_time']} of {values['days']}"),
                    ('Finished later', values['late']),
                    ('Didn’t start', values['missed']),
                    ('Unreported', values['unknown']),
                    ('Median start delay', delay),
                    ('Unwanted interruptions', interruptions),
                ]
                for row, (label, value) in enumerate(cells):
                    if index == 1:
                        grid.attach(Gtk.Label(label=label, xalign=0, wrap=True), 0, row, 1, 1)
                    cell = Gtk.Label(label=str(value), xalign=0, wrap=True)
                    if row < 2:
                        cell.get_style_context().add_class('fd-section')
                    grid.attach(cell, index, row, 1, 1)
            self.study_box.pack_start(grid, False, False, 0)
        if entries:
            note = 'All pairs · Both deadlines must pass before a pair counts.'
            if any(stats['unknown'] for stats in totals.values()):
                note += ' Missing reports can change the comparison.'
            info = Gtk.Label(label=note, xalign=0, wrap=True)
            info.get_style_context().add_class('fd-muted')
            self.study_box.pack_start(info, False, False, 0)

        for entry in entries:
            row = Gtk.Box(spacing=8)
            row.get_style_context().add_class('fd-row')
            start = dt.datetime.fromtimestamp(entry['planned']).strftime('%a %d %b · %H:%M')
            end = dt.datetime.fromtimestamp(entry['deadline']).strftime('%H:%M')
            label = f"{start}–{end}   ·   {entry['routine']}\n{entry['task']}"
            context = [entry['course_code'] or entry['course_name'], entry['goal_name'], entry['action'], entry['note']]
            if any(context):
                label += '\n' + ' · '.join(x for x in context if x)
            row.pack_start(Gtk.Label(label=label, xalign=0, wrap=True, max_width_chars=44), True, True, 0)
            if entry['deadline'] <= now:
                button = make_button(entry['outcome'] or 'Report result', lambda d=entry: self._report_study(d))
                button.set_tooltip_text('Review or correct the result at the deadline')
                row.pack_end(button, False, False, 0)
            else:
                row.pack_end(make_button('Work details', lambda d=entry: self.edit_work(d['work_id'])), False, False, 0)
            self.study_box.pack_start(row, False, False, 0)
        self.study_box.show_all()

    def _study_dialog(self, title, intro, fields, save):
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dialog.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class('suggested-action')
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        area.set_border_width(16)
        area.pack_start(Gtk.Label(label=intro, wrap=True, xalign=0, max_width_chars=52), False, False, 0)
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        for row, (label, widget) in enumerate(fields):
            grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
            widget.set_hexpand(True)
            grid.attach(widget, 1, row, 1, 1)
        area.pack_start(grid, False, False, 0)
        error = Gtk.Label(xalign=0, wrap=True, max_width_chars=52)
        area.pack_start(error, False, False, 0)
        academics_ui.wrap_dialog_content(dialog, area)
        dialog.show_all()
        try:
            while dialog.run() == Gtk.ResponseType.OK:
                try:
                    save()
                except ValueError as exc:
                    error.set_text(str(exc))
                    continue
                self.refresh_all()
                break
        finally:
            dialog.destroy()

    def _plan_study(self):
        dates = [DatePicker((dt.date.today() + dt.timedelta(days=n)).isoformat()) for n in (1, 2)]
        tasks = [Gtk.Entry(placeholder_text='One concrete result', max_length=180) for _ in dates]
        clock = TimePicker('09:30')
        duration = Gtk.SpinButton.new_with_range(1, 1440, 1)
        duration.set_value(90)
        fields = [
            ('First date', dates[0]), ('First result', tasks[0]),
            ('Second date', dates[1]), ('Second result', tasks[1]),
            ('Start time on both days', clock), ('Minutes available', duration),
        ]

        details = Gtk.Expander(label='First steps, resources and day notes')
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        details.add(grid)
        contexts = []
        for col, title in enumerate(('First day', 'Second day')):
            action = Gtk.Entry(placeholder_text='First step')
            resource = Gtk.Entry(placeholder_text='Folder or link')
            note = Gtk.Entry(placeholder_text='Day context', max_length=study.MAX_NOTE_LENGTH)
            course, goal = Gtk.ComboBoxText(), Gtk.ComboBoxText()
            academics_ui.course_choices(course, self.app.db)
            goal_ui.choices(goal, self.app.db, None)
            for row, widget in enumerate((Gtk.Label(label=title), action, resource, course, goal, note)):
                widget.set_hexpand(True)
                grid.attach(widget, col, row, 1, 1)
            contexts.append((action, resource, course, goal, note))
        fields.append(('', details))

        def save():
            values = [dict(action=a.get_text(), resource=r.get_text(), note=n.get_text(),
                           course_id=academics_ui.selected_course_id(c), goal_id=goal_ui.goal_id(g))
                      for a, r, c, g, n in contexts]
            study.plan_pair(self.app.db, [w.get_text().strip() for w in dates],
                            [w.get_text() for w in tasks], clock.get_text().strip(),
                            duration.get_value_as_int(), self.app.cfg['profile'], contexts=values)

        self._study_dialog(
            'Plan two study days',
            'Choose two similar tasks. After you save, one day is randomly assigned a Focusdesk reminder. '
            'Use your usual routine on the other day. Existing schedules stay on both days.',
            fields, save,
        )

    def _report_study(self, entry):
        outcome = Gtk.ComboBoxText()
        outcome.append_text('Unreported')
        for label in study.OUTCOMES:
            outcome.append_text(label)
        outcome.set_active(study.OUTCOMES.index(entry['outcome']) + 1 if entry['outcome'] else 0)
        delay = Gtk.Entry(placeholder_text='Minutes, optional')
        interruptions = Gtk.Entry(placeholder_text='Count, optional')
        if entry['delay'] is not None:
            delay.set_text(str(entry['delay']))
        elif entry['first_work'] and entry['first_work'] <= entry['deadline']:
            minutes = max(0, entry['first_work'] - entry['planned']) // 60
            delay.set_placeholder_text(f'Confirmed start +{minutes} min')
        if entry['interruptions'] is not None:
            interruptions.set_text(str(entry['interruptions']))

        fill = Gtk.CheckButton(label='Also fill in my blank work log')
        fill.set_active(True)
        fields = [('Result by deadline', outcome), ('Start delay', delay), ('Unwanted interruptions', interruptions)]
        if not worklog.get(self.app.db, entry['work_id'])['outcome']:
            fields.append(('', fill))

        def number(widget):
            text = widget.get_text().strip()
            if not text:
                return None
            if not text.isdecimal() or len(text) > 6:
                raise ValueError('Enter whole numbers from 0 to 999999, or leave blank.')
            return int(text)

        def save():
            choice = outcome.get_active_text() if outcome.get_active() else ''
            wid = entry['work_id']
            study.report(self.app.db, wid, choice, number(delay), number(interruptions))
            if choice and fill.get_active() and not worklog.get(self.app.db, wid)['outcome']:
                status = 'Done' if choice in ('Done on time', 'Finished later') else choice
                self.app.update_work(wid, outcome=status)

        deadline = dt.datetime.fromtimestamp(entry['deadline']).strftime('%a %d %b · %H:%M')
        self._study_dialog(
            'Review study day',
            f"{entry['task']}\nDeadline · {deadline}\nLater work log edits won’t change this report.",
            fields,
            save,
        )

    def _set_insights_days(self, days):
        self.insights_days = days
        self._refresh_insights()

    @staticmethod
    def _draw_day_bar(widget, cr, fraction):
        width = widget.get_allocated_width()
        _paint(widget, cr, 'track')
        cr.paint()
        _paint(widget, cr, 'ring')
        cr.rectangle(0, 0, width * fraction, widget.get_allocated_height())
        cr.fill()

    def _refresh_insights(self):
        for d, btn in self.period_btns.items():
            ctx = btn.get_style_context()
            if d == self.insights_days:
                ctx.add_class('fd-pill-active')
            else:
                ctx.remove_class('fd-pill-active')

        clear_children(self.insights_error)
        self.insights_error.hide()
        try:
            data = metrics(self.app.db, days=self.insights_days)
            items = worklog.list_work(self.app.db, data['since'])
        except Exception as exc:
            err = Gtk.Label(label=f'Could not load review data: {exc}', xalign=0, wrap=True)
            retry = make_button('Retry', self._refresh_insights, 'fd-pill')
            self.insights_error.pack_start(err, False, False, 0)
            self.insights_error.pack_start(retry, False, False, 0)
            err.show()
            retry.show()
            self.insights_error.show()
            return
        self.kpi_labels['focus'].set_text(format_duration(data['focus_seconds']))
        self.kpi_labels['sessions'].set_text(f"{data['completed_sessions']} / {data['total_sessions']}")
        self.kpi_labels['results'].set_text(str(sum(w['outcome'] == 'Done' for w in items)))
        self.outcome_summary.set_text(worklog.summary(self.app.db, data['since']))
        self._refresh_workload_radar(data['since'])
        self._render_work(self.history_box, items, history=True)
        self._refresh_study()
        self.kpi_labels['active'].set_text(format_duration(data['active_seconds']))
        self.kpi_labels['paper'].set_text(
            f"{format_duration(data['paper_seconds'])} / {format_duration(data['idle_seconds'])}"
        )

        # 7-Day Focus Rhythm (non-punitive consistency bars)
        clear_children(self.rhythm_card)
        rhythm_head = Gtk.Label(label='Timer history · last seven days', xalign=0)
        rhythm_head.get_style_context().add_class('fd-section')
        self.rhythm_card.pack_start(rhythm_head, False, False, 0)
        rhythm = seven_day_rhythm(self.app.db)
        goal_sec = max(60, self.app.cfg.get('daily_goal_minutes', 120) * 60)
        rhythm_grid = Gtk.Box(spacing=8, homogeneous=True)
        for day_info in rhythm:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            col.get_style_context().add_class('fd-row')
            col.pack_start(Gtk.Label(label=day_info['label'], xalign=0.5), False, False, 0)
            # GtkProgressBar reserves 150px per day in some themes.
            bar = Gtk.DrawingArea()
            bar.set_size_request(38, 6)
            bar.connect('draw', self._draw_day_bar, min(1.0, day_info['focus_seconds'] / goal_sec))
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
                if app_id != 'Paper / whiteboard' and not is_focusdesk(app_id):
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
                is_blk = domain_match(host, self.app.cfg.get('blocked_sites', []))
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
                is_alw = domain_match(host, self.app.cfg.get('allowed_sites', []))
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
                elapsed = format_duration(sess['duration_sec'])
                if sess['planned_minutes']:
                    elapsed = f"Timer · {sess['planned_minutes']}m planned · {elapsed} elapsed"
                parts = [
                    when,
                    elapsed,
                    sess['profile'],
                    sess['status'],
                ]
                if sess['outcome']:
                    parts.append(sess['outcome'])
                if sess['result']:
                    parts.append(sess['result'])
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

    def _start_assessment_prep(self, item):
        if self.app.state or self.app.starting:
            return
        wid = academics.create_prep_task(self.app.db, item['id'], profile=self.selected_profile)
        task = f"{item['course_short']} · Prepare for {item['title']}"
        self.start_course_work(task, work_id=wid, minutes=self.selected_minutes)

    def _refresh_workload_radar(self, since=None):
        clear_children(self.radar_card)
        if since is None:
            since = metrics(self.app.db, days=self.insights_days)['since']
        radar = academics.workload_radar(self.app.db)
        upcoming = radar['upcoming'][:6]
        attendance_watch = radar['attendance_watch']
        active_goals = [g for g in goals.reports(self.app.db) if g['current']]
        stuck = core.stuck_summary(self.app.db, since)
        has_friction = bool(stuck['blocked_count'] or stuck['top_stuck_tasks'])

        head = Gtk.Label(label='Weekly Review & Workload Radar', xalign=0)
        head.get_style_context().add_class('fd-section')
        self.radar_card.pack_start(head, False, False, 0)

        def open_course(cid):
            self.notebook.set_current_page(7)
            self.courses_page.focus_course(cid)

        planning_ui.render_week(self.radar_card, planning.weekly_review(self.app.db), open_course)

        def subhead(title, right_widget=None):
            box = Gtk.Box(spacing=8)
            box.set_margin_top(6)
            lbl = Gtk.Label(label=title, xalign=0)
            lbl.get_style_context().add_class('fd-eyebrow')
            box.pack_start(lbl, True, True, 0)
            if right_widget is not None:
                box.pack_end(right_widget, False, False, 0)
            self.radar_card.pack_start(box, False, False, 0)

        if upcoming:
            subhead('Upcoming Assessments (14d)')
            for item in upcoming:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class('fd-row')
                text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                kind_suffix = (
                    f" ({item['kind']})"
                    if item.get('kind') and item['kind'].lower() not in item['title'].lower()
                    else ''
                )
                title_lbl = Gtk.Label(
                    label=f"{item['course_short']} · {item['title']}{kind_suffix}",
                    xalign=0,
                    wrap=True,
                )
                title_lbl.get_style_context().add_class('fd-goal-line')
                text.pack_start(title_lbl, False, False, 0)

                mins = item['course_focus_minutes']
                study_str = f'{mins}m studied this week' if mins < 60 else f'{format_duration(mins * 60)} studied this week'
                parts = [academics_ui.due_text(item['due_at']), item['course_short'], study_str]
                if item['topics_total']:
                    parts.append(f"syllabus {item['topics_done']}/{item['topics_total']}")
                if item['risk'] == 'high':
                    parts.append('Needs prep')
                elif item['risk'] == 'medium':
                    parts.append('Watch')
                sub_lbl = Gtk.Label(label=' · '.join(parts), xalign=0, wrap=True)
                sub_lbl.get_style_context().add_class('fd-badge-focus' if item['risk'] == 'high' else 'fd-muted')
                text.pack_start(sub_lbl, False, False, 0)
                row.pack_start(text, True, True, 0)

                start_cls = 'suggested-action' if item['risk'] == 'high' else 'fd-pill-active'
                row.pack_end(
                    make_button('Start', lambda it=item: self._start_assessment_prep(it), start_cls),
                    False, False, 0,
                )
                self.radar_card.pack_start(row, False, False, 0)

        if attendance_watch:
            subhead('Attendance Watch')
            for att in attendance_watch:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class('fd-row')
                text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                status_txt = 'Below target' if att['status'] == 'below' else 'Near limit'
                line = (
                    f"{att['course_short']}   ·   {att['attended']}/{att['held']} ({att['percentage']:.1f}%)"
                    f"   ·   target {att['min_attendance']}%   ·   {status_txt}"
                )
                lbl = Gtk.Label(label=line, xalign=0, wrap=True)
                lbl.get_style_context().add_class('fd-badge-focus' if att['status'] == 'below' else 'fd-muted')
                text.pack_start(lbl, False, False, 0)
                detail = f"{att['unmarked']} unmarked · {academics_ui.attendance_margin(att)}"
                sub_lbl = Gtk.Label(label=detail, xalign=0, wrap=True)
                sub_lbl.get_style_context().add_class('fd-muted')
                text.pack_start(sub_lbl, False, False, 0)
                row.pack_start(text, True, True, 0)
                target = att.get('target_occurrence')
                if target:
                    btn_lbl = 'Mark class' if att.get('target_kind') == 'unmarked' else 'Open class'
                    btn = make_button(
                        btn_lbl,
                        lambda occ=target: self.timetable_page.focus_occurrence(occ, open_dialog=True),
                        'fd-mini',
                    )
                    btn.set_tooltip_text(f"{target['day']} · {target['start_time']}–{target['end_time']}")
                    row.pack_end(btn, False, False, 0)
                self.radar_card.pack_start(row, False, False, 0)

        if active_goals:
            subhead('Goal Pace', make_button('Open Goals', lambda: self.notebook.set_current_page(5), 'fd-mini'))
            for g in active_goals:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class('fd-row')
                name_lbl = Gtk.Label(label=g['name'], xalign=0, wrap=True)
                name_lbl.get_style_context().add_class('fd-goal-line')
                row.pack_start(name_lbl, True, True, 0)

                unit_lbl = 'result' if g['target'] == 1 else 'results'
                prog_txt = (
                    f"{goal_ui.duration(g['progress'])} / {goal_ui.duration(g['required'])}"
                    if g['unit'] == 'minutes'
                    else f"{g['progress']}/{g['target']} {unit_lbl}"
                )
                pace_txt = g.get('pace') or goals.pace(g)
                pace_lbl = Gtk.Label(label=f'{prog_txt} · {pace_txt}', xalign=1)
                pace_cls = 'fd-badge-break' if pace_txt == 'Done' else ('fd-badge-focus' if pace_txt == 'Behind' else 'fd-muted')
                pace_lbl.get_style_context().add_class(pace_cls)
                row.pack_end(pace_lbl, False, False, 0)
                self.radar_card.pack_start(row, False, False, 0)

        if has_friction:
            badge = None
            if stuck['blocked_count']:
                noun = 'blocked session' if stuck['blocked_count'] == 1 else 'blocked sessions'
                badge = styled(Gtk.Label(label=f"{stuck['blocked_count']} {noun}", xalign=1), 'fd-muted')
            subhead('Friction Spots', badge)

            def add_friction_row(msg):
                row = styled(Gtk.Box(spacing=8), 'fd-row')
                row.pack_start(styled(Gtk.Label(label=msg, xalign=0, wrap=True), 'fd-muted'), True, True, 0)
                self.radar_card.pack_start(row, False, False, 0)

            if stuck['top_stuck_tasks']:
                for task_name, cnt in stuck['top_stuck_tasks']:
                    noun = 'stalled session' if cnt == 1 else 'stalled sessions'
                    add_friction_row(f'{task_name}   ·   {cnt} {noun} — break into smaller steps')
            else:
                noun = 'session' if stuck['blocked_count'] == 1 else 'sessions'
                add_friction_row(f"{stuck['blocked_count']} blocked {noun} — break tasks into smaller steps")

        self.radar_card.show_all()

    def _edit_session_dialog(self, sess, *, checkpoint=None):
        orig = self.app.db.execute(
            'SELECT work_id, outcome, note, result FROM sessions WHERE start=?', (sess['start'],)
        ).fetchone()
        title = 'Research checkpoint' if checkpoint else 'Edit session log'
        dlg = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dlg.get_style_context().add_class('fd-root')
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        area.set_border_width(16)
        academics_ui.wrap_dialog_content(dlg, area)

        area.pack_start(Gtk.Label(label=sess['task'] or 'Untitled', xalign=0, wrap=True), False, False, 0)
        if checkpoint:
            area.add(goal_ui.label('What changed? Record a finding, result or blocker.'))
        else:
            outcome_cb = Gtk.ComboBoxText()
            choices = ['Unknown', *worklog.OUTCOMES]
            previous = {'Reached target': 'Done', 'Made progress': 'Progress'}.get(sess['outcome'], sess['outcome'])
            for c in choices:
                outcome_cb.append_text(c)
            outcome_cb.set_active(choices.index(previous) if previous in choices else 0)
            area.pack_start(outcome_cb, False, False, 0)

        result_entry = Gtk.Entry(text=sess['result'], placeholder_text='Result or blocker')
        area.pack_start(result_entry, False, False, 0)
        if checkpoint:
            area.add(goal_ui.label('Where will you pick up?'))
        note_entry = Gtk.Entry(text=sess['note'], placeholder_text='Next step when you return')
        area.pack_start(note_entry, False, False, 0)

        if not checkpoint:
            fatigue_cb = Gtk.ComboBoxText()
            for f in ('Energy · skip', 'Fresh', 'Okay', 'Drained'):
                fatigue_cb.append_text(f)
            fatigue_cb.set_active(sess['fatigue'] if 0 <= sess['fatigue'] <= 3 else 0)
            area.pack_start(fatigue_cb, False, False, 0)

        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            current = self.app.db.execute(
                'SELECT work_id, outcome, note, result FROM sessions WHERE start=?', (sess['start'],)
            ).fetchone()
            if orig is None or current != orig:
                self.feedback('Session changed', 'Kept the newer session record.')
                dlg.destroy()
                return
            result = result_entry.get_text().strip()
            note = note_entry.get_text().strip()
            changes = dict(note=note if note != sess['note'] else None,
                           result=result if result != sess['result'] else None)
            if checkpoint:
                state = self.app.state
                wid = checkpoint['id']
                latest = worklog.get(self.app.db, wid)
                if (state.get('phase') not in ('focus', 'paused') or state.get('start') != sess['start']
                        or state.get('work_id') != wid or orig[0] != wid or not latest
                        or any(latest[k] != checkpoint[k] for k in ('action', 'result', 'archived', 'outcome'))):
                    self.feedback('Task changed', 'Kept the latest checkpoint.')
                elif any(v is not None for v in changes.values()):
                    self.record_outcome(sess['start'], None, **changes)
                    phase_note = 'Timer paused' if state.get('phase') == 'paused' else 'Timer running'
                    self.active_checkpoint_feedback.set_text(f'Checkpoint saved · {phase_note}')
                    self.active_checkpoint_feedback.show()
                    self.feedback('Checkpoint saved', 'The timer is unchanged.')
            else:
                selected = outcome_cb.get_active_text() if outcome_cb.get_active() else ''
                self.record_outcome(sess['start'], selected if selected != previous else None,
                                    fatigue=fatigue_cb.get_active(), **changes)
                self._refresh_insights()
        dlg.destroy()

    def _export_json(self, *_args, parent=None):
        chooser = Gtk.FileChooserDialog(
            title='Export Focusdesk History',
            parent=parent or self,
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        chooser.set_current_name(f'focusdesk-export-{dt.date.today().isoformat()}.json')
        exported = False
        if chooser.run() == Gtk.ResponseType.OK:
            dest = chooser.get_filename()
            try:
                export_history(self.app.db, dest)
            except (OSError, ValueError) as exc:
                self.feedback('Could not export history', str(exc))
            else:
                self.feedback('Export complete', dest, duration=5)
                exported = True
        chooser.destroy()
        return exported

    def _reset_busy(self):
        return bool(self.app.state or self.app.starting or getattr(self.app, '_queued_start', None))

    def _clear_after_erase(self):
        if self._draft_timeout is not None:
            GLib.source_remove(self._draft_timeout)
            self._draft_timeout = None
        self._draft_pending = None
        self._draft_id = None
        self._forget_undo()
        self._waiting_retry = None
        self.timetable_page._undo_mark = None
        self.app.recent_finish = None
        self.app.resume_id = None
        self.app.recovered_id = None
        self._unmarked_cache = None
        self._suggestion_candidates = []
        self._suggestion_buttons = []
        self._next_up_drag_key = None
        self._saved_focus_entry = None
        self._next_deadline = None
        self._active_start = None
        self._active_work_id = None
        self._step_work_id = None
        self._step_action = None
        self._break_start = None
        self._reset_epoch += 1
        if hasattr(self.tasks_page, 'reset_view'):
            self.tasks_page.reset_view()
        else:
            self.tasks_page._rendered_tasks = None
            self.tasks_page._task_cards = {}
            self.tasks_page._task_rows = {}
        self.day_page._render_key = None
        self.goals_page.last_update = 0
        dismiss_popup()
        self._select_work(None)
        self.refresh_all()

    def _confirm_erase(self):
        if self._erase_dialog is not None:
            self._erase_dialog.present()
            return self._erase_dialog
        if self._reset_busy():
            self.feedback('Work in progress', 'End the current timer, break or pending start before resetting local work data.')
            return None

        snapshot = worklog.erase_snapshot(self.app.db)
        state = {'snapshot': snapshot, 'submitting': False}

        dlg = Gtk.Dialog(
            title='Permanently reset local work data?',
            transient_for=self,
            modal=True,
        )
        dlg.set_default_size(520, -1)
        self._erase_dialog = dlg

        content = dlg.get_content_area()
        content.set_border_width(0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(460)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.set_border_width(16)
        scroll.add(body)
        content.pack_start(scroll, True, True, 0)

        warning = Gtk.Label(
            label='This cannot be undone. Review what will be erased before continuing.',
            xalign=0,
            wrap=True,
        )
        body.pack_start(styled(warning, 'fd-error'), False, False, 0)

        counts_card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4), 'fd-card')
        counts_card.pack_start(styled(Gtk.Label(label='Current local records', xalign=0), 'fd-section'), False, False, 0)
        count_rows = (
            ('open_tasks', 'Open tasks'),
            ('all_tasks', 'All task records (including Trash)'),
            ('sessions', 'Sessions'),
            ('goals', 'Goals'),
            ('assessments', 'Assessments'),
            ('day_blocks', 'Day blocks'),
            ('planner_clients', 'Paired clients'),
        )
        count_labels = {}
        count_grid = Gtk.Grid(column_spacing=16, row_spacing=3)
        for row_idx, (key, title) in enumerate(count_rows):
            name_lbl = Gtk.Label(label=title, xalign=0)
            val_lbl = Gtk.Label(label=str(snapshot[2][key]), xalign=1)
            val_lbl.get_style_context().add_class('fd-goal-line')
            count_grid.attach(name_lbl, 0, row_idx, 1, 1)
            count_grid.attach(val_lbl, 1, row_idx, 1, 1)
            count_labels[key] = val_lbl
        counts_card.pack_start(count_grid, False, False, 0)
        body.pack_start(counts_card, False, False, 0)

        scope_card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), 'fd-note-box')
        for heading, detail in (
            ('Permanently erased',
             'Tasks, Trash, steps, saved thoughts, pins/order, drafts, work results, timer and pause history, '
             'activity, events, study comparisons, goals, reminders, Day blocks and skips, routine proposal records, '
             'attendance, class exceptions and assessments.'),
            ('Reset or disconnected',
             'Topic status and notes, course-to-goal links, planner pairings and receipts. '
             'Connected planners will need new credentials.'),
            ('Retained',
             'Courses and regular class timetable, settings including daily routine configuration and dated overrides, '
             'protection rules and configured schedules. Previously exported files remain on disk.'),
        ):
            scope_card.pack_start(styled(Gtk.Label(label=heading, xalign=0), 'fd-section'), False, False, 0)
            scope_card.pack_start(Gtk.Label(label=detail, xalign=0, wrap=True), False, False, 0)
        body.pack_start(scope_card, False, False, 0)

        export_box = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), 'fd-card')
        export_note = Gtk.Label(
            label='Export is partial (up to 10,000 sessions and 50,000 activity rows) and has no automatic restore.',
            xalign=0,
            wrap=True,
        )
        export_box.pack_start(styled(export_note, 'fd-muted'), False, False, 0)
        export_row = Gtk.Box(spacing=8)
        export_btn = make_button('Export JSON…', lambda: None)
        export_row.pack_start(export_btn, False, False, 0)
        export_box.pack_start(export_row, False, False, 0)
        body.pack_start(export_box, False, False, 0)

        confirm_lbl = Gtk.Label(label='Type RESET to enable Reset permanently:', xalign=0, wrap=True)
        body.pack_start(confirm_lbl, False, False, 0)
        entry = Gtk.Entry()
        entry.set_activates_default(False)
        entry.set_placeholder_text('RESET')
        entry.get_accessible().set_name('Type RESET to confirm')
        body.pack_start(entry, False, False, 0)

        notice_lbl = Gtk.Label(xalign=0, wrap=True)
        notice_lbl.set_no_show_all(True)
        body.pack_start(styled(notice_lbl, 'fd-error'), False, False, 0)

        cancel_btn = dlg.add_button('Cancel', Gtk.ResponseType.CANCEL)
        reset_btn = make_button('Reset permanently', lambda: None, 'destructive-action')
        reset_btn.set_can_focus(True)
        reset_btn.set_sensitive(False)
        dlg.add_action_widget(reset_btn, Gtk.ResponseType.NONE)
        dlg.set_default_response(Gtk.ResponseType.CANCEL)

        dlg._count_labels = count_labels
        dlg._confirm_entry = entry
        dlg._export_btn = export_btn
        dlg._cancel_btn = cancel_btn
        dlg._reset_btn = reset_btn
        dlg._notice_label = notice_lbl

        def update_counts(counts):
            for key, lbl in count_labels.items():
                lbl.set_text(str(counts[key]))

        def sync_reset_button(*_):
            reset_btn.set_sensitive(not state['submitting'] and entry.get_text() == 'RESET')

        def refresh_preview(new_snapshot, message):
            state['snapshot'] = new_snapshot
            update_counts(new_snapshot[2])
            entry.set_text('')
            notice_lbl.set_text(message)
            notice_lbl.show()
            sync_reset_button()

        def on_export(*_):
            if state['submitting']:
                return
            entry.set_text('')
            sync_reset_button()
            exported = self._export_json(parent=dlg)
            entry.set_text('')
            current = worklog.erase_snapshot(self.app.db)
            if current != state['snapshot']:
                refresh_preview(current, 'Data changed during export. Review the updated counts and type RESET again.')
            elif exported:
                notice_lbl.set_text('Export saved. Type RESET to confirm resetting local work data.')
                notice_lbl.show()
            else:
                notice_lbl.set_text('Export was not completed. No data was reset.')
                notice_lbl.show()
            sync_reset_button()

        def validate_under_lock():
            if entry.get_text() != 'RESET':
                raise ValueError('Type RESET exactly to confirm.')
            if self._reset_busy():
                raise RuntimeError('Work in progress. End the current timer, break or pending start before resetting local work data.')

        def attempt_reset(*_):
            if state['submitting'] or not dlg.get_visible():
                return
            if entry.get_text() != 'RESET':
                notice_lbl.set_text('Type RESET exactly to confirm.')
                notice_lbl.show()
                sync_reset_button()
                return
            if self._reset_busy():
                entry.set_text('')
                notice_lbl.set_text('Work in progress. End the current timer, break or pending start before resetting local work data.')
                notice_lbl.show()
                sync_reset_button()
                return
            state['submitting'] = True
            reset_btn.set_sensitive(False)
            try:
                worklog.erase(self.app.db, expected_snapshot=state['snapshot'], validate=validate_under_lock)
            except worklog.EraseChanged as exc:
                state['submitting'] = False
                refresh_preview(exc.snapshot, 'Data changed while this dialog was open. Review the updated counts and type RESET again.')
                return
            except (ValueError, RuntimeError) as exc:
                state['submitting'] = False
                entry.set_text('')
                notice_lbl.set_text(str(exc))
                notice_lbl.show()
                sync_reset_button()
                return
            except worklog.EraseCompactError as exc:
                dlg.destroy()
                self._clear_after_erase()
                self.feedback(
                    'Local work data reset',
                    f'Deletion committed, but database compaction failed: {exc}',
                    duration=8,
                )
                return
            except sqlite3.Error as exc:
                state['submitting'] = False
                entry.set_text('')
                notice_lbl.set_text(f'Reset failed and was rolled back. No data was deleted. ({exc})')
                notice_lbl.show()
                sync_reset_button()
                return
            dlg.destroy()
            self._clear_after_erase()
            self.feedback('Local work data reset', 'Settings, protection rules and your class timetable were kept.', duration=5)

        def on_response(_dialog, response_id):
            if response_id == Gtk.ResponseType.NONE:
                return
            if not state['submitting']:
                dlg.destroy()

        def on_destroy(*_):
            if self._erase_dialog is dlg:
                self._erase_dialog = None

        export_btn.connect('clicked', on_export)
        entry.connect('changed', sync_reset_button)
        entry.connect('activate', lambda *_: None)
        reset_btn.connect('clicked', attempt_reset)
        dlg.connect('response', on_response)
        dlg.connect('destroy', on_destroy)

        dlg.show_all()
        cancel_btn.grab_focus()
        return dlg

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
            self.feedback('No idle stretch', 'No recorded idle stretch found for that day.')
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
    # Setup & version
    # ------------------------------------------------------------------
    def _copy_text(self, text, label='Copied'):
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clip.set_text(text, -1)
        self.feedback(label, text, duration=3)

    def _show_version(self):
        if self.notebook.get_current_page() == 4:
            self._refresh_setup()
        else:
            self.notebook.set_current_page(4)
        self.notebook.get_nth_page(4).get_vadjustment().set_value(0)

    def _refresh_browser_status(self, clients=None):
        if clients is None:
            clients = self.app.clients()
        if clients:
            families = ', '.join(c.get('family') or 'browser' for c in clients)
            text = f'Connected ({len(clients)})  ·  {families}'
        else:
            text = ('No connection yet. Check that the extension is enabled in this browser profile. '
                    'For Flatpak Chrome, run bash setup-flatpak-chrome.sh from the project folder.')
        if text != self.browser_status.get_text():
            self.browser_status.set_text(text)

    def _copy_planner_guide(self):
        try:
            guide = (version.ROOT / 'PLANNER.md').read_text(encoding='utf-8')
        except OSError:
            self.feedback('Guide unavailable', 'Reinstall the current desktop build.')
            return
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(guide, -1)
        self.feedback('Planner guide copied', 'No key or personal data included.')

    def _pair_planner(self, remote=False):
        dialog = Gtk.Dialog(title='Connect a planner', transient_for=self, modal=True)
        dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Grant access', Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_spacing(10)
        box.set_border_width(16)
        if remote:
            box.add(goal_ui.label('The optional REST service must be enabled separately. '
                                  'This key reads all ordinary tasks, checkpoints, goals and availability. '
                                  'Generating a key replaces the previous REST key. '
                                  'Permanent deletion is disabled.'))
            manage = Gtk.CheckButton(label='Allow edits, reminders, checklist changes and Trash')
            box.add(manage)
        else:
            box.add(goal_ui.label('Only connect a trusted web app. It can read all tasks and checkpoints, '
                                  'see free time, edit outcomes, schedule reminders and move tasks to Trash. '
                                  'Enter the website origin only. HTTP works only on localhost or 127.0.0.1. '
                                  'Reconnecting the same site replaces its key.'))
            origin = Gtk.Entry(placeholder_text='https://planner.example')
            origin.get_accessible().set_name('Planner website origin')
            box.add(origin)
            purge = Gtk.CheckButton(label='Also allow permanent deletion from Trash')
            box.add(purge)
        error = goal_ui.label('')
        box.add(error)
        dialog.set_default_size(440, -1)
        dialog.show_all()
        while dialog.run() == Gtk.ResponseType.OK:
            try:
                if remote:
                    site, token = planner.pair_rest(self.app.db, manage.get_active())
                else:
                    site, token = planner.pair(self.app.db, origin.get_text(), purge.get_active())
                break
            except ValueError as exc:
                error.set_text(str(exc))
        else:
            dialog.destroy()
            return
        dialog.destroy()
        receipt = Gtk.Dialog(title='Planner key', transient_for=self, modal=True)
        receipt.add_button('Close', Gtk.ResponseType.CLOSE)
        area = receipt.get_content_area()
        area.set_border_width(16)
        area.set_spacing(10)
        area.add(goal_ui.label(f'Copy this key once into the secure connection settings for {site}. '
                               'Keep it out of chat and shared instructions.'))
        area.add(Gtk.Entry(text=token, editable=False, width_chars=48))
        receipt.show_all()
        receipt.run()
        receipt.destroy()
        self._refresh_setup()

    def _revoke_planner(self, site):
        planner.revoke(self.app.db, site)
        self._refresh_setup()

    def _refresh_setup(self):
        clear_children(self.setup_box)

        build = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), 'fd-card')
        build.pack_start(styled(Gtk.Label(label=version.LABEL, selectable=True, xalign=0), 'fd-section'), False, False, 0)
        path = Gtk.Label(label=str(version.ROOT), xalign=0, selectable=True, wrap=True,
                         wrap_mode=Pango.WrapMode.WORD_CHAR)
        build.pack_start(styled(path, 'fd-muted'), False, False, 0)
        try:
            disk = version.build_id()
            status = ('Running the build in this folder.' if disk == version.BUILD else
                      f'Files changed on disk ({disk}). Restart Focusdesk after the current session.')
        except OSError:
            status = 'Could not read the desktop files on disk.'
        build.pack_start(Gtk.Label(label=status, xalign=0, wrap=True), False, False, 0)
        self.setup_box.pack_start(build, False, False, 0)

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
            st = self.app._guard('status')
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
        self.browser_status = Gtk.Label(xalign=0, wrap=True)
        br_card.pack_start(self.browser_status, False, False, 0)
        self._refresh_browser_status()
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
        clients = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), 'fd-card')
        clients.add(goal_ui.label('Connected planners', 'fd-section'))
        clients.add(goal_ui.label('Pair Chrome through Companion or generate a key for the optional REST service. '
                                  'Revoking access keeps existing reminders.'))
        for site, purge, day_access, *grants in self.app.db.execute(
                'SELECT origin,allow_purge,day_access,goal_access,academic_access,routine_access,daily_access,schedule_access '
                'FROM planner_clients ORDER BY origin'):
            row = Gtk.Box(spacing=6)
            permissions = 'Manage tasks and delete forever' if purge else 'Manage tasks and Trash'
            if site == planner.REST_READ:
                permissions = 'Read only'
            row.pack_start(goal_ui.label(f'{site} · {permissions}'), True, True, 0)
            row.add(make_button('Revoke', lambda origin=site: self._revoke_planner(origin), 'fd-mini'))
            clients.add(row)
            if site == planner.REST_WRITE:
                access = Gtk.CheckButton(label='Allow day planning with this REST key')
                access.set_active(bool(day_access))
                access.connect('toggled', lambda button: planner.allow_day_planning(self.app.db, button.get_active()))
                clients.add(access)
                clients.add(goal_ui.label('Share schedule titles, assessments and recent effort. Allow the planner '
                                          'to add one-time breaks and commitments, and move or remove its own '
                                          'future Day blocks. Turning this off keeps existing plans.'))
                for scope, enabled, label in zip(planner.records.SCOPES, grants, (
                    'Create and edit goals and reminder times',
                    'Manage courses, class times, assessments and prep tasks',
                    'Plan and revise recurring Day routines',
                    'Read daily routine and propose timing changes for approval',
                    'List personal schedules, skip or move reminders, and disable reminder rules',
                )):
                    check = Gtk.CheckButton(label=label)
                    check.set_active(bool(enabled))
                    check.connect('toggled', lambda button, permission=scope:
                                  planner.allow_management(self.app.db, permission, button.get_active()))
                    clients.add(check)
                clients.add(goal_ui.label('These permissions apply to the current REST key. Grades, attendance, '
                                          'automatic protection and your own recurring Day blocks stay under your control.'))
        actions = Gtk.Box(spacing=8)
        actions.add(make_button('Connect a planner', self._pair_planner, 'fd-pill'))
        actions.add(make_button('Generate REST key', lambda: self._pair_planner(True), 'fd-mini'))
        actions.add(make_button('Copy planner guide', self._copy_planner_guide, 'fd-mini'))
        clients.add(actions)
        self.setup_box.pack_start(clients, False, False, 0)
        self.setup_box.show_all()
