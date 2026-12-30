"""Named APDU examples stay valid and identify the requested record."""

import unittest

from pm0.apdu import build_apdu_commands, normalize_apdu_hex
from pm0.apdu_templates import APDU_TEMPLATES, template_by_name


class ApduTemplateTests(unittest.TestCase):
    def test_all_templates_are_unique_valid_single_commands(self):
        self.assertEqual(len(APDU_TEMPLATES), 11)
        self.assertEqual(len({item.name for item in APDU_TEMPLATES}), 11)
        self.assertEqual(len({item.apdu_hex for item in APDU_TEMPLATES}), 11)
        for item in APDU_TEMPLATES:
            with self.subTest(item=item.name):
                self.assertEqual(normalize_apdu_hex(item.apdu_hex), item.apdu_hex)
                self.assertTrue(item.description)
                self.assertEqual(build_apdu_commands((item.apdu_hex,)),
                                 (f"hf 14a apdu --select -d {item.apdu_hex}",))

    def test_record_templates_match_sfi_and_record_number(self):
        for sfi, record in ((1, 1), (2, 1), (1, 2)):
            with self.subTest(sfi=sfi, record=record):
                template = template_by_name(f"Read SFI {sfi} record {record}")
                apdu = bytes.fromhex(template.apdu_hex)
                self.assertEqual(apdu, bytes((0x00, 0xB2, record, (sfi << 3) | 0x04, 0x00)))
        with self.assertRaises(ValueError):
            template_by_name("Read SFI 31 record 5")

    def test_select_apdus_encode_declared_aid_length(self):
        for item in APDU_TEMPLATES:
            if not item.name.startswith("Select "):
                continue
            with self.subTest(item=item.name):
                apdu = bytes.fromhex(item.apdu_hex)
                self.assertEqual(apdu[:4], bytes((0, 0xA4, 4, 0)))
                self.assertEqual(len(apdu), 6 + apdu[4])
                self.assertEqual(apdu[-1], 0)


if __name__ == "__main__":
    unittest.main()
