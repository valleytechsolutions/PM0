"""Checks for the guided Proxmark command recipes."""

from __future__ import annotations

import unittest

from pm0.workflows import (
    WORKFLOWS, WORKFLOW_CATEGORIES, Workflow, grouped_workflows,
    validate_workflow_command, workflows_by_category,
)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflows = {workflow.key: workflow for workflow in WORKFLOWS}

    def run_command(self, key: str, line: str) -> str:
        return validate_workflow_command(self.workflows[key], line)

    def test_unique_paths_and_impact(self):
        self.assertEqual(len(self.workflows), len(WORKFLOWS))
        self.assertTrue({"read", "capture", "write", "simulate", "test"} ==
                        {workflow.impact for workflow in WORKFLOWS})
        for workflow in WORKFLOWS:
            self.assertTrue(workflow.prefill.startswith(workflow.command))
            self.assertEqual(workflow.requires_confirmation,
                             workflow.impact in {"write", "simulate", "test"})

    def test_read_and_capture_commands_allow_upstream_flags(self):
        self.assertEqual(self.run_command("lf_search", "lf search"), "lf search")
        self.assertEqual(self.run_command("lf_em_watch", "lf em 410x reader -@"),
                         "lf em 410x reader -@")
        self.assertEqual(self.run_command("hf_sniff", "hf 14a sniff -c -r"),
                         "hf 14a sniff -c -r")
        self.assertEqual(self.run_command("iclass_dump", "hf iclass dump --ki 0 --dense"),
                         "hf iclass dump --ki 0 --dense")

    def test_saved_capture_pipeline_stays_offline_until_explicit_device_fetch(self):
        for key, command in (
            ("trace_load", "trace load -f capture.trace"),
            ("hf_mf_list", "hf mf list -1 -c"),
            ("data_load", "data load -f lf_capture.pm3"),
            ("lf_search_buffer", "lf search -1uc"),
            ("data_samples", "data samples -n 10000"),
        ):
            with self.subTest(key=key):
                self.assertEqual(self.run_command(key, command), command)
        for key, command in (
            ("trace_load", "trace load -f"),
            ("data_load", "data load"),
            ("lf_search_buffer", "lf search"),
        ):
            with self.subTest(key=key, command=command), self.assertRaises(ValueError):
                self.run_command(key, command)
        # Deliberately fetching the device trace remains editable for a connected session.
        self.assertEqual(self.run_command("hf_mf_list", "hf mf list -c"),
                         "hf mf list -c")

    def test_bwm_status_is_read_only_and_setcap_needs_explicit_capacity(self):
        for key, command in (
            ("bwm_ble_status", "pm5 bwm ble status"),
            ("bwm_wifi_status", "pm5 bwm wifi status"),
            ("bwm_setcap", "pm5 bwm setcap --cap 500"),
        ):
            with self.subTest(key=key):
                self.assertEqual(self.run_command(key, command), command)
        self.assertTrue(self.workflows["bwm_setcap"].requires_confirmation)
        for command in ("pm5 bwm setcap", "pm5 bwm setcap --cap",
                        "pm5 bwm setcap --cap 0", "pm5 bwm setcap --cap unknown"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.run_command("bwm_setcap", command)
        self.assertTrue(self.workflows["bwm_wifi_join"].requires_confirmation)
        with self.assertRaisesRegex(ValueError, "masked BWM Wi-Fi guide"):
            self.run_command("bwm_wifi_join", "pm5 bwm wifi on --ssid Home --pwd testpass123")

    def test_em_clone_and_sim_need_five_byte_id(self):
        self.assertEqual(self.run_command("em_clone", "lf em 410x clone --id 0f0368568b --q5"),
                         "lf em 410x clone --id 0f0368568b --q5")
        self.assertEqual(self.run_command("em_sim", "lf em 410x sim --id=0F0368568B"),
                         "lf em 410x sim --id=0F0368568B")
        for key in ("em_clone", "em_sim"):
            for bad in ("", "123", "0F0368568X"):
                with self.subTest(key=key, bad=bad), self.assertRaisesRegex(ValueError, "10 hexadecimal"):
                    self.run_command(key, f"{self.workflows[key].command} --id {bad}")

    def test_hid_clone_and_sim_accept_raw_or_wiegand(self):
        for key in ("hid_clone", "hid_sim"):
            base = self.workflows[key].command
            self.assertEqual(self.run_command(key, f"{base} -r 2006ec0c86"),
                             f"{base} -r 2006ec0c86")
            self.assertEqual(self.run_command(key, f"{base} -w H10301 --fc 118 --cn 1603"),
                             f"{base} -w H10301 --fc 118 --cn 1603")
            self.assertEqual(self.run_command(key, f"{base} --bin 100011"),
                             f"{base} --bin 100011")
            with self.assertRaisesRegex(ValueError, "even-length raw hex"):
                self.run_command(key, f"{base} -r 123")
            with self.assertRaisesRegex(ValueError, "even-length raw hex"):
                self.run_command(key, f"{base} -w H10301 --fc 118")

    def test_indala_clone_accepts_three_supported_forms(self):
        for options in ("-r a0000000a0002021", "--heden 888", "--fc 123 --cn 1337"):
            line = "lf indala clone " + options
            self.assertEqual(self.run_command("indala_clone", line), line)
        with self.assertRaisesRegex(ValueError, "even-length raw hex"):
            self.run_command("indala_clone", "lf indala clone -r abc")

    def test_hid_reader_test_requires_format_field_and_fixed_value(self):
        good = "lf hid brute -w H10301 --field cn --fc 21 -d 2000"
        self.assertEqual(self.run_command("hid_brute", good), good)
        for bad in ("lf hid brute", "lf hid brute -w H10301 --field cn",
                    "lf hid brute -w H10301 --field foo --fc 21",
                    "lf hid brute -w --field cn --fc 21"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.run_command("hid_brute", bad)

    def test_workflow_cannot_run_another_or_multiple_commands(self):
        for bad in ("hf search", "hf 14a sniff; lf sniff", "hf 14a sniff\nlf sniff",
                    "hf 14a sniff && lf sniff", "hf 14a sniff 'open"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.run_command("hf_sniff", bad)

    def test_categories_preserve_menu_order_and_positional_workflow_api(self):
        legacy = Workflow("example", "Example", "hf search", "hf search",
                          "Example", "read", "One card")
        self.assertEqual(legacy.category, "Advanced")
        groups = grouped_workflows()
        self.assertEqual(tuple(category for category, _ in groups), WORKFLOW_CATEGORIES)
        self.assertEqual(sum(len(guides) for _, guides in groups), len(WORKFLOWS))
        for category, guides in groups:
            self.assertEqual(guides, workflows_by_category(category))
            self.assertTrue(all(guide.category == category for guide in guides))
        with self.assertRaises(ValueError):
            workflows_by_category("Missing")

    def test_new_read_capture_and_advanced_guides(self):
        for key, command in (
            ("hf_search", "hf search"),
            ("hf_14a_info", "hf 14a info -nsv"),
            ("mf_rdbl", "hf mf rdbl --blk 0 -k A0A1A2A3A4A5"),
            ("mf_rdsc", "hf mf rdsc -s 0 -k A0A1A2A3A4A5"),
            ("mf_dump", "hf mf dump --4k -f classic.bin"),
            ("mf_view", "hf mf view -f classic.bin"),
            ("mf_ndefread", "hf mf ndefread -v"),
            ("mfu_info", "hf mfu info"),
            ("mfu_rdbl", "hf mfu rdbl -b 4"),
            ("mfu_dump", "hf mfu dump -f ntag"),
            ("mfu_ndefread", "hf mfu ndefread"),
            ("trace_save", "trace save -1 -f capture"),
            ("hf_14a_apdu", "hf 14a apdu -st -d 00A4040000"),
            ("emv_reader", "emv reader -v"),
        ):
            with self.subTest(key=key):
                self.assertEqual(self.run_command(key, command), command)
        for key, command in (
            ("mf_rdbl", "hf mf rdbl"),
            ("mf_rdsc", "hf mf rdsc -s"),
            ("mf_rdsc", "hf mf rdsc -s 0 -k 1234"),
            ("mf_view", "hf mf view"),
            ("mfu_rdbl", "hf mfu rdbl --blk 4"),
            ("trace_save", "trace save -1"),
            ("hf_14a_apdu", "hf 14a apdu -d 0GG0"),
            ("hf_14a_apdu", "hf 14a apdu -d 00A40400"),
            ("hf_14a_apdu", "hf 14a apdu -sk -d 00A40400"),
        ):
            with self.subTest(key=key, command=command), self.assertRaises(ValueError):
                self.run_command(key, command)
        self.assertTrue(self.workflows["hf_14a_apdu"].requires_confirmation)

    def test_desfire_read_guides_require_explicit_application_and_file(self):
        for key, command in (
            ("des_info", "hf mfdes info"),
            ("des_version", "hf mfdes getversion --dfname D2760000850100"),
            ("des_apps", "hf mfdes lsapp --files --no-auth"),
            ("des_settings", "hf mfdes getfilesettings --aid 123456 --fid 01 --no-auth"),
            ("des_read", "hf mfdes read --aid 123456 --fid 01 --no-auth"),
        ):
            with self.subTest(key=key):
                self.assertEqual(self.run_command(key, command), command)
                self.assertFalse(self.workflows[key].requires_confirmation)
        for key, command in (
            ("des_settings", "hf mfdes getfilesettings --aid 123456"),
            ("des_settings", "hf mfdes getfilesettings --aid 12 --fid 01"),
            ("des_read", "hf mfdes read --aid 123456 --fid GG"),
            ("des_read", "hf mfdes read --fid 01"),
        ):
            with self.subTest(key=key, command=command), self.assertRaises(ValueError):
                self.run_command(key, command)

    def test_classic_write_and_restore_require_complete_values(self):
        block = "hf mf wrbl --blk 1 -d 000102030405060708090a0b0c0d0e0f"
        self.assertEqual(self.run_command("mf_wrbl", block), block)
        self.assertEqual(self.run_command("mf_restore", "hf mf restore --4k -f classic.bin"),
                         "hf mf restore --4k -f classic.bin")
        self.assertEqual(self.run_command("mf_ndefwrite", "hf mf ndefwrite -d 0300FE"),
                         "hf mf ndefwrite -d 0300FE")
        self.assertEqual(self.run_command("mf_ndefwrite", "hf mf ndefwrite -f message.bin"),
                         "hf mf ndefwrite -f message.bin")
        for key, command in (
            ("mf_wrbl", "hf mf wrbl -d 00"),
            ("mf_wrbl", "hf mf wrbl --blk 1 -d 00"),
            ("mf_restore", "hf mf restore --4k"),
            ("mf_ndefwrite", "hf mf ndefwrite"),
            ("mf_ndefwrite", "hf mf ndefwrite -d 123"),
            ("mf_ndefwrite", "hf mf ndefwrite -d -f message.bin"),
        ):
            with self.subTest(key=key, command=command), self.assertRaises(ValueError):
                self.run_command(key, command)

    def test_magic_card_guides_use_native_commands_and_guard_writes(self):
        self.assertEqual(self.run_command("magic_cview", "hf mf cview --4k --gdm"),
                         "hf mf cview --4k --gdm")
        self.assertEqual(self.run_command("magic_csave", "hf mf csave --1k -f test-card"),
                         "hf mf csave --1k -f test-card")
        with self.assertRaisesRegex(ValueError, "filename"):
            self.run_command("magic_csave", "hf mf csave --1k")
        with self.assertRaisesRegex(ValueError, "remove --emu"):
            self.run_command("magic_csave", "hf mf csave -f test-card --emu")

        for line in ("hf mf cload --1k -f test-card.bin", "hf mf cload --gdm --emu"):
            with self.subTest(line=line):
                self.assertEqual(self.run_command("magic_cload", line), line)
        for line in ("hf mf cload", "hf mf cload -f", "hf mf cload -f test-card.bin --emu"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "one source"):
                self.run_command("magic_cload", line)

        for line in ("hf mf csetuid -u 01020304",
                     "hf mf csetuid --uid 01020304050607 -a 0004 -s 08 --gdm"):
            with self.subTest(line=line):
                self.assertEqual(self.run_command("magic_csetuid", line), line)
        for line in ("hf mf csetuid", "hf mf csetuid -u 010203",
                     "hf mf csetuid -u 0102030Z",
                     "hf mf csetuid -u 01020304 -a 000",
                     "hf mf csetuid -u 01020304 -s 0008",
                     "hf mf csetuid -u 01020304 -w"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                self.run_command("magic_csetuid", line)
        self.assertFalse(self.workflows["magic_cview"].requires_confirmation)
        self.assertFalse(self.workflows["magic_csave"].requires_confirmation)
        self.assertTrue(self.workflows["magic_cload"].requires_confirmation)
        self.assertTrue(self.workflows["magic_csetuid"].requires_confirmation)

    def test_ultralight_write_uses_current_block_option_and_data_sizes(self):
        for data in ("01234567", "000102030405060708090A0B0C0D0E0F"):
            line = f"hf mfu wrbl -b 4 -d {data}"
            self.assertEqual(self.run_command("mfu_wrbl", line), line)
        self.assertEqual(self.run_command("mfu_restore", "hf mfu restore -f ntag.bin"),
                         "hf mfu restore -f ntag.bin")
        for line in ("hf mfu ndefwrite --text Hello",
                     "hf mfu ndefwrite --uri https://proxmark.com",
                     "hf mfu ndefwrite -d 0300FE",
                     "hf mfu ndefwrite -f message.bin"):
            self.assertEqual(self.run_command("mfu_ndefwrite", line), line)
        for key, command in (
            ("mfu_wrbl", "hf mfu wrbl --blk 4 -d 01234567"),
            ("mfu_wrbl", "hf mfu wrbl -b 4 -d 0123"),
            ("mfu_restore", "hf mfu restore"),
            ("mfu_ndefwrite", "hf mfu ndefwrite"),
            ("mfu_ndefwrite", "hf mfu ndefwrite -d 123"),
            ("mfu_ndefwrite", "hf mfu ndefwrite -d --text Hello"),
        ):
            with self.subTest(key=key, command=command), self.assertRaises(ValueError):
                self.run_command(key, command)

    def test_indala_sim_accepts_exact_upstream_raw_alias(self):
        for options in ("--raw a0000000a0002021", "--heden 888", "--fc 123 --cn 1337"):
            line = "lf indala sim " + options
            self.assertEqual(self.run_command("indala_sim", line), line)
        for line in ("lf indala sim", "lf indala sim --raw abc"):
            with self.assertRaises(ValueError):
                self.run_command("indala_sim", line)
        self.assertTrue(self.workflows["indala_sim"].requires_confirmation)

    def test_generic_nfc_identify_keycheck_and_saved_capture_guides(self):
        for key, command in (
            ("hf_14a_reader", "hf 14a reader -@"),
            ("mf_info", "hf mf info -v"),
            ("mf_fchk", "hf mf fchk --1k -k FFFFFFFFFFFF"),
            ("hf_14a_ndefread", "hf 14a ndefread -f message"),
            ("emv_search", "emv search -st"),
            ("data_save", "data save --wave -f lf_capture"),
        ):
            with self.subTest(key=key):
                self.assertEqual(self.run_command(key, command), command)
        with self.assertRaisesRegex(ValueError, "filename"):
            self.run_command("data_save", "data save --wave")

    def test_generic_ndef_write_and_format_are_guarded(self):
        for command in ("hf 14a ndefwrite -d 0000",
                        "hf 14a ndefwrite -f message.bin"):
            self.assertEqual(self.run_command("hf_14a_ndefwrite", command), command)
        for command in ("hf 14a ndefwrite", "hf 14a ndefwrite -d 123",
                        "hf 14a ndefwrite -d -f message.bin"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.run_command("hf_14a_ndefwrite", command)
        self.assertEqual(self.run_command("hf_14a_ndefformat", "hf 14a ndefformat -v"),
                         "hf 14a ndefformat -v")
        for key in ("hf_14a_ndefwrite", "hf_14a_ndefformat"):
            self.assertTrue(self.workflows[key].requires_confirmation)

    def test_native_brute_and_hf_sim_require_explicit_values_and_confirmation(self):
        self.assertEqual(self.run_command("em_brute", "lf em 410x brute -f ids.txt"),
                         "lf em 410x brute -f ids.txt")
        with self.assertRaisesRegex(ValueError, "filename"):
            self.run_command("em_brute", "lf em 410x brute")
        for command in ("hf 14a sim -t 1 -u 11223344",
                        "hf 14a sim --type 2 --uid 11223344556677"):
            self.assertEqual(self.run_command("hf_14a_sim", command), command)
        for command in ("hf 14a sim", "hf 14a sim -t 0", "hf 14a sim -t 16",
                        "hf 14a sim -t x", "hf 14a sim -t 1 --uid 123"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.run_command("hf_14a_sim", command)
        for key in ("em_brute", "hf_14a_sim"):
            self.assertTrue(self.workflows[key].requires_confirmation)


if __name__ == "__main__":
    unittest.main()
