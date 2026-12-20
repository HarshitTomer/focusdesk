import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, GLib, Gdk

import core
import goals
import academics
import academics_ui
import planning
import planning_ui
import worklog
import study
import desk
import ui
import version


class FakeDesktop:
    ready = True
    can_minimize = True
    idle = False
    app = 'com.system76.CosmicTerm'

    def capabilities(self):
        return {
            'connected': True,
            'toplevel_info': True,
            'toplevel_manager': True,
            'idle_notifier': True,
            'can_minimize': True,
            'ready': True,
            'windows': 1,
            'active_app': self.app,
        }


def _find_widgets(root, kind):
    found = [root] if isinstance(root, kind) else []
    if isinstance(root, Gtk.Container):
        for child in root.get_children():
            found.extend(_find_widgets(child, kind))
    return found


class UiSmokeTests(unittest.TestCase):
    def test_css_loads_cleanly(self):
        for css in (ui.APP_CSS, ui._palette_css(True) + ui._RULES):
            provider = Gtk.CssProvider()
            errors = []
            provider.connect('parsing-error', lambda _p, _sec, err: errors.append(err.message))
            provider.load_from_data(css)
            self.assertEqual(errors, [])
        self.assertIn(b'.fd-tt-now', ui.APP_CSS)
        self.assertIn(b'.fd-segmented', ui.APP_CSS)

    def test_palette_contrast_light_and_dark(self):
        def srgb_to_lin(c):
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        def lum(hex_color):
            h = hex_color.lstrip('#')
            r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
            return 0.2126 * srgb_to_lin(r) + 0.7152 * srgb_to_lin(g) + 0.0722 * srgb_to_lin(b)

        def ratio(c1, c2):
            l1, l2 = lum(c1), lum(c2)
            if l1 < l2:
                l1, l2 = l2, l1
            return (l1 + 0.05) / (l2 + 0.05)

        text_pairs = [
            ('text', 'page'), ('text', 'surface'), ('text', 'soft'), ('text', 'field'),
            ('muted', 'page'), ('muted', 'surface'), ('muted', 'soft'), ('muted', 'field'),
            ('accent', 'page'), ('accent', 'surface'), ('accent', 'soft'), ('accent', 'tint'),
            ('warning', 'warning_bg'), ('warning', 'surface'),
            ('danger', 'danger_bg'), ('danger', 'surface'),
            ('rest', 'rest_bg'), ('rest', 'surface'),
            ('disabled', 'disabled_bg'),
            ('ink0', 'tile0'), ('ink1', 'tile1'), ('ink2', 'tile2'),
            ('ink3', 'tile3'), ('ink4', 'tile4'), ('ink5', 'tile5'),
        ]
        for idx, mode in enumerate(('light', 'dark')):
            for fg, bg in text_pairs:
                r = ratio(ui._COLORS[fg][idx], ui._COLORS[bg][idx])
                self.assertGreaterEqual(r, 4.5, f'{mode} {fg} on {bg}: {r:.2f}:1')
            sel_r = ratio('#ffffff', ui._COLORS['selection'][idx])
            self.assertGreaterEqual(sel_r, 4.5, f'{mode} white on selection: {sel_r:.2f}:1')
            for bg in ('page', 'surface'):
                ring_r = ratio(ui._COLORS['ring'][idx], ui._COLORS[bg][idx])
                self.assertGreaterEqual(ring_r, 3.0, f'{mode} ring on {bg}: {ring_r:.2f}:1')
                edge_r = ratio(ui._COLORS['edge'][idx], ui._COLORS[bg][idx])
                self.assertGreaterEqual(edge_r, 3.0, f'{mode} edge on {bg}: {edge_r:.2f}:1')
            for boundary in ('danger_edge', 'rest_edge'):
                b_r = ratio(ui._COLORS[boundary][idx], ui._COLORS['surface'][idx])
                self.assertGreaterEqual(b_r, 3.0, f'{mode} {boundary} on surface: {b_r:.2f}:1')

    def test_theme_provider_single_registration_and_os_override(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        settings = Gtk.Settings.get_default()
        orig_theme = settings.get_property('gtk-theme-name')
        orig_prefer = settings.get_property('gtk-application-prefer-dark-theme')
        orig_choice = ui._theme_choice

        def restore():
            settings.set_property('gtk-theme-name', orig_theme)
            settings.set_property('gtk-application-prefer-dark-theme', orig_prefer)
            ui.install_style(orig_choice)

        self.addCleanup(restore)

        # No-display startup returns safely without crashing
        with patch.object(Gdk.Screen, 'get_default', return_value=None):
            self.assertIsNone(ui.install_style('dark'))

        # Repeated calls reuse one provider and register the two GTK handlers once
        settings.set_property('gtk-theme-name', 'adw-gtk3-dark')
        settings.set_property('gtk-application-prefer-dark-theme', False)
        ui.install_style('system')
        provider = ui._style_provider
        handlers = ui._style_handlers
        self.assertIsNotNone(provider)
        self.assertEqual(len(handlers), 2)
        self.assertTrue(ui._resolved_dark)

        # Forced light overrides OS dark (both named dark theme and prefer-dark)
        self.assertFalse(ui.install_style('light'))
        self.assertIs(ui._style_provider, provider)
        self.assertEqual(ui._style_handlers, handlers)
        with patch.object(provider, 'load_from_data', wraps=provider.load_from_data) as load_spy:
            settings.set_property('gtk-theme-name', 'adw-gtk3')
            settings.set_property('gtk-application-prefer-dark-theme', False)
            settings.set_property('gtk-theme-name', 'adw-gtk3-dark')
            settings.set_property('gtk-application-prefer-dark-theme', True)
            self.assertFalse(ui._resolved_dark)
            self.assertEqual(load_spy.call_count, 0)

        # Returning to system immediately re-reads GTK and switches to dark
        self.assertTrue(ui.install_style('system'))
        self.assertTrue(ui._resolved_dark)

        # Live OS switch while in system updates palette immediately
        settings.set_property('gtk-application-prefer-dark-theme', False)
        settings.set_property('gtk-theme-name', 'adw-gtk3')
        self.assertFalse(ui._resolved_dark)
        settings.set_property('gtk-theme-name', 'adw-gtk3-dark')
        self.assertTrue(ui._resolved_dark)

        # Forced dark overrides OS light and ignores live OS changes
        settings.set_property('gtk-theme-name', 'adw-gtk3')
        self.assertTrue(ui.install_style('dark'))
        with patch.object(provider, 'load_from_data', wraps=provider.load_from_data) as load_spy:
            settings.set_property('gtk-theme-name', 'adw-gtk3-dark')
            settings.set_property('gtk-theme-name', 'adw-gtk3')
            self.assertTrue(ui._resolved_dark)
            self.assertEqual(load_spy.call_count, 0)

        # Opposite-OS native widget colors match the forced app palette
        for os_theme, app_choice, expect_dark in (
            ('adw-gtk3-dark', 'light', False),
            ('adw-gtk3', 'dark', True),
        ):
            settings.set_property('gtk-theme-name', os_theme)
            settings.set_property('gtk-application-prefer-dark-theme', os_theme.endswith('dark'))
            ui.install_style(app_choice)
            w = Gtk.Window()
            w.get_style_context().add_class('fd-root')
            ed = Gtk.Entry()
            ed.set_sensitive(False)
            spd = Gtk.SpinButton.new_with_range(0, 10, 1)
            spd.set_sensitive(False)
            pop = Gtk.Popover()
            cal = Gtk.Calendar()
            pop.add(cal)
            menu = Gtk.Menu()
            mid = Gtk.MenuItem(label='Disabled')
            mid.set_sensitive(False)
            menu.append(mid)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.add(ed)
            box.add(spd)
            w.add(box)
            w.show_all()
            menu.show_all()
            cal.show_all()
            cal_fg = cal.get_style_context().get_color(cal.get_state_flags())
            ed_fg = ed.get_style_context().get_color(ed.get_state_flags())
            mid_fg = mid.get_style_context().get_color(mid.get_state_flags())
            if expect_dark:
                self.assertGreater(cal_fg.red, 0.7)
                self.assertGreater(ed_fg.red, 0.5)
                self.assertGreater(mid_fg.red, 0.5)
            else:
                self.assertLess(cal_fg.red, 0.35)
                self.assertLess(ed_fg.red, 0.55)
                self.assertLess(mid_fg.red, 0.55)
            menu.destroy()
            pop.destroy()
            w.destroy()

    def test_appearance_theme_control_live_switch_and_rollback(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        settings = Gtk.Settings.get_default()
        orig_theme = settings.get_property('gtk-theme-name')
        orig_prefer = settings.get_property('gtk-application-prefer-dark-theme')
        orig_choice = ui._theme_choice

        def restore():
            settings.set_property('gtk-theme-name', orig_theme)
            settings.set_property('gtk-application-prefer-dark-theme', orig_prefer)
            ui.install_style(orig_choice)

        self.addCleanup(restore)
        settings.set_property('gtk-theme-name', 'adw-gtk3')
        settings.set_property('gtk-application-prefer-dark-theme', False)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conf, data, run = root / 'conf', root / 'data', root / 'run'
            guard_end = 0

            def fake_guard(op='status', minutes=None):
                nonlocal guard_end
                if op == 'start':
                    guard_end = int(time.time()) + minutes * 60
                elif op == 'stop':
                    guard_end = 0
                return {'end': guard_end, 'domains': []}

            app = desk.App(
                conf_dir=conf, data_dir=data, run_dir=run,
                guard_fn=fake_guard, enable_tray=False, enable_desktop=False, enable_timer=False,
            )
            app.desktop = FakeDesktop()
            app.clients = lambda: []
            app.dashboard()
            win = app.window
            try:
                handlers = ui._style_handlers
                # Appearance card sits above Open apps and rule lists on Rules & schedule
                win.notebook.set_current_page(1)
                rules_box = win.notebook.get_nth_page(1).get_child().get_child()
                first_card = rules_box.get_children()[0]
                self.assertIn(win.theme_buttons['system'], _find_widgets(first_card, Gtk.RadioButton))
                self.assertEqual(set(win.theme_buttons), {'system', 'light', 'dark'})
                self.assertTrue(win.theme_buttons['system'].get_active())
                self.assertEqual(win.theme_status_label.get_text(), 'Currently light')

                # Live OS change updates System status label without saving config
                with patch.object(app, 'update_config', wraps=app.update_config) as upd_spy:
                    settings.set_property('gtk-theme-name', 'adw-gtk3-dark')
                    self.assertEqual(win.theme_status_label.get_text(), 'Currently dark')
                    self.assertEqual(upd_spy.call_count, 0)

                # Create unsaved Focus draft, paused timer, and edited behavior preference
                win.goal_entry.set_text('Unsaved thesis outline')
                win.idle_spin.set_value(17)
                win.halfway_chk.set_active(True)
                now_ts = int(time.time())
                app.state = {
                    'phase': 'paused',
                    'task': 'Active paused work',
                    'profile': 'research',
                    'start': now_ts - 300,
                    'end': now_ts + 600,
                    'remaining': 600,
                    'planned_minutes': 25,
                }

                # Immediate Light switch persists independently of Save preferences
                win.theme_buttons['light'].set_active(True)
                self.assertEqual(core.config(conf)['theme'], 'light')
                self.assertFalse(ui._resolved_dark)
                self.assertEqual(win.goal_entry.get_text(), 'Unsaved thesis outline')
                self.assertEqual(win.idle_spin.get_value_as_int(), 17)
                self.assertTrue(win.halfway_chk.get_active())
                self.assertEqual(app.state['phase'], 'paused')
                self.assertEqual(app.state['remaining'], 600)
                self.assertFalse(win.theme_status_label.get_visible())

                # Failed save rolls back radio selection & colors, shows inline reason, no extra callback
                calls = []

                def failing_update(_updater):
                    calls.append(1)
                    app.last_config_error = 'Permission denied'
                    return False

                with patch.object(app, 'update_config', side_effect=failing_update):
                    win.theme_buttons['dark'].set_active(True)
                self.assertEqual(len(calls), 1)
                self.assertTrue(win.theme_buttons['light'].get_active())
                self.assertFalse(ui._resolved_dark)
                self.assertTrue(win.theme_error_label.get_visible())
                self.assertIn('Permission denied', win.theme_error_label.get_text())
                self.assertEqual(win.idle_spin.get_value_as_int(), 17)
                self.assertEqual(win.goal_entry.get_text(), 'Unsaved thesis outline')
                self.assertEqual(app.state['phase'], 'paused')

                # External refresh syncs without triggering update_config
                with patch.object(app, 'update_config', wraps=app.update_config) as upd_spy:
                    win._refresh_rules()
                    self.assertEqual(upd_spy.call_count, 0)

                # Closing and reopening preserves persisted choice and handler count
                win.destroy()
                app.dashboard()
                win = app.window
                self.assertTrue(win.theme_buttons['light'].get_active())
                self.assertFalse(ui._resolved_dark)
                self.assertEqual(ui._style_handlers, handlers)
            finally:
                if app.window:
                    app.window.destroy()
                app.cmd.close()
                app.lock.close()
                app.db.close()

    def test_short_minutes_formatting(self):
        self.assertEqual(academics_ui.short_minutes(0), '0m')
        self.assertEqual(academics_ui.short_minutes(50), '50m')
        self.assertEqual(academics_ui.short_minutes(60), '1h')
        self.assertEqual(academics_ui.short_minutes(75), '1h 15m')
        self.assertEqual(academics_ui.short_minutes(120), '2h')

    def test_extension_html_js_ids_and_delimiters(self):
        html = Path('extension/blocked.html').read_text()
        blocked_js = Path('extension/blocked.js').read_text()
        bg_js = Path('extension/background.js').read_text()

        html_ids = set(re.findall(r'id="([^"]+)"', html))
        for ref_id in re.findall(r"getElementById\('([^']+)'\)", blocked_js):
            self.assertIn(ref_id, html_ids)

        for js_src in (blocked_js, bg_js):
            self.assertEqual(js_src.count('{'), js_src.count('}'))
            self.assertEqual(js_src.count('('), js_src.count(')'))
            self.assertEqual(js_src.count('['), js_src.count(']'))

    def test_launcher_and_browser_icon_assets(self):
        installer = Path('install.sh').read_text()
        self.assertIn('Icon=/usr/local/lib/focusdesk/extension/icon-256.png', installer)
        self.assertIn('extension/icon-*.png "$target/firefox/"', installer)
        for manifest in ('extension/manifest.json', 'firefox-manifest.json'):
            icons = json.loads(Path(manifest).read_text())['icons']
            for size, filename in icons.items():
                pixbuf = ui.GdkPixbuf.Pixbuf.new_from_file(str(Path('extension') / filename))
                self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), (int(size), int(size)))
        self.assertEqual(ui.GdkPixbuf.Pixbuf.new_from_file(str(version.ICON)).get_width(), 256)

    def test_version_and_installed_files(self):
        command = [sys.executable, 'desk.py', '--version']
        self.assertEqual(subprocess.check_output(command, text=True).strip(), version.LABEL)
        self.assertRegex(version.BUILD, r'^[a-f0-9]{8}$')
        for manifest in ('extension/manifest.json', 'firefox-manifest.json'):
            self.assertEqual(json.loads(Path(manifest).read_text())['version'], version.VERSION)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            installer = Path('install.sh').read_text()
            for name in version.DESKTOP_FILES:
                self.assertIn(name, installer)
                (target / name).write_bytes((version.ROOT / name).read_bytes())
            self.assertEqual(version.build_id(target), version.BUILD)
            (target / 'ui.py').write_text('# another version')
            self.assertNotEqual(version.build_id(target), version.BUILD)

    def test_popup_replacement_dismissal_and_actions(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        called = []
        first = ui.overlay('One', 'First popup')
        second = ui.overlay('Two', 'x' * 500, [('Start', lambda: called.append(1))], duration=0)
        self.assertFalse(first.get_visible())
        self.assertFalse(second.get_accept_focus())
        self.assertFalse(second.get_focus_on_map())
        self.assertLessEqual(second.get_preferred_width()[0], 420)
        row = second.get_child().get_children()[-1]
        row.get_children()[0].clicked()
        self.assertEqual(called, [1])
        self.assertFalse(second.get_visible())
        self.assertIsNone(ui._current_popup)

    def test_fullscreen_invitation_actions_and_timeout(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        self.addCleanup(ui.dismiss_popup)
        start = MagicMock()
        with patch.object(ui, '_place_overlay', return_value=False), patch.object(Gtk.Window, 'fullscreen') as full, \
             patch.object(GLib, 'timeout_add', return_value=0) as timer:
            w = ui.overlay('Ready?', 'Read', [('Start', start)], duration=25, fullscreen=True)
            full.assert_called_once()
            self.assertTrue(w.get_child().get_reveal_child())
            self.assertEqual(w.get_child().get_transition_duration(),
                             420 if w.get_settings().get_property('gtk-enable-animations') else 0)
            self.assertEqual(timer.call_args.args[0], 25000)
            timer.call_args.args[1]()
            self.assertFalse(w.get_visible())
            start.assert_not_called()
            w = ui.overlay('Ready?', 'Read', [('Start', start)], fullscreen=True)
            next(b for b in _find_widgets(w, Gtk.Button) if 'Start' in b.get_label()).clicked()
            start.assert_called_once()
            self.assertFalse(w.get_visible())

    def test_centered_prompt_keybindings_and_timeout(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        self.addCleanup(ui.dismiss_popup)
        called = []
        actions = [('Open work', lambda: called.append('open'))]

        def key(window, keyval):
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.keyval = keyval
            event.state = 0
            self.assertTrue(window.emit('key-press-event', event))
            self.assertFalse(window.get_visible())

        transition = ui.overlay('Focus', 'Task', actions, center=True, transition=True, step='x' * 500)
        self.assertTrue(transition.get_accept_focus())
        self.assertTrue(transition.get_focus_on_map())
        key(transition, Gdk.KEY_Return)
        self.assertFalse(called)
        invitation = ui.overlay('Start?', 'Task', actions, center=True)
        self.assertFalse(invitation.get_focus_on_map())
        key(invitation, Gdk.KEY_Return)
        prompt = ui.overlay('Break', 'Task', actions, center=True,
                            shortcuts=[('Done', lambda: called.append('done'))])
        key(prompt, Gdk.KEY_1)
        key(ui.overlay('Focus', 'Task', actions, center=True), Gdk.KEY_Escape)
        self.assertEqual(called, ['open', 'done'])
        with patch.object(GLib, 'timeout_add', return_value=0) as timer:
            prompt = ui.overlay('Focus', 'Task', actions, 4, center=True, transition=True)
            self.assertEqual(timer.call_args.args[0], 12000)
            timer.call_args.args[1]()
            self.assertFalse(prompt.get_visible())
            warn_prompt = ui.overlay('Partial protection', 'Task', actions, 8, center=True,
                                     transition=True, warning='Browser offline')
            self.assertEqual(timer.call_args.args[0], 12000)
            warn_prompt.destroy()

        mini = ui.MiniTimer(lambda: None, lambda: None)
        self.addCleanup(mini.destroy)
        mini.update_time('Focus  24:00', 'CP practice · Closed work')
        self.assertEqual(mini.timer.get_tooltip_text(), 'CP practice · Closed work')
        mini.update_time('Focus  23:59')
        self.assertEqual(mini.timer.get_tooltip_text(), 'Open Focusdesk')

        fake_layer = MagicMock()
        fake_layer.is_supported.return_value = True
        fake_layer.Layer.TOP = 1
        fake_layer.Layer.OVERLAY = 2
        fake_layer.Edge.TOP = 0
        fake_layer.Edge.RIGHT = 1
        fake_layer.KeyboardMode.NONE = 0
        fake_layer.KeyboardMode.EXCLUSIVE = 1
        fake_layer.KeyboardMode.ON_DEMAND = 2
        w = Gtk.Window()
        self.addCleanup(w.destroy)
        import gi.repository as gi_repo
        with patch.object(gi_repo, 'GtkLayerShell', fake_layer, create=True), \
             patch('gi.require_version'):
            ui._place_overlay(w, center=True, transition=True)
            fake_layer.set_keyboard_mode.assert_called_with(w, fake_layer.KeyboardMode.ON_DEMAND)
            stage = Gtk.Window()
            self.addCleanup(stage.destroy)
            ui._place_overlay(stage, center=True, fullscreen=True)
            for edge in (fake_layer.Edge.TOP, fake_layer.Edge.RIGHT, fake_layer.Edge.BOTTOM, fake_layer.Edge.LEFT):
                fake_layer.set_anchor.assert_any_call(stage, edge, True)
            fake_layer.set_exclusive_zone.assert_called_with(stage, -1)
            fake_layer.set_keyboard_mode.assert_called_with(stage, fake_layer.KeyboardMode.ON_DEMAND)

    def test_timer_bar_and_dialog_viewport(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        toggle = MagicMock()
        mini = ui.MiniTimer(lambda: None, lambda: None, toggle)
        self.addCleanup(mini.destroy)
        mini.update_time('Paused  09:07', 'x' * 300, 'paused')
        self.assertEqual(mini.clock.get_text(), '09:07')
        self.assertLess(mini.get_preferred_width()[1], 540)
        self.assertEqual(mini.toggle.get_label(), 'Resume')
        mini.toggle.clicked()
        toggle.assert_called_once()
        mini.update_time('Break  05:00', 'Proof', 'break')
        self.assertFalse(mini.toggle.get_visible())
        dialog = Gtk.Dialog()
        self.addCleanup(dialog.destroy)
        dialog.add_button('Close', Gtk.ResponseType.CLOSE)
        scroll = ui.goal_ui.wrap_dialog_content(dialog, Gtk.Label(label='word ' * 500, wrap=True))
        dialog.show_all()
        self.assertGreaterEqual(scroll.get_min_content_width(), 400)
        self.assertTrue(scroll.get_propagate_natural_width())
        self.assertLessEqual(scroll.get_max_content_height(), 600)
        self.assertFalse(dialog.get_widget_for_response(Gtk.ResponseType.CLOSE).is_ancestor(scroll))

    def test_grid_shift_click_preserves_note_and_plain_click_opens_details(self):
        from types import SimpleNamespace
        page = SimpleNamespace(app=MagicMock(), _occurrence_dialog=MagicMock())
        occ = {'attendance_note': 'Lecture 5', 'attendance_status': 'Present'}
        event = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
        event.button = 1
        event.state = Gdk.ModifierType.SHIFT_MASK
        with patch.object(Gtk, 'get_current_event', return_value=event):
            academics_ui.TimetablePage._grid_clicked(page, occ)
            page.app.mark_class_attendance.assert_called_once_with(occ, 'Present', note='Lecture 5')
            page._occurrence_dialog.assert_not_called()
            event.state = 0
            academics_ui.TimetablePage._grid_clicked(page, occ)
            page._occurrence_dialog.assert_called_once_with(occ)

    def test_cli_help_status_and_unknown(self):
        res = subprocess.run([sys.executable, 'desk.py', '--help'], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0)
        self.assertIn('Usage:', res.stdout)

        bad = subprocess.run([sys.executable, 'desk.py', 'bogus-cmd'], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_RUNTIME_DIR=tmp)
            down = subprocess.run([sys.executable, 'desk.py', 'status'], capture_output=True, text=True, env=env)
            self.assertEqual(down.returncode, 1)

            fdir = Path(tmp) / 'focusdesk'
            fdir.mkdir()
            (fdir / 'status.json').write_text(
                json.dumps(
                    {
                        'phase': 'focus',
                        'remaining_seconds': 125,
                        'profile': 'research',
                        'task': 'Write tests',
                        'paused': False,
                        'browsers': 1,
                        'cosmic_ready': True,
                    }
                )
            )
            up = subprocess.run([sys.executable, 'desk.py', 'status'], capture_output=True, text=True, env=env)
            self.assertEqual(up.returncode, 0)
            self.assertIn('focus (02:05)', up.stdout)
            self.assertIn('Write tests', up.stdout)
            self.assertIn('unversioned', up.stdout)
            self.assertIn(version.LABEL, up.stdout)
            (fdir / 'status.json').write_text(json.dumps({'updated_at': time.time() - 90}))
            stale = subprocess.run([sys.executable, 'desk.py', 'status'], capture_output=True, text=True, env=env)
            self.assertEqual(stale.returncode, 1)
            self.assertIn('stale', stale.stdout)
            self.assertNotIn('Running:', stale.stdout)

    def test_goal_setup_log_and_timer(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = desk.App(conf_dir=root/'conf', data_dir=root/'data', run_dir=root/'run',
                           guard_fn=lambda op='status', minutes=0: {'end': int(time.time()) + minutes * 60, 'domains': []},
                           enable_tray=False, enable_desktop=False, enable_timer=False)
            self.addCleanup(app.db.close)
            self.addCleanup(app.lock.close)
            self.addCleanup(app.cmd.close)
            self.addCleanup(ui.dismiss_popup)
            app.desktop = FakeDesktop()
            app.clients = lambda: [{'family': 'chromium'}]
            app.dashboard()
            win = app.window
            self.addCleanup(win.destroy)
            win.nav_buttons[5].clicked()
            with patch.object(win, '_refresh_today_card') as today, patch.object(app, 'clients', return_value=[]) as clients:
                win.refresh_all()
                today.assert_not_called()
                self.assertIn(0, win._dirty_pages)
                clients.reset_mock()
                win.tick_update()
                win.tick_update()
                clients.assert_called_once()
                win.nav_buttons[0].clicked()
                today.assert_called_once()
                self.assertNotIn(0, win._dirty_pages)
            win.nav_buttons[5].clicked()

            def respond(title, update):
                dialog = next(d for d in Gtk.Window.list_toplevels() if d.get_title() == title)
                try:
                    update(dialog.get_content_area())
                finally:
                    dialog.response(Gtk.ResponseType.OK)
                return False

            def goal_fields(area):
                self.assertTrue(_find_widgets(area, Gtk.ScrolledWindow))
                grid = _find_widgets(area, Gtk.Grid)[0]
                grid.get_child_at(1, 0).set_text('Practice')
                grid.get_child_at(1, 1).set_text('Choose one problem')
            GLib.idle_add(respond, 'New goal', goal_fields)
            win.goals_page.edit()
            goal = goals.all_goals(app.db)[0]
            self.assertEqual(goal['name'], 'Practice')
            self.assertTrue(win.next_goal.get_visible())

            def log_fields(area):
                row = next(w for w in _find_widgets(area, Gtk.Box) if
                           any(isinstance(child, Gtk.SpinButton) for child in w.get_children()))
                row.get_children()[1].set_value(12)
            GLib.idle_add(respond, 'Log work', log_fields)
            win._work_dialog(goal=goal)
            self.assertEqual(goals.reports(app.db)[0]['today'], 720)
            win.start_goal(goal)
            while app.starting:
                Gtk.main_iteration_do(False)
            self.assertEqual(win.notebook.get_current_page(), 0)
            self.assertEqual(app.cue(), 'Choose one problem')
            self.assertEqual(worklog.get(app.db, app.state['work_id'])['goal_id'], goal['id'])
            app.finish_early(take_break=True)
            win.outcome_buttons['Done'].clicked()
            self.assertEqual(goals.reports(app.db)[0]['done'], 1)
            app.skip_break()
            win.goal_choice.set_active_id(str(goal['id']))
            win.goal_entry.set_text('Round 2')
            win._on_start_clicked()
            while app.starting:
                Gtk.main_iteration_do(False)
            self.assertEqual(worklog.get(app.db, app.state['work_id'])['goal_id'], goal['id'])
            app.stop()
            hid = goals.save(app.db, 'Read one chapter', 'daily', 'results', 1)
            win.nav_buttons[5].clicked()
            win.goals_page.check_in(goals.get(app.db, hid))
            habit = next(g for g in goals.reports(app.db) if g['id'] == hid)
            self.assertTrue(habit['met'])
            self.assertEqual(habit['total'], 0)
            win.goals_page.expanded.add(hid)
            win.goals_page.refresh()
            self.assertEqual(len(worklog.list_work(app.db, goal_id=hid)), 1)

    def test_dashboard_interactive_callbacks_and_tabs(self):
        ok, _ = Gtk.init_check([])
        if not ok:
            self.skipTest('No graphical display available')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard_end = [0]

            def fake_guard(op='status', minutes=None):
                if op == 'start':
                    guard_end[0] = int(time.time()) + minutes * 60
                elif op == 'extend':
                    guard_end[0] += minutes * 60
                elif op == 'stop':
                    guard_end[0] = 0
                return {'end': guard_end[0], 'domains': ['youtube.com'] if guard_end[0] else []}

            app = desk.App(
                conf_dir=root / 'conf',
                data_dir=root / 'data',
                run_dir=root / 'run',
                guard_fn=fake_guard,
                enable_tray=False,
                enable_desktop=False,
                enable_timer=False,
            )
            app.desktop = FakeDesktop()
            today_base = int(dt.datetime.combine(dt.date.today(), dt.time(9, 0)).timestamp())
            app.db.executemany(
                'INSERT INTO activity VALUES (?,?,?,?)',
                [
                    (today_base, 120, 'com.system76.CosmicTerm', ''),
                    (today_base + 120, 90, 'google-chrome', 'arxiv.org'),
                    (today_base + 210, 240, 'Idle', ''),
                ],
            )
            app.db.execute(
                "INSERT INTO sessions(start, finish, task, profile, outcome, note, fatigue, planned_minutes, status) VALUES (?,?,?,?,?,?,?,?,?)",
                (today_base - 86400, today_base - 84900, 'Draft intro', 'research', 'Made progress', 'Add chart', 2, 25, 'completed'),
            )
            app.db.commit()

            app.dashboard()
            win = app.window

            self.assertEqual(win.version_btn.get_label(), 'v' + version.VERSION)
            win.version_btn.clicked()
            self.assertEqual(win.notebook.get_current_page(), 4)
            about = win.setup_box.get_children()[0].get_children()[0]
            self.assertEqual(about.get_text(), version.LABEL)
            with patch.object(version, 'build_id', return_value='abc12345'):
                win.version_btn.clicked()
                build = win.setup_box.get_children()[0].get_children()
                self.assertIn('abc12345', build[-1].get_text())
                self.assertEqual(build[0].get_text(), version.LABEL)
            ui.dismiss_popup()
            win._preview_popup()
            preview = ui._current_popup
            self.assertFalse(preview.get_accept_focus())
            win._preview_popup()
            self.assertIs(ui._current_popup, preview)
            ui.dismiss_popup()
            self.assertEqual(app.state, {})
            win.nav_buttons[0].clicked()
            self.assertEqual(win.notebook.get_current_page(), 0)
            self.assertFalse(win.subnav.get_visible())
            self.assertIs(win.capture_row.get_parent(), win.saved_box)
            win.nav_buttons[8].clicked()
            self.assertEqual(win.notebook.get_current_page(), 8)
            self.assertFalse(win.subnav.get_visible())
            win.nav_buttons[0].clicked()
            with patch.object(Gtk.Dialog, 'run', return_value=Gtk.ResponseType.CLOSE):
                win._quick_guide()
            self.assertFalse(win.plan_expand.get_expanded())
            win.plan_expand.set_expanded(True)
            self.assertTrue(win.plan_box.get_children())
            win.plan_expand.set_expanded(False)

            # Ready tab interactions: duration, profile, subtasks, parking lot
            win.plan_details.set_active(True)
            # Calling clicked() also works on controls hidden by a parent.
            for control in (win.minutes_spin, win.break_spin, win.preset_btns[10], win.prof_btns['closed']):
                self.assertTrue(control.get_mapped(), control.get_accessible().get_name())
            win.preset_btns[10].clicked()
            win.prof_btns['closed'].clicked()
            self.assertTrue(win.min_browsers_toggle.get_visible())
            self.assertTrue(win.min_browsers_toggle.get_mapped())
            win.plan_details.set_active(False)
            win.refresh_all()
            self.assertEqual(win.selected_minutes, 10)
            self.assertEqual(win.selected_profile, 'closed')

            win.step_entry.set_text('Verify tensor dims')
            win._add_step()
            self.assertEqual(len(core.list_subtasks(app.db, task=win._current_task_name())), 1)

            win.park_entry.set_text('Check CS747 syllabus')
            win._add_park()
            parked = core.list_park_items(app.db)
            self.assertEqual(parked[0]['text'], 'Check CS747 syllabus')
            win._use_park_as_goal(parked[0])
            self.assertEqual(win.goal_entry.get_text(), 'Check CS747 syllabus')

            # A click activates the dashboard, but the selected window ID stays bound.
            app.desktop.windows = {1: {'app': 'zapfast'}, 2: {'app': 'focusdesk'}, 3: {'app': 'zapfast'}}
            app.desktop.app = 'focusdesk'
            win.nav_buttons[1].clicked()
            self.assertEqual(len(win.open_apps.get_children()), 1)
            win.open_apps.get_children()[0].get_children()[1].clicked()
            self.assertIn('zapfast', app.cfg['blocked_apps'])
            self.assertNotIn('focusdesk', app.cfg['blocked_apps'])
            win.open_apps.get_children()[0].get_children()[1].clicked()
            self.assertNotIn('zapfast', app.cfg['blocked_apps'])
            win.version_btn.clicked()
            with patch.object(app, 'clients', return_value=[{'family':'chromium'}]):
                win.tick_update()
                self.assertIn('Connected (1)', win.browser_status.get_text())
            win.nav_buttons[0].clicked()
            # Rules & Schedule callbacks
            win._set_profile('research')
            app.modify_list_rule('blocked_sites', 'reddit.com', remove=False)
            self.assertIn('reddit.com', app.cfg['blocked_sites'])
            win.sched_time_entry.set_text('14:30')
            win.sched_task_entry.set_text('Afternoon sprint')
            win._add_schedule_slot()
            self.assertEqual(len(app.cfg['schedule']), 2)
            win._toggle_schedule_slot(1)
            self.assertFalse(app.cfg['schedule'][1]['enabled'])
            win._remove_schedule_slot(1)
            self.assertEqual(len(app.cfg['schedule']), 1)

            self.assertTrue(win.quiet_chk.get_active())
            win.quiet_chk.set_active(False)
            win.daily_goal_spin.set_value(180)
            win.cooldown_spin.set_value(5)
            win._save_behavior_settings()
            self.assertFalse(app.cfg['quiet_popups'])
            self.assertTrue(win.inline.get_visible())
            self.assertEqual(app.cfg['daily_goal_minutes'], 180)
            self.assertEqual(app.cfg['stop_cooldown_seconds'], 5)
            with patch.object(app, 'update_config', return_value=False), patch.object(win, 'feedback') as feedback:
                win._save_behavior_settings()
                self.assertIn('Could not save', feedback.call_args.args[0])

            # Focus lifecycle & stop cooldown circuit breaker
            app.start(overrides={'task': 'Check CS747 syllabus', 'minutes': 10, 'profile': 'research'}, sync=True)
            self.assertFalse(win.today_card.get_visible())
            self.assertFalse(win.park_expand.get_visible())
            self.assertIsNot(win.capture_row.get_parent(), win.saved_box)
            win.started_btn.clicked()
            self.assertFalse(win.started_btn.get_visible())
            self.assertTrue(win.waiting_btn.get_visible())
            win.stuck_btn.clicked()
            self.assertTrue(win.note_row.get_visible())
            self.assertTrue(win.active_note_entry.get_text())
            win.active_note_entry.set_text('Finished problem 1')
            win._save_active_note()
            self.assertEqual(app.state['carry_note'], 'Finished problem 1')

            win._request_stop()
            self.assertGreater(win._stop_cooldown_until, 0)
            win.tick_update()
            win._cancel_stop()
            self.assertEqual(win._stop_cooldown_until, 0)
            win._confirm_stop()
            self.assertEqual(app.state, {})

            # Break + reflection
            app.start(overrides={'task': 'Write proof', 'minutes': 25, 'profile': 'research'}, sync=True)
            win.nav_buttons[1].clicked()
            app.finish_early(take_break=True)
            actions = ui._current_popup.get_child().get_children()[-1]
            actions.get_children()[0].clicked()
            self.assertEqual(win.notebook.get_current_page(), 0)
            self.assertFalse(win.today_card.get_visible())
            self.assertFalse(win.active_box.get_visible())
            win.break_note.set_text('Continue Lemma 2')
            win._save_break_reflection()
            self.assertEqual(core.recent_sessions(app.db)[0]['note'], 'Continue Lemma 2')

            self.assertEqual(core.recent_sessions(app.db)[0]['outcome'], '')
            win.break_result.set_text('Solved base case')
            win.outcome_buttons['Progress'].clicked()
            item = worklog.get(app.db, app.state['work_id'])
            self.assertEqual(item['outcome'], 'Progress')
            self.assertEqual(item['result'], 'Solved base case')
            self.assertEqual(item['action'], 'Continue Lemma 2')
            win.notebook.set_current_page(8)
            win.notebook.set_current_page(0)
            self.assertEqual(win.break_result.get_text(), 'Solved base case')
            self.assertTrue(win.outcome_buttons['Progress'].get_style_context().has_class('fd-pill-active'))
            worklog.create(app.db, 'Prepare the next report', 'research')
            win.outcome_buttons['Done'].clicked()
            self.assertTrue(win.break_next_btn.get_visible())
            self.assertFalse(win.continue_btn.get_visible())
            app.skip_break()
            self.assertIsNone(win.selected_work)
            self.assertTrue(win.ready_box.get_visible())

            # Save a one-off plan using the actual dialog.
            win.goal_entry.set_text('Prepare report')
            win.first_entry.set_text('Open results')
            def save_plan():
                for dialog in Gtk.Window.list_toplevels():
                    if dialog.get_title() in ('Set reminder', 'Plan tomorrow'):
                        day = _find_widgets(dialog.get_content_area(), ui.DatePicker)[-1]
                        day.set_text((dt.date.today() + dt.timedelta(days=1)).isoformat())
                        _find_widgets(dialog.get_content_area(), ui.TimePicker)[-1].set_text('11:15')
                        dialog.response(Gtk.ResponseType.OK)
                        return False
                return False
            # A reminder for a different task must keep its own action and mode.
            other = worklog.create(app.db, 'Other task', 'research', action='Own step')
            GLib.idle_add(save_plan)
            win._work_dialog(worklog.get(app.db, other), plan=True)
            self.assertEqual(worklog.get(app.db, other)['action'], 'Own step')
            self.assertEqual(win.first_entry.get_text(), 'Open results')
            self.assertIsNotNone(worklog.pending_for(app.db, other))
            GLib.idle_add(save_plan)
            win._work_dialog(worklog.get(app.db, other), plan=True, tomorrow=True)
            tomorrow = worklog.pending_for(app.db, other)
            self.assertFalse(tomorrow['automatic'])
            self.assertEqual(dt.date.fromtimestamp(tomorrow['due']), dt.date.today() + dt.timedelta(days=1))
            worklog.update(app.db, other, outcome='Done')
            GLib.idle_add(save_plan)
            win._plan_ready()
            planned = worklog.get(app.db, win.selected_work)
            self.assertEqual(planned['action'], 'Open results')
            self.assertFalse(worklog.pending_for(app.db, planned['id'])['automatic'])
            win._set_profile('research')
            win._on_start_clicked(10)
            while app.starting:
                Gtk.main_iteration_do(False)
            self.assertEqual(app.state['work_id'], planned['id'])
            self.assertIsNotNone(worklog.pending_for(app.db, planned['id']))
            self.assertTrue(win.emergency_btn.get_visible())
            win.emergency_btn.clicked()
            self.assertEqual(guard_end[0], 0)
            self.assertFalse(app.state)

            # A blocked break keeps the draft through cancellation and resumes by ID.
            wid = worklog.create(app.db, 'Lab', 'research', resource='https://example.org')
            worklog.create(app.db, 'Lab', 'research')
            app.start(overrides={'work_id': wid}, sync=True)
            app.finish_early(take_break=True)
            win.outcome_buttons['Blocked'].clicked()
            self.assertTrue(win.break_waiting_btn.get_visible())
            win.break_note.set_text('Check units')
            win.break_result.set_text('Waiting for data')
            with patch.object(Gtk.Dialog, 'run', return_value=Gtk.ResponseType.CANCEL):
                win.break_waiting_btn.clicked()
            self.assertEqual(win.break_note.get_text(), 'Check units')

            def enter_reason():
                dialog = next(d for d in Gtk.Window.list_toplevels() if d.get_title() == 'Waiting on…')
                entry = _find_widgets(dialog, Gtk.Entry)[0]
                entry.set_text('TA')
                entry.emit('activate')
                return False

            GLib.idle_add(enter_reason)
            win.break_waiting_btn.clicked()
            self.assertFalse(win.continue_btn.get_visible())
            app.skip_break()
            self.assertEqual(worklog.list_waiting(app.db)[0]['id'], wid)
            win.waiting_expand.set_expanded(True)
            _find_widgets(win.waiting_list_box, Gtk.Button)[0].clicked()
            self.assertEqual(win.selected_work, wid)
            self.assertEqual(win.first_entry.get_text(), 'Check units')
            win.start_btn.clicked()
            while app.starting:
                Gtk.main_iteration_do(False)
            self.assertEqual(app.state['work_id'], wid)
            self.assertEqual(worklog.get(app.db, wid)['result'], 'Waiting for data')
            self.assertEqual(app.db.execute('SELECT count(*) FROM sessions WHERE work_id=?', (wid,)).fetchone()[0], 2)
            app.stop()

            # Plan and review a comparison through the actual Insights dialogs.
            win.notebook.set_current_page(2)
            win.study_expand.set_expanded(True)

            def submit_study(title, changes):
                dialog = next(d for d in Gtk.Window.list_toplevels() if d.get_title() == title)
                grid = _find_widgets(dialog.get_content_area(), Gtk.Grid)[0]
                for row, value in changes.items():
                    widget = grid.get_child_at(1, row)
                    if isinstance(widget, Gtk.Entry):
                        widget.set_text(value)
                    else:
                        widget.set_active(value)
                dialog.response(Gtk.ResponseType.OK)
                return False

            GLib.idle_add(submit_study, 'Plan two study days', {1: 'Plot A', 3: 'Plot B'})
            win._plan_study()
            self.assertEqual(len(study.days(app.db)), 2)
            days = [(dt.date.today() - dt.timedelta(days=n)).isoformat() for n in (4, 2)]
            study.plan_pair(app.db, days, ['Plot C', 'Plot D'], '10:00', 50, 'research', now=0)
            win._refresh_study()
            self.assertIn('2 awaiting review', win.study_expand.get_label())
            day = study.days(app.db)[2]
            GLib.idle_add(submit_study, 'Review study day', {0: 2, 1: '9', 2: '0'})
            win._report_study(day)
            self.assertEqual(study.days(app.db)[2]['outcome'], 'Finished later')
            self.assertEqual(worklog.get(app.db, day['work_id'])['outcome'], 'Done')
            self.assertIn('1 awaiting review', win.study_expand.get_label())

            # Switch across all tabs and exercise Timeline paper relabel
            for idx in range(win.notebook.get_n_pages()):
                win.notebook.set_current_page(idx)
                win.refresh_all()
            cid = academics.save_course(app.db, 'Algorithms', code='CS 218')
            academics.save_slot(app.db, cid, dt.date.today().weekday(), '09:00', '10:00', room='LH 1')
            worklog.create(app.db, 'Problem set 1', 'research', source='course', course_id=cid, kind='assignment')
            win.nav_buttons[6].clicked()
            self.assertEqual(win.notebook.get_current_page(), 6)
            win.notebook.set_current_page(7)
            win.notebook.set_current_page(8)
            win.nav_buttons[2].clicked()
            win.notebook.set_current_page(3)
            win._toggle_tl_grouped()
            win._mark_latest_paper()
            self.assertGreater(core.metrics(app.db, days=1)['paper_seconds'], 0)

            toast = ui.overlay('Test toast', 'Body text', [('Action', lambda: None)], duration=1)
            toast.destroy()
            win.destroy()
            app.cmd.close()
            app.lock.close()
            app.db.close()

    @patch('academics.suggestion_window', return_value=None)
    def test_next_up_start_and_course_work_duration(self, window):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = core.setup(root, root, root)
            self.addCleanup(db.close)

            calls = []
            sched_calls = []
            app = SimpleNamespace(
                db=db,
                state={},
                starting=False,
                cfg={'minutes': 25, 'profile': 'research'},
                start=lambda overrides=None, **kw: calls.append(overrides),
                schedule_action=lambda key, action, slot=None: sched_calls.append((key, action)),
            )
            win = SimpleNamespace(
                app=app,
                notebook=SimpleNamespace(set_current_page=lambda _i: None),
                selected_minutes=45,
                selected_profile='research',
                feedback=lambda *_a: None,
            )
            win._select_work = lambda item: setattr(win, 'selected_minutes', app.cfg['minutes']) or setattr(
                win, 'selected_profile', item['profile'] if item else app.cfg['profile']
            )
            win._set_duration = lambda m: setattr(win, 'selected_minutes', m)
            win._set_profile = lambda p: setattr(win, 'selected_profile', p)
            win.start_goal = lambda g, minutes=10, profile=None: ui.DashboardWindow.start_goal(
                win, g, minutes=minutes, profile=profile
            )

            cid = academics.save_course(db, 'Systems', code='CS 601')
            wid = worklog.create(db, 'Lab 1', 'closed', source='course', course_id=cid, action='Run tests')
            aid = academics.save_assessment(
                db, cid, 'Quiz 1', due_day=dt.date.today().isoformat(), due_time='20:00'
            )
            gid = goals.save(db, 'Daily reading', 'daily', 'minutes', 30, action='Read section 1')

            # start_course_work uses selected_minutes by default (not 10)
            ui.DashboardWindow.start_course_work(win, 'Lab 1', work_id=wid)
            self.assertEqual(calls[-1]['work_id'], wid)
            self.assertEqual(calls[-1]['minutes'], 45)

            # start_goal keeps explicit 10 min default when called without minutes
            goal = goals.get(db, gid)
            ui.DashboardWindow.start_goal(win, goal)
            self.assertEqual(calls[-1]['minutes'], 10)
            self.assertEqual(calls[-1]['goal_id'], gid)

            window.side_effect = [dict(in_class=False, in_meal=True, label='Lunch', ends_at='14:00', suggested_minutes=0), None]
            before = len(calls)
            ui.DashboardWindow._start_next_up(win, {'kind': 'work', 'work_id': wid})
            self.assertEqual(len(calls), before + 1)
            window.side_effect = None
            # _start_next_up handles work, assessment (creating prep task), and goal with selected_minutes
            win.selected_minutes = 50
            win.selected_profile = 'research'
            ui.DashboardWindow._start_next_up(win, {
                'kind': 'work', 'work_id': wid, 'profile': 'closed', 'action': 'Run tests',
            })
            self.assertEqual(calls[-1]['work_id'], wid)
            self.assertEqual(calls[-1]['minutes'], 50)
            self.assertEqual(calls[-1]['profile'], 'closed')

            ui.DashboardWindow._start_next_up(win, {
                'kind': 'assessment', 'assessment_id': aid, 'profile': 'research', 'action': 'Prep quiz',
            })
            prep_wid = academics.list_assessments(db, cid)[0]['work_id']
            self.assertIsNotNone(prep_wid)
            self.assertEqual(calls[-1]['work_id'], prep_wid)
            self.assertEqual(calls[-1]['minutes'], 50)

            ui.DashboardWindow._start_next_up(win, {
                'kind': 'goal', 'goal_id': gid, 'profile': 'research', 'action': 'Read section 1',
            })
            self.assertEqual(calls[-1]['goal_id'], gid)
            self.assertEqual(calls[-1]['minutes'], 50)

    def test_palette_items_candidates_and_filtering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = core.setup(root, root, root)
            self.addCleanup(db.close)

            cid = academics.save_course(
                db, 'Algorithms', code='CS 218', resource='https://algo.example/notes'
            )
            archived_cid = academics.save_course(db, 'Old Seminar', code='CS 099')
            academics.archive_course(db, archived_cid, True)

            open_wid = worklog.create(
                db, 'Problem set 1', 'research', source='course', course_id=cid, kind='assignment'
            )
            done_wid = worklog.create(
                db, 'Finished homework', 'research', source='course', course_id=cid, kind='assignment'
            )
            worklog.update(db, done_wid, outcome='Done')

            upcoming_day = (dt.date.today() + dt.timedelta(days=5)).isoformat()
            past_day = (dt.date.today() - dt.timedelta(days=5)).isoformat()
            academics.save_assessment(db, cid, 'Midterm Exam', kind='Exam', due_day=upcoming_day, due_time='10:00')
            academics.save_assessment(db, cid, 'Graded Quiz', kind='Quiz', due_day=upcoming_day, score=90.0)
            academics.save_assessment(db, cid, 'Past Quiz', kind='Quiz', due_day=past_day)

            gid = goals.save(db, 'Daily reading', 'daily', 'minutes', 30, action='Read 15 pages')
            archived_gid = goals.save(db, 'Old goal', 'daily', 'results', 1)
            goals.archive(db, archived_gid, True)

            all_ready = ui.palette_items(db)
            titles = {item['title'] for item in all_ready}
            kinds = {item['kind'] for item in all_ready}
            self.assertEqual(kinds, {'work', 'assessment', 'goal', 'course', 'command'})

            self.assertIn('Problem set 1', titles)
            self.assertNotIn('Finished homework', titles)
            self.assertIn('CS 218 · Midterm Exam', titles)
            self.assertNotIn('CS 218 · Graded Quiz', titles)
            self.assertNotIn('CS 218 · Past Quiz', titles)
            self.assertIn('Daily reading', titles)
            self.assertNotIn('Old goal', titles)
            self.assertIn('CS 218 · Algorithms', titles)
            self.assertNotIn('CS 099 · Old Seminar', titles)

            work_entry = next(i for i in all_ready if i['work_id'] == open_wid)
            self.assertEqual(work_entry['resource'], 'https://algo.example/notes')

            # Phase-gated commands
            self.assertIn('Start focus', titles)
            self.assertIn('Park a thought', titles)
            self.assertNotIn('End session early', titles)
            self.assertNotIn('Make it smaller', titles)
            self.assertNotIn('Extend +5 min', titles)
            for _, tab_name, _ in ui.PALETTE_TABS:
                self.assertIn(f'Switch to {tab_name}', titles)

            focus_titles = {i['title'] for i in ui.palette_items(db, phase='focus')}
            self.assertNotIn('Start focus', focus_titles)
            self.assertIn('Pause focus', focus_titles)
            paused_titles = {i['title'] for i in ui.palette_items(db, phase='paused')}
            self.assertIn('Resume focus', paused_titles)
            self.assertNotIn('Start focus', paused_titles)
            self.assertNotIn('Extend +5 min', paused_titles)
            self.assertIn('Extend +5 min', focus_titles)
            self.assertIn('End session early', focus_titles)
            self.assertIn('Make it smaller', focus_titles)

            break_titles = {i['title'] for i in ui.palette_items(db, phase='break', extended=False)}
            self.assertIn('Extend +5 min', break_titles)
            break_ext_titles = {i['title'] for i in ui.palette_items(db, phase='break', extended=True)}
            self.assertNotIn('Extend +5 min', break_ext_titles)

            # Case-insensitive filtering by title, course/goal label, kind, and multi-token
            by_title = ui.palette_items(db, 'PROBLEM SET')
            self.assertEqual([i['title'] for i in by_title], ['Problem set 1'])

            by_course_code = ui.palette_items(db, 'cs218')
            self.assertEqual({i['kind'] for i in by_course_code}, {'work', 'assessment', 'course'})

            by_kind = ui.palette_items(db, 'assessment')
            self.assertCountEqual([i['title'] for i in by_kind], ['CS 218 · Midterm Exam', 'New assessment'])
            for title in ('New task', 'New assessment', 'New course by slot'):
                self.assertIn(title, focus_titles)

            by_goal = ui.palette_items(db, 'DAILY READING')
            self.assertEqual([i['goal_id'] for i in by_goal], [gid])

            by_tokens = ui.palette_items(db, 'switch timeline')
            self.assertEqual([i['title'] for i in by_tokens], ['Switch to Timeline'])

            self.assertEqual(ui.palette_items(db, 'definitely_no_match_xyz'), [])

    def test_keyboard_shortcuts_headless(self):
        from types import SimpleNamespace

        events = []
        pages = []
        clicked_outcomes = []
        focus_widget = [None]

        win = SimpleNamespace(
            app=SimpleNamespace(
                state={'phase': 'ready'},
                extend=lambda: events.append('extend'),
            ),
            notebook=SimpleNamespace(
                get_current_page=lambda: pages[-1] if pages else 0,
                set_current_page=lambda p: pages.append(p),
            ),
            break_extend_btn=SimpleNamespace(get_visible=lambda: True),
            outcome_buttons={
                'Done': SimpleNamespace(clicked=lambda: clicked_outcomes.append('Done')),
                'Progress': SimpleNamespace(clicked=lambda: clicked_outcomes.append('Progress')),
                'Blocked': SimpleNamespace(clicked=lambda: clicked_outcomes.append('Blocked')),
            },
            _preedit={}, get_focus=lambda: focus_widget[0],
            open_palette=lambda: events.append('palette'),
            tasks_page=SimpleNamespace(_task_dialog=lambda: events.append('new task')),
            _focus_park_entry=lambda: events.append('park'),
            _capture_task=lambda: events.append('new task'),
            _on_start_clicked=lambda: events.append('start'),
        )

        def press(keyval, state=0):
            return ui.DashboardWindow._on_key_press(win, win, SimpleNamespace(keyval=keyval, state=state))

        ctrl = int(Gdk.ModifierType.CONTROL_MASK)
        alt = int(Gdk.ModifierType.MOD1_MASK)

        # Ctrl+K and Ctrl+P work even when focused in an Entry
        focus_widget[0] = MagicMock(spec=Gtk.Entry)
        self.assertTrue(press(Gdk.KEY_k, ctrl))
        self.assertTrue(press(Gdk.KEY_p, ctrl))
        self.assertEqual(events, ['palette', 'park'])
        self.assertTrue(press(Gdk.KEY_n, ctrl))
        self.assertEqual(events[-1], 'new task')

        # Alt+1..9 map to visible nav order
        for idx, expected_page in enumerate(ui.NAV_TAB_ORDER):
            self.assertTrue(press(Gdk.KEY_1 + idx, alt))
            self.assertEqual(pages[-1], expected_page)

        win._preedit = {}
        win.goal_entry, win.first_entry, win.start_btn = focus_widget[0], None, None
        win.plan_details = SimpleNamespace(get_active=lambda: False)
        # Ctrl+Enter in ready on Focus tab vs another tab
        pages.append(1)
        self.assertFalse(press(Gdk.KEY_Return, ctrl))
        pages.append(0)
        self.assertTrue(press(Gdk.KEY_Return, ctrl))
        self.assertEqual(events[-1], 'start')

        # Break phase: Ctrl+Enter extends, 1/2/3 select outcomes only outside text inputs
        win.app.state = {'phase': 'break'}
        self.assertTrue(press(Gdk.KEY_Return, ctrl))
        self.assertEqual(events[-1], 'extend')

        focus_widget[0] = MagicMock(spec=Gtk.Entry)
        self.assertFalse(press(Gdk.KEY_1, 0))
        focus_widget[0] = MagicMock(spec=Gtk.TextView)
        self.assertFalse(press(Gdk.KEY_2, 0))
        focus_widget[0] = MagicMock(spec=Gtk.SpinButton)
        self.assertFalse(press(Gdk.KEY_3, 0))
        self.assertEqual(clicked_outcomes, [])

        focus_widget[0] = None
        self.assertTrue(press(Gdk.KEY_1, 0))
        self.assertTrue(press(Gdk.KEY_2, 0))
        self.assertTrue(press(Gdk.KEY_3, 0))
        self.assertEqual(clicked_outcomes, ['Done', 'Progress', 'Blocked'])

        # Escape dismisses popup only when active
        self.assertFalse(press(Gdk.KEY_Escape, 0))
        with patch.object(ui, '_current_popup', object()), patch.object(ui, 'dismiss_popup') as mock_dismiss:
            self.assertTrue(press(Gdk.KEY_Escape, 0))
            mock_dismiss.assert_called_once()

    def test_attendance_review_and_shortfall_navigation(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        app = desk.App(conf_dir=root / 'conf', data_dir=root / 'data', run_dir=root / 'run',
                       guard_fn=lambda *a: {'end': 0, 'domains': []},
                       enable_tray=False, enable_desktop=False, enable_timer=False)
        self.addCleanup(app.db.close)
        self.addCleanup(app.lock.close)
        self.addCleanup(app.cmd.close)
        app.desktop = FakeDesktop()
        today = dt.date.today()
        cid = academics.save_course(app.db, 'Physics', start_day=(today - dt.timedelta(days=14)).isoformat())
        for age in (1, 8, 12):
            day = (today - dt.timedelta(days=age)).isoformat()
            academics.add_extra_class(app.db, cid, day, '09:00', '10:00', note='Bring notebook')
        app.dashboard()
        win = app.window
        self.addCleanup(win.destroy)
        page = win.timetable_page
        page.week_offset = -1

        def settle():
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)

        settle()
        next(b for b in _find_widgets(win.class_banner, Gtk.Button)
             if b.get_label() == '3 unmarked classes').clicked()
        settle()
        self.assertEqual(win.notebook.get_current_page(), 6)
        self.assertTrue(page.unmarked_expanded)
        self.assertIs(win.get_focus(), page._review_buttons[0])
        page.get_vadjustment().set_value(20)
        offset = page.get_vadjustment().get_value()
        win.get_focus().clicked()
        settle()
        self.assertEqual(len(page._review_buttons), 2)
        self.assertIs(win.get_focus(), page._review_buttons[0])
        self.assertAlmostEqual(page.get_vadjustment().get_value(), offset, delta=1)
        win.get_focus().clicked()
        settle()
        self.assertEqual(len(page._review_buttons), 1)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_z
        event.state = Gdk.ModifierType.CONTROL_MASK
        self.assertTrue(win._on_key_press(win, event))
        settle()
        remaining = academics.unmarked_classes(app.db)
        self.assertEqual(len(remaining), 2)
        self.assertEqual(remaining[0]['attendance_note'], 'Bring notebook')
        self.assertTrue(page.unmarked_expanded)

        win.notebook.set_current_page(0)
        worklog.create(app.db, 'Quiz', 'research')
        wid = worklog.create(app.db, 'Quiz', 'research')
        aid = academics.save_assessment(app.db, cid, 'Quiz', due_day=today.isoformat())
        box = Gtk.Box()
        shortfalls = [dict(title='Quiz', minutes=25, work_id=wid), dict(title='Quiz', minutes=50, assessment_id=aid)]
        planning_ui.render_plan(box, {'shortfalls': shortfalls}, None, on_edit=win._edit_shortfall)
        with patch.object(win.tasks_page, '_task_dialog') as task, \
                patch.object(win.courses_page, '_edit_assessment') as assessment:
            for btn in _find_widgets(box, Gtk.Button):
                btn.clicked()
            self.assertEqual(task.call_args.args[0]['id'], wid)
            self.assertEqual(assessment.call_args.args[1]['id'], aid)

    def test_class_banner_timetable_live_and_edit_course(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = desk.App(
                conf_dir=root / 'conf',
                data_dir=root / 'data',
                run_dir=root / 'run',
                guard_fn=lambda op='status', minutes=0: {'end': 0, 'domains': []},
                enable_tray=False,
                enable_desktop=False,
                enable_timer=False,
            )
            self.addCleanup(app.db.close)
            self.addCleanup(app.lock.close)
            self.addCleanup(app.cmd.close)
            self.addCleanup(ui.dismiss_popup)
            app.desktop = FakeDesktop()
            app.clients = lambda: [{'family': 'chromium'}]
            app.dashboard()
            win = app.window
            self.addCleanup(win.destroy)

            today = dt.date.today()
            c_morn = academics.save_course(app.db, 'Algorithms', code='CS 218')
            academics.save_slot(app.db, c_morn, today.weekday(), '11:05', '12:30', room='LH 102')
            c_aft = academics.save_course(app.db, 'Reinforcement Learning', code='CS 747')
            academics.save_slot(app.db, c_aft, today.weekday(), '14:00', '15:25', room='CC 101')

            class FakeDateTime(dt.datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls.combine(today, dt.time(13, 0))

            worklog.create(app.db, 'Read notes', 'research')
            with patch.object(ui.dt, 'datetime', FakeDateTime):
                win._refresh_today_card()

            self.assertTrue(win._suggestion_buttons[0].get_sensitive())
            self.assertIn('Start anyway', win._suggestion_buttons[0].get_label())
            self.assertTrue(win.focus_alert_box.get_visible())
            banner_labels = [w.get_text() for w in win.class_banner.get_children() if isinstance(w, Gtk.Label)]
            banner_buttons = {w.get_label(): w for w in win.class_banner.get_children() if isinstance(w, Gtk.Button)}
            self.assertNotIn('Lunch until 14:00', banner_labels)
            self.assertTrue(any('Lunch until 14:00' in w.get_text()
                                for w in _find_widgets(win.focus_alert_box, Gtk.Label)))
            self.assertFalse(any(label.startswith('Fit ·') for label in banner_buttons))

            class BeforeMorningClass(dt.datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls.combine(today, dt.time(10, 5))

            with patch.object(ui.dt, 'datetime', BeforeMorningClass):
                win._refresh_today_card()
            banner_labels = [w.get_text() for w in win.class_banner.get_children() if isinstance(w, Gtk.Label)]
            banner_buttons = {w.get_label(): w for w in win.class_banner.get_children() if isinstance(w, Gtk.Button)}
            self.assertIn('Class travel in 50 min', banner_labels)
            self.assertFalse(any(k.startswith('Use ') for k in banner_buttons))

            class FakeNowInClass(dt.datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls.combine(today, dt.time(14, 15))

            with patch.object(ui.dt, 'datetime', FakeNowInClass):
                win._refresh_today_card()
            in_cls_labels = [w.get_text() for w in win.class_banner.get_children() if isinstance(w, Gtk.Label)]
            in_cls_buttons = [w.get_label() for w in win.class_banner.get_children() if isinstance(w, Gtk.Button)]
            self.assertFalse(any('CS 747' in t for t in in_cls_labels))
            self.assertTrue(any('CS 747 until 15:25' in w.get_text()
                                for w in _find_widgets(win.focus_alert_box, Gtk.Label)))
            self.assertFalse(any(lbl.startswith('Fit ·') for lbl in in_cls_buttons))

            # Timetable "+ Course by slot" button and live Now / Next cell highlight
            win.timetable_page.week_offset = 0
            win.timetable_page.refresh()
            top_box = win.timetable_page.box.get_children()[0]
            top_btn_labels = [w.get_label() for w in top_box.get_children() if isinstance(w, Gtk.Button)]
            self.assertIn('More…', top_btn_labels)
            more = next(b for b in top_box.get_children() if isinstance(b, Gtk.MenuButton))
            self.assertIn('New course by slot', [b.get_label() for b in _find_widgets(more.get_popover(), Gtk.Button)])

            grid_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            win.timetable_page._render_time_grid(grid_host, today, today, dt.datetime.combine(today, dt.time(11, 30)))
            grid_widget = grid_host.get_children()[0]

            def collect_buttons(widget):
                out = []
                if isinstance(widget, Gtk.Button):
                    out.append(widget)
                elif isinstance(widget, Gtk.Container):
                    for ch in widget.get_children():
                        out.extend(collect_buttons(ch))
                return out

            tiles = collect_buttons(grid_widget)
            now_tiles = [b for b in tiles if '● Now' in b.get_child().get_text()]
            next_tiles = [b for b in tiles if 'Next · 2h 30m' in b.get_child().get_text()]
            self.assertEqual(len(now_tiles), 1)
            self.assertFalse(now_tiles[0].get_child().get_line_wrap())
            self.assertIn('Right-click', now_tiles[0].get_tooltip_text())
            self.assertIn('fd-tt-now', now_tiles[0].get_style_context().list_classes())
            self.assertEqual(len(next_tiles), 1)
            self.assertNotIn('fd-tt-now', next_tiles[0].get_style_context().list_classes())

            # CoursesPage.edit_course() edge cases:
            # 1) slot_preview stays hidden when 'Custom / None' is selected after show_all()
            # 2) room change on unchanged non-empty slot updates auto-generated class_slots immediately
            preview_visible = []

            def create_slotted_course():
                dlg = next(d for d in Gtk.Window.list_toplevels() if d.get_title() == 'New course')
                grid = _find_widgets(dlg.get_content_area(), Gtk.Grid)[0]
                preview_visible.append(grid.get_child_at(1, 4).get_visible())
                grid.get_child_at(1, 0).set_text('CS 601')
                grid.get_child_at(1, 1).set_text('Systems')
                meta_row = grid.get_child_at(1, 2)
                meta_row.get_children()[1].set_text('LH 101')
                slot_combo = grid.get_child_at(1, 3)
                slot_combo.set_active_id('8')
                preview_visible.append(grid.get_child_at(1, 4).get_visible())
                dlg.response(Gtk.ResponseType.OK)
                return False

            GLib.idle_add(create_slotted_course)
            win.courses_page.edit_course()
            self.assertEqual(preview_visible, [False, True])
            created = next(c for c in academics.all_courses(app.db) if c['code'] == 'CS 601')
            self.assertEqual([s['room'] for s in academics.list_slots(app.db, created['id'])], ['LH 101', 'LH 101'])

            def edit_room_only():
                dlg = next(d for d in Gtk.Window.list_toplevels() if d.get_title() == 'Edit course')
                grid = _find_widgets(dlg.get_content_area(), Gtk.Grid)[0]
                meta_row = grid.get_child_at(1, 2)
                meta_row.get_children()[1].set_text('LH 305')
                dlg.response(Gtk.ResponseType.OK)
                return False

            GLib.idle_add(edit_room_only)
            win.courses_page.edit_course(created)
            self.assertEqual([s['room'] for s in academics.list_slots(app.db, created['id'])], ['LH 305', 'LH 305'])

            # Study plan renders directly inside box without nested ScrolledWindow and allows starting any today block.
            plan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            now_dt = dt.datetime(2026, 12, 15, 10, 15)
            started_blocks = []
            b_active = {
                'start': dt.datetime(2026, 12, 15, 10, 0),
                'end': dt.datetime(2026, 12, 15, 10, 45),
                'minutes': 45,
                'item': {'title': 'Active slot', 'kind': 'work', 'work_id': 1},
                'step': '',
            }
            b_later = {
                'start': dt.datetime(2026, 12, 15, 16, 0),
                'end': dt.datetime(2026, 12, 15, 16, 45),
                'minutes': 45,
                'item': {'title': 'Later slot', 'kind': 'work', 'work_id': 2},
                'step': '',
            }
            b_tmrw = {
                'start': dt.datetime(2026, 12, 16, 9, 0),
                'end': dt.datetime(2026, 12, 16, 9, 45),
                'minutes': 45,
                'item': {'title': 'Tomorrow slot', 'kind': 'work', 'work_id': 3},
                'step': '',
            }
            presented_sample = planning.present_plan(
                {'blocks': [b_active, b_later, b_tmrw], 'shortfalls': []}, now=now_dt
            )
            planning_ui.render_plan(plan_box, presented_sample, started_blocks.append, now=now_dt)
            self.assertEqual(_find_widgets(plan_box, Gtk.ScrolledWindow), [])
            today_btns = [b for b in _find_widgets(plan_box, Gtk.Button)
                          if not b.get_ancestor(Gtk.Expander)]
            self.assertEqual(len(today_btns), 2)
            self.assertIn('fd-pill-active', today_btns[0].get_style_context().list_classes())
            self.assertIn('fd-plain', today_btns[1].get_style_context().list_classes())
            today_btns[1].clicked()
            self.assertEqual([g['key'] for g in started_blocks], [('work', 2)])
            # Start early must match the refreshed free interval and never fall back on stale or legacy targets.
            available = dict(b_active, minutes=15)
            duration = win.selected_minutes
            stale_group = next(g for g in presented_sample['today_groups'] if g['key'] == ('work', 2))
            self.assertEqual(stale_group['start_minutes'], 45)
            with patch.object(ui, 'dt', wraps=dt) as clock, \
                    patch.object(win, '_study_plan', return_value={'blocks': [available, b_later]}), \
                    patch.object(app, 'start_next') as start:
                clock.datetime.now.return_value = now_dt
                # Legacy raw block dict cannot bypass B5 revalidation.
                win._start_block(b_later)
                start.assert_not_called()
                # Stale 45-minute snapshot refreshes to 15 minutes instead of starting silently.
                win._start_block(stale_group)
                start.assert_not_called()
                refreshed_btns = [b for b in _find_widgets(win.plan_box, Gtk.Button)
                                  if b.get_ancestor(Gtk.Expander) is win.plan_expand]
                self.assertEqual([b.get_label() for b in refreshed_btns],
                                 ['Start now · 15 min', 'Start now · 15 min'])
                refreshed_btns[1].clicked()
                start.assert_called_once_with(candidate=b_later['item'], minutes=15)
                self.assertEqual(win.selected_minutes, duration)

                start.reset_mock()
                win._study_plan.return_value = {'blocks': [b_later], 'free_minutes': 18}
                refreshed_btns[1].clicked()
                start.assert_not_called()
                refreshed_btns = [b for b in _find_widgets(win.plan_box, Gtk.Button)
                                  if b.get_ancestor(Gtk.Expander) is win.plan_expand]
                self.assertEqual([b.get_label() for b in refreshed_btns], ['Start now · 18 min'])
                refreshed_btns[0].clicked()
                start.assert_called_once_with(candidate=b_later['item'], minutes=18)

                start.reset_mock()
                win._study_plan.return_value['free_minutes'] = 0
                refreshed_btns[0].clicked()
                start.assert_not_called()
                self.assertEqual([b for b in _find_widgets(win.plan_box, Gtk.Button)
                                  if b.get_ancestor(Gtk.Expander) is win.plan_expand], [])
            exps = _find_widgets(plan_box, Gtk.Expander)
            self.assertEqual(len(exps), 1)
            exps[0].set_expanded(True)
            planning_ui.render_plan(plan_box, presented_sample, started_blocks.append, now=now_dt)
            self.assertTrue(_find_widgets(plan_box, Gtk.Expander)[0].get_expanded())

    def test_attendance_watch_row_focus_save_undo_and_stale(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        app = desk.App(conf_dir=root / 'conf', data_dir=root / 'data', run_dir=root / 'run',
                       guard_fn=lambda *a: {'end': 0, 'domains': []},
                       enable_tray=False, enable_desktop=False, enable_timer=False)
        self.addCleanup(app.db.close)
        self.addCleanup(app.lock.close)
        self.addCleanup(app.cmd.close)
        app.desktop = FakeDesktop()
        today = dt.date.today()
        day_start = (today - dt.timedelta(days=25)).isoformat()
        day_old = (today - dt.timedelta(days=16)).isoformat()
        day_marked = (today - dt.timedelta(days=4)).isoformat()
        day_dup = (today - dt.timedelta(days=2)).isoformat()

        # Course A: duplicate-time extra classes (one marked, one unmarked) plus older marked class.
        c_a = academics.save_course(app.db, 'Systems', code='CS 101', target_attendance=75, start_day=day_start)
        ovr_a_old = academics.add_extra_class(app.db, c_a, day_marked, '10:00', '11:00', note='Old A')
        academics.mark_attendance(
            app.db, c_a, day_marked, '10:00', '11:00', status='Absent', note='Old A', override_id=ovr_a_old
        )
        ovr_a_dup1 = academics.add_extra_class(app.db, c_a, day_dup, '09:00', '10:00', note='First dup')
        academics.mark_attendance(
            app.db, c_a, day_dup, '09:00', '10:00', status='Present', note='First dup', override_id=ovr_a_dup1
        )
        ovr_a_dup2 = academics.add_extra_class(app.db, c_a, day_dup, '09:00', '10:00', note='Second dup')

        # Course B: duplicate course title ('Systems'), near target with 1-class buffer and marked recent extra class.
        c_b = academics.save_course(app.db, 'Systems', code='CS 201', target_attendance=75, start_day=day_start)
        for i in range(14):
            status = 'Present' if i < 11 else 'Absent'
            academics.mark_attendance(
                app.db, c_b, day_old, f'{6 + i:02d}:00', f'{7 + i:02d}:00', status=status, note=f'Old {i}'
            )
        ovr_b_recent = academics.add_extra_class(app.db, c_b, day_dup, '09:00', '10:00', note='Recent B')
        academics.mark_attendance(
            app.db, c_b, day_dup, '09:00', '10:00', status='Present', note='Recent B', override_id=ovr_b_recent
        )

        # Course C: below target with no live occurrence in the lookback window.
        c_c = academics.save_course(app.db, 'Legacy', code='CS 301', target_attendance=75, start_day=day_start)
        academics.mark_attendance(app.db, c_c, day_old, '08:00', '09:00', status='Absent', note='Legacy miss')

        app.dashboard()
        win = app.window
        self.addCleanup(win.destroy)

        def settle():
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)

        def watch_row(course_short):
            for widget in _find_widgets(win.radar_card, Gtk.Box):
                if 'fd-row' not in widget.get_style_context().list_classes():
                    continue
                labels = [l.get_text() for l in _find_widgets(widget, Gtk.Label)]
                if any(t.startswith(f'{course_short}   ·') for t in labels):
                    return widget
            self.fail(f'Missing Attendance Watch row for {course_short}')

        def by_identity(day_str):
            return {
                (o['slot_id'], o['override_id']): (o['attendance_status'], o['attendance_note'])
                for o in academics.day_classes(app.db, day_str, include_cancelled=True)
            }

        win.notebook.set_current_page(2)
        settle()
        self.assertFalse(any(b.get_label() == 'Open Timetable' for b in _find_widgets(win.radar_card, Gtk.Button)))

        row_c = watch_row('CS 301')
        labels_c = ' | '.join(l.get_text() for l in _find_widgets(row_c, Gtk.Label))
        self.assertIn('0 unmarked', labels_c)
        self.assertIn('Attend next 3 classes', labels_c)
        self.assertEqual(_find_widgets(row_c, Gtk.Button), [])

        row_a = watch_row('CS 101')
        labels_a = ' | '.join(l.get_text() for l in _find_widgets(row_a, Gtk.Label))
        self.assertIn('1 unmarked', labels_a)
        self.assertIn('Attend next 2 classes', labels_a)
        btns_a = _find_widgets(row_a, Gtk.Button)
        self.assertEqual([b.get_label() for b in btns_a], ['Mark class'])
        self.assertEqual(btns_a[0].get_tooltip_text(), f'{day_dup} · 09:00–10:00')

        dialog_state = {}

        def save_dialog():
            dlg = next(
                (d for d in Gtk.Window.list_toplevels()
                 if isinstance(d, Gtk.Dialog) and d.get_title() == f'CS 101 · {day_dup}'),
                None,
            )
            if dlg is None:
                return False
            combos = _find_widgets(dlg.get_content_area(), Gtk.ComboBoxText)
            entries = _find_widgets(dlg.get_content_area(), Gtk.Entry)
            dialog_state['seen'] = True
            dialog_state['initial_status'] = combos[0].get_active_id() or ''
            dialog_state['initial_note'] = entries[0].get_text()
            combos[0].set_active_id('Present')
            entries[0].set_text('Marked from watch')
            dlg.response(Gtk.ResponseType.OK)
            return False

        GLib.idle_add(save_dialog)
        btns_a[0].clicked()
        settle()

        self.assertEqual(dialog_state, {'seen': True, 'initial_status': '', 'initial_note': 'Second dup'})
        self.assertEqual(win.notebook.get_current_page(), 6)
        dup_after = by_identity(day_dup)
        self.assertEqual(dup_after[(None, ovr_a_dup2)], ('Present', 'Marked from watch'))
        self.assertEqual(dup_after[(None, ovr_a_dup1)], ('Present', 'First dup'))
        self.assertEqual(dup_after[(None, ovr_b_recent)], ('Present', 'Recent B'))
        self.assertEqual(by_identity(day_marked)[(None, ovr_a_old)], ('Absent', 'Old A'))
        self.assertTrue(win.undo_row.get_visible())
        self.assertEqual(win.undo_text.get_text(), 'Attendance updated')

        win.undo_button.clicked()
        settle()
        dup_undone = by_identity(day_dup)
        self.assertEqual(dup_undone[(None, ovr_a_dup2)], ('', 'Second dup'))
        self.assertEqual(dup_undone[(None, ovr_a_dup1)], ('Present', 'First dup'))
        self.assertEqual(dup_undone[(None, ovr_b_recent)], ('Present', 'Recent B'))
        self.assertEqual(by_identity(day_marked)[(None, ovr_a_old)], ('Absent', 'Old A'))

        win.notebook.set_current_page(2)
        settle()
        row_b = watch_row('CS 201')
        labels_b = ' | '.join(l.get_text() for l in _find_widgets(row_b, Gtk.Label))
        self.assertIn('0 unmarked', labels_b)
        self.assertIn('Buffer · Can miss 1 more class', labels_b)
        btns_b = _find_widgets(row_b, Gtk.Button)
        self.assertEqual([b.get_label() for b in btns_b], ['Open class'])

        # Remove the target occurrence without refreshing Insights to verify stale target handling.
        academics.remove_override(app.db, ovr_b_recent)
        btns_b[0].clicked()
        settle()
        self.assertEqual(win.notebook.get_current_page(), 2)
        self.assertTrue(win.inline.get_visible())
        self.assertIn('Class unavailable', win.inline_text.get_text())
        self.assertFalse(any(isinstance(d, Gtk.Dialog) and d.get_visible() for d in Gtk.Window.list_toplevels()))

    def test_undo_mark_records_cancelled_fallback_note_and_protects_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = core.setup(root, root, root)
            self.addCleanup(db.close)
            day = dt.date(2026, 12, 14)
            cid = academics.save_course(db, 'Networks', code='CS 224', start_day=day.isoformat(), today=day)
            sid = academics.save_slot(db, cid, day.weekday(), '10:00', '11:00', kind='Lecture')
            occ = academics.day_classes(db, day, include_cancelled=True)[0]
            occ['attendance_note'] = ''
            occ['cancel_note'] = 'Holiday'

            page = academics_ui.TimetablePage.__new__(academics_ui.TimetablePage)
            page.db = db
            page.week_offset = 1
            page.unmarked_expanded = False
            page._undo_mark = None
            page.refresh = MagicMock()
            feedback = MagicMock()
            page.win = MagicMock(feedback=feedback)
            page.app = MagicMock()
            page.app.mark_class_attendance.side_effect = lambda o, s, note='': academics.mark_attendance(
                db, o['course_id'], o['day'], o['start_time'], o['end_time'],
                kind=o['kind'], status=s, note=note, slot_id=o.get('slot_id'), override_id=o.get('override_id'),
            )

            page._toggle_status(occ, 'Cancelled')
            self.assertEqual(page._undo_mark[2], 'Holiday')
            self.assertTrue(page.undo_attendance())
            feedback.assert_not_called()
            after_undo = academics.day_classes(db, day, include_cancelled=True)[0]
            self.assertEqual(after_undo['attendance_status'], '')

            # If a newer edit changes the note after Cancelled fallback, undo must protect it.
            page._toggle_status(occ, 'Cancelled')
            academics.mark_attendance(
                db, cid, day.isoformat(), '10:00', '11:00',
                kind='Lecture', status='Cancelled', note='Rescheduled', slot_id=sid,
            )
            self.assertTrue(page.undo_attendance())
            feedback.assert_called_once_with('Attendance changed', 'Kept the newer entry.')
            kept = academics.day_classes(db, day, include_cancelled=True)[0]
            self.assertEqual((kept['attendance_status'], kept['attendance_note']), ('Cancelled', 'Rescheduled'))

    def test_palette_exact_course_outranks_prefix_and_partial(self):
        import launcher

        work_partial = {'kind': 'work', 'title': 'Read CS 218 notes', 'label': 'CS 218'}
        work_prefix = {'kind': 'work', 'title': 'CS 218 Problem Set', 'label': 'CS 218'}
        work_label_only = {'kind': 'work', 'title': 'Read chapter 1', 'label': 'CS 218'}
        course_prefix = {'kind': 'course', 'title': 'CS 2180 · Seminar', 'label': 'CS 2180'}
        course_exact = {'kind': 'course', 'title': 'CS 218 · Algorithms', 'label': 'CS 218'}

        ordered = launcher._filter_palette(
            [work_label_only, work_partial, work_prefix, course_prefix, course_exact],
            'cs 218',
        )
        self.assertIs(ordered[0], course_exact)
        self.assertLess(
            launcher._palette_match_score(course_exact, 'cs 218', ['cs', '218']),
            launcher._palette_match_score(work_prefix, 'cs 218', ['cs', '218']),
        )
        self.assertLess(
            launcher._palette_match_score(work_prefix, 'cs 218', ['cs', '218']),
            launcher._palette_match_score(work_partial, 'cs 218', ['cs', '218']),
        )

    def test_palette_preserves_highlight_and_restores_focus_on_esc(self):
        if not Gtk.init_check([])[0]:
            self.skipTest('No graphical display available')
        import launcher
        from types import SimpleNamespace

        parent = Gtk.Window()
        box = Gtk.Box()
        btn = Gtk.Button(label='Target')
        box.add(btn)
        parent.add(box)
        parent.show_all()
        btn.grab_focus()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

        items = [
            {'kind': 'work', 'kind_label': 'Task', 'title': 'Alpha task', 'label': '', 'subtitle': '', 'work_id': 1},
            {'kind': 'work', 'kind_label': 'Task', 'title': 'Beta task', 'label': '', 'subtitle': '', 'work_id': 2},
            {'kind': 'work', 'kind_label': 'Task', 'title': 'Gamma task', 'label': '', 'subtitle': '', 'work_id': 3},
        ]
        app = SimpleNamespace(state={}, db=SimpleNamespace(total_changes=1))
        dlg = launcher.open_palette_dialog(
            parent,
            app,
            collect_items=lambda *_a, **_k: list(items),
            open_uri=lambda _u: None,
            execute_item=lambda _i: None,
            styled=lambda w, _c: w,
            clear_children=lambda c: [c.remove(ch) for ch in c.get_children()],
        )
        try:
            entry = _find_widgets(dlg, Gtk.Entry)[0]
            listbox = _find_widgets(dlg, Gtk.ListBox)[0]
            listbox.select_row(listbox.get_row_at_index(1))
            # Refresh with Beta still matching -> Beta stays highlighted.
            app.db.total_changes = 2
            items.insert(0, {'kind': 'work', 'kind_label': 'Task', 'title': 'Zero task', 'label': '', 'subtitle': '', 'work_id': 0})
            entry.set_text('task')
            sel = listbox.get_selected_row()
            self.assertIn('Beta task', [l.get_text() for l in _find_widgets(sel, Gtk.Label)])
            # Narrow query removing Beta -> selection falls back to row 0.
            entry.set_text('Gamma')
            sel = listbox.get_selected_row()
            self.assertEqual(sel.get_index(), 0)
            self.assertIn('Gamma task', [l.get_text() for l in _find_widgets(sel, Gtk.Label)])

            esc = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            esc.keyval = Gdk.KEY_Escape
            esc.state = 0
            btn.grab_focus = MagicMock()
            with patch.object(btn, 'get_mapped', return_value=True):
                entry.emit('key-press-event', esc)
            btn.grab_focus.assert_called_once()
        finally:
            if dlg.get_visible():
                dlg.destroy()
            parent.destroy()

    def test_reset_data_relocation_safety_and_stale_callbacks(self):
        import sqlite3
        import agenda
        import launcher
        import planner

        ok, _ = Gtk.init_check([])
        if not ok:
            self.skipTest('No graphical display available')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = desk.App(
                conf_dir=root / 'conf',
                data_dir=root / 'data',
                run_dir=root / 'run',
                guard_fn=lambda *_a, **_k: {'end': 0, 'domains': []},
                enable_tray=False,
                enable_desktop=False,
                enable_timer=False,
            )
            app.desktop = FakeDesktop()
            today = dt.date.today()
            now_ts = int(dt.datetime.combine(today, dt.time(9, 0)).timestamp())
            cid = academics.save_course(app.db, 'OS', code='CS 347', today=today)
            academics.save_slot(app.db, cid, 0, '10:00', '11:00')
            academics.save_assessment(app.db, cid, 'Quiz', due_day=(today + dt.timedelta(days=2)).isoformat())
            gid = goals.save(app.db, 'Read papers', 'weekly', 'minutes', 90, today=today)
            wid = worklog.create(app.db, 'Read chapter', 'research', goal_id=gid, now=now_ts)
            trashed = worklog.create(app.db, 'Old draft', 'research', now=now_ts)
            worklog.trash_task(app.db, trashed)
            agenda.save_block(app.db, today, 'Plan block', '15:00', 30, 'focus')
            _site, token = planner.pair(app.db, 'https://planner.example')
            with app.db:
                app.db.execute(
                    'INSERT INTO sessions(start, finish, task, profile, status, work_id) VALUES (?,?,?,?,?,?)',
                    (now_ts - 900, now_ts - 300, 'Read chapter', 'research', 'completed', wid),
                )

            app.dashboard()
            win = app.window
            try:
                # A1: Review keeps Export JSON and has no reset/delete button; Setup holds collapsed Data & privacy.
                review_page = win.notebook.get_nth_page(2)
                review_buttons = [b.get_label() for b in _find_widgets(review_page, Gtk.Button) if b.get_label()]
                self.assertIn('Export JSON', review_buttons)
                self.assertNotIn('Delete history…', review_buttons)
                self.assertNotIn('Reset local work data…', review_buttons)

                win.notebook.set_current_page(2)
                win._refresh_page(2)
                win.notebook.set_current_page(4)
                win._refresh_setup()
                expander = win.data_privacy_expander
                reset_btn_ref = win.reset_data_button
                export_btn_ref = win.setup_export_button
                self.assertFalse(expander.get_expanded())
                expander.set_expanded(True)
                win._refresh_setup()
                win._refresh_browser_status([])
                self.assertIs(win.data_privacy_expander, expander)
                self.assertIs(win.reset_data_button, reset_btn_ref)
                self.assertIs(win.setup_export_button, export_btn_ref)
                self.assertTrue(expander.get_expanded())

                palette = launcher.palette_items(app.db)
                for item in palette:
                    title = (item.get('title') or '').casefold()
                    self.assertNotIn('reset local work', title)
                    self.assertNotIn('delete history', title)

                # Seed draft, pending timeout, undo, retry, recovery, and cached rows.
                undo_called = []
                win._select_work(worklog.get(app.db, wid))
                win._draft_pending = (now_ts, wid, 'Unsaved title', 'Next step', 25, 'research', gid, 'Read chapter', '')
                win._draft_timeout = GLib.timeout_add(60000, win._save_draft)
                win.offer_undo('Undoable', lambda: undo_called.append(True) or True)
                win._waiting_retry = (wid, now_ts, 'Blocked', 'Ask TA')
                win.timetable_page._undo_mark = ({'day': today.isoformat()}, 'Present', '')
                app.recent_finish = {'work_id': wid, 'task': 'Read chapter', 'elapsed': 120}
                app.resume_id = wid
                app.recovered_id = wid
                win.tasks_page._rendered_tasks = ('stale',)
                win.day_page._render_key = ('stale',)

                # A2–A4: Dialog contents, defaults, no secret keys, and cancel leaves everything untouched.
                dlg = win._confirm_erase()
                self.assertEqual(dlg.get_title(), 'Permanently reset local work data?')
                self.assertIs(dlg.get_default_widget(), dlg._cancel_btn)
                self.assertEqual(dlg.get_response_for_widget(dlg.get_default_widget()), Gtk.ResponseType.CANCEL)
                self.assertIs(dlg.get_focus(), dlg._cancel_btn)
                self.assertFalse(dlg._reset_btn.get_sensitive())
                self.assertEqual(dlg._confirm_entry.get_text(), '')
                all_text = ' '.join(l.get_text() for l in _find_widgets(dlg, Gtk.Label))
                self.assertIn('This cannot be undone.', all_text)
                self.assertIn('Export is partial', all_text)
                self.assertNotIn(token, all_text)
                self.assertEqual(dlg._count_labels['open_tasks'].get_text(), '1')
                self.assertEqual(dlg._count_labels['all_tasks'].get_text(), '2')
                self.assertEqual(dlg._count_labels['sessions'].get_text(), '1')
                self.assertEqual(dlg._count_labels['goals'].get_text(), '1')
                self.assertEqual(dlg._count_labels['assessments'].get_text(), '1')
                self.assertEqual(dlg._count_labels['day_blocks'].get_text(), '1')
                self.assertEqual(dlg._count_labels['planner_clients'].get_text(), '1')

                # Opening a second dialog returns the open one without confirming.
                self.assertIs(win._confirm_erase(), dlg)

                # Wrong text, Enter, and ResponseType.OK cannot confirm.
                for bad_text in ('reset', 'RESET ', 'erase'):
                    dlg._confirm_entry.set_text(bad_text)
                    self.assertFalse(dlg._reset_btn.get_sensitive())
                dlg._confirm_entry.set_text('RESET')
                self.assertTrue(dlg._reset_btn.get_sensitive())
                dlg._confirm_entry.emit('activate')
                self.assertTrue(dlg.get_visible())
                self.assertEqual(app.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 2)

                # Cancelled export clears confirmation and never continues into deletion.
                with patch.object(win, '_export_json', return_value=False):
                    dlg._export_btn.clicked()
                self.assertEqual(dlg._confirm_entry.get_text(), '')
                self.assertFalse(dlg._reset_btn.get_sensitive())
                self.assertTrue(dlg.get_visible())

                # No DB lock while dialog is open; external non-count edit forces refresh and clears entry.
                ext = sqlite3.connect(root / 'data' / 'history.sqlite', timeout=0)
                try:
                    ext.execute('UPDATE work_items SET task=? WHERE id=?', ('Externally updated', wid))
                    ext.commit()
                finally:
                    ext.close()
                dlg._confirm_entry.set_text('RESET')
                dlg._reset_btn.clicked()
                self.assertTrue(dlg.get_visible())
                self.assertEqual(dlg._confirm_entry.get_text(), '')
                self.assertFalse(dlg._reset_btn.get_sensitive())
                self.assertIn('changed', dlg._notice_label.get_text().casefold())
                self.assertEqual(app.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 2)

                # Timer/start/queued handoff mid-dialog blocks reset.
                for attr, val in (('state', {'phase': 'focus'}), ('starting', True), ('_queued_start', (object(), None))):
                    setattr(app, attr, val)
                    dlg._confirm_entry.set_text('RESET')
                    dlg._reset_btn.clicked()
                    self.assertTrue(dlg.get_visible())
                    self.assertEqual(dlg._confirm_entry.get_text(), '')
                    self.assertEqual(app.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 2)
                    setattr(app, attr, {} if attr == 'state' else False if attr == 'starting' else None)

                # Cancel leaves draft, undo, retry, selection, and DB intact.
                dlg.response(Gtk.ResponseType.CANCEL)
                self.assertIsNone(win._erase_dialog)
                self.assertIsNotNone(win._undo)
                self.assertIsNotNone(win._draft_timeout)
                self.assertIsNotNone(win._waiting_retry)
                self.assertEqual(win.selected_work, wid)
                self.assertEqual(app.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 2)

                # Transaction rollback keeps draft, undo, and all records intact.
                dlg = win._confirm_erase()
                dlg._confirm_entry.set_text('RESET')
                with patch.object(worklog, 'erase', side_effect=sqlite3.OperationalError('locked')):
                    dlg._reset_btn.clicked()
                self.assertTrue(dlg.get_visible())
                self.assertEqual(dlg._confirm_entry.get_text(), '')
                self.assertIsNotNone(win._undo)
                self.assertIsNotNone(win._draft_timeout)
                self.assertEqual(win.selected_work, wid)
                dlg.response(Gtk.ResponseType.CANCEL)

                # Double activation calls erase only once; EraseCompactError still clears state and refreshes once.
                dlg = win._confirm_erase()
                dlg._confirm_entry.set_text('RESET')
                erase_calls = []
                orig_erase = worklog.erase
                def commit_then_fail_compact(db, **kwargs):
                    erase_calls.append(1)
                    if len(erase_calls) == 1:
                        # Re-enter clicked to verify repeat submission is ignored.
                        dlg._reset_btn.clicked()
                    orig_erase(db, **kwargs)
                    raise worklog.EraseCompactError('compact failed')
                with patch.object(worklog, 'erase', side_effect=commit_then_fail_compact), \
                     patch.object(win, 'refresh_all', wraps=win.refresh_all) as refresh_spy:
                    dlg._reset_btn.clicked()
                    self.assertEqual(refresh_spy.call_count, 1)

                self.assertEqual(len(erase_calls), 1)
                self.assertIsNone(win._erase_dialog)
                self.assertIsNone(win._draft_timeout)
                self.assertIsNone(win._draft_pending)
                self.assertIsNone(win._draft_id)
                self.assertIsNone(win._undo)
                self.assertIsNone(win._waiting_retry)
                self.assertIsNone(win.timetable_page._undo_mark)
                self.assertIsNone(app.recent_finish)
                self.assertIsNone(app.resume_id)
                self.assertIsNone(app.recovered_id)
                self.assertIsNone(win.selected_work)
                self.assertIsNone(win.tasks_page._rendered_tasks)
                self.assertIsNone(win.day_page._render_key)
                self.assertIn('compaction failed', win.inline_text.get_text().casefold())
                # Stale draft callback cannot repopulate focus_draft.
                win._save_draft()
                self.assertEqual(app.db.execute('SELECT count(*) FROM focus_draft').fetchone()[0], 0)
                self.assertEqual(app.db.execute('SELECT count(*) FROM work_items').fetchone()[0], 0)
                self.assertEqual(app.db.execute('SELECT count(*) FROM planner_clients').fetchone()[0], 0)
                self.assertEqual(len(academics.all_courses(app.db)), 1)
                self.assertEqual(len(academics.list_slots(app.db, cid)), 1)
                self.assertTrue(core.config(root / 'conf')['schedule'])
            finally:
                win.destroy()
                app.db.close()

    def test_ticket_h_secondary_pages_responsive_and_keyboard(self):
        from unittest import mock
        ok, _ = Gtk.init_check([])
        if not ok:
            self.skipTest('No graphical display available')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = desk.App(
                conf_dir=root / 'conf',
                data_dir=root / 'data',
                run_dir=root / 'run',
                guard_fn=lambda *_a, **_k: {'end': 0, 'domains': []},
                enable_tray=False,
                enable_desktop=False,
                enable_timer=False,
            )
            app.desktop = FakeDesktop()
            now = dt.datetime.now().replace(second=0, microsecond=0)
            today = now.date()
            gid = goals.save(app.db, 'Algorithms Practice', 'weekly', 'minutes', 180, today=today)
            cid = academics.save_course(
                app.db, 'Algorithms and Data Structures With A Long Title', code='CS 213',
                room='LC 202', start_day=today.isoformat(), today=today,
            )
            academics.save_slot(app.db, cid, today.weekday(), '23:30', '23:55', kind='Lecture', room='LC 202')
            aid = academics.save_assessment(
                app.db, cid, 'Midterm Exam', kind='Exam',
                due_day=(today + dt.timedelta(days=3)).isoformat(), due_time='15:00',
            )
            prep_wid = academics.create_prep_task(app.db, aid)
            goal_wid = worklog.create(app.db, 'Solve graph problem', 'research', goal_id=gid)
            worklog.update(app.db, goal_wid, action='Write BFS traversal')
            win = ui.DashboardWindow(app)
            def drain():
                while Gtk.events_pending():
                    Gtk.main_iteration()
            try:
                self.assertEqual(ui.NAV_TAB_ORDER, (0, 6, 7, 8, 5, 2, 3, 1, 4))
                self.assertEqual(win.notebook.get_n_pages(), 10)
                self.assertTrue(win.palette_btn.get_accessible().get_name())

                def collect_texts(widget):
                    out = []
                    if isinstance(widget, Gtk.Label):
                        out.append(widget.get_text())
                    elif isinstance(widget, Gtk.Button):
                        lbl = widget.get_label()
                        if lbl:
                            out.append(lbl)
                    if isinstance(widget, Gtk.Container):
                        for ch in widget.get_children():
                            out.extend(collect_texts(ch))
                    return out

                def wait_for_allocation(width, height, timeout=2.0):
                    win.notebook.set_current_page(0)
                    win.resize(width, height)
                    deadline = time.monotonic() + timeout
                    display = Gdk.Display.get_default()
                    while time.monotonic() < deadline:
                        if display is not None:
                            display.sync()
                        drain()
                        cur_w, cur_h = win.get_size()
                        alloc_w = win.get_allocated_width()
                        scroll_w = win.focus_scroll.get_allocated_width()
                        if (
                            (cur_w, cur_h) == (width, height)
                            and abs(alloc_w - width) <= 24
                            and abs(scroll_w - width) <= 24
                        ):
                            # The new width triggers a second layout for the child rows.
                            # Wait for their next frame before checking the scroll bounds.
                            clock = win.get_frame_clock()
                            frame = clock.get_frame_counter()
                            while clock.get_frame_counter() == frame and time.monotonic() < deadline:
                                win.queue_draw()
                                time.sleep(0.01)
                                drain()
                            self.assertGreater(clock.get_frame_counter(), frame)
                            return
                        time.sleep(0.01)
                    self.fail(
                        f'Window did not reach allocation {width}x{height} '
                        f'(size={win.get_size()}, alloc={win.get_allocated_width()}x{win.get_allocated_height()}, '
                        f'scroll_w={win.focus_scroll.get_allocated_width()})'
                    )

                for theme in ('light', 'dark'):
                    ui.refresh_style(theme, force=True)
                    for width, height in ((680, 720), (1024, 768), (1366, 768)):
                        wait_for_allocation(width, height)
                        compact = width < 760
                        self.assertEqual(win.more_nav.get_visible(), compact)
                        for nav_page in (0, 9, 8):
                            self.assertTrue(win.nav_buttons[nav_page].get_visible())
                        self.assertTrue(win.palette_btn.get_visible())
                        self.assertEqual(win.emergency_btn.get_visible(), bool(app.state))
                        if width > 1000:
                            self.assertEqual(win.focus_split.get_orientation(), Gtk.Orientation.HORIZONTAL)
                        else:
                            self.assertEqual(win.focus_split.get_orientation(), Gtk.Orientation.VERTICAL)
                        h_adj = win.focus_scroll.get_hadjustment()
                        self.assertLessEqual(h_adj.get_upper(), h_adj.get_page_size() + 1)
                        page = win.focus_dashboard_box.get_parent()
                        self.assertLessEqual(page.get_allocated_width(), 1080)
                        self.assertGreaterEqual(page.get_allocated_width(), min(width, 1080) - 40)
                        if compact:
                            self.assertGreater(win.more_nav.get_allocated_width(), 1)
                            win.notebook.set_current_page(5)
                            self.assertTrue(win.more_nav.get_style_context().has_class('fd-current'))
                            win.notebook.set_current_page(0)
                            self.assertFalse(win.more_nav.get_style_context().has_class('fd-current'))

                # Goals shows weekly progress, remaining target, and next linked task
                win.notebook.set_current_page(5)
                drain()
                goal_texts = ' '.join(collect_texts(win.goals_page))
                self.assertIn('Algorithms Practice', goal_texts)
                self.assertIn('Solve graph problem', goal_texts)
                self.assertIn('Open task', goal_texts)

                # Classes shows next class, travel boundary, and relevant assessment
                win.notebook.set_current_page(6)
                drain()
                class_texts = ' '.join(collect_texts(win.timetable_page))
                self.assertIn('Next class', class_texts)
                self.assertIn('Leave by', class_texts)
                self.assertIn('Midterm Exam', class_texts)
                self.assertIn('Open prep', class_texts)

                # Courses opens the existing linked prep task
                win.notebook.set_current_page(7)
                drain()
                course_texts = ' '.join(collect_texts(win.courses_page))
                self.assertIn('Open prep task', course_texts)
                self.assertTrue(prep_wid)

                # Review separates sections and renders actionable error card on read failure
                win.notebook.set_current_page(2)
                drain()
                review_texts = ' '.join(collect_texts(win.notebook.get_nth_page(2)))
                for heading in ('Work results', 'Time & rhythm', 'Activity', 'Export JSON'):
                    self.assertIn(heading, review_texts)
                with mock.patch('ui.metrics', side_effect=RuntimeError('db busy')):
                    win._refresh_insights()
                    drain()
                self.assertTrue(win.insights_error.get_visible())
                self.assertIn('Retry', ' '.join(collect_texts(win.insights_error)))

                # Goals error card on read failure
                with mock.patch('goals.reports', side_effect=RuntimeError('goal read failed')):
                    win.goals_page.refresh()
                    drain()
                self.assertIn('Retry', ' '.join(collect_texts(win.goals_page)))

                # Keyboard: Alt+E focuses Emergency stop when protection is active
                app.state = {'phase': 'focus', 'task': 'Test', 'profile': 'research',
                             'start': int(now.timestamp()), 'end': int(now.timestamp()) + 600,
                             'seconds': 600, 'work_id': goal_wid}
                win.emergency_btn.set_visible(True)
                win.notebook.set_current_page(0)
                drain()
                ev = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
                ev.keyval = Gdk.KEY_e
                ev.state = Gdk.ModifierType.MOD1_MASK
                self.assertTrue(win._on_key_press(win, ev))
                self.assertIs(win.get_focus(), win.emergency_btn)
                app.state = {}
            finally:
                win.destroy()
                app.db.close()


if __name__ == '__main__':
    unittest.main()
