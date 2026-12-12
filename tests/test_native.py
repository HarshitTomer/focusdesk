import time
import unittest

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
        }
        active = native.build_policy(state, now=now)
        self.assertEqual(active['profile'], 'research')
        self.assertEqual(active['blocked_sites'], ['reddit.com'])
        self.assertEqual(active['task'], 'Read paper')

        expired = native.build_policy(state, now=now + 600)
        self.assertEqual(expired['profile'], 'off')
        self.assertEqual(expired['end'], 0)
        self.assertEqual(expired['blocked_sites'], [])
        self.assertEqual(expired['allowed_sites'], ['arxiv.org'])

    def test_sanitize_host(self):
        self.assertEqual(native.sanitize_host('GitHub.COM', ['reddit.com'], False), 'github.com')
        self.assertEqual(native.sanitize_host('old.reddit.com', ['reddit.com'], False), '')
        self.assertEqual(native.sanitize_host('github.com', [], True), '')
        self.assertEqual(native.sanitize_host('bad host/path', [], False), '')


if __name__ == '__main__':
    unittest.main()
