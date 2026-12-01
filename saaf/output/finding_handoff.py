"""Prepare individual findings for a later verifier run from one saved report."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from saaf.core.agent import ComplianceAgent, ComplianceReportError
from saaf.core.llm.base import strict_json_loads
from saaf.core.mapper import FrameworkMapper
from saaf.core.models import DISCLAIMER, ComplianceReport
from saaf.output.findings import report_to_findings_with_sources

REPORT_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)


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
    summary = report.gap_risk_summary
    for values in (summary.critical_gaps, summary.recommended_priority_actions,
                   *(assessment.key_gaps for assessment in report.framework_assessments)):
        if any(not value.strip() for value in values):
            raise ValueError("The saved report contains a blank gap or priority action.")
    findings = report_to_findings_with_sources(report)
    provenance = {
        "version": 1,
        "source_report_id": report.report_id,
        "source_report_sha256": hashlib.sha256(raw).hexdigest(),
        "source_generated_at": report.generated_at,
        "disclaimer": report.disclaimer,
        "review_status": "pending_human_review",
        "verification_status": "not_assessed",
        "findings": [
            {
                "id": item["id"],
                "path": f"findings/{item['id']}.json",
                "source_pointers": pointers,
                "evidence_references_status": "not_supplied",
            }
            for item, pointers in findings
        ],
    }

    with tempfile.TemporaryDirectory(prefix=".saaf-handoff-", dir=output_path.parent) as scratch:
        candidate = Path(scratch) / "handoff.zip"
        with ZipFile(candidate, "w") as bundle:
            bundle.writestr(ZipInfo("provenance.json"), json.dumps(provenance, indent=2) + "\n")
            for (item, _), reference in zip(findings, provenance["findings"], strict=True):
                bundle.writestr(ZipInfo(reference["path"]),
                                json.dumps(item, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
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
