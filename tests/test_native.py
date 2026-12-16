import json
import tempfile
import time
import unittest
from pathlib import Path

import native


class NativeTests(unittest.TestCase):
    def test_build_policy_active_and_expired(self):
        now = time.time()
        state = {
            'profile': 'research',
            'domains': ['youtube.com'],
            'blocked_sites': ['reddit.com'],
            'allowed_sites': ['arxiv.org'],
            'end': now + 300,
            'task': 'Read paper',
            'next_step': 'Read section 2',
            'carry_note': 'Check eq 4',
        }
        active = native.build_policy(state, now=now)
        self.assertEqual(active['profile'], 'research')
        self.assertEqual(active['blocked_sites'], ['reddit.com'])
        self.assertEqual(active['task'], 'Read paper')
        self.assertEqual(active['next_step'], 'Read section 2')
        self.assertEqual(active['carry_note'], 'Check eq 4')

        expired = native.build_policy(state, now=now + 600)
        self.assertEqual(expired['profile'], 'off')
        self.assertEqual(expired['end'], 0)
        self.assertEqual(expired['blocked_sites'], [])
        self.assertEqual(expired['next_step'], '')
        self.assertEqual(expired['carry_note'], '')
        self.assertEqual(expired['allowed_sites'], ['arxiv.org'])
        self.assertTrue(active['daemon_alive'])
        self.assertFalse(native.build_policy(state, now=now, alive=False)['daemon_alive'])

    def test_daemon_alive_and_park_requires_alive_daemon(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            now = 1000.0
            self.assertFalse(native.daemon_alive(run, now=now))
            (run / 'status.json').write_text(json.dumps({'updated_at': now - 5}))
            self.assertTrue(native.daemon_alive(run, now=now))
            (run / 'status.json').write_text(json.dumps({'updated_at': now - 25}))
            self.assertFalse(native.daemon_alive(run, now=now))

            state = {'session': 's1', 'end': time.time() + 60, 'profile': 'closed'}
            entry = run / 'browser-1'
            receipt_dead = native.handle_message(
                {'park': 'Unsaved thought', 'request': 'req-dead'},
                state,
                entry,
                run_dir=run,
                alive=False,
            )
            self.assertIsNone(receipt_dead)
            self.assertEqual(list(run.glob('inbox-*')), [])

            receipt_live = native.handle_message(
                {'park': 'Saved thought', 'request': 'req-live'},
                state,
                entry,
                run_dir=run,
                alive=True,
            )
            self.assertEqual(receipt_live, 'req-live')
            inbox = [json.loads(p.read_text()) for p in run.glob('inbox-*')]
            self.assertEqual([item['text'] for item in inbox], ['Saved thought'])

    def test_session_action_and_capture_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {'session': 'current', 'end': time.time() + 10, 'profile': 'closed'}
            self.assertEqual(native.build_policy(state)['session'], 'current')
            self.assertFalse(native.build_policy(state, time.time() + 20)['session'])
            for session in ('old', 'current'):
                native.handle_message({'smaller': session}, state, None, tmp)
            receipt = native.handle_message({'park': 'Later', 'request': 'abc'}, state, None, tmp)
            self.assertEqual(receipt, 'abc')
            entries = [json.loads(path.read_text()) for path in Path(tmp).glob('inbox-*')]
            self.assertCountEqual([e['text'] for e in entries], ['current', 'Later'])

    def test_paused_policy_retains_context_without_rules(self):
        state = dict(focus_paused=True, remaining_seconds=61, session='7', task='Proof',
                     end=500, profile='closed', domains=['example.org'])
        policy = native.build_policy(state, now=100)
        self.assertEqual((policy['profile'], policy['end'], policy['domains']), ('off', 0, []))
        self.assertTrue(policy['focus_paused'])
        self.assertEqual((policy['remaining_seconds'], policy['task'], policy['session']), (61, 'Proof', '7'))

    def test_sanitize_host(self):
        self.assertEqual(native.sanitize_host('GitHub.COM', ['reddit.com'], False), 'github.com')
        self.assertEqual(native.sanitize_host('old.reddit.com', ['reddit.com'], False), '')
        self.assertEqual(native.sanitize_host('github.com', [], True), '')
        self.assertEqual(native.sanitize_host('bad host/path', [], False), '')

    def test_handle_message_writes_inbox_and_browser_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            entry = run / 'browser-123'
            state = {'excluded_sites': ['bank.example'], 'paused': False}
            native.handle_message(
                {'family': 'chromium', 'host': 'arxiv.org', 'blocked_hit': True, 'park': '  Read appendix B  '},
                state,
                entry,
                run_dir=run,
            )
            b = json.loads(entry.read_text())
            self.assertEqual(b['host'], 'arxiv.org')
            self.assertEqual(b['family'], 'chromium')

            inbox_items = [json.loads(p.read_text()) for p in sorted(run.glob('inbox-*.json'))]
            kinds = {x['kind']: x['text'] for x in inbox_items}
            self.assertIn('redirect', kinds)
            self.assertEqual(kinds.get('park'), 'Read appendix B')


if __name__ == '__main__':
    unittest.main()
