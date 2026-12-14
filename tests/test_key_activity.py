"""Fixtures from the selected upstream key command output, including PTY framing."""

import unittest

from pm0.key_activity import KeyActivity, KeyProgress


class KeyActivityTests(unittest.TestCase):
    def test_only_a_selected_single_command_gets_an_interpreted_view(self):
        activity = KeyActivity("hf mf autopwn --1k")
        self.assertEqual(activity.snapshot().kind, "classic_autopwn")
        for command in ("hf mf autopwn -h", "hf mf fchk --help", "hf mf chk -h",
                        "hf mf autopwn; hf mf dump",
                        "hf mf autopwnx", "help", "hf mf nested"):
            activity.reset(command)
            self.assertIsNone(activity.snapshot(), command)
            self.assertFalse(activity.feed("[+] Found valid key [ A0A1A2A3A4A5 ]\r\n"))

    def test_classic_autopwn_phase_keys_table_sources_and_deduplication(self):
        activity = KeyActivity("hf mf autopwn --1k")
        # Both ANSI color codes and UTF-8 output can be split by a PTY read.
        self.assertFalse(activity.feed("\x1b[33"))
        self.assertTrue(activity.feed("m[=]\x1b[0m --- Enter dictionary recovery mode -----\r\n"))
        self.assertEqual(activity.snapshot().phase, "Dictionary recovery")
        self.assertFalse(activity.feed("[+] Target sector   0 key type A -- found valid key [ \x1b[32"))
        self.assertTrue(activity.feed("mA0A1A2A3A4A5\x1b[0m ]\r\n"))
        self.assertEqual(len(activity.snapshot().keys), 1)
        self.assertFalse(activity.feed("[+] Target sector   0 key type A -- found valid key [ A0A1A2A3A4A5 ]\n"))
        self.assertTrue(activity.feed("[+] 000 | 003 | A0A1A2A3A4A5 | D | ------------ | 0\r\n"))
        self.assertTrue(activity.feed("[+] 001 | 007 | FFFFFFFFFFFF | U | ------------ | P\r\n"))
        self.assertEqual(len(activity.snapshot().keys), 2)
        self.assertEqual(activity.snapshot().keys[0].source, "dictionary")
        self.assertEqual(activity.snapshot().keys[1].source, "user")
        self.assertEqual(activity.snapshot().keys[1].sector, 1)
        self.assertFalse(activity.feed("[+] Target sector   1 key type A -- found valid key [ FFFFFFFFFFFF ]\n"))
        self.assertEqual(activity.snapshot().keys[1].source, "user")
        self.assertFalse(activity.feed("[+] 002 | 011 | ------------ | 0 | ------------ | 0\n"))
        self.assertFalse(activity.feed("[+] Card UID: A0A1A2A3A4A5\n"))
        self.assertTrue(activity.feed("[=] --- Enter hardnested key recovery mode --------\n"))
        self.assertEqual(activity.snapshot().phase, "Hardnested recovery")
        self.assertIsNone(activity.snapshot().progress)

    def test_classic_single_key_is_attributed_once_when_sector_appears(self):
        activity = KeyActivity("hf mf autopwn")
        self.assertTrue(activity.feed("[+] Found valid key [ A0A1A2A3A4A5 ]\n"))
        self.assertEqual(activity.snapshot().keys[0].sector, None)
        self.assertTrue(activity.feed("[+] Target sector   3 key type B -- found valid key [ A0A1A2A3A4A5 ]\n"))
        self.assertEqual(len(activity.snapshot().keys), 1)
        self.assertEqual((activity.snapshot().keys[0].sector, activity.snapshot().keys[0].key_type), (3, "B"))
        self.assertFalse(activity.feed("[+] Found valid key [ A0A1A2A3A4A5 ]\n"))

    def test_fchk_uses_only_real_per_strategy_fraction(self):
        activity = KeyActivity("hf mf fchk --1k")
        self.assertFalse(activity.feed(".++++++++++++\r\n"))
        self.assertIsNone(activity.snapshot().progress)
        self.assertTrue(activity.feed("[=] Running strategy 1\n"))
        self.assertFalse(activity.feed("\r[\\] Testing    25/  100 ( 25.0 %"))
        self.assertTrue(activity.feed(" )"))  # INPLACE has no newline.
        self.assertEqual(activity.snapshot().progress, KeyProgress("Strategy 1", 25, 100))
        self.assertEqual(activity.snapshot().progress.fraction, 0.25)
        self.assertTrue(activity.feed("\r[|] Testing    80/  100 ( 80.0 % )"))
        self.assertEqual(activity.snapshot().progress.done, 80)
        self.assertFalse(activity.feed("\r[/] Testing   101/  100 ( 101.0 % )"))
        self.assertEqual(activity.snapshot().progress.done, 80)
        self.assertTrue(activity.feed("\r\n[=] Running strategy 2\n"))
        self.assertIsNone(activity.snapshot().progress)
        self.assertTrue(activity.feed("\r[-] Testing     5/  100 ( 5.0 % )"))
        self.assertEqual(activity.snapshot().progress.label, "Strategy 2")
        activity.reset("hf mf fchk --4k")
        self.assertEqual(activity.snapshot().keys, ())
        self.assertIsNone(activity.snapshot().progress)

    def test_classic_chk_uses_upstream_strategy_progress_and_key_table(self):
        activity = KeyActivity("hf mf chk --1k -f keys.dic")
        self.assertEqual(activity.snapshot().kind, "classic_chk")
        self.assertIsNone(activity.snapshot().progress)
        self.assertTrue(activity.feed("[=] Running strategy 1\r\n"))
        self.assertTrue(activity.feed("\r[\\] Testing    25/  100 ( 25.0 % )"))
        self.assertEqual(activity.snapshot().progress, KeyProgress("Strategy 1", 25, 100))
        self.assertTrue(activity.feed("\r[+] 002 | 011 | A0A1A2A3A4A5 | D | ------------ | 0\r\n"))
        self.assertEqual([(key.sector, key.key_type, key.value, key.source)
                          for key in activity.snapshot().keys],
                         [(2, "A", "A0A1A2A3A4A5", "dictionary")])
        self.assertTrue(activity.feed("[=] Running strategy 2\n"))
        self.assertIsNone(activity.snapshot().progress)

    def test_mifare_plus_uses_explicit_keys_and_no_fake_dot_percentage(self):
        activity = KeyActivity("hf mfp chk -s 0 -e 6")
        self.assertFalse(activity.feed("....+...R...\n"))
        self.assertIsNone(activity.snapshot().progress)
        key_a = "00112233445566778899AABBCCDDEEFF"
        key_b = "FFEEDDCCBBAA99887766554433221100"
        self.assertTrue(activity.feed(f"[=] Found key for sector 0 key A [ {key_a} ]\r\n"))
        self.assertFalse(activity.feed(f"[=] Found key for sector 0 key A [ {key_a} ]\n"))
        self.assertTrue(activity.feed(f"[=] 000 | {key_a} | {key_b}\n"))
        self.assertEqual([(item.sector, item.key_type, item.value) for item in activity.snapshot().keys],
                         [(0, "A", key_a), (0, "B", key_b)])
        self.assertFalse(activity.feed("[=] 001 | -------------------------------- | --------------------------------\n"))
        self.assertFalse(activity.feed("[=] Found key for sector 1 key A [ 00112233 ]\n"))

    def test_iclass_chunk_and_spaced_key_survive_split_escape_sequences(self):
        activity = KeyActivity("hf iclass chk -f iclass_default_keys")
        self.assertFalse(activity.feed("\x1b]0;title\x1b"))
        self.assertFalse(activity.feed("\\\r[\\] Chunk [003/"))
        self.assertTrue(activity.feed("10]"))
        self.assertEqual(activity.snapshot().progress, KeyProgress("Dictionary position", 3, 10))
        self.assertFalse(activity.feed("\r[|] Chunk [011/10]"))
        self.assertEqual(activity.snapshot().progress.done, 3)
        self.assertTrue(activity.feed("\r\n[+] Found valid key \x1b[32m00 11 22 33 44 55 66 77\x1b[0m\r\n"))
        self.assertEqual(activity.snapshot().keys[0].value, "0011223344556677")
        self.assertNotIn("0011223344556677", repr(activity.snapshot()))
        self.assertFalse(activity.feed("[+] Found valid key 00 11 22 33 44 55 66 77\n"))

    def test_oversize_untrusted_line_cannot_become_a_key(self):
        activity = KeyActivity("hf mf autopwn")
        self.assertFalse(activity.feed("X" * 5000 + "[+] Found valid key [ A0A1A2A3A4A5 ]\n"))
        self.assertEqual(activity.snapshot().keys, ())
        self.assertTrue(activity.feed("[+] Found valid key [ A0A1A2A3A4A5 ]\n"))

    def test_retained_key_count_is_bounded_for_noisy_output(self):
        activity = KeyActivity("hf mf autopwn")
        for index in range(300):
            activity.feed(f"[+] Found valid key [ {index:012X} ]\n")
        self.assertEqual(len(activity.snapshot().keys), activity._MAX_KEYS)
        # Existing sector entries can still be updated at the cap.
        activity.reset("hf mf autopwn")
        activity.feed("[+] Target sector 0 key type A -- found valid key [ 000000000001 ]\n")
        for index in range(300):
            activity.feed(f"[+] Found valid key [ {index + 1000:012X} ]\n")
        self.assertEqual(len(activity.snapshot().keys), activity._MAX_KEYS)
        self.assertTrue(activity.feed("[+] 000 | 003 | 000000000001 | D | ------------ | 0\n"))
        self.assertEqual(len(activity.snapshot().keys), activity._MAX_KEYS)
        self.assertEqual(activity.snapshot().keys[0].source, "dictionary")


if __name__ == "__main__":
    unittest.main()
