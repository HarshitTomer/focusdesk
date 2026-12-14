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
        self.assertEqual(expired['allowed_sites'], ['arxiv.org'])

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
