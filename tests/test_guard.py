import base64
import json
import tempfile
import time
import unittest
from pathlib import Path

import guard


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.domains = self.root / 'domains'
        self.hosts = self.root / 'hosts'
        self.lease = self.root / 'lease'
        self.journal = self.root / 'journal'
        self.hosts.write_text('127.0.0.1 localhost\n::1 localhost\n')
        self.domains.write_text('youtube.com\n# comment\nwww.youtube.com\n')

    def tearDown(self):
        self.tmp.cleanup()

    def test_start_extend_stop_cycle(self):
        g = guard.Guard(self.domains, self.hosts, self.lease, self.journal)
        self.assertEqual(g.end, 0)

        res = g.act({'op': 'start', 'minutes': 10})
        self.assertGreater(res['end'], time.time())
        self.assertEqual(res['domains'], ['youtube.com', 'www.youtube.com'])
        hosts_text = self.hosts.read_text()
        self.assertIn('0.0.0.0 youtube.com # managed by focusdesk', hosts_text)
        self.assertIn(':: www.youtube.com # managed by focusdesk', hosts_text)
        self.assertIn('127.0.0.1 localhost', hosts_text)

        ext = g.act({'op': 'extend', 'minutes': 5})
        self.assertGreaterEqual(ext['end'], res['end'] + 299)

        with self.assertRaises(ValueError):
            g.act({'op': 'extend', 'minutes': 180})

        stopped = g.act({'op': 'stop'})
        self.assertEqual(stopped['end'], 0)
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n::1 localhost\n')
        self.assertFalse(self.lease.exists())

    def test_resume_exact_seconds_is_bounded_and_does_not_replace_a_lease(self):
        g = guard.Guard(self.domains, self.hosts, self.lease, self.journal)
        for seconds in (False, 0, -1, 1.5, guard.MAX_LEASE_MINUTES * 60 + 1):
            with self.assertRaises(ValueError):
                g.act({'op': 'resume', 'seconds': seconds})
        before = int(time.time())
        reply = g.act({'op': 'resume', 'seconds': 121})
        self.assertTrue(before + 121 <= reply['end'] <= int(time.time()) + 121)
        self.assertIn('youtube.com', reply['domains'])
        with self.assertRaises(ValueError):
            g.act({'op': 'resume', 'seconds': 1})
        self.assertEqual(g.act({'op': 'status'}), reply)

    def test_empty_domains_allows_session(self):
        self.domains.write_text('# no host blocks\n\n')
        g = guard.Guard(self.domains, self.hosts, self.lease, self.journal)
        res = g.act({'op': 'start', 'minutes': 5})
        self.assertEqual(res['domains'], [])
        self.assertGreater(res['end'], time.time())
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n::1 localhost\n')

    def test_invalid_domain_rolls_back_lease(self):
        self.domains.write_text('not a domain!!\n')
        g = guard.Guard(self.domains, self.hosts, self.lease, self.journal)
        with self.assertRaises(ValueError):
            g.act({'op': 'start', 'minutes': 5})
        self.assertEqual(g.end, 0)
        self.assertFalse(self.lease.exists())

    def test_failed_extend_retains_original_lease_and_rules(self):
        g = guard.Guard(self.domains, self.hosts, self.lease, self.journal)
        original = g.act({'op': 'start', 'minutes': 10})
        hosts = self.hosts.read_bytes()
        self.domains.write_text('bad domain')
        with self.assertRaises(ValueError):
            g.act({'op': 'extend', 'minutes': 5})
        self.assertEqual(g.act({'op': 'status'}), original)
        self.assertEqual(int(self.lease.read_text()), original['end'])
        self.assertEqual(self.hosts.read_bytes(), hosts)

    def test_corrupt_lease_recovers_cleanly(self):
        self.lease.write_text('corrupted-text')
        g = guard.Guard(self.domains, self.hosts, self.lease, self.journal)
        self.assertEqual(g.end, 0)
        self.assertFalse(self.lease.exists())

    def test_journal_recovery_completes_tail_write(self):
        old = b'127.0.0.1 localhost\n'
        new = b'127.0.0.1 localhost\n0.0.0.0 youtube.com # managed by focusdesk\n'
        self.hosts.write_bytes(old + b'partial-garbage')
        # Exact prefix of new + suffix of old simulates interrupted tail write
        partial = new[:30] + old[30:]
        self.hosts.write_bytes(partial)
        self.journal.write_text(json.dumps([base64.b64encode(old).decode(), base64.b64encode(new).decode()]))
        guard.rules(False, self.domains, self.hosts, self.journal)
        self.assertEqual(self.hosts.read_bytes(), old)
        self.assertFalse(self.journal.exists())


if __name__ == '__main__':
    unittest.main()
