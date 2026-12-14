"""Exercise browser policy and tab behavior with GTK's JavaScriptCore, without a profile."""
from pathlib import Path
import unittest

try:
    import gi
    gi.require_version('JavaScriptCore', '6.0')
    from gi.repository import JavaScriptCore
except (ImportError, ValueError):
    JavaScriptCore = None


@unittest.skipUnless(JavaScriptCore, 'JavaScriptCore 6.0 unavailable')
class ExtensionTests(unittest.TestCase):
    def js(self, code):
        value = self.ctx.evaluate(code, -1)
        error = self.ctx.get_exception()
        if error:
            self.fail(error.get_message())
        return value.to_string()

    def setUp(self):
        self.ctx = JavaScriptCore.Context.new()
        self.js("""
            function URL(x) { this.protocol = 'https:'; this.hostname = x.split('/')[2]; }
            const listener = {addListener() {}};
            const callbacks = {};
            const messages = [];
            const fakePort = {onMessage: listener, onDisconnect: listener, postMessage(m) {messages.push(m)}};
            globalThis.browser = {
              runtime: {getURL: x => x, connectNative: () => fakePort, sendMessage() {},
                        onMessage: {addListener(fn) { callbacks.message = fn; }}},
              tabs: {query: async () => [], update: async () => {}, onUpdated: listener,
                     onActivated: listener, onRemoved: listener},
              windows: {onFocusChanged: listener},
              alarms: {create() {}, onAlarm: listener}
            };
            function setInterval() {}
            function setTimeout() {}
            function clearTimeout() {}
            const crypto = {randomUUID: () => 'abc'};
            const sender = {url:'blocked.html', tab:{id:1, windowId:2}};
            let answer;
            function ask(type, options={}) {
              answer = null;
              callbacks.message({type, session:'a', ...options}, sender, response => answer = response);
            }
        """)
        self.js(Path('extension/background.js').read_text())
        self.js("""
            const current = {session:'a', profile:'closed', end:Date.now()/1000+300,
                             domains:['youtube.com'], allowed_sites:['arxiv.org']};
            receive(current)
        """)

    def test_closed_exact_host_and_expiry(self):
        self.assertEqual(self.js("blocked('sub.arxiv.org')"), 'false')
        self.assertEqual(self.js("blocked('new.example')"), 'true')
        self.js("redirects.set(1, 'new.example'); ask('allow', {host:'other.example'})")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.js("ask('allow', {host:'new.example'})")
        self.assertEqual(self.js("blocked('new.example')"), 'false')
        self.assertEqual(self.js("blocked('other.new.example')"), 'true')
        self.js("receive({...current, end: current.end + 300})")
        self.assertEqual(self.js("blocked('new.example')"), 'false')
        self.js("receive({...current, session:'b'})")
        self.assertEqual(self.js("blocked('new.example')"), 'true')
        self.js("receive({...current, end: 1})")
        self.assertEqual(self.js("blocked('new.example')"), 'false')

    def test_system_and_stale_exceptions(self):
        self.js("redirects.set(1, 'www.youtube.com'); ask('allow', {host:'www.youtube.com'})")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.js("redirects.set(1, 'new.example'); ask('allow', {host:'new.example', session:'stale'})")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.js("receive({...current, profile:'research'})")
        self.assertEqual(self.js("canAllow('www.youtube.com')"), 'false')

    def test_repeated_navigation_to_same_host_stays_blocked(self):
        self.js("""let hits = 0;
            browser.tabs.update = async () => { hits++; };
            const tab = {id:4, url:'https://youtube.com/'};
            checkTab(tab)""")
        self.js("checkTab(tab)")
        self.assertEqual(self.js('hits'), '2')

    def test_capture_waits_for_receipt(self):
        self.js("ask('parkThought', {text:'Read later'})")
        self.assertEqual(self.js('answer'), 'null')
        self.js("receive({receipt:'abc'})")
        self.assertEqual(self.js('answer.ok'), 'true')
        self.js("port = null; ask('parkThought', {text:'Read later'})")
        self.assertEqual(self.js('answer.ok'), 'false')

    def test_return_checks_allowed_tab(self):
        self.js("ask('return')")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.js("""lastWorkTab.set(2, 5);
            browser.tabs.get = async () => ({windowId:2, url:'https://youtube.com/'});
            ask('return')""")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.js("browser.tabs.get = async () => ({windowId:2, url:'https://arxiv.org/'}); ask('return')")
        self.assertEqual(self.js('answer.ok'), 'true')

    def test_block_page_preserves_unsaved_input(self):
        self.js("""
          const elements = {};
          const document = {getElementById(id) { return elements[id] ||= {value:''}; }};
          browser.runtime.onMessage = {addListener() {}};
          browser.runtime.sendMessage = async message => message.type === 'getPolicy'
              ? {...current, connected:true, next_step:'Open notebook'} : {ok:false};
        """)
        # Page and worker have separate global scopes.
        self.js('(() => {\n' + Path('extension/blocked.js').read_text() + '\n})();')
        self.assertEqual(self.js('elements.step.textContent'), 'Open notebook')
        self.js("document.getElementById('thought').value = 'remember'; elements.park.onsubmit({preventDefault(){}})")
        self.assertEqual(self.js('elements.thought.value'), 'remember')
        self.assertEqual(self.js('elements.thought.readOnly'), 'false')
