"""Prepare individual findings for a later verifier run from one saved report."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from saaf.core.agent import ComplianceAgent, ComplianceReportError
from saaf.core.llm.base import strict_json_loads
from saaf.core.mapper import FrameworkMapper
from saaf.core.models import DISCLAIMER, ComplianceReport
from saaf.output.findings import findings_json, report_to_findings_with_sources

REPORT_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)


def findings_provenance_path(output_path: Path) -> Path:
    return output_path.with_name(output_path.name + ".provenance.json")


def check_planning_gaps(report: ComplianceReport) -> None:
    summary = report.gap_risk_summary
    for values in (summary.critical_gaps, summary.recommended_priority_actions,
                   *(assessment.key_gaps for assessment in report.framework_assessments)):
        if any(not value.strip() for value in values):
            raise ValueError("The saved report contains a blank gap or priority action.")


def write_planning_export(report: ComplianceReport, output_path: Path) -> Path:
    """Publish the original list after its hash-bound planning metadata."""
    check_planning_gaps(report)
    findings_raw = findings_json(report).encode("utf-8")
    companion = findings_provenance_path(output_path)
    provenance = {
        "format": "saaf.crg.planning-findings/v1",
        "source_report_id": report.report_id,
        "findings_sha256": hashlib.sha256(findings_raw).hexdigest(),
        "disclaimer": DISCLAIMER,
        "review_status": "pending_human_review",
        "verification_status": "not_assessed",
    }
    with tempfile.TemporaryDirectory(prefix=".saaf-planning-", dir=output_path.parent) as scratch:
        payload = Path(scratch) / "findings.json"
        metadata = Path(scratch) / "provenance.json"
        payload.write_bytes(findings_raw)
        metadata.write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
        payload.chmod(0o600)
        metadata.chmod(0o600)
        if os.path.lexists(output_path):
            raise FileExistsError(output_path)
        os.link(metadata, companion)
        try:
            os.link(payload, output_path)
        except OSError:
            with suppress(OSError):
                if os.path.samefile(metadata, companion):
                    companion.unlink()
            raise
    return companion


def prepare_handoff(report_path: Path, output_path: Path) -> int:
    """Validate and split an existing JSON report without calling a model."""
    raw = report_path.read_bytes()
    data = strict_json_loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected one compliance report JSON object.")
    for field in ("report_id", "generated_at", "disclaimer"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ValueError(f"The saved report is missing {field}.")
    if data["disclaimer"] != DISCLAIMER:
        raise ValueError("The saved report disclaimer differs from the expected text.")
    timestamp = data["generated_at"]
    if not REPORT_TIMESTAMP.fullmatch(timestamp):
        raise ValueError("The saved report timestamp must be an ISO timestamp with an offset.")
    if timestamp.endswith("Z"):
        timestamp = timestamp[:-1] + "+00:00"
    datetime.fromisoformat(timestamp)  # calendar and clock ranges
    report = ComplianceReport.model_validate(data, strict=True)
    ComplianceAgent._check_grounding(report, FrameworkMapper(report.audit_input).map())
    check_planning_gaps(report)
    findings = report_to_findings_with_sources(report)
    provenance = {
        "version": 1,
        "source_report_id": report.report_id,
        "source_report_sha256": hashlib.sha256(raw).hexdigest(),
        "source_generated_at": report.generated_at,
        "disclaimer": report.disclaimer,
        "review_status": "pending_human_review",
        "verification_status": "not_assessed",
        "findings": [],
    }

    with tempfile.TemporaryDirectory(prefix=".saaf-handoff-", dir=output_path.parent) as scratch:
        candidate = Path(scratch) / "handoff.zip"
        with ZipFile(candidate, "w") as bundle:
            for item, pointers in findings:
                path = f"findings/{item['id']}.json"
                payload = (json.dumps(item, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
                bundle.writestr(ZipInfo(path), payload)
                provenance["findings"].append({
                    "id": item["id"],
                    "path": path,
                    "finding_sha256": hashlib.sha256(payload).hexdigest(),
                    "source_pointers": pointers,
                    "evidence_references_status": "not_supplied",
                })
            bundle.writestr(ZipInfo("provenance.json"), json.dumps(provenance, indent=2) + "\n")
        candidate.chmod(0o600)
        os.link(candidate, output_path)
    return len(findings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Saved JSON compliance report")
    parser.add_argument("--output", required=True, type=Path, help="New ZIP file")
    args = parser.parse_args(argv)
    try:
        count = prepare_handoff(args.report, args.output)
    except FileExistsError:
        print("The output already exists. Choose a new path to preserve the earlier file.", file=sys.stderr)
        return 2
    except ComplianceReportError:
        print("The saved report does not cover the current framework mapping.", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError):
        print("Handoff failed. Check the saved JSON report and the output directory.", file=sys.stderr)
        return 2
    print(f"Prepared {count} finding(s). Verification remains not assessed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
