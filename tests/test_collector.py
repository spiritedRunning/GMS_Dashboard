#!/usr/bin/env python3
"""Unit tests for XtsCollector."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xts_collector import XtsCollector


class TestXtsCollector(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.gms_root = self.root / "GMS"
        self.tmp_root = self.root / "tmp"
        self.gms_root.mkdir()
        self.tmp_root.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _create_suite(self, folder: str, inner: str) -> Path:
        suite_dir = self.gms_root / folder / inner
        (suite_dir / "results").mkdir(parents=True)
        (suite_dir / "logs").mkdir(parents=True)
        (suite_dir / "tools").mkdir(parents=True)
        return suite_dir

    def test_discover_multiple_xts_suites(self) -> None:
        cts_dir = self._create_suite("CTS/android-cts-17_r3", "android-cts")
        self._create_suite("VTS/android-vts-17", "android-vts")
        self._create_suite("STS/android-sts-2026", "android-sts")

        res_dir = cts_dir / "results" / "2026.12.10_13.50.26"
        res_dir.mkdir()
        (res_dir / "test_result.xml").write_text(
            '<Result suite_name="CTS" suite_version="17_r3" devices="dev1">'
            '<Build build_serial="dev1" build_model="SSI"/>'
            '<Summary pass="10" failed="1" warning="0" modules_done="2" modules_total="4"/>'
            '<Module name="ModA" abi="arm64-v8a" done="true" runtime="1200">'
            '<TestCase name="TC"><Test result="pass" name="t1"/><Test result="ASSUMPTION_FAILURE" name="t2"/></TestCase>'
            "</Module>"
            '<Module name="ModB" abi="arm64-v8a" done="true" runtime="800">'
            '<TestCase name="TC"><Test result="fail" name="t3"/><Test result="IGNORED" name="t4"/></TestCase>'
            "</Module>"
            "</Result>",
            encoding="utf-8",
        )

        collector = XtsCollector(self.gms_root, self.tmp_root, data_dir=self.root / "data")
        suites = {s["id"]: s for s in collector.discover_suites()}
        self.assertTrue(suites["cts"]["installed"])
        self.assertEqual(suites["cts"]["result_count"], 1)
        self.assertTrue(suites["vts"]["installed"])
        self.assertTrue(suites["sts"]["installed"])

        overview = collector.get_overview(suite_id="cts")
        detail = overview["detail"]
        self.assertIsNotNone(detail)
        self.assertEqual(detail["modules_done"], 2)
        self.assertEqual(detail["modules_total"], 4)
        self.assertEqual(detail["overall_progress_pct"], 50.0)
        self.assertEqual(detail["stats"]["passed"], 10)
        self.assertEqual(detail["stats"]["failed"], 1)
        self.assertEqual(detail["stats"]["assumption_failure"], 1)
        self.assertEqual(detail["stats"]["ignored"], 1)

    def test_live_olc_and_tradefed_log_parsing(self) -> None:
        cts_dir = self._create_suite("CTS/android-cts-17_r3", "android-cts")
        tf_log = cts_dir / "logs" / "2026.12.10_19.09.09" / "inv_static_xts_1" / "TradefedTest_1" / "xts_tf_output.log"
        tf_log.parent.mkdir(parents=True)
        tf_log.write_text(
            "12-10 19:10:00 D/ITestSuite: [Total Unique Modules = 100]\n"
            "12-11 04:22:21 D/ModuleDefinition: Running module arm64-v8a CtsDeqpTestCases\n",
            encoding="utf-8",
        )

        test_dir = self.tmp_root / "olc_server_gen_files" / "session_abc" / "job_gen_STATIC_XTS_1" / "test_1"
        test_dir.mkdir(parents=True)
        (test_dir / "tf_runtime_info").write_text(
            json.dumps({"invocations": [{"isRunning": True, "deviceIds": ["ec32103e8a464705"], "status": "running cts"}]}),
            encoding="utf-8",
        )
        (test_dir / "tf_test_module_results").write_text(
            json.dumps(
                {
                    "runningModules": {
                        "arm64-v8a ModDone": {
                            "id": "arm64-v8a ModDone",
                            "isRunning": False,
                            "testsExpected": 10,
                            "testsCompleted": 10,
                            "testsFailed": 1,
                            "testsPassed": 8,
                            "testsSkipped": 1,
                            "duration": 5000,
                        },
                        "arm64-v8a CtsDeqpTestCases": {
                            "id": "arm64-v8a CtsDeqpTestCases",
                            "isRunning": True,
                            "testsExpected": 0,
                            "testsCompleted": 0,
                            "testsFailed": 0,
                            "testsPassed": 0,
                            "testsSkipped": 0,
                            "duration": 0,
                        },
                    }
                }
            ),
            encoding="utf-8",
        )

        live_log = self.tmp_root / "tradefed_log_12345.txt"
        live_log.write_text(
            "12-11 09:00:01 I/ModuleListener: [1/4] ec32103e8a464705 arm64-v8a dEQP-VK dEQP-VK.t1 PASSED\n"
            "12-11 09:00:02 I/ModuleListener: [2/4] ec32103e8a464705 arm64-v8a dEQP-VK dEQP-VK.t2 ASSUMPTION_FAILURE: skip\n"
            "12-11 09:00:03 I/ModuleListener: [3/4] ec32103e8a464705 arm64-v8a dEQP-VK dEQP-VK.t3 IGNORED\n",
            encoding="utf-8",
        )

        collector = XtsCollector(self.gms_root, self.tmp_root, data_dir=self.root / "data")
        fake_proc = [
            {
                "pid": 9999,
                "elapsed_sec": 120,
                "is_child_tf": True,
                "xts_type": "cts",
                "xts_root": str(cts_dir),
                "serial": "ec32103e8a464705",
                "runtime_info_path": str(test_dir / "tf_runtime_info"),
                "module_results_path": str(test_dir / "tf_test_module_results"),
            }
        ]
        with mock.patch.object(collector, "_detect_running_processes", return_value=fake_proc):
            overview = collector.get_overview(suite_id="cts")
            detail = overview["detail"]
            self.assertIsNotNone(detail)
            self.assertTrue(detail["is_running"])
            self.assertEqual(detail["modules_done"], 1)
            self.assertEqual(detail["modules_total"], 100)
            self.assertEqual(detail["stats"]["assumption_failure"], 1)
            self.assertEqual(detail["stats"]["ignored"], 1)
            self.assertEqual(detail["active_modules"][0]["live_case_done"], 3)
            self.assertEqual(detail["active_modules"][0]["live_case_total"], 4)
            self.assertTrue(detail["active_modules"][0]["is_estimated"])
            self.assertEqual(detail["active_modules"][0]["tests_expected"], 2936634)

            # Simulate Tradefed rotating out / deleting the old log file
            live_log.unlink()
            new_log = self.tmp_root / "tradefed_log_99999.txt"
            new_log.write_text(
                "12-11 09:05:01 I/ModuleListener: [4/4] ec32103e8a464705 arm64-v8a dEQP-VK dEQP-VK.t4 PASSED\n",
                encoding="utf-8",
            )
            overview2 = collector.get_overview(suite_id="cts")
            det2 = overview2["detail"]
            self.assertEqual(det2["stats"]["assumption_failure"], 1)
            self.assertEqual(det2["stats"]["ignored"], 1)
            self.assertEqual(det2["active_modules"][0]["tests_passed"], 2)
            self.assertEqual(det2["active_modules"][0]["tests_completed"], 4)
            self.assertEqual(det2["active_modules"][0]["tests_expected"], 2936634)

            hist = collector.get_history_reports()
            self.assertGreaterEqual(len(hist["reports"]), 1)
            rid = hist["reports"][0]["report_id"]
            self.assertEqual(hist["reports"][0]["suite_id"], "cts")

            collector.delete_history_report(rid)
            hist2 = collector.get_history_reports()
            self.assertEqual(len(hist2["reports"]), 0)


if __name__ == "__main__":
    unittest.main()
