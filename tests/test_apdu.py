"""Focused fixtures for the selected RRG client's APDU CLI framing."""

import unittest

from pm0.apdu import (
    MAX_APDU_BYTES,
    MAX_APDU_COMMANDS,
    FIELD_OFF_COMMAND,
    ApduResponse,
    build_apdu_commands,
    normalize_apdu_hex,
    parse_apdu_response,
)


class ApduTests(unittest.TestCase):
    def test_normalize_accepts_spaced_hex(self):
        self.assertEqual(normalize_apdu_hex("00 a4 04 00 00"), "00A4040000")

    def test_input_bound_matches_selected_client_parser(self):
        self.assertEqual(len(normalize_apdu_hex("00" * MAX_APDU_BYTES)) // 2,
                         MAX_APDU_BYTES)
        with self.assertRaises(ValueError):
            normalize_apdu_hex("00" * (MAX_APDU_BYTES + 1))

    def test_normalize_rejects_malformed_or_unsafe_input(self):
        for value in ("", " ", "00A4", "00A404000", "00A40400; hw version",
                      "00A40400\nquit", "00A40400\t", "GG000000", "00" * (MAX_APDU_BYTES + 1)):
            with self.subTest(value=value[:30]), self.assertRaises(ValueError):
                normalize_apdu_hex(value)

    def test_one_command_selects_and_drops_field(self):
        self.assertEqual(build_apdu_commands(["00 A4 04 00"]),
                         ("hf 14a apdu --select -d 00A40400",))

    def test_sequence_selects_once_and_keeps_until_last(self):
        self.assertEqual(build_apdu_commands(["00A40400", "00 B2 01 0C 00", "0084000008"]), (
            "hf 14a apdu --select --keep -d 00A40400",
            "hf 14a apdu --keep -d 00B2010C00",
            "hf 14a apdu -d 0084000008",
        ))
        self.assertEqual(FIELD_OFF_COMMAND, "hf 14a reader --drop")

    def test_sequence_is_bounded_before_execution(self):
        for values in ([], ["00A40400"] * (MAX_APDU_COMMANDS + 1), "00A40400"):
            with self.subTest(count=len(values)), self.assertRaises(ValueError):
                build_apdu_commands(values)

    def test_parses_only_explicit_upstream_response(self):
        text = "[+] >>> 00 A4 04 00 00\r\n[+] <<< 6F 01 02 90 00 | ...\r\n[+] <<< status: 90 00 - Success\r\n"
        self.assertEqual(parse_apdu_response(text), ApduResponse("6F01029000", "6F0102", "9000", "Success"))

    def test_pty_ansi_and_last_response(self):
        text = "[+] <<< 6A 82 | ..\n[+] <<< status: 6A 82 - File not found\r\x1b[32m[+] <<< 90 00 | ..\x1b[0m\r[+] <<< status: 90 00 - OK"
        self.assertEqual(parse_apdu_response(text), ApduResponse("9000", "", "9000", "OK"))

    def test_does_not_guess_from_echo_status_only_or_mismatch(self):
        for text in ("[+] >>> 00 A4 04 00 90 00", "[+] <<< status: 90 00 - OK",
                     "[+] 9000", "[+] <<< 90 00 | ..\n[+] <<< status: 6A 82 - Wrong",
                     "[+] <<< 90 | ."):
            with self.subTest(text=text):
                self.assertIsNone(parse_apdu_response(text))


if __name__ == "__main__":
    unittest.main()
