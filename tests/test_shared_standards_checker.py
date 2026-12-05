"""Offline compatibility tests for the standalone standards checker."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).resolve().parents[1] / "scripts/check_standards.py"
INLINE = """
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

spec = spec_from_file_location('check_standards', 'standards-tool/scripts/check_standards.py')
checker = module_from_spec(spec)
spec.loader.exec_module(checker)
checker.ROOT = Path('contribution')
raise SystemExit(checker.main())
"""


class SharedStandardsCheckerTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.workspace = Path(storage.name)
        self.repo = self.workspace / "contribution"
        fixture = {
            "README.md": "# Overview\n" + "Synthetic repository. " * 35 + "\n## Input and output\n## Install and run\n## Limitations\n",
            "AUDIT-CRITERIA.md": "- [llm] UC-1 Review the synthetic source.\n",
            "llm_checks.yaml": "- id: UC-1\n  name: Synthetic review\n",
            "agent.yaml": "name: synthetic\n",
            "LICENSE": "Synthetic fixture only.\n",
            "CODEOWNERS": "* @fixture-owner\n",
            "requirements.txt": "",
            "tests/test_fixture.py": "# Synthetic example.\n",
            ".github/workflows/ci.yml": "name: synthetic\n",
        }
        for name, value in fixture.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8")
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

    def git(self, *args, data=None):
        command = ["git", "-C", str(self.repo), *args]
        return subprocess.check_output(command, input=data, stderr=subprocess.STDOUT, env=self.env).decode().strip()

    def run_checker(self, *args, inline=False):
        cwd = self.workspace if inline else self.repo
        location = cwd / ("standards-tool/scripts" if inline else ".quality-checker") / CHECKER.name
        location.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CHECKER, location)
        command = ["-c", INLINE] if inline else [str(location)]
        return subprocess.run([sys.executable, "-I", "-B", *command, *args], cwd=cwd,
                              env=self.env, capture_output=True, timeout=15, text=True)

    def test_existing_launch_shapes_without_git(self):
        self.env["PATH"] = str(self.workspace / "empty-path")
        for inline in (False, True):
            with self.subTest(inline=inline):
                result = self.run_checker("--allow-placeholders", inline=inline)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("9 of 9 standards in place", result.stderr)
                self.assertIn("LLM checks: 1 of 1", result.stderr)

    def test_broken_metadata_stops_before_assessment(self):
        (self.repo / ".git").write_text("gitdir: ../missing-metadata\n", encoding="utf-8")
        result = self.run_checker(inline=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Git checkout could not be inspected; standards were not assessed.", result.stderr)
        self.assertNotIn("standards in place", result.stderr)

    @unittest.skipUnless(shutil.which("git"), "Needs Git to create the tracked modes")
    def test_materialized_link_and_gitlink_do_not_supply_standards(self):
        self.git("init", "--quiet")
        self.git("add", "LICENSE")
        link = self.git("hash-object", "-w", "--stdin", data=b"synthetic-destination")
        self.git("update-index", "--cacheinfo", f"120000,{link},LICENSE")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Synthetic checkout")
        revision = self.git("rev-parse", "HEAD")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{revision},tests")
        result = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assertIn("NO   05  LICENSE", result.stderr)
        self.assertIn("NO   06  Tests", result.stderr)
