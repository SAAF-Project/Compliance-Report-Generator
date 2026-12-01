"""End-to-end tests for the clause lists against the LATEST official sources (issue #7).

The unit tests run on the committed snapshot and never touch the network.
These tests re-run every extraction script in ``tools/clause_sources/`` against
the live official source, writing to a temporary directory (the committed files
are never modified). Each extractor has its own output directory and test
fixture, so its failure is reported while the other sources are still tested.
For each successful extraction, the suite checks two things:

1. **Functional**: the clause checks (``check_references``) give the expected
   outcome for known-good and known-bad references when run on the *freshly
   extracted* lists (``tests.test_clauses.REAL_EXPECTATIONS``).
2. **Drift**: the committed identifier sets still equal the freshly extracted
   ones. A failure lists the added / removed identifiers and means the
   committed list is stale; regenerate it in a pull request that cites the
   sources.

They need network access and take several minutes (the CCPA source is a
~1.2 GB zip read through HTTP range requests), so they only run when
``SAAF_E2E=1`` is set. CI runs them as the separate "Clause sources e2e" job
(.github/workflows/e2e-clauses.yml), not in the normal test job.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from saaf.core.reference_check import check_references  # noqa: E402
from saaf.knowledge.clauses import CLAUSE_DATA_DIR, load_clause_lists  # noqa: E402
from tests.test_clauses import FULL_NAMES, REAL_EXPECTATIONS  # noqa: E402

# script -> framework keys it writes
SCRIPTS = {
    "eu_oj.py": ["GDPR", "DORA", "NIS2", "MiFID_II"],
    "uk_ca_law.py": ["UK_GDPR", "CCPA_CPRA"],
    "us_law.py": ["HIPAA", "GLBA"],
    "nist.py": ["NIST_CSF", "NIST_800_53"],
}


def _selected_scripts():
    # Optional: SAAF_E2E_SCRIPTS=nist.py,eu_oj.py limits the run (local use).
    return {s for s in os.environ.get("SAAF_E2E_SCRIPTS", "").split(",") if s}


def setUpModule():
    if os.environ.get("SAAF_E2E") != "1":
        raise unittest.SkipTest("set SAAF_E2E=1 to run the live-source e2e tests")
    unknown = _selected_scripts() - SCRIPTS.keys()
    if unknown:
        raise ValueError(f"Unknown SAAF_E2E_SCRIPTS entries: {', '.join(sorted(unknown))}")


class SourceChecks:
    """Shared tests, with one unittest class fixture per source extractor."""

    @classmethod
    def setUpClass(cls):
        only = _selected_scripts()
        if only and cls.script not in only:
            raise unittest.SkipTest(f"{cls.script} is outside SAAF_E2E_SCRIPTS")
        with tempfile.TemporaryDirectory(prefix=f"saaf-e2e-{cls.script}-") as tmp:
            out = Path(tmp, "out")
            env = {**os.environ, "SAAF_CLAUSE_OUT_DIR": str(out)}
            cmd = [sys.executable, "-I", str(PROJECT_ROOT / "tools" / "clause_sources" / cls.script)]
            if cls.script in ("eu_oj.py", "us_law.py"):
                cmd += ["--cache", str(Path(tmp, "cache"))]
            done = subprocess.run(cmd, cwd=PROJECT_ROOT, env=env, capture_output=True, text=True)
            if done.returncode != 0:
                raise RuntimeError(
                    f"{cls.script} failed ({done.returncode}):\n{done.stderr[-3000:]}"
                )
            extracted = load_clause_lists(out)

        cls.expected_frameworks = set(SCRIPTS[cls.script])
        cls.extracted_frameworks = set(extracted)
        cls.fresh = {key: clauses for key, clauses in extracted.items()
                     if key in cls.expected_frameworks}

    def test_all_expected_frameworks_were_extracted(self):
        self.assertSetEqual(self.extracted_frameworks, self.expected_frameworks)

    def test_checks_on_freshly_extracted_lists(self):
        mapping = NS(framework_matches=[
            NS(key=k, full_name=FULL_NAMES.get(k, k)) for k in self.fresh])
        for key, ref, expected in REAL_EXPECTATIONS:
            if key not in self.fresh:
                continue
            with self.subTest(ref=ref):
                report = NS(
                    framework_assessments=[NS(framework_name="x", control_objectives=[
                        NS(control_id="C-1", requirement_source=ref)])],
                    mandatory_regulations=[],
                )
                result = check_references(report, mapping, self.fresh)[0]
                self.assertEqual(result.check, expected,
                                 f"{ref!r}: the latest official source gives {result.check}")
                self.assertEqual(result.status, "unverified")

    def test_identifiers_match_latest_sources(self):
        committed = load_clause_lists(CLAUSE_DATA_DIR)
        for key, fresh in self.fresh.items():
            with self.subTest(framework=key):
                self.assertIn(key, committed)
                old = {i.code: i.identifiers for i in committed[key].instruments}
                self.assertSetEqual({i.code for i in fresh.instruments}, set(old))
                for inst in fresh.instruments:
                    with self.subTest(instrument=inst.code):
                        added = sorted(inst.identifiers - old[inst.code])
                        removed = sorted(old[inst.code] - inst.identifiers)
                        self.assertFalse(
                            added or removed,
                            f"{inst.code} drifted from {inst.source}: "
                            f"{len(added)} new (e.g. {added[:5]}), "
                            f"{len(removed)} gone (e.g. {removed[:5]}). "
                            "Regenerate with tools/clause_sources/ and cite the new source versions.")


class TestEuOfficialJournal(SourceChecks, unittest.TestCase):
    script = "eu_oj.py"


class TestNist(SourceChecks, unittest.TestCase):
    script = "nist.py"


class TestUkAndCaliforniaLaw(SourceChecks, unittest.TestCase):
    script = "uk_ca_law.py"


class TestUsLaw(SourceChecks, unittest.TestCase):
    script = "us_law.py"


def load_tests(_loader, tests, _pattern):
    if os.environ.get("SAAF_E2E") != "1":
        return tests
    # unittest supplies one suite per discovered class, before subset skips.
    discovered = []
    for class_suite in tests:
        case = next(iter(class_suite), None)
        if isinstance(case, SourceChecks):
            discovered.append(case.script)
    discovered.sort()
    expected = sorted(SCRIPTS)
    if discovered != expected:
        raise ValueError(
            "Expected one test class per configured extractor.\n"
            f"Configured scripts {expected}.\n"
            f"Discovered scripts {discovered}."
        )
    return tests


if __name__ == "__main__":
    unittest.main()
