import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import cli
from saaf.core.models import DISCLAIMER, ComplianceReport
from saaf.output.finding_handoff import main, prepare_handoff
from saaf.output.findings import report_to_findings
from sentinel_adapter import model_output


class FindingHandoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.source = self.directory / "report.json"
        self.output = self.directory / "handoff.zip"
        report = model_output()
        report["gap_risk_summary"]["critical_gaps"] = ["Synthetic item."]
        report["framework_assessments"][0]["key_gaps"] = ["Synthetic item.", "Another item."]
        self.report = ComplianceReport.model_validate(report).model_dump()

    def write_report(self):
        self.source.write_text(json.dumps(self.report), encoding="utf-8")

    def run_cli(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return main([str(self.source), "--output", str(self.output)])

    def run_planning_cli(self, output, *, provenance=True):
        args = ["cli.py", "--company", "Synthetic Client", "--industry", "Financial Services",
                "--country", "Netherlands", "--listed-status", "Private", "--audit-topic", "Cybersecurity",
                "--output", "findings", "--output-file", str(output), "--yes"]
        if provenance:
            args.append("--findings-provenance")
        report = ComplianceReport.model_validate(self.report)
        with patch.object(sys, "argv", args), patch.object(cli, "Config"), patch.object(cli, "ComplianceAgent") as agent, \
             patch.object(cli, "render_references_note"), patch.object(cli, "console"), patch.object(cli, "err_console"):
            agent.return_value.run.return_value = (report, None)
            return cli.main(), agent.call_count

    def test_planning_export_binds_the_original_cli_list_and_keeps_review_open(self):
        plain = self.directory / "plain.json"
        selected = self.directory / "selected.json"
        companion = self.directory / "selected.json.provenance.json"
        self.assertEqual(self.run_planning_cli(plain, provenance=False), (0, 1))
        self.assertEqual(self.run_planning_cli(selected), (0, 1))
        self.assertEqual(selected.read_bytes(), plain.read_bytes())
        self.assertFalse((self.directory / "plain.json.provenance.json").exists())
        self.assertEqual(json.loads(companion.read_bytes()), {
            "format": "saaf.crg.planning-findings/v1", "source_report_id": self.report["report_id"],
            "findings_sha256": hashlib.sha256(selected.read_bytes()).hexdigest(),
            "disclaimer": DISCLAIMER, "review_status": "pending_human_review",
            "verification_status": "not_assessed",
        })
        for path in (selected, companion):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_planning_export_refuses_existing_output_and_companion_before_generation(self):
        selected = self.directory / "selected.json"
        companion = self.directory / "selected.json.provenance.json"
        for existing, absent in ((selected, companion), (companion, selected)):
            existing.write_bytes(b"previous result")
            self.assertEqual(self.run_planning_cli(selected), (2, 0))
            self.assertEqual(existing.read_bytes(), b"previous result")
            self.assertFalse(absent.exists())
            existing.unlink()

    def test_planning_export_cleans_its_companion_if_payload_publication_fails(self):
        selected = self.directory / "selected.json"
        companion = self.directory / "selected.json.provenance.json"
        real_link = os.link

        def link(source, target):
            if target == selected:
                selected.write_bytes(b"another writer's result")
                raise FileExistsError(selected)
            return real_link(source, target)

        with patch("saaf.output.finding_handoff.os.link", side_effect=link):
            self.assertEqual(self.run_planning_cli(selected), (2, 1))
        self.assertEqual(selected.read_bytes(), b"another writer's result")
        self.assertFalse(companion.exists())

    def test_planning_export_refuses_blank_gap_without_writing_evidence(self):
        self.report["gap_risk_summary"]["critical_gaps"] = [" "]
        selected = self.directory / "selected.json"
        self.assertEqual(self.run_planning_cli(selected), (2, 1))
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_handoff_uses_existing_findings_and_preserves_all_source_pointers(self):
        self.report["generated_at"] = "2026-11-30T08:00:00Z"
        self.report["framework_assessments"][0]["key_gaps"][1] = "Synthetic contrôle."
        self.write_report()
        original = self.source.read_bytes()
        with patch("saaf.core.agent.create_client", side_effect=AssertionError("No provider allowed")):
            self.assertEqual(self.run_cli(), 0)
        with ZipFile(self.output) as bundle:
            manifest = json.loads(bundle.read("provenance.json"))
            items = []
            for record in manifest["findings"]:
                raw = bundle.read(record["path"])
                self.assertEqual(record["finding_sha256"], hashlib.sha256(raw).hexdigest())
                item = json.loads(raw)
                self.assertEqual(record["id"], item["id"])
                items.append(item)
        self.assertEqual(items, report_to_findings(ComplianceReport.model_validate(self.report)))
        self.assertEqual(len(items), 2)
        self.assertEqual(manifest["findings"][0]["source_pointers"], [
            "/gap_risk_summary/critical_gaps/0", "/framework_assessments/0/key_gaps/0",
        ])
        self.assertEqual(manifest["findings"][1]["source_pointers"], [
            "/framework_assessments/0/key_gaps/1",
        ])
        self.assertEqual(manifest["review_status"], "pending_human_review")
        self.assertEqual(manifest["verification_status"], "not_assessed")
        self.assertEqual(manifest["disclaimer"], DISCLAIMER)
        self.assertEqual(manifest["source_report_id"], self.report["report_id"])
        self.assertEqual(manifest["source_generated_at"], self.report["generated_at"])
        self.assertEqual(manifest["source_report_sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(self.source.read_bytes(), original)
        for finding in manifest["findings"]:
            self.assertEqual(finding["evidence_references_status"], "not_supplied")

    def test_handoff_is_deterministic_and_never_overwrites(self):
        self.write_report()
        prepare_handoff(self.source, self.output)
        original = self.output.read_bytes()
        second = self.directory / "second.zip"
        prepare_handoff(self.source, second)
        self.assertEqual(second.read_bytes(), original)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_cli(), 2)
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(list(self.directory.glob(".saaf-handoff-*")), [])

    def test_empty_finding_set_cannot_claim_verification(self):
        self.report["gap_risk_summary"]["critical_gaps"] = []
        for assessment in self.report["framework_assessments"]:
            assessment["key_gaps"] = []
        self.write_report()
        self.assertEqual(self.run_cli(), 0)
        with ZipFile(self.output) as bundle:
            self.assertEqual(bundle.namelist(), ["provenance.json"])
            manifest = json.loads(bundle.read("provenance.json"))
        self.assertEqual(manifest["findings"], [])
        self.assertEqual(manifest["verification_status"], "not_assessed")

    def test_missing_identity_disclaimer_and_frameworks_are_rejected(self):
        original = deepcopy(self.report)
        cases = [
            lambda r: r.pop("report_id"),
            lambda r: r.pop("generated_at"),
            lambda r: r.update(generated_at="not a timestamp"),
            lambda r: r.update(generated_at="2026-11-30T08:00:00"),
            lambda r: r.update(generated_at="2026-11-30T08:00:00+00:99"),
            lambda r: r.update(generated_at="2026-02-30T08:00:00Z"),
            lambda r: r.pop("disclaimer"),
            lambda r: r.update(disclaimer="Untrusted substituted text."),
            lambda r: r["framework_assessments"].pop(),
            lambda r: r["framework_assessments"][0].update(key_gaps=["Synthetic", None]),
            lambda r: r["framework_assessments"][0].update(key_gaps=[" "]),
            lambda r: r["gap_risk_summary"].update(critical_gaps=["Synthetic", " "]),
            lambda r: r["gap_risk_summary"].update(recommended_priority_actions=[" "]),
        ]
        for operation in cases:
            self.report = deepcopy(original)
            operation(self.report)
            self.write_report()
            with self.subTest(operation=operation):
                self.assertEqual(self.run_cli(), 2)
                self.assertFalse(self.output.exists())

    def test_finding_arrays_and_duplicate_json_fields_are_rejected(self):
        for raw in ("[]", '{"report_id":"first","report_id":"second"}'):
            self.source.write_text(raw, encoding="utf-8")
            with self.subTest(raw=raw):
                self.assertEqual(self.run_cli(), 2)
                self.assertFalse(self.output.exists())
