"""Checks for the guided Proxmark command recipes."""

from __future__ import annotations

import unittest

from pm0.workflows import WORKFLOWS, validate_workflow_command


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


if __name__ == "__main__":
    unittest.main()
