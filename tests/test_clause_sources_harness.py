"""Offline regression tests for failure isolation in the live-source suite."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.e2e import test_clause_sources_e2e as e2e


class TestClauseSourceHarness(unittest.TestCase):
    def setUp(self):
        self.fixtures = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for key in ("GDPR", "GLBA", "HIPAA"):
            shutil.copyfile(e2e.CLAUSE_DATA_DIR / f"{key}.json", self.fixtures / f"{key}.json")

    def run_source_suite(self, us_frameworks=("HIPAA", "GLBA")):
        outputs = {}

        def fake_run(cmd, *, cwd, env, capture_output, text):
            script = Path(cmd[2]).name
            out = Path(env["SAAF_CLAUSE_OUT_DIR"])
            out.mkdir(parents=True, exist_ok=True)
            outputs[script] = out
            if script == "eu_oj.py":
                shutil.copyfile(self.fixtures / "GDPR.json", out / "GDPR.json")
                # If failed output were shared, this file could satisfy missing US output.
                shutil.copyfile(self.fixtures / "GLBA.json", out / "GLBA.json")
                return subprocess.CompletedProcess(cmd, 1, stderr="simulated EU SPARQL timeout")
            self.assertEqual(script, "us_law.py")
            for key in us_frameworks:
                shutil.copyfile(self.fixtures / f"{key}.json", out / f"{key}.json")
            return subprocess.CompletedProcess(cmd, 0)

        with (
            patch.dict(os.environ, {"SAAF_E2E": "1", "SAAF_E2E_SCRIPTS": "eu_oj.py,us_law.py"}),
            patch.object(e2e.subprocess, "run", side_effect=fake_run) as run,
            patch.object(e2e, "load_clause_lists", wraps=e2e.load_clause_lists) as load,
            patch.object(e2e, "check_references", wraps=e2e.check_references) as check,
        ):
            suite = unittest.defaultTestLoader.loadTestsFromModule(e2e)
            result = suite.run(unittest.TestResult())

        self.assertEqual(run.call_count, 2)
        self.assertEqual(set(outputs), {"eu_oj.py", "us_law.py"})
        self.assertNotEqual(outputs["eu_oj.py"], outputs["us_law.py"])
        self.assertNotIn(outputs["eu_oj.py"], [call.args[0] for call in load.call_args_list])
        self.assertEqual(result.testsRun, 3)  # all US tests, including drift, ran
        self.assertEqual(len(result.errors), 1)
        self.assertIn("TestEuOfficialJournal", str(result.errors[0][0]))
        self.assertIn("simulated EU SPARQL timeout", result.errors[0][1])
        self.assertFalse(result.wasSuccessful())
        self.assertTrue(check.called)
        for call in check.call_args_list:
            self.assertEqual(set(call.args[2]), set(us_frameworks) & {"HIPAA", "GLBA"})
        return result

    def test_eu_failure_preserves_us_functional_and_drift_checks(self):
        matching = self.run_source_suite()
        self.assertEqual(matching.failures, [])

        hipaa_file = self.fixtures / "HIPAA.json"
        hipaa = json.loads(hipaa_file.read_text(encoding="utf-8"))
        hipaa["instruments"][0]["identifiers"].append("cfr:160.99999")
        hipaa_file.write_text(json.dumps(hipaa), encoding="utf-8")

        drifting = self.run_source_suite()
        self.assertEqual(len(drifting.failures), 1)
        self.assertIn("test_identifiers_match_latest_sources", str(drifting.failures[0][0]))
        self.assertIn("cfr:160.99999", drifting.failures[0][1])

    def test_failed_output_cannot_supply_a_missing_framework(self):
        mismatched = self.run_source_suite(us_frameworks=("HIPAA", "GDPR"))
        self.assertEqual(len(mismatched.failures), 1)
        self.assertIn("test_all_expected_frameworks_were_extracted", str(mismatched.failures[0][0]))
        self.assertIn("'GLBA'", mismatched.failures[0][1])
        self.assertIn("'GDPR'", mismatched.failures[0][1])

    def test_missing_or_duplicate_source_class_fails_discovery(self):
        broken_discovery = {
            "TestEuOfficialJournal": None,
            "TestDuplicateEuOfficialJournal": e2e.TestEuOfficialJournal,
        }
        for subset in ("", "us_law.py"):
            for name, value in broken_discovery.items():
                with (
                    self.subTest(subset=subset, class_name=name),
                    patch.dict(os.environ, {"SAAF_E2E": "1", "SAAF_E2E_SCRIPTS": subset}),
                    patch.object(e2e, name, value, create=True),
                    patch.object(e2e.subprocess, "run") as run,
                ):
                    suite = unittest.TestLoader().loadTestsFromModule(e2e)
                    result = suite.run(unittest.TestResult())
                    run.assert_not_called()
                    self.assertFalse(result.wasSuccessful())
                    self.assertEqual(len(result.errors), 1)
                    self.assertIn("Expected one test class per configured extractor", result.errors[0][1])
