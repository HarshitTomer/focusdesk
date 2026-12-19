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
            const createdAlarms = [];
            const fakePort = {onMessage: listener, onDisconnect: listener, postMessage(m) {messages.push(m)}};
            globalThis.browser = {
              runtime: {getURL: x => 'chrome-extension://fixture/' + x, connectNative: () => fakePort, sendMessage() {},
                        onMessageExternal: {addListener(fn) { callbacks.external = fn; }},
                        onMessage: {addListener(fn) { callbacks.message = fn; }}},
              tabs: {query: async () => [], update: async () => {}, onUpdated: {addListener(fn) {callbacks.updated = fn;}},
                     onActivated: listener, onRemoved: listener},
              windows: {onFocusChanged: listener},
              alarms: {create(name, info) { createdAlarms.push({name, info}); },
                       onAlarm: {addListener(fn) { callbacks.alarm = fn; }}}
            };
            // Chrome 148+ provides both API namespaces.
            globalThis.chrome = globalThis.browser;
            function setInterval() {}
            function setTimeout() {}
            function clearTimeout() {}
            const crypto = {randomUUID: () => 'abc'};
            const sender = {url:browser.runtime.getURL('blocked.html'), tab:{id:1, windowId:2}};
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

    def test_planner_http_is_limited_to_loopback(self):
        self.assertEqual(self.js('typeof callbacks.external'), 'function')
        self.assertEqual(self.js('family'), 'chromium')
        self.js("""
            URL = function(x) {this.origin = x.split('/').slice(0,3).join('/')};
            function TextEncoder() {this.encode = text => text;}
            function attempt(origin) {
              const sender = {url:origin+'/',origin,tab:{id:1},frameId:0};
              return callbacks.external({version:1,key:'a'.repeat(43),op:'context'}, sender, () => {});
            }
        """)
        self.assertEqual(self.js("attempt('http://muse.ai')"), 'false')
        self.assertEqual(self.js("attempt('http://localhost.example:1234')"), 'false')
        self.assertEqual(self.js("attempt('http://127.0.0.1:43123')"), 'true')
        self.assertEqual(self.js("messages.at(-1).planner.origin"), 'http://127.0.0.1:43123')

    def test_planner_route_uses_browser_origin_and_keeps_reply_out_of_policy(self):
        self.js("""
            URL = function(x) {this.origin = x.split('/').slice(0,3).join('/')};
            function TextEncoder() {this.encode = text => text;}
            const client = {url:'https://client.example/app',origin:'https://client.example',tab:{id:8},frameId:0};
            const request = {version:1,key:'a'.repeat(43),op:'day'};
            const reply = data => {answer = data};
        """)
        self.assertEqual(self.js("fromPlanner(request,{...client,frameId:1},reply)"), 'false')
        self.assertEqual(self.js("fromPlanner(request,{...client,origin:'https://bad.example'},reply)"), 'false')
        self.assertEqual(self.js("fromPlanner(request,client,reply)"), 'true')
        self.assertEqual(self.js("messages.at(-1).planner.origin"), 'https://client.example')
        self.js("receive({plannerReply:'abc',result:{ok:true,secret:'private'}})")
        self.assertEqual(self.js("answer.ok && !policy.secret && policy.session==='a'"), 'true')

    def test_draft_requests_discard_protection_until_cleared(self):
        self.js("""
            const policies = [], inputs = [], elements = {};
            const window = {addEventListener() {}};
            const document = {getElementById(id) {
              return elements[id] ||= {value:'',focus(){}, addEventListener(name, fn){inputs.push(fn)}};
            }};
            browser.tabs.getCurrent = async () => ({id:1, autoDiscardable:true});
            browser.tabs.update = async (id, data) => policies.push(data.autoDiscardable);
        """)
        self.js('(() => {\n' + Path('extension/draft.js').read_text() + '\n})();')
        self.js("elements.draft.value = 'unfinished'; inputs.forEach(fn=>fn());")
        self.assertEqual(self.js('JSON.stringify(policies)'), '[false]')
        self.js('elements.clear.onclick()')
        self.assertEqual(self.js('elements.draft.value'), 'unfinished')
        self.js('elements.clear.onclick()')
        self.assertEqual(self.js('JSON.stringify(policies)'), '[false,true]')

    def test_draft_reuses_separate_tab_without_navigating_blocked_page(self):
        self.js('''
            let opened, selected;
            browser.tabs.create = async data => { opened = data; };
            browser.tabs.update = async (id, data) => { selected = [id, data]; };
            ask('openDraft');
        ''')
        self.assertEqual(self.js('opened.url'), 'chrome-extension://fixture/draft.html')
        self.js("browser.tabs.query = async () => [{...opened, id: 42}]; ask('openDraft');")
        self.assertEqual(self.js('JSON.stringify(selected)'), '[42,{"active":true}]')

    def test_previous_page_requires_inactive_protection_and_current_session(self):
        self.js("let backs = []; browser.tabs.goBack = async id => backs.push(id); ask('previousPage')")
        self.assertEqual(self.js('backs.length'), '0')
        self.js("receive({...current,focus_paused:true})")
        self.js("ask('previousPage', {session:'old'})")
        self.assertEqual(self.js('backs.length'), '0')
        self.js("ask('previousPage')")
        self.assertEqual(self.js('JSON.stringify(backs)'), '[1]')

    def test_previous_page_ignores_stale_or_cleared_session_when_ended(self):
        self.js("let backs = []; browser.tabs.goBack = async id => backs.push(id);")
        # Sender and connection safeguards still apply after a session ends.
        self.js("receive({profile:'off', session:'', end:0, focus_paused:false})")
        self.js("""
            answer = null;
            callbacks.message({type:'previousPage', session:'a'},
                              {url:'https://example.com/', tab:{id:1, windowId:2}},
                              response => answer = response);
        """)
        self.assertEqual(self.js('answer'), 'null')
        self.assertEqual(self.js('backs.length'), '0')
        self.js("port = null; ask('previousPage', {session:'a'})")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.assertEqual(self.js('backs.length'), '0')
        # Restored connection allows goBack with stale session against cleared/empty/ended policy.
        self.js("port = fakePort; ask('previousPage', {session:'a'})")
        self.assertEqual(self.js('answer.ok'), 'true')
        self.assertEqual(self.js('JSON.stringify(backs)'), '[1]')
        self.js("policy = {}; ask('previousPage', {session:'stale'})")
        self.assertEqual(self.js('answer.ok'), 'true')
        self.assertEqual(self.js('JSON.stringify(backs)'), '[1,1]')
        self.js("receive({...current, end:1, focus_paused:false}); ask('previousPage', {session:'old'})")
        self.assertEqual(self.js('answer.ok'), 'true')
        self.assertEqual(self.js('JSON.stringify(backs)'), '[1,1,1]')
        # Active protection still rejects goBack.
        self.js("receive(current); ask('previousPage')")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.assertEqual(self.js('backs.length'), '3')

    def test_blocked_page_previous_button_respects_history_and_connection(self):
        self.js("""
            const elements = {};
            const sent = [];
            const window = {history: {length: 1}};
            const document = {getElementById(id) { return elements[id] ||= {value:'', textContent:''}; }};
            browser.runtime.onMessage = {addListener() {}};
            let mockPolicy = {session:'', profile:'off', end:0, connected:true};
            browser.runtime.sendMessage = async message => {
                sent.push(message);
                return message.type === 'getPolicy' ? mockPolicy : {ok: true};
            };
        """)
        blocked_js = Path('extension/blocked.js').read_text()
        # Single-entry tab: hidden and clicking sends no request.
        self.js('(() => {\n' + blocked_js + '\n})();')
        self.assertEqual(self.js('elements.previous.hidden'), 'true')
        self.js('sent.length = 0; elements.previous.onclick();')
        self.assertEqual(self.js('sent.length'), '0')
        self.assertIn('Unable to go back', self.js('elements.status.textContent'))

        # Multi-entry tab while disconnected or live: still hidden.
        self.js("window.history.length = 2; mockPolicy = {session:'', profile:'off', end:0, connected:false};")
        self.js('(() => {\n' + blocked_js + '\n})();')
        self.assertEqual(self.js('elements.previous.hidden'), 'true')
        self.js("mockPolicy = {...current, connected:true};")
        self.js('(() => {\n' + blocked_js + '\n})();')
        self.assertEqual(self.js('elements.previous.hidden'), 'true')

        # Multi-entry tab while ended and connected: visible and sends previousPage.
        self.js("mockPolicy = {session:'', profile:'off', end:0, connected:true}; elements.status.textContent = '';")
        self.js('(() => {\n' + blocked_js + '\n})();')
        self.assertEqual(self.js('elements.previous.hidden'), 'false')
        self.js('sent.length = 0; elements.previous.onclick();')
        self.assertEqual(self.js('sent.length'), '1')
        self.assertEqual(self.js('sent[0].type'), 'previousPage')
        self.assertEqual(self.js('elements.status.textContent'), '')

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

    def test_focus_pause_releases_rules_and_resume_sweeps_again(self):
        self.js("""
            redirects.set(1, 'docs.example');
            ask('allow', {host:'docs.example'});
            receive({...current, profile:'off', end:0, focus_paused:true, remaining_seconds:61});
            checkTab({id:3, url:'https://youtube.com/'});
            let swept = [];
            browser.tabs.query = async () => [{id:3, url:'https://youtube.com/'}];
            browser.tabs.update = async id => swept.push(id);
        """)
        self.assertEqual(self.js("blocked('youtube.com')"), 'false')
        self.js("ask('parkThought', {text:'Remember'}); receive({receipt:'abc'})")
        self.assertEqual(self.js('answer.ok'), 'true')
        self.js('receive(current)')
        self.assertEqual(self.js('swept.join()'), '3')
        self.assertEqual(self.js("blocked('docs.example')"), 'false')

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
        self.js("""
          let focused = false;
          elements.thought.focus = () => { focused = true; };
          elements.peek.onclick();
        """)
        self.assertEqual(self.js('focused'), 'true')
        self.assertIn('Save or clear', self.js('elements.status.textContent'))

    def test_same_session_extension_after_brief_expiry_preserves_temporary(self):
        self.js("redirects.set(1, 'new.example'); ask('allow', {host:'new.example'})")
        self.assertEqual(self.js('answer.ok'), 'true')
        self.assertEqual(self.js("blocked('new.example')"), 'false')
        self.js("lastWorkTab.set(2, 9)")
        # Simulate local policy.end briefly ticking past now right before extension arrives.
        self.js("policy = {...policy, end: Date.now() / 1000 - 2}; receive({...current, end: Date.now() / 1000 + 300})")
        self.assertEqual(self.js("blocked('new.example')"), 'false')
        self.assertEqual(self.js("lastWorkTab.get(2)"), '9')
        self.js("receive({...current, session:'b'})")
        self.assertEqual(self.js("blocked('new.example')"), 'true')

    def test_initial_sweep_does_not_inflate_detours(self):
        self.js("""
            let redirected = 0;
            browser.tabs.update = async () => { redirected++; };
            browser.tabs.query = async () => [
                {id: 10, active: true, url: 'https://youtube.com/'},
                {id: 11, audible: true, url: 'https://bad.example/'}
            ];
            receive({...current, end: current.end + 10});
        """)
        self.assertEqual(self.js('redirected'), '2')
        self.assertEqual(self.js('detours'), '0')
        self.js("ask('getPolicy')")
        self.assertEqual(self.js('answer.repeated'), 'false')
        self.js("checkTab({id: 12, url: 'https://another.example/'}, false)")
        self.assertEqual(self.js('detours'), '0')
        self.js("checkTab({id: 13, url: 'https://real1.example/'})")
        self.js("checkTab({id: 14, url: 'https://real2.example/'})")
        self.assertEqual(self.js('detours'), '2')
        self.js("ask('getPolicy')")
        self.assertEqual(self.js('answer.repeated'), 'true')

    def test_session_entry_sweeps_background_tabs_without_native_hits(self):
        self.js("""
            let swept = [];
            browser.tabs.query = async () => [
                {id: 11, url: 'https://youtube.com/watch'},
                {id: 12, url: 'https://arxiv.org/abs/123'},
                {id: 13, url: 'https://other.example/'}
            ];
            browser.tabs.update = async id => swept.push(id);
            receive({...current, session:'new'});
        """)
        self.assertEqual(self.js('swept.join()'), '11,13')
        # Firefox can still report the previous URL as the block page loads.
        self.js("callbacks.updated(11, {status:'loading'}, {id:11,url:'https://youtube.com/watch'})")
        self.js("receive({...policy, next_step:'New step'})")
        self.assertEqual(self.js('swept.length'), '2')
        self.assertEqual(self.js('messages.filter(m => m.blocked_hit).length'), '0')
        self.js("checkTab({id: 15, url: 'https://youtube.com/'})")
        self.assertEqual(self.js('messages.filter(m => m.blocked_hit).length'), '1')

    def test_peek_research_site_expiry_and_system_domain_rejection(self):
        self.js("""
            receive({...current, profile: 'research', blocked_sites: ['reddit.com'], domains: ['youtube.com']});
        """)
        self.assertEqual(self.js("canAllow('reddit.com')"), 'false')
        self.assertEqual(self.js("canPeek('reddit.com')"), 'true')
        self.assertEqual(self.js("canPeek('www.youtube.com')"), 'false')

        self.js("redirects.set(1, 'reddit.com'); ask('getPolicy')")
        self.assertEqual(self.js('answer.peek'), 'reddit.com')
        self.assertEqual(self.js('answer.review'), '')
        self.js("ask('peek', {host: 'reddit.com'})")
        self.assertEqual(self.js('answer.ok'), 'true')
        self.assertEqual(self.js("blocked('reddit.com')"), 'false')
        self.assertEqual(self.js("createdAlarms.at(-1).name"), 'peek:reddit.com')
        self.assertEqual(self.js("createdAlarms.at(-1).info.delayInMinutes"), '5')

        # Expired timestamp in temporary re-blocks the host.
        self.js("temporary.set('reddit.com', Date.now() / 1000 - 1)")
        self.assertEqual(self.js("blocked('reddit.com')"), 'true')

        # Re-peek and verify alarm expiry re-checks open matching tabs without incrementing detours.
        self.js("redirects.set(1, 'reddit.com'); ask('peek', {host: 'reddit.com'})")
        self.assertEqual(self.js("blocked('reddit.com')"), 'false')
        self.js("""
            let reblocked = [];
            browser.tabs.query = async () => [
                {id: 21, url: 'https://reddit.com/r/science'},
                {id: 22, url: 'https://arxiv.org/abs/1234'}
            ];
            browser.tabs.update = async (id, upd) => { reblocked.push({id, url: upd.url}); };
            callbacks.alarm({name: 'peek:reddit.com'});
        """)
        self.assertEqual(self.js("blocked('reddit.com')"), 'true')
        self.assertEqual(self.js('reblocked.length'), '1')
        self.assertEqual(self.js('reblocked[0].id'), '21')
        self.assertEqual(self.js('reblocked[0].url'), 'chrome-extension://fixture/blocked.html')
        self.assertEqual(self.js('detours'), '0')

        # System domains can never be peeked.
        self.js("redirects.set(1, 'www.youtube.com'); ask('getPolicy')")
        self.assertEqual(self.js('answer.peek'), '')
        self.js("ask('peek', {host: 'www.youtube.com'})")
        self.assertEqual(self.js('answer.ok'), 'false')
        self.assertEqual(self.js("blocked('www.youtube.com')"), 'true')

    def test_mv3_storage_session_persistence_and_blocked_ui(self):
        ctx = JavaScriptCore.Context.new()
        def eval_in(code):
            val = ctx.evaluate(code, -1)
            err = ctx.get_exception()
            if err:
                self.fail(err.get_message())
            return val.to_string()

        eval_in("""
            function URL(x) { this.protocol = 'https:'; this.hostname = x.split('/')[2]; }
            const listener = {addListener() {}};
            const store = {};
            const sessionArea = {
                async set(obj) { Object.assign(store, JSON.parse(JSON.stringify(obj))); },
                async get(keys) {
                    const out = {};
                    for (const k of keys) if (k in store) out[k] = JSON.parse(JSON.stringify(store[k]));
                    return out;
                }
            };
            const callbacks = {};
            const fakePort = {onMessage: listener, onDisconnect: listener, postMessage() {}};
            globalThis.browser = {
                runtime: {getURL: x => x, connectNative: () => fakePort, sendMessage() {},
                          onMessage: {addListener(fn) { callbacks.message = fn; }}},
                tabs: {query: async () => [], update: async () => {}, onUpdated: listener,
                       onActivated: listener, onRemoved: listener},
                windows: {onFocusChanged: listener},
                alarms: {create() {}, onAlarm: listener},
                storage: {session: sessionArea}
            };
            function setInterval() {}
            function setTimeout() {}
            function clearTimeout() {}
            const crypto = {randomUUID: () => 'abc'};
            const sender = {url:'blocked.html', tab:{id:1, windowId:2}};
            let answer;
            function ask(type, options={}) {
                answer = null;
                callbacks.message({type, session:'s1', ...options}, sender, response => answer = response);
            }
        """)
        eval_in(Path('extension/background.js').read_text())
        eval_in("""
            const pol = {session: 's1', profile: 'closed', end: Date.now() / 1000 + 300,
                         domains: ['youtube.com'], allowed_sites: ['arxiv.org']};
            receive(pol);
            redirects.set(1, 'docs.python.org');
            ask('allow', {host: 'docs.python.org'});
            lastWorkTab.set(2, 42);
            saveState();
        """)
        self.assertEqual(eval_in("blocked('docs.python.org')"), 'false')

        # Simulate worker restart: clear in-memory state and restore from JSON-backed session storage.
        eval_in("""
            policy = {};
            temporary.clear();
            detours = 0;
            lastWorkTab.clear();
            redirects.clear();
            restoreState();
        """)
        self.assertEqual(eval_in("blocked('docs.python.org')"), 'false')
        self.assertEqual(eval_in("lastWorkTab.get(2)"), '42')

        # Verify blocked.js displays carry_note + task, daemon_alive warning, and #peek button.
        self.js("""
            const elements = {};
            const sent = [];
            const document = {getElementById(id) { return elements[id] ||= {value:''}; }};
            browser.runtime.onMessage = {addListener() {}};
            let mockPolicy = {
                session: 's1', profile: 'research', end: Date.now() / 1000 + 300,
                connected: true, daemon_alive: false,
                task: 'Write paper', carry_note: 'Check eq 4', peek: 'reddit.com'
            };
            browser.runtime.sendMessage = async message => {
                sent.push(message);
                return message.type === 'getPolicy' ? mockPolicy : {ok: false};
            };
        """)
        self.js('(() => {\n' + Path('extension/blocked.js').read_text() + '\n})();')
        self.assertEqual(self.js('elements.step.textContent'), 'Check eq 4')
        self.assertEqual(self.js('elements.goal.textContent'),
                         "Focusdesk app isn't running — thoughts can't be saved right now.")
        self.assertEqual(self.js('elements.peek.hidden'), 'false')
        self.assertEqual(self.js('elements.exception.hidden'), 'true')
        self.js("elements.peek.onclick()")
        self.assertEqual(self.js('sent.at(-1).type'), 'peek')
        self.assertEqual(self.js('sent.at(-1).host'), 'reddit.com')
        self.assertIn('unavailable', self.js('elements.status.textContent'))

        # With daemon alive, #goal shows distinct task when #step displays carry_note.
        self.js("""
            mockPolicy = {...mockPolicy, daemon_alive: true};
            browser.runtime.sendMessage = async message => message.type === 'getPolicy' ? mockPolicy : {ok: true};
        """)
        self.js('(() => {\n' + Path('extension/blocked.js').read_text() + '\n})();')
        self.assertEqual(self.js('elements.step.textContent'), 'Check eq 4')
        self.assertEqual(self.js('elements.goal.textContent'), 'Write paper')

    def test_inactive_blocked_tabs_swept_on_policy_activation_and_rule_change(self):
        self.js("""
            let swept = [];
            browser.tabs.query = async () => [
                {id: 31, active: false, audible: false, url: 'https://youtube.com/watch'},
                {id: 32, active: false, audible: false, url: 'https://arxiv.org/abs/1'},
                {id: 33, active: false, audible: false, url: 'https://reddit.com/r/linux'}
            ];
            browser.tabs.update = async (id, upd) => swept.push({id, url: upd.url});
            receive({...current, session: 'activate', profile: 'research',
                     domains: ['youtube.com'], blocked_sites: []});
        """)
        self.assertEqual(self.js('swept.map(x => x.id).join()'), '31')
        self.assertEqual(self.js('swept[0].url'), 'chrome-extension://fixture/blocked.html')
        self.assertEqual(self.js('detours'), '0')

        # Adding a newly blocked site mid-session also sweeps inactive tabs without inflating detours.
        self.js("""
            swept = [];
            receive({...policy, blocked_sites: ['reddit.com']});
        """)
        self.assertEqual(self.js('swept.map(x => x.id).join()'), '31,33')
        self.assertEqual(self.js('detours'), '0')
